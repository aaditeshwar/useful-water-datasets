"""Download the 10 m sugarcane map of India (Di Tommaso et al. 2024, ESSD 16, 4931; GEDI-based, 2019-2022;
Zenodo record 10871164, file india_GEDIS2_v1.zip, about 8 GB: 21 GeoTIFF tiles exported from Earth Engine).

    .venv/bin/python static/sugarcane/fetch.py [--sample]

Output: DATA_DIR/raw/external/sugarcane_gedi/india_GEDIS2_v1.zip and record.json
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, zenodo  # noqa: E402

RECORD = 10871164


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    zenodo.fetch_record(RECORD, settings.raw_dir("external/sugarcane_gedi", a.sample), ("india_*.zip",),
                        sample=a.sample)


if __name__ == "__main__":
    main()
