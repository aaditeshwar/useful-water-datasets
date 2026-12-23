"""Dams on the MWS drainage graph, and per-MWS dam and regulation measures in the CoRE store.

Needs gdw_india.parquet (standardise.py) and the pan-India graph (derived/mws_connectivity/build.py).

Each dam is placed on the MWS whose raster drainage at its outlet best matches the dam's catchment (GDW CATCH_SKM,
else the catchment read off the raster at the dam), among MWS within 5 km on the routing chain (common/graph.py).
Then, per MWS (all of India):
  dams_n, dams_cap_mcm                    dams placed in this MWS and their capacity
  dams_up_n, dams_up_cap_mcm              dams in this MWS or anywhere upstream, and their capacity
  share_above_dams                        share of the area draining to this MWS's outlet that first passes a dam
                                          (a dam is taken to sit at its MWS's outlet)
  largest_dam_up                          name of the largest dam upstream (by capacity)
These are what streamflow users need to judge how regulated a river point is (CWC gauges: dynamic/cwc_discharge).

Output: out/assets/dams_gdw/gdw_india_placed.parquet (each dam with uid, dist_km, drainage_km2, ratio, flag)
        out/assets/dams_gdw/mws_dams.parquet (the per-MWS measures below; read by dynamic/cwc_discharge)
        store mws/static, alias gdw
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.graph import Graph, Placer  # noqa: E402


def mws_measures(G, dams):
    d = dams.dropna(subset=["uid"])
    own_n = d.groupby("uid").size().to_dict()
    own_cap = d.groupby("uid").CAP_MCM.sum().to_dict()
    up_n = G.accumulate(own_n)
    up_cap = G.accumulate(own_cap)
    above, acc = G.area_above(set(own_n))
    # largest dam at or above each MWS: carry the best (capacity, name) down the graph
    best = {u: (-1.0, "") for u in G.down}
    for r in d.itertuples():
        c = r.CAP_MCM if np.isfinite(r.CAP_MCM) else 0.0
        if c > best[r.uid][0]:
            best[r.uid] = (c, str(r.DAM_NAME) if isinstance(r.DAM_NAME, str) else f"GDW {r.GDW_ID}")
    for u in G.order():
        v = G.down[u]
        if v in best and best[u][0] > best[v][0]:
            best[v] = best[u]
    m = pd.DataFrame({"mws_id": list(G.down)})
    m["dams_n"] = m.mws_id.map(own_n).fillna(0).astype("int32")
    m["dams_cap_mcm"] = m.mws_id.map(own_cap).fillna(0.0)
    m["dams_up_n"] = m.mws_id.map(up_n).fillna(0).astype("int32")
    m["dams_up_cap_mcm"] = m.mws_id.map(up_cap).fillna(0.0)
    m["share_above_dams"] = (m.mws_id.map(above) / m.mws_id.map(acc)).fillna(0.0).round(4)
    m["largest_dam_up"] = m.mws_id.map(lambda u: best[u][1])
    return m


def main():
    dams = pd.read_parquet(settings.ASSETS / "dams_gdw" / "gdw_india.parquet")
    G = Graph()
    P = Placer(G)
    pl = P.place(dams.LONG_RIV.values, dams.LAT_RIV.values, dams.CATCH_SKM.values, radius_km=5.0)
    dams = pd.concat([dams.drop(columns="geometry").reset_index(drop=True), pl], axis=1)
    out = settings.asset_dir("dams_gdw") / "gdw_india_placed.parquet"
    dams.to_parquet(out, index=False)
    print(f"dams placed: {dams.uid.notna().sum()} of {len(dams)}; flags {dams.flag.value_counts().to_dict()} -> {out}")
    m = mws_measures(G, dams)
    m.to_parquet(settings.asset_dir("dams_gdw") / "mws_dams.parquet", index=False)
    print(f"MWS with a dam: {(m.dams_n > 0).sum()}; with a dam upstream: {(m.dams_up_n > 0).sum()}; "
          f"median share above dams where any: {m.share_above_dams[m.dams_up_n > 0].median():.2f}")
    store.write_dataset(m, "mws", "static", "gdw", "Global Dam Watch v1.0 (figshare 25988293, CC BY 4.0)",
                        units={"dams_cap_mcm": "million m3", "dams_up_cap_mcm": "million m3", "share_above_dams": "0-1"},
                        notes={"share_above_dams": "share of the drainage area to this MWS's outlet that passes a dam "
                                                   "first; a dam counts as at its MWS's outlet",
                               "dams_up_n": "dams in this MWS or upstream"})


if __name__ == "__main__":
    main()
