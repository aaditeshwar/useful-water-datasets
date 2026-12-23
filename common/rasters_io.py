"""Clip rasters to India and write cloud-optimised GeoTIFFs (the asset form of gridded datasets)."""
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds

INDIA_BBOX = (68.0, 6.0, 98.0, 37.5)  # lon/lat box holding India (EPSG:4326)


def open_band_source(path):
    """A path rasterio can read one variable from: netCDF files with several variables give their first data
    variable (not lat/lon/time)."""
    with rasterio.open(path) as ds:
        subs = ds.subdatasets
    if not subs:
        return str(path)
    data = [s for s in subs if not any(s.endswith(":" + v) for v in ("lat", "lon", "latitude", "longitude", "time",
                                                                    "crs", "spatial_ref"))]
    return data[0]


def clip_to_cog(src, dst, bbox=INDIA_BBOX, nodata=None, crs_if_missing="EPSG:4326"):
    """Window of `src` covering bbox (in the raster's CRS, assumed lon/lat) written as a COG. Returns (shape, dtype)."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(open_band_source(src)) as ds:
        w = from_bounds(*bbox, transform=ds.transform).round_offsets().round_lengths()
        a = ds.read(1, window=w, boundless=True, fill_value=ds.nodata if ds.nodata is not None else 0)
        prof = dict(driver="COG", height=a.shape[0], width=a.shape[1], count=1, dtype=a.dtype,
                    crs=ds.crs or crs_if_missing, transform=ds.window_transform(w),
                    nodata=nodata if nodata is not None else ds.nodata, compress="deflate", BLOCKSIZE=512)
    if a.dtype.kind == "f":
        prof["predictor"] = 3
    with rasterio.open(dst, "w", **prof) as o:
        o.write(a, 1)
    return a.shape, a.dtype


def describe(path, sample=2000):
    """One line on a raster: size, CRS, dtype, nodata, and the commonest values of a corner sample."""
    with rasterio.open(open_band_source(path)) as ds:
        a = ds.read(1, window=rasterio.windows.Window(0, 0, min(sample, ds.width), min(sample, ds.height)))
        v, c = np.unique(a, return_counts=True)
        top = sorted(zip(c, v), reverse=True)[:8]
        return (f"{Path(str(path)).name}: {ds.width}x{ds.height}, bands {ds.count}, crs {ds.crs}, res {ds.res}, "
                f"dtype {ds.dtypes[0]}, nodata {ds.nodata}, commonest {[(float(x), int(n)) for n, x in top]}")
