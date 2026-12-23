"""6th Minor Irrigation Census (2017-18): village schedules, surface-water files from data.gov.in,
and one village table that joins them with the scheme aggregates.

Inputs : DATA_DIR/raw/mi6/data_gov_in/<ST>VillageSchedule*.csv   (33 files, one row per village)
         DATA_DIR/raw/mi6/data_gov_in/<ST>SWFlowScheme.csv, <ST>SWLift.csv (states mowr.nic.in lacks)
         out/assets/mi6/village_schemes/MI6_GW_*_village.csv.gz, MI6_SW_*_village.csv.gz (from 40_mi6_village.py)
Outputs: out/assets/mi6/village_schemes/MI6_SW_{SF,SL}_<ST>_village.csv.gz  (new states, same columns as 40)
         out/assets/mi6/mi6_village_schedule.csv.gz   one row per village schedule record
         out/assets/mi6/mi6_village_irrigation.csv.gz one row per village: schedule + scheme IPU by type
         out/assets/mi6/mi6_village_qa.csv            per-state counts, totals and flag rates

Areas are hectares as printed. Groundwater levels are metres below ground (village averages reported by
the enumerator, not measurements). Area values above 100,000 ha, or above 5,000 ha and 50x the block
median of the same field, are blanked (NaN) and named in outlier_fields. Flags (1 = suspect):
  flag_outlier at least one area field blanked
  flag_area   net sown > geographical, or net irrigated > net sown, or gross irrigated < net irrigated
  flag_gwl    pre- or post-monsoon level 0 or above 200 m
  flag_dupkey the state/district/block/village name key occurs more than once in the schedules
Derived (mi6_village_irrigation):
  ipu_<type>_ha, ipu_<type>_rabi_ha  scheme IPU summed per type (dgw, stw, mtw, dtw, sf, sl)
  ipu_gw_ha, ipu_sw_ha, ipu_mi_ha     sums; mi = gw + sw
  non_mi_irrigated_ha = gross irrigated - ipu_mi_ha, floored at 0: irrigation the MI census does not
                       count, mostly major/medium canals (also unrecorded private lifts); raw difference
                       kept as gia_minus_mi_ha
  canal_share = non_mi_irrigated_ha / gross irrigated; gw_share = min(ipu_gw_ha, gia) / gross irrigated

Usage: python scripts/41_mi6_village_schedule.py [repo_root]
"""
import importlib.util
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from common import settings  # noqa: E402

RAW = settings.RAW / "mi6" / "data_gov_in"
OUTV = settings.ASSETS / "mi6" / "village_schemes"
OUT = settings.ASSETS / "mi6"
OUTV.mkdir(parents=True, exist_ok=True)

# file prefix on data.gov.in -> state code used by the mowr.nic.in scheme files
CODE = {"A_N": "AN", "AN": "AN", "AP": "AP", "ArP": "AR", "AS": "AS", "BH": "BH", "CG": "CG", "CH": "CH",
        "DL": "DL", "GA": "GA", "GJ": "GJ", "HP": "HP", "HR": "HR", "JH": "JH", "JK": "JK", "J_K": "JK",
        "KA": "KR", "KL": "KL", "MG": "MG", "MH": "MH", "MN": "MN", "MP": "MP", "MZ": "MZ", "NL": "NL",
        "OD": "OD", "PB": "PJ", "PY": "PD", "RJ": "RJ", "SK": "SK", "TL": "TL", "TN": "TN", "TR": "TR",
        "UK": "UK", "UP": "UP", "WB": "WB"}
AREA = ["geographical_area", "cultivable_area", "net_sown_area", "gross_irrigated_area_kharif_season",
        "gross_irrigated_area_rabi_season", "gross_irrigated_area_perennial_season",
        "gross_irrigated_area_other_season", "gross_irrigated_area_total", "net_irrigated_area"]
