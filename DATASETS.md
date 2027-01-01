# Datasets

What each dataset is, where it comes from, how it is updated, and its two forms:

- **asset**: the standard form under `out/assets/<dataset>/`, ready for Earth Engine.
- **store**: the CoRE data structure under `out/store/`, as `<entity>/<table>`, alias `<alias>`.

All figures in the store are per micro-watershed (MWS), village or gauge, for all of India unless stated otherwise.
The numbers in brackets refer to the list in groundwater-modelling's `docs/core_stack_issues.md` §9.

**Publishing.** All the sources are treated as open and publishable (decision of 24 December 2026). The CoRE
team decides which raw and cleaned (asset) datasets to put on GEE. The CoRE-form datasets are derived from the raw
ones and can be published. Cite each source as listed.

| Folder | Dataset | Licence | Cadence |
|---|---|---|---|
| `derived/mws_connectivity` | MWS drainage graph from CoRE's single-flow catchment raster [1] | derived from CoRE layers; HydroRIVERS (free, attribution) for pit links | when CoRE's MWS or raster change |
| `static/dams_gdw` | Global Dam Watch v1.0 [3] | CC BY 4.0 | static (new GDW version) |
| `static/chuphal_mishra` | Reconstructed streamflow 1951–2021 [5] | CC BY 4.0 | static |
| `static/thickness_glofas` | Pelletier soil/regolith/sediment thickness; GloFAS v4 groundwater parameters [8] | NASA EOSDIS open data, cite; JRC open data (see its `copyright.txt`) | static |
| `static/paddy` | Paddy rice 30 m, 2015 and 2024 [9] | CC BY 4.0 (Zenodo record) | new map years |
| `static/sugarcane` | Sugarcane 10 m, 2019–2022 [9] | CC BY 4.0 (Zenodo record) | static |
| `static/mi6` | 6th Minor Irrigation Census 2017-18 [10] | data.gov.in: Government Open Data Licence – India | static (next census) |
| `static/cgwb` | CGWB Dynamic Ground Water Resources, 2022–2025 [11] | Government publication; treated as open | each new assessment (yearly) |
| `static/fao_gmia` | FAO AQUASTAT district irrigated area by water source, India, about 2001 [12] | FAO terms of use apply; the country page states no licence (to check before publishing); cite FAO AQUASTAT | static |
| `dynamic/cwc_discharge` | CWC daily discharge via India-WRIS [2] | Hydro-Meteorological Data Dissemination Policy 2018 (unclassified basins public); treated as open | monthly |
| `dynamic/grrr` | Google Runoff Reanalysis & Reforecast [4] | CC BY 4.0 | each model run (a few a year) |
| `dynamic/jaldoot` | Jaldoot well levels, May and October [6] | public portal; treated as open; personal fields removed | twice a year |

---

## derived/mws_connectivity: MWS drainage graph [1]

**Why.** CoRE's `mws_connectivity` layer breaks chains: in the Krishna, 658 chains end inside the basin. Its
largest accumulated drainage there is 3,900 km², against about 252,000 km² from the raster. It also disagrees with
the catchment raster's own downstream step for about 18% of MWS.

**Method.** This follows groundwater-modelling's methodology, Appendix A.
- **Outlet.** Each MWS's outlet is the cell of largest catchment value inside it.
- **Walk.** From the outlet, the flow path is followed cell by cell, across gaps between polygons, until it reaches
  another MWS whose own outlet carries more water. That MWS is the downstream one.
- **No loops.** Downstream always carries strictly more water, so the graph cannot loop. Every MWS has at most one
  downstream MWS.
- **Ends.** A path that finds nothing downstream ends as one of:
  - `pit`: a closed basin or a reservoir artefact;
  - `off_mws`: the sea or a border;
  - `no_raster`.

**Krishna check.**
- Graph drainage is within ±25% of the raster's for 94% of MWS over 1,000 km².
- CoRE's layer is within ±25% for 5%; a graph built from the drainage lines, for 7%.

**Asset.** `mws_connectivity.parquet` holds, per MWS:
- `downstream`, `upstream` (list), `end`, `n_upstream_all`;
- the outlet point;
- `area_km2`, `drainage_km2_raster`, `drainage_km2_graph`, `ratio`;
- CoRE's downstream and whether it agrees.

