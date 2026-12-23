"""Sugarcane area per MWS (all of India) into the CoRE store.

Reads the COG tiles in out/assets/sugarcane (standardise.py), or the zip in place if they are not there. Pixels of
value 1 are counted per MWS; area = pixels x pixel area at the MWS's latitude; share = area / MWS area.

Why: sugarcane is irrigated in every season, so its share of an MWS (and of LULC's triple / perennial class) says
how much of that class draws water in rabi and zaid, from pixels instead of district statistics.

Output: out/assets/sugarcane/mws_sugarcane.parquet
        store mws/static, alias cane: area_km2, share (map of 2019-2022)
"""
import argparse
import sys
from pathlib import Path

import pandas as pd
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.pixels import pixel_km2  # noqa: E402
from common.zonal import mws_polygons, zonal  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workers", type=int, default=settings.WORKERS)
    a = ap.parse_args()
    t = sorted(str(p) for p in (settings.ASSETS / "sugarcane").glob("*.tif"))
    if not t:
        sys.path.insert(0, str(Path(__file__).parent))
        from standardise import tiles
        t = tiles()
    polys = mws_polygons(settings.CORE_ROOT, settings.MWS_FGB)
    z = zonal(t, polys[["uid", "geometry"]], mode="classes", classes=[1], workers=a.workers, window=4096)
    lat = shapely.get_y(shapely.centroid(polys.geometry.values))
    m = pd.DataFrame({"mws_id": polys.uid, "area_km2": z["n_1"].values * pixel_km2(t[0], lat)})
    m["share"] = (m.area_km2 / polys.area_km2.values).clip(upper=1).round(4)
    m.to_parquet(settings.asset_dir("sugarcane") / "mws_sugarcane.parquet", index=False)
    print(f"sugarcane {m.area_km2.sum():.0f} km2 in {(m.area_km2 > 0).sum()} MWS")
    store.write_dataset(m, "mws", "static", "cane", "Sugarcane map of India, 10 m, 2019-2022 (Di Tommaso et al. "
                        "2024, ESSD; Zenodo 10871164)", units={"area_km2": "km2", "share": "0-1"})


if __name__ == "__main__":
    main()
