"""Pan-India micro-watershed (MWS) drainage graph from CoRE's single-flow (D8) catchment-area raster.

Why: CoRE's connectivity layer (mws_connectivity_vector) breaks chains and disagrees with the catchment raster for
about 18% of MWS (Krishna: 658 chain ends inside the basin, largest drainage 3,900 km2 against 252,000 km2 from the
raster). This rebuilds it with the method of groundwater-modelling scripts 83 and 86 (methodology Appendix A),
now for every MWS in India at once, so links cross basin boundaries.

Steps (each can be run alone with --step; outputs of a step are reused by the next):
  outlets  For every MWS: its outlet = the cell of largest catchment value inside its polygon; that value is the
           drainage area at the outlet, read straight off the raster.
  walk     From each outlet, follow the flow path cell by cell: step to the neighbouring cell of largest value above
           the current one (3x3, then 5x5, 7x7 at flats; at a pit, jump to the nearest higher cell within 30 cells, and
           on rivers above about 1,000 km2 within 100, then 300 cells: CoRE's raster stops accumulating at big
           confluences on flat plains, e.g. Chambal-Yamuna and Ganga-Yamuna; jump_cells records the longest jump),
           across gaps between polygons, until the path stands in a cell of another MWS whose own outlet value is
           larger. That MWS is the downstream one. Downstream always carries strictly more water, so the graph has
           no loops. A path that finds no higher cell ends as "pit" (inside an MWS: closed basin or reservoir
           artefact) or "off_mws" (outside every MWS: the sea or a border); one that runs 5,000 cells (about 150 km)
           without meeting an MWS ends as "off_mws" too.
  graph    Pits on rivers above 100 km2 are then linked along HydroRIVERS (conditioned DEM; fetch_hydrorivers.py):
           the reach that passes the pit's outlet is followed downstream to the first MWS that is not upstream of
           the pit (source = hydrorivers).
           Before that, pits get CoRE's connectivity layer's downstream MWS where it has one and it closes no loop (the raster
           stops accumulating at some big confluences, e.g. on the Ganga plain); with --dem-bridge (experimental, off by
           default: it misrouted basin 20 and did not reach the big Ganga pits) pits on rivers above 1,000 km2 are
           linked to a lower, larger MWS within 25 km; source = raster_walk, core_fallback or dem_bridge.
           Accumulate MWS areas down the graph (drainage_km2_graph), convert raster values to km2 with the scale
           found on headwater MWS (outlet value / own area; the raster is in hectares, about 100 per km2), list each
           MWS's direct upstream MWS, compare with CoRE's connectivity layer, and write the outputs.

    .venv/bin/python derived/mws_connectivity/build.py                 # all steps, all of India
    .venv/bin/python derived/mws_connectivity/build.py --basin 04      # only the MWS of one basin (a test)
    .venv/bin/python derived/mws_connectivity/build.py --step walk --workers 10

Outputs (OUT_DIR):
  assets/mws_connectivity/mws_outlets.parquet      uid, outlet_lon, outlet_lat, outlet_value, n_cells
  assets/mws_connectivity/mws_walks.parquet        uid, downstream, end, steps, gap_cells, end_lon, end_lat
  assets/mws_connectivity/mws_connectivity.parquet the graph: uid, downstream, upstream (list), end, n_upstream_all,
        outlet_lon, outlet_lat, area_km2, drainage_km2_raster, drainage_km2_graph, ratio, core_downstream, agree_core,
        bacode, sbcode
  assets/mws_connectivity/mws_links.parquet        GeoParquet, one line per link (outlet to downstream outlet)
  assets/mws_connectivity/summary.txt              counts, agreement with CoRE, drainage check per basin
  store/mws/static  alias mwsnet: downstream_mws, upstream_mws, end, outlet_lon, outlet_lat, drainage_km2_raster,
        drainage_km2_graph, n_upstream_all
"""
import argparse
import json
import math
import os
import sqlite3
import sys
import time
from collections import defaultdict
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import shapely
from scipy.spatial import cKDTree
from rasterio.features import geometry_mask, rasterize

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.raster import BlockCache, Mosaic  # noqa: E402

