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

The datasets, their sources, licences and update cadence are in [DATASETS.md](DATASETS.md). How to take the repository over and
keep it running: [HANDOVER.md](HANDOVER.md); results and open issues: [STATUS.md](STATUS.md).

## Layout

```
common/            settings (.env), the store writer, raster and MWS helpers
static/<dataset>/  datasets that do not change (or change rarely): fetch.py, standardise.py, to_core.py
dynamic/<dataset>/ datasets refreshed regularly: fetch.py (incremental: only what is new), standardise.py, to_core.py
derived/<dataset>/ layers computed from CoRE's own base layers (the MWS drainage graph, the repaired drainage lines)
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

See [DATASETS.md](DATASETS.md) for each dataset's source, licence, update cadence and both of its forms. In short:

| Folder | Dataset |
|---|---|
| `derived/mws_connectivity` | MWS drainage graph from CoRE's single-flow catchment raster; replaces `mws_connectivity` |
| `static/dams_gdw` | Global Dam Watch dams, placed on the graph; dams and regulation per MWS |
| `static/chuphal_mishra` | Reconstructed streamflow 1951-2021 (reaches + monthly and daily flow; matched to MWS in a later step) |
| `static/thickness_glofas` | Soil, regolith and sediment thickness; GloFAS groundwater parameters |
| `static/paddy`, `static/sugarcane` | Paddy (2015, 2024) and sugarcane areas per MWS |
| `static/mi6` | 6th Minor Irrigation Census, per village and MWS |
| `static/cgwb` | CGWB groundwater resources per block, per MWS and year |
| `dynamic/cwc_discharge` | CWC daily discharge, baseflow, and gauge regulation |
| `dynamic/grrr` | Google's GRRR modelled flow, for ungauged rivers |
| `dynamic/jaldoot` | Jaldoot May and October well levels |
| `derived/drainage_lines` | CoRE's drainage lines repaired to agree with the MWS graph, order recomputed; per-MWS `dline` stats (Krishna; rasters wait for SRTM flow directions) |

## Order of runs

The graph comes first. Dams use it, and CWC and GRRR use both the graph and the dams.

```
derived/mws_connectivity/build.py
static/dams_gdw/{fetch,standardise,to_core}.py
dynamic/cwc_discharge/{fetch,standardise,to_core}.py
dynamic/grrr/{fetch,standardise,to_core}.py      (fetch with .venv-grrr)
the rest in any order
```
