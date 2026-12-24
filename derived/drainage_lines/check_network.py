"""Read-only checks of CoRE's drainage-line network in a box: bifurcations and loose ends.

Why: recomputing Strahler on CoRE's lines lowers the order of many large rivers (order 10 keeps its order on only 45%
of lines, without any repair). A network walked downstream has one line leaving each node; where CoRE's lines split
(braided channels, islands, distributaries) only one branch is followed and the other restarts as a headwater, and a
line whose end meets no other line cuts the river in two. Both lower the order downstream.

Usage: python derived/drainage_lines/check_network.py --basin 04   (or --bbox x0,y0,x1,y1)
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

LINES = "base_layers/drainage_lines_pan_india.gpkg"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--basin")
    ap.add_argument("--bbox", type=lambda s: tuple(float(v) for v in s.split(",")))
    a = ap.parse_args()
    box = a.bbox
    if a.basin:
        g = pd.read_parquet(settings.asset_dir("mws_connectivity") / "mws_connectivity.parquet",
                            columns=["bacode", "outlet_lon", "outlet_lat"])
        g = g[(g.bacode == a.basin) & g.outlet_lon.notna()]
        box = (g.outlet_lon.min() - 0.1, g.outlet_lat.min() - 0.1, g.outlet_lon.max() + 0.1, g.outlet_lat.max() + 0.1)
    L = pyogrio.read_dataframe(Path(settings.CORE_ROOT) / LINES, layer="drainage_density", bbox=box,
                               columns=["ORDER", "start_node", "end_node"], read_geometry=False)
    print(f"{len(L):,} lines in {tuple(round(v, 2) for v in box)}", flush=True)
    sc = L.start_node.value_counts()
    bif = sc[sc >= 2]
    print(f"nodes with 2 or more lines leaving (bifurcations): {len(bif):,}; lines leaving them: {int(bif.sum()):,}")
    lb = L[L.start_node.isin(bif.index)]
    print("  CoRE ORDER of lines leaving bifurcations:", dict(sorted(Counter(lb.ORDER.astype(int)).items())))
    starts = set(L.start_node)
    loose = L[~L.end_node.isin(starts)]
    print(f"lines whose end meets no other line: {len(loose):,}; by ORDER:",
          dict(sorted(Counter(loose.ORDER.astype(int)).items())))
    ec = L.end_node.value_counts()
    print(f"confluences (nodes where 2+ lines end): {int((ec >= 2).sum()):,}; with 3+: {int((ec >= 3).sum()):,}")
    big = L[L.ORDER >= 8]
    print(f"lines of order >= 8: {len(big):,}; of them leaving a bifurcation: {int(big.start_node.isin(bif.index).sum()):,}; "
          f"ending loose: {int((~big.end_node.isin(starts)).sum()):,}")


if __name__ == "__main__":
    main()
