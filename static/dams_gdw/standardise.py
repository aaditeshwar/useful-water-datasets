"""Global Dam Watch barriers in India as one GeoParquet of points at their river-snapped coordinates.

Input : DATA_DIR/raw/external/gdw/GDW_v1_0_shp.zip (fetch.py); the barrier attribute table GDW_barriers_v1_0.txt in it
Output: out/assets/dams_gdw/gdw_india.parquet   one point per barrier (EPSG:4326), columns kept as GDW names them:
        GDW_ID, DAM_NAME, RIVER, YEAR_DAM, CAP_MCM, CATCH_SKM, AREA_SKM, DAM_HGT_M, MAIN_USE, ... (those present),
        LAT_RIV, LONG_RIV; -99 (GDW's "no value") becomes empty. GDW leaves dam coordinates blank in v1.0, so the
        river-snapped point is the location.

    .venv/bin/python static/dams_gdw/standardise.py
"""
import io
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

NUM = ["CAP_MCM", "CATCH_SKM", "AREA_SKM", "DAM_HGT_M", "DAM_LEN_M", "DIS_AVG_LS", "DOR_PC", "DEPTH_M", "YEAR_DAM",
       "LAT_RIV", "LONG_RIV"]
KEEP = ["GDW_ID", "GRAND_ID", "DAM_NAME", "RES_NAME", "RIVER", "ADMIN_UNIT", "NEAR_CITY", "YEAR_DAM", "DAM_TYPE",
        "MAIN_USE", "USE_IRRI", "USE_ELEC", "USE_SUPP", "USE_FCON", "CAP_MCM", "AREA_SKM", "CATCH_SKM", "DAM_HGT_M",
        "DAM_LEN_M", "DIS_AVG_LS", "DOR_PC", "DEPTH_M", "QUALITY", "ORIG_SRC", "LAT_RIV", "LONG_RIV"]


def load(zip_path):
    z = zipfile.ZipFile(zip_path)
    name = next(n for n in z.namelist() if n.endswith("GDW_barriers_v1_0.txt"))
    g = pd.read_csv(io.BytesIO(z.read(name)), sep=None, engine="python", encoding="latin-1")
    for c in NUM:
        if c in g:
            g[c] = pd.to_numeric(g[c], errors="coerce").replace(-99, np.nan)
    return g


def main():
    src = settings.RAW / "external/gdw/GDW_v1_0_shp.zip"
    g = load(src)
    g = g[g.COUNTRY.astype(str).str.contains("India") & g.LAT_RIV.notna() & g.LONG_RIV.notna()]
    g = g[[c for c in KEEP if c in g]].reset_index(drop=True)
    gp = gpd.GeoDataFrame(g, geometry=gpd.points_from_xy(g.LONG_RIV, g.LAT_RIV), crs="EPSG:4326")
    out = settings.asset_dir("dams_gdw") / "gdw_india.parquet"
    gp.to_parquet(out, index=False)
    print(f"{len(gp)} barriers in India -> {out}; capacity known for {gp.CAP_MCM.notna().sum()} "
          f"({gp.CAP_MCM.sum():.0f} MCM), catchment for {gp.CATCH_SKM.notna().sum()}; columns {list(g.columns)}")


if __name__ == "__main__":
    main()
