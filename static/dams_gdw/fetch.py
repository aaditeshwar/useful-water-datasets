"""Download Global Dam Watch v1.0 (Lehner et al. 2024, Scientific Data 11:1069; figshare article 25988293, CC BY 4.0).

GDW v1.0 joins GRanD, GOODD and national inventories: 41,145 barriers worldwide, 7,097 in India, with capacity
(CAP_MCM), catchment (CATCH_SKM), year, main use and river-snapped coordinates (LAT_RIV, LONG_RIV).

    .venv/bin/python static/dams_gdw/fetch.py            # the shapefile package (GDW_v1_0_shp.zip) into DATA_DIR
    .venv/bin/python static/dams_gdw/fetch.py --sample   # article metadata and the first 1 MB only, into out/sample

Output: DATA_DIR/raw/external/gdw/GDW_v1_0_shp.zip (skipped if present), and figshare_article.json (file list, md5).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import http, settings  # noqa: E402

ARTICLE = "https://api.figshare.com/v2/articles/25988293"
WANT = "GDW_v1_0_shp.zip"
SUBDIR = "external/gdw"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    d = settings.raw_dir(SUBDIR, a.sample)
    d.mkdir(parents=True, exist_ok=True)
    art = http.get(ARTICLE).json()
    (d / "figshare_article.json").write_text(json.dumps(art, indent=1))
    files = {f["name"]: f for f in art.get("files", [])}
    print(f"figshare {art.get('title', '')[:80]!r}, version {art.get('version')}: files {sorted(files)}")
    if WANT not in files:
        sys.exit(f"{WANT} is not in the article any more; pick the new file name from the list above")
    f = files[WANT]
    dest = d / WANT
    if dest.exists() and not a.sample:
        print(f"{dest} exists, skipped")
        return
    n = http.download(f["download_url"], dest, max_bytes=(1 << 20) if a.sample else None)
    print(f"wrote {dest} ({n / 1e6:.1f} MB of {f.get('size', 0) / 1e6:.1f} MB; md5 in figshare_article.json: "
          f"{f.get('computed_md5') or f.get('supplied_md5')})")


if __name__ == "__main__":
    main()
