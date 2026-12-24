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
