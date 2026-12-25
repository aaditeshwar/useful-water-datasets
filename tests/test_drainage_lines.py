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


# --- graph walk (Option 2) on a synthetic catchment raster -------------------------------------------------------
#
#   row 0:   P ----(l1, owned by W)---- Q           CoRE's lines leave U's outlet northwards (l0, l1) to MWS W,
#   row 2:   U-outlet . . . . . V-line (l2) ->       but the graph says U drains to V; the raster's flow runs east
#
class _WalkMosaic:
    """a catchment raster in CELL_DEG cells, origin at (0, top); NaN outside"""

    def __init__(self, a, cd):
        self.a, self.cd, self.top = a, cd, a.shape[0] * cd

    def rc(self, x, y):
        return int((self.top - y) / self.cd), int(x / self.cd)

    def xy(self, r, c):
        return (c + 0.5) * self.cd, self.top - (r + 0.5) * self.cd

    def read_rc(self, r0, r1, c0, c1):
        out = np.full((r1 - r0, c1 - c0), np.nan)
        rr0, cc0 = max(r0, 0), max(c0, 0)
        rr1, cc1 = min(r1, self.a.shape[0]), min(c1, self.a.shape[1])
        if rr1 > rr0 and cc1 > cc0:
            out[rr0 - r0:rr1 - r0, cc0 - c0:cc1 - c0] = self.a[rr0:rr1, cc0:cc1]
        return out, None


@pytest.fixture()
def walk_case(b, tmp_path, monkeypatch):
    cd = b.CELL_DEG
    a = np.zeros((5, 14))
    a[2, :] = 10 + np.arange(14)  # flow runs east along row 2
    fm = _WalkMosaic(a, cd)
    (tmp_path / "meta.json").write_text('{"raster_units_per_km2": 1}')

    class _S:
        CORE_ROOT, CATCHMENT_RASTER_DIR = str(tmp_path), "none"

        @staticmethod
        def asset_dir(name):
            return tmp_path

    monkeypatch.setattr(b, "settings", _S)
    monkeypatch.setattr(b, "Mosaic", lambda files: fm)
    xy = fm.xy
    out_u, p_, q_ = b.node_key(*xy(2, 1)), b.node_key(*xy(0, 1)), b.node_key(*xy(0, 3))
    v0, v1 = b.node_key(*xy(2, 6)), b.node_key(*xy(2, 12))
    S = pd.DataFrame({"start_node": [out_u, p_, v0], "end_node": [p_, q_, v1],
                      "geometry": [shapely.LineString([xy(2, 1), xy(0, 1)]), shapely.LineString([xy(0, 1), xy(0, 3)]),
                                   shapely.LineString([xy(2, 6), xy(2, 12)])],
                      "mws_uid": ["U", "W", "V"], "order_core": [1.0, 1.0, 2.0], "cat": [1, 2, 3],
                      "repair": ["", "", ""]})
    down = [1, -1, -1]
    outlet_node = {out_u: "U"}
    g = pd.DataFrame({"uid": ["U", "V", "W"], "downstream": ["V", "", ""], "drainage_km2_raster": [1.0, 100.0, 5.0]})
    R = pd.DataFrame({"uid": ["U"], "outcome": ["disagree (lines kept)"]})
    return b, S, down, outlet_node, g, R, (out_u, v0)


def test_graph_walk_reroutes_a_wrong_outflow(walk_case):
    b, S, down, outlet_node, g, R, (out_u, v0) = walk_case
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    gw = N[N.repair == "graph_walk"]
    assert len(gw) == 1
    assert gw.start_node.iloc[0] == out_u and gw.mws_uid.iloc[0] == "U"
    # joins V's line (at its start here) and supersedes the whole wrong chain l0, l1
    assert gw.end_node.iloc[0] == v0
    assert sorted(Sup.cat.tolist()) == [1, 2]
    assert set(N.cat) >= {3} and not set(N.cat) & {1, 2}


def test_graph_walk_stops_the_superseded_chain_at_the_next_outlet(walk_case):
    b, S, down, outlet_node, g, R, _ = walk_case
    # the node where l1 starts is another MWS's outlet: l1 is that MWS's way out and must be kept
    outlet_node = dict(outlet_node, **{S.start_node[1]: "W"})
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    assert Sup.cat.tolist() == [1]
    assert 2 in set(N.cat)


def test_graph_walk_joins_only_a_line_of_at_least_the_outflow_order(walk_case):
    b, S, down, outlet_node, g, R, _ = walk_case
    S = S.copy()
    S.loc[0, "order_core"] = 3.0  # the outflow is larger than V's only line: no join, lines kept
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    assert (N.repair == "graph_walk").sum() == 0 and len(Sup) == 0


def test_graph_walk_leaves_rivers_above_the_order_limit(walk_case, monkeypatch):
    b, S, down, outlet_node, g, R, _ = walk_case
    S = S.copy()
    S.loc[0, "order_core"] = 7.0
    monkeypatch.setattr(b, "WALK_MAX_ORDER", 6)
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    assert (N.repair == "graph_walk").sum() == 0 and len(Sup) == 0


