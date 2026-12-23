"""Chuphal & Mishra streamflow zips -> parquet (in progress: run --inspect first; the conversion is written once the
files' layout is known).

    .venv/bin/python static/chuphal_mishra/standardise.py --inspect
prints, for each zip: the number of members, the first names, the types of member, and the first bytes of the
first two non-directory members (text) or their structure (netCDF, via xarray, if the member is .nc).
"""
import argparse
import collections
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402


def inspect(z):
    zf = zipfile.ZipFile(z)
    names = [n for n in zf.namelist() if not n.endswith("/")]
    kinds = collections.Counter(Path(n).suffix.lower() for n in names)
    sizes = [zf.getinfo(n).file_size for n in names]
    print(f"== {z.name}: {len(names)} files, types {dict(kinds)}, total {sum(sizes) / 1e6:.0f} MB uncompressed")
    print("   first names:", names[:10])
    print("   last names:", names[-3:])
    for n in names[:2]:
        if n.lower().endswith((".csv", ".txt", ".dat", ".asc")):
            print(f"   --- {n} (first 800 bytes):\n{zf.read(n)[:800].decode('utf-8', 'replace')}")
        elif n.lower().endswith(".nc"):
            import io
            import xarray as xr
            print(f"   --- {n}:\n{xr.open_dataset(io.BytesIO(zf.read(n)))}")
        else:
            print(f"   --- {n}: {zf.getinfo(n).file_size} bytes")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    a = ap.parse_args()
    d = settings.RAW / "streamflow" / "chuphal_mishra"
    zips = sorted(d.glob("*.zip"))
    if not a.inspect:
        sys.exit("conversion not written yet: run with --inspect and send the output")
    for z in zips:
        inspect(z)


if __name__ == "__main__":
    main()
