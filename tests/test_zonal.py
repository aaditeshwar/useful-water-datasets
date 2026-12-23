import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio.transform import from_origin

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def write(path, a, x0, y0, res, nodata=None):
    with rasterio.open(path, "w", driver="GTiff", height=a.shape[0], width=a.shape[1], count=1, dtype=a.dtype,
                       crs="EPSG:4326", transform=from_origin(x0, y0, res, res), nodata=nodata) as d:
        d.write(a, 1)


def polys():
    # two MWS: left half and right half of a 0.1 x 0.1 degree square; a tiny MWS inside one coarse cell
    L = shapely.box(77.0, 17.9, 77.05, 18.0)
    R = shapely.box(77.05, 17.9, 77.1, 18.0)
    T = shapely.box(77.051, 17.951, 77.052, 17.952)
    return gpd.GeoDataFrame({"uid": ["L", "R", "T"]}, geometry=[L, R, T], crs="EPSG:4326")


def test_classes(tmp_path):
    from common.zonal import zonal
    a = np.zeros((100, 100), "uint8")
    a[:, :25] = 1          # a quarter of the square (half of L) is class 1
    a[:, 75:] = 2          # half of R is class 2
    a[0:10, 50:] = 255     # nodata strip in R
    write(tmp_path / "c.tif", a, 77.0, 18.0, 0.001, nodata=255)
    z = zonal([str(tmp_path / "c.tif")], polys()[:2], mode="classes", classes=[1, 2], window=64, workers=2)
    assert z.loc["L", "n"] == 5000 and z.loc["L", "n_1"] == 2500
    assert z.loc["R", "n"] == 4500 and z.loc["R", "n_2"] == 2250


def test_mean_supersampled(tmp_path):
    from common.zonal import zonal
    # coarse 0.05 degree cells: 2 x 2 covering the square, values 1, 3 (top) and 5, 7 (bottom)
    a = np.array([[1, 3], [5, 7]], "float32")
    write(tmp_path / "m.tif", a, 77.0, 18.0, 0.05)
    z = zonal([str(tmp_path / "m.tif")], polys(), mode="mean", supersample=50, workers=1)
    assert abs(z.loc["L", "mean"] - 3) < 1e-6 and abs(z.loc["R", "mean"] - 5) < 1e-3  # T overlaps R by one cell
    assert abs(z.loc["T", "mean"] - 3) < 1e-6  # tiny MWS in the top-right cell (value 3)
