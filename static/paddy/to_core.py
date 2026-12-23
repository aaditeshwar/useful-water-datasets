"""Paddy rice area per MWS (all of India) for each map year, into the CoRE store.

Needs out/assets/paddy/paddy_india_<year>.tif (standardise.py). Pixels of value 1, 2, 3 (single, double, triple
rice) are counted per MWS; area = pixels x pixel area at the MWS's latitude (30 m pixels are not equal-area in a
lon/lat grid), share = area / MWS area.

Why it matters: irrigated kharif paddy has about the same ET as rain-fed kharif crops, so ET alone does not show
kharif irrigation where paddy dominates; the paddy share says where to add the paddy irrigation requirement.

Output: out/assets/paddy/mws_paddy.parquet
        store mws/annual (year = map year), alias paddy: area_km2, share, multi_share (two or three rice crops),
        single_km2, double_km2, triple_km2
"""
import argparse
import re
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
    polys = mws_polygons(settings.CORE_ROOT, settings.MWS_FGB)
    lat = shapely.get_y(shapely.centroid(polys.geometry.values))
    rows = []
    for f in sorted((settings.ASSETS / "paddy").glob("paddy_india_*.tif")):
        year = int(re.search(r"(20\d\d)", f.name).group(1))
        z = zonal([str(f)], polys[["uid", "geometry"]], mode="classes", classes=[1, 2, 3], workers=a.workers,
                  window=4096)
        px = pixel_km2(f, lat)
        r = pd.DataFrame({"mws_id": polys.uid, "year": year})
        for c, name in ((1, "single"), (2, "double"), (3, "triple")):
            r[f"{name}_km2"] = z[f"n_{c}"].values * px
        r["area_km2"] = r.single_km2 + r.double_km2 + r.triple_km2
        r["share"] = (r.area_km2 / polys.area_km2.values).clip(upper=1).round(4)
        r["multi_share"] = ((r.double_km2 + r.triple_km2) / polys.area_km2.values).clip(upper=1).round(4)
        print(f"{year}: paddy {r.area_km2.sum():.0f} km2 in {(r.area_km2 > 0).sum()} MWS")
        rows.append(r)
    m = pd.concat(rows, ignore_index=True)
    m.to_parquet(settings.asset_dir("paddy") / "mws_paddy.parquet", index=False)
    store.write_dataset(m, "mws", "annual", "paddy", "Paddy rice of South and Southeast Asia, 30 m (Zhao et al. "
                        "2026, ESSD; Zenodo 21349862)",
                        units={c: "km2" for c in ("area_km2", "single_km2", "double_km2", "triple_km2")} |
                        {"share": "0-1", "multi_share": "0-1"},
                        notes={"share": "paddy area / MWS area", "multi_share": "two or three rice crops a year"})


if __name__ == "__main__":
    main()