JUMP = 30          # cells searched at a pit for the continuation of the flow path (about 900 m)
LONG_JUMPS = (100, 300)  # wider searches (about 3 and 9 km) at pits on large rivers only
BIG_RIVER = 1e5    # raster value (hectares, so about 1,000 km2) above which a river counts as large
MAX_GAP_RUN = 5000  # cells walked outside every MWS before the path is taken to have left the MWS cover
MAX_STEPS = 40000
B = 256

# --- shared state for forked workers (set in the parent before the pool starts) ---
_G = {}


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def load_polygons(root, crs, basin=None):
    """All MWS polygons (dissolved by uid), in the raster CRS; and the uids to process (one basin, or all)."""
    g = pyogrio.read_dataframe(root / settings.MWS_FGB, columns=["uid", "area_in_ha"])
    g["uid"] = g.uid.astype(str)
    g = g.dissolve("uid", as_index=False, aggfunc="sum").to_crs(crs)
    con = sqlite3.connect(f"file:{root / settings.BASINS_GPKG}?mode=ro", uri=True)
    b = pd.read_sql("select mws_uid uid, bacode, sbcode, area_in_ha from tehsil_subbasin_mws", con)
    con.close()
    b["uid"] = b.uid.astype(str)
    b = b.sort_values("area_in_ha", ascending=False).drop_duplicates("uid")[["uid", "bacode", "sbcode"]]
    g = g.merge(b, on="uid", how="left")
    todo = set(g.uid) if basin is None else set(g.uid[g.bacode.astype(str) == str(basin)])
    return g, todo


# ------------------------------------------------------------------ outlets
def _outlet_init():
    _G["M"] = Mosaic(_G["files"])


def _outlet_chunk(idx):
    M, geoms, uids = _G["M"], _G["geoms"], _G["uids"]
    rows = []
    for i in idx:
        geom = geoms[i]
        arr, tf = M.read(*geom.bounds)
        inside = geometry_mask([geom], out_shape=arr.shape, transform=tf, invert=True)
        if not inside.any():  # sliver smaller than a cell: take the cell under its centre
            inside = np.zeros(arr.shape, bool)
            p = geom.representative_point()
            col, row = ~tf * (p.x, p.y)
            if 0 <= int(row) < arr.shape[0] and 0 <= int(col) < arr.shape[1]:
                inside[int(row), int(col)] = True
        vin = np.where(inside, arr, np.nan)
        if not np.isfinite(vin).any():
            rows.append((uids[i], np.nan, np.nan, np.nan, int(inside.sum())))
            continue
        a, b_ = np.unravel_index(np.nanargmax(vin), vin.shape)
        x, y = tf * (b_ + 0.5, a + 0.5)
        rows.append((uids[i], float(vin[a, b_]), x, y, int(inside.sum())))
    return rows, M.failed


def step_outlets(g, todo, files, out, workers):
    sel = np.flatnonzero(g.uid.isin(todo).values)
    c = g.geometry.values[sel]
    cx, cy = shapely.get_x(shapely.centroid(c)), shapely.get_y(shapely.centroid(c))
    sel = sel[np.lexsort((cx, np.round(cy, 0)))]  # rows of 1 degree, west to east: neighbours share raster blocks
    chunks = [sel[k:k + 500] for k in range(0, len(sel), 500)]
    _G.update(files=files, geoms=g.geometry.values, uids=g.uid.values)
    log(f"outlets: {len(sel)} MWS in {len(chunks)} chunks on {workers} workers")
    rows, failed = [], 0
    with get_context("fork").Pool(workers, initializer=_outlet_init) as pool:
        for k, (r, f) in enumerate(pool.imap_unordered(_outlet_chunk, chunks)):
            rows += r
            failed = max(failed, f)
            if k % 50 == 0:
                log(f"  outlets {len(rows)}/{len(sel)}")
    o = pd.DataFrame(rows, columns=["uid", "outlet_value", "outlet_lon", "outlet_lat", "n_cells"])
    o.to_parquet(out / "mws_outlets.parquet", index=False)
    log(f"outlets written: {len(o)}, no raster value {o.outlet_value.isna().sum()}, damaged blocks seen {failed}")
    return o


