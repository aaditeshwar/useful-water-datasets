"""FAO AQUASTAT district irrigation table (IND-gmia.xls) into the asset form: one tidy CSV per sheet.

    .venv/bin/python static/fao_gmia/standardise.py [--raw <folder holding IND-gmia.xls>]

Output: out/assets/fao_gmia/gmia_india_district.csv  (district, state, aei_ha, aei_gw_ha, aei_sw_ha, aai_ha,
                                                       sw_share, gw_share)
        out/assets/fao_gmia/gmia_india_state.csv     (state, the same figures)

The sheets have a two-row header with merged cells and end in an India total; both are handled here, and the total
is checked against the sum of the rows. Names are kept exactly as FAO spells them (including slips such as
"Kandur Nagar (Urban)"); matching to today's districts is to_core.py's job. Needs xlrd (requirements.txt).
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

NUM = ["aei_ha", "aei_gw_ha", "aei_sw_ha", "aai_ha"]


def tidy(raw, with_district):
    """raw: a sheet read with header=None. Rows 0-1 are the header; the last row is the India total."""
    names = (["district", "state"] if with_district else ["state"]) + NUM
    t = raw.iloc[2:, :len(names)].copy()
    t.columns = names
    first = names[0]
    is_total = t[first].isna() | t[first].astype(str).str.strip().str.lower().eq("india total")
    total, t = t[is_total], t[~is_total].copy()
    for c in NUM:
        t[c] = pd.to_numeric(t[c], errors="coerce")
    for c in names[:2 if with_district else 1]:
        t[c] = t[c].astype(str).str.strip()
    t["sw_share"] = (t.aei_sw_ha / t.aei_ha).where(t.aei_ha > 0)
    t["gw_share"] = (t.aei_gw_ha / t.aei_ha).where(t.aei_ha > 0)
    if len(total):
        want = float(pd.to_numeric(total.aei_ha, errors="coerce").iloc[-1])
        got = float(t.aei_ha.sum())
        if abs(got - want) > 0.005 * want:
            print(f"  WARNING: rows sum to {got:,.0f} ha equipped, the sheet's total says {want:,.0f}")
    return t.reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raw", default=None)
    a = ap.parse_args()
    f = Path(a.raw or settings.raw_dir("fao_gmia")) / "IND-gmia.xls"
    if not f.exists():
        sys.exit(f"missing {f}: run static/fao_gmia/fetch.py")
    out = settings.asset_dir("fao_gmia")
    d = tidy(pd.read_excel(f, sheet_name="IND_District", header=None), True)
    s = tidy(pd.read_excel(f, sheet_name="IND_State", header=None), False)
    d.to_csv(out / "gmia_india_district.csv", index=False)
    s.to_csv(out / "gmia_india_state.csv", index=False)
    print(f"{len(d)} districts in {d.state.nunique()} states; equipped {d.aei_ha.sum() / 1e6:.1f} Mha, "
          f"surface water {d.aei_sw_ha.sum() / d.aei_ha.sum():.0%}; {len(s)} state rows -> {out}")


if __name__ == "__main__":
    main()
