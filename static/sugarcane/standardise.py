"""Sugarcane map of India as cloud-optimised GeoTIFF tiles (the 21 Earth Engine export tiles, unchanged in value).

Input : DATA_DIR/raw/external/sugarcane_gedi/india_GEDIS2_v1.zip (read in place through /vsizip/)
Output: out/assets/sugarcane/<tile>.tif   1 = sugarcane (2019-2022), as published

    .venv/bin/python static/sugarcane/standardise.py [--inspect]
"""
import argparse
import sys
import zipfile
from pathlib import Path

import rasterio
from rasterio.shutil import copy as rio_copy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
from common.rasters_io import describe  # noqa: E402

ZIP = "external/sugarcane_gedi/india_GEDIS2_v1.zip"


def tiles():
    z = settings.RAW / ZIP
    return [f"/vsizip/{z}/{n}" for n in zipfile.ZipFile(z).namelist() if n.endswith(".tif")]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    t = tiles()
    print(f"{len(t)} tiles in the zip")
    if a.inspect:
        print(" ", describe(t[0]))
        return
    out = settings.asset_dir("sugarcane")
    for k, p in enumerate(t):
        dest = out / Path(p).name
        if dest.exists():
            continue
        rio_copy(p, dest, driver="COG", compress="deflate", BLOCKSIZE=512)
        print(f"  {k + 1}/{len(t)} {dest.name}", flush=True)


if __name__ == "__main__":
    main()
