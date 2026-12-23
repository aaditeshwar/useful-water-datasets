"""Small, polite HTTP helpers (standard requests; proxies from the environment, as on the NFS machine)."""
import time
from pathlib import Path

import requests

UA = {"User-Agent": "useful-water-datasets (CoRE Stack; research use)"}


def get(url, retries=4, pause=1.0, **kw):
    kw.setdefault("timeout", 120)
    kw.setdefault("headers", UA)
    for k in range(retries):
        try:
            r = requests.get(url, **kw)
            if r.status_code < 500:
                r.raise_for_status()
                return r
        except requests.RequestException:
            if k == retries - 1:
                raise
        time.sleep(pause * 2 ** k)
    r.raise_for_status()
    return r


def download(url, dest, chunk=1 << 20, max_bytes=None):
    """Stream url to dest (via a .part file); max_bytes stops early (for --sample). Returns bytes written."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    n = 0
    with requests.get(url, stream=True, timeout=300, headers=UA) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for b in r.iter_content(chunk):
                f.write(b)
                n += len(b)
                if max_bytes and n >= max_bytes:
                    break
    part.replace(dest)
    return n
