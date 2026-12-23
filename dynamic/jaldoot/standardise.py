"""Jaldoot block downloads -> one table of readings with quality flags, and pre/post-monsoon pairs per well.

Input : DATA_DIR/raw/jaldoot/<season>/*.csv (fetch.py)
Flags per reading (thresholds are choices, not standards; as groundwater-modelling script 74):
  f_nolevel no level; f_badlevel level <= 0 or > 60 m (dug wells); f_integer whole-metre level;
  f_nocoord no coordinates or outside India; f_sharedcoord >= 5 wells of a season on one 10 m point (uploaded from an
  office, not at the well); f_farblock > 40 km from its block's median point.
Pairs: the pre-monsoon (May) and post-monsoon (October) reading of the same Well ID in the same year; rise = pre -
post (+ = the water table rose). A pair is clean if both levels pass, the point passes, the well did not move > 1 km
between the readings, and the rise is within -1 .. +20 m.
Output: out/assets/jaldoot/jaldoot_readings.parquet  GeoParquet points: season, phase, year, state, district, block,
            panchayat, village, well_id, diameter_m, dtw_m, lat, lon, flags, ok_level, ok_point
        out/assets/jaldoot/jaldoot_pairs.parquet     GeoParquet (pre-monsoon point): well_id, year, dtw_pre_m,
            dtw_post_m, rise_m, flags, clean

    .venv/bin/python dynamic/jaldoot/standardise.py
"""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402


def readings():
    files = sorted((settings.RAW / "jaldoot").glob("*/*.csv"))
    parts = [pd.read_csv(f, dtype=str).assign(season=f.parent.name) for f in files if f.stat().st_size > 0]
    J = pd.concat(parts, ignore_index=True)
    for c in ("state", "district", "block"):
        J[c] = J[c].str.upper().str.strip()
    J = J.drop_duplicates(["season", "well_id"])
    for c in ("diameter_m", "dtw_m", "lat", "lon"):
        J[c] = pd.to_numeric(J[c], errors="coerce")
    J["phase"] = J.season.str.extract(r"^(pre|post)")[0]
    J["year"] = J.season.str[-4:].astype(int)
    J["f_nolevel"] = J.dtw_m.isna()
    J["f_badlevel"] = (J.dtw_m <= 0) | (J.dtw_m > 60)
    J["f_integer"] = J.dtw_m.notna() & (J.dtw_m % 1 == 0)
    J["f_nocoord"] = J.lat.isna() | J.lon.isna() | ~J.lat.between(6, 37.5) | ~J.lon.between(68, 98)
    key = J.lat.round(4).astype(str) + "," + J.lon.round(4).astype(str)
    cnt = J[~J.f_nocoord].groupby([J.season, key]).size()
    J["f_sharedcoord"] = pd.Series(list(zip(J.season, key))).map(cnt).fillna(0).values >= 5
    med = J[~J.f_nocoord].groupby(["state", "district", "block"])[["lat", "lon"]].median()
    m = J.join(med, on=["state", "district", "block"], rsuffix="_b")
    J["f_farblock"] = np.hypot((m.lat - m.lat_b) * 111, (m.lon - m.lon_b) * 111 * np.cos(np.radians(m.lat_b))) > 40
    J["ok_level"] = ~(J.f_nolevel | J.f_badlevel)
    J["ok_point"] = ~(J.f_nocoord | J.f_sharedcoord | J.f_farblock)
    return J, len(files)


def pairs(J):
    pre = J[J.phase == "pre"].set_index(["well_id", "year"])
    post = J[J.phase == "post"].set_index(["well_id", "year"])
    P = pre[["state", "district", "block", "panchayat", "village", "dtw_m", "lat", "lon", "ok_level", "ok_point",
             "f_integer"]].join(post[["dtw_m", "ok_level", "lat", "lon"]], rsuffix="_post", how="inner").reset_index()
    P = P.rename(columns={"dtw_m": "dtw_pre_m", "dtw_m_post": "dtw_post_m"})
    P["rise_m"] = P.dtw_pre_m - P.dtw_post_m
    P["both"] = P.ok_level & P.ok_level_post
    P["f_wrongsign"] = P.both & (P.rise_m < -1.0)
    P["f_bigswing"] = P.both & (P.rise_m.abs() > 20)
    P["f_moved"] = np.hypot((P.lat - P.lat_post) * 111, (P.lon - P.lon_post) * 111 * np.cos(np.radians(P.lat))) > 1
    P["clean"] = P.both & P.ok_point & ~P.f_wrongsign & ~P.f_bigswing & ~P.f_moved
    return P


def main():
    J, n = readings()
    out = settings.asset_dir("jaldoot")
    print(f"{n} block files, {len(J)} readings, {J.well_id.nunique()} wells; flag rates by season (%):")
    print(J.groupby("season")[[c for c in J if c.startswith("f_")]].mean().mul(100).round(1).to_string())
    ok = J.lat.notna() & J.lon.notna()
    gpd.GeoDataFrame(J, geometry=gpd.points_from_xy(J.lon.where(ok), J.lat.where(ok)), crs="EPSG:4326").to_parquet(
        out / "jaldoot_readings.parquet", index=False)
    P = pairs(J)
    okp = P.lat.notna() & P.lon.notna()
    gpd.GeoDataFrame(P, geometry=gpd.points_from_xy(P.lon.where(okp), P.lat.where(okp)), crs="EPSG:4326").to_parquet(
        out / "jaldoot_pairs.parquet", index=False)
    print(f"pairs {len(P)}, clean {int(P.clean.sum())}; median clean rise {P.rise_m[P.clean].median():.2f} m")


if __name__ == "__main__":
    main()
