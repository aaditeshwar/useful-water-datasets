# Drainage lines repaired to agree with the MWS graph

**What it is.** CoRE's drainage lines (`base_layers/drainage_lines_pan_india.gpkg`, layer `drainage_density`, 17.1 M
lines, Strahler order from GRASS `r.stream.extract`) repaired so that the lines leaving each MWS reach the MWS that
the drainage graph (`derived/mws_connectivity`) says it drains into, with stream order recomputed on the repaired
tree, and a per-MWS summary (alias `dline` in `mws/static`).

**Why.** CoRE's lines are a clean directed tree, but they fall in gaps between MWS polygons, zig-zag along rivers that
form MWS boundaries, and stop where the catchment raster stops (the pits on the Ganga plain). So they cannot be read
as MWS connectivity, and their order does not grow through those confluences. The graph has none of these problems;
the repair makes the lines agree with it by construction, so the lines, the graph and every dataset placed on the
graph (dams, CWC gauges, GRRR) tell the same story.

## Method (`build.py`; details in its docstring)

Step `lines`:

1. **Split at outlets.** Each MWS outlet (the cell of largest catchment in the MWS, from `mws_connectivity`) is snapped
   to a line within 2.5 cells and the line is cut there. Among nearby lines the one of higher Strahler order wins, and
   then the one whose catchment matches the outlet's (near confluences the nearest line is often the other river).
2. **Assign.** A line belongs to the MWS whose outlet it reaches first going downstream; lines that reach none go to
   the polygon holding their midpoint. This settles gaps and boundary zig-zags whatever the polygons do.
3. **Repair where the lines end.** From each outlet the lines are followed to the next outlet. Where they end (a pit,
   the coast) and the graph names a downstream MWS, a connector line joins the end to that MWS's outlet (one per end
   node; `repair` = the graph link's source).
4. **Repair where lines and graph disagree** (graph walk, agreed 24 December). From the outlet, the catchment raster
   is walked as the graph did (the neighbour carrying most water within 3 cells, across a pit to the nearest cell
   carrying more within 30) until it meets a line of the graph's downstream MWS (walking on through MWS without
   lines, up to 5 hops). It joins only a line at least as large as the one that left the outlet (CoRE order), so a
   tributary never takes the main river. The walk becomes a line (`repair = graph_walk`); the old way out is taken
   out of the network (`superseded.parquet`) down to the next outlet. Rivers above order 6 keep CoRE's lines
   (`--walk-max-order 6`): there the raster walk and the lines disagree by design (the graph follows the raster).
5. **Order.** Strahler and Shreve on the repaired tree (CoRE's kept as `order_core`); drainage area at each line's
   lower end from the raster, plus graph drainage carried in by connectors.

Step `store`: per MWS, total line length (km), drainage density (km/km²), highest Strahler order, order at the outlet,
main-stem length (km), length rerouted by the repair and CoRE length superseded (km), and whether the MWS's lines
reach the graph's next MWS (`outlet_outcome`: agree, agree_via_outlet, disagree, both end, ...). Outlet and main stem
are found by topology (the line leaving the MWS; main stem upstream by Strahler, then Shreve, then length).

Step `rasters` (stream order and flow-path distance to the line, on CoRE's grid) exists but **is not delivered**:
flow directions recovered from the catchment raster leave flats and pits unresolved, so the rasters wait for real
flow directions from SRTM 1″ with the repaired lines burned in (plan B6).

## Run

```
.venv/bin/python derived/drainage_lines/build.py --basin 04 --step lines --walk-max-order 6   # Krishna, ~9 min
.venv/bin/python derived/drainage_lines/build.py --basin 04 --step store
.venv/bin/python derived/drainage_lines/build.py --bbox 83.5,25.0,88.5,26.5 --step lines        # Ganga test box
python -m pytest -q tests/test_drainage_lines.py                                                # 19 tests
```

Outputs in `OUT_DIR/assets/drainage_lines/<tag>/` (tag = `basin_<code>`, bbox or `india`): `lines.parquet`,
`repairs.csv`, `superseded.parquet`, `summary.txt`; the store under `out/store/mws/static` (alias `dline`).

## Results (25 December 2026)

- **Pan-India (27 Dec 2026; `--basin all`, 24 basins, 100 minutes on one core, none failed):** 226,890 MWS in the
  `dline` store (4,943 tehsil files), of the 240,061 MWS that carry a basin code; the other 13,171 own no line.
  Outlets whose lines reach the graph's next MWS: 180,836 directly and 4,904 through another outlet the graph routes
  into it (82% of the stored MWS); 35,902 disagree with the graph; 2,885 where lines and graph both end; 1,573 whose
  target has no outlet on a line; 647 without an outlet. The Ganga (2A: 65,611 MWS) took 23 minutes and 12 GB.
  Not covered: the 19,400 routed MWS without a basin code (STATUS, issue 2). The store is written once for all
  basins, because a write replaces the dataset's columns in a whole tehsil file and tehsils are shared by basins.
- **Krishna (basin 04):** 19,789 MWS in the store. Outlets whose lines reach the graph's next MWS: 15,818 directly,
  503 through an outlet the graph routes into it; 3,181 still disagree (mostly large rivers left to CoRE's lines,
  and walks that pass the next outlet without meeting its lines); 164 whose graph target has no outlet on a line;
  83 where lines and graph both end; 7 that join their river just below the target's outlet; 33 without an outlet
  on a line. The graph walk rerouted 4,210 outlets and refused 47 that would have closed a ring. No lines in loops
  (203 in 9 rings before the ring guard). By polygon, the lines enter the graph's next MWS for 90.4%. 25 MWS have
  drainage density above 20 km/km² (tiny MWS or duplicated lines: check).
- **Ganga test box** (83.5–88.5 °E, 25.0–26.5 °N; 6,119 MWS, 313,956 lines; long pits): outlets agreeing with the
  graph rise from 3,966 to 4,380 (76.9% of the 5,696 with a downstream MWS); by polygon, the lines enter the graph's
  next MWS for 92.1%; the largest drainage on the lines is within 1% of the graph's (688,142 against 682,773 km²),
  so the main stem carries through the bridged pits. Orders on the big rivers come out lower than CoRE's (the box
  cuts off upstream tributaries; judge orders only on whole basins). After the ring guard: 4,375 agree, 1 joins just
  below, 4 walks refused, no loops (22 lines in one ring before, closed by a connector from the box edge back up).

## Limits

- **Ring guard** (25 December): no connector is added back up to an outlet whose own lines already flow past the end
  ("joins just below the target's outlet"), and the graph walk never joins a line that flows back to the MWS's own
  outlet; both would close a ring (order 0 on every line in it).
- Where the raster walk passes the graph's next outlet without meeting its lines, the lines are kept and counted.
- Orders are only right on whole basins (a box or basin cut misses upstream tributaries).
- Rasters wait for SRTM flow directions (B6).