Also: `mws_links.parquet` (lines from outlet to downstream outlet), `mws_outlets.parquet`, `summary.txt` (per-basin
checks) and `meta.json` (the raster's units per km²).

**Store.** `mws/static`, alias `mwsnet`:
- `downstream_mws`, `upstream_mws` (JSON list), `end`, `n_upstream_all`;
- `outlet_lon`, `outlet_lat`;
- `drainage_km2_raster`, `drainage_km2_graph`.

**Used by.** Dams, CWC and GRRR placement (`common/graph.py`).

## static/dams_gdw: Global Dam Watch v1.0 [3]

**Source.** Lehner et al. 2024, *Scientific Data* 11:1069; figshare 25988293. It has 7,097 barriers in India, with
capacity, catchment, year, use and river-snapped coordinates. Dam coordinates are blank in v1.0.

**Asset.**
- `gdw_india.parquet`: the points.
- `gdw_india_placed.parquet`: each dam on its MWS, matched by catchment, with a flag.
- `mws_dams.parquet`: the measures below.

**Store.** `mws/static`, alias `gdw`:
- `dams_n`, `dams_cap_mcm`: dams in the MWS.
- `dams_up_n`, `dams_up_cap_mcm`: dams in the MWS and upstream.
- `share_above_dams`: share of the drainage area that passes a dam first.
- `largest_dam_up`.

Together these are the regulation flag that streamflow users need.

## static/chuphal_mishra: reconstructed streamflow 1951–2021 [5]

**Source.** Chuphal & Mishra 2023, *Scientific Data* 10:717. H08 runoff routed with mizuRoute at 9,579 reaches,
daily and monthly. Zenodo 15637826 v2.

**Use.** A long-record check on CWC (model output, not observations).

**Asset.** `reaches.parquet` (the 9,579 reaches as lines), `monthly.parquet`, `daily/year=<YYYY>.parquet`. Matching reaches to MWS (and to CWC gauges as a long-record check) is a later step.

## static/thickness_glofas: subsurface layers [8]

**Sources.**
- Pelletier et al. 2016, ORNL DAAC 1304: 1 km average soil and sediment thickness, upland regolith, soil and
  lowland sediment. Downloading needs an Earthdata token, or a manual download.
- GloFAS v4.0 calibrated LISFLOOD parameters (JRC, 3 arcmin): GwLoss, GwPercValue, LZTC, UZTC, LZthreshold.

**Asset.** India COGs.

**Store.** `mws/static`:
- alias `thick`: `average_m`, `regolith_m`, `soil_m`, `sediment_m`;
- alias `glofas`: `gwloss_mm_day`, `gwperc_mm_day`, `lztc_days`, `uztc_days`, `lzthreshold_mm`.

These are area-weighted means over supersampled cells. MWS smaller than a cell take the value at a point inside them.

**Notes.** Thickness helped as a well covariate in groundwater-modelling. GloFAS was tested as a prior and not
adopted.

## static/paddy: paddy rice [9]

**Source.** Zhao et al. 2026, ESSD 18:5583; Zenodo 21349862. 30 m maps for 2015 and 2024, with values 1, 2 and 3 for
single, double and triple rice.

**Asset.** India COGs.

**Store.** `mws/annual` (year = map year), alias `paddy`:
- `area_km2`, `share`, `multi_share`;
- `single_km2`, `double_km2`, `triple_km2`.

**Why.** Irrigated kharif paddy has about the same ET as rain-fed kharif crops, so ET alone misses that irrigation.

## static/sugarcane: sugarcane [9]

**Source.** Di Tommaso et al. 2024, ESSD 16:4931; Zenodo 10871164. India file of 21 tiles, 10 m, 2019–2022.

**Asset.** COG tiles.

**Store.** `mws/static`, alias `cane`: `area_km2`, `share`. Sugarcane is irrigated in every season.

## static/mi6: 6th Minor Irrigation Census 2017-18 [10]

**Sources.**
- Scheme files: one row per well or surface scheme, from mowr.nic.in, saved by hand into
  `DATA_DIR/raw/mi6/scheme_csv/`.
- Village schedules and the surface-water files of the states mowr.nic.in lacks, from data.gov.in. `fetch.py` uses
  your data.gov.in key from a key file. Resources the API has not enabled must be downloaded from the website.

**Asset.**
- `village_schemes/` (`schemes.py`): per village and scheme type, counts, horsepower, pump hours, potential created
  and used, and depth.
- `mi6_village_schedule.csv.gz`, `mi6_village_irrigation.csv.gz`, `mi6_village_qa.csv` (`villages.py`).

**Store** (`to_core.py`).
- `village/static`, alias `mi6`: census areas and irrigation potential used, by source, for CoRE villages matched by
  name within the district (score ≥ 85).
- `mws/static`, alias `mi6`: the same, summed to MWS by village–MWS overlap, with `share_area_matched`.

**Limit.** The census has names only, no LGD or census codes. Matching needs CoRE village names and village–MWS
overlaps per tehsil, in the layout of groundwater-modelling's `08_fetch_core_villages.py`. We hold these only for
the tehsils we fetched; the CoRE team can produce them for every tehsil from its own tables.

## static/cgwb: Dynamic Ground Water Resources [11]

**Sources.**
- State GWRA reports 2023–2025 (PDF), downloaded by hand as yearly zips from cgwb.gov.in. `fetch.py` unpacks and
  names them.
- Block polygons with attributes on the CoRE mount (`base_layers/SOGE/gwra_<year>.fgb`).

**Asset.**
- `cgwb_block_resources.csv`: every assessment-unit table parsed from the reports (pypdfium2 + pdfplumber), in
  hectare metres, with checks.
- `blocks_<year>.parquet`: the layer's attributes joined to the parsed tables.
- `mws_cgwb.parquet`.

**Store.** `mws/annual` (assessment year), alias `cgwb`. Each figure is mm over the block, area-weighted where an MWS
straddles blocks:
- `recharge_mm`, `rech_rain_mm`, `rech_other_mm`, `natural_discharge_mm`, `extractable_mm`;
- `extraction_irr_mm`, `extraction_dom_mm`, `extraction_ind_mm`, `extraction_dom_ind_mm` (domestic + industrial, as the block layer gives it), `extraction_total_mm`;
- `soge_pct`, `blocks`, `n_blocks`, `block_cover`.

**Notes.** This extends CoRE's `soge_vector`, which keeps only the stage and its class. Values come from the layer
where it has them, and from the reports where it does not; the 2025 layer has no irrigation extraction.

## dynamic/cwc_discharge: CWC river discharge [2]

**Source.** India-WRIS API (`River Water Discharge`, agency CWC). It covers the peninsular and some central basins;
India-WRIS serves none for the Ganga, Brahmaputra or Indus. Districts are taken from `config/cwc_stations.csv`, which
lists 1,641 stations with WRIS's own spellings.

**Updating.** Each district is fetched only from the day after its last saved row, so a monthly run keeps the record
current.

**Asset.**
- `cwc_gauges.parquet`: points.
- `cwc_daily.parquet`: gauge × day, m³/s.
- `cwc_gauges_placed.parquet`.
- `cwc_baseflow_daily.parquet`, `cwc_baseflow_years.parquet`.

**Store.**
- `gauge/static`, alias `cwc`: the gauge's MWS, catchment and placement flag, and the dams upstream (regulation).
- `gauge/annual`, alias `cwcbf`: per water year, from June:
  - coverage, `q_mm`, `bf_mm`, `bfi`;
  - `dry_bf_mm_day` (January–May), `postmonsoon_bf_mm`, `q7min_mm_day`.
- `gauge/daily`, alias `cwc`: `q_m3s`, `bf_lh` (Lyne–Hollick), `bf_eck` (Eckhardt).
- `mws/static`, alias `cwc`: `gauge_down` (the first gauge downstream), `gauge_down_catchment_km2`,
  `share_of_gauge_catchment`.

## dynamic/grrr: Google Runoff Reanalysis & Reforecast [4]

**Source.** Daily modelled flow at HydroBASINS level-12 outlets, from 1981. Anonymous Google Cloud Storage zarr.
`fetch.py` needs `.venv-grrr` (zarr ≥ 3, Python ≥ 3.11).

**Updating.** Only the days after the last one saved are fetched. A new model version is a new `--model`.

**Asset.**
- `grrr_outlets.parquet`.
- `grrr_seasons.parquet`, `grrr_years.parquet`, `grrr_climatology.parquet`.
- `grrr_outlets_placed.parquet`.

**Store.** Alias `grrr` in each table, for the MWS that holds an outlet:
- `mws/static`: outlet, flag, mean and dry-season flow, `q_mean_mm`, `dor_pct`, `regulated`;
- `mws/annual`: per water year;
- `mws/sub-annual`: per season.

**Limit.** GRRR does not model reservoirs, so `regulated` marks outlets where more than 30% of the catchment lies
above dams, or where storage exceeds 10% of mean annual flow.

## dynamic/jaldoot: Jaldoot well levels [6]

**Source.** The MoRD / MoPR public portal. Dug wells in every village are read each May and October, with
coordinates. Per-well tables exist from 2024.

**Personal data.** Witness names and phone numbers, well (owner) names, landmarks and photos are never kept.

**Updating.** New seasons are found automatically; blocks already saved are skipped.

**Asset.**
- `jaldoot_readings.parquet`: points with quality flags:
  - no or bad level;
  - whole metres;
  - shared office coordinate;
  - far from the block.
- `jaldoot_pairs.parquet`: May and October readings of the same well and year, with a `clean` flag.

**Store.** `mws/annual`, alias `jaldoot`:
- `dtw_pre_m`, `dtw_post_m` (medians over good readings);
- `rise_m` (median over clean pairs);
- counts, and `share_integer`.

Wells are placed by point in polygon.

---

## static/fao_gmia: district irrigated area by water source [12]

**Why.** To place canal water. CoRE's canal layer holds canal lines only: its command-area and discharge fields are
empty for all 236 Uttar Pradesh canals. The Minor Irrigation census marks a village as lying in a major or medium
command for only 4 to 6% of the Gomti and middle Ganga area, far too few. In the groundwater model, recharge from
canals placed along the canal lines could not replace rain recharge (1 January 2027). The surface-water share of each
district's irrigated area says where canal water is applied, and so where its seepage and return flow belong.

**Source.** FAO AQUASTAT, Global Map of Irrigation Areas v5, country page for India:
https://www.fao.org/aquastat/en/geospatial-information/global-maps-irrigated-areas/irrigation-by-country/country/IND
(one Excel file, `IND-gmia.xls`, in FAO's storage bucket; no login). FAO built it from the Agricultural Census
2000/01, the Input Survey 2001/02 and the Minor Irrigation Census; Bihar and Jharkhand from state figures of 1993-94.

**Asset.** `out/assets/fao_gmia/gmia_india_district.csv` (581 districts: area equipped for irrigation in total, with
groundwater and with surface water; area actually irrigated; the two shares) and `gmia_india_state.csv`.

**Store.** `mws/static`, alias `gmia`: `sw_share`, `gw_share`, `aei_ha_district`, `aai_ha_district`, `district`
(FAO's name) and `match`. These are district figures copied to every MWS of the district, not MWS measurements.

**Limits.**
- The reference year is about 2001 and the boundaries are of that time. A district formed later takes its parent's
  row (`match = child`; `config/fao_gmia_district_alias.csv`), which assumes the parent's shares hold in the part
  that was split off.
- "Surface water" includes tanks and lift from rivers, not canals alone.
- Area, not volume: it does not say how much water a canal delivers.
- FAO's sheet lists Goa twice in the state table and misspells some districts; names are kept as FAO gives them.

**Update.** Static. A newer source with canals as a separate class would replace it: see the candidates below.

## Candidates not yet fetched

| Dataset | What it would add | Status (1 January 2027) |
|---|---|---|
| ICRISAT District Level Database (https://data.icrisat.org/dld/), source-wise irrigated area | Net area irrigated by canals, tanks, tube wells and other wells, by district and year, 1966 to about 2017-20 | The site did not answer from the NFS machine or the cloud (connection closed, timeout). Dataverse record: https://doi.org/10.21421/D2/XFB1BZ |
| India-WRIS command boundaries | Polygons of major and medium project commands | Listed among the WRIS layers; download route not yet checked |
| India Data Portal, "Sources of Irrigation" | District irrigated area by source (canals, wells, other) for selected years | Seen in a search result only; host not approved |