# ------------------------------------------------------------------ walk
def _walk_init():
    M = Mosaic(_G["files"], dtype="float32")
    _G["M"] = M
    _G["V"] = BlockCache(lambda r0, c0, n: M.read_rc(r0, r0 + n, c0, c0 + n)[0], B, 1500)
    tree, geoms = _G["tree"], _G["geoms"]

    def labels(r0, c0, n):
        tf = M.transform(r0, c0)
        x0, y1 = tf * (0, 0)
        x1, y0 = tf * (n, n)
        hit = tree.query(shapely.box(x0, y0, x1, y1))
        if not len(hit):
            return np.zeros((n, n), "int32")
        return rasterize(((geoms[i], int(i) + 1) for i in hit), out_shape=(n, n), transform=tf, fill=0,
                         dtype="int32")
    _G["L"] = BlockCache(labels, B, 1500)


def _walk_one(i):
    """Walk from MWS index i; returns (downstream index or -1, end, steps, gap_cells, end_lon, end_lat)."""
    M, V, L, ov = _G["M"], _G["V"], _G["L"], _G["outlet_val"]
    r, c = M.rc(_G["olon"][i], _G["olat"][i])
    cur = V.val(r, c)
    if not np.isfinite(cur):
        return -1, "no_raster", 0, 0, np.nan, np.nan, 0.0
    gaps = run = 0
    longest = 0.0
    for step in range(1, MAX_STEPS + 1):
        best, br, bc = cur, None, None
        for rad in (1, 2, 3):
            for dr in range(-rad, rad + 1):
                for dc in range(-rad, rad + 1):
                    if max(abs(dr), abs(dc)) != rad:
                        continue
                    v = V.val(r + dr, c + dc)
                    if v > best:  # NaN compares False
                        best, br, bc = v, r + dr, c + dc
            if br is not None:
                break
        if br is None:
            # pit or flat: the nearest cell carrying more water, within JUMP cells; on large rivers (raster value
            # above BIG_RIVER) the search widens, because CoRE's raster stops at big confluences on flat plains
            radii = (JUMP,) + (LONG_JUMPS if cur > BIG_RIVER else ())
            for J in radii:
                win, _ = M.read_rc(r - J, r + J + 1, c - J, c + J + 1)
                ok = np.where(np.isfinite(win) & (win > cur))
                if len(ok[0]):
                    break
            if not len(ok[0]):
                x, y = M.xy(r, c)
                return -1, ("pit" if L.val(r, c) else "off_mws"), step, gaps, x, y, longest
            d2 = (ok[0] - J) ** 2 + (ok[1] - J) ** 2
            k = int(np.argmin(d2))
            jump = float(np.sqrt(d2[k]))
            longest = max(longest, jump)
            br, bc, best = r + ok[0][k] - J, c + ok[1][k] - J, win[ok[0][k], ok[1][k]]
        r, c, cur = br, bc, best
        m = int(L.val(r, c)) - 1
        if m < 0:
            gaps += 1
            run += 1
            if run > MAX_GAP_RUN:
                x, y = M.xy(r, c)
                return -1, "off_mws", step, gaps, x, y, longest
            continue
        run = 0
        if m == i:
            continue
        if ov[m] > ov[i]:
            return m, "mws", step, gaps, np.nan, np.nan, longest
    x, y = M.xy(r, c)
    return -1, "max_steps", MAX_STEPS, gaps, x, y, longest


def _walk_chunk(idx):
    return [(i, *_walk_one(i)) for i in idx]


