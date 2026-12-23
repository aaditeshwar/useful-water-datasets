"""Per-MWS summaries of large rasters, all of India, in parallel windows.

For each raster window: MWS ids are burnt into the window's grid (rasterize, cell centres), and pixel values are
counted per MWS with bincount. Two kinds of summary:
  classes  counts of given class values per MWS (and of all valid pixels): shares such as paddy or sugarcane
  mean     sum and count of valid values per MWS: means such as soil thickness
A raster much coarser than the MWS (1 km, 0.05 degree) is supersampled: ids are burnt on a grid `supersample`
times finer and each coarse value is repeated, so a value is weighted by the share of the MWS it covers and small
MWS are not lost. MWS that still get no cell take the value at their representative point.
"""
import math
import time
from multiprocessing import get_context

import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio.features import rasterize
from rasterio.windows import Window

_S = {}


def _init(paths, geoms_by_crs, n, mode, classes, nodata_extra, ss):
    _S.update(paths=paths, geoms=geoms_by_crs, n=n, mode=mode, classes=np.asarray(classes or []), extra=nodata_extra,
              ss=ss, trees={c: shapely.STRtree(g) for c, g in geoms_by_crs.items()})


def _window(job):
    path, band, (c0, r0, w, h) = job
    S = _S
    with rasterio.open(path) as ds:
        crs = ds.crs.to_string()
        geoms, tree = S["geoms"][crs], S["trees"][crs]
        win = Window(c0, r0, w, h)
        tf = ds.window_transform(win)
        x0, y1 = tf * (0, 0)
        x1, y0 = tf * (w, h)
        hit = tree.query(shapely.box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        if not len(hit):
            return None
        v = ds.read(band, window=win)
        nod = ds.nodata
    ss = S["ss"]
    if ss > 1:
        tf = tf * tf.scale(1 / ss, 1 / ss)
        v = np.repeat(np.repeat(v, ss, axis=0), ss, axis=1)
    ids = rasterize(((geoms[i], int(i) + 1) for i in hit), out_shape=v.shape, transform=tf, fill=0, dtype="int32")
    ok = ids > 0
    if nod is not None:
        ok &= v != nod
    for x in S["extra"]:
        ok &= v != x
    if S["mode"] == "mean":
        ok &= np.isfinite(v) if v.dtype.kind == "f" else ok
        i = ids[ok] - 1
        return ("mean", np.bincount(i, minlength=S["n"]), np.bincount(i, weights=v[ok].astype("float64"),
                                                                       minlength=S["n"]))
    i = ids[ok] - 1
    out = [np.bincount(i, minlength=S["n"])]
    vv = v[ok]
    for c in S["classes"]:
        out.append(np.bincount(i[vv == c], minlength=S["n"]))
    return ("classes", *out)


def windows(path, size):
    with rasterio.open(path) as ds:
        for r0 in range(0, ds.height, size):
            for c0 in range(0, ds.width, size):
                yield (c0, r0, min(size, ds.width - c0), min(size, ds.height - r0))


def zonal(paths, polys, mode="classes", classes=None, band=1, window=2048, supersample=1, workers=4,
          nodata_extra=(), log=print):
    """paths: raster files (GDAL paths, /vsizip/ fine). polys: GeoDataFrame with uid, geometry (any CRS).
    Returns a DataFrame indexed by uid: n (valid pixels, in supersampled cells) and n_<class> (classes) or mean."""
    n = len(polys)
    by_crs = {}
    for p in paths:
        with rasterio.open(p) as ds:
            c = ds.crs.to_string()
        if c not in by_crs:
            by_crs[c] = polys.to_crs(c).geometry.values
    size = max(64, window // max(1, supersample))
    jobs = [(p, band, w) for p in paths for w in windows(p, size)]
    log(f"zonal {mode}: {len(paths)} raster(s), {len(jobs)} windows, {n} MWS, supersample {supersample}, "
        f"{workers} workers")
    cnt = np.zeros(n)
    acc = np.zeros(n) if mode == "mean" else np.zeros((len(classes or []), n))
    t = time.time()
    with get_context("fork").Pool(workers, initializer=_init,
                                  initargs=(paths, by_crs, n, mode, classes, nodata_extra, supersample)) as pool:
        for k, r in enumerate(pool.imap_unordered(_window, jobs, chunksize=4)):
            if r is not None:
                cnt += r[1]
                if mode == "mean":
                    acc += r[2]
                else:
                    for j, a in enumerate(r[2:]):
                        acc[j] += a
            if k % max(1, len(jobs) // 20) == 0:
                log(f"  {k}/{len(jobs)} windows, {time.time() - t:.0f} s")
    out = pd.DataFrame({"n": cnt}, index=polys.uid.values)
    if mode == "mean":
        out["mean"] = np.where(cnt > 0, acc / np.maximum(cnt, 1), np.nan)
    else:
        for j, c in enumerate(classes):
            out[f"n_{c}"] = acc[j]
    out["point_fallback"] = False
    if mode == "mean" and (cnt == 0).any():  # MWS smaller than any cell centre: the value at a point inside
        miss = np.flatnonzero(cnt == 0)
        pts = polys.geometry.values[miss]
        vals = sample_points(paths, polys.crs, shapely.get_x(shapely.point_on_surface(pts)),
                             shapely.get_y(shapely.point_on_surface(pts)), band)
        out.iloc[miss, out.columns.get_loc("mean")] = vals
        out.iloc[miss, out.columns.get_loc("point_fallback")] = True
    return out


def sample_points(paths, crs, xs, ys, band=1):
    """Value at points (xs, ys in `crs`) from the first raster that covers each; NaN where none or nodata."""
    from pyproj import Transformer
    vals = np.full(len(xs), np.nan)
    for p in paths:
        with rasterio.open(p) as ds:
            tr = Transformer.from_crs(crs, ds.crs, always_xy=True)
            X, Y = tr.transform(xs, ys)
            todo = np.flatnonzero(np.isnan(vals))
            inb = [i for i in todo if ds.bounds.left <= X[i] < ds.bounds.right and ds.bounds.bottom < Y[i] <= ds.bounds.top]
            if not inb:
                continue
            for i, v in zip(inb, ds.sample([(X[i], Y[i]) for i in inb], indexes=band)):
                v = float(v[0])
                if ds.nodata is None or v != ds.nodata:
                    vals[i] = v
    return vals


def mws_polygons(core_root, mws_fgb):
    """All MWS polygons dissolved by uid, EPSG:4326, with area_km2."""
    import pyogrio
    g = pyogrio.read_dataframe(core_root / mws_fgb, columns=["uid", "area_in_ha"])
    g["uid"] = g.uid.astype(str)
    g = g.dissolve("uid", as_index=False, aggfunc="sum").to_crs("EPSG:4326")
    g["area_km2"] = g.area_in_ha / 100
    return g
