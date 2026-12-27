"""Download SRTM 1-arcsecond tiles (NASA SRTMGL1 v003, void-filled, from LP DAAC) for a box, for flow directions.

Open with a NASA Earthdata login: the token in EARTHDATA_TOKEN_FILE (.env) is read when needed and sent only to the
Earthdata hosts in common/earthdata.py. Tiles are found by a public CMR search of the box.

    .venv/bin/python static/srtm/fetch.py [--bbox W S E N] [--sample] [--source nasa|aws]

Default box: India (68 6 98 38). Output: DATA_DIR/raw/external/srtmgl1/<tile>.SRTMGL1.hgt.zip
--sample: one whole tile (N16E075, in the Krishna basin) into the sample folder.

--source aws (2026-12-27): the same 1 degree x 1 degree, 1-arcsecond HGT tiles from the AWS Open Data "Terrain Tiles"
set (bucket elevation-tiles-prod, folder skadi; Mapzen/Tilezen), fetched without any login or token. WHY: LP DAAC
served about 9 tiles an hour and stopped on HTTP 502. The set is a composite: SRTM on land between 60N and 56S, with
other sources filling voids and water, so heights can differ from SRTMGL1 at voids; tiles already present from NASA
are kept and not fetched again. Output: DATA_DIR/raw/external/srtm_skadi/<tile>.hgt.gz (gzip of the plain .hgt).
A tile that does not exist (open sea) answers 404 and is skipped.
"""
import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import earthdata, settings  # noqa: E402

SHORT, VERSION = "SRTMGL1", "003"


AWS = "https://s3.amazonaws.com/elevation-tiles-prod/skadi"


def aws(a):
    """anonymous download of the box's tiles from the AWS Terrain Tiles bucket; IPv4 only (the machine has no IPv6
    route and a request can otherwise hang); written to a .part file first so a broken transfer leaves no tile"""
    import math
    import socket
    import time

    import requests
    import urllib3.util.connection as uc

    uc.allowed_gai_family = lambda: socket.AF_INET
    w, s_, e, n = [75.2, 16.2, 75.8, 16.8] if a.sample else a.bbox
    tiles = [f"{'N' if la >= 0 else 'S'}{abs(la):02d}{'E' if lo >= 0 else 'W'}{abs(lo):03d}"
             for la in range(math.floor(s_), math.ceil(n)) for lo in range(math.floor(w), math.ceil(e))]
    d = settings.raw_dir("external/srtm_skadi", a.sample)
    d.mkdir(parents=True, exist_ok=True)
    nasa = settings.raw_dir("external/srtmgl1", a.sample)
    print(f"{len(tiles)} tiles in box {[w, s_, e, n]}", flush=True)
    got = kept = sea = 0
    ses = requests.Session()
    for i, t in enumerate(tiles, 1):
        dest = d / f"{t}.hgt.gz"
        if dest.exists() or (nasa / f"{t}.SRTMGL1.hgt.zip").exists():
            kept += 1
            continue
        for attempt in range(4):
            try:
                r = ses.get(f"{AWS}/{t[:3]}/{t}.hgt.gz", timeout=120, stream=True)
                if r.status_code == 404:
                    sea += 1
                    break
                r.raise_for_status()
                part = dest.with_suffix(".part")
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                part.rename(dest)
                got += 1
                break
            except requests.RequestException as ex:
                print(f"{t}: {type(ex).__name__}, attempt {attempt + 1}", flush=True)
                time.sleep(20 * (attempt + 1))
        else:
            print(f"{t}: failed after 4 attempts", flush=True)
        if i % 10 == 0:
            print(f"{i}/{len(tiles)}: {got} fetched, {kept} already here, {sea} not in the set", flush=True)
    print(f"done: {got} fetched, {kept} already here, {sea} not in the set (sea)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bbox", nargs=4, type=float, default=[68, 6, 98, 38], metavar=("W", "S", "E", "N"))
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--source", choices=["nasa", "aws"], default="nasa")
    a = ap.parse_args()
    if a.source == "aws":
        return aws(a)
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
