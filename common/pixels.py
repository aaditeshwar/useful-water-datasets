"""Pixel areas of lon/lat or projected rasters."""
import math

import numpy as np
import rasterio


def pixel_km2(path, lat):
    """Area of one pixel (km2) at latitude `lat` (scalar or array)."""
    with rasterio.open(path) as ds:
        rx, ry = abs(ds.res[0]), abs(ds.res[1])
        if ds.crs and ds.crs.is_geographic:
            return rx * 111.32 * np.cos(np.radians(lat)) * ry * 110.57
        return rx * ry / 1e6 + 0 * np.asarray(lat, float)
