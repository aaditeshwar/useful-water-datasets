"""Pull every candidate table out of the CGWB state GWRA reports.

Pass 1 (fast, pypdfium2): find pages whose text looks like an assessment-unit table
(recharge / extraction words plus many numbers).
Pass 2 (pdfplumber): extract tables from those pages and save them raw, cell text as is.

Output: out/assets/cgwb/cgwb_tables_raw.jsonl, one JSON object per table:
  {file, year, state, page, rows: [[cell, ...], ...]}

Usage: .venv/bin/python static/cgwb/tables_raw.py
"""
import json
import re
import sys
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
SR = settings.RAW / "cgwb" / "state_reports"
OUT = settings.ASSETS / "cgwb" / "cgwb_tables_raw.jsonl"

KEY = re.compile(r"recharge|extraction|extractable|stage of|draft|natural\s+dis", re.I)
NUM = re.compile(r"\b\d+\.\d+\b|\b\d{3,}\b")


def candidate_pages(path):
    pages = []
    pdf = pdfium.PdfDocument(str(path))
    for i in range(len(pdf)):
        t = pdf[i].get_textpage().get_text_range()
        n = len(NUM.findall(t))
        if KEY.search(t) and n >= 40:
            pages.append(i + 1)
        elif pages and pages[-1] == i and n >= 60:
            # continuation page of a table: no header words, but dense numbers right after a table page
            pages.append(i + 1)
    pdf.close()
    return pages


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if not list(SR.glob("*/*.pdf")):
        sys.exit(f"no state report PDFs under {SR} (fetch.py unpacks them; on a machine without them, to_core.py "
                 f"can use an already parsed cgwb_block_resources.csv from DATA_DIR/processed)")
    n_tab = 0
    with open(OUT, "w") as out:
        for f in sorted(SR.glob("*/*.pdf")):
            m = re.match(r"GWRA(\d{4})_(.+)_(\d+)\.pdf", f.name)
            year, state = m.group(1), m.group(2).replace("_", " ")
            try:
                pages = candidate_pages(f)
            except Exception as e:  # unreadable pdf
                print("SKIP", f.name, e, flush=True)
                continue
            if not pages:
                print(f"{f.name}: no candidate pages", flush=True)
                continue
            with pdfplumber.open(str(f)) as pdf:
                for p in pages:
                    try:
                        tables = pdf.pages[p - 1].extract_tables()
                    except Exception as e:
                        print("ERR", f.name, p, e, flush=True)
                        continue
                    for t in tables:
                        if len(t) < 3:
                            continue
                        rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in t]
                        out.write(json.dumps({"file": f.name, "year": year, "state": state, "page": p, "rows": rows}) + "\n")
                        n_tab += 1
            print(f"{f.name}: {len(pages)} pages", flush=True)
    print("tables:", n_tab)


if __name__ == "__main__":
    main()
