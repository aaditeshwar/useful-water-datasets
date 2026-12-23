"""The MWS drainage graph (derived/mws_connectivity) and the things built on it: placing points (gauges, dams, model
outlets) on the right MWS by upstream area, and sums over everything upstream.

Placing a point (the method of groundwater-modelling script 81, methodology Appendix A):
  * its catchment is read off the single-flow raster: the largest value within 300 m (the river cell beside it);
    for gauges the search widens to 1 km and 2.5 km while the value stays below 100 km2 (gauge placed off its river);
  * candidates are the MWS within `radius_km` that lie on the routing chain (graph drainage >= half the raster
    drainage at their outlet: an MWS that merely clips a river has the river's value at its outlet but little of its
    area upstream in the graph);
  * the candidate whose raster drainage is closest in log terms to the point's catchment (reported, else from the
    raster) wins; flag ok (ratio 0.7-1.43), check (0.5-2) or poor;
  * optionally (gauges), a point still check or poor goes to the MWS that holds its river cell (a gauge on a
    tributary just above its mouth: no MWS outlet carries the tributary's area).
"""
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

from . import settings


class Graph:
    def __init__(self, path=None):
        path = Path(path or settings.ASSETS / "mws_connectivity" / "mws_connectivity.parquet")
        self.path = path
        g = pd.read_parquet(path)
        g["uid"] = g.uid.astype(str)
        self.g = g.set_index("uid")
        self.down = dict(zip(g.uid, g.downstream.fillna("")))
        self.area = dict(zip(g.uid, g.area_km2))
        self._order = None

    def order(self):
        """MWS from headwaters to outlets (every MWS before its downstream one)."""
        if self._order is None:
            indeg = defaultdict(int)
            for u, v in self.down.items():
                if v:
                    indeg[v] += 1
            q = [u for u in self.down if indeg[u] == 0]
            out = []
            while q:
                u = q.pop()
                out.append(u)
                v = self.down.get(u, "")
                if v in self.down:
                    indeg[v] -= 1
                    if indeg[v] == 0:
                        q.append(v)
            self._order = out
        return self._order

    def accumulate(self, own):
        """Sum of `own` (dict uid -> value) over each MWS and everything upstream of it."""
        acc = {u: float(own.get(u, 0.0)) for u in self.down}
        for u in self.order():
            v = self.down[u]
            if v in acc:
                acc[v] += acc[u]
        return acc

    def area_above(self, marked):
        """For each MWS, the area upstream of it (itself included) that drains through a marked MWS (e.g. one with a
        dam) on the way. A mark is taken to sit at the MWS outlet, so all of a marked MWS's upstream area counts."""
        acc = self.accumulate(self.area)
        above = {u: 0.0 for u in self.down}
        for u in self.order():
            if u in marked:
                above[u] = acc[u]
            v = self.down[u]
            if v in above:
                above[v] += above[u]
        return above, acc

    def upstream(self, u):
        if not hasattr(self, "_ups"):
            self._ups = defaultdict(list)
            for a, b in self.down.items():
                if b:
                    self._ups[b].append(a)
        out, st = set(), [u]
        while st:
            x = st.pop()
            if x in out:
                continue
            out.add(x)
            st += self._ups.get(x, [])
        return out


