"""FAO GMIA district irrigation shares into the CoRE store: mws/static, alias `gmia`.

Every MWS gets the figures of the district it lies in (a district figure, not an MWS measurement):
  gmia__sw_share        surface-water share of the district's area equipped for irrigation (0-1)
  gmia__gw_share        groundwater share (0-1)
  gmia__aei_ha_district area equipped for irrigation in the whole district, hectares (for weighting only)
  gmia__aai_ha_district area actually irrigated in the district, hectares
  gmia__district        FAO's district name the figures come from
  gmia__match           how the district was found: exact, alias, child (a later district given its parent's row)
                        or fuzzy

Matching, within a state: the slug of FAO's name against CoRE's district slug; then config/fao_gmia_district_alias.csv
(renamed districts, spelling slips, and districts formed after about 2001, which take their parent's row); then a
fuzzy match of at least 90. Districts still unmatched are listed and their MWS are left out: nothing is guessed.
State names of 2001 are mapped to today's (Orissa, Uttaranchal, Pondicherry).

    .venv/bin/python static/fao_gmia/to_core.py [--asset <gmia_india_district.csv>] [--dry-run] [--csv <file>]
"""
import argparse
import sys
from pathlib import Path

import pandas as pd
from rapidfuzz import fuzz, process

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from common import settings, store  # noqa: E402

STATE = {"chhatisgarh": "chhattisgarh", "orissa": "odisha", "uttaranchal": "uttarakhand", "pondicherry": "puducherry",
         "andaman_nicobar": "andaman_and_nicobar_islands", "jammu_kashmir": "jammu_and_kashmir",
         "dadra_nagar_haveli": "dadra_and_nagar_haveli", "daman_diu": "daman_and_diu"}
SOURCE = "FAO AQUASTAT Global Map of Irrigation Areas v5, India district table (about 2001)"


def match(gmia, admin, alias):
    """gmia: district table (district, state, ...). admin: distinct (state, district) slugs of CoRE.
    Returns admin rows with the matched FAO row's index (gi) and the kind of match; unmatched have gi NaN."""
    g = gmia.copy()
    g["s"] = g.state.map(store.slug).replace(STATE)
    g["d"] = g.district.map(store.slug)
    out = []
    for s, a in admin.groupby("state"):
        gs = g[g.s == s]
        by_slug = dict(zip(gs.d, gs.index))
        by_name = dict(zip(gs.district, gs.index))
        al = alias[alias.state_slug == s]
        for d in a.district:
            gi, kind = by_slug.get(d), "exact"
            if gi is None:
                hit = al[al.core_district_slug == d]
                if len(hit) and hit.gmia_district.iloc[0] in by_name:
                    gi, kind = by_name[hit.gmia_district.iloc[0]], ("child" if hit.kind.iloc[0] == "child" else "alias")
            if gi is None and len(by_slug):
                m = process.extractOne(d, list(by_slug), scorer=fuzz.ratio, score_cutoff=90)
                if m:
                    gi, kind = by_slug[m[0]], "fuzzy"
            out.append((s, d, gi, kind if gi is not None else None))
    return pd.DataFrame(out, columns=["state", "district", "gi", "match"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--asset", default=None)
    ap.add_argument("--dry-run", action="store_true", help="match and report, write nothing")
    ap.add_argument("--csv", default=None, help="also write one row per MWS (mws_id, sw_share, gw_share, district, match) "
                                                "to this path; an MWS in two districts gets the mean of their shares")
    a = ap.parse_args()
    f = Path(a.asset or settings.ASSETS / "fao_gmia" / "gmia_india_district.csv")
    if not f.exists():
        sys.exit(f"missing {f}: run static/fao_gmia/standardise.py")
    g = pd.read_csv(f)
    alias = pd.read_csv(REPO / "config" / "fao_gmia_district_alias.csv", comment="#")
    adm = store.mws_admin()
    m = match(g, adm[["state", "district"]].drop_duplicates(), alias)
    miss = m[m.gi.isna()]
    print(f"{len(m) - len(miss)} of {len(m)} CoRE districts matched "
          f"({m.match.value_counts().to_dict()}); {len(miss)} unmatched")
    for s, x in miss.groupby("state"):
        print("  unmatched", s + ":", ", ".join(sorted(x.district)))
    m = m.dropna(subset=["gi"]).merge(g, left_on="gi", right_index=True, suffixes=("", "_gmia"))
    df = adm.merge(m, on=["state", "district"], how="inner")
    df = pd.DataFrame({"mws_id": df.mws_id, "sw_share": df.sw_share.round(4), "gw_share": df.gw_share.round(4),
                       "aei_ha_district": df.aei_ha.round(0), "aai_ha_district": df.aai_ha.round(0),
                       "district": df.district_gmia, "match": df.match, "_s": df.state, "_d": df.district, "_t": df.tehsil})
    if a.csv:
        one = df.groupby("mws_id").agg(sw_share=("sw_share", "mean"), gw_share=("gw_share", "mean"),
                                       district=("district", "first"), match=("match", "first")).reset_index()
        Path(a.csv).parent.mkdir(parents=True, exist_ok=True)
        one.to_csv(a.csv, index=False)
        print(f"wrote {len(one)} MWS rows to {a.csv}")
    if a.dry_run:
        print(df.drop(columns=["_s", "_d", "_t"]).describe(include="all").T.head(8))
        return
    # an MWS in two districts gets each district's figures in that district's tehsil files: write per (state, district)
    admin = df.rename(columns={"_s": "state", "_d": "district", "_t": "tehsil"})[["mws_id", "state", "district", "tehsil"]]
    n = 0
    for (s, d), part in df.groupby(["_s", "_d"], sort=False):
        ad = admin[(admin.state == s) & (admin.district == d)].drop_duplicates()
        n += store.write_dataset(part.drop(columns=["_s", "_d", "_t"]).drop_duplicates("mws_id"), "mws", "static", "gmia",
                                 SOURCE, admin=ad, log=lambda *_: None,
                                 units={"sw_share": "fraction", "gw_share": "fraction", "aei_ha_district": "ha",
                                        "aai_ha_district": "ha"},
                                 notes={"sw_share": "district figure, about 2001; surface-water share of area equipped for irrigation",
                                        "match": "exact, alias, child (district formed later: its parent's row) or fuzzy"})
    print(f"gmia: {df.mws_id.nunique()} MWS in {df.groupby(['_s', '_d']).ngroups} districts, {n} tehsil files under mws/static")


if __name__ == "__main__":
    main()
