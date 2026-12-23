"""Paddy rice maps clipped to India as cloud-optimised GeoTIFFs.

Input : DATA_DIR/raw/external/paddy_ssea/South and Southeast Asia Paddy Rice <year>.tif (fetch.py)
Output: out/assets/paddy/paddy_india_<year>.tif   values as published: 1, 2, 3 = single, double, triple rice

    .venv/bin/python static/paddy/standardise.py [--inspect]
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
from common.rasters_io import clip_to_cog, describe  # noqa: E402


def sources():
    d = settings.RAW / "external/paddy_ssea"
    out = {}
    for p in sorted(d.glob("*Paddy*Rice*.tif")):
        m = re.search(r"(20\d\d)", p.name)
        if m:
            out[int(m.group(1))] = p
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    src = sources()
    print(f"paddy maps: {sorted(src)}")
    for y, p in src.items():
        if a.inspect:
            print(" ", describe(p))
            continue
        shape, dt = clip_to_cog(p, settings.asset_dir("paddy") / f"paddy_india_{y}.tif")
        print(f"paddy_india_{y}.tif {shape} {dt}")


if __name__ == "__main__":
    main()
