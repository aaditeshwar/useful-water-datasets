"""MI Census (2017-18) villages matched to CoRE villages, and census irrigation summed to MWS, into the CoRE store.

Needs out/assets/mi6/mi6_village_irrigation.csv.gz (villages.py) and CoRE village tables per tehsil in the layout of
groundwater-modelling's 08_fetch_core_villages.py (default DATA_DIR/raw/core_stack/villages, or --villages):
  <State>/<District>__<Tehsil>/_names.json   {"state", "district", "tehsil"} as CoRE names them
                                villages.csv     vill_id, vill_name, area_ha, lon, lat
                                mws_villages.csv mws_uid, mws_area_ha, vill_id, area_intersect_ha
The census has names only (no LGD or census codes), so villages are matched by name within the district.
Matching, per tehsil:
  candidates = census villages of the same state and district (census blocks and SOI tehsils differ, so the block
  is not a filter; a block whose name matches the tehsil adds +5)
  score = rapidfuzz token_sort_ratio on upper-case letters/digits (+5 same block name)
  area check: |log(census geographical area / CoRE polygon area)| <= log 2 adds +5, > log 4 subtracts 15
  one-to-one assignment by descending score; a match needs score >= 85
CoRE villages with vill_id 0 (no census code) are matched by name but cannot be joined to MWS.
MWS totals: each matched census village's areas and IPU are split over MWS in proportion to the village's
intersect area in that MWS (area_intersect_ha / sum of the village's intersects).

    .venv/bin/python static/mi6/to_core.py [--villages DIR]

Outputs: out/assets/mi6/mi6_core_village_xwalk.csv  one row per CoRE village with its census match
         out/assets/mi6/mi6_mws.csv                 one row per MWS: census areas, IPU by type, share matched
         store village/static, alias mi6 (village_id = CoRE vill_id; placed with the MWS holding most of it)
         store mws/static, alias mi6
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402

P = settings.ASSETS / "mi6"

ST = {"andhra pradesh": "AP", "jharkhand": "JH", "karnataka": "KR", "madhya pradesh": "MP", "maharashtra": "MH",
      "odisha": "OD", "rajasthan": "RJ", "uttar pradesh": "UP", "west bengal": "WB", "haryana": "HR",
      "gujarat": "GJ", "tamil nadu": "TN", "telangana": "TL", "bihar": "BH", "chhattisgarh": "CG", "punjab": "PJ",
      "kerala": "KL"}
# district names that changed between the MI Census 2017-18 and the SOI/CoRE names
DIST_ALIAS = {"kalaburagi": "gulbarga", "bara banki": "barabanki"}
SUM = ["geo_ha", "nsa_ha", "nia_ha", "gia_ha", "gia_kharif_ha", "gia_rabi_ha", "ipu_gw_ha", "ipu_sw_ha",
       "ipu_mi_ha", "ipu_dgw_rabi_ha", "ipu_stw_rabi_ha", "ipu_mtw_rabi_ha", "ipu_dtw_rabi_ha", "ipu_sf_rabi_ha",
       "ipu_sl_rabi_ha", "non_mi_irrigated_ha"]


def k(s):
    return re.sub(r"[^A-Z0-9 ]", "", re.sub(r"\s+", " ", str(s).upper())).strip()


def match_tehsil(cv, cen, tehsil):
    cen = cen.reset_index(drop=True)
    names = [k(x) for x in cen.village]
    same_block = cen.block_tehsil.map(lambda b: fuzz.ratio(k(b), k(tehsil)) >= 80).to_numpy()
    pairs = []
    for i, r in cv.iterrows():
        for name, sc, j in process.extract(k(r.vill_name), names, scorer=fuzz.token_sort_ratio, limit=5):
            s = sc + 5 * same_block[j]
            a, b = cen.geo_ha.iloc[j], r.area_ha
            if a > 0 and b > 0:
                lr = abs(np.log(a / b))
                s += 5 if lr <= np.log(2) else (-15 if lr > np.log(4) else 0)
            pairs.append((s, i, j, sc))
    pairs.sort(reverse=True)
    used_i, used_j, out = set(), set(), {}
    for s, i, j, sc in pairs:
        if s < 85 or i in used_i or j in used_j:
            continue
        used_i.add(i), used_j.add(j)
        out[i] = (j, s, sc)
    rows = []
    for i, r in cv.iterrows():
        rec = r.to_dict()
        if i in out:
            j, s, sc = out[i]
            c = cen.iloc[j]
            rec.update(census_block=c.block_tehsil, census_village=c.village, score=s, name_score=sc,
                       census_geo_ha=c.geo_ha, census_key=c.key)
        rows.append(rec)
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--villages", default=str(settings.RAW / "core_stack" / "villages"))
    a = ap.parse_args()
    V = Path(a.villages)
    src_u = P / "mi6_village_irrigation.csv.gz"
    if not src_u.exists():  # built earlier elsewhere (groundwater-modelling keeps it in data/processed)
        src_u = settings.DATA_DIR / "processed" / "mi6_village_irrigation.csv.gz"
    print(f"census villages from {src_u}")
    P.mkdir(parents=True, exist_ok=True)
    u = pd.read_csv(src_u, low_memory=False)
    u = u[u.in_schedule == 1].reset_index(drop=True)
    u["key"] = u.index
    xw, mws = [], []
    for d in sorted(V.glob("*/*__*")):
        if not (d / "villages.csv").exists() or not (d / "mws_villages.csv").exists():
            continue
        nm = json.loads((d / "_names.json").read_text())
        st = ST.get(nm["state"].lower())
        cv = pd.read_csv(d / "villages.csv", dtype={"vill_id": str})
        dist = u[u.st == st]
        dk = sorted(dist.district.unique())
        dn = nm.get("pilot_district", nm["district"])
        dn = DIST_ALIAS.get(str(dn).lower(), dn)
        if st is None or not dk:
            print(f"{nm['state']}/{nm['district']}/{nm['tehsil']}: no MI Census state code or villages; skipped")
            continue
        hit = process.extractOne(k(dn), [k(x) for x in dk], scorer=fuzz.ratio)
        cen = dist[dist.district == dk[hit[2]]]
        m = match_tehsil(cv, cen, nm["tehsil"])
        m.insert(0, "tehsil", nm["tehsil"])
        m.insert(0, "district", nm["district"])
        m.insert(0, "state", nm["state"])
        xw.append(m)
        ov = pd.read_csv(d / "mws_villages.csv", dtype={"vill_id": str})
        if ov.empty:
            print(f"{nm['state']}/{nm['district']}/{nm['tehsil']}: no village-MWS overlaps from CoRE; skipped")
            continue
        ov["w"] = ov.area_intersect_ha / ov.groupby("vill_id").area_intersect_ha.transform("sum")
        mm = m[m.census_key.notna() & (m.vill_id != "0")].drop_duplicates("vill_id")
        j = ov.merge(mm[["vill_id", "census_key"]], on="vill_id", how="left")
        j = j.merge(u[["key"] + [c for c in SUM if c in u]], left_on="census_key", right_on="key", how="left")
        for c in SUM:
            if c in j:
                j[c] = j[c] * j.w
        j["matched_ha"] = np.where(j.census_key.notna(), j.area_intersect_ha, 0)
        g = j.groupby(["mws_uid", "mws_area_ha"])
        t = g[[c for c in SUM if c in j] + ["matched_ha", "area_intersect_ha"]].sum(min_count=1).reset_index()
        t["share_area_matched"] = t.matched_ha / t.area_intersect_ha
        t.insert(0, "tehsil", nm["tehsil"])
        t.insert(0, "district", nm["district"])
        t.insert(0, "state", nm["state"])
        mws.append(t)
        # each CoRE village goes with the MWS holding most of it (for the store's tehsil files)
        big = ov.sort_values("area_intersect_ha", ascending=False).drop_duplicates("vill_id")
        m["mws_id"] = m.vill_id.map(dict(zip(big.vill_id, big.mws_uid.astype(str))))
        n = len(m)
        print(f'{nm["state"]}/{nm["district"]}/{nm["tehsil"]}: {m.census_key.notna().sum()} of {n} CoRE villages '
              f'matched; MWS area matched {t.matched_ha.sum() / t.area_intersect_ha.sum():.0%}')
    if not xw:
        sys.exit(f"no CoRE village tables under {V}")
    X = pd.concat(xw)
    X.to_csv(P / "mi6_core_village_xwalk.csv", index=False)
    M = pd.concat(mws)
    M.to_csv(P / "mi6_mws.csv", index=False)
    units = {c: "ha" for c in SUM} | {"share_area_matched": "0-1"}
    src = "6th Minor Irrigation Census 2017-18 (MoJS), matched to CoRE villages by name"
    # village table: CoRE villages with a census match and a census code
    v = X[X.census_key.notna() & X.vill_id.astype(str).str.fullmatch(r"[1-9]\d*") & X.mws_id.notna()]
    v = v.drop_duplicates("vill_id").merge(u[["key"] + [c for c in SUM if c in u]], left_on="census_key",
                                           right_on="key", how="left")
    v = v.assign(village_id=v.vill_id.astype("int64"), census_village=v.census_village.astype(str),
                 census_block=v.census_block.astype(str), match_score=v.score)
    store.write_dataset(v[["village_id", "mws_id", "census_village", "census_block", "match_score"]
                          + [c for c in SUM if c in v]], "village", "static", "mi6", src, units=units)
    w = M.groupby("mws_uid")[[c for c in SUM if c in M] + ["matched_ha", "area_intersect_ha"]].sum(min_count=1)
    w["share_area_matched"] = (w.matched_ha / w.area_intersect_ha).round(3)
    w = w.drop(columns=["matched_ha", "area_intersect_ha"]).reset_index().rename(columns={"mws_uid": "mws_id"})
    store.write_dataset(w, "mws", "static", "mi6", src, units=units,
                        notes={"share_area_matched": "share of the MWS's village area with a census match"})


if __name__ == "__main__":
    main()
