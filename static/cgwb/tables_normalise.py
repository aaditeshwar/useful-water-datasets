"""Turn raw CGWB report tables into one block (assessment-unit) table.

Input : out/assets/cgwb/cgwb_tables_raw.jsonl (from tables_raw.py)
Output: out/assets/cgwb/cgwb_block_resources.csv   one row per report x assessment unit, wide, ham
        out/assets/cgwb/cgwb_block_resources_long.csv.gz  same values, long format (unit, variable, value)
        out/assets/cgwb/qa/cgwb_parse_log.csv      per report: tables seen, tables used, units parsed,
                                                  variables found, rows dropped and why

Method
1. For each table, the header is the text of the rows above the first data row (a data row has a
   name cell and at least 4 numeric cells). A table with no header (continued on the next page)
   inherits the header of the previous table in the same report with the same column count.
2. Each column is mapped to a variable by keywords in its header text (HEADER_RULES). Monsoon and
   non-monsoon columns that share the same words are told apart by "non" in the header or, failing
   that, by order (first = monsoon).
3. Only tables that map a unit-name column and at least 3 resource variables are kept. Rows are
   assessment units; state, district and "total" rows are dropped.
4. A unit split over two tables (columns continued on the next page) is merged on (district, unit).
All quantities are hectare metres (ham) as printed; area is hectares; stage of extraction is %.
"""
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
RAW = settings.ASSETS / "cgwb" / "cgwb_tables_raw.jsonl"
PROC = settings.ASSETS / "cgwb"

DASH = {"-", "–", "—", "nil", "na", "n.a.", "0.00-"}  # printed as nil; read as 0
NUM = re.compile(r"^-?\d[\d,]*(\.\d+)?$")

# (variable, required words regex, forbidden words regex); first matching rule wins
HEADER_RULES = [  # matched against the header text in lower case with all spaces removed
    ("sl_no", r"^(s\.?n|sl|sr\.)", None),
    ("district", r"district", r"block|unit|taluk|mandal|area"),
    ("unit", r"assessmentunit|^block|blockname|nameofthe(block|unit)|nameof(block|unit|au)|mandal|taluk|tehsil|tahsil|firka|valley|island|auname|watershed|unitname",
     r"area|recharge|extract|draft|allocation|resource|categor|numberof|no\.of|total"),
    ("total_area_ha", r"totalgeograph|totalarea|areaofassessment|geographicalarea", r"worthy|hilly|poor|command|saline"),
    ("hilly_area_ha", r"hilly", None),
    ("recharge_worthy_area_ha", r"rechargeworthy", r"(non)?command(?!.*total)"),
    ("rech_rain", r"rechargefromrain|rainfallrecharge", None),
    ("rech_other", r"rechargefromother|othersource", None),
    ("total_recharge", r"totalannual.*recharge|annualreplenishable|totalrecharge", None),
    ("natural_discharge", r"naturaldis", None),
    ("alloc_dom", r"(allocation|provision).*domestic|domestic.*(allocation|provision)", None),
    ("extraction_irr", r"irrigation", r"allocation|provision|future|recharge"),
    ("extraction_ind", r"industr", r"allocation|provision|future|recharge"),
    ("extraction_dom", r"domestic", r"allocation|provision|future|recharge"),
    ("extractable", r"extractable|netannualgroundwateravailab", None),
    ("extraction_total", r"totalextraction|extraction.*total|grossgroundwater|totaldraft|existinggross|allusesl?", None),
    ("net_avail_future", r"future", None),
    ("soge_pct", r"stageof", None),
    ("category", r"categor", None),
]
SEASONAL = {"rech_rain", "rech_other"}
RESOURCE_VARS = {"total_recharge", "natural_discharge", "extractable", "extraction_irr", "extraction_ind",
                 "extraction_dom", "extraction_total", "soge_pct", "rech_rain", "rech_other"}
DROP_NAME = re.compile(r"^(total|grand total|state total|district total|sub[- ]?total|state|\d+)$", re.I)


def is_num(c):
    return bool(NUM.match(c.replace(" ", ""))) if c else False


def to_num(c):
    c = (c or "").replace(",", "").replace(" ", "")
    try:
        return float(c)
    except ValueError:
        return np.nan


def data_row(r):
    nums = sum(is_num(c) for c in r)
    names = sum(bool(re.search(r"[A-Za-z]{3,}", c)) and not is_num(c) for c in r)
    return nums >= 4 and names >= 1


def heading(r):
    """District heading row: exactly one non-empty cell, a short name (not a title or a total)."""
    cells = [c.strip() for c in r if c and c.strip()]
    if len(cells) != 1:
        return None
    c = cells[0]
    if is_num(c) or len(c) > 40 or re.search(r"table|annexure|total|state|ham|\(|%", c, re.I):
        return None
    return c if re.search(r"[A-Za-z]{3,}", c) else None