def step_walk(g, todo, o, files, out, workers):
    o = o.set_index("uid").reindex(g.uid)
    _G.update(files=files, geoms=g.geometry.values, tree=shapely.STRtree(g.geometry.values),
              outlet_val=np.nan_to_num(o.outlet_value.values, nan=-1.0).astype("float64"),
              olon=o.outlet_lon.values, olat=o.outlet_lat.values)
    sel = np.flatnonzero(g.uid.isin(todo).values & np.isfinite(o.outlet_value.values))
    sel = sel[np.lexsort((o.outlet_lon.values[sel], np.round(o.outlet_lat.values[sel], 0)))]
    chunks = [sel[k:k + 500] for k in range(0, len(sel), 500)]
    log(f"walk: {len(sel)} MWS in {len(chunks)} chunks on {workers} workers")
    rows = []
    with get_context("fork").Pool(workers, initializer=_walk_init) as pool:
        for k, r in enumerate(pool.imap_unordered(_walk_chunk, chunks)):
            rows += r
            if k % 50 == 0:
                log(f"  walks {len(rows)}/{len(sel)}")
    w = pd.DataFrame(rows, columns=["i", "down_i", "end", "steps", "gap_cells", "end_lon", "end_lat", "jump_cells"])
    uids = g.uid.values
    w["uid"] = uids[w.i]
    w["downstream"] = np.where(w.down_i >= 0, uids[w.down_i.clip(lower=0)], "")
    w = w.drop(columns=["i", "down_i"])
    w.to_parquet(out / "mws_walks.parquet", index=False)
    log(f"walks written: {w.end.value_counts().to_dict()}")
    return w


# ------------------------------------------------------------------ bridges over raster breaks
HR_ZIP = "external/hydrorivers/HydroRIVERS_v10_as_shp.zip"
HR_MIN_KM2 = 100.0     # pits on rivers at least this large (raster or graph drainage) are bridged
HR_SNAP_KM = 3.0       # a HydroRIVERS reach must pass within this distance of the pit's outlet
HR_STEPS = 400         # reaches followed downstream at most


def hydrorivers_bridges(w, o, g, down, reaches):
    """Pits on rivers above HR_MIN_KM2: snap the outlet to the HydroRIVERS reach within HR_SNAP_KM whose upstream
    area best matches the pit's drainage, follow NEXT_DOWN, and link the pit to the first MWS the river enters that
    is neither the pit nor upstream of it. HydroRIVERS (Lehner & Grill 2013) is built from a conditioned DEM, so it
    crosses the flats where CoRE's raster stops. Returns {pit uid: downstream uid}; skipped when the file is absent."""
    zf = settings.RAW / HR_ZIP
    if not zf.exists():
        log(f"HydroRIVERS not found ({zf}); pits stay as they are (run fetch_hydrorivers.py)")
        return {}
    import zipfile
    shp = next(n for n in zipfile.ZipFile(zf).namelist() if n.endswith(".shp"))
    x0, y0, x1, y1 = g.to_crs("EPSG:4326").total_bounds
    hr = pyogrio.read_dataframe(f"/vsizip/{zf}/{shp}", columns=["HYRIV_ID", "NEXT_DOWN", "UPLAND_SKM"],
                                bbox=(x0 - 1, y0 - 1, x1 + 1, y1 + 1))
    hr = hr[hr.UPLAND_SKM >= HR_MIN_KM2 / 3].to_crs(g.crs).reset_index(drop=True)
    log(f"HydroRIVERS: {len(hr)} reaches with upstream area >= {HR_MIN_KM2 / 3:.0f} km2 in the MWS extent")
    pos = {rid: i for i, rid in enumerate(hr.HYRIV_ID.values)}
    nxt = dict(zip(hr.HYRIV_ID.values, hr.NEXT_DOWN.values))
    rtree = shapely.STRtree(hr.geometry.values)
    ptree = shapely.STRtree(g.geometry.values)
    puid = g.uid.values
    oo = o.set_index("uid")
    area = dict(zip(g.uid, g.area_in_ha / 100))

    def graph_drainage():
        indeg = defaultdict(int)
        for a_, b_ in down.items():
            if b_:
                indeg[b_] += 1
        acc = {x: area.get(x, 0.0) for x in down}
        q = [x for x in down if indeg[x] == 0]
        while q:
            x = q.pop()
            y = down.get(x, "")
            if y in acc:
                acc[y] += acc[x]
                indeg[y] -= 1
                if indeg[y] == 0:
                    q.append(y)
        return acc
    out, n_try, n_nosnap = {}, 0, 0
    tried = set()
    for rnd in range(6):  # a bridge can bring a large river into a small MWS whose own walk is a pit: repeat
        acc = graph_drainage()
        pits = [x for x in w.uid[(w.end == "pit")] if not down.get(x, "") and x not in tried]
        new = bridge_round(pits, acc, oo, hr, pos, nxt, rtree, ptree, puid, down, reaches, out, tried)
        n_try += new[0]
        n_nosnap += new[1]
        if not new[2]:
            break
    log(f"HydroRIVERS bridges: {len(out)} of {n_try} pits above {HR_MIN_KM2:.0f} km2 linked "
        f"({n_nosnap} had no reach within {HR_SNAP_KM:.0f} km; {rnd + 1} rounds)")
    return out


