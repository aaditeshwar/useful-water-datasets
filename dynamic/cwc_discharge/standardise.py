"""CWC discharge downloads -> gauges as points and one daily table.

Input : DATA_DIR/raw/streamflow/wris/<basin>/<state>__<district>.csv (fetch.py; any basin folder, basin_04 too)
Output: out/assets/cwc_discharge/cwc_gauges.parquet  GeoParquet points (EPSG:4326, as served by India-WRIS):
            gauge_id (CWC station code), name, river, basin, state, district (from config/cwc_stations.csv),
            first, last (dates), days (days with a discharge value)
        out/assets/cwc_discharge/cwc_daily.parquet   gauge_id, date, q_m3s (mean of the day's discharge readings,
            unit m3/s only), n_readings, datatypes (the CWC datatype codes seen that day, e.g. QOB observed)

    .venv/bin/python dynamic/cwc_discharge/standardise.py [--inspect]
"""
import argparse
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
COLS = ["stationCode", "stationName", "latitude", "longitude", "datatypeCode", "dataValue", "dataTime", "unit"]


def read_all():
    root = settings.RAW / "streamflow" / "wris"
    files = [f for f in sorted(root.glob("*/*__*.csv")) if f.stat().st_size > 5]
    parts = []
    for f in files:
        x = pd.read_csv(f, dtype=str)
        parts.append(x[[c for c in COLS if c in x]])
    return pd.concat(parts, ignore_index=True).drop_duplicates(), files


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    raw, files = read_all()
    print(f"{len(files)} district files, {len(raw)} rows; datatype x unit: "
          f"{raw.groupby(['datatypeCode', 'unit']).size().to_dict()}")
    if a.inspect:
        print(raw.head(5).to_string())
        return
    q = raw[raw.unit.str.lower().str.startswith("m3")].copy()
    q["q"] = pd.to_numeric(q.dataValue, errors="coerce")
    q["date"] = pd.to_datetime(q.dataTime, errors="coerce").dt.normalize()
    q = q.dropna(subset=["q", "date"])
    q = q[q.q >= 0]
    g = q.groupby(["stationCode", "date"])
    daily = pd.DataFrame({"q_m3s": g.q.mean(), "n_readings": g.size(),
                          "datatypes": g.datatypeCode.agg(lambda s: ",".join(sorted(set(s))))}).reset_index()
    daily = daily.rename(columns={"stationCode": "gauge_id"})
    out = settings.asset_dir("cwc_discharge")
    daily.to_parquet(out / "cwc_daily.parquet", index=False)
    meta = pd.read_csv(REPO / "config" / "cwc_stations.csv").rename(columns={"code": "gauge_id"})
    s = raw.groupby("stationCode").agg(name=("stationName", "first"), lat=("latitude", "first"),
                                       lon=("longitude", "first")).reset_index().rename(columns={"stationCode": "gauge_id"})
    d = daily.groupby("gauge_id").agg(first=("date", "min"), last=("date", "max"), days=("date", "size")).reset_index()
    s = s.merge(d, on="gauge_id", how="left").merge(meta[["gauge_id", "river", "basin", "state", "district"]],
                                                    on="gauge_id", how="left")
    s["lat"], s["lon"] = pd.to_numeric(s.lat, errors="coerce"), pd.to_numeric(s.lon, errors="coerce")
    s = s.dropna(subset=["lat", "lon"])
    gpd.GeoDataFrame(s, geometry=gpd.points_from_xy(s.lon, s.lat), crs="EPSG:4326").to_parquet(
        out / "cwc_gauges.parquet", index=False)
    print(f"{len(s)} gauges with coordinates, {s.days.notna().sum()} with discharge; {len(daily)} gauge-days, "
          f"{daily.date.min().date()} to {daily.date.max().date()} -> {out}")


if __name__ == "__main__":
    main()
