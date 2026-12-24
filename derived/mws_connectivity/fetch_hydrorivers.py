"""Download HydroRIVERS v1.0 for Asia (Lehner & Grill 2013; hydrosheds.org; free for scientific, educational and
commercial use, attribution required). Used by build.py to link MWS whose raster flow path ends in a pit (CoRE's
catchment raster stops at big confluences on the Ganga plain).

    .venv/bin/python derived/mws_connectivity/fetch_hydrorivers.py [--sample]

Output: DATA_DIR/raw/external/hydrorivers/HydroRIVERS_v10_as_shp.zip (91 MB)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import http, settings  # noqa: E402

URL = "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_as_shp.zip"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    dest = settings.raw_dir("external/hydrorivers", a.sample) / "HydroRIVERS_v10_as_shp.zip"
    if dest.exists() and not a.sample:
        print("have", dest)
        return
    n = http.download(URL, dest, max_bytes=(1 << 20) if a.sample else None)
    print(f"{dest} {n / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
