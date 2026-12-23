"""CGWB state GWRA reports -> one assessment-unit table (both steps in turn).

1. tables_raw.py        candidate tables out of every state report PDF (pypdfium2 to find pages, pdfplumber to read)
2. tables_normalise.py  columns mapped to variables, units merged across pages, checks (stage of extraction,
                        recharge and extraction sums)
Outputs (out/assets/cgwb/): cgwb_tables_raw.jsonl, cgwb_block_resources.csv (one row per report x assessment unit,
hectare metres), cgwb_block_resources_long.csv.gz, qa/cgwb_parse_log.csv

    .venv/bin/python static/cgwb/standardise.py [--skip-raw]
"""
import argparse
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--skip-raw", action="store_true", help="reuse cgwb_tables_raw.jsonl")
    a = ap.parse_args()
    sys.argv = sys.argv[:1]
    if not a.skip_raw:
        runpy.run_path(str(HERE / "tables_raw.py"), run_name="__main__")
    runpy.run_path(str(HERE / "tables_normalise.py"), run_name="__main__")


if __name__ == "__main__":
    main()
