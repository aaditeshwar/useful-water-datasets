"""Download the reconstructed streamflow of Indian river basins, 1951-2021 (Chuphal & Mishra 2023, Scientific Data
10:717; H08 land-surface model routed with mizuRoute at 9,579 river reaches; Zenodo record 15637826, v2,
CC-BY-4.0): Data_daily.zip (about 1.9 GB) and Data_monthly.zip.

    .venv/bin/python static/chuphal_mishra/fetch.py [--sample]

Output: DATA_DIR/raw/streamflow/chuphal_mishra/Data_daily.zip, Data_monthly.zip, record.json (md5 checked)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, zenodo  # noqa: E402

RECORD = 15637826


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    zenodo.fetch_record(RECORD, settings.raw_dir("streamflow/chuphal_mishra", a.sample), ("*.zip",), sample=a.sample)


if __name__ == "__main__":
    main()
