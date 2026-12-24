"""Download the JPL GRACE/GRACE-FO mascon grid (RL06.3, CRI-filtered, 0.5 deg, monthly liquid water equivalent).

Source: PO.DAAC, collection TELLUS_GRAC-GRFO_MASCON_CRI_GRID_RL06.3_V4 (Watkins et al. 2015; Wiese et al. 2016),
open with a NASA Earthdata login: the token in EARTHDATA_TOKEN_FILE (.env) is read when needed and sent only to the
Earthdata hosts in common/earthdata.py.

    .venv/bin/python static/grace/fetch.py [--sample]

Output: DATA_DIR/raw/external/grace_jpl_mascon/<granule>.nc (and the land/ocean and scale-factor files listed with it)
--sample: the first 1 MB of the main grid into the sample folder (checks access works).
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import earthdata, settings  # noqa: E402

SHORT = "TELLUS_GRAC-GRFO_MASCON_CRI_GRID_RL06.3_V4"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    tf = earthdata.token_file()
    if tf is None:
        sys.exit("set EARTHDATA_TOKEN_FILE in .env to a file holding an Earthdata user token")
    gs = earthdata.granules(SHORT)
    if not gs:
        sys.exit(f"CMR lists no granules with https links for {SHORT}")
    d = settings.raw_dir("external/grace_jpl_mascon", a.sample)
    for title, url in gs[:1] if a.sample else gs:
        dest = d / Path(urlsplit(url).path).name
        if dest.exists() and not a.sample:
            print("have", dest.name)
            continue
        n = earthdata.download(url, dest, tf, max_bytes=(1 << 20) if a.sample else None)
        print(f"{dest.name} {n / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
