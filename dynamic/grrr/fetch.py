"""Google Runoff Reanalysis & Reforecast (GRRR) daily streamflow for river points in India, kept up to date.

GRRR (CC-BY-4.0) gives daily streamflow (m3/s) from Google's AI semi-distributed model at ~970k HydroBASINS level-12
outlets ("subhybas_<id>"), 1981 to the latest model run, left-labelled (value at T = mean over [T, T+1 day]); the
flow is for all the area draining to that outlet. Public, anonymous Cloud Storage (from Google's GRRR Colab):
  gs://flood-forecasting/hydrologic_predictions/<model>/reanalysis/streamflow.zarr/       (time, gauge_id)
  gs://flood-forecasting/hydrologic_predictions/<model>/subhybas_outlet_locations_UNOFFICIAL.zarr/
Chunks are 128 gauges x the whole period, so fetching by gauge is cheap.

Updating: parts already saved are kept; a run fetches only the days after the last day saved (to the zarr's last
day), into new part files tagged with their dates. A new model version (--model) is a new folder.

    .venv-grrr/bin/python dynamic/grrr/fetch.py [--model distributed_model_2026_11] [--start 2015-01-01]
    .venv-grrr/bin/python dynamic/grrr/fetch.py --inspect     # print the datasets' structure only
    .venv-grrr/bin/python dynamic/grrr/fetch.py --sample      # 20 outlets, 30 days, into out/sample/
Needs zarr >= 3, so Python >= 3.11 (.venv-grrr, requirements-grrr.txt). Through a proxy, set http(s)_proxy.

Output: DATA_DIR/raw/streamflow/grrr/outlets_box.csv (gauge_id, lat, lon: outlets in India's box with reanalysis)
        DATA_DIR/raw/streamflow/grrr/reanalysis_<first>_<last>_part<k>.parquet (time, gauge_id, streamflow), 2,000
        outlets each. (groundwater-modelling's download used the tag 2015_2026; such parts are read as they are.)
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

OPTS = dict(token="anon", session_kwargs={"trust_env": True})


def open_zarr(model, path):
    """gs:// through gcsfs first; newer gcsfs looks the bucket up over gRPC, which an HTTP proxy does not pass, so
    fall back to the same public objects over plain HTTPS (storage.googleapis.com), which honours http(s)_proxy."""
    rel = f"flood-forecasting/hydrologic_predictions/{model}/{path}"
    try:
        return xr.open_zarr(store=f"gs://{rel}", chunks=None, storage_options=OPTS)
    except Exception as e:  # noqa: BLE001
        print(f"gs:// failed ({type(e).__name__}); reading over HTTPS", flush=True)
        return xr.open_zarr(store=f"https://storage.googleapis.com/{rel}", chunks=None,
                            storage_options={"client_kwargs": {"trust_env": True}})


def last_saved_day(out):
    """Latest day in any saved part (the max of its time column)."""
    days = []
    for f in out.glob("reanalysis_*_part*.parquet"):
        t = pd.read_parquet(f, columns=["time"]).time
        if len(t):
            days.append(t.max())
    return max(days) if days else None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="distributed_model_2026_11")
    ap.add_argument("--inspect", action="store_true")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--start", default="2015-01-01", help="first day when nothing is saved yet")
    ap.add_argument("--bbox", default="68,6,98,37.5", help="lon_min,lat_min,lon_max,lat_max")
    ap.add_argument("--batch", type=int, default=2000)
    a = ap.parse_args()
    rea = open_zarr(a.model, "reanalysis/streamflow.zarr/")
    loc = open_zarr(a.model, "subhybas_outlet_locations_UNOFFICIAL.zarr/")
    if a.inspect:
        print(rea)
        print(loc)
        print("reanalysis chunks:", {k: v.encoding.get("chunks") for k, v in rea.data_vars.items()})
        return
    out = settings.raw_dir("streamflow/grrr", a.sample)
    out.mkdir(parents=True, exist_ok=True)
    df = loc.to_dataframe().reset_index()
    lat = next(c for c in df.columns if c.lower() in ("lat", "latitude"))
    lon = next(c for c in df.columns if c.lower() in ("lon", "long", "longitude"))
    x0, y0, x1, y1 = map(float, a.bbox.split(","))
    box = df[df[lon].between(x0, x1) & df[lat].between(y0, y1)][["gauge_id", lat, lon]]
    box = box.rename(columns={lat: "lat", lon: "lon"}).drop_duplicates("gauge_id")
    have = set(rea.gauge_id.values.astype(str))
    box = box[box.gauge_id.astype(str).isin(have)].sort_values("gauge_id")
    if a.sample:
        box = box.head(20)
    box.to_csv(out / "outlets_box.csv", index=False)
    t_end = pd.Timestamp(rea.time.values.max())
    last = None if a.sample else last_saved_day(out)
    t0 = (t_end - pd.Timedelta(days=30)) if a.sample else (last + pd.Timedelta(days=1) if last is not None
                                                          else pd.Timestamp(a.start))
    print(f"{len(box)} outlets in the box; zarr ends {t_end.date()}; saved to "
          f"{last.date() if last is not None else 'nothing'}; fetching {t0.date()} to {t_end.date()}", flush=True)
    if t0 > t_end:
        print("up to date")
        return
    ids = box.gauge_id.astype(str).tolist()
    sub = rea.sel(time=slice(t0, t_end))
    tag = f"{t0:%Y%m%d}_{t_end:%Y%m%d}"
    for k in range(0, len(ids), a.batch):
        f = out / f"reanalysis_{tag}_part{k // a.batch:03d}.parquet"
        if f.exists():
            continue
        part = sub.sel(gauge_id=ids[k:k + a.batch]).streamflow.load()
        d = part.to_dataframe().reset_index()[["time", "gauge_id", "streamflow"]]
        d["streamflow"] = d.streamflow.astype(np.float32)
        d.to_parquet(f, index=False)
        print(f"part {k // a.batch}: {len(d)} rows -> {f.name}", flush=True)
    print("done")


if __name__ == "__main__":
    main()
