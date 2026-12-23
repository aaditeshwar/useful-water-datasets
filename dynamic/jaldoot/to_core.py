"""Jaldoot well levels per MWS and year (all of India) into the CoRE store.

Readings and pairs (standardise.py) are placed in the MWS whose polygon holds them (point in polygon, all MWS of
India); readings whose point fails the checks (shared office coordinate, far from the block, none) are left out.
Per MWS and year (the calendar year of the May and October campaigns; May falls just before the hydrological year
that starts in June, October inside it):
  dtw_pre_m, dtw_post_m   median depth to water over wells with a good level and point (m below ground)
  rise_m                  median rise over clean pairs (pre - post; + = the water table rose)
  n_pre, n_post, n_pairs  counts behind the medians
  share_integer           share of the pre-monsoon levels that are whole metres (a quality hint)
Output: out/assets/jaldoot/jaldoot_mws.parquet; store mws/annual, alias jaldoot
"""
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings, store  # noqa: E402
from common.zonal import mws_polygons  # noqa: E402


def in_mws(points, polys):
    j = gpd.sjoin(points, polys[["uid", "geometry"]], predicate="within", how="left")
    return j[~j.index.duplicated()].uid


def main():
    d = settings.ASSETS / "jaldoot"
    R = gpd.read_parquet(d / "jaldoot_readings.parquet")
    P = gpd.read_parquet(d / "jaldoot_pairs.parquet")
    polys = mws_polygons(settings.CORE_ROOT, settings.MWS_FGB)
    R = R[R.ok_point & R.ok_level & R.geometry.notna() & ~R.geometry.is_empty].copy()
    R["mws_id"] = in_mws(R, polys)
    P = P[P.clean & P.geometry.notna() & ~P.geometry.is_empty].copy()
    P["mws_id"] = in_mws(P, polys)
    pre = R[R.phase == "pre"].groupby(["mws_id", "year"]).agg(dtw_pre_m=("dtw_m", "median"), n_pre=("dtw_m", "size"),
                                                               share_integer=("f_integer", "mean"))
    post = R[R.phase == "post"].groupby(["mws_id", "year"]).agg(dtw_post_m=("dtw_m", "median"),
                                                                 n_post=("dtw_m", "size"))
    rise = P.groupby(["mws_id", "year"]).agg(rise_m=("rise_m", "median"), n_pairs=("rise_m", "size"))
    m = pre.join(post, how="outer").join(rise, how="outer").reset_index()
    for c in ("n_pre", "n_post", "n_pairs"):
        m[c] = m[c].fillna(0).astype("int32")
    m = m.round(3)
    m.to_parquet(d / "jaldoot_mws.parquet", index=False)
    print(f"MWS-years {len(m)} in {m.mws_id.nunique()} MWS; with a clean rise {int((m.n_pairs > 0).sum())}")
    store.write_dataset(m, "mws", "annual", "jaldoot", "Jaldoot well levels (MoRD / MoPR public portal), cleaned",
                        units={"dtw_pre_m": "m", "dtw_post_m": "m", "rise_m": "m", "share_integer": "0-1"},
                        notes={"dtw_pre_m": "May campaign of this calendar year",
                               "dtw_post_m": "October campaign of this calendar year",
                               "rise_m": "median of pre - post over clean pairs (same well, same year)"})


if __name__ == "__main__":
    main()