def bridge_round(pits, acc, oo, hr, pos, nxt, rtree, ptree, puid, down, reaches, out, tried):
    n_try = n_nosnap = n_new = 0
    for u in pits:
        if u not in oo.index or not np.isfinite(oo.at[u, "outlet_lon"]):
            continue
        # the river's size there: the raster's value at the outlet (hectares -> km2) or, where a bridge brought a
        # river into a small MWS, its graph drainage
        A = max(oo.at[u, "outlet_value"] / 100.0, acc.get(u, 0.0))
        if not np.isfinite(A) or A < HR_MIN_KM2:
            continue
        tried.add(u)
        n_try += 1
        x, y = oo.at[u, "outlet_lon"], oo.at[u, "outlet_lat"]
        kx, ky = 111.32 * math.cos(math.radians(y)), 110.57
        d = HR_SNAP_KM
        cand = rtree.query(shapely.box(x - d / kx, y - d / ky, x + d / kx, y + d / ky))
        if not len(cand):
            n_nosnap += 1
            continue
        up = hr.UPLAND_SKM.values[cand]
        best = cand[np.argmin(np.abs(np.log(up / A)))]
        rid, steps, hit = hr.HYRIV_ID.values[best], 0, None
        while rid and rid in pos and steps < HR_STEPS and hit is None:
            geom = hr.geometry.values[pos[rid]]
            for k in range(0, 21):  # points along the reach, upstream end first
                p = shapely.line_interpolate_point(geom, k / 20, normalized=True)
                for j in ptree.query(p, predicate="within"):
                    v = puid[j]
                    if v != u and v in down and not reaches(v, u):
                        hit = v
                        break
                if hit is not None:
                    break
            rid = nxt.get(rid, 0)
            steps += 1
        if hit is not None:
            down[u] = hit  # later pits see this link in their loop checks
            out[u] = hit
            n_new += 1
    return n_try, n_nosnap, n_new



os.environ.setdefault("GDAL_HTTP_TIMEOUT", "30")
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
COP = "/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com/{t}/{t}.tif"  # Copernicus GLO-30, public, no key
DEM_BRIDGE = False  # off: on 2026-12-24 it bridged none of the big Ganga pits and misrouted basin 20 (see summary)
BRIDGE_KM = 25.0
BRIDGE_MIN_KM2 = 1000.0


def cop_tile(lon, lat):
    la, lo = math.floor(lat), math.floor(lon)
    return (f"Copernicus_DSM_COG_10_{'N' if la >= 0 else 'S'}{abs(la):02d}_00_"
            f"{'E' if lo >= 0 else 'W'}{abs(lo):03d}_00_DEM")


def river_level(lon, lat, half=4):
    """Lowest elevation (m) in a 9 x 9 window of Copernicus GLO-30 around a point: the river surface near an
    outlet (the DSM's lowest cells along a channel), NaN if the tile cannot be read."""
    import rasterio
    from rasterio.windows import Window
    try:
        with rasterio.open(COP.format(t=cop_tile(lon, lat))) as ds:
            r, c = ds.index(lon, lat)
            a = ds.read(1, window=Window(c - half, r - half, 2 * half + 1, 2 * half + 1), boundless=True,
                        fill_value=np.nan).astype(float)
            a[a <= -1000] = np.nan
            return float(np.nanmin(a)) if np.isfinite(a).any() else np.nan
    except Exception:  # noqa: BLE001 - a tile that cannot be read leaves the pit as it is
        return np.nan


