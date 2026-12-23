"""Reading windows and single cells from a set of same-grid GeoTIFF tiles (the CoRE pan-India rasters) without a VRT."""
import math

import numpy as np
import rasterio
from affine import Affine
from rasterio.windows import Window


class Mosaic:
    """Same-grid tiles read as one array by global row and column. A damaged block reads as NaN and is counted."""

    def __init__(self, files, dtype="float64"):
        if not files:
            raise FileNotFoundError("no raster tiles given")
        self.ds = [rasterio.open(f) for f in files]
        d0 = self.ds[0]
        self.dtype = dtype
        self.crs, (self.rx, self.ry) = d0.crs, d0.res
        self.X0 = min(d.bounds.left for d in self.ds)
        self.Y0 = max(d.bounds.top for d in self.ds)
        self.tiles, self.failed = [], 0
        for d in self.ds:
            assert d.crs == self.crs and np.allclose(d.res, d0.res), "tiles differ in CRS or resolution"
            c = round((d.bounds.left - self.X0) / self.rx)
            r = round((self.Y0 - d.bounds.top) / self.ry)
            self.tiles.append((d, r, c, d.height, d.width))

    def rc(self, x, y):
        """Global row, column of the cell holding (x, y)."""
        return math.floor((self.Y0 - y) / self.ry), math.floor((x - self.X0) / self.rx)

    def xy(self, r, c):
        """Centre of global cell (r, c)."""
        return self.X0 + (c + 0.5) * self.rx, self.Y0 - (r + 0.5) * self.ry

    def transform(self, r0, c0):
        return Affine(self.rx, 0, self.X0 + c0 * self.rx, 0, -self.ry, self.Y0 - r0 * self.ry)

    def read(self, xmin, ymin, xmax, ymax, pad=3):
        c0 = math.floor((xmin - self.X0) / self.rx) - pad
        c1 = math.ceil((xmax - self.X0) / self.rx) + pad
        r0 = math.floor((self.Y0 - ymax) / self.ry) - pad
        r1 = math.ceil((self.Y0 - ymin) / self.ry) + pad
        return self.read_rc(r0, r1, c0, c1)

    def read_rc(self, r0, r1, c0, c1):
        """Global rows r0..r1-1, columns c0..c1-1 as one array (NaN where no tile or a damaged block)."""
        out = np.full((r1 - r0, c1 - c0), np.nan, dtype=self.dtype)
        for d, tr, tc, h, w in self.tiles:
            a0, a1 = max(r0, tr), min(r1, tr + h)
            b0, b1 = max(c0, tc), min(c1, tc + w)
            if a0 >= a1 or b0 >= b1:
                continue
            try:
                v = d.read(1, window=Window(b0 - tc, a0 - tr, b1 - b0, a1 - a0)).astype(self.dtype)
            except rasterio.errors.RasterioIOError:
                self.failed += 1
                continue
            if d.nodata is not None:
                v[v == d.nodata] = np.nan
            out[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = v
        return out, self.transform(r0, c0)


class BlockCache:
    """Cell values by global row and column, read and kept in square blocks (least recently used ones dropped)."""

    def __init__(self, reader, block=256, max_blocks=1500):
        self.reader, self.B, self.max = reader, block, max_blocks
        self.cache = {}

    def block(self, k):
        b = self.cache.pop(k, None)
        if b is None:
            if len(self.cache) >= self.max:
                for kk in list(self.cache)[: self.max // 4]:
                    del self.cache[kk]
            b = self.reader(k[0] * self.B, k[1] * self.B, self.B)
        self.cache[k] = b
        return b

    def val(self, r, c):
        k = (r // self.B, c // self.B)
        return self.block(k)[r - k[0] * self.B, c - k[1] * self.B]
