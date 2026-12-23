import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))


def tiny_graph(tmp_path):
    #  a -> c, b -> c, c -> e, d -> e ; areas 1,2,3,4,5
    g = pd.DataFrame({"uid": list("abcde"), "downstream": ["c", "c", "e", "e", ""],
                      "area_km2": [1.0, 2, 3, 4, 5], "drainage_km2_raster": [1.0, 2, 6, 4, 15],
                      "drainage_km2_graph": [1.0, 2, 6, 4, 15]})
    p = tmp_path / "mws_connectivity.parquet"
    g.to_parquet(p)
    return p


def test_accumulate_and_area_above(tmp_path):
    from common.graph import Graph
    G = Graph(tiny_graph(tmp_path))
    acc = G.accumulate(G.area)
    assert acc["c"] == 6 and acc["e"] == 15
    above, _ = G.area_above({"a"})          # a dam in a: only a's area is above a dam
    assert above["c"] == 1 and above["e"] == 1 and above["d"] == 0
    above, _ = G.area_above({"c", "a"})     # a dam at c's outlet regulates a, b and c
    assert above["e"] == 6
    assert G.upstream("c") == {"a", "b", "c"}


def test_dam_measures(tmp_path):
    from common.graph import Graph
    sys.path.insert(0, str(REPO / "static/dams_gdw"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("dams_core", REPO / "static/dams_gdw/to_core.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    G = Graph(tiny_graph(tmp_path))
    dams = pd.DataFrame({"uid": ["a", "c", None], "CAP_MCM": [10.0, 100.0, 5.0], "DAM_NAME": ["A dam", "C dam", "x"],
                         "GDW_ID": [1, 2, 3]})
    x = m.mws_measures(G, dams).set_index("mws_id")
    assert x.loc["e", "dams_up_n"] == 2 and x.loc["e", "dams_up_cap_mcm"] == 110
    assert x.loc["e", "largest_dam_up"] == "C dam" and x.loc["b", "largest_dam_up"] == ""
    assert abs(x.loc["e", "share_above_dams"] - 6 / 15) < 1e-9


def test_place_on_fixture(tmp_path):
    import fixtures
    root = fixtures.make_mount(tmp_path / "mount")
    env = dict(os.environ, CORE_ROOT=str(root), OUT_DIR=str(tmp_path / "out"))
    r = subprocess.run([sys.executable, str(REPO / "derived/mws_connectivity/build.py"), "--workers", "1"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    code = f"""
import sys; sys.path.insert(0, {str(REPO)!r})
from common.graph import Graph, Placer
P = Placer(Graph())
# a point on the river in B (column 55) and one on D's channel (column 45, row 10)
x0, y0, res = 77.0, 18.0, 0.001
pl = P.place([x0 + 55.5 * res, x0 + 45.5 * res], [y0 - 30.5 * res, y0 - 10.5 * res], radius_km=3)
print(pl[['uid','flag','raster_catch_km2']].to_json(orient='records'))
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out[0]["uid"] == "9_2"
    assert out[1]["uid"] == "9_4"
