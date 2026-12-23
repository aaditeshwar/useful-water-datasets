"""GRRR outlets on the MWS graph, and modelled flow for the MWS they fall in (ungauged rivers), into the CoRE store.

Needs the assets of standardise.py, the graph (derived/mws_connectivity) and the dam measures (static/dams_gdw).

Placement (common/graph.py): GRRR outlets are HydroBASINS level-12 sub-basin outlets with approximate coordinates
(Lehner, "unofficial"). The outlet's catchment is read off CoRE's single-flow raster (largest value within 500 m),
and the outlet goes to the MWS on the routing chain within 5 km whose raster drainage is closest to it (flag ok /
check / poor by the ratio). Where several outlets fall in one MWS, the MWS keeps the one with the ratio nearest 1.

Reliability: GRRR models natural flow without reservoir operation, so an outlet is flagged regulated where more than
30% of its catchment lies above dams, or where dam storage upstream exceeds 10% of its mean annual flow volume
(degree of regulation, Lehner et al. 2011).

Output: out/assets/grrr/grrr_outlets_placed.parquet
        store mws/static     alias grrr  (outlet_id, flag, ratio, catchment_km2, q_mean_m3s, q_dry_m3s, q_mean_mm,
                                          dor_pct, regulated)
        store mws/annual     alias grrr  (q_mean_m3s, q_dry_m3s, q7min_m3s per water year)
        store mws/sub-annual alias grrr  (q_mean_m3s per season)
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.graph import Graph, Placer  # noqa: E402

SRC = "Google Runoff Reanalysis & Reforecast (GRRR), CC-BY-4.0; placed on the CoRE MWS graph"


def main():
    d = settings.ASSETS / "grrr"
    o = pd.read_parquet(d / "grrr_outlets.parquet").drop(columns="geometry")
    G = Graph()
    P = Placer(G)
    pl = P.place(o.lon.values, o.lat.values, None, radius_km=5.0, radii=(500,))
    o = pd.concat([o.reset_index(drop=True), pl], axis=1)
    yrs = pd.read_parquet(d / "grrr_years.parquet")
    full = yrs[yrs.days >= 360]
    clim = full.groupby("gauge_id")[["q_mean_m3s", "q_dry_m3s"]].mean()
    o = o.merge(clim, left_on="gauge_id", right_index=True, how="left")
    o["catchment_km2"] = o.raster_catch_km2
    o["q_mean_mm"] = o.q_mean_m3s * 86.4 * 365.25 / o.catchment_km2  # mm per year over the catchment
    dm = settings.ASSETS / "dams_gdw" / "mws_dams.parquet"
    if dm.exists():
        dams = pd.read_parquet(dm).set_index("mws_id")
        o["share_above_dams"] = o.uid.map(dams.share_above_dams)
        o["dams_up_cap_mcm"] = o.uid.map(dams.dams_up_cap_mcm)
        o["dor_pct"] = 100 * o.dams_up_cap_mcm / (o.q_mean_m3s * 31.5576)  # storage / mean annual flow volume
        o["regulated"] = (o.share_above_dams > 0.3) | (o.dor_pct > 10)
    o.to_parquet(d / "grrr_outlets_placed.parquet", index=False)
    print(f"outlets placed: {o.uid.notna().sum()} of {len(o)}; flags {o.flag.value_counts().to_dict()}; "
          f"regulated {int(o.get('regulated', pd.Series(dtype=bool)).sum())}")
    best = o[o.uid.notna()].assign(score=lambda x: np.abs(np.log(x.ratio))).sort_values("score")
    best = best.drop_duplicates("uid").rename(columns={"uid": "mws_id", "gauge_id": "outlet_id"})
    cols = ["mws_id", "outlet_id", "flag", "ratio", "catchment_km2", "q_mean_m3s", "q_dry_m3s", "q_mean_mm"] + \
        [c for c in ("dor_pct", "regulated") if c in best]
    store.write_dataset(best[cols], "mws", "static", "grrr", SRC,
                        units={"catchment_km2": "km2", "q_mean_m3s": "m3/s", "q_dry_m3s": "m3/s",
                               "q_mean_mm": "mm/year", "dor_pct": "%"},
                        notes={"q_dry_m3s": "mean of January-May flow, years with >= 360 days",
                               "regulated": "share above dams > 0.3 or storage > 10% of mean annual flow: GRRR "
                                            "does not model reservoir operation, so its flow is unreliable here"})
    to_mws = dict(zip(best.outlet_id, best.mws_id))
    y = yrs[yrs.gauge_id.isin(to_mws)].assign(mws_id=lambda x: x.gauge_id.map(to_mws))
    store.write_dataset(y[["mws_id", "year", "q_mean_m3s", "q_dry_m3s", "q7min_m3s", "days"]], "mws", "annual",
                        "grrr", SRC, units={"q_mean_m3s": "m3/s", "q_dry_m3s": "m3/s", "q7min_m3s": "m3/s"})
    s = pd.read_parquet(d / "grrr_seasons.parquet")
    s = s[s.gauge_id.isin(to_mws)].assign(mws_id=lambda x: x.gauge_id.map(to_mws))
    store.write_dataset(s[["mws_id", "year", "season", "date", "q_mean_m3s", "days"]], "mws", "sub-annual", "grrr",
                        SRC, units={"q_mean_m3s": "m3/s"})


if __name__ == "__main__":
    main()
