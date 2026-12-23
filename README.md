# useful-water-datasets

Code that fetches, standardises and summarises water datasets for the CoRE Stack. Each dataset reaches two forms:

1. **Standard (asset) form**, under `out/assets/<dataset>/`: the raw data cleaned into a few well-described files,
   ready to upload as Google Earth Engine assets. Points and lines are GeoParquet (EPSG:4326), tables are parquet
   or CSV, and rasters are cloud-optimised GeoTIFFs.
2. **CoRE form**, under `out/store/`: summaries per micro-watershed (MWS), village or gauge, in the parquet layout
   of the SEFT store (`social-ecological-functional-types`, `seft/store`):

   ```
   store/<entity>/<table>/state=<slug>/district=<slug>/<tehsil>.parquet
   store/manifest.json        "<alias>__<field>": {source, field, unit, note}
   ```

   - Entities are `mws`, `village` and `gauge`.
   - Tables are `static`, `annual` (key + `year`, the first year of the hydrological year), `sub-annual`
     (+ `season`, `date`) and `daily` (+ `date`).
   - Each dataset writes its columns under its own alias (`mwsnet__downstream_mws`, `gdw__dams_upstream`, ...).
     Several datasets therefore share one file per tehsil, and re-running one dataset replaces only its own
     columns.
   - An MWS that crosses tehsils appears in each tehsil's file, as in SEFT. Tehsils come from the basin tables
     on the CoRE mount.

The datasets, their sources, licences and update cadence are in [DATASETS.md](DATASETS.md).

## Layout

```
common/            settings (.env), the store writer, raster and MWS helpers
static/<dataset>/  datasets that do not change (or change rarely): fetch.py, standardise.py, to_core.py
dynamic/<dataset>/ datasets refreshed regularly: fetch.py (incremental: only what is new), standardise.py, to_core.py
derived/<dataset>/ layers computed from CoRE's own base layers (the MWS drainage graph; later the drainage lines)
tests/             unit tests on small synthetic inputs (pytest)
scripts/run_bg.sh  starts long jobs in the background with a log (logs/_NAME.log)
```

## Setup

```
cp .env.example .env        # then edit the paths; no keys go in .env, only the paths of key files
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
python3.11 -m venv .venv-grrr && .venv-grrr/bin/pip install -r requirements-grrr.txt   # only for GRRR
```

- `DATA_DIR` holds the raw downloads (`DATA_DIR/raw/<dataset>/`).
- `OUT_DIR` receives the assets and the store.
- `CORE_ROOT` is the CoRE mount, which is read only.

## Running and testing

Each script prints what it does and what it wrote; `--help` lists its options.

- Fetch scripts skip files they already hold, so they can be re-run after an interruption.
- `--sample` fetches one small piece (one district, one block, one chunk) into `out/sample/raw/`. This tests the
  download code without touching real data.
- `standardise.py` and `to_core.py` read from `DATA_DIR`. To test them on data that has already been downloaded,
  point `DATA_DIR` at a folder that holds it.
- `.venv/bin/python -m pytest -q tests` runs the unit tests (seconds, no network, no mount).

## Datasets

| Folder | Dataset |
|---|---|
| `derived/mws_connectivity` | MWS drainage graph from CoRE's single-flow catchment raster (replaces `mws_connectivity`) |
