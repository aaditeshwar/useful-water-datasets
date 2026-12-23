"""Download the 30 m paddy rice maps of South and Southeast Asia, 2015 and 2024 (Zhao et al. 2026, ESSD 18, 5583;
Zenodo record 21349862). Values: 1, 2, 3 = single, double, triple rice.

    .venv/bin/python static/paddy/fetch.py [--sample]

Output: DATA_DIR/raw/external/paddy_ssea/<file>.tif and record.json (licence, file list, checksums)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, zenodo  # noqa: E402

RECORD = 21349862


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    zenodo.fetch_record(RECORD, settings.raw_dir("external/paddy_ssea", a.sample), ("*Paddy*Rice*.tif", "*.tif"),
                        sample=a.sample)


if __name__ == "__main__":
    main()
