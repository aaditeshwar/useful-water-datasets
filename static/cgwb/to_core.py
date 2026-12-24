"""CGWB assessment-unit (block) groundwater figures on every MWS in India, per assessment year, into the CoRE store.

Inputs: the block polygons with CGWB attributes on the CoRE mount (base_layers/SOGE/gwra_<year>.fgb), and the
tables parsed from the state reports (out/assets/cgwb/cgwb_block_resources.csv, standardise.py).

Why both: CoRE's soge layer keeps only the stage of extraction and its class per MWS. The block layer has more
fields, but some years lack values (2025: no irrigation or domestic extraction), and none carry recharge by source,
extraction by use, or natural discharge. Those come from the parsed reports, joined to the blocks by state and
normalised unit name (exact match, then a fuzzy match >= 90 within the same state and district).

Per MWS and year: each block's figures as depth over the block (hectare metres / block area -> mm), area-weighted
where an MWS straddles blocks (EPSG:6933 overlay of all MWS with all blocks).

Output: out/assets/cgwb/mws_cgwb_blocks_<year>.parquet (uid, block_idx, intersect_ha), blocks_<year>.parquet
        (block attributes + parsed values + match), out/assets/cgwb/mws_cgwb.parquet
        store mws/annual, alias cgwb: recharge_mm, rech_rain_mm, rech_other_mm, natural_discharge_mm, extractable_mm,
        extraction_irr_mm, extraction_dom_mm, extraction_ind_mm, extraction_dom_ind_mm, extraction_total_mm, soge_pct,
        blocks, n_blocks,
        block_cover (share of the MWS inside a block)
"""
import argparse
import re
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
from rapidfuzz import fuzz, process

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402

EA = "EPSG:6933"
LAYER = {"agwd_irr": "extraction_irr", "agwd_tot": "extraction_total", "ar_gwr_tot": "total_recharge",
         "na_gwa": "extractable", "sgw_dev_pe": "soge_pct", "agwd_dom": "extraction_dom", "agwd_ind": "extraction_ind",
         "agwd_dom_i": "extraction_dom_ind", "nat_discharge": "natural_discharge"}
PARSED = ["total_recharge", "extractable", "extraction_irr", "extraction_dom", "extraction_ind", "extraction_total",
          "natural_discharge", "soge_pct"]
DEPTH = {"total_recharge": "recharge_mm", "rech_rain": "rech_rain_mm", "rech_other": "rech_other_mm",
         "natural_discharge": "natural_discharge_mm", "extractable": "extractable_mm",
         "extraction_irr": "extraction_irr_mm", "extraction_dom": "extraction_dom_mm",
         "extraction_ind": "extraction_ind_mm", "extraction_dom_ind": "extraction_dom_ind_mm",
         "extraction_total": "extraction_total_mm"}


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


STATE_CODES = {  # the block layer gives states as two-letter codes; the reports (file names) give names
    "an": "andaman nicobar", "ap": "andhra pradesh", "ar": "arunachal pradesh", "as": "assam", "br": "bihar",
    "cg": "chhattisgarh", "ct": "chhattisgarh", "ch": "chandigarh", "dl": "delhi", "dn": "dadra nagar haveli",
    "dd": "daman diu", "ga": "goa", "gj": "gujarat", "hr": "haryana", "hp": "himachal pradesh",
    "jk": "jammu kashmir", "jh": "jharkhand", "ka": "karnataka", "kl": "kerala", "la": "ladakh",
    "ld": "lakshadweep", "mp": "madhya pradesh", "mh": "maharashtra", "mn": "manipur", "ml": "meghalaya",
    "mz": "mizoram", "nl": "nagaland", "od": "odisha", "or": "odisha", "py": "puducherry", "pb": "punjab",
    "rj": "rajasthan", "sk": "sikkim", "tn": "tamil nadu", "tg": "telangana", "ts": "telangana", "tr": "tripura",
    "up": "uttar pradesh", "uk": "uttarakhand", "ut": "uttarakhand", "wb": "west bengal"}


def state_key(s):
    k = norm(s)
    return STATE_CODES.get(k, k)


def norm(s):
    s = re.sub(r"\(.*?\)", " ", str(s).lower())
    return re.sub(r"[^a-z0-9]+", " ", s).replace(" block", "").strip()


def pick(cols, *names):
    for n in names:
        for c in cols:
            if c.lower() == n:
                return c
    return None