def map_header(cols_text):
    mapping, seen = {}, Counter()
    for i, h in enumerate(cols_text):
        t = re.sub(r"\s+", "", h.lower())
        if not t:
            continue
        # command / non-command / poor-quality sub-columns (Maharashtra watershed tables): not mapped
        if re.search(r"(^|\s)(c|nc|pq)$", re.sub(r"[\d\s]+$", "", h.lower()).strip()):
            continue
        for var, req, forb in HEADER_RULES:
            if re.search(req, t) and not (forb and re.search(forb, t)):
                if var in SEASONAL:
                    season = "nonmonsoon" if re.search(r"non\W*mon|-nm\b|\(nm\)|nm$", t) else (
                        "monsoon" if re.search(r"monsoon|-mon\b|\(mon\)|mon$", t) else ("monsoon" if seen[var] == 0 else "nonmonsoon"))
                    var = f"{var}_{season}"
                    seen[var.rsplit('_', 1)[0]] += 1
                elif var in mapping.values():
                    break
                mapping[i] = var
                break
    return mapping


def header_text(rows, first_data):
    ncol = max(len(r) for r in rows)
    cols = [""] * ncol
    # drop title rows: one cell, or a few cells one of which is a report/annexure/table title
    hdr_rows = [r for r in rows[:first_data] if sum(bool(c) for c in r) > 1 and not (
        sum(bool(c) for c in r) <= 3 and any(re.search(r"resources of india|annexure|^table\s*\d|state-?wise|district-?wise",
                                                       c, re.I) for c in r if c))]
    for r in hdr_rows:
        last = ""
        for i in range(ncol):
            c = r[i] if i < len(r) else ""
            # merged header cells come back empty to the right of their text: carry text across
            if c:
                last = c
            elif r is hdr_rows[0]:
                c = last
            cols[i] += " " + c
    return [c.strip() for c in cols]


