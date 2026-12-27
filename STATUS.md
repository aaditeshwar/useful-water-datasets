# Status of the first full run (24 December 2026)

Every dataset below was run on the NFS machine, for all of India, from the data already downloaded for
groundwater-modelling (`DATA_DIR` pointed there). The fetch scripts' `--sample` modes have not been run yet.

| Dataset | Written | Checks |
|---|---|---|
| MWS graph (`derived/mws_connectivity`) | 259,461 MWS routed. Links: 255,452 by the raster walk, 483 along HydroRIVERS at pits, 55 from CoRE's layer at pits. Ends: 2,587 pits, 884 off the MWS cover | No loops. 90.0% of the 27,108 MWS over 1,000 km² are within ±25% of the raster drainage (the raster stops at pits, so the graph now exceeds it below them). Against HydroRIVERS' upstream areas: graph 77%, raster 79% within ±25%. Godavari, Krishna and Ganga are whole (about 302,000, 253,000 and 684,000 km², the Ganga to Farakka; HydroRIVERS 930,000 km² there, Nepal included). Agrees with CoRE's layer on 84.6% of links |
| Drainage lines (`derived/drainage_lines`) | Pan-India (27 Dec): 226,890 MWS in the `dline` store from 24 basins, 185,740 (82%) with lines reaching the graph's next MWS, 35,902 disagreeing; 19,400 MWS without a basin code not run. Krishna: 19,789 MWS in the `dline` store; outlets reaching the graph's next MWS 15,818 + 503 through an outlet; 3,181 kept as CoRE drew them; no loops. Ganga test box: 6,119 MWS, agreement 3,966 → 4,375, no loops | 19 unit tests; Ganga main stem within 1% of the graph's drainage; orders only valid on whole basins; rasters not delivered (wait for SRTM flow directions) |
| Dams (GDW) | 7,097 dams placed: 6,064 ok, 441 check, 592 poor. 6,205 MWS with a dam, 39,525 with one upstream | Placed by catchment area on the routing chain |
| CWC discharge | 90 gauges (2015–2024), 198,853 gauge-days. Baseflow for 84 gauges: 754 gauge-years, 442 with ≥ 80% coverage. 23,750 MWS with a gauge downstream | Placement: 89 ok, 1 by river cell |
| GRRR | 50,342 outlets with flow; 25,280 placed (22,489 ok); 9,510 flagged regulated; 18,156 MWS with flow (static, annual, seasonal) | 25,062 outlets have no MWS within 5 km; most of them are probably in neighbouring countries in the download box |
| Jaldoot | 33,377 MWS-years in 15,762 MWS; 16,145 with a clean pre/post rise | Readings were quality-flagged and pairs cleaned before placement |
| Thickness, GloFAS | All 260,149 MWS | Regolith and soil thickness exist only for upland MWS (about 180,000). **Check**: the average-thickness median is 1.45 m against a sediment median of 43 m; confirm what Pelletier's average layer means |
| Paddy | 2015: 220,691 km² in 170,777 MWS. 2024: 313,370 km² in 150,865 MWS | |
| Sugarcane | 217,715 km² in 222,230 MWS | |
| Chuphal & Mishra | 9,579 reaches, monthly flow (852 months), daily flow 1951–2021 (one file a year) | The time units do not decode as written, so dates are rebuilt from 1951. Reach id = position + 1, checked against `seg_id`. Not yet matched to MWS |
| MI Census | 12,096 CoRE villages, 5,321 MWS (tehsils with CoRE village tables only). Rebuilt from the raw MI Census files on 24 December: same counts | Matched by name per tehsil (score ≥ 85) |
| CGWB | 2022–2025 per MWS, rebuilt from the raw assessment PDFs on 24 December (18,995 assessment units parsed; 98.8% agree with the block layer). Blocks matched to the parsed reports where the state has one: 2023 89%, 2024 84%, 2025 89% | 2022 comes from the block layer alone; the 2025 layer has no irrigation values, so 2025 relies on the reports. Median irrigation extraction is 33–46 mm |

Output sizes: `out/assets` about 2.2 GB (most of it Chuphal & Mishra daily and the paddy COGs); `out/store` 414 MB.

## Open issues

1. **Pits in the raster (Ganga fixed).** CoRE's single-flow raster stops accumulating at the big confluences on the
   Ganga plain (groundwater-modelling `docs/core_stack_issues.md` §6a). Pits on rivers above 100 km² are now linked
   along HydroRIVERS (483 of 707 linked, in repeated rounds), which carries the Ganga to Farakka. 2,587 MWS still end
   in a pit, mostly small; basins 01 (Indus), 20 and 2B agree least with HydroRIVERS (47-62%). The lasting fix is for
   CoRE to recompute the raster with depressions filled (HANDOVER.md §5). A DEM-bridge rule was tried earlier and is
   off by default (`--dem-bridge`).
2. **19,400–20,000 MWS are not in the basin tehsil table** (19,400 of the routed MWS, 19,999 of all 260,149) (`tehsil_subbasin_mws`), so the store leaves them out; the
   assets include them. Which MWS these are is not yet known.
3. ~~CGWB and MI Census raw files only on the laptop~~: copied to the NFS machine and both datasets rebuilt from
   them (24 December), with the same results. `to_core` used tables parsed earlier, from
   groundwater-modelling `data/processed`. To rerun from the PDFs and CSVs, copy `data/raw/cgwb` and `data/raw/mi6`
   from the laptop.
4. **Licences:** all sources are treated as open and publishable (DATASETS.md).

## Fetch `--sample` tests (through the NFS machine's proxy)

All work:
- GDW (figshare), Chuphal & Mishra, paddy and sugarcane (Zenodo, licences read from the records), GloFAS (JRC).
- CWC (India-WRIS): 124 rows for Shivamogga in December 2024. The sample asks for a past month, because WRIS
  publishes with a lag.
- Jaldoot: 83 wells for one block of post-monsoon 2026.
- GRRR: 20 outlets × 31 days. `gcsfs`'s bucket lookup goes over gRPC, which the proxy does not pass, so the script
  falls back to reading the same zarr over HTTPS. A gcsfs telemetry warning after `done` is harmless.

Pelletier: works with an Earthdata token (HANDOVER.md §2) from ORNL DAAC's bundle address; the old `comp/` path
answers 404.
