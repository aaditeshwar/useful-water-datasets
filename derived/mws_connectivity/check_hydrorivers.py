"""Independent check of the MWS graph: compare each large MWS's drainage area, by the graph and by CoRE's raster,
with HydroRIVERS' upstream area (UPLAND_SKM, from a conditioned DEM) at the MWS outlet. The reach taken is the
nearest one within 1 km of the outlet whose upstream area is at least 100 km2 (no matching on area, so the check does
not lean on either estimate). Reports, per basin, the share of MWS within 0.75-1.25 of HydroRIVERS for each estimate.

    .venv/bin/python derived/mws_connectivity/check_hydrorivers.py [--min-km2 1000]
Output: OUT_DIR/assets/mws_connectivity/check_hydrorivers.parquet and a summary on screen.
"""
import argparse
import math
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

HR_ZIP = "external/hydrorivers/HydroRIVERS_v10_as_shp.zip"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--min-km2", type=float, default=1000.0)
    a = ap.parse_args()
    out = settings.asset_dir("mws_connectivity")
    g = pd.read_parquet(out / "mws_connectivity.parquet",
                        columns=["uid", "outlet_lon", "outlet_lat", "drainage_km2_raster", "drainage_km2_graph",
                                 "source", "bacode"])
    g = g[(g[["drainage_km2_raster", "drainage_km2_graph"]].max(axis=1) >= a.min_km2) & g.outlet_lon.notna()]
    zf = settings.RAW / HR_ZIP
    shp = next(n for n in zipfile.ZipFile(zf).namelist() if n.endswith(".shp"))
    x0, y0, x1, y1 = g.outlet_lon.min(), g.outlet_lat.min(), g.outlet_lon.max(), g.outlet_lat.max()
    hr = pyogrio.read_dataframe(f"/vsizip/{zf}/{shp}", columns=["UPLAND_SKM"], bbox=(x0 - .1, y0 - .1, x1 + .1, y1 + .1))
    hr = hr[hr.UPLAND_SKM >= 100].reset_index(drop=True)
    tree = shapely.STRtree(hr.geometry.values)
    up = np.full(len(g), np.nan)
    for i, (x, y) in enumerate(zip(g.outlet_lon.values, g.outlet_lat.values)):
        kx = 111.32 * math.cos(math.radians(y))
        p = shapely.Point(x, y)
        j, dist = tree.query_nearest(p, max_distance=1.0 / 111.0, return_distance=True)
        if len(j) and dist[0] * kx <= 1.0:
            up[i] = hr.UPLAND_SKM.values[j[0]]
    g["upland_km2_hydrorivers"] = up
    g = g[g.upland_km2_hydrorivers.notna()].copy()
    g["ratio_graph"] = g.drainage_km2_graph / g.upland_km2_hydrorivers
    g["ratio_raster"] = g.drainage_km2_raster / g.upland_km2_hydrorivers
    g.round(4).to_parquet(out / "check_hydrorivers.parquet", index=False)
    band = lambda r: ((r > 0.75) & (r < 1.25)).mean()  # noqa: E731
    print(f"{len(g)} MWS above {a.min_km2:.0f} km2 with a HydroRIVERS reach within 1 km of the outlet")
    print(f"within 0.75-1.25 of HydroRIVERS: graph {band(g.ratio_graph):.3f}, raster {band(g.ratio_raster):.3f}")
    for b, x in g.groupby("bacode"):
        if len(x) >= 50:
            print(f"  {b}: n {len(x)}, graph {band(x.ratio_graph):.3f}, raster {band(x.ratio_raster):.3f}, "
                  f"downstream of a HydroRIVERS link: graph {band(x.ratio_graph[x.source == 'hydrorivers']) if (x.source == 'hydrorivers').any() else float('nan'):.3f}")
    big = g.nlargest(8, "upland_km2_hydrorivers")[["uid", "upland_km2_hydrorivers", "drainage_km2_graph",
                                                    "drainage_km2_raster"]]
    print(big.round(0).to_string(index=False))


if __name__ == "__main__":
    main()
