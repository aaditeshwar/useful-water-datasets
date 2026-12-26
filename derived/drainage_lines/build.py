"""Repair CoRE's drainage lines so that they agree with the MWS drainage graph (derived/mws_connectivity), recompute
stream order, and (step rasters) the stream-order and distance-to-drainage-line rasters on the repaired lines.

Why: CoRE's lines (base_layers/drainage_lines_pan_india.gpkg, layer drainage_density; GRASS r.stream.extract output,
ORDER = Strahler) are a clean directed tree, but they fall in gaps between MWS, zig-zag along rivers that form MWS
boundaries, and stop where the catchment raster stops (the pits on the Ganga plain), so they cannot be read as MWS
connectivity and their order does not grow through those confluences. The graph has none of these problems; this
makes the lines agree with it by construction (inventory: derived/drainage_lines/inspect_layers.py).

Steps (--step; each reuses the previous one's output):
  lines   1. Split the lines at MWS outlets: each MWS outlet (mws_outlets.parquet: the cell of largest catchment in
             the MWS) is projected onto the nearest line within SNAP_CELLS cells and the line is cut there, so the
             outlet becomes a node.
          2. Assign: a line belongs to the MWS whose outlet it reaches first going downstream (lines that reach no
             outlet: the MWS polygon holding their midpoint). This settles gaps and boundary zig-zags whatever the
             polygons do.
          3. Repair: from each MWS outlet node the lines are followed downstream to the next outlet node; where they
             end (a pit, the coast) or never reach one, and the graph names a downstream MWS, a connector line is added
             from the end node to that MWS's outlet node (repair = the graph link's source: raster_walk, hydrorivers,
             core_fallback). Where lines and graph both reach an outlet and disagree, the lines are kept and the case
             is counted.
          4. Order: Strahler and Shreve recomputed on the repaired tree; CoRE's ORDER kept as order_core. Drainage
             area at each line's lower end: the catchment raster there, plus the graph drainage carried in by any
             connector upstream.
  rasters Stream order and flow-path distance to the drainage line, per pixel (CoRE's definition, found by the
          inventory: steps of 30 m and 42.43 m along single-flow directions down to the line the pixel drains into).
          Flow direction is recovered from the catchment raster (no flow-direction raster on the mount): each cell
          drains to the neighbour with the smallest catchment above its own. Labels are carried up the flow
          directions by pointer doubling, window by window with a halo.
  store   Per MWS (alias dline): line length, drainage density, highest order, order at the outlet.

    .venv/bin/python derived/drainage_lines/build.py --basin 04            # Krishna (lines, rasters, store)
    .venv/bin/python derived/drainage_lines/build.py --basin 04 --step lines
    .venv/bin/python derived/drainage_lines/build.py --basin all --step lines   # every basin in turn (resumable)
    .venv/bin/python derived/drainage_lines/build.py --basin all --step store   # all basins, one store write
    .venv/bin/python derived/drainage_lines/build.py --bbox 83.5,25.0,88.5,26.5 --step lines   # a test box

Outputs (OUT_DIR/assets/drainage_lines/<tag>/, tag = basin_<code>, bbox or india):
  lines.parquet        GeoParquet: line_id, cat (CoRE), mws_uid, strahler, shreve, order_core, repair, drainage_km2,
                       start_node, end_node, length_km
  repairs.csv          one row per MWS outlet: lines' next outlet, graph downstream, outcome (outcome_after: after
                       the graph-walk repair)
  superseded.parquet   CoRE lines taken out of the network where the graph's path replaced them
  summary.txt          counts and checks
  stream_order/*.tif, distance/*.tif   COG tiles on the catchment raster's grid
"""
import argparse
import os
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import shapely
from shapely.ops import substring

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.raster import Mosaic  # noqa: E402

LINES = "base_layers/drainage_lines_pan_india.gpkg"
CELL_DEG = 0.000269495  # catchment raster cell (EPSG:4326)
SNAP_CELLS = 2.5
STEP_STRAIGHT, STEP_DIAG = 30.0, 42.43  # CoRE's distance raster uses nominal 30 m steps
NB = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
LOG = []


def log(*a):
    s = time.strftime("[%H:%M:%S] ") + " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.append(s)


def node_key(x, y):
    return f"{x:.7f},{y:.7f}"


def load(a):
    con = settings.asset_dir("mws_connectivity")
    g = pd.read_parquet(con / "mws_connectivity.parquet",
                        columns=["uid", "downstream", "source", "end", "outlet_lon", "outlet_lat", "area_km2",
                                 "drainage_km2_raster", "drainage_km2_graph", "bacode"])
    if a.basin:
        g = g[g.bacode == a.basin]
    if a.bbox:
        x0, y0, x1, y1 = a.bbox
        g = g[g.outlet_lon.between(x0, x1) & g.outlet_lat.between(y0, y1)]
    g = g[g.outlet_lon.notna()].reset_index(drop=True)
    box = a.bbox or (g.outlet_lon.min() - 0.1, g.outlet_lat.min() - 0.1, g.outlet_lon.max() + 0.1,
                     g.outlet_lat.max() + 0.1)
    L = pyogrio.read_dataframe(Path(settings.CORE_ROOT) / LINES, layer="drainage_density", bbox=box,
                               columns=["ORDER", "cat", "start_node", "end_node"])
    L = L[L.geometry.geom_type == "LineString"].reset_index(drop=True)
    log(f"{len(g)} MWS, {len(L)} drainage lines in {tuple(round(v, 2) for v in box)}")
    return g, L, box


