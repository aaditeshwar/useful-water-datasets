"""Compare the rebuilt stream-order and distance rasters (build.py --step rasters) with CoRE's own layers.

Reads every tile under out/assets/drainage_lines/<tag>/{stream_order,distance}/ and the same window of CoRE's
stream-order and distance-to-upstream-drainage-line rasters (same 30 m grid), on every STEP-th row and column.
Reports, overall and per tile: share of land cells labelled in each; stream order equal where both are labelled;
distance equal (within 1 m), and the median ratio where both are > 0. Writes compare.md beside the tiles.

Usage: python derived/drainage_lines/compare.py --basin 04 [--step 4]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
from common.raster import Mosaic  # noqa: E402

LAYERS = "original/pan_india/drainage_layers"
ORDER = "stream_order_maps_raster_stream_order_map"
DIST = "distance_to_upstream_drainage_lines_map_raster_distance_to_upstream_drainage_line"


def tiles(name):
    base = Path(settings.CORE_ROOT) / LAYERS
    f = sorted(str(p) for p in (base / name).glob("*.tif")) if (base / name).is_dir() else []
    return f or sorted(str(p) for p in base.glob(name + "*.tif"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--basin", required=True)
    ap.add_argument("--step", type=int, default=4)
    a = ap.parse_args()
    out = settings.asset_dir("drainage_lines") / f"basin_{a.basin}"
    mo, md = Mosaic(tiles(ORDER), dtype="float32"), Mosaic(tiles(DIST), dtype="float32")
    cat = Mosaic(sorted(str(p) for p in (Path(settings.CORE_ROOT) / settings.CATCHMENT_RASTER_DIR).glob("*.tif")),
                 dtype="float32")
    k = a.step
    T = dict(land=0, new=0, core=0, both=0, oeq=0, dboth=0, deq=0, dstep=0)
    ratios, rows = [], []
    for f in sorted((out / "stream_order").glob("*.tif")):
        with rasterio.open(f) as s, rasterio.open(out / "distance" / f.name) as d:
            no, nd = s.read(1)[::k, ::k].astype("float32"), d.read(1)[::k, ::k]
            b = s.bounds
        r0, c0 = mo.rc(b.left + mo.rx / 2, b.top - mo.ry / 2)
        h, w = no.shape[0] * k, no.shape[1] * k
        co = mo.read_rc(r0, r0 + h, c0, c0 + w)[0][::k, ::k]
        r0d, c0d = md.rc(b.left + md.rx / 2, b.top - md.ry / 2)
        cd = md.read_rc(r0d, r0d + h, c0d, c0d + w)[0][::k, ::k]
        r0c, c0c = cat.rc(b.left + cat.rx / 2, b.top - cat.ry / 2)
        land = np.isfinite(cat.read_rc(r0c, r0c + h, c0c, c0c + w)[0][::k, ::k])
        nl, cl = land & (no > 0), land & np.isfinite(co) & (co > 0)
        both = nl & cl
        dl = land & (nd >= 0) & np.isfinite(cd) & (cd >= 0)
        t = dict(land=land.sum(), new=nl.sum(), core=cl.sum(), both=both.sum(), oeq=(both & (no == co)).sum(),
                 dboth=dl.sum(), deq=(dl & (np.abs(nd - cd) <= 1)).sum(),
                 dstep=(dl & (np.abs(nd - cd) <= 45)).sum())
        pos = dl & (nd > 0) & (cd > 0)
        if pos.any():
            ratios.append(np.median(nd[pos] / cd[pos]))
        for x in T:
            T[x] += int(t[x])
        rows.append((f.name, t))
    pc = lambda x, y: f"{x / max(y, 1):.1%}"  # noqa: E731
    L = [f"# Rebuilt rasters against CoRE's, basin {a.basin} (every {k}th row and column)", "",
         f"- land cells sampled: {T['land']:,}",
         f"- labelled: rebuilt {pc(T['new'], T['land'])}, CoRE {pc(T['core'], T['land'])}",
         f"- stream order equal where both labelled: {pc(T['oeq'], T['both'])} of {T['both']:,}",
         f"- distance equal within 1 m where both have one: {pc(T['deq'], T['dboth'])} of {T['dboth']:,}; within one "
         f"step (45 m): {pc(T['dstep'], T['dboth'])}; median "
         f"ratio rebuilt/CoRE over tiles {np.median(ratios) if ratios else float('nan'):.3f}", "",
         "| tile | land | labelled rebuilt | labelled CoRE | order equal | distance equal |", "|---|---|---|---|---|---|"]
    for n, t in rows:
        L.append(f"| {n} | {t['land']:,} | {pc(t['new'], t['land'])} | {pc(t['core'], t['land'])} | "
                 f"{pc(t['oeq'], t['both'])} | {pc(t['deq'], t['dboth'])} |")
    (out / "compare.md").write_text("\n".join(L) + "\n")
    print("\n".join(L[:7]), flush=True)


if __name__ == "__main__":
    main()
