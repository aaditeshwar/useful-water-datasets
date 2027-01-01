"""Download FAO AQUASTAT's district table of irrigated area in India (Global Map of Irrigation Areas, GMIA v5).

Source: https://www.fao.org/aquastat/en/geospatial-information/global-maps-irrigated-areas/irrigation-by-country/country/IND
The page links one Excel file, held in FAO's own storage bucket (the URL below; no login, no key). It has two
sheets, IND_State and IND_District: area equipped for irrigation (total, with groundwater, with surface water) and
area actually irrigated, in hectares, for 581 districts. Reference year about 2001 (Agricultural Census 2000/01,
Minor Irrigation Census, Input Survey 2001/02), on the district boundaries of that time.

WHY it is here: CoRE's canal layer has lines only (command area and discharge are empty for Uttar Pradesh), and the
Minor Irrigation census flags few villages as lying in a major or medium command. The surface-water share of each
district's irrigated area is the only all-India figure we hold for where canal water is applied.

    .venv/bin/python static/fao_gmia/fetch.py [--sample]

Output: DATA_DIR/raw/fao_gmia/IND-gmia.xls (114 KB). --sample: the first 20 KB into the sample folder.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import http, settings  # noqa: E402

URL = "https://storage.googleapis.com/fao-aquastat.appspot.com/irrigation/docs/IND-gmia.xls"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    dest = settings.raw_dir("fao_gmia", a.sample) / "IND-gmia.xls"
    if dest.exists() and not a.sample:
        print("have", dest)
        return
    n = http.download(URL, dest, max_bytes=20_000 if a.sample else None)
    print(f"{dest} {n / 1e3:.0f} KB")


if __name__ == "__main__":
    main()
