"""Subsurface layers clipped to India as cloud-optimised GeoTIFFs.

Inputs (fetch.py; DATA_DIR/raw/external/):
  pelletier_thickness/Global_Soil_Regolith_Sediment_1304.zip (read in place) or its unpacked folder
  glofas_v4_params/<NAME>_GloFASv40.nc
Outputs (out/assets/thickness_glofas/), lon/lat box 68-98 E, 6-37.5 N, values as published:
  pelletier_average_thickness_m.tif     average soil + sedimentary deposit thickness (m), 30 arcsec
  pelletier_regolith_m.tif              upland hill-slope regolith thickness (m)
  pelletier_soil_m.tif                  upland hill-slope soil thickness (m)
  pelletier_sediment_m.tif              upland valley-bottom and lowland sedimentary deposit thickness (m)
  glofas_<NAME>.tif                     GloFAS v4 calibrated parameters, 3 arcmin: GwLoss and GwPercValue (mm/day),
                                        LZTC and UZTC (days), LZthreshold (mm)

    .venv/bin/python static/thickness_glofas/standardise.py [--inspect]
--inspect only prints each input's size, CRS, data type, nodata and commonest values.
"""
import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
from common.rasters_io import clip_to_cog, describe  # noqa: E402

PELLETIER = {
    "average_thickness_m": "average_soil_and_sedimentary-deposit_thickness.tif",
    "regolith_m": "upland_hill-slope_regolith_thickness.tif",
    "soil_m": "upland_hill-slope_soil_thickness.tif",
    "sediment_m": "upland_valley-bottom_and_lowland_sedimentary_deposit_thickness.tif",
}
GLOFAS = ["GwLoss", "GwPercValue", "LZTC", "LZthreshold", "UZTC"]


def pelletier_sources():
    d = settings.RAW / "external/pelletier_thickness"
    z = d / "Global_Soil_Regolith_Sediment_1304.zip"
    out = {}
    for k, name in PELLETIER.items():
        hits = list(d.glob(f"**/{name}"))
        if hits:
            out[k] = str(hits[0])
        elif z.exists():
            inner = next((n for n in zipfile.ZipFile(z).namelist() if n.endswith(name)), None)
            if inner:
                out[k] = f"/vsizip/{z}/{inner}"
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    ps = pelletier_sources()
    gs = {v: settings.RAW / "external/glofas_v4_params" / f"{v}_GloFASv40.nc" for v in GLOFAS}
    gs = {k: str(p) for k, p in gs.items() if p.exists()}
    print(f"Pelletier layers found: {sorted(ps)}; GloFAS: {sorted(gs)}")
    if a.inspect:
        for p in list(ps.values()) + list(gs.values()):
            print(" ", describe(p))
        return
    out = settings.asset_dir("thickness_glofas")
    for k, src in ps.items():
        shape, dt = clip_to_cog(src, out / f"pelletier_{k}.tif")
        print(f"pelletier_{k}.tif {shape} {dt}")
    for k, src in gs.items():
        shape, dt = clip_to_cog(src, out / f"glofas_{k}.tif")
        print(f"glofas_{k}.tif {shape} {dt}")


if __name__ == "__main__":
    main()