def join_parsed(b, parsed, y):
    """Parsed report values for each block of year y: exact (state, unit) name, then fuzzy within state+district."""
    p = parsed[parsed.year == y].copy()
    if p.empty:
        return b.assign(match="no parsed table")
    for c in [c for c in p.columns if c.startswith(("rech_rain", "rech_other"))]:
        p[c] = pd.to_numeric(p[c], errors="coerce")
    p["rech_rain"] = p.filter(regex=r"^rech_rain_").sum(axis=1, min_count=1) if p.filter(regex=r"^rech_rain_").shape[1] else p.get("rech_rain")
    p["rech_other"] = p.filter(regex=r"^rech_other_").sum(axis=1, min_count=1) if p.filter(regex=r"^rech_other_").shape[1] else p.get("rech_other")
    p["k_state"], p["k_unit"], p["k_dist"] = p.state.map(state_key), p.unit.map(norm), p.district.map(norm)
    p = p.drop_duplicates(["k_state", "k_dist", "k_unit"])
    sc, uc, dc = pick(b.columns, "state", "state_name"), pick(b.columns, "block", "unit", "block_name"), \
        pick(b.columns, "district", "district_name")
    b["k_state"] = b[sc].map(state_key) if sc else ""
    b["k_unit"] = b[uc].map(norm) if uc else ""
    b["k_dist"] = b[dc].map(norm) if dc else ""
    vals = ["rech_rain", "rech_other"] + [c for c in PARSED if c in p]
    print(f"    keys, layer: state {sorted(b.k_state.unique())[:6]} unit {list(b.k_unit.head(4))}", flush=True)
    print(f"    keys, parsed: state {sorted(p.k_state.unique())[:6]} unit {list(p.k_unit.head(4))}", flush=True)
    states = set(p.k_state)
    out = []
    for i, r in b.iterrows():
        # the report's state (from its file name) and the layer's state may be spelt differently: without a match on
        # state, look in every state (unit names, with the district, are then the key)
        cand = p[p.k_state == r.k_state] if r.k_state in states else p
        hit = cand[cand.k_unit == r.k_unit]
        if len(hit) > 1 and r.k_dist:
            hit = hit[hit.k_dist == r.k_dist] if (hit.k_dist == r.k_dist).any() else hit
        how = "exact" if len(hit) else ""
        if not len(hit) and len(cand):
            sub = cand[cand.k_dist == r.k_dist] if r.k_dist and (cand.k_dist == r.k_dist).any() else cand
            m = process.extractOne(r.k_unit, sub.k_unit.tolist(), scorer=fuzz.ratio)
            if m and m[1] >= 90:
                hit, how = sub.iloc[[m[2]]], f"fuzzy {m[1]:.0f}"
        rec = {"match": how or ("none" if r.k_state in states else "state not in the reports")}
        if len(hit):
            rec.update({f"p_{c}": hit.iloc[0][c] for c in vals})
        out.append(rec)
    return pd.concat([b.reset_index(drop=True), pd.DataFrame(out)], axis=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--years", nargs="+", type=int, default=[2022, 2023, 2024, 2025])
    ap.add_argument("--redo-overlay", action="store_true", help="overlay MWS and blocks again (layer changed)")
    a = ap.parse_args()
    out = settings.asset_dir("cgwb")
    pf = out / "cgwb_block_resources.csv"
    if not pf.exists():  # parsed earlier elsewhere (groundwater-modelling keeps it in data/processed)
        pf = settings.DATA_DIR / "processed" / "cgwb_block_resources.csv"
    parsed = pd.read_csv(pf) if pf.exists() else pd.DataFrame(columns=["year", "state", "district", "unit"])
    log(f"parsed report rows: {len(parsed)} from {pf if pf.exists() else 'nowhere (layer values only)'}")
    mws = pyogrio.read_dataframe(settings.CORE_ROOT / settings.MWS_FGB, columns=["uid"])
    mws["uid"] = mws.uid.astype(str)
    mws = mws.to_crs(EA)
    mws["geometry"] = mws.geometry.make_valid()
    mws = mws.dissolve("uid", as_index=False)
    mws["mws_area_ha"] = mws.area / 1e4
    log(f"{len(mws)} MWS")
    res = []
    for y in a.years:
        f = settings.CORE_ROOT / "base_layers" / "SOGE" / f"gwra_{y}.fgb"
        if not f.exists():
            log(f"missing {f}")
            continue
        b = pyogrio.read_dataframe(f).reset_index(drop=True)
        b["block_idx"] = b.index
        b = (b if b.crs else b.set_crs("EPSG:4326")).to_crs(EA)
        b["geometry"] = b.geometry.make_valid()
        b["block_area_ha"] = b.area / 1e4
        log(f"{y}: {len(b)} blocks; fields {[c for c in b.columns if c != 'geometry']}")
        cache = out / f"mws_cgwb_blocks_{y}.parquet"
        if cache.exists() and not a.redo_overlay:  # the overlay of all MWS with all blocks takes minutes
            ov = pd.read_parquet(cache)
            log(f"{y}: overlay read from {cache.name}")
        else:
            ov = gpd.overlay(mws[["uid", "geometry"]], b[["block_idx", "geometry"]], how="intersection",
                             keep_geom_type=True)
            ov["intersect_ha"] = ov.area / 1e4
            ov = pd.DataFrame(ov[ov.intersect_ha > 0.01][["uid", "block_idx", "intersect_ha"]])
            ov.to_parquet(cache, index=False)
        attrs = join_parsed(pd.DataFrame(b.drop(columns="geometry")), parsed, y)
        log(f"{y}: blocks matched to parsed tables {attrs.match.value_counts().to_dict()}")
        # one value per variable: the layer's where it has one, else the parsed report's
        for lc, v in LAYER.items():
            col = pick(attrs.columns, lc)
            lay = pd.to_numeric(attrs[col], errors="coerce") if col else pd.Series(np.nan, index=attrs.index)
            attrs[v] = lay.fillna(pd.to_numeric(attrs[f"p_{v}"], errors="coerce") if f"p_{v}" in attrs else np.nan)
        # domestic + industrial together, as the layer has it (2022-2024); else the sum of the parsed values
        def col(c):  # a parsed column, or all NaN where that year has no parsed table
            return pd.to_numeric(attrs[c], errors="coerce") if c in attrs else pd.Series(np.nan, index=attrs.index)
        di = col("p_extraction_dom").add(col("p_extraction_ind"), fill_value=0)
        attrs["extraction_dom_ind"] = attrs["extraction_dom_ind"].fillna(di)
        for v in ("rech_rain", "rech_other"):
            attrs[v] = col(f"p_{v}")
        attrs.to_parquet(out / f"blocks_{y}.parquet", index=False)
        m = ov.merge(attrs, on="block_idx")
        for v, d in DEPTH.items():
            m[d] = m[v] / m.block_area_ha * 1000  # hectare metres per hectare -> mm
        w = m.intersect_ha
        cols = list(DEPTH.values()) + ["soge_pct"]
        num = m[cols].mul(w, axis=0)
        num["uid"] = m.uid
        g = num.groupby("uid")[cols].sum(min_count=1)
        den = m.assign(**{c: np.where(m[c].notna(), w, 0) for c in cols}).groupby("uid")[cols].sum()
        agg = (g / den.replace(0, np.nan)).round(2)
        bn = pick(attrs.columns, "block", "unit", "block_name")
        agg["blocks"] = m.sort_values("intersect_ha", ascending=False).groupby("uid")[bn].agg(
            lambda s: "; ".join(dict.fromkeys(map(str, s)))) if bn else ""
        agg["n_blocks"] = m.groupby("uid").block_idx.nunique()
        agg["block_cover"] = (m.groupby("uid").intersect_ha.sum() /
                              mws.set_index("uid").mws_area_ha.reindex(agg.index)).clip(upper=1).round(3)
        agg["year"] = y
        res.append(agg.reset_index())
        log(f"{y}: {len(agg)} MWS; median irrigation extraction {agg.extraction_irr_mm.median():.0f} mm")
    r = pd.concat(res, ignore_index=True)
    r.to_parquet(out / "mws_cgwb.parquet", index=False)
    store.write_dataset(r.rename(columns={"uid": "mws_id"}), "mws", "annual", "cgwb",
                        "CGWB Dynamic Ground Water Resources (block layer on the CoRE mount + state report tables)",
                        units={d: "mm" for d in DEPTH.values()} | {"soge_pct": "%", "block_cover": "0-1"},
                        notes={"year": "assessment year (resources as on 31 March of the next year)",
                               "blocks": "CGWB assessment units the MWS falls in, largest overlap first"})


if __name__ == "__main__":
    main()