def dem_bridges(w, o, down, reaches):
    """Pits on rivers above BRIDGE_MIN_KM2 that neither the walk nor CoRE's layer could continue: link each to
    the MWS within BRIDGE_KM whose outlet carries the most water among those that are not upstream of the pit,
    carry at least a fifth of the pit's drainage, and lie lower on the Copernicus DEM (river level at the outlet).
    Loop-checked. Returns {pit uid: downstream uid}."""
    oo = o.set_index("uid")
    val = oo.outlet_value
    pits = w[(w.end == "pit") & (w.downstream == "")].uid
    pits = [u for u in pits if u in val.index and val[u] > BRIDGE_MIN_KM2 * 100]  # raster in hectares
    if not pits:
        return {}
    xy = oo[["outlet_lon", "outlet_lat"]].dropna()
    lat0 = float(np.nanmedian(xy.outlet_lat))
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.57
    tree = cKDTree(np.c_[xy.outlet_lon.values * kx, xy.outlet_lat.values * ky])
    ids = xy.index.values
    out, n_dem = {}, 0
    for u in sorted(pits, key=lambda x: -val[x]):
        x, y = oo.at[u, "outlet_lon"], oo.at[u, "outlet_lat"]
        kxu = 111.32 * math.cos(math.radians(y))
        cand = [ids[i] for i in tree.query_ball_point([x * kx, y * ky], BRIDGE_KM * kx / kxu)]
        cand = [v for v in cand if v != u and val.get(v, 0) >= 0.2 * val[u] and not reaches(v, u)]
        if not cand:
            continue
        z0 = river_level(x, y)
        n_dem += 1
        ok = []
        for v in sorted(cand, key=lambda v: -val[v])[:12]:
            z = river_level(oo.at[v, "outlet_lon"], oo.at[v, "outlet_lat"])
            n_dem += 1
            if np.isfinite(z0) and np.isfinite(z) and z < z0:
                ok.append(v)
        if ok:
            v = max(ok, key=lambda v: val[v])
            down[u] = v  # so later pits see this link in their loop checks
            out[u] = v
    log(f"DEM bridges at large-river pits: {len(out)} of {len(pits)} pits above {BRIDGE_MIN_KM2:.0f} km2 "
        f"({n_dem} DEM reads)")
    return out


