# Handing this repository over to the CoRE Stack team

This note is for the person on the CoRE team who will run and maintain these datasets. Read it with
[README.md](README.md) (layout, setup, how each script runs), [DATASETS.md](DATASETS.md) (sources, licences,
cadence) and [STATUS.md](STATUS.md) (what the first full run produced and what is still open).

## 1. What you are taking over

- **Code**, in this repository: one folder per dataset, each with `fetch.py` → `standardise.py` → `to_core.py`, plus
  `derived/mws_connectivity`, a drainage graph of all MWS built from CoRE's own layers.
- **Outputs**, on the NFS machine under `OUT_DIR` (`/home/aseth/core-stack/useful-water-datasets/out` in the first
  run): `assets/` (standard form, for GEE) and `store/` (CoRE form, per MWS / village / gauge, SEFT layout).
- **Raw downloads**, under `DATA_DIR/raw/` (the first run used groundwater-modelling's `data/raw`).

Nothing in git holds data or keys. `.env` holds paths only, and key files are named `*key*.txt`, which git ignores.

## 2. Steps for the handover

1. **Repository.** Transfer `aaditeshwar/useful-water-datasets` to the CoRE organisation on GitHub (Settings →
   Transfer), or fork it there and archive this one. Add the maintainers as owners. There are no secrets in the
   repository to rotate.
2. **Machine and paths.** Clone it where the team runs jobs, then set up as in the README: `cp .env.example .env`,
   the two virtual environments, `pytest` (`.venv/bin/python -m pytest -q tests` must pass, 8 tests). Point
   `DATA_DIR` at a raw-data folder the team owns (§3) and `OUT_DIR` at the output folder. `CORE_ROOT` is the CoRE
   mount (`/mnt/act4d/core_stack_data`); the code only reads it.
3. **Keys.** Two datasets need a key, each kept in a file outside git, named in `.env`, read only by the script that
   needs it and sent only to its own host:
   - data.gov.in (`DATA_GOV_KEY_FILE`) is used by the MI Census fetch (`static/mi6`). India-WRIS, Zenodo, figshare,
     JRC and the GRRR bucket need no key.
   - NASA Earthdata (`EARTHDATA_TOKEN_FILE`) is used only for the Pelletier thickness download (§5).
   Use the team's own accounts, not the ones used in the first run.
4. **Raw data.** The raw folders are on the mount (§3); point `DATA_DIR` there, so every dataset can be rebuilt
   without downloading again.
5. **Outputs onto the mount.** Copy the assets and the store (§3). After that, the mount is the reference copy.
6. **First rerun by the team.** Run each dataset's `to_core.py` from the copied raw data, compare its summary lines
   with STATUS.md, and run the fetch scripts' `--sample` modes once to confirm downloads work from the team's
   network (STATUS.md lists what to expect).
7. **Schedule the dynamic datasets** (§4).
8. **Publish** (§6).

## 3. Copying data

Everything goes to one folder on the CoRE mount, `/mnt/act4d/core_stack_data/water_datasets`: the raw downloads under
`raw/` (same layout as `DATA_DIR/raw`, so the team can set `DATA_DIR` to this folder and rebuild any dataset without
downloading again), and the two output forms beside it. Run on the NFS machine, as the user who can write to the
mount, once the MI Census and CGWB rebuilds have finished (`logs/_mi6_raw.log` and `logs/_cgwb_raw.log` end with
`EXIT 0`):

```
SRC=/home/aseth/core-stack/hydrological-toolkit/groundwater-modelling/data/raw
OUT=/home/aseth/core-stack/useful-water-datasets/out
DST=/mnt/act4d/core_stack_data/water_datasets

mkdir -p $DST/raw/external && test -w $DST && echo "writable: $DST"

# raw downloads, about 17 GB (the DEM tiles in external/dem belong to groundwater-modelling and are left out)
rsync -a --info=progress2 $SRC/streamflow $SRC/jaldoot $SRC/mi6 $SRC/cgwb $SRC/core_stack $DST/raw/
rsync -a --info=progress2 $SRC/external/gdw $SRC/external/hydrorivers $SRC/external/glofas_v4_params \
      $SRC/external/pelletier_thickness $SRC/external/paddy_ssea $SRC/external/sugarcane_gedi $DST/raw/external/

# standard (assets) and CoRE (store) forms, about 2.6 GB; the per-basin trial graph is left out
rsync -a --info=progress2 --exclude mws_connectivity_basin_04 $OUT/assets $OUT/store $DST/
```

Afterwards the folder holds `raw/`, `assets/` and `store/`. rsync copies only what changed, so the same commands
bring the mount up to date after any rerun. For the team's own runs, set in `.env`:
`DATA_DIR=/mnt/act4d/core_stack_data/water_datasets` (the code only reads `DATA_DIR/raw`) and `OUT_DIR` to a
writable working folder, then copy `OUT_DIR/assets` and `OUT_DIR/store` to the mount as above.

What each raw folder holds: `streamflow/` CWC (India-WRIS), GRRR and Chuphal & Mishra; `jaldoot/`; `mi6/` (MI
Census, data.gov.in); `cgwb/` (resource-assessment PDFs and tables); `core_stack/` (CoRE village tables used to match
MI Census villages); `external/` GDW dams, HydroRIVERS, GloFAS parameters, Pelletier thickness, paddy and sugarcane
maps.

## 4. Keeping the dynamic datasets current

| Dataset | When | Command (from the repository) |
|---|---|---|
| CWC discharge (India-WRIS) | monthly; WRIS publishes with a lag of weeks | `fetch.py` (adds only new days) → `standardise.py` → `to_core.py` in `dynamic/cwc_discharge` |
| GRRR (Google flood reanalysis) | when Google releases a new version | `dynamic/grrr`, run with `.venv-grrr` |
| Jaldoot | after each campaign (May and October), once the portal is filled | `dynamic/jaldoot` |
| CGWB resources | after each new assessment year | `static/cgwb`, all five steps |

Each step prints what it wrote. A run is good when its counts are close to the last run's; a large drop usually
means the source changed its format or the proxy blocked a host. A cron line, for the monthly CWC update:

```
0 3 5 * * cd /path/to/useful-water-datasets && sh scripts/run_bg.sh cwc_$(date +\%Y\%m) '.venv/bin/python dynamic/cwc_discharge/fetch.py && .venv/bin/python dynamic/cwc_discharge/standardise.py && .venv/bin/python dynamic/cwc_discharge/to_core.py'
```

(`run_bg.sh` refuses a job name it has used before, so each month gets its own.)

## 5. The MWS drainage graph

`derived/mws_connectivity/build.py` says, for every MWS, which MWS it drains into. CoRE's own connectivity layer
breaks chains (658 stops inside the Krishna alone), and the dams, CWC and GRRR datasets all need to know what lies
upstream of a point, so this graph replaces it for those datasets.

**How it is built** (steps `outlets`, `walk`, `graph`; details in the script's docstring):

1. *Outlets.* Each MWS's outlet is the cell of CoRE's 30 m single-flow catchment raster with the largest value inside
   it.
2. *Walk.* From the outlet, step to the neighbouring cell that carries more water, until reaching a cell in another
   MWS with a larger outlet value: that MWS is downstream.
3. *Pits.* Where the raster stops accumulating (a pit), first CoRE's connectivity layer is tried, then
   **HydroRIVERS** (Lehner & Grill 2013, free for any use with attribution): the river reach passing the pit's outlet
   is followed downstream to the first MWS that is not upstream of the pit. This is repeated until no pit is linked,
   because a link can carry a large river into a small MWS whose own walk is a pit.
4. *Graph.* Drainage areas are accumulated down the graph and compared with the raster's.

**When to rebuild:** whenever CoRE changes the MWS layer or the catchment raster, or HydroRIVERS is updated. Then rerun
the datasets that use the graph:

```
.venv/bin/python derived/mws_connectivity/fetch_hydrorivers.py
sh scripts/run_bg.sh graph_YYYYMMDD '.venv/bin/python derived/mws_connectivity/build.py && .venv/bin/python derived/mws_connectivity/check_hydrorivers.py && .venv/bin/python static/dams_gdw/to_core.py && .venv/bin/python dynamic/cwc_discharge/to_core.py && .venv/bin/python dynamic/grrr/to_core.py'
```

(`--step graph` alone reruns only the last step, in minutes, when only the pit rules change.)

**Checks to read in the log** (values from the 24 December 2026 build):

- `ends`: MWS whose chain ends in a pit (2,587) or leaves the MWS cover (884; coasts, borders). These should not grow.
- `within 0.75-1.25`: the share of MWS over 1,000 km² whose graph drainage is within ±25% of the raster's (90.0%).
  It is lower than before the HydroRIVERS links (92.9%) because the raster itself stops at pits, so the graph now
  correctly exceeds it below them. Check per basin; a drop in a basin with no new links means something broke.
- `check_hydrorivers.py` compares both the graph and the raster with HydroRIVERS' upstream area at each MWS outlet.
  Over all MWS above 1,000 km², 77% (graph) and 79% (raster) are within ±25%; the graph is the one that carries the
  big rivers: at Farakka, HydroRIVERS 930,000 km² (Nepal included), graph 684,000, raster 89,000.
- The largest drainage per basin: Godavari about 302,000 km², Krishna 253,000, Ganga 684,000 to Farakka.

**Suggestions for CoRE's own layers** (also in groundwater-modelling `docs/core_stack_issues.md` §6a):

1. Recompute the catchment raster with depressions filled or breached, so that it accumulates through the Ganga
   plain; the pit rules then become a fallback.
2. Publish `mws_connectivity.parquet` (columns in the script's docstring: `downstream`, `upstream`, `end`,
   `drainage_km2_graph`, `source`) as CoRE's connectivity layer, or serve it through the API next to the current one.
3. Add the 19,400 MWS that are missing from `tehsil_subbasin_mws` (STATUS.md, open issue 2), so the store covers them.

**Drainage lines** (`derived/drainage_lines`, README there): CoRE's lines are repaired so that the lines leaving each
MWS reach the MWS the graph names (connectors at line ends, a raster walk where lines and graph disagree, rivers above
order 6 left as CoRE drew them), stream order is recomputed, and per-MWS stats are stored (alias `dline`). Built for
the Krishna (19,789 MWS; 16,321 outlets agree with the graph; no loops) and tested on a Ganga box with long pits (main stem
carried through within 1% of the graph's drainage). Rerun after the graph:

```
sh scripts/run_bg.sh dlines_YYYYMMDD '.venv/bin/python derived/drainage_lines/build.py --basin 04 --step lines --walk-max-order 6 && .venv/bin/python derived/drainage_lines/build.py --basin 04 --step store'
```

The stream-order and distance rasters are not delivered until flow directions come from SRTM 1″ (the catchment raster
alone leaves flats and pits); pan-India lines and stats run basin by basin (`build.py --basin all`; done 27 Dec, 226,890 MWS in the store).

## 6. Publishing

All sources are treated as open and publishable (DATASETS.md, with the citation for each). The CoRE team decides
which standard-form datasets to put on GEE; the CoRE-form store is derived from them and can be published as it is.
Rasters (COGs) upload as they are. The `earthengine` command uploads from a Cloud Storage bucket, not from local
files, and it does not take GeoParquet, so convert point and line assets to CSV with WKT geometry and copy both to the
bucket first:

```
ogr2ogr -f CSV gdw_dams.csv out/assets/dams_gdw/gdw_india.parquet -lco GEOMETRY=AS_WKT
gsutil cp gdw_dams.csv out/assets/paddy/paddy_india_2024.tif gs://<bucket>/water/
earthengine upload table --asset_id=projects/<project>/assets/water/gdw_dams gs://<bucket>/water/gdw_dams.csv
earthengine upload image --asset_id=projects/<project>/assets/water/paddy_2024 gs://<bucket>/water/paddy_india_2024.tif
```

(The Code Editor's Assets → New upload takes local files, for one-off uploads.)

Keep `store/manifest.json` with the store: it gives every column's source, unit and note.

## 7. Still open at handover

See STATUS.md, "Open issues". In short: the remaining pits outside the Ganga, the 19,400 MWS missing from the tehsil
table, the meaning of Pelletier's average-thickness layer, matching Chuphal & Mishra's reaches to MWS, the drainage
lines beyond the Krishna (and their rasters), and rerunning CGWB and MI Census from their raw files once those are copied.