def main():
    (PROC / "qa").mkdir(parents=True, exist_ok=True)
    tables = [json.loads(l) for l in open(RAW)]
    by_file = defaultdict(list)
    for t in tables:
        by_file[t["file"]].append(t)

    records, log = [], []
    for f, ts in by_file.items():
        prev_header = {}
        last_good = {}
        used, units = 0, {}
        vars_found = set()
        for t in ts:
            rows = t["rows"]
            ncol = max(len(r) for r in rows)
            first = next((i for i, r in enumerate(rows) if data_row(r)), None)
            if first is None:
                continue
            if first > 0:
                hdr = header_text(rows, first)
                mapping = map_header(hdr)
                if len(set(mapping.values()) & RESOURCE_VARS) >= 1 or "unit" in mapping.values():
                    prev_header[ncol] = mapping
            elif ncol in prev_header:
                mapping = prev_header[ncol]
            elif last_good:
                # continuation page laid out with a different column count: drop empty cells and
                # map the remaining cells in the order of the last good header; rows whose cell
                # count differs are skipped below by the token check
                order = [last_good[i] for i in sorted(last_good)]
                compact = [[c for c in r if c.strip()] for r in rows]
                keep = [r for r in compact[first:] if len(r) == len(order)]
                if len(keep) < max(2, 0.5 * len(compact[first:])):
                    continue
                rows = compact[:first] + keep
                ncol = len(order)
                mapping = dict(enumerate(order))
            else:
                mapping = {}
            mv = set(mapping.values())
            n_res = len({v.rsplit("_", 1)[0] if v.endswith("monsoon") else v for v in mv} & RESOURCE_VARS)
            if "unit" not in mv or n_res < 2:
                continue
            used += 1
            vars_found |= mv
            last_good = mapping
            inv = {v: i for i, v in mapping.items()}
            last_name_col = max(inv[v] for v in ("unit", "district", "sl_no") if v in inv)
            # numeric variables in column order, consecutive duplicates collapsed
            num_vars = []
            for i in sorted(mapping):
                v = mapping[i]
                if i > last_name_col and v != "category" and (not num_vars or num_vars[-1] != v):
                    num_vars.append(v)
            last_dist = ""
            for r in rows[:first]:
                last_dist = heading(r) or last_dist
            for r in rows[first:]:
                r = r + [""] * (ncol - len(r))
                name = r[inv["unit"]].strip()
                dist = r[inv["district"]].strip() if "district" in inv else ""
                if dist and not is_num(dist):
                    last_dist = dist
                # a district heading row inside the table: one short name and no numbers
                h = heading(r)
                if h:
                    last_dist = h
                    continue
                if not name or DROP_NAME.match(name) or is_num(name) or re.search(r"\btotal\b|^state\b", name, re.I):
                    continue
                key = (last_dist.upper(), name.upper())
                rec = units.setdefault(key, {"district": last_dist, "unit": name, "page_first": t["page"]})
                # token alignment: non-empty cells after the name columns, in order
                tail = [c.strip() for c in r[last_name_col + 1:] if c.strip()]
                nums = [c for c in tail if is_num(c) or c.lower() in DASH]
                cats = [c for c in tail if not (is_num(c) or c.lower() in DASH)]
                if len(nums) == len(num_vars):
                    method = "token"
                    pairs = list(zip(num_vars, nums))
                else:
                    method = "column"
                    pairs = [(v, r[i]) for i, v in mapping.items()
                             if v not in ("unit", "district", "sl_no", "category")]
                rec.setdefault("parse_method", method)
                for v, c in pairs:
                    x = 0.0 if c.strip().lower() in DASH else to_num(c)
                    if not np.isnan(x):
                        rec.setdefault(v, x)
                if "category" in inv and cats:
                    rec.setdefault("category", cats[-1])
        # carry district down where the district cell is only printed on its first unit
        for rec in units.values():
            rec.update(file=f, year=ts[0]["year"], state=ts[0]["state"])
            records.append(rec)
        log.append(dict(file=f, year=ts[0]["year"], state=ts[0]["state"], tables_seen=len(ts), tables_used=used,
                        units=len(units), variables=";".join(sorted(vars_found))))

    df = pd.DataFrame(records)
    df["district"] = df["district"].replace("", np.nan)
    # missing district: take it from the same unit name in another report of the state, if unique there
    df["_u"] = df["unit"].str.upper().str.replace(r"[^A-Z0-9]", "", regex=True)
    df["_s"] = df["state"].str.replace(" state compilation", "", regex=False)
    known = df.dropna(subset=["district"]).groupby(["_s", "_u"])["district"].agg(
        lambda s: s.str.upper().iloc[0] if s.str.upper().nunique() == 1 else np.nan)
    fill = pd.Series([known.get((a, b), np.nan) for a, b in zip(df["_s"], df["_u"])], index=df.index)
    df["district_source"] = np.where(df["district"].notna(), "report", np.where(fill.notna(), "other_year", ""))
    df["district"] = df["district"].fillna(fill)
    df = df.drop(columns=["_u", "_s"])
    # derived checks
    if {"extraction_total", "extractable"} <= set(df):
        df["soge_pct_calc"] = 100 * df["extraction_total"] / df["extractable"]
    if "soge_pct" in df and "soge_pct_calc" in df:
        df["soge_check_ok"] = ((df["soge_pct"] - df["soge_pct_calc"]).abs() <= np.maximum(1, 0.02 * df["soge_pct"])).where(
            df["soge_pct"].notna() & df["soge_pct_calc"].notna())
    parts = [c for c in ["rech_rain_monsoon", "rech_other_monsoon", "rech_rain_nonmonsoon", "rech_other_nonmonsoon"] if c in df]
    if len(parts) == 4 and "total_recharge" in df:
        s = df[parts].sum(axis=1, min_count=4)
        df["recharge_sum_ok"] = ((s - df["total_recharge"]).abs() <= np.maximum(1, 0.01 * df["total_recharge"])).where(
            s.notna() & df["total_recharge"].notna())
    ex = [c for c in ["extraction_irr", "extraction_ind", "extraction_dom"] if c in df]
    if len(ex) == 3 and "extraction_total" in df:
        s = df[ex].sum(axis=1, min_count=3)
        df["extraction_sum_ok"] = ((s - df["extraction_total"]).abs() <= np.maximum(1, 0.01 * df["extraction_total"])).where(
            s.notna() & df["extraction_total"].notna())
    df["category"] = df.get("category", pd.Series(dtype=str)).fillna("").astype(str).str.lower().str.replace(r"[\s_-]", "", regex=True).map(
        lambda c: "over_exploited" if c.startswith(("oe", "over")) else "critical" if c.startswith("crit") else
        "semi_critical" if c.startswith("semi") or c == "sc" else "safe" if c.startswith("safe") else
        "saline" if c.startswith("sal") else ("" if c in ("nan", "") else c))
    lead = ["year", "state", "district", "unit", "file", "page_first"]
    df = df[lead + [c for c in df.columns if c not in lead]]
    df.to_csv(PROC / "cgwb_block_resources.csv", index=False)
    long = df.melt(id_vars=lead, var_name="variable", value_name="value").dropna(subset=["value"])
    long.to_csv(PROC / "cgwb_block_resources_long.csv.gz", index=False, compression="gzip")
    lg = pd.DataFrame(log)
    lg.to_csv(PROC / "qa" / "cgwb_parse_log.csv", index=False)
    print(lg.sort_values(["state", "year"]).to_string())
    print("units", len(df), "soge check ok share", df.get("soge_check_ok", pd.Series(dtype=float)).mean())


if __name__ == "__main__":
    main()
