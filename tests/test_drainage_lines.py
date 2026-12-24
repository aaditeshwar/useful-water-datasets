"""Unit tests of the drainage-line repair (derived/drainage_lines/build.py) on small synthetic networks (plan B2).

The tree used by most tests (nodes are strings, flow left to right / down):

    a1 --(l0)--\\
                n1 --(l2)--\\
    a2 --(l1)--/            n3 --(l4)--> mouth
    b1 --(l3)--------------/

Lines: l0 a1->n1, l1 a2->n1, l2 n1->n3, l3 b1->n3, l4 n3->mouth.
Strahler: l0 1, l1 1, l2 2, l3 1, l4 2.  Shreve: 1, 1, 2, 1, 3.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "derived" / "drainage_lines"))


@pytest.fixture(scope="module")
def b():
    import build
    return build


def tree():
    pts = {"a1": (0, 2), "a2": (0, 0), "n1": (1, 1), "b1": (1, -1), "n3": (2, 0), "mouth": (3, 0)}
    edges = [("a1", "n1"), ("a2", "n1"), ("n1", "n3"), ("b1", "n3"), ("n3", "mouth")]
    return pd.DataFrame({"start_node": [e[0] for e in edges], "end_node": [e[1] for e in edges],
                         "geometry": [shapely.LineString([pts[s], pts[e]]) for s, e in edges]})


def test_topo_links_each_line_to_the_next(b):
    down = b.topo(tree())
    assert list(down) == [2, 2, 4, 4, -1]


def test_strahler_and_shreve(b):
    S = tree()
    st, sh = b.orders(S, b.topo(S))
    assert list(st) == [1, 1, 2, 1, 2]
    assert list(sh) == [1, 1, 2, 1, 3]


def test_orders_on_a_loop_leave_zero_and_do_not_hang(b):
    S = pd.DataFrame({"start_node": ["x", "y"], "end_node": ["y", "x"],
                      "geometry": [shapely.LineString([(0, 0), (1, 0)]), shapely.LineString([(1, 0), (0, 0)])]})
    st, sh = b.orders(S, b.topo(S))
    assert list(st) == [0, 0]


def test_no_loops_in_the_tree(b):
    down = b.topo(tree())
    for i in range(len(down)):
        seen, j = set(), i
        while j >= 0:
            assert j not in seen
            seen.add(j)
            j = down[j]


def test_next_outlet_and_assign(b):
    S = tree()
    down = b.topo(S)
    outlet_node = {"n1": "U1", "mouth": "U2"}  # MWS U1 drains at n1, U2 at the mouth
    assert b.next_outlet(0, down, S, outlet_node) == ("U1", "n1")
    assert b.next_outlet(3, down, S, outlet_node) == ("U2", "mouth")
    owner = b.assign(S, down, outlet_node, pd.DataFrame({"uid": ["U1", "U2"]}))
    assert list(owner) == ["U1", "U1", "U2", "U2", "U2"]


def test_per_mws_stats(b):
    S = tree()
    S["mws_uid"] = ["U1", "U1", "U2", "U2", "U2"]
    S["strahler"], _ = b.orders(S, b.topo(S))
    S["length_km"] = [1.0, 2.0, 3.0, 4.0, 5.0]
    S["drainage_km2"] = [10.0, 20.0, 35.0, 99.0, 60.0]  # l3 reads the main river's value: must not matter
    S["repair"] = ["", "", "", "graph_walk", ""]
    st = b.per_mws_stats(S.drop(columns="geometry"))
    u1, u2 = st.loc["U1"], st.loc["U2"]
    assert u1.line_length_km == 3.0 and u1.max_order == 1 and u1.outlet_order == 1
    assert u1.main_stem_km == 2.0  # U1 has two lines leaving it (l0, l1, both order 1): the longer is taken
    assert u1.n_outlet_lines == 2
    assert u2.line_length_km == 12.0 and u2.max_order == 2 and u2.outlet_order == 2
    assert u2.main_stem_km == 8.0  # l4 (5) then up into l2 (order 2 beats l3's order 1: 3); l0/l1 belong to U1
    assert u2.n_outlet_lines == 1
    assert u2.rerouted_km == 4.0


class _FakeMosaic:
    """a catchment raster of one value everywhere (cell 0.0001 deg), for the outlet-snapping tests"""
    VALUE = 1000.0

    def __init__(self, *_a, **_k):
        self.X0, self.Y0, self.rx, self.ry = 70.0, 20.0, 0.0001, 0.0001

    def read_rc(self, r0, r1, c0, c1):
        return np.full((r1 - r0, c1 - c0), self.VALUE), None


@pytest.fixture()
def snap(b, monkeypatch, tmp_path):
    import json
    (tmp_path / "meta.json").write_text(json.dumps({"raster_units_per_km2": 100.0}))
    monkeypatch.setattr(b, "Mosaic", _FakeMosaic)
    monkeypatch.setattr(b.settings, "asset_dir", lambda name: tmp_path)
    monkeypatch.setattr(b.settings, "CATCHMENT_RASTER_DIR", ".", raising=False)
    return b


def _lines(spec):
    """spec: (x0, y0, x1, y1, order); start/end nodes from the coordinates"""
    rows = []
    for k, (x0, y0, x1, y1, o) in enumerate(spec):
        rows.append(dict(ORDER=o, cat=k, start_node=f"{x0},{y0}", end_node=f"{x1},{y1}",
                         geometry=shapely.LineString([(x0, y0), (x1, y1)])))
    return pd.DataFrame(rows)


def test_outlet_snaps_to_the_higher_order_line(snap):
    b = snap
    c = b.CELL_DEG
    # two parallel lines near the outlet: order 3 nearer (0.5 cell), order 5 further (2 cells); same catchment
    L = _lines([(70.01, 19.99, 70.02, 19.99, 3), (70.01, 19.99 - 2.5 * c, 70.02, 19.99 - 2.5 * c, 5)])
    g = pd.DataFrame({"uid": ["U"], "outlet_lon": [70.015], "outlet_lat": [19.99 - 0.5 * c],
                      "drainage_km2_raster": [10.0]})  # 10 km2 x 100 units/km2 = the raster's 1000
    S, outlet_node = b.split_at_outlets(g, L)
    assert len(outlet_node) == 1
    node = next(iter(outlet_node))
    assert S[S.end_node == node].order_core.iloc[0] == 5


def test_outlet_prefers_a_line_whose_catchment_matches(snap, monkeypatch):
    b = snap
    c = b.CELL_DEG
    # catchment of the outlet 100x the raster's: no line within a factor 2, so order no longer decides; the nearest wins
    L = _lines([(70.01, 19.99, 70.02, 19.99, 3), (70.01, 19.99 - 2.5 * c, 70.02, 19.99 - 2.5 * c, 5)])
    g = pd.DataFrame({"uid": ["U"], "outlet_lon": [70.015], "outlet_lat": [19.99 - 0.5 * c],
                      "drainage_km2_raster": [1000.0]})
    S, outlet_node = b.split_at_outlets(g, L)
    node = next(iter(outlet_node))
    assert S[S.end_node == node].order_core.iloc[0] == 3


def test_split_cuts_the_line_at_the_outlet(snap):
    b = snap
    L = _lines([(70.01, 19.99, 70.02, 19.99, 4)])
    g = pd.DataFrame({"uid": ["U"], "outlet_lon": [70.015], "outlet_lat": [19.99], "drainage_km2_raster": [10.0]})
    S, outlet_node = b.split_at_outlets(g, L)
    assert len(S) == 2 and list(outlet_node.values()) == ["U"]
    node = next(iter(outlet_node))
    assert (S.end_node == node).sum() == 1 and (S.start_node == node).sum() == 1
    assert abs(shapely.length(S.geometry.values).sum() - 0.01) < 1e-9
