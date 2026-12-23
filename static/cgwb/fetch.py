"""CGWB Dynamic Ground Water Resources reports (state GWRA reports 2023-2025) into DATA_DIR/raw/cgwb/state_reports.

CGWB publishes the state reports as PDFs in its publications repository (cgwb.gov.in, Publications > Resource
Assessment), downloadable per year as a zip of all states. The site needs a browser (no stable API), so download
the zips by hand, put them in DATA_DIR/raw/cgwb/downloads/, and run this script: it unpacks every report and names
it GWRA<year>_<State>_<id>.pdf as listed in config/cgwb_state_report_names.csv (members not in the list are named
from their own file name and reported, so a new year can be added to the list).

    .venv/bin/python static/cgwb/fetch.py [--sample]
--sample lists the zips' members and the names they would get, writing nothing.

The national compilations (GWRA 2017, 2020, 2022-2025, with annexures and the GEC-2015 methodology) are at
https://cgwb.gov.in/ground-water-resource-assessment-0; save them in DATA_DIR/raw/cgwb/national/ for reference
(the tables come from the state reports).
"""
import argparse
import csv
import re
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

NAMES = Path(__file__).resolve().parents[2] / "config" / "cgwb_state_report_names.csv"


def target_name(zip_name, member, table):
    hit = table.get((zip_name, member))
    if hit:
        return Path(hit).name
    y = re.search(r"(20\d\d)", zip_name) or re.search(r"(20\d\d)", member)
    ident = re.search(r"_(\d+)\.pdf$", member)
    stem = re.sub(r"[^A-Za-z0-9]+", "_", Path(member).stem)[:60]
    return f"GWRA{y.group(1) if y else 'XXXX'}_{stem}{'_' + ident.group(1) if ident and not stem.endswith(ident.group(1)) else ''}.pdf"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    with open(NAMES, newline="") as fh:
        table = {(r["zip"], r["member"]): r["repo_path"] for r in csv.DictReader(fh)}
    dl = settings.RAW / "cgwb" / "downloads"
    zips = sorted(dl.glob("*.zip"))
    if not zips:
        print(f"no zips in {dl}: download the state report zips from cgwb.gov.in (see this script's header)")
        return
    out = settings.RAW / "cgwb" / "state_reports"
    unknown = 0
    for z in zips:
        zf = zipfile.ZipFile(z)
        for m in zf.namelist():
            if not m.lower().endswith(".pdf"):
                continue
            name = target_name(z.name, Path(m).name, table)
            unknown += (z.name, Path(m).name) not in table
            year = re.search(r"GWRA(20\d\d)", name)
            dest = out / (year.group(1) if year else "unknown") / name
            if a.sample:
                print(f"{z.name} : {m} -> {dest.relative_to(settings.RAW)}")
                continue
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(m))
    print(f"{'would write' if a.sample else 'reports under'} {out}; {unknown} member(s) not in {NAMES.name}")


if __name__ == "__main__":
    main()
