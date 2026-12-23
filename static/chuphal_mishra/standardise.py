"""Chuphal & Mishra reconstructed streamflow (H08 + mizuRoute, 1951-2021) -> reaches as GeoParquet and flows as
parquet.

Inputs (fetch.py): DATA_DIR/raw/streamflow/chuphal_mishra/Data_daily.zip (Data_daily/Shapefile/India_stream.*,
Data_daily/H08-Mizu_daily-streamflow_1951-2021.nc.nc, readme) and Data_monthly.zip (Shapefile/, Streamflow/
Streamflow.nc, derived products: Mean_flow, Trend_analysis, high&low_flow, SSI, readme).

The netCDF files are unpacked once into out/sample/tmp/chuphal_mishra/ (they cannot be read inside a zip) and
read with xarray. The flow variable is the one data variable with a time dimension and a reach dimension; the reach
ids are matched to the shapefile's segment id column (printed by --inspect).

Outputs (out/assets/chuphal_mishra/):
  reaches.parquet            GeoParquet lines, the shapefile's attributes (reach id, order, ...)
  monthly.parquet            reach_id, month (first day), q_m3s
  daily/year=<YYYY>.parquet  reach_id, date, q_m3s (one file per year, about 3.5 M rows each)

    .venv/bin/python static/chuphal_mishra/standardise.py --inspect     # structure of everything, writes nothing
    .venv/bin/python static/chuphal_mishra/standardise.py [--skip-daily]
"""
import argparse
import collections
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

RAW = settings.RAW / "streamflow" / "chuphal_mishra"
TMP = settings.SAMPLE / "tmp" / "chuphal_mishra"


def unpack(z, member):
    dest = TMP / Path(member).name
    if not dest.exists() or dest.stat().st_size != zipfile.ZipFile(z).getinfo(member).file_size:
        TMP.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(z) as zf, zf.open(member) as src, open(dest, "wb") as out:
            while b := src.read(1 << 24):
                out.write(b)
    return dest


def shapefile(z):
    import geopandas as gpd
    zf = zipfile.ZipFile(z)
    shp = next(n for n in zf.namelist() if n.endswith("India_stream.shp"))
    return gpd.read_file(f"zip://{z}!{shp}")


def flow_var(ds):
    for name, v in ds.data_vars.items():
        dims = set(v.dims)
        tdim = next((d for d in dims if "time" in d.lower()), None)
        if tdim and len(dims) == 2:
            return name, tdim, next(d for d in dims if d != tdim)
    raise SystemExit(f"no (time, reach) variable in {list(ds.data_vars)}")


def reach_ids(ds, rdim):
    """sSeg has no coordinate: position k is the shapefile's seg_id k + 1 (seg_id runs 1..9579 in file order)."""
    for c in list(ds.coords) + list(ds.data_vars):
        v = ds[c]
        if v.dims == (rdim,) and c != rdim:
            return c, v.values
    return "position + 1", np.arange(1, ds.sizes[rdim] + 1)


def times(ds, tdim):
    """The files' time units do not decode as written (daily decodes 50 years late; monthly uses 'months since'):
    rebuild them from 1951-01-01, one step per day or month, as the readme and file names state (1951-2021)."""
    n = ds.sizes[tdim]
    units = str(ds[tdim].attrs.get("units", ""))
    if "month" in units:
        t = pd.date_range("1951-01-01", periods=n, freq="MS")
    else:
        t = pd.date_range("1951-01-01", periods=n, freq="D")
    assert t[-1].year == 2021, f"{n} steps of {units!r} from 1951 do not end in 2021"
    return t


def check_ids(ids, g):
    assert set(ids) == set(g.seg_id.astype(int)), "reach ids do not match the shapefile's seg_id"


