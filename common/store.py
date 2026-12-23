"""The CoRE data structure as parquet files, laid out as in the SEFT store (social-ecological-functional-types,
seft/store/schema.py and write.py):

    store/<entity>/<table>/state=<slug>/district=<slug>/<tehsil_slug>.parquet
    store/manifest.json      column catalogue: "<alias>__<field>": {source, field, unit, note}

entity  mws, village, gauge, dam, ...      table  static, annual, sub-annual, daily
Keys    mws/*      mws_id (string, e.g. "12_313813")
        village/*  village_id (int64, census code as in CoRE)
        gauge/*    gauge_id (string)
        */annual   key + year (int16: the hydrological year's first calendar year, 2017 for 2017-18)
        */sub-annual  key + year + season (kharif, rabi, zaid) + date (season start: 1 Jun, 1 Oct, 1 Mar)
        */daily    key + date
Every file also holds state, district, tehsil (slugs). Columns of a dataset are named <alias>__<field>, so several
datasets share one file per tehsil: writing a dataset replaces only its own alias's columns and keeps the rest.

Where a row belongs: an MWS goes to every tehsil it falls in (from the basin tables on the CoRE mount,
tehsil_subbasin_mws), so an MWS that straddles tehsils appears in each of their files with the same values, as in
SEFT. Rows of other entities carry the mws_id of the MWS they lie in, and go where that MWS goes.
"""
import json
import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import settings

KEYS = {"static": [], "annual": ["year"], "sub-annual": ["year", "season", "date"], "daily": ["date"]}
ENTITY_KEY = {"mws": "mws_id", "village": "village_id", "gauge": "gauge_id", "dam": "dam_id", "outlet": "outlet_id"}
ADMIN = ["state", "district", "tehsil"]


def slug(s):
    """Lowercase, non-alphanumerics to underscore (SEFT's seft/util.py slug)."""
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")


def parquet_path(entity, table, state, district, tehsil, root=None):
    root = Path(root or settings.STORE)
    return root / entity / table / f"state={slug(state)}" / f"district={slug(district)}" / f"{slug(tehsil)}.parquet"


@lru_cache(maxsize=1)
def mws_admin(gpkg=None):
    """mws_id -> its (state, district, tehsil) slugs, one row per tehsil the MWS falls in (pan-India)."""
    gpkg = Path(gpkg or settings.CORE_ROOT / settings.BASINS_GPKG)
    con = sqlite3.connect(f"file:{gpkg}?mode=ro", uri=True)
    t = pd.read_sql("select distinct mws_uid, state_slug, district_slug, tehsil_slug from tehsil_subbasin_mws", con)
    con.close()
    t.columns = ["mws_id", "state", "district", "tehsil"]
    t["mws_id"] = t.mws_id.astype(str)
    for c in ADMIN:
        t[c] = t[c].map(slug)
    return t.drop_duplicates()


def write_table(table, path):
    """Atomic zstd parquet write, the same settings as SEFT's pqio.write_table."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as f:
        w = pq.ParquetWriter(f, table.schema, compression="zstd", compression_level=3, use_dictionary=True,
                             write_statistics=True, writer_engine_version="V2")
        w.write_table(table, row_group_size=65536)
        w.close()
    os.replace(tmp, path)
    return path


def merge_manifest(entries, entity, table, root=None):
    root = Path(root or settings.STORE)
    mf = root / "manifest.json"
    m = json.loads(mf.read_text()) if mf.exists() else {"format": 1, "schema_version": 1, "columns": {}}
    m["columns"].setdefault(f"{entity}/{table}", {}).update(entries)
    root.mkdir(parents=True, exist_ok=True)
    tmp = mf.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=1, sort_keys=True))
    os.replace(tmp, mf)


def write_dataset(df, entity, table, alias, source, units=None, notes=None, admin=None, root=None, log=print):
    """Write one dataset's columns into the store.

    df: the entity key (and mws_id for non-MWS entities), the table's time keys, and the dataset's fields (plain
    names; they are stored as <alias>__<field>). admin: an mws_admin()-shaped frame (default: from the mount).
    Returns the number of files written.
    """
    key = ENTITY_KEY[entity]
    tkeys = KEYS[table]
    if "mws_id" not in df:
        raise ValueError("df needs mws_id to place rows in tehsils")
    fields = [c for c in df.columns if c not in {key, "mws_id", *tkeys, *ADMIN}]
    out = df.rename(columns={c: f"{alias}__{c}" for c in fields})
    out["mws_id"] = out.mws_id.astype(str)
    adm = admin if admin is not None else mws_admin()
    out = out.merge(adm, on="mws_id", how="inner")
    lost = df.mws_id.nunique() - out.mws_id.nunique()
    if lost:
        log(f"  {alias}: {lost} MWS ids not in the tehsil table were left out")
    if "year" in out:
        out["year"] = out.year.astype("int16")
    ids = [key] + (["mws_id"] if key != "mws_id" else []) + tkeys
    own = [f"{alias}__{c}" for c in fields]
    n = 0
    for (s, d, t), part in out.groupby(ADMIN, sort=False):
        p = parquet_path(entity, table, s, d, t, root)
        part = part[ADMIN + ids + own].reset_index(drop=True)
        if p.exists():
            old = pq.read_table(p).to_pandas()
            old = old[[c for c in old.columns if not c.startswith(f"{alias}__")]]
            if len(old.columns) > len(ADMIN) + len(ids):
                part = old.merge(part, on=ADMIN + [c for c in ids if c in old.columns], how="outer")
        write_table(pa.Table.from_pandas(part, preserve_index=False), p)
        n += 1
    units, notes = units or {}, notes or {}
    merge_manifest({f"{alias}__{c}": {"source": source, "field": c, **({"unit": units[c]} if c in units else {}),
                                       **({"note": notes[c]} if c in notes else {})} for c in fields},
                   entity, table, root)
    log(f"  {alias}: {len(fields)} columns, {out[key].nunique()} {entity} rows' keys, {n} tehsil files "
        f"under {entity}/{table}")
    return n


def read_dataset(entity, table, alias=None, root=None, columns=None):
    """All tehsil files of one table as one frame (deduplicated on its keys), optionally one alias's columns only."""
    root = Path(root or settings.STORE)
    files = sorted((root / entity / table).glob("state=*/district=*/*.parquet"))
    if not files:
        return pd.DataFrame()
    frames = []
    for f in files:
        t = pq.read_table(f).to_pandas()
        if alias:
            t = t[[c for c in t.columns if "__" not in c or c.startswith(f"{alias}__")]]
        frames.append(t)
    x = pd.concat(frames, ignore_index=True)
    keys = [ENTITY_KEY[entity]] + KEYS[table]
    return x.drop_duplicates(subset=[k for k in keys if k in x.columns])
