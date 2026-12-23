"""GRRR downloads -> outlets as points and per-outlet flow summaries (monthly, seasonal, water-year).

Input : DATA_DIR/raw/streamflow/grrr/outlets_box.csv and reanalysis_*_part*.parquet (fetch.py). The daily parts
        themselves are already the standard form (parquet: time, gauge_id, streamflow m3/s) and are copied as they are.
Output (out/assets/grrr/):
  grrr_outlets.parquet     GeoParquet points: gauge_id (subhybas_<HydroBASINS id>), lat, lon, first, last, days
  grrr_seasons.parquet     gauge_id, year (hydrological year from June), season (kharif Jun-Sep, rabi Oct-Feb,
                           zaid Mar-May), date (season start), q_mean_m3s, days
  grrr_years.parquet       gauge_id, year (June-May), q_mean_m3s, q_dry_m3s (Jan-May mean), q7min_m3s, days
  grrr_climatology.parquet gauge_id, month, q_mean_m3s (over all years saved)

    .venv/bin/python dynamic/grrr/standardise.py
"""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

SEASON = {6: "kharif", 7: "kharif", 8: "kharif", 9: "kharif", 10: "rabi", 11: "rabi", 12: "rabi", 1: "rabi",
          2: "rabi", 3: "zaid", 4: "zaid", 5: "zaid"}
START = {"kharif": (6, 0), "rabi": (10, 0), "zaid": (3, 1)}  # month, years after the hydrological year's June


def add_time_keys(d):
    t = pd.to_datetime(d.time)
    d["year"] = np.where(t.dt.month >= 6, t.dt.year, t.dt.year - 1).astype("int16")
    d["month"] = t.dt.month.astype("int8")
    d["season"] = d.month.map(SEASON)
    return d


def main():
    raw = settings.RAW / "streamflow" / "grrr"
    parts = sorted(raw.glob("reanalysis_*_part*.parquet"))
    print(f"{len(parts)} parts")
    S, Y, C, Q7, R = [], [], [], [], []
    for k, f in enumerate(parts):
        d = add_time_keys(pd.read_parquet(f))
        d = d.dropna(subset=["streamflow"])
        S.append(d.groupby(["gauge_id", "year", "season"]).streamflow.agg(["sum", "count"]))
        Y.append(d.groupby(["gauge_id", "year"]).streamflow.agg(["sum", "count"]))
        dry = d[d.month.isin([1, 2, 3, 4, 5])]
        Y.append(dry.groupby(["gauge_id", "year"]).streamflow.agg(["sum", "count"]).add_prefix("dry_"))
        C.append(d.groupby(["gauge_id", "month"]).streamflow.agg(["sum", "count"]))
        d = d.sort_values(["gauge_id", "time"])
        d["q7"] = d.groupby("gauge_id").streamflow.transform(lambda s: s.rolling(7).mean())
        Q7.append(d.groupby(["gauge_id", "year"]).q7.min())
        R.append(d.groupby("gauge_id").time.agg(["min", "max", "count"]))
        if k % 10 == 0:
            print(f"  {k + 1}/{len(parts)}", flush=True)
    out = settings.asset_dir("grrr")
    s = pd.concat(S).groupby(level=[0, 1, 2]).sum()
    s = pd.DataFrame({"q_mean_m3s": s["sum"] / s["count"], "days": s["count"]}).reset_index()
    s["date"] = [pd.Timestamp(int(y) + START[x][1], START[x][0], 1).date() for y, x in zip(s.year, s.season)]
    s.to_parquet(out / "grrr_seasons.parquet", index=False)
    y = pd.concat(Y).groupby(level=[0, 1]).sum(min_count=1)
    yy = pd.DataFrame({"q_mean_m3s": y["sum"] / y["count"], "q_dry_m3s": y["dry_sum"] / y["dry_count"],
                       "days": y["count"]})
    yy["q7min_m3s"] = pd.concat(Q7).groupby(level=[0, 1]).min()
    yy.reset_index().to_parquet(out / "grrr_years.parquet", index=False)
    c = pd.concat(C).groupby(level=[0, 1]).sum()
    pd.DataFrame({"q_mean_m3s": c["sum"] / c["count"]}).reset_index().to_parquet(out / "grrr_climatology.parquet",
                                                                                index=False)
    r = pd.concat(R).groupby(level=0).agg({"min": "min", "max": "max", "count": "sum"})
    r.columns = ["first", "last", "days"]
    o = pd.read_csv(raw / "outlets_box.csv", dtype={"gauge_id": str}).merge(r.reset_index(), on="gauge_id",
                                                                            how="inner")
    gpd.GeoDataFrame(o, geometry=gpd.points_from_xy(o.lon, o.lat), crs="EPSG:4326").to_parquet(
        out / "grrr_outlets.parquet", index=False)
    print(f"{len(o)} outlets with flow; {len(s)} outlet-seasons; {len(yy)} outlet-years -> {out}")


if __name__ == "__main__":
    main()