def inspect():
    import xarray as xr
    for z in sorted(RAW.glob("*.zip")):
        zf = zipfile.ZipFile(z)
        names = [n for n in zf.namelist() if not n.endswith("/")]
        print(f"== {z.name}: {len(names)} files, {dict(collections.Counter(Path(n).suffix for n in names))}")
        for n in names:
            print(f"   {n} ({zf.getinfo(n).file_size / 1e6:.1f} MB)")
        rd = next((n for n in names if n.endswith("readme")), None)
        if rd:
            print("   --- readme:\n" + zf.read(rd)[:1500].decode("utf-8", "replace"))
        g = shapefile(z)
        print(f"   --- shapefile: {len(g)} features, crs {g.crs}, columns {list(g.columns)}")
        print(g.drop(columns="geometry").head(3).to_string())
        nc = next(n for n in names if n.endswith((".nc", ".nc.nc")) and ("Streamflow" in n or "streamflow" in n))
        ds = xr.open_dataset(unpack(z, nc), decode_times=False)
        print(f"   --- {nc}:\n{ds}")
        name, tdim, rdim = flow_var(ds)
        idc, ids = reach_ids(ds, rdim)
        t = times(ds, tdim)
        check_ids(ids, g)
        print(f"   time rebuilt: {t[0].date()} .. {t[-1].date()} ({len(t)} steps); ids match seg_id")
        print(f"   flow variable {name} over ({tdim}, {rdim}); reach ids from {idc}: {ids[:5]} ... ({len(ids)}); "
              f"shapefile ids overlapping: {[c for c in g.columns if pd.Series(ids[:50]).isin(g[c]).mean() > 0.5]}")


def convert(skip_daily):
    import xarray as xr
    out = settings.asset_dir("chuphal_mishra")
    zd, zm = RAW / "Data_daily.zip", RAW / "Data_monthly.zip"
    g = shapefile(zm)
    g.to_crs("EPSG:4326").to_parquet(out / "reaches.parquet", index=False)
    print(f"reaches: {len(g)} -> reaches.parquet")
    nm = next(n for n in zipfile.ZipFile(zm).namelist() if n.endswith("Streamflow/Streamflow.nc"))
    ds = xr.open_dataset(unpack(zm, nm), decode_times=False)
    name, tdim, rdim = flow_var(ds)
    _, ids = reach_ids(ds, rdim)
    check_ids(ids, g)
    q = ds[name].transpose(tdim, rdim).values.astype("float32")
    t = times(ds, tdim)
    m = pd.DataFrame({"reach_id": np.tile(ids, len(t)), "month": np.repeat(t.values, len(ids)), "q_m3s": q.ravel()})
    m.to_parquet(out / "monthly.parquet", index=False)
    print(f"monthly: {len(t)} months x {len(ids)} reaches -> monthly.parquet")
    if skip_daily:
        return
    nd = next(n for n in zipfile.ZipFile(zd).namelist() if "daily-streamflow" in n)
    ds = xr.open_dataset(unpack(zd, nd), decode_times=False)  # lazy without dask; one year is read at a time
    name, tdim, rdim = flow_var(ds)
    _, ids = reach_ids(ds, rdim)
    check_ids(ids, g)
    (out / "daily").mkdir(exist_ok=True)
    tall = times(ds, tdim)
    years = tall.year
    for y in np.unique(years):
        f = out / "daily" / f"year={y}.parquet"
        if f.exists():
            continue
        k = np.flatnonzero(years == y)
        sub = ds[name].isel({tdim: k}).transpose(tdim, rdim)
        q = sub.values.astype("float32")
        t = tall[k]
        pd.DataFrame({"reach_id": np.tile(ids, len(t)), "date": np.repeat(t.values, len(ids)),
                      "q_m3s": q.ravel()}).to_parquet(f, index=False)
        print(f"  daily {y}: {len(t)} days", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--inspect", action="store_true")
    ap.add_argument("--skip-daily", action="store_true")
    a = ap.parse_args()
    inspect() if a.inspect else convert(a.skip_daily)


if __name__ == "__main__":
    main()
