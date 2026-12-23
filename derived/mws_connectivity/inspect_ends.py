"""Where do a basin's large chains end? Read-only report on the built graph (mws_connectivity.parquet).

    .venv/bin/python derived/mws_connectivity/inspect_ends.py --basin 2A [--top 25]

Prints: the basin's MWS with no downstream MWS (end pit / off_mws), largest graph drainage first, with the outlet
and the walk's end point; the raster tile each end point falls in, its distance to the tile's edges (a break at a
tile seam ends within a few cells of an edge); and the MWS with the largest raster drainage, to see where the raster
itself stops accumulating.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--basin", default="2A")
    ap.add_argument("--top", type=int, default=25)
    a = ap.parse_args()
    G = pd.read_parquet(settings.ASSETS / "mws_connectivity" / "mws_connectivity.parquet")
    b = G[G.bacode.astype(str) == a.basin]
    tiles = []
    for f in sorted((settings.CORE_ROOT / settings.CATCHMENT_RASTER_DIR).glob("*.tif")):
        with rasterio.open(f) as d:
            tiles.append((f.name, d.bounds, d.res[0]))

    def tile_of(x, y):
        for n, bd, r in tiles:
            if bd.left <= x < bd.right and bd.bottom < y <= bd.top:
                edge = min(x - bd.left, bd.right - x, y - bd.bottom, bd.top - y) / r
                return n, round(edge)
        return "none", None
    ends = b[b.downstream.fillna("") == ""].sort_values("drainage_km2_graph", ascending=False).head(a.top).copy()
    ends[["end_tile", "cells_to_tile_edge"]] = [tile_of(x, y) if pd.notna(x) else ("", None)
                                                 for x, y in zip(ends.end_lon, ends.end_lat)]
    pd.set_option("display.width", 250)
    print(f"basin {a.basin}: {len(b)} MWS, {int((b.downstream.fillna('') == '').sum())} chain ends; "
          f"sum of MWS areas {b.area_km2.sum():.0f} km2")
    print("\nchain ends, largest graph drainage first:")
    print(ends[["uid", "end", "drainage_km2_graph", "drainage_km2_raster", "outlet_lon", "outlet_lat", "end_lon",
                "end_lat", "steps", "gap_cells", "end_tile", "cells_to_tile_edge"]].round(3).to_string(index=False))
    print("\nlargest raster drainage in the basin:")
    print(b.sort_values("drainage_km2_raster", ascending=False).head(10)[
        ["uid", "drainage_km2_raster", "drainage_km2_graph", "downstream", "end", "outlet_lon", "outlet_lat"]
    ].round(3).to_string(index=False))
    print("\nraster tiles:", [(n, tuple(round(v, 3) for v in bd)) for n, bd, _ in tiles])


if __name__ == "__main__":
    main()
