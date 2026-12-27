"""Download IMD's daily gridded rainfall (0.25 degree, binary .grd, one file a year) from IMD Pune.

Source: India Meteorological Department, Pune, "Yearly Gridded Rainfall (0.25 x 0.25) data", 1901 onwards
(Pai et al. 2014, MAUSAM 65). Page: https://imdpune.gov.in/cmpg/Griddata/Rainfall_25_Bin.html. No login.
The page's year selector posts the year to rainfall.php and answers with the file; the same request is made here.

    .venv/bin/python dynamic/imd_rain/fetch.py [--years 2017 2025] [--sample]

Output: DATA_DIR/raw/imd_rain/ind<year>_rfp25.grd  (float32, days x 129 latitudes x 135 longitudes, south to north,
from 6.5N 66.5E, missing -999). A file whose size is not days x 129 x 135 x 4 bytes is refused, so an error page is
never kept as data. WHY (2026-12-27): CoRE's rain is JAXA's satellite product; in the Western Ghats it gives about
1,000 mm a year where gauges record several thousand. IMD's grid is built from rain gauges and is the check.
"""
import argparse
import calendar
import socket
import sys
import time
from pathlib import Path

import requests
import urllib3.util.connection as uc

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

URL = "https://imdpune.gov.in/cmpg/Griddata/rainfall.php"
NLAT, NLON = 129, 135


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--years", nargs=2, type=int, default=[2017, 2025])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    uc.allowed_gai_family = lambda: socket.AF_INET  # the machine has no IPv6 route
    d = settings.raw_dir("imd_rain", a.sample)
    d.mkdir(parents=True, exist_ok=True)
    years = [2023] if a.sample else range(a.years[0], a.years[1] + 1)
    ses = requests.Session()
    ses.headers["User-Agent"] = "Mozilla/5.0"
    for y in years:
        dest = d / f"ind{y}_rfp25.grd"
        want = (366 if calendar.isleap(y) else 365) * NLAT * NLON * 4
        if dest.exists() and dest.stat().st_size == want:
            print(f"{y}: already here", flush=True)
            continue
        for attempt in range(3):
            try:
                r = ses.post(URL, data={"rain": str(y)}, timeout=300)
                r.raise_for_status()
                if len(r.content) != want:
                    print(f"{y}: got {len(r.content)} bytes, expected {want}; first bytes {r.content[:60]!r}", flush=True)
                    break
                dest.write_bytes(r.content)
                print(f"{y}: {want / 1e6:.1f} MB", flush=True)
                break
            except requests.RequestException as ex:
                print(f"{y}: {type(ex).__name__}, attempt {attempt + 1}", flush=True)
                time.sleep(30)
    print("done")


if __name__ == "__main__":
    main()
