"""Inventory of CoRE's drainage layers on the mount, before the drainage lines are repaired (read only).

    .venv/bin/python derived/drainage_lines/inspect_layers.py [--bbox 73.8,18.4,74.3,18.8] [--depth 4]

1. Finds rasters and vectors under CORE_ROOT whose names suggest stream order, distance, flow direction or drainage,
   and prints their format, grid and value type.
2. Drainage lines (base_layers/drainage_lines_pan_india.gpkg, layer drainage_density) in the test box: fields; whether
   ORDER is Strahler (recomputed on the lines' own start/end nodes) or Shreve; the extraction threshold, read off the
   catchment raster at the first vertex of headwater lines.
3. For each candidate raster, on the box: a flow-direction candidate is tested against the catchment raster in the
   common encodings (ESRI/Whitebox powers of two, GRASS 1-8, TauDEM 1-8): the share of cells whose pointed-to
   neighbour has a larger catchment; a stream-order candidate against the lines' order on the line cells and, off the
   lines, against the order of the line each cell's flow path reaches; a distance candidate against the straight-line
   distance to the nearest line and the flow-path distance down to the line a cell drains into.
Flow paths use the flow-direction raster when one is found, else D8 recovered from the catchment raster (each cell
drains to the neighbour with the smallest catchment above its own).
Output: OUT_DIR/assets/drainage_lines/inventory.md (and the same on screen).
"""
import argparse
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio.features import rasterize
from rasterio.warp import transform_bounds
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
from common.raster import Mosaic  # noqa: E402

LINES = "base_layers/drainage_lines_pan_india.gpkg"
PAT = re.compile(r"stream|order|strahler|dist|flow_?dir|direction|fdr|d8|drain", re.I)
RASTER_EXT = (".tif", ".tiff", ".vrt", ".img")
VECTOR_EXT = (".gpkg", ".fgb", ".geojson", ".shp", ".parquet")
# neighbour offsets (drow, dcol) for each encoding
ENC = {
    "esri": {1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1), 64: (-1, 0), 128: (-1, 1)},
    "whitebox": {1: (-1, 1), 2: (0, 1), 4: (1, 1), 8: (1, 0), 16: (1, -1), 32: (0, -1), 64: (-1, -1), 128: (-1, 0)},
    "grass": {1: (-1, 1), 2: (-1, 0), 3: (-1, -1), 4: (0, -1), 5: (1, -1), 6: (1, 0), 7: (1, 1), 8: (0, 1)},
    "taudem": {1: (0, 1), 2: (-1, 1), 3: (-1, 0), 4: (-1, -1), 5: (0, -1), 6: (1, -1), 7: (1, 0), 8: (1, 1)},
}
NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
OUT = []


def say(s=""):
    print(s, flush=True)
    OUT.append(s)


def find(root, depth):
    hits = defaultdict(list)
    root = Path(root)
    for d, dirs, files in os.walk(root):
        rel = Path(d).relative_to(root)
        if len(rel.parts) >= depth:
            dirs[:] = []
        dirs[:] = [x for x in dirs if not x.startswith(".") and x != "parquet"]
        for f in files:
            p = rel / f
            if PAT.search(str(p)) and f.lower().endswith(RASTER_EXT + VECTOR_EXT):
                hits[str(rel)].append(f)
    return hits


def describe_raster(path):
    with rasterio.open(path) as d:
        return (f"{d.width}x{d.height}, {d.crs.to_string() if d.crs else '?'}, res {d.res[0]:.6g}, "
                f"{d.dtypes[0]}, nodata {d.nodata}, bounds {tuple(round(v, 3) for v in d.bounds)}")


def tiles_of(path):
    p = Path(path)
    if p.is_dir():
        return sorted(str(x) for x in p.glob("*.tif"))
    return [str(p)]


def window(files, bbox):
    """values of a raster (single file or same-grid tiles) on the box, in its own CRS, with its transform"""
    m = Mosaic(files)
    b = transform_bounds("EPSG:4326", m.crs, *bbox) if m.crs and m.crs.to_epsg() != 4326 else bbox
    a, tr = m.read(*b, pad=0)
    return a, tr, m.crs