# ------------------------------------------------------------------ graph
def step_graph(g, todo, o, w, root, out, crs, write_store=True):
    import geopandas as gpd

    area = dict(zip(g.uid, g.area_in_ha / 100))
    w = w.copy()
    w["source"] = np.where(w.downstream != "", "raster_walk", "")
    down = dict(zip(w.uid, w.downstream))
    # CoRE's raster stops accumulating at some big confluences (the Ganga plain: the main stem below Prayagraj
    # carries less than the Chambal above it), so no "cell carrying more water" exists downstream of those pits.
    # There, and only there, take CoRE's connectivity layer's downstream MWS, if it does not close a loop.
    cf = root / settings.CORE_CONNECTIVITY
    core_down = {}
    if cf.exists():
        cv = pyogrio.read_dataframe(cf, columns=["uid", "downstream"], read_geometry=False)
        core_down = dict(zip(cv.uid.astype(str), cv.downstream.astype(str)))

    def reaches(x, target):
        seen = set()
        while x and x not in seen:
            if x == target:
                return True
            seen.add(x)
            x = down.get(x, "")
        return False
    n_fb = n_loop = 0
    for u in w.uid[(w.end == "pit")]:
        v = core_down.get(u, "")
        if v and v != u and v in down:
            if reaches(v, u):
                n_loop += 1
                continue
            down[u] = v
            n_fb += 1
    w["downstream"] = w.uid.map(down)
    w.loc[(w.end == "pit") & (w.downstream != ""), ["source", "end"]] = ["core_fallback", "mws"]
    log(f"pits linked by CoRE's connectivity layer: {n_fb}; skipped (would close a loop): {n_loop}")
    hr = hydrorivers_bridges(w, o, g, down, reaches)
    for u, v in hr.items():
        down[u] = v
    w["downstream"] = w.uid.map(down)
    w.loc[w.uid.isin(hr), ["source", "end"]] = ["hydrorivers", "mws"]
    bridged = dem_bridges(w, o, down, reaches) if DEM_BRIDGE else {}
    for u, v in bridged.items():
        down[u] = v
    w["downstream"] = w.uid.map(down)
    w.loc[w.uid.isin(bridged), ["source", "end"]] = ["dem_bridge", "mws"]
    nodes = set(down) | set(v for v in down.values() if v)
    indeg = defaultdict(int)
    for u, v in down.items():
        if v:
            indeg[v] += 1
    acc = {u: area.get(u, 0.0) for u in nodes}
    nup = {u: 0 for u in nodes}
    q, done = [u for u in nodes if indeg[u] == 0], 0
    while q:
        u = q.pop()
        done += 1
        v = down.get(u, "")
        if v:
            acc[v] += acc[u]
            nup[v] += nup[u] + 1
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    ups = defaultdict(list)
    for u, v in down.items():
        if v:
            ups[v].append(u)

    G = w.merge(o, on="uid", how="left").merge(g[["uid", "area_in_ha", "bacode", "sbcode"]], on="uid", how="left")
    G["area_km2"] = G.area_in_ha / 100
    G["drainage_km2_graph"] = G.uid.map(acc)
    G["n_upstream_all"] = G.uid.map(nup)
    G["upstream"] = G.uid.map(lambda u: sorted(ups.get(u, [])))
    head = G[(G.n_upstream_all == 0) & (G.outlet_value > 0) & (G.area_km2 > 1)]
    scale = float(np.median(head.outlet_value / head.area_km2))
    G["drainage_km2_raster"] = G.outlet_value / scale
    (out / "meta.json").write_text(json.dumps({"raster_units_per_km2": scale, "headwater_mws": int(len(head)),
                                               "built": time.strftime("%Y-%m-%d %H:%M")}))
    G["ratio"] = G.drainage_km2_graph / G.drainage_km2_raster

    # CoRE's layer, for comparison
    cf = root / settings.CORE_CONNECTIVITY
    agree_txt = "CoRE connectivity layer not found"
    if cf.exists():
        cv = pyogrio.read_dataframe(cf, columns=["uid", "downstream"], read_geometry=False)
        cv["uid"] = cv.uid.astype(str)
        cv["downstream"] = cv.downstream.astype(str)
        G["core_downstream"] = G.uid.map(dict(zip(cv.uid, cv.downstream))).fillna("")
        both = (G.core_downstream.isin(nodes)) & (G.downstream != "") & (G.source == "raster_walk")
        G["agree_core"] = np.where(both, G.core_downstream == G.downstream, np.nan)
        agree_txt = (f"agreement with CoRE's connectivity layer where both name a downstream MWS: "
                     f"{np.nanmean(G.agree_core.astype(float)):.3f} of {int(both.sum())}")
    cols = ["uid", "downstream", "source", "upstream", "end", "n_upstream_all", "outlet_lon", "outlet_lat", "area_km2",
            "drainage_km2_raster", "drainage_km2_graph", "ratio", "steps", "gap_cells", "jump_cells", "end_lon", "end_lat",
            "bacode", "sbcode"] + [c for c in ("core_downstream", "agree_core") if c in G]
    G[cols].to_parquet(out / "mws_connectivity.parquet", index=False)

    # links as lines (outlet to downstream outlet), GeoParquet
    pos = dict(zip(G.uid, zip(G.outlet_lon, G.outlet_lat)))
    lk = G[G.downstream != ""][["uid", "downstream", "drainage_km2_graph"]].copy()
    lk = lk[lk.downstream.isin(pos)]
    geom = [shapely.LineString([pos[u], pos[v]]) for u, v in zip(lk.uid, lk.downstream)]
    gpd.GeoDataFrame(lk, geometry=geom, crs=crs).to_parquet(out / "mws_links.parquet", index=False)

    # summary
    big = G[G.drainage_km2_raster > 1000]
    rb = big.ratio
    L = [f"MWS routed: {len(G)} (of {len(todo)} asked); accumulation reached {done} of {len(nodes)} nodes "
         f"(a shortfall would mean a loop)",
         f"links: {G.source.value_counts().to_dict()} (core_fallback: pits linked by CoRE's connectivity layer)",
         f"ends: {G.end.value_counts().to_dict()}",
         f"raster scale: median outlet value / own area over {len(head)} headwater MWS = {scale:.4g} per km2 "
         f"(10th-90th pct of the ratio {np.percentile(head.outlet_value / head.area_km2, [10, 90]).round(1).tolist()})",
         f"steps: median {G.steps.median():.0f}, 99th pct {G.steps.quantile(.99):.0f}; walks crossing gaps "
         f"{(G.gap_cells > 0).mean():.3f}",
         agree_txt,
         f"long jumps (> {JUMP} cells, large rivers at pits): {int((G.jump_cells > JUMP).sum())} walks; "
         f"longest {G.jump_cells.max():.0f} cells",
         f"MWS with raster drainage > 1000 km2: {len(big)}; graph/raster median {rb.median():.2f}, "
         f"within 0.75-1.25: {rb.between(0.75, 1.25).mean():.3f}, below 0.5: {(rb < 0.5).mean():.3f}",
         "", "per basin (MWS > 1000 km2 by raster: share within 0.75-1.25; largest graph and raster drainage):"]
    for b, x in G.groupby("bacode"):
        xb = x[x.drainage_km2_raster > 1000]
        L.append(f"  {b}: {len(x)} MWS, ends {x.end.value_counts().to_dict()}, "
                 f"within {xb.ratio.between(0.75, 1.25).mean():.2f} of {len(xb)}, "
                 f"max graph {x.drainage_km2_graph.max():.0f} km2, raster {x.drainage_km2_raster.max():.0f} km2")
    L += ["", "largest shortfalls (graph much below raster):",
          big.sort_values("ratio").head(20)[["uid", "bacode", "drainage_km2_raster", "drainage_km2_graph", "downstream",
                                              "end"]].round(1).to_string(index=False)]
    (out / "summary.txt").write_text("\n".join(L))
    log("\n".join(L))

    if write_store:
        s = G.rename(columns={"uid": "mws_id", "downstream": "downstream_mws"})
        s["upstream_mws"] = s.upstream.map(json.dumps)
        s = s[["mws_id", "downstream_mws", "source", "upstream_mws", "end", "n_upstream_all", "outlet_lon", "outlet_lat",
               "drainage_km2_raster", "drainage_km2_graph"]]
        store.write_dataset(s, "mws", "static", "mwsnet", "mws_connectivity (useful-water-datasets, raster walk)",
                            units={"drainage_km2_raster": "km2", "drainage_km2_graph": "km2",
                                   "outlet_lon": "degree", "outlet_lat": "degree"},
                            notes={"upstream_mws": "JSON list of direct upstream MWS",
                                   "source": "raster_walk, or core_fallback where the raster's flow path stops "
                                             "(CoRE's connectivity layer's downstream)",
                                   "end": "mws: has a downstream MWS; pit; off_mws (sea or border); no_raster",
                                   "n_upstream_all": "count of all MWS upstream"}, log=log)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(settings.CORE_ROOT))
    ap.add_argument("--basin", default=None, help="only the MWS of this basin code (e.g. 04), for a test")
    ap.add_argument("--step", choices=["all", "outlets", "walk", "graph"], default="all")
    ap.add_argument("--workers", type=int, default=settings.WORKERS)
    ap.add_argument("--no-store", action="store_true", help="skip writing the CoRE store form")
    ap.add_argument("--dem-bridge", action="store_true", help="experimental: DEM bridges at large-river pits")
    a = ap.parse_args()
    root = Path(a.root)
    global DEM_BRIDGE
    DEM_BRIDGE = a.dem_bridge
    out = settings.asset_dir("mws_connectivity" + (f"_basin_{a.basin}" if a.basin else ""))
    files = sorted((root / settings.CATCHMENT_RASTER_DIR).glob("*.tif"))
    log(f"catchment raster: {len(files)} tiles; output {out}")
    crs = Mosaic(files[:1]).crs
    g, todo = load_polygons(root, crs, a.basin)
    log(f"MWS polygons: {len(g)}; to route: {len(todo)}")
    if a.step in ("all", "outlets"):
        o = step_outlets(g, todo, files, out, a.workers)
    else:
        o = pd.read_parquet(out / "mws_outlets.parquet")
    if a.step == "outlets":
        return
    if a.step in ("all", "walk"):
        w = step_walk(g, todo, o, files, out, a.workers)
    else:
        w = pd.read_parquet(out / "mws_walks.parquet")
    if a.step == "walk":
        return
    step_graph(g, todo, o, w, root, out, crs, write_store=not a.no_store and not a.basin)


if __name__ == "__main__":
    main()
