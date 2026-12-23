"""A tiny synthetic CoRE mount for tests: a catchment-area raster, MWS polygons and the basin tables.

Landscape: a 60 x 90 cell grid (0.001 degree cells) draining east along a river on row 30; catchment area in
hectares grows downstream. Three MWS in a row (west to east: A, B, C) plus a side MWS D north of B whose water
joins the river inside B. Expected graph: A -> B, D -> B, B -> C, C -> off the raster (off_mws or pit).
"""
import sqlite3
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio.transform import from_origin

X0, Y0, RES = 77.0, 18.0, 0.001
NR, NC = 60, 90
CELL_HA = 1.0  # pretend each cell is one hectare


def catchment():
    """D8-like accumulation for a valley draining to row 30 and then east."""
    acc = np.zeros((NR, NC))
    col_in = np.zeros(NC)
    for c in range(NC):
        up = np.arange(0, 30)
        down = np.arange(31, NR)
        acc[up, c] = up + 1                      # north slope: row k holds k+1 cells
        acc[down, c] = (NR - down)               # south slope accumulates northwards
        col_in[c] = 30 + (NR - 31) + 1           # all cells of the column reach the river cell
    river = np.cumsum(col_in)
    acc[30, :] = river
    # a tributary channel down column 45 from D (rows 0-19) through B to the river
    acc[0:30, 45] = 100 + np.arange(30) * 30
    return (acc * CELL_HA).astype("float32")


def polygons():
    def box(c0, c1, r0, r1):
        return shapely.box(X0 + c0 * RES, Y0 - r1 * RES, X0 + c1 * RES, Y0 - r0 * RES)
    A = box(0, 30, 0, NR)
    D = box(30, 60, 0, 20)
    B = box(30, 60, 20, NR)
    C = box(60, NC, 0, NR)
    return gpd.GeoDataFrame({"uid": ["9_1", "9_4", "9_2", "9_3"]}, geometry=[A, D, B, C], crs="EPSG:4326")


def make_mount(root):
    root = Path(root)
    rd = root / "original/pan_india/drainage_layers/catchment_area_single_flow_maps_raster_catchment_area_singleflow"
    rd.mkdir(parents=True, exist_ok=True)
    acc = catchment()
    # two tiles side by side, to exercise the mosaic
    for k, (c0, c1) in enumerate(((0, 45), (45, NC))):
        tf = from_origin(X0 + c0 * RES, Y0, RES, RES)
        with rasterio.open(rd / f"tile_{k}.tif", "w", driver="GTiff", height=NR, width=c1 - c0, count=1,
                           dtype="float32", crs="EPSG:4326", transform=tf, nodata=-9999) as d:
            d.write(acc[:, c0:c1], 1)
    g = polygons()
    g["area_in_ha"] = g.geometry.to_crs(32643).area / 1e4
    (root / "base_layers/basins").mkdir(parents=True, exist_ok=True)
    g.to_file(root / "base_layers/Microwatershed_v2_with_details.fgb", driver="FlatGeobuf")
    con = sqlite3.connect(root / "base_layers/basins/pan_india_basins.gpkg")
    con.execute("create table tehsil_subbasin_mws (bacode text, sbcode text, state_slug text, district_slug text, "
                "tehsil_slug text, mws_uid text, watershed_code text, area_in_ha real)")
    for u, ar in zip(g.uid, g.area_in_ha):
        teh = "west_tehsil" if u in ("9_1",) else "east_tehsil"
        con.execute("insert into tehsil_subbasin_mws values ('04','04A','maharashtra','pune',?,?,'',?)", (teh, u, ar))
    # one MWS that straddles two tehsils
    con.execute("insert into tehsil_subbasin_mws values ('04','04A','maharashtra','pune','west_tehsil','9_2','',1)")
    con.commit()
    con.close()
    return root