def recovered_d8(acc):
    """downstream offset index (0-7 into NB, -1 none): the neighbour with the smallest accumulation above own"""
    n, m = acc.shape
    best = np.full((n, m), np.inf)
    idx = np.full((n, m), -1, dtype=np.int8)
    pad = np.pad(acc, 1, constant_values=np.nan)
    for k, (dr, dc) in enumerate(NB):
        v = pad[1 + dr:1 + dr + n, 1 + dc:1 + dc + m]
        ok = (v > acc) & (v < best)
        best[ok], idx[ok] = v[ok], k
    return idx


def d8_from_encoding(fd, enc):
    idx = np.full(fd.shape, -1, dtype=np.int8)
    for code, off in ENC[enc].items():
        idx[fd == code] = NB.index(off)
    return idx


def downstream_index(idx):
    """flat index of each cell's downstream cell (-1 none / outside)"""
    n, m = idx.shape
    r, c = np.indices((n, m))
    dr = np.array([o[0] for o in NB] + [0])[idx]
    dc = np.array([o[1] for o in NB] + [0])[idx]
    rr, cc = r + dr, c + dc
    ok = (idx >= 0) & (rr >= 0) & (rr < n) & (cc >= 0) & (cc < m)
    return np.where(ok, rr * m + cc, -1).ravel()


def follow(dn, acc, seed, step):
    """propagate along flow paths: value of the first seeded cell reached downstream (seed: flat array, NaN = none)
    and the path length to it, by visiting cells from the largest catchment down (downstream cells first)"""
    order = np.argsort(-np.nan_to_num(acc.ravel(), nan=-1))
    val = seed.copy()
    dist = np.where(np.isnan(seed), np.nan, 0.0)
    for i in order:
        if not np.isnan(seed[i]):
            continue
        j = dn[i]
        if j >= 0 and not np.isnan(val[j]):
            val[i] = val[j]
            dist[i] = dist[j] + step[i]
    return val, dist