class Placer:
    """Places points on MWS by upstream area (see the module docstring)."""

    def __init__(self, graph, root=None, raster_scale=None):
        import pyogrio
        from .raster import Mosaic
        root = Path(root or settings.CORE_ROOT)
        self.G = graph
        files = sorted((root / settings.CATCHMENT_RASTER_DIR).glob("*.tif"))
        self.M = Mosaic(files)
        p = pyogrio.read_dataframe(root / settings.MWS_FGB, columns=["uid"])
        p["uid"] = p.uid.astype(str)
        p = p.dissolve("uid", as_index=False).to_crs("EPSG:4326")
        p = p[p.uid.isin(graph.g.index)].reset_index(drop=True)
        self.poly = p
        self.tree = shapely.STRtree(p.geometry.values)
        gg = graph.g
        self.raster_km2 = gg.drainage_km2_raster.reindex(p.uid).values
        self.graph_km2 = gg.drainage_km2_graph.reindex(p.uid).values
        # raster units per km2, as found by the graph build (written to meta.json next to the graph)
        if raster_scale is None:
            import json
            raster_scale = json.loads((graph.path.parent / "meta.json").read_text())["raster_units_per_km2"]
        self.scale = float(raster_scale)

    def catchment(self, lon, lat, radii=(300,), min_km2=0.0):
        """Largest catchment (km2) near each point, the search radius used, and that cell's lon, lat."""
        out = []
        for x, y in zip(lon, lat):
            r, c = self.M.rc(x, y)
            m_per_cell = self.M.ry * 110570
            v, rad, cell = np.nan, radii[0], (np.nan, np.nan)
            for rad in radii:
                k = max(1, int(round(rad / m_per_cell)))
                arr, _ = self.M.read_rc(r - k, r + k + 1, c - k, c + k + 1)
                if np.isfinite(arr).any():
                    i, j = np.unravel_index(np.nanargmax(arr), arr.shape)
                    v, cell = arr[i, j] / self.scale, self.M.xy(r - k + i, c - k + j)
                if np.isfinite(v) and v >= min_km2:
                    break
            out.append((v, rad, cell[0], cell[1]))
        return pd.DataFrame(out, columns=["raster_catch_km2", "catch_search_m", "river_lon", "river_lat"])

    def _near(self, x, y, radius_km):
        kx, ky = 111.32 * math.cos(math.radians(y)), 110.57
        dx, dy = radius_km / kx, radius_km / ky
        idx = self.tree.query(shapely.box(x - dx, y - dy, x + dx, y + dy))
        if not len(idx):
            return idx, np.array([])
        geoms = shapely.transform(self.poly.geometry.values[idx], lambda a: a * [kx, ky])
        d = shapely.distance(geoms, shapely.Point(x * kx, y * ky))
        keep = d <= radius_km
        return idx[keep], d[keep]

    def place(self, lon, lat, reported_km2=None, radius_km=5.0, radii=(300,), min_km2=0.0, river_cell=False):
        """One row per point: uid, dist_km, drainage_km2 (raster, at that MWS's outlet), point_km2 (the catchment
        used: reported, else raster), raster_catch_km2, ratio, flag, method."""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        rep = np.full(len(lon), np.nan) if reported_km2 is None else np.asarray(reported_km2, float)
        cat = self.catchment(lon, lat, radii, min_km2)
        rows = []
        for k in range(len(lon)):
            A = rep[k] if np.isfinite(rep[k]) and rep[k] > 0 else cat.raster_catch_km2[k]
            idx, d = self._near(lon[k], lat[k], radius_km)
            ok = self.graph_km2[idx] >= 0.5 * self.raster_km2[idx]
            idx, d = idx[ok], d[ok]
            if not len(idx):
                rows.append(dict(uid=None, dist_km=np.nan, drainage_km2=np.nan, point_km2=A, ratio=np.nan,
                                 flag="no MWS within radius", method=""))
                continue
            D = self.raster_km2[idx]
            if np.isfinite(A) and A > 0:
                score = np.abs(np.log(np.where(D > 0, D, np.nan) / A))
                score = np.where(np.isfinite(score), score, np.inf)
                b = np.lexsort((d, score))[0]
                ratio = D[b] / A
                flag = "ok" if 0.7 <= ratio <= 1.43 else ("check" if 0.5 <= ratio <= 2 else "poor")
            else:
                b = int(np.nanargmax(D))
                ratio, flag = np.nan, "no catchment: largest drainage nearby"
            rows.append(dict(uid=self.poly.uid.values[idx[b]], dist_km=round(float(d[b]), 2),
                             drainage_km2=float(D[b]), point_km2=A, ratio=ratio, flag=flag, method="drainage match"))
        out = pd.concat([pd.DataFrame(rows), cat], axis=1)
        if river_cell:
            bad = out.flag.isin(["poor", "check"]) & out.river_lon.notna()
            for k in np.flatnonzero(bad.values):
                hit = self.tree.query(shapely.Point(out.river_lon[k], out.river_lat[k]), predicate="within")
                if len(hit):
                    j = hit[0]
                    out.loc[k, ["uid", "drainage_km2"]] = [self.poly.uid.values[j], self.graph_km2[j]]
                    out.loc[k, "ratio"] = self.graph_km2[j] / out.raster_catch_km2[k]
                    out.loc[k, ["flag", "method"]] = ["MWS holding the river cell", "river cell"]
        return out
