import importlib.util
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "static" / "fao_gmia" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_tidy_two_row_header_and_total():
    st = load("standardise")
    raw = pd.DataFrame([["District", "State (Union Territory)", "Area equipped for irrigation (ha)", None, None, "Area actually irrigated (ha)"],
                        [None, None, "total", "with groundwater", "with surface water", None],
                        ["Kheri", "Uttar Pradesh", 400.0, 300.0, 100.0, 380.0],
                        ["Daulpur", "Rajasthan", 100.0, 100.0, 0.0, 90.0],
                        ["India total", None, 500.0, 400.0, 100.0, 470.0]])
    t = st.tidy(raw, True)
    assert list(t.district) == ["Kheri", "Daulpur"]
    assert abs(t.sw_share[0] - 0.25) < 1e-9 and t.sw_share[1] == 0


def test_match_exact_alias_child_and_unmatched():
    tc = load("to_core")
    g = pd.DataFrame({"district": ["Kheri", "Faizabad", "Sultanpur", "Kanauj"], "state": ["Uttar Pradesh"] * 4})
    admin = pd.DataFrame({"state": ["uttar_pradesh"] * 6,
                          "district": ["kheri", "ayodhya", "amethi", "sultanpur", "kannauj", "shamli"]})
    alias = pd.read_csv(REPO / "config" / "fao_gmia_district_alias.csv", comment="#")
    m = tc.match(g, admin, alias).set_index("district")
    assert m.match["kheri"] == "exact" and m.match["ayodhya"] == "alias" and m.match["amethi"] == "child"
    assert m.gi["amethi"] == m.gi["sultanpur"] == 2
    assert m.match["kannauj"] == "alias"
    assert pd.isna(m.gi["shamli"])
