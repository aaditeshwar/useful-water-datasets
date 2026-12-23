"""Aggregate 6th Minor Irrigation Census (2017-18) scheme files to villages.

Input : DATA_DIR/raw/mi6/scheme_csv/MI6_{GW|SW}_{type}_{ST}.csv  (one row per scheme), or, if that folder is
        absent, DATA_DIR/raw/mi6/scheme_gz/MI6_{...}_partNN.csv.gz (the same files split into gzip parts,
        each with its own header)
Output: out/assets/mi6/village_schemes/MI6_{GW|SW}_{type}_{ST}_village.csv.gz
        one row per state / district / block_tehsil / village / scheme_type

Columns (sums over schemes unless stated):
  n_schemes, n_in_use                      count; in use = scheme_status_name "In-Use"
  hp_sum_in_use                            horsepower of lifting devices, in-use schemes
  pump_hours_{kharif,rabi,perennial,other} operating days x average hours/day, in-use schemes
  hp_x_hours_{kharif,rabi}                 HP x pump hours (proportional to energy used)
  ipc_total_ha, ipu_{season}_ha, ipu_total_ha   irrigation potential created / utilised (ha)
  cca_ha                                   culturable command area (SW files; NaN where absent)
  n_in_major_medium_command                schemes inside a major/medium canal command
  n_electric, n_diesel, n_solar            energy source of the lifting device
  GW only: depth_p25_m, depth_median_m, depth_p75_m  (scheme_depth over schemes)
  SW only: n_on_tanks_ponds, n_on_streams_rivers (from sub-type), designed_storage (sum, as printed)

Usage: .venv/bin/python static/mi6/schemes.py [file-glob]
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

PATTERN = sys.argv[1] if len(sys.argv) > 1 else "MI6_*.csv"
RAW = settings.RAW / "mi6" / "scheme_csv"
RAW_GZ = settings.RAW / "mi6" / "scheme_gz"
OUT = settings.ASSETS / "mi6" / "village_schemes"
KEYS = ["state_name", "district_name", "block_tehsil_name", "village_name", "scheme_type_name"]
SEASONS = ["kharif", "rabi", "perennial", "other"]


def num(d, c):
    return pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(np.nan, index=d.index)


class Src:
    """One scheme file: a CSV, or the list of its gzip parts."""
    def __init__(self, name, paths):
        self.name, self.paths, self.stem = name, paths, name.replace(".csv", "")

    def read(self):
        return pd.concat([pd.read_csv(p, dtype=str, low_memory=False) for p in self.paths], ignore_index=True)


def sources(pattern):
    if RAW.exists():
        return [Src(f.name, [f]) for f in sorted(RAW.glob(pattern))]
    parts = {}
    for f in sorted(RAW_GZ.glob(pattern.replace(".csv", "_part*.csv.gz"))):
        parts.setdefault(f.name.rsplit("_part", 1)[0] + ".csv", []).append(f)
    return [Src(k, v) for k, v in sorted(parts.items())]


def aggregate(f):
    d = f.read()
    d.columns = [c.strip('"') for c in d.columns]
    for k in KEYS:
        d[k] = d[k].fillna("").str.strip()
    use = d["scheme_status_name"].fillna("").str.lower().str.startswith("in-use") | \
        d["scheme_status_name"].fillna("").str.lower().str.startswith("in use")
    hp = num(d, "horse_power_of_lifting_device")
    x = pd.DataFrame({k: d[k] for k in KEYS})
    x["n_schemes"] = 1
    x["n_in_use"] = use.astype(int)
    x["hp_sum_in_use"] = hp.where(use)
    for s in SEASONS:
        h = num(d, f"pump_operating_days_{s}_season") * num(d, f"avg_pumping_per_day_{s}_season")
        x[f"pump_hours_{s}"] = h.where(use)
        if s in ("kharif", "rabi"):
            x[f"hp_x_hours_{s}"] = (h * hp).where(use)
        x[f"ipu_{s}_ha"] = num(d, f"ipu_{s}_season")
    x["ipu_total_ha"] = num(d, "ipu_total")
    x["ipc_total_ha"] = num(d, "ipc_total")
    x["cca_ha"] = num(d, "culturable_command_area")
    x["n_in_major_medium_command"] = d.get("ref_selection_id_located_in_major_medium_scheme_name", pd.Series("", index=d.index)) \
        .fillna("").str.lower().eq("yes").astype(int)
    e = d.get("lifting_device_enrgy_source_name", pd.Series("", index=d.index)).fillna("").str.lower()
    x["n_electric"] = e.str.contains("electric").astype(int)
    x["n_diesel"] = e.str.contains("diesel").astype(int)
    x["n_solar"] = e.str.contains("solar").astype(int)
    sums = [c for c in x.columns if c not in KEYS]
    if "_GW_" in f.name:
        x["depth"] = num(d, "scheme_depth")
        g = x.groupby(KEYS, dropna=False)
        out = g[sums].sum(min_count=1)
        q = g["depth"].quantile([0.25, 0.5, 0.75]).unstack()
        q.columns = ["depth_p25_m", "depth_median_m", "depth_p75_m"]
        out = out.join(q)
    else:
        sub = (d.get("ref_scheme_type_surface_flow_name", pd.Series("", index=d.index)).fillna("") + " " +
               d.get("ref_scheme_type_surface_lift_name", pd.Series("", index=d.index)).fillna("")).str.lower()
        x["n_on_tanks_ponds"] = sub.str.contains("tank|pond|reservoir|lake").astype(int)
        x["n_on_streams_rivers"] = sub.str.contains("stream|river|drain|canal|nala").astype(int)
        x["designed_storage"] = num(d, "scheme_designed_storage")
        out = x.groupby(KEYS, dropna=False)[sums + ["n_on_tanks_ponds", "n_on_streams_rivers", "designed_storage"]].sum(min_count=1)
    out = out.reset_index().rename(columns={"state_name": "state", "district_name": "district",
                                            "block_tehsil_name": "block_tehsil", "village_name": "village",
                                            "scheme_type_name": "scheme_type"})
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for f in sources(PATTERN):
        out = aggregate(f)
        out.to_csv(OUT / f"{f.stem}_village.csv.gz", index=False, compression="gzip")
        print(f.name, len(out), int(out.n_schemes.sum()), round(out.ipu_total_ha.sum()))


if __name__ == "__main__":
    main()