def test_graph_walk_passes_through_an_mws_without_lines(walk_case):
    b, S, down, outlet_node, g, R, (_, v0) = walk_case
    # the graph says U -> X -> V and X owns no lines: the walk goes on to V
    g = pd.DataFrame({"uid": ["U", "X", "V", "W"], "downstream": ["X", "V", "", ""],
                      "drainage_km2_raster": [1.0, 2.0, 100.0, 5.0]})
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    gw = N[N.repair == "graph_walk"]
    assert len(gw) == 1 and gw.end_node.iloc[0] == v0
    assert b.graph_walk_repair.rerouted.hops.iloc[0] == 1


def _pit_case(b):
    # U's lines end at a pit (node E); the graph says U drains to V, whose outlet is B
    A, E, B, C = "0.0,1.0", "1.0,1.0", "3.0,0.0", "4.0,0.0"
    S = pd.DataFrame({"start_node": [A, B], "end_node": [E, C], "cat": [1, 2], "order_core": [1.0, 2.0],
                      "geometry": [shapely.LineString([(0, 1), (1, 1)]), shapely.LineString([(3, 0), (4, 0)])],
                      "mws_uid": ["U", "V"]})
    return S, [-1, -1], {A: "U", B: "V"}, (A, E, B)


def test_pit_connector_joins_the_line_end_to_the_graph_target(b):
    S, down, outlet_node, (A, E, B) = _pit_case(b)
    g = pd.DataFrame({"uid": ["U", "V"], "downstream": ["V", ""], "source": ["graph", ""]})
    R, C = b.repair(S, down, outlet_node, g)
    assert R.set_index("uid").outcome.to_dict() == {"U": "connector", "V": "both end"}
    assert len(C) == 1
    c = C.iloc[0]
    assert (c.start_node, c.end_node, c.mws_uid) == (E, B, "U")
    assert c.geometry.coords[0] == (1.0, 1.0) and c.geometry.coords[-1] == (3.0, 0.0)


def test_pit_connector_one_per_pit(b):
    # a second MWS whose lines end in the same pit gets no second connector
    S, down, outlet_node, (A, E, B) = _pit_case(b)
    A2 = "0.0,2.0"
    S = pd.concat([S, pd.DataFrame({"start_node": [A2], "end_node": [E], "cat": [3], "order_core": [1.0],
                                    "geometry": [shapely.LineString([(0, 2), (1, 1)])], "mws_uid": ["U2"]})],
                  ignore_index=True)
    outlet_node = dict(outlet_node, **{A2: "U2"})
    g = pd.DataFrame({"uid": ["U", "U2", "V"], "downstream": ["V", "V", ""], "source": ["graph", "graph", ""]})
    R, C = b.repair(S, [-1, -1, -1], outlet_node, g)
    assert (R.outcome == "connector").sum() == 2
    assert len(C) == 1 and C.start_node.iloc[0] == E


def test_disagreement_is_kept_and_classified(b):
    # U's lines reach W, the graph says V: lines kept, classified
    A, B, Wn = "0.0,0.0", "3.0,0.0", "1.0,1.0"
    S = pd.DataFrame({"start_node": [A, Wn, B], "end_node": [Wn, "2.0,2.0", "4.0,0.0"], "cat": [1, 2, 3],
                      "order_core": [1.0, 1.0, 1.0],
                      "geometry": [shapely.LineString([(0, 0), (1, 1)]), shapely.LineString([(1, 1), (2, 2)]),
                                   shapely.LineString([(3, 0), (4, 0)])], "mws_uid": ["U", "W", "V"]})
    g = pd.DataFrame({"uid": ["U", "V", "W"], "downstream": ["V", "", ""], "source": ["", "", ""]})
    R, C = b.repair(S, [1, -1, -1], {A: "U", B: "V", Wn: "W"}, g)
    r = R.set_index("uid").loc["U"]
    assert r.outcome == "disagree (lines kept)" and r.lines_next == "W"
    assert r.outcome_detail == "lines go to another river"
    assert len(C) == 0


def test_no_connector_back_up_to_a_target_whose_lines_already_pass_the_end(b):
    # U's lines end at E; the graph says U -> V, but V's own line (B -> E) already flows down to E: a connector E -> B
    # would close a ring
    A, E, B = "0.0,1.0", "1.0,1.0", "1.0,3.0"
    S = pd.DataFrame({"start_node": [A, B], "end_node": [E, E], "cat": [1, 2], "order_core": [1.0, 2.0],
                      "geometry": [shapely.LineString([(0, 1), (1, 1)]), shapely.LineString([(1, 3), (1, 1)])],
                      "mws_uid": ["U", "V"]})
    g = pd.DataFrame({"uid": ["U", "V"], "downstream": ["V", ""], "source": ["raster_walk", ""]})
    R, C = b.repair(S, [-1, -1], {A: "U", B: "V"}, g)
    assert R.set_index("uid").outcome["U"] == "joins just below the target's outlet"
    assert len(C) == 0


def test_graph_walk_does_not_join_a_line_that_flows_back_to_the_outlet(walk_case):
    b, S, down, outlet_node, g, R, (out_u, v0) = walk_case
    # V's line flows on to U's outlet node: joining it would make a ring
    S = S.copy()
    S.loc[2, "end_node"] = out_u
    N, Sup = b.graph_walk_repair(S, down, outlet_node, g, R)
    assert (N.repair == "graph_walk").sum() == 0 and len(Sup) == 0
