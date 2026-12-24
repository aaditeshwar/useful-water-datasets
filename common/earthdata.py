"""NASA Earthdata downloads with a user token, and CMR granule search (no token).

The token is read from the file named by EARTHDATA_TOKEN_FILE (.env) only when a download needs it, and sent only
over HTTPS to the Earthdata hosts in TOKEN_HOSTS. Redirects are followed by hand, so a redirect to a signed storage
address (S3) is followed without the token.
"""
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from common import http

TOKEN_HOSTS = ("urs.earthdata.nasa.gov", "data.ornldaac.earthdata.nasa.gov", "archive.podaac.earthdata.nasa.gov",
               "data.lpdaac.earthdatacloud.nasa.gov")
CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"


def token_file():
    tf = os.environ.get("EARTHDATA_TOKEN_FILE")
    if not tf or not Path(tf).expanduser().exists():
        return None
    return Path(tf).expanduser()


def download(url, dest, tfile, max_bytes=None):
    import requests
    for _ in range(8):
        u = urlsplit(url)
        hdr = dict(http.UA)
        if u.scheme == "https" and u.hostname in TOKEN_HOSTS and not u.username:
            hdr["Authorization"] = "Bearer " + tfile.read_text().strip()
        r = requests.get(url, headers=hdr, stream=True, timeout=600, allow_redirects=False)
        if r.status_code in (301, 302, 303, 307, 308):
            url = requests.compat.urljoin(url, r.headers["Location"])
            r.close()
            continue
        if r.status_code != 200:
            r.close()
            sys.exit(f"download refused: HTTP {r.status_code} from {u.hostname}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part, n = dest.with_suffix(dest.suffix + ".part"), 0
        with r, open(part, "wb") as f:
            for b in r.iter_content(1 << 20):
                f.write(b)
                n += len(b)
                if max_bytes and n >= max_bytes:
                    break
        part.replace(dest)
        return n
    sys.exit("too many redirects")


def granules(short_name, version=None, bbox=None, page_size=2000):
    """CMR granule search (public): list of (title, https data link) for a collection"""
    import requests
    out, page = [], 1
    while True:
        q = {"short_name": short_name, "page_size": page_size, "page_num": page}
        if version:
            q["version"] = version
        if bbox:
            q["bounding_box"] = ",".join(str(v) for v in bbox)
        r = requests.get(CMR, params=q, headers=http.UA, timeout=120)
        r.raise_for_status()
        es = r.json()["feed"]["entry"]
        for e in es:
            links = [lk["href"] for lk in e.get("links", []) if lk.get("href", "").startswith("https://")
                     and lk.get("rel", "").endswith("/data#") and urlsplit(lk["href"]).hostname in TOKEN_HOSTS]
            if links:
                out.append((e.get("title", ""), links[0]))
        if len(es) < page_size:
            return out
        page += 1
