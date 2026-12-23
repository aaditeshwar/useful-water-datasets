import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import fixtures
    root = fixtures.make_mount(tmp_path / "mount")
    monkeypatch.setenv("CORE_ROOT", str(root))
    monkeypatch.setenv("OUT_DIR", str(tmp_path / "out"))
    for m in [m for m in sys.modules if m.startswith("common")]:
        del sys.modules[m]
    return root, tmp_path / "out"


def test_graph(env):
    root, out = env
    r = subprocess.run([sys.executable, str(REPO / "derived/mws_connectivity/build.py"), "--workers", "2",
                        "--root", str(root)], capture_output=True, text=True, env=os.environ.copy())
    print(r.stdout[-3000:], r.stderr[-3000:])
    assert r.returncode == 0
    g = pd.read_parquet(out / "assets/mws_connectivity/mws_connectivity.parquet").set_index("uid")
    assert g.loc["9_1", "downstream"] == "9_2"
    assert g.loc["9_4", "downstream"] == "9_2"
    assert g.loc["9_2", "downstream"] == "9_3"
    assert g.loc["9_3", "downstream"] == "" and g.loc["9_3", "end"] in ("pit", "off_mws")
    assert sorted(g.loc["9_2", "upstream"]) == ["9_1", "9_4"]
    assert g.loc["9_3", "n_upstream_all"] == 3
    # the whole grid drains through C: graph drainage = total area, and the raster agrees within a few percent
    tot = g.area_km2.sum()
    assert abs(g.loc["9_3", "drainage_km2_graph"] - tot) < 1e-6
    # store: one file per tehsil; the straddling MWS 9_2 is in both
    from common import store
    s = store.read_dataset("mws", "static", "mwsnet", root=out / "store")
    assert set(s.mws_id) == {"9_1", "9_2", "9_3", "9_4"}
    west = pd.read_parquet(out / "store/mws/static/state=maharashtra/district=pune/west_tehsil.parquet")
    assert set(west.mws_id) == {"9_1", "9_2"}
    assert "mwsnet__downstream_mws" in west.columns
