"""Per-MWS means of the subsurface layers (all of India) into the CoRE store.

Needs the COGs from standardise.py. Means are area-weighted: the 30 arcsec (about 1 km) Pelletier grid is
supersampled 10 times and the 3 arcmin GloFAS grid 50 times, so each MWS gets the share of every cell it covers;
MWS that still get no cell take the value at a point inside them (point_fallback in the asset table).
Pelletier's nodata (and 255, its fill over water) is skipped.

Output: out/assets/thickness_glofas/mws_subsurface.parquet (uid and every mean, with the pixel counts)
        store mws/static, alias thick: average_m, regolith_m, soil_m, sediment_m
        store mws/static, alias glofas: gwloss_mm_day, gwperc_mm_day, lztc_days, uztc_days, lzthreshold_mm
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.zonal import mws_polygons, zonal  # noqa: E402

LAYERS = {  # file stem -> (alias, field, unit, supersample)
    "pelletier_average_thickness_m": ("thick", "average_m", "m", 10),
    "pelletier_regolith_m": ("thick", "regolith_m", "m", 10),
    "pelletier_soil_m": ("thick", "soil_m", "m", 10),
    "pelletier_sediment_m": ("thick", "sediment_m", "m", 10),
    "glofas_GwLoss": ("glofas", "gwloss_mm_day", "mm/day", 50),
    "glofas_GwPercValue": ("glofas", "gwperc_mm_day", "mm/day", 50),
    "glofas_LZTC": ("glofas", "lztc_days", "day", 50),
    "glofas_UZTC": ("glofas", "uztc_days", "day", 50),
    "glofas_LZthreshold": ("glofas", "lzthreshold_mm", "mm", 50),
}
SOURCE = {"thick": "Pelletier et al. 2016, ORNL DAAC 1304 (doi:10.3334/ORNLDAAC/1304)",
          "glofas": "GloFAS v4.0 calibrated LISFLOOD parameters (JRC open data)"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workers", type=int, default=settings.WORKERS)
    a = ap.parse_args()
    d = settings.ASSETS / "thickness_glofas"
    polys = mws_polygons(settings.CORE_ROOT, settings.MWS_FGB)
    res = pd.DataFrame({"uid": polys.uid})
    for stem, (alias, field, unit, ss) in LAYERS.items():
        f = d / f"{stem}.tif"
        if not f.exists():
            print(f"missing {f.name}, skipped")
            continue
        z = zonal([str(f)], polys[["uid", "geometry"]], mode="mean", supersample=ss, workers=a.workers,
                  nodata_extra=(255,) if alias == "thick" else ())
        res[field] = z["mean"].values
        res[f"{field}__n"] = z["n"].values
        res[f"{field}__point"] = z["point_fallback"].values
        print(f"{field}: MWS with a value {res[field].notna().sum()} of {len(res)}, by point {z.point_fallback.sum()}, "
              f"median {res[field].median():.3g}")
    res.to_parquet(d / "mws_subsurface.parquet", index=False)
    for alias in ("thick", "glofas"):
        cols = [v[1] for k, v in LAYERS.items() if v[0] == alias and v[1] in res]
        if cols:
            store.write_dataset(res[["uid"] + cols].rename(columns={"uid": "mws_id"}), "mws", "static", alias,
                                SOURCE[alias], units={v[1]: v[2] for v in LAYERS.values() if v[0] == alias})


if __name__ == "__main__":
    main()