def strahler_shreve(L):
    nxt = dict(zip(L.end_node, L.index))  # placeholder, replaced below
    starts = defaultdict(list)
    for i, s in zip(L.index, L.start_node):
        starts[s].append(i)
    down = {i: (starts[e][0] if starts.get(e) else None) for i, e in zip(L.index, L.end_node)}
    ups = defaultdict(list)
    for i, j in down.items():
        if j is not None:
            ups[j].append(i)
    st, sh, seen = {}, {}, set()
    order = []
    stack = [i for i in L.index if not ups[i]]
    indeg = {i: len(ups[i]) for i in L.index}
    q = list(stack)
    while q:
        i = q.pop()
        order.append(i)
        j = down[i]
        if j is not None:
            indeg[j] -= 1
            if indeg[j] == 0:
                q.append(j)
    for i in order:
        u = ups[i]
        if not u:
            st[i], sh[i] = 1, 1
        else:
            o = sorted((st[k] for k in u), reverse=True)
            st[i] = o[0] + 1 if len(o) > 1 and o[0] == o[1] else o[0]
            sh[i] = sum(sh[k] for k in u)
    del nxt, seen
    return pd.Series(st), pd.Series(sh), {i for i in L.index if not ups[i]}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bbox", default="73.8,18.4,74.3,18.8")
    ap.add_argument("--depth", type=int, default=4)
    a = ap.parse_args()
    bbox = tuple(float(v) for v in a.bbox.split(","))
    R = Path(settings.CORE_ROOT)
    say(f"# CoRE drainage layers: inventory\n\nCORE_ROOT {R}; test box {bbox}\n\n## 1. Candidate layers\n")
    hits = find(R, a.depth)
    cand = {"flowdir": [], "order": [], "dist": []}
    for d in sorted(hits):
        fs = hits[d]
        ras = [f for f in fs if f.lower().endswith(RASTER_EXT)]
        say(f"- `{d}`: {len(fs)} files" + (f" (e.g. {', '.join(fs[:3])})" if fs else ""))
        if ras:
            try:
                say(f"    - {describe_raster(R / d / ras[0])}")
            except Exception as e:  # noqa: BLE001
                say(f"    - unreadable: {e}")
            key = (d + "/" + ras[0]).lower()
            tgt = str(R / d) if len(ras) > 1 else str(R / d / ras[0])
            if re.search(r"flow_?dir|direction|fdr|d8", key):
                cand["flowdir"].append(tgt)
            elif re.search(r"order|strahler", key):
                cand["order"].append(tgt)
            elif re.search(r"dist", key):
                cand["dist"].append(tgt)
    say(f"\ncandidates: {cand}\n")

    say("## 2. Drainage lines\n")
    info = pyogrio.read_info(R / LINES, layer="drainage_density")
    say(f"fields {list(info['fields'])}; {info['features']} features; {info['geometry_type']}; crs {info['crs']}")
    L = pyogrio.read_dataframe(R / LINES, layer="drainage_density", bbox=bbox)
    L = L.reset_index(drop=True)
    say(f"lines in the box: {len(L)}; ORDER values {L.ORDER.value_counts().sort_index().to_dict()}")
    st, sh, heads = strahler_shreve(L)
    L["strahler"], L["shreve"] = L.index.map(st), L.index.map(sh)
    ok = L.strahler.notna()
    say(f"ORDER = recomputed Strahler on {np.mean(L.ORDER[ok] == L.strahler[ok]):.1%} of lines, "
        f"= Shreve on {np.mean(L.ORDER[ok] == L.shreve[ok]):.1%} (lines cut by the box edge differ)")

    acc, atr, acrs = window(tiles_of(R / settings.CATCHMENT_RASTER_DIR), bbox)
    Lr = L.to_crs(acrs)
    first = [g.coords[0] if g.geom_type == "LineString" else g.geoms[0].coords[0] for g in Lr.geometry]
    inv = ~atr
    vals = []
    for i, (x, y) in enumerate(first):
        if i in heads:
            c, r = inv * (x, y)
            r, c = int(r), int(c)
            if 0 <= r < acc.shape[0] and 0 <= c < acc.shape[1]:
                vals.append(acc[r, c])
    vals = np.array(vals, dtype=float)
    vals = vals[np.isfinite(vals)]
    if len(vals):
        say(f"catchment value at headwater line starts (raster units): min {vals.min():.1f}, 1% "
            f"{np.percentile(vals, 1):.1f}, median {np.median(vals):.1f} (n {len(vals)}); scale "
            f"{settings_scale()} units per km2 -> threshold about {np.percentile(vals, 1) / max(settings_scale(), 1e-9):.3f} km2")

    say("\n## 3. Candidate rasters on the box\n")
    line_id = rasterize(((g, i + 1) for i, g in enumerate(Lr.geometry)), out_shape=acc.shape, transform=atr,
                        fill=0, dtype="int32", all_touched=False)
    on = line_id > 0
    say(f"line cells on the catchment grid: {on.sum()} of {on.size}")
    cell = abs(atr.a) if acrs and acrs.is_projected else abs(atr.a) * 111_320 * np.cos(np.radians(np.mean(bbox[1::2])))
    fdir_idx, fdir_src = None, "recovered from the catchment raster"
    for path in cand["flowdir"]:
        fd, ftr, _ = window(tiles_of(path), bbox)
        if fd.shape != acc.shape:
            say(f"- flow direction `{path}`: grid {fd.shape} differs from the catchment grid {acc.shape}; skipped")
            continue
        say(f"- flow direction `{path}`: values {np.unique(fd[np.isfinite(fd)])[:12]}")
        best = None
        for enc in ENC:
            idx = d8_from_encoding(fd, enc)
            dn = downstream_index(idx)
            have = dn >= 0
            a1 = acc.ravel()
            share = np.mean(a1[dn[have]] > a1[have]) if have.any() else 0
            say(f"    - encoding {enc}: pointed-to neighbour has a larger catchment for {share:.1%} of cells")
            if best is None or share > best[0]:
                best = (share, enc, idx)
        if best and best[0] > 0.95:
            fdir_idx, fdir_src = best[2], f"`{path}`, {best[1]} encoding"
    rec = recovered_d8(acc)
    if fdir_idx is not None:
        agree = np.mean(rec[fdir_idx >= 0] == fdir_idx[fdir_idx >= 0])
        say(f"recovered D8 agrees with the flow-direction raster on {agree:.1%} of cells")
    idx = fdir_idx if fdir_idx is not None else rec
    say(f"flow paths: {fdir_src}")
    dn = downstream_index(idx)
    diag = np.isin(idx, [0, 2, 5, 7]).ravel()
    step = np.where(diag, cell * np.sqrt(2), cell)
    order_of_line = np.concatenate([[np.nan], L.ORDER.values.astype(float)])
    seed_order = np.where(on, order_of_line[line_id], np.nan).ravel()
    reach_order, fpdist = follow(dn, acc, seed_order, step)
    reach_order, fpdist = reach_order.reshape(acc.shape), fpdist.reshape(acc.shape)
    edt = ndimage.distance_transform_edt(~on) * cell
    for path in cand["order"]:
        so, _, _ = window(tiles_of(path), bbox)
        if so.shape != acc.shape:
            say(f"- stream order `{path}`: grid {so.shape} differs; skipped")
            continue
        m_on = on & np.isfinite(so)
        m_off = ~on & np.isfinite(so) & np.isfinite(reach_order)
        say(f"- stream order `{path}`: values {np.unique(so[np.isfinite(so)])[:15]}; on line cells = line ORDER "
            f"{np.mean(so[m_on] == order_of_line[line_id][m_on]):.1%}; off the lines = order of the line the flow path "
            f"reaches {np.mean(so[m_off] == reach_order[m_off]):.1%}; NaN share {np.mean(~np.isfinite(so)):.1%}")
    for path in cand["dist"]:
        ds, _, _ = window(tiles_of(path), bbox)
        if ds.shape != acc.shape:
            say(f"- distance `{path}`: grid {ds.shape} differs; skipped")
            continue
        f = np.isfinite(ds)
        say(f"- distance `{path}`: range {np.nanmin(ds):.4g}-{np.nanmax(ds):.4g}, median {np.nanmedian(ds):.4g}; "
            f"on line cells median {np.nanmedian(ds[on & f]):.4g}")
        near = (~on) & f & (edt <= cell * 1.5)
        v = ds[near]
        say(f"    - cells one step from a line (n {near.sum()}): CoRE value quantiles "
            f"{np.round(np.nanpercentile(v, [5, 25, 50, 75, 95]), 1).tolist()} (one step is {cell:.1f} m, "
            f"diagonal {cell * 2 ** 0.5:.1f} m)")
        st1 = (~on) & f & np.isfinite(fpdist) & (fpdist <= cell * 1.5)
        say(f"    - cells whose recovered flow path reaches a line in one step: CoRE value quantiles "
            f"{np.round(np.nanpercentile(ds[st1], [5, 25, 50, 75, 95]), 1).tolist()}")
        from scipy.stats import spearmanr
        for name, ref in [("straight-line", edt), ("flow-path", fpdist)]:
            mm = f & np.isfinite(ref) & ~on
            if mm.sum() > 100:
                say(f"    - Spearman with {name} distance: {spearmanr(ds[mm], ref[mm]).correlation:.3f}")
        for name, ref in [("straight-line", edt), ("flow-path", fpdist)]:
            mm = f & np.isfinite(ref) & ~on
            if mm.sum() > 100:
                r = np.corrcoef(ds[mm], ref[mm])[0, 1]
                ratio = np.nanmedian(ds[mm] / np.where(ref[mm] > 0, ref[mm], np.nan))
                say(f"    - against {name} distance (m): r {r:.3f}, median ratio {ratio:.3g}")
    out = settings.asset_dir("drainage_lines") / "inventory.md"
    out.write_text("\n".join(OUT) + "\n")
    print("written", out)


def settings_scale():
    meta = settings.asset_dir("mws_connectivity") / "meta.json"
    if meta.exists():
        import json
        return float(json.loads(meta.read_text()).get("raster_units_per_km2", 0) or 0)
    return 0.0


if __name__ == "__main__":
    main()