GWL = ["avg_ground_water_level_pre_monsoon", "avg_ground_water_level_post_monsoon"]
RENAME = {"geographical_area": "geo_ha", "cultivable_area": "cultivable_ha", "net_sown_area": "nsa_ha",
          "gross_irrigated_area_kharif_season": "gia_kharif_ha", "gross_irrigated_area_rabi_season": "gia_rabi_ha",
          "gross_irrigated_area_perennial_season": "gia_perennial_ha", "gross_irrigated_area_other_season": "gia_other_ha",
          "gross_irrigated_area_total": "gia_ha", "net_irrigated_area": "nia_ha",
          "avg_ground_water_level_pre_monsoon": "gwl_pre_m", "avg_ground_water_level_post_monsoon": "gwl_post_m",
          "ref_village_type_name": "village_type", "major_medium_scheme": "in_major_medium_command",
          "major_medium_scheme_name": "major_medium_scheme_name", "ref_selection_wua_exists_name": "wua_exists",
          "state_name": "state", "district_name": "district", "block_tehsil_name": "block_tehsil",
          "village_name": "village"}
KEY = ["st", "district_k", "block_k", "village_k"]


def norm(s):
    return s.fillna("").astype(str).str.upper().str.replace(r"[^A-Z0-9]+", " ", regex=True).str.strip()


def code_of(name, suffix):
    return CODE[re.sub(suffix + r".*$", "", name)]


def surface_water():
    spec = importlib.util.spec_from_file_location("m40", Path(__file__).parent / "schemes.py")
    sys.argv = sys.argv[:1]
    m40 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m40)
    for f in sorted(RAW.glob("*SWFlowScheme.csv")) + sorted(RAW.glob("*SWLift.csv")):
        kind = "SF" if "Flow" in f.name else "SL"
        st = code_of(f.name, "SWFlowScheme" if kind == "SF" else "SWLift")
        src = m40.Src(f"MI6_SW_{kind}_{st}.csv", [f])
        label = "Surface Flow Scheme" if kind == "SF" else "Surface Lift Scheme"
        # the data.gov.in files have no scheme_type_name column; add the label the mowr files use
        src.read = lambda f=f, label=label: pd.read_csv(f, dtype=str, low_memory=False,
                                                        encoding_errors="replace").assign(scheme_type_name=label)
        out = m40.aggregate(src)
        out.to_csv(OUTV / f"MI6_SW_{kind}_{st}_village.csv.gz", index=False, compression="gzip")
        print(f"{f.name} -> MI6_SW_{kind}_{st}: {len(out)} villages, {int(out.n_schemes.sum())} schemes, "
              f"{round(out.ipu_total_ha.sum())} ha IPU")


def schedules():
    parts = []
    for f in sorted(RAW.glob("*VillageSchedule*.csv")):
        d = pd.read_csv(f, dtype=str, encoding_errors="replace")
        d.insert(0, "st", code_of(f.name, "VillageSchedule"))
        parts.append(d)
    v = pd.concat(parts, ignore_index=True)
    for c in AREA + GWL:
        v[c] = pd.to_numeric(v[c], errors="coerce")
    v = v.rename(columns=RENAME)
    for c in ["state", "district", "block_tehsil", "village", "village_type", "in_major_medium_command", "wua_exists"]:
        v[c] = v[c].fillna("").str.strip()
    v["district_k"], v["block_k"], v["village_k"] = norm(v.district), norm(v.block_tehsil), norm(v.village)
    # unit/typing errors (e.g. MP village areas of millions of ha): blank a value above 100,000 ha, or above
    # 5,000 ha and 50 times the block median of that field (non-zero villages); list blanked fields
    bad = pd.Series("", index=v.index)
    for c in [RENAME[a] for a in AREA]:
        med = v[c].where(v[c] > 0).groupby([v.st, v.district_k, v.block_k]).transform("median")
        out = (v[c] > 100000) | ((v[c] > 5000) & (v[c] > 50 * med))
        v.loc[out, c] = np.nan
        bad = bad.where(~out, bad + c + ";")
    v["outlier_fields"] = bad.str.rstrip(";")
    v["flag_outlier"] = (bad != "").astype(int)
    v["flag_area"] = ((v.nsa_ha > v.geo_ha) | (v.nia_ha > v.nsa_ha) | (v.gia_ha < v.nia_ha)).astype(int)
    v["flag_gwl"] = ((v.gwl_pre_m <= 0) | (v.gwl_pre_m > 200) | (v.gwl_post_m <= 0) | (v.gwl_post_m > 200)).astype(int)
    v["flag_dupkey"] = v.duplicated(KEY, keep=False).astype(int)
    return v