def split_at_outlets(g, L):
    """cut each line at the outlets that fall on it; returns the new line table and {node: uid} of outlet nodes"""
    tree = shapely.STRtree(L.geometry.values)
    pts = shapely.points(g.outlet_lon.values, g.outlet_lat.values)
    idx_p, idx_l = tree.query(pts, predicate="dwithin", distance=SNAP_CELLS * CELL_DEG)
    best = {}
    if len(idx_p):
        # among the lines near an outlet, take the one whose catchment at the nearest point matches the outlet's (the
        # outlet is the largest-catchment cell of its MWS): near confluences the nearest line is often the other river
        m = Mosaic(sorted(str(p) for p in (Path(settings.CORE_ROOT) / settings.CATCHMENT_RASTER_DIR).glob("*.tif")))
        scale = float(json.loads((settings.asset_dir("mws_connectivity") / "meta.json").read_text())["raster_units_per_km2"])
        d = shapely.distance(pts[idx_p], L.geometry.values[idx_l])
        near = shapely.line_interpolate_point(L.geometry.values[idx_l],
                                              shapely.line_locate_point(L.geometry.values[idx_l], pts[idx_p]))
        nx, ny = shapely.get_x(near), shapely.get_y(near)
        rr = np.floor((m.Y0 - ny) / m.ry).astype(np.int64)
        cc = np.floor((nx - m.X0) / m.rx).astype(np.int64)
        acc_c = np.full(len(idx_p), np.nan)
        for (br, bc), ix in pd.DataFrame({"br": rr // 512, "bc": cc // 512, "i": np.arange(len(idx_p))}).groupby(
                ["br", "bc"]).i:
            blk, _ = m.read_rc(br * 512 - 1, br * 512 + 513, bc * 512 - 1, bc * 512 + 513)
            i_ = ix.values
            r_, c_ = rr[i_] - br * 512 + 1, cc[i_] - bc * 512 + 1
            win = np.stack([blk[r_ + dr, c_ + dc] for dr in (-1, 0, 1) for dc in (-1, 0, 1)])
            acc_c[i_] = np.nanmax(win, axis=0)  # the projected point can be a cell off the channel
        target = g.drainage_km2_raster.values[idx_p] * scale
        miss = np.abs(np.log(np.maximum(acc_c, 0.01) / np.maximum(target, 0.01)))
        miss = np.where(np.isfinite(miss), miss, 99.0)
        ordr = np.nan_to_num(L.ORDER.values[idx_l].astype(float))
        for p, l_, dd, mm, oo in zip(idx_p, idx_l, d, miss, ordr):
            # lines whose catchment is within a factor 2 of the outlet's: the highest Strahler order wins (below a
            # confluence the main stem has the higher order than the streams that join it), then the closest
            # catchment, then the nearest; lines further off in catchment come after all of these
            ok2 = mm <= np.log(2.0)
            key = (0, -oo, round(mm, 2), dd) if ok2 else (1, 0.0, round(mm, 2), dd)
            if p not in best or key < best[p][1]:
                best[p] = (l_, key)
    cuts = defaultdict(list)
    for p, (l_, _) in best.items():
        geom = L.geometry.values[l_]
        cuts[l_].append((geom.project(pts[p]), g.uid.values[p]))
    rows, outlet_node = [], {}
    for k in range(len(L)):
        geom, s_node, e_node = L.geometry.values[k], L.start_node.values[k], L.end_node.values[k]
        base = dict(cat=L.cat.values[k], order_core=L.ORDER.values[k])
        if k not in cuts:
            rows.append(dict(base, geometry=geom, start_node=s_node, end_node=e_node))
            continue
        length = geom.length
        prev_d, prev_node = 0.0, s_node
        for d, uid in sorted(cuts[k]):
            if d - prev_d < 1e-9 and prev_d > 0:  # a second outlet at the same point: same node
                outlet_node.setdefault(prev_node, uid)
                continue
            if d >= length - 1e-12:  # outlet at the line's end: the end node is the outlet
                outlet_node[e_node] = outlet_node.get(e_node, uid)
                continue
            if d <= 1e-12:
                outlet_node[s_node] = outlet_node.get(s_node, uid)
                continue
            p = geom.interpolate(d)
            nk = node_key(p.x, p.y)
            rows.append(dict(base, geometry=substring(geom, prev_d, d), start_node=prev_node, end_node=nk))
            outlet_node[nk] = uid
            prev_d, prev_node = d, nk
        rows.append(dict(base, geometry=substring(geom, prev_d, length), start_node=prev_node, end_node=e_node))
    S = pd.DataFrame(rows)
    S = S[(S.start_node != S.end_node) & (shapely.length(S.geometry.values) > 0)].reset_index(drop=True)
    log(f"outlets on a line: {len(best)} of {len(g)} MWS; lines after splitting: {len(S)}")
    return S, outlet_node


def topo(S):
    starts = defaultdict(list)
    for i, s in enumerate(S.start_node.values):
        starts[s].append(i)
    down = np.array([next((j for j in starts.get(e, []) if j != i), -1) for i, e in enumerate(S.end_node.values)])
    return down


def assign(S, down, outlet_node, g):
    """owner of each line: the MWS whose outlet node the line reaches first going downstream"""
    n = len(S)
    owner = np.array([outlet_node.get(e, "") for e in S.end_node.values], dtype=object)
    ups = defaultdict(list)
    for i, j in enumerate(down):
        if j >= 0:
            ups[j].append(i)
    # from the mouths upstream: a line without its own outlet takes its downstream line's owner
    stack = [i for i in range(n) if down[i] < 0]
    while stack:
        j = stack.pop()
        for i in ups[j]:
            if not owner[i]:
                owner[i] = owner[j]
            stack.append(i)
    miss = owner == ""
    fgb = Path(settings.CORE_ROOT) / settings.MWS_FGB
    if miss.any() and not fgb.exists():
        log(f"WARNING: {fgb} not found; {miss.sum()} lines that reach no outlet stay unassigned")
    if miss.any() and fgb.exists():  # lines that reach no outlet: the MWS polygon holding the midpoint
        poly = pyogrio.read_dataframe(Path(settings.CORE_ROOT) / settings.MWS_FGB, columns=["uid"],
                                      bbox=tuple(shapely.total_bounds(S.geometry.values[miss])))
        poly["uid"] = poly.uid.astype(str)
        poly = poly[poly.uid.isin(set(g.uid))].to_crs("EPSG:4326")
        mids = shapely.line_interpolate_point(S.geometry.values[miss], 0.5, normalized=True)
        t = shapely.STRtree(poly.geometry.values)
        ip, ig = t.query(mids, predicate="within")
        m_idx = np.flatnonzero(miss)
        owner[m_idx[ip]] = poly.uid.values[ig]
    log(f"lines owned via an outlet: {np.mean(~miss):.1%}; by polygon: "
        f"{np.mean(owner[miss] != '') if miss.any() else 0:.1%} of the rest")
    return owner


def next_outlet(start_line, down, S, outlet_node, limit=200000):
    """from a line, follow downstream to the first line whose end node is an outlet; returns (uid or '', end node)"""
    i, k = start_line, 0
    while i >= 0 and k < limit:
        e = S.end_node.values[i]
        if e in outlet_node:
            return outlet_node[e], e
        if down[i] < 0:
            return "", e
        i, k = down[i], k + 1
    return "", S.end_node.values[i] if i >= 0 else ""


def reaches(start_lines, node, down, S, limit=200000):
    """True if following the lines downstream from any of start_lines passes through `node` (start or end)"""
    sn, en = S.start_node.values, S.end_node.values
    for j in start_lines:
        k = 0
        while j >= 0 and k < limit:
            if sn[j] == node or en[j] == node:
                return True
            j, k = down[j], k + 1
    return False


def repair(S, down, outlet_node, g):
    node_of = {u: n for n, u in outlet_node.items()}
    xy = {n: tuple(float(v) for v in n.split(",")) for n in node_of.values()}
    starts = defaultdict(list)
    for i, s in enumerate(S.start_node.values):
        starts[s].append(i)
    gd = dict(zip(g.uid, g.downstream.fillna("")))
    src = dict(zip(g.uid, g.source.fillna("")))
    rows, conns = [], []
    for u, n in node_of.items():
        v_graph = gd.get(u, "")
        first = starts.get(n, [])
        if first:
            v_lines, end = next_outlet(first[0], down, S, outlet_node)
        else:  # the outlet node is the end of the network
            v_lines, end = "", n
        if v_lines == v_graph and v_lines:  # (both empty is "both end" below; caught by a test, 2026-12-25)
            outcome = "agree"
        elif not v_lines and v_graph and v_graph in node_of and \
                reaches(starts.get(node_of[v_graph], []), end, down, S):
            # the target's own lines already flow down to this end (the MWS joins its river just below the target's
            # outlet): a connector back up to the target would close a ring (2026-12-25: 9 rings, 203 lines, in the
            # Krishna; one at the Ganga box edge)
            outcome = "joins just below the target's outlet"
        elif not v_lines and v_graph and v_graph in node_of:
            outcome = "connector"
            ex, ey = (float(v) for v in end.split(","))
            tx, ty = xy[node_of[v_graph]]
            conns.append(dict(cat=-1, order_core=np.nan, geometry=shapely.LineString([(ex, ey), (tx, ty)]),
                              start_node=end, end_node=node_of[v_graph], repair=src.get(u, "graph") or "graph",
                              mws_uid=u, carry_uid=u))
        elif not v_lines and not v_graph:
            outcome = "both end"
        elif v_lines and not v_graph:
            outcome = "lines continue, graph ends"
        elif not v_lines:
            outcome = "graph target has no outlet on a line"
        else:
            outcome = "disagree (lines kept)"
        rows.append(dict(uid=u, lines_next=v_lines, graph_next=v_graph, graph_source=src.get(u, ""), outcome=outcome))
    R = pd.DataFrame(rows)

    def chain(x, n=400):
        out = []
        while x and len(out) < n:
            out.append(x)
            x = gd.get(x, "")
        return out
    dis = R.outcome == "disagree (lines kept)"
    kinds = []
    for r in R[dis].itertuples():
        below_graph = chain(r.graph_next)
        below_lines = chain(r.lines_next)
        if r.lines_next in below_graph:
            kinds.append("lines skip the graph's next MWS (reach one further down)")
        elif r.graph_next in below_lines:
            kinds.append("lines reach an MWS the graph puts above the graph's next MWS")
        elif set(below_graph[:50]) & set(below_lines[:50]):
            kinds.append("lines and graph rejoin further down (side branch)")
        else:
            kinds.append("lines go to another river")
    R.loc[dis, "outcome_detail"] = kinds
    if dis.any():
        log("disagreements: " + json.dumps(pd.Series(kinds).value_counts().to_dict()))
    # an end node can be reached from several MWS: keep one connector per end node
    C = pd.DataFrame(conns).drop_duplicates("start_node") if conns else pd.DataFrame()
    log("outlet outcomes: " + json.dumps(R.outcome.value_counts().to_dict()))
    return R, C


WALK_MAX_STEPS, WALK_JUMP = 50000, 30
WALK_MAX_ORDER = 0  # set by --walk-max-order: outlets on larger rivers keep CoRE's lines (0 = no limit)


class _Cells:
    """catchment raster values by global cell, read in 256-cell blocks"""

    def __init__(self, m):
        self.m, self.b = m, {}

    def val(self, r, c):
        k = (r // 256, c // 256)
        if k not in self.b:
            if len(self.b) > 3000:
                self.b.clear()
            self.b[k] = self.m.read_rc(k[0] * 256, k[0] * 256 + 256, k[1] * 256, k[1] * 256 + 256)[0]
        return self.b[k][r - k[0] * 256, c - k[1] * 256]


def graph_walk_repair(S, down, outlet_node, g, R):
    """Option 2 (agreed 2026-12-24): where the lines from an MWS outlet reach another MWS than the graph names, the
    graph's own path replaces them. From the outlet, walk the catchment raster as the graph did (the neighbour
    carrying most water, within 3 cells; across a pit to the nearest cell carrying more, within 30) until the walk
    meets a line owned by the graph's downstream MWS; that walk becomes a line (repair = graph_walk), joined to the
    line it meets. The old way out of the outlet is superseded: each line below the outlet whose inflow all came by
    that way (no other stream joins it) is taken out of the network and written to superseded.parquet."""
    m = Mosaic(sorted(str(p) for p in (Path(settings.CORE_ROOT) / settings.CATCHMENT_RASTER_DIR).glob("*.tif")))
    scale = float(json.loads((settings.asset_dir("mws_connectivity") / "meta.json").read_text())["raster_units_per_km2"])
    V = _Cells(m)
    node_of = {u: n for n, u in outlet_node.items()}
    gd = dict(zip(g.uid, g.downstream.fillna("")))
    outv = dict(zip(g.uid, g.drainage_km2_raster.fillna(0) * scale))
    owner = S.mws_uid.values
    starts, ups = defaultdict(list), defaultdict(list)
    for i, s_ in enumerate(S.start_node.values):
        starts[s_].append(i)
    for i, j in enumerate(down):
        if j >= 0:
            ups[j].append(i)
    todo = R.loc[R.outcome == "disagree (lines kept)", "uid"].tolist()
    chains = {}
    for u in todo:
        first = starts.get(node_of[u], [])
        if not first:
            continue
        ch, j = [first[0]], down[first[0]]
        # stop at the next outlet node: the line leaving another MWS's outlet is that MWS's way out, keep it
        while j >= 0 and all(k in ch for k in ups[j]) and S.start_node.values[j] not in outlet_node \
                and len(ch) < 100000:
            ch.append(j)
            j = down[j]
        chains[u] = ch
    cand = set().union(*chains.values()) if chains else set()
    tree = shapely.STRtree(S.geometry.values)
    joins, conns, sup, fail = defaultdict(list), [], set(), defaultdict(int)
    vlines = defaultdict(list)
    for k_, o_ in enumerate(owner):
        if o_ and k_ not in cand:
            vlines[o_].append(k_)
    fails = []
    for u in todo:
        v = gd.get(u, "")
        # an MWS without drainage lines (small or headwater) cannot be met: walk on to the first MWS below it, on the
        # graph, that owns lines (up to 5 hops); the walk then passes through the line-less ones as the graph does
        hops = 0
        while v and not vlines.get(v) and hops < 5:
            v, hops = gd.get(v, ""), hops + 1
        o_out = float(np.nan_to_num(S.order_core.values[chains[u][0]])) if u in chains else 0.0
        if WALK_MAX_ORDER and o_out > WALK_MAX_ORDER:
            fail[f"outflow is a river of order > {WALK_MAX_ORDER}: lines kept"] += 1
            continue
        if u not in chains or not v:
            fail["no outflow line"] += 1
            continue
        x0, y0 = (float(t) for t in node_of[u].split(","))
        r, c = m.rc(x0, y0)
        cur, lim = V.val(r, c), outv.get(v, 0) * 1.02 + 1
        pts, hit, ring = [(x0, y0)], None, False
        for _ in range(WALK_MAX_STEPS):
            if not np.isfinite(cur):
                break
            best, br, bc = cur, None, None
            for rad in (1, 2, 3):
                for dr in range(-rad, rad + 1):
                    for dc in range(-rad, rad + 1):
                        if max(abs(dr), abs(dc)) == rad:
                            vv = V.val(r + dr, c + dc)
                            if vv > best:
                                best, br, bc = vv, r + dr, c + dc
                if br is not None:
                    break
            if br is None:
                win, _ = m.read_rc(r - WALK_JUMP, r + WALK_JUMP + 1, c - WALK_JUMP, c + WALK_JUMP + 1)
                ok = np.where(np.isfinite(win) & (win > cur))
                if not len(ok[0]):
                    break
                k = int(np.argmin((ok[0] - WALK_JUMP) ** 2 + (ok[1] - WALK_JUMP) ** 2))
                br, bc, best = r + ok[0][k] - WALK_JUMP, c + ok[1][k] - WALK_JUMP, win[ok[0][k], ok[1][k]]
            r, c, cur = br, bc, best
            if cur > lim:
                break  # past the graph's next outlet without meeting its lines
            x, y = m.xy(r, c)
            pts.append((x, y))
            # lines and the raster can route a cell or two apart: search as wide as the outlet snapping does
            near = tree.query(shapely.Point(x, y), predicate="dwithin", distance=SNAP_CELLS * CELL_DEG)
            near = [k for k in near if owner[k] == v and k not in cand]
            if near:
                # join only a line at least as large as the one that left the outlet (CoRE Strahler order), so a
                # tributary beside the main river never takes the river; among those the highest order, then the
                # nearest. (A catchment test misfires near confluences: the 3x3 maximum reads the main river.)
                p = shapely.Point(x, y)
                o_u = float(np.nan_to_num(S.order_core.values[chains[u][0]]))
                best_k, best_key = None, None
                for k in near:
                    o_k = float(np.nan_to_num(S.order_core.values[k]))
                    if o_k < o_u:
                        continue
                    key = (-o_k, S.geometry.values[k].distance(p))
                    if best_key is None or key < best_key:
                        best_k, best_key = k, key
                if best_k is not None and reaches([best_k], node_of[u], down, S):
                    # the line met flows down to this MWS's own outlet: joining it would close a ring
                    fail["met line flows back to the outlet (ring)"] += 1
                    ring = True
                    break
                if best_k is not None:
                    hit = best_k
                    break
        if hit is None and ring:
            continue
        if hit is None:
            why = ("walk passed the graph's next outlet without meeting its lines" if np.isfinite(cur) and cur > lim
                   else "walk ended in a pit or off the raster")
            fail[why] += 1
            # for diagnosis: how near the walk came to the next MWS's lines, and how many lines that MWS owns
            path = shapely.LineString(pts) if len(pts) > 1 else shapely.Point(pts[0])
            vl = vlines.get(v, [])
            dmin = min((path.distance(S.geometry.values[k_]) for k_ in vl[:5000]), default=np.nan)
            fails.append(dict(uid=u, graph_next=v, why=why, steps=len(pts), v_lines=len(vl),
                              v_lines_in_chains=sum(1 for k_ in range(len(S)) if False),
                              nearest_cells=dmin / CELL_DEG if np.isfinite(dmin) else np.nan,
                              walk_end_value=cur, v_outlet_value=outv.get(v, np.nan),
                              end_lon=pts[-1][0], end_lat=pts[-1][1]))
            continue
        gk = S.geometry.values[hit]
        d = gk.project(shapely.Point(pts[-1]))
        jp = gk.interpolate(d)
        joins[hit].append(d)
        pts[-1] = (jp.x, jp.y)
        conns.append(dict(u=u, hit=hit, d=d, pts=pts, target=v, hops=hops))
        sup.update(chains[u])
    # split the lines that walks join, at the join points
    rows, node_at = [], {}
    keep = [k for k in range(len(S)) if k not in sup]
    cols = [c_ for c_ in S.columns if c_ not in ("geometry", "start_node", "end_node")]
    for k in keep:
        base = {c_: S[c_].values[k] for c_ in cols}
        geom, s_node, e_node = S.geometry.values[k], S.start_node.values[k], S.end_node.values[k]
        if k not in joins:
            rows.append(dict(base, geometry=geom, start_node=s_node, end_node=e_node))
            continue
        length, prev_d, prev_node = geom.length, 0.0, s_node
        for d in sorted(set(joins[k])):
            if d <= 1e-12:
                node_at[(k, d)] = s_node
                continue
            if d >= length - 1e-12:
                node_at[(k, d)] = e_node
                continue
            if d - prev_d < 1e-12:
                node_at[(k, d)] = prev_node
                continue
            p = geom.interpolate(d)
            nk = node_key(p.x, p.y)
            rows.append(dict(base, geometry=substring(geom, prev_d, d), start_node=prev_node, end_node=nk))
            node_at[(k, d)] = nk
            prev_d, prev_node = d, nk
        rows.append(dict(base, geometry=substring(geom, prev_d, length), start_node=prev_node, end_node=e_node))
    for cn in conns:
        geom = shapely.LineString(cn["pts"]) if len(cn["pts"]) > 1 else None
        if geom is None or geom.length == 0:
            continue
        rows.append(dict({c_: (np.nan if S[c_].dtype.kind == "f" else ("" if S[c_].dtype == object else -1))
                          for c_ in cols}, geometry=geom, start_node=node_of[cn["u"]],
                         end_node=node_at[(cn["hit"], cn["d"])], repair="graph_walk", mws_uid=cn["u"],
                         cat=-1))
    N = pd.DataFrame(rows)
    N = N[(N.start_node != N.end_node) & (shapely.length(N.geometry.values) > 0)].reset_index(drop=True)
    Sup = S.iloc[sorted(sup)].copy()
    Sup["repair"] = "superseded"
    log(f"graph-walk repair: {len(conns)} of {len(todo)} disagreeing outlets rerouted; {len(Sup)} CoRE lines "
        f"superseded ({shapely.length(Sup.geometry.values).sum() * 111:.0f} km, about); not rerouted: "
        f"{json.dumps(dict(fail))}")
    graph_walk_repair.fails = pd.DataFrame(fails)
    graph_walk_repair.rerouted = pd.DataFrame([dict(uid=c_["u"], target=c_["target"], hops=c_["hops"],
                                                    steps=len(c_["pts"])) for c_ in conns])
    return N, Sup


def orders(S, down):
    n = len(S)
    ups = defaultdict(list)
    for i, j in enumerate(down):
        if j >= 0:
            ups[j].append(i)
    indeg = np.array([len(ups[i]) for i in range(n)])
    q = [i for i in range(n) if indeg[i] == 0]
    st, sh = np.zeros(n, dtype=np.int32), np.zeros(n, dtype=np.int64)
    seen = 0
    while q:
        i = q.pop()
        seen += 1
        u = ups[i]
        if not u:
            st[i], sh[i] = 1, 1
        else:
            o = sorted((st[k] for k in u), reverse=True)
            st[i] = o[0] + 1 if len(o) > 1 and o[0] == o[1] else o[0]
            sh[i] = sum(sh[k] for k in u)
        j = down[i]
        if j >= 0:
            indeg[j] -= 1
            if indeg[j] == 0:
                q.append(j)
    if seen < n:
        log(f"WARNING: {n - seen} lines in loops; their order is 0 (counted by basin below)")
    return st, sh


def step_lines(a, out):
    g, L, box = load(a)
    S, outlet_node = split_at_outlets(g, L)
    down = topo(S)
    S["mws_uid"] = assign(S, down, outlet_node, g)
    S["repair"] = ""
    R, C = repair(S, down, outlet_node, g)
    if len(C):
        S = pd.concat([S, C.drop(columns=["carry_uid"])], ignore_index=True)
    down = topo(S)
    Sup = pd.DataFrame()
    if os.environ.get("DL_GRAPH_WALK", "1") == "1" and not getattr(a, "no_graph_walk", False):
        S, Sup = graph_walk_repair(S, down, outlet_node, g, R)
        down = topo(S)
        S["mws_uid"] = assign(S, down, outlet_node, g)
        R2, _ = repair(S, down, outlet_node, g)
        R = R.merge(R2[["uid", "outcome", "lines_next"]].rename(columns={"outcome": "outcome_after",
                                                                       "lines_next": "lines_next_after"}),
                    on="uid", how="left")
        log("after the graph-walk repair, outlet outcomes: " + json.dumps(R2.outcome.value_counts().to_dict()))
    S["strahler"], S["shreve"] = orders(S, down)
    # drainage at the lower end: raster there + graph drainage carried in by connectors upstream
    m = Mosaic(sorted(str(p) for p in (Path(settings.CORE_ROOT) / settings.CATCHMENT_RASTER_DIR).glob("*.tif")))
    meta = json.loads((settings.asset_dir("mws_connectivity") / "meta.json").read_text())
    scale = float(meta["raster_units_per_km2"])
    # sample one cell above the lower end: the end node is the confluence cell, whose value is the main river's
    ln = shapely.length(S.geometry.values)
    step = np.minimum(ln * 0.5, abs(m.rx) * 1.0)
    ends = shapely.line_interpolate_point(S.geometry.values, np.maximum(ln - step, 0))
    ex, ey = shapely.get_x(ends), shapely.get_y(ends)
    okp = np.isfinite(ex) & np.isfinite(ey)
    ex, ey = np.where(okp, ex, m.X0), np.where(okp, ey, m.Y0)
    rr = np.floor((m.Y0 - ey) / m.ry).astype(np.int64)
    cc = np.floor((ex - m.X0) / m.rx).astype(np.int64)
    val = np.full(len(S), np.nan)
    for r0 in range(0, len(S), 200000):  # read cell by cell through small windows grouped by block
        sl = slice(r0, r0 + 200000)
        for (br, bc), ix in pd.DataFrame({"br": rr[sl] // 512, "bc": cc[sl] // 512,
                                          "i": np.arange(r0, min(r0 + 200000, len(S)))}).groupby(["br", "bc"]).i:
            blk, _ = m.read_rc(br * 512, br * 512 + 512, bc * 512, bc * 512 + 512)
            val[ix.values] = blk[rr[ix.values] - br * 512, cc[ix.values] - bc * 512]
    val[~okp] = np.nan
    S["drainage_km2"] = val / scale
    if len(C):
        gdr = dict(zip(g.uid, g.drainage_km2_graph))
        extra = np.zeros(len(S))
        for i in np.flatnonzero(~np.isin(S.repair.values, ["", "graph_walk"])):  # pit connectors only
            # area brought in past the pit: graph drainage of the pit MWS less what the raster already holds there;
            # max, not sum, along a path, so chained connectors (whose graph drainage nests) are not counted twice
            add = max((gdr.get(S.mws_uid.values[i], 0.0) or 0.0) - np.nan_to_num(val[i] / scale), 0.0)
            j, k = i, 0
            while j >= 0 and k < 500000:
                extra[j] = max(extra[j], add)
                j, k = down[j], k + 1
        S["drainage_km2"] = np.nan_to_num(S.drainage_km2.values) + extra
    S["length_km"] = shapely.length(shapely.transform(S.geometry.values, lambda c: c * [111.32 *
                                                      np.cos(np.radians(np.mean(box[1::2]))), 110.57]))
    S["line_id"] = np.arange(len(S))
    import geopandas as gpd
    gdf = gpd.GeoDataFrame(S, geometry="geometry", crs="EPSG:4326")
    gdf[["line_id", "cat", "mws_uid", "strahler", "shreve", "order_core", "repair", "drainage_km2", "start_node",
         "end_node", "length_km", "geometry"]].to_parquet(out / "lines.parquet", index=False)
    R.to_csv(out / "repairs.csv", index=False)
    rr_ = getattr(graph_walk_repair, "rerouted", pd.DataFrame())
    if len(rr_) and "outcome_after" in R:
        rr_ = rr_.merge(R[["uid", "graph_next", "outcome", "outcome_after"]], on="uid", how="left")
        if "lines_next_after" in R:
            rr_ = rr_.merge(R[["uid", "lines_next_after"]], on="uid", how="left")
        rr_.to_csv(out / "rerouted.csv", index=False)
        ok_ = rr_.outcome_after == "agree"
        hop = rr_.hops > 0
        hit_t = rr_.get("lines_next_after", pd.Series("", index=rr_.index)) == rr_.target
        log(f"rerouted outlets: {len(rr_)}; agree after {ok_.sum()}; through MWS without lines {hop.sum()} "
            f"(their lines reach the walk's target {int((hop & hit_t).sum())}); others still disagreeing "
            f"{int((~ok_ & ~hop).sum())}, of which lines reach the walk's target {int((~ok_ & ~hop & hit_t).sum())}")
    fl = getattr(graph_walk_repair, "fails", pd.DataFrame())
    if len(fl):
        fl = fl.drop(columns=["v_lines_in_chains"])
        fl.to_csv(out / "walk_fails.csv", index=False)
        log(f"walk fails: next MWS owns no line {int((fl.v_lines == 0).sum())}; nearest approach to its lines, cells: "
            f"median {fl.nearest_cells.median():.1f}, share within 5 cells {np.mean(fl.nearest_cells <= 5):.0%}, "
            f"within 20 cells {np.mean(fl.nearest_cells <= 20):.0%}")
    if len(Sup):
        gpd.GeoDataFrame(Sup[["cat", "mws_uid", "order_core", "repair", "start_node", "end_node", "geometry"]],
                         geometry="geometry", crs="EPSG:4326").to_parquet(out / "superseded.parquet", index=False)
    # checks
    orig = S.repair.values == ""
    same = np.mean(S.strahler.values[orig] == S.order_core.values[orig])
    log(f"Strahler on the repaired tree = CoRE ORDER on {same:.1%} of original lines; "
        f"raised on {np.mean(S.strahler.values[orig] > S.order_core.values[orig]):.1%}; "
        f"highest order {S.strahler.max()} (CoRE {int(np.nanmax(S.order_core))})")
    oc, st_ = S.order_core.values[orig], S.strahler.values[orig]
    big = oc >= 8
    log("order by CoRE order (same / lower / higher): " + "; ".join(
        f"{o}: {np.mean(st_[oc == o] == o):.0%}/{np.mean(st_[oc == o] < o):.0%}/{np.mean(st_[oc == o] > o):.0%}"
        for o in range(6, int(np.nanmax(oc)) + 1) if (oc == o).any()) +
        f"; CoRE order 1-3 lines raised to 8 or more: {int(np.sum((oc <= 3) & (st_ >= 8)))}; CoRE order >= 8 lines "
        f"lowered: {int(np.sum(big & (st_ < oc)))} of {int(big.sum())}")
    node_of = {uu: nn for nn, uu in outlet_node.items()}
    starts = defaultdict(list)
    for i, s_ in enumerate(S.start_node.values):
        starts[s_].append(i)
    gd = dict(zip(g.uid, g.downstream.fillna("")))
    ok = tot = 0
    for uu, nn in node_of.items():
        if not gd.get(uu):
            continue
        tot += 1
        if starts.get(nn) and next_outlet(starts[nn][0], down, S, outlet_node)[0] == gd[uu]:
            ok += 1
    log(f"after repair, outlets whose lines reach the graph's downstream outlet: {ok} of {tot} ({ok / max(tot, 1):.1%})")
    # the graph's rule is "the first MWS entered whose outlet carries more water"; test that rule on the lines, with
    # each line's MWS taken from the polygon holding its midpoint (independent of the outlet assignment)
    fgb = Path(settings.CORE_ROOT) / settings.MWS_FGB
    if fgb.exists():
        poly = pyogrio.read_dataframe(fgb, columns=["uid"], bbox=box)
        poly["uid"] = poly.uid.astype(str)
        poly = poly.to_crs("EPSG:4326")
        mids = shapely.line_interpolate_point(S.geometry.values, 0.5, normalized=True)
        t = shapely.STRtree(poly.geometry.values)
        ip, ig = t.query(mids, predicate="within")
        pown = np.full(len(S), "", dtype=object)
        pown[ip] = poly.uid.values[ig]
        outv = dict(zip(g.uid, g.drainage_km2_raster.fillna(0)))
        enter_ok = enter_tot = 0
        for uu, nn in node_of.items():
            if not gd.get(uu) or not starts.get(nn):
                continue
            enter_tot += 1
            i, k, found = starts[nn][0], 0, ""
            while i >= 0 and k < 20000:
                w = pown[i]
                if w and w != uu and outv.get(w, 0) > outv.get(uu, 0):
                    found = w
                    break
                i, k = down[i], k + 1
            enter_ok += found == gd[uu]
        log(f"graph rule on the lines (first MWS entered with a larger outlet, by polygon): matches the graph for "
            f"{enter_ok} of {enter_tot} ({enter_ok / max(enter_tot, 1):.1%})")
    inb = S.mws_uid.values != ""
    log(f"lines outside every basin MWS (in the box only): {np.sum(~inb):,}; lines in loops inside the basin: "
        f"{np.sum(inb & (S.strahler.values == 0))}")
    log(f"top drainage on the repaired lines inside the basin: {np.nanmax(S.drainage_km2.values[inb]):,.0f} km2; graph max "
        f"{g.drainage_km2_graph.max():,.0f} km2")


# ------------------------------------------------------------------ rasters


def recovered_d8(acc):
    n, m = acc.shape
    best = np.full((n, m), np.inf)
    idx = np.full((n, m), -1, dtype=np.int8)
    pad = np.pad(acc, 1, constant_values=np.nan)
    for k, (dr, dc) in enumerate(NB):
        v = pad[1 + dr:1 + dr + n, 1 + dc:1 + dc + m]
        ok = (v > acc) & (v < best)
        best[ok], idx[ok] = v[ok], k
    return idx


def resolve_flats(acc, idx, seeded, max_iter=2000):
    """cells with no strictly larger neighbour (the catchment raster is in coarse units, so small catchments tie):
    point each to an equal-valued neighbour that already has a direction (or is a line), growing outwards from the
    exits of each flat, so a flat drains by the shortest way to its exit and no loops form."""
    n, m = acc.shape
    directed = (idx >= 0) | seeded
    pad_a = np.pad(acc, 1, constant_values=np.nan)
    it = 0
    for it in range(max_iter):
        todo = ~directed & np.isfinite(acc)
        if not todo.any():
            break
        pad_d = np.pad(directed, 1, constant_values=False)
        changed = np.zeros((n, m), dtype=bool)
        for k, (dr, dc) in enumerate(NB):
            v = pad_a[1 + dr:1 + dr + n, 1 + dc:1 + dc + m]
            dn = pad_d[1 + dr:1 + dr + n, 1 + dc:1 + dc + m]
            ok = todo & ~changed & dn & (v == acc)
            idx[ok] = k
            changed |= ok
        if not changed.any():
            break
        directed |= changed
    return idx, it


def label_by_doubling(idx, seed_val):
    """for each cell: value of the first seeded cell on its flow path and the path length (nominal metres).
    idx: D8 neighbour index (-1 none); seed_val: NaN except on line cells. Pointer doubling, ~log2(path) passes."""
    n, m = idx.shape
    r, c = np.indices((n, m))
    dr = np.array([o[0] for o in NB] + [0], dtype=np.int32)[idx]
    dc = np.array([o[1] for o in NB] + [0], dtype=np.int32)[idx]
    rr, cc = r + dr, c + dc
    inside = (idx >= 0) & (rr >= 0) & (rr < n) & (cc >= 0) & (cc < m)
    nxt = np.where(inside, rr * m + cc, -1).ravel()
    step = np.where(np.isin(idx, [0, 2, 5, 7]), STEP_DIAG, STEP_STRAIGHT).ravel()
    seeded = ~np.isnan(seed_val.ravel())
    nxt = np.where(seeded, np.arange(n * m), nxt)  # line cells absorb
    dist = np.where(seeded, 0.0, step)
    sink = nxt < 0
    nxt = np.where(sink, np.arange(n * m), nxt)  # paths leaving the window or ending: absorb, unresolved
    dist[sink] = np.nan
    for _ in range(24):
        nn = nxt[nxt]
        if np.array_equal(nn, nxt):
            break
        dist = dist + dist[nxt] * (nxt != np.arange(n * m))
        nxt = nn
    val = seed_val.ravel()[nxt]
    dist = np.where(np.isnan(val), np.nan, dist)
    # where an unresolved path ends: 1 = a cell with no higher-flow neighbour inside the window (pit or flat),
    # 2 = the window's edge (its next cell lies outside), 0 = resolved
    end = nxt.reshape(n, m)
    why = np.zeros((n, m), dtype=np.int8)
    un = np.isnan(val.reshape(n, m))
    er, ec = end // m, end % m
    why[un] = np.where(idx[er[un], ec[un]] < 0, 1, 2)
    return val.reshape(n, m), dist.reshape(n, m), why


def step_rasters(a, out, win=4096, halo=512):
    import geopandas as gpd
    import rasterio
    from rasterio.features import rasterize
    S = gpd.read_parquet(out / "lines.parquet")
    m = Mosaic(sorted(str(p) for p in (Path(settings.CORE_ROOT) / settings.CATCHMENT_RASTER_DIR).glob("*.tif")))
    x0, y0, x1, y1 = S.total_bounds
    R0, C0 = m.rc(x0, y1)
    R1, C1 = m.rc(x1, y0)
    tree = shapely.STRtree(S.geometry.values)
    (out / "stream_order").mkdir(exist_ok=True)
    (out / "distance").mkdir(exist_ok=True)
    stats = dict(cells=0, resolved=0, pit=0, edge=0)
    touched = os.environ.get("DL_ALL_TOUCHED", "1") == "1"  # thicker lines: catch diagonal paths that slip past
    for r0 in range(R0, R1 + 1, win):
        for c0 in range(C0, C1 + 1, win):
            ra, rb, ca, cb = r0 - halo, r0 + win + halo, c0 - halo, c0 + win + halo
            acc, tr = m.read_rc(ra, rb, ca, cb)
            if np.all(np.isnan(acc)):
                continue
            bx = (tr.c, tr.f + tr.e * acc.shape[0], tr.c + tr.a * acc.shape[1], tr.f)
            ids = tree.query(shapely.box(*bx))
            if not len(ids):
                continue
            lid = rasterize(((S.geometry.values[i], int(i) + 1) for i in ids), out_shape=acc.shape, transform=tr,
                            fill=0, dtype="int32", all_touched=touched)
            order_of = np.concatenate([[np.nan], S.strahler.values.astype(float)])
            seed = np.where(lid > 0, order_of[lid], np.nan)
            d8 = recovered_d8(acc)
            nflat0 = int(((d8 < 0) & np.isfinite(acc) & np.isnan(seed)).sum())
            d8, nit = resolve_flats(acc, d8, ~np.isnan(seed))
            val, dist, why = label_by_doubling(d8, seed)
            core = (slice(halo, halo + win), slice(halo, halo + win))
            v, d, a_ = val[core], dist[core], acc[core]
            land = np.isfinite(a_)
            stats["cells"] += int(land.sum())
            stats["resolved"] += int((land & np.isfinite(v)).sum())
            stats["pit"] += int((land & (why[core] == 1)).sum())
            stats["edge"] += int((land & (why[core] == 2)).sum())
            ctr = m.transform(r0, c0)
            prof = dict(driver="GTiff", height=v.shape[0], width=v.shape[1], count=1, crs=m.crs, transform=ctr,
                        tiled=True, blockxsize=512, blockysize=512, compress="deflate")
            name = f"{r0:06d}_{c0:06d}.tif"
            with rasterio.open(out / "stream_order" / name, "w", dtype="uint8", nodata=0, **prof) as f:
                f.write(np.where(np.isfinite(v), v, 0).astype("uint8"), 1)
            with rasterio.open(out / "distance" / name, "w", dtype="float32", nodata=-1, **prof) as f:
                f.write(np.where(np.isfinite(d), d, -1).astype("float32"), 1)
            log(f"window {name}: {land.sum()} land cells, {np.mean(np.isfinite(v[land])):.1%} labelled; cells with no "
                f"larger neighbour {nflat0}, flats resolved in {nit} passes")
    log(f"rasters: {stats['resolved']} of {stats['cells']} land cells labelled "
        f"({stats['resolved'] / max(stats['cells'], 1):.1%}); unresolved paths end in a pit or flat inside the window: "
        f"{stats['pit'] / max(stats['cells'], 1):.1%} of land cells, at the window's edge: "
        f"{stats['edge'] / max(stats['cells'], 1):.1%} (all_touched={touched})")


def store_stats(out):
    """Per-MWS drainage-line statistics of one run folder (plan B1): a frame keyed by mws_id."""
    import geopandas as gpd
    S = gpd.read_parquet(out / "lines.parquet", columns=["mws_uid", "strahler", "shreve", "length_km", "repair",
                                                          "start_node", "end_node", "geometry"])
    S = S[S.mws_uid.astype(str) != ""].copy()
    g = pd.read_parquet(settings.asset_dir("mws_connectivity") / "mws_connectivity.parquet",
                        columns=["uid", "area_km2"]).set_index("uid")
    agg = per_mws_stats(pd.DataFrame(S.drop(columns="geometry")))
    hi = agg.line_length_km / g.area_km2.reindex(agg.index) > 20
    if hi.any():
        log(f"store: {int(hi.sum())} MWS with drainage density above 20 km/km2 (check: tiny MWS or duplicated lines)")
    agg["drainage_density_km_km2"] = agg.line_length_km / g.area_km2.reindex(agg.index)
    sup = out / "superseded.parquet"
    if sup.exists():
        U = gpd.read_parquet(sup, columns=["mws_uid", "geometry"])
        lat = np.radians(np.nanmean(shapely.get_y(shapely.centroid(U.geometry.values)))) if len(U) else 0.0
        U["km"] = shapely.length(shapely.transform(U.geometry.values, lambda c: c * [111.32 * np.cos(lat), 110.57]))
        agg["superseded_km"] = U.groupby("mws_uid").km.sum().reindex(agg.index).fillna(0.0)
    else:
        agg["superseded_km"] = 0.0
    rep = pd.read_csv(out / "repairs.csv", dtype={"uid": str})
    oc = rep.set_index("uid")["outcome_after" if "outcome_after" in rep else "outcome"]
    agg["outlet_outcome"] = oc.reindex(agg.index).fillna("no_outlet").astype(str)
    agg["reaches_graph_next"] = agg.outlet_outcome.eq("agree")
    rr = out / "rerouted.csv"
    if rr.exists():  # rerouted outlets whose lines reach the walk's target through an outlet the graph routes into it
        R = pd.read_csv(rr, dtype=str)
        if "lines_next_after" in R:
            via = set(R.loc[R.lines_next_after == R.target, "uid"])
            agg.loc[agg.index.isin(via) & ~agg.reaches_graph_next, "outlet_outcome"] = "agree_via_outlet"
    return agg.reset_index().rename(columns={"mws_uid": "mws_id"})


def step_store(a, out, folders=None):
    """Write the per-MWS statistics into mws/static, alias dline. One run folder, or (pan-India, plan B5) every
    basin's folder in ONE write. WHY one write: the store keeps a file per tehsil and a write replaces the alias's
    columns in the whole file, so writing basin after basin would blank the first basin's values in every tehsil
    that two basins share."""
    if folders:
        parts = []
        for f in folders:
            if (f / "lines.parquet").exists():
                parts.append(store_stats(f).assign(_basin=f.name))
            else:
                log(f"store: {f.name} has no lines.parquet, left out")
        agg = pd.concat(parts, ignore_index=True)
        dup = agg.mws_id.duplicated(keep=False)
        if dup.any():  # an MWS owned by lines of two basins' runs: keep the run that gives it more line length
            log(f"store: {agg.mws_id[dup].nunique()} MWS appear in two basins' runs; the one with more line length kept")
            agg = agg.sort_values("line_length_km", ascending=False).drop_duplicates("mws_id")
        log(f"store: {len(parts)} basins, {len(agg):,} MWS; per basin: "
            f"{json.dumps(agg.groupby('_basin').size().to_dict())}")
        agg = agg.drop(columns="_basin")
    else:
        agg = store_stats(out)
    units = {"line_length_km": "km", "drainage_density_km_km2": "km/km2", "main_stem_km": "km", "rerouted_km": "km",
             "superseded_km": "km", "max_order": "Strahler", "outlet_order": "Strahler", "n_outlet_lines": "count"}
    notes = {"outlet_outcome": "agree: the MWS's lines flow into the graph's downstream MWS; agree_via_outlet: they "
             "reach it through another outlet the graph routes into it; else the repair's outcome",
             "rerouted_km": "line length added by the graph-walk repair",
             "n_outlet_lines": "lines leaving the MWS (more than 1: lines leave it at several points)", "superseded_km": "CoRE line length replaced"}
    n = store.write_dataset(agg.round(4), "mws", "static", "dline", source="derived/drainage_lines (repaired CoRE "
                            "drainage lines)", units=units, notes=notes)
    log(f"store: {len(agg)} MWS written to mws/static alias dline ({n} files); outlet outcomes: "
        f"{json.dumps(agg.outlet_outcome.value_counts().to_dict())}")


def per_mws_stats(S):
    """S: lines with mws_uid, strahler, length_km, repair, start_node, end_node (shreve optional). Per MWS: total
    length, highest order, order at the outlet, main-stem length, length added by the graph walk.
    Outlet line: a line of the MWS whose downstream line belongs to another MWS (or none); among several, the highest
    order, then the most upstream lines (Shreve). Main stem: from the outlet line upstream, always into the upstream
    line of the same MWS with the highest order, then Shreve, then length. Topology only: the sampled drainage values
    are not used, since near confluences a side stream can read the main river's value."""
    S = S.reset_index(drop=True)
    down = topo(S)
    own = S.mws_uid.values
    sh = S.shreve.values if "shreve" in S else orders(S, down)[1]
    stv, ln = S.strahler.values, S.length_km.values
    into = {}
    for i, e in enumerate(S.end_node.values):
        into.setdefault(e, []).append(i)

    def rank(k):
        return (stv[k], sh[k], ln[k])
    rows = {}
    for u, idx in S.groupby("mws_uid").indices.items():
        outs = [k for k in idx if down[k] < 0 or own[down[k]] != u]
        o = max(outs or list(idx), key=rank)
        ms, cur, seen = 0.0, o, set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            ms += ln[cur]
            ups = [k for k in into.get(S.start_node.values[cur], []) if own[k] == u and k != cur]
            cur = max(ups, key=rank) if ups else None
        rows[u] = dict(line_length_km=ln[idx].sum(), max_order=int(stv[idx].max()), outlet_order=int(stv[o]),
                       main_stem_km=ms, n_outlet_lines=len(outs),
                       rerouted_km=ln[idx][S.repair.values[idx] == "graph_walk"].sum())
    agg = pd.DataFrame.from_dict(rows, orient="index")
    agg.index.name = "mws_uid"
    return agg


def all_basins(a):
    """Pan-India (plan B5): the lines step basin by basin, each in its own process and folder, then one store write.
    WHY per basin: stream orders are only valid on whole basins, and a basin is the largest unit that fits in memory;
    WHY its own process: a basin that fails (or runs out of memory) is logged and does not stop the others, and a
    rerun skips the basins already done (--force redoes them). MWS without a basin code are in no basin's run."""
    import subprocess
    import sys
    g = pd.read_parquet(settings.asset_dir("mws_connectivity") / "mws_connectivity.parquet", columns=["uid", "bacode"])
    codes = sorted(c for c in g.bacode.dropna().astype(str).unique() if c and c.lower() != "nan")
    log(f"all basins: {len(codes)} codes, {int(g.bacode.notna().sum()):,} MWS with a basin code, "
        f"{int(g.bacode.isna().sum()):,} without (not run)")
    root = settings.asset_dir("drainage_lines")
    t0, done = time.time(), []
    for c in codes:
        out = root / f"basin_{c}{a.tag}"
        if a.step in ("lines", "all"):
            if (out / "lines.parquet").exists() and not a.force:
                log(f"basin {c}: lines exist, skipped")
            else:
                t1 = time.time()
                cmd = [sys.executable, str(Path(__file__).resolve()), "--basin", c, "--step", "lines",
                       "--walk-max-order", str(a.walk_max_order)] + (["--tag", a.tag] if a.tag else []) \
                    + (["--no-graph-walk"] if a.no_graph_walk else [])
                r = subprocess.run(cmd, capture_output=True, text=True)
                tail = (r.stdout or "").strip().splitlines()[-1:] + (r.stderr or "").strip().splitlines()[-2:]
                log(f"basin {c}: {'ok' if r.returncode == 0 else 'FAILED ' + str(r.returncode)} "
                    f"({int((g.bacode.astype(str) == c).sum()):,} MWS, {time.time() - t1:.0f}s) {' | '.join(tail)[:300]}")
        if (out / "lines.parquet").exists():
            done.append(out)
    if a.step in ("store", "all") and done:
        step_store(a, root, folders=done)
    log(f"all basins done: {len(done)} of {len(codes)} with lines ({time.time() - t0:.0f}s)")
    (root / f"summary_all_basins{a.tag}.txt").write_text("\n".join(LOG) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--basin")
    ap.add_argument("--bbox", type=lambda s: tuple(float(v) for v in s.split(",")))
    ap.add_argument("--step", choices=["lines", "rasters", "store", "all"], default="all")
    ap.add_argument("--no-graph-walk", action="store_true", help="skip the graph-walk repair (for comparison)")
    ap.add_argument("--tag", default="", help="suffix for the output folder, e.g. _nowalk")
    ap.add_argument("--walk-max-order", type=int, default=6,
                    help="reroute only outlets whose outflow line has CoRE order at most this (default 6: CoRE's lines kept on larger rivers; 0 = all)")
    ap.add_argument("--force", action="store_true", help="with --basin all: redo basins whose lines exist")
    a = ap.parse_args()
    if a.basin == "all":
        return all_basins(a)
    tag = f"basin_{a.basin}" if a.basin else ("bbox_" + "_".join(f"{v:g}" for v in a.bbox) if a.bbox else "india")
    global WALK_MAX_ORDER
    WALK_MAX_ORDER = a.walk_max_order
    tag += a.tag or os.environ.get("DL_TAG", "")  # e.g. --tag _nowalk writes a side-by-side variant
    out = settings.asset_dir("drainage_lines") / tag
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if a.step in ("lines", "all"):
        step_lines(a, out)
    if a.step in ("rasters", "all"):
        step_rasters(a, out)
    if a.step in ("store", "all"):
        step_store(a, out)
    log(f"done ({time.time() - t0:.0f}s)")
    (out / "summary.txt").write_text("\n".join(LOG) + "\n")


if __name__ == "__main__":
    main()
