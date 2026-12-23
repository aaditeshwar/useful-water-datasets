"""CWC gauges on the MWS graph: placement, regulation, baseflow, and the gauge each MWS drains to.

Needs cwc_gauges.parquet and cwc_daily.parquet (standardise.py), the graph (derived/mws_connectivity) and the dam
measures per MWS (static/dams_gdw/to_core.py, mws_dams.parquet).

1. Placement (common/graph.py): the gauge's catchment is read off the single-flow raster (largest value within
   300 m, widened to 1 km and 2.5 km while below 100 km2: gauges sit on rivers of at least that size), and the gauge
   goes to the MWS on the routing chain within 5 km whose raster drainage best matches it; a gauge still check or
   poor goes to the MWS holding its river cell (a gauge on a tributary just above its mouth).
2. Regulation: the dam measures of the gauge's MWS (dams upstream, their storage, share of the catchment above dams).
3. Baseflow (common/baseflow.py): per gauge, Lyne-Hollick (and Eckhardt as a check) on the daily series, then per
   water year in mm over the gauge's raster catchment.
4. Per MWS: the next gauge downstream (an MWS drains to the first gauge MWS on its path, its own included), and the
   share of that gauge's catchment it makes up.

Output: out/assets/cwc_discharge/cwc_gauges_placed.parquet, cwc_baseflow_daily.parquet, cwc_baseflow_years.parquet
        store gauge/static  alias cwc   (name, river, basin, lon, lat, catchment_km2, placement, regulation)
        store gauge/annual  alias cwcbf (water year from June: coverage, q_mm, bf_mm, bfi, dry_bf_mm_day, ...)
        store gauge/daily   alias cwc   (q_m3s, filled, bf_lh, bf_eck)
        store mws/static    alias cwc   (gauge_down, gauge_down_catchment_km2, share_of_gauge_catchment)
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.baseflow import separate, water_years  # noqa: E402
from common.graph import Graph, Placer  # noqa: E402

SRC = "CWC river discharge via India-WRIS (indiawris.gov.in)"


def gauge_downstream(G, gauge_mws):
    """For every MWS, the first MWS with a gauge on its path to the sea (itself included), and that gauge."""
    has = {}
    for gid, u in gauge_mws:
        # several gauges in one MWS: keep the one with the smallest catchment (the most local)
        has.setdefault(u, gid)
    out = {}
    for u in reversed(G.order()):  # outlets first: a downstream answer is ready before its upstream MWS
        if u in has:
            out[u] = (has[u], u)
        else:
            v = G.down.get(u, "")
            out[u] = out.get(v, (None, None)) if v else (None, None)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--radius-km", type=float, default=5.0)
    a = ap.parse_args()
    d = settings.ASSETS / "cwc_discharge"
    g = pd.read_parquet(d / "cwc_gauges.parquet").drop(columns="geometry")
    daily = pd.read_parquet(d / "cwc_daily.parquet")
    G = Graph()
    P = Placer(G)
    pl = P.place(g.lon.values, g.lat.values, None, radius_km=a.radius_km, radii=(300, 1000, 2500), min_km2=100,
                 river_cell=True)
    g = pd.concat([g.reset_index(drop=True), pl], axis=1)
    dm = settings.ASSETS / "dams_gdw" / "mws_dams.parquet"
    if dm.exists():
        dams = pd.read_parquet(dm).set_index("mws_id")
        for c in ("dams_up_n", "dams_up_cap_mcm", "share_above_dams", "largest_dam_up"):
            g[c] = g.uid.map(dams[c])
    g["catchment_km2"] = g.raster_catch_km2.where(g.raster_catch_km2 > 10, g.drainage_km2)
    g.to_parquet(d / "cwc_gauges_placed.parquet", index=False)
    print(f"gauges placed: {g.uid.notna().sum()} of {len(g)}; flags {g.flag.value_counts().to_dict()}")

    D, Y = [], []
    for gid, x in daily.groupby("gauge_id"):
        A = g.loc[g.gauge_id == gid, "catchment_km2"]
        A = float(A.iloc[0]) if len(A) and np.isfinite(A.iloc[0]) else np.nan
        s = x.set_index("date").q_m3s.sort_index()
        if len(s) < 30:
            continue
        df, k = separate(s)
        df["gauge_id"] = gid
        D.append(df)
        y = water_years(df, A, k)
        y["gauge_id"] = gid
        Y.append(y)
    D = pd.concat(D, ignore_index=True)
    Y = pd.concat(Y, ignore_index=True)
    D.to_parquet(d / "cwc_baseflow_daily.parquet", index=False)
    Y.to_parquet(d / "cwc_baseflow_years.parquet", index=False)
    print(f"baseflow: {D.gauge_id.nunique()} gauges, {len(Y)} gauge-years ({(Y.coverage >= 0.8).sum()} with "
          f"coverage >= 0.8)")

    # store
    gs = g[g.uid.notna()].rename(columns={"uid": "mws_id"})
    cols = ["gauge_id", "mws_id", "name", "river", "basin", "lon", "lat", "first", "last", "days", "catchment_km2",
            "drainage_km2", "ratio", "flag", "method", "dist_km"] + \
           [c for c in ("dams_up_n", "dams_up_cap_mcm", "share_above_dams", "largest_dam_up") if c in gs]
    gs = gs[cols].assign(first=gs["first"].astype(str), last=gs["last"].astype(str))
    store.write_dataset(gs, "gauge", "static", "cwc", SRC,
                        units={"catchment_km2": "km2", "drainage_km2": "km2", "dams_up_cap_mcm": "million m3",
                               "share_above_dams": "0-1", "dist_km": "km"},
                        notes={"drainage_km2": "raster drainage at the outlet of the gauge's MWS",
                               "flag": "placement: ok (ratio 0.7-1.43), check (0.5-2), poor, or river cell"})
    mws_of = dict(zip(gs.gauge_id, gs.mws_id))
    yy = Y.assign(mws_id=Y.gauge_id.map(mws_of)).dropna(subset=["mws_id"])
    store.write_dataset(yy, "gauge", "annual", "cwcbf", SRC + "; baseflow by Lyne-Hollick (and Eckhardt)",
                        units={"q_mm": "mm", "bf_mm": "mm", "bf_eck_mm": "mm", "dry_bf_mm_day": "mm/day",
                               "postmonsoon_bf_mm": "mm", "q7min_mm_day": "mm/day"},
                        notes={"year": "water year starting in June of this year"})
    dd = D.assign(mws_id=D.gauge_id.map(mws_of)).dropna(subset=["mws_id"])
    store.write_dataset(dd[["gauge_id", "mws_id", "date", "q_m3s", "filled", "bf_lh", "bf_eck"]], "gauge", "daily",
                        "cwc", SRC, units={"q_m3s": "m3/s", "bf_lh": "m3/s", "bf_eck": "m3/s"})
    gd = gauge_downstream(G, gs.sort_values("catchment_km2")[["gauge_id", "mws_id"]].itertuples(index=False))
    m = pd.DataFrame({"mws_id": list(gd)})
    m["gauge_down"] = m.mws_id.map(lambda u: gd[u][0])
    gm = m.mws_id.map(lambda u: gd[u][1])
    acc = G.accumulate(G.area)
    m["gauge_down_catchment_km2"] = gm.map(acc)
    m["share_of_gauge_catchment"] = (m.mws_id.map(G.area) / m.gauge_down_catchment_km2).round(6)
    m = m[m.gauge_down.notna()]
    store.write_dataset(m, "mws", "static", "cwc", SRC,
                        units={"gauge_down_catchment_km2": "km2", "share_of_gauge_catchment": "0-1"},
                        notes={"gauge_down": "first CWC gauge on the MWS's path downstream (its own MWS included)"})


if __name__ == "__main__":
    main()