def schemes():
    rows = []
    for f in sorted(OUTV.glob("MI6_*_village.csv.gz")):
        _, src, typ, st, _ = f.name.split("_", 4)
        d = pd.read_csv(f, usecols=["district", "block_tehsil", "village", "ipu_total_ha", "ipu_rabi_ha",
                                    "n_schemes", "n_in_use"])
        d["st"], d["typ"] = st, typ.lower()
        rows.append(d)
    s = pd.concat(rows, ignore_index=True)
    s["district_k"], s["block_k"], s["village_k"] = norm(s.district), norm(s.block_tehsil), norm(s.village)
    p = s.pivot_table(index=KEY, columns="typ", values=["ipu_total_ha", "ipu_rabi_ha", "n_in_use"],
                      aggfunc="sum", fill_value=0)
    p.columns = [{"ipu_total_ha": f"ipu_{t}_ha", "ipu_rabi_ha": f"ipu_{t}_rabi_ha",
                  "n_in_use": f"n_in_use_{t}"}[m] for m, t in p.columns]
    return p.reset_index()


def main():
    OUTV.mkdir(parents=True, exist_ok=True)
    surface_water()
    v = schedules()
    keep = ["st", "state", "district", "block_tehsil", "village", "village_type", "in_major_medium_command",
            "major_medium_scheme_name", "wua_exists"] + [RENAME[c] for c in AREA + GWL] + \
           ["flag_outlier", "outlier_fields", "flag_area", "flag_gwl", "flag_dupkey"]
    v[keep].to_csv(OUT / "mi6_village_schedule.csv.gz", index=False, compression="gzip")

    s = schemes()
    # duplicated name keys: sum the schedule rows so that a key joins once
    sums = [RENAME[c] for c in AREA]
    g = v.groupby(KEY, sort=False)
    u = g[sums].sum(min_count=1)
    first = g[["state", "district", "block_tehsil", "village", "in_major_medium_command"]].first()
    lv = g[["gwl_pre_m", "gwl_post_m"]].median()
    u = first.join(u).join(lv).join(g.size().rename("n_schedule_rows")).reset_index()
    u = u.merge(s, on=KEY, how="outer", indicator=True)
    u["in_schedule"] = u._merge.isin(["both", "left_only"]).astype(int)
    u["in_schemes"] = u._merge.isin(["both", "right_only"]).astype(int)
    u = u.drop(columns="_merge")
    u[[c for c in s.columns if c not in KEY]] = u[[c for c in s.columns if c not in KEY]].fillna(0)
    gw = [f"ipu_{t}_ha" for t in ["dgw", "stw", "mtw", "dtw"] if f"ipu_{t}_ha" in u]
    sw = [f"ipu_{t}_ha" for t in ["sf", "sl"] if f"ipu_{t}_ha" in u]
    u["ipu_gw_ha"], u["ipu_sw_ha"] = u[gw].sum(axis=1), u[sw].sum(axis=1)
    u["ipu_mi_ha"] = u.ipu_gw_ha + u.ipu_sw_ha
    u["gia_minus_mi_ha"] = u.gia_ha - u.ipu_mi_ha
    u["non_mi_irrigated_ha"] = u.gia_minus_mi_ha.clip(lower=0)
    gia = u.gia_ha.where(u.gia_ha > 0)
    u["canal_share"] = u.non_mi_irrigated_ha / gia
    u["gw_share"] = np.minimum(u.ipu_gw_ha, u.gia_ha) / gia
    u = u.drop(columns=["district_k", "block_k", "village_k"])
    u.round(3).to_csv(OUT / "mi6_village_irrigation.csv.gz", index=False, compression="gzip")

    # per-state QA
    q = v.groupby("st").agg(villages=("village", "size"), geo_ha=("geo_ha", "sum"), nsa_ha=("nsa_ha", "sum"),
                            nia_ha=("nia_ha", "sum"), gia_ha=("gia_ha", "sum"),
                            gwl_pre_median_m=("gwl_pre_m", "median"), gwl_post_median_m=("gwl_post_m", "median"),
                            flag_area=("flag_area", "mean"), flag_gwl=("flag_gwl", "mean"),
                            flag_dupkey=("flag_dupkey", "mean"))
    j = u.groupby("st").agg(ipu_gw_ha=("ipu_gw_ha", "sum"), ipu_sw_ha=("ipu_sw_ha", "sum"),
                            non_mi_ha=("non_mi_irrigated_ha", "sum"),
                            scheme_keys=("in_schemes", "sum"),
                            scheme_keys_matched=("in_schedule", lambda x: int((x == 1).sum())))
    both = u[(u.in_schedule == 1) & (u.in_schemes == 1)].groupby("st").size().rename("keys_both")
    q = q.join(j).join(both)
    q["scheme_keys_match_rate"] = q.keys_both / q.scheme_keys
    q = q.drop(columns="scheme_keys_matched")
    # state totals against Land Use Statistics 2017-18 (thousand ha)
    lus = pd.read_csv(REPO / "config" / "lus_2017_18_irrigated.csv", comment="#").set_index("st")
    q = q.join(lus[["lus_nia_kha_2017_18", "lus_gia_kha_2017_18"]])
    q["nia_ratio_census_to_lus"] = q.nia_ha / 1000 / q.lus_nia_kha_2017_18
    q["gia_ratio_census_to_lus"] = q.gia_ha / 1000 / q.lus_gia_kha_2017_18
    q["flag_outlier"] = v.groupby("st").flag_outlier.mean()
    # internal consistency: minor-irrigation IPU is part of gross irrigated area, so IPU well above GIA
    # means one of the two is wrong; NSA = NIA = GIA in a village suggests one figure copied into three
    b = u[(u.in_schedule == 1) & (u.in_schemes == 1)]
    q["share_ipu_gt_gia"] = b.groupby("st").apply(lambda x: (x.ipu_mi_ha > 1.2 * x.gia_ha.fillna(0) + 5).mean())
    q["share_nsa_nia_gia_equal"] = v.groupby("st").apply(
        lambda x: ((x.nsa_ha == x.nia_ha) & (x.nia_ha == x.gia_ha) & (x.nsa_ha > 0)).mean())
    ok = q.nia_ratio_census_to_lus.between(0.67, 1.5) & (q.share_ipu_gt_gia < 0.2)
    q["area_reliability"] = np.where(ok, "usable", np.where(q.nia_ratio_census_to_lus.isna(), "no reference", "doubtful"))
    q.to_csv(OUT / "mi6_village_qa.csv")
    show = ["villages", "flag_outlier", "nsa_ha", "nia_ha", "gia_ha", "nia_ratio_census_to_lus",
            "gia_ratio_census_to_lus", "ipu_gw_ha", "ipu_sw_ha", "non_mi_ha", "scheme_keys_match_rate",
            "share_ipu_gt_gia", "share_nsa_nia_gia_equal"]
    print((q[show] / [1, 1, 1e3, 1e3, 1e3, 1, 1, 1e3, 1e3, 1e3, 1, 1, 1]).round(2).join(q.area_reliability).to_string())
    print("villages", len(v), "joined keys", len(u))


if __name__ == "__main__":
    main()
