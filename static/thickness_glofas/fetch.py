"""Download the subsurface layers: Pelletier et al. soil, regolith and sediment thickness, and GloFAS v4 groundwater
parameters.

1. Pelletier, J.D. et al. (2016) Global 1-km gridded thickness of soil, regolith, and sedimentary deposit layers.
   ORNL DAAC, doi:10.3334/ORNLDAAC/1304. Free, but ORNL DAAC asks for a NASA Earthdata login: put an Earthdata
   user token in a file and set EARTHDATA_TOKEN_FILE in .env (the token is read when needed and sent only to
   data.ornldaac.earthdata.nasa.gov / urs.earthdata.nasa.gov). Without a token the script prints where to download
   the zip by hand.
2. GloFAS v4.0 calibrated LISFLOOD parameters (JRC, open; 3 arcmin): GwLoss, GwPercValue, LZTC, LZthreshold, UZTC
   from jeodpp.jrc.ec.europa.eu (no login).

    .venv/bin/python static/thickness_glofas/fetch.py [--only glofas|pelletier] [--sample]

Output: DATA_DIR/raw/external/pelletier_thickness/Global_Soil_Regolith_Sediment_1304.zip
        DATA_DIR/raw/external/glofas_v4_params/<NAME>_GloFASv40.nc
--sample downloads the first 1 MB of one GloFAS file into out/sample/ (checks the address works).
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import http, settings  # noqa: E402

GLOFAS = ("https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/LISFLOOD_static_and_parameter_maps_for_GloFAS/"
          "GloFASv4.0_calibrated_parameters/{}_GloFASv40.nc")
GLOFAS_VARS = ["GwLoss", "GwPercValue", "LZTC", "LZthreshold", "UZTC"]
PELLETIER_PAGE = "https://daac.ornl.gov/cgi-bin/dsviewer.pl?ds_id=1304"
# ORNL DAAC serves whole datasets as bundles (the old .../global_soil/.../comp/ path now answers 404)
PELLETIER_ZIP = "https://data.ornldaac.earthdata.nasa.gov/protected/bundle/Global_Soil_Regolith_Sediment_1304.zip"


def glofas(sample):
    d = settings.raw_dir("external/glofas_v4_params", sample)
    for v in GLOFAS_VARS[:1] if sample else GLOFAS_VARS:
        dest = d / f"{v}_GloFASv40.nc"
        if dest.exists() and not sample:
            print("have", dest.name)
            continue
        n = http.download(GLOFAS.format(v), dest, max_bytes=(1 << 20) if sample else None)
        print(f"{dest} {n / 1e6:.1f} MB")


TOKEN_HOSTS = ("data.ornldaac.earthdata.nasa.gov", "urs.earthdata.nasa.gov")


def earthdata_download(url, dest, token_file, max_bytes=None):
    """Follow redirects by hand: the token goes only to Earthdata hosts over HTTPS; a redirect elsewhere (a signed
    storage address) is followed without it."""
    import requests
    from urllib.parse import urlsplit
    for _ in range(8):
        u = urlsplit(url)
        hdr = dict(http.UA)
        if u.scheme == "https" and u.hostname in TOKEN_HOSTS and not u.username:
            hdr["Authorization"] = "Bearer " + token_file.read_text().strip()
        r = requests.get(url, headers=hdr, stream=True, timeout=600, allow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308):
            url = requests.compat.urljoin(url, r.headers["Location"])
            r.close()
            continue
        if r.status_code != 200:
            r.close()
            sys.exit(f"download refused: HTTP {r.status_code} from {u.hostname}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part, n = dest.with_suffix(".part"), 0
        with r, open(part, "wb") as f:
            for b in r.iter_content(1 << 20):
                f.write(b)
                n += len(b)
                if max_bytes and n >= max_bytes:
                    break
        part.replace(dest)
        return n
    sys.exit("too many redirects")


def pelletier(sample):
    d = settings.raw_dir("external/pelletier_thickness", sample)
    dest = d / "Global_Soil_Regolith_Sediment_1304.zip"
    if dest.exists() and not sample:
        print("have", dest.name)
        return
    tf = os.environ.get("EARTHDATA_TOKEN_FILE")
    if not tf or not Path(tf).expanduser().exists():
        print("Pelletier thickness needs a NASA Earthdata login. Either set EARTHDATA_TOKEN_FILE in .env to a file "
              f"holding an Earthdata user token, or download the zip from {PELLETIER_PAGE} and save it as {dest}")
        return
    n = earthdata_download(PELLETIER_ZIP, dest, Path(tf).expanduser(), max_bytes=(1 << 20) if sample else None)
    print(f"{dest} {n / 1e6:.1f} MB")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", choices=["glofas", "pelletier"])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    if a.only in (None, "glofas"):
        glofas(a.sample)
    if a.only in (None, "pelletier"):
        pelletier(a.sample)


if __name__ == "__main__":
    main()
