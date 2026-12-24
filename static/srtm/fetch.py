"""Download SRTM 1-arcsecond tiles (NASA SRTMGL1 v003, void-filled, from LP DAAC) for a box, for flow directions.

Open with a NASA Earthdata login: the token in EARTHDATA_TOKEN_FILE (.env) is read when needed and sent only to the
Earthdata hosts in common/earthdata.py. Tiles are found by a public CMR search of the box.

    .venv/bin/python static/srtm/fetch.py [--bbox W S E N] [--sample]

Default box: India (68 6 98 38). Output: DATA_DIR/raw/external/srtmgl1/<tile>.SRTMGL1.hgt.zip
--sample: one whole tile (N16E075, in the Krishna basin) into the sample folder.
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import earthdata, settings  # noqa: E402

SHORT, VERSION = "SRTMGL1", "003"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bbox", nargs=4, type=float, default=[68, 6, 98, 38], metavar=("W", "S", "E", "N"))
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    tf = earthdata.token_file()
    if tf is None:
        sys.exit("set EARTHDATA_TOKEN_FILE in .env to a file holding an Earthdata user token")
    bbox = [75.2, 16.2, 75.8, 16.8] if a.sample else a.bbox
    gs = [(t, u) for t, u in earthdata.granules(SHORT, VERSION, bbox) if u.endswith(".hgt.zip")]
    if a.sample:
        gs = [g for g in gs if "N16E075" in g[1]][:1]
    print(f"{len(gs)} tiles in box {bbox}")
    d = settings.raw_dir("external/srtmgl1", a.sample)
    for i, (_, url) in enumerate(gs, 1):
        dest = d / Path(urlsplit(url).path).name
        if dest.exists():
            continue
        n = earthdata.download(url, dest, tf)
        if i % 25 == 0 or a.sample:
            print(f"{i}/{len(gs)} {dest.name} {n / 1e6:.1f} MB", flush=True)
    print("done")


if __name__ == "__main__":
    main()
