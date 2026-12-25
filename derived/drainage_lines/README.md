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
python -m pytest -q tests/test_drainage_lines.py                                                # 17 tests
```

Outputs in `OUT_DIR/assets/drainage_lines/<tag>/` (tag = `basin_<code>`, bbox or `india`): `lines.parquet`,
`repairs.csv`, `superseded.parquet`, `summary.txt`; the store under `out/store/mws/static` (alias `dline`).

## Results (25 December 2026)

- **Krishna (basin 04):** 19,816 MWS in the store. Outlets whose lines reach the graph's next MWS: 15,917 directly,
  505 through an outlet the graph routes into it; 3,183 still disagree (mostly large rivers left to CoRE's lines,
  and walks that pass the next outlet without meeting its lines); 155 whose graph target has no outlet on a line;
  56 without an outlet on a line. 23 MWS have drainage density above 20 km/km² (tiny MWS or duplicated lines: check).
- **Ganga test box** (83.5–88.5 °E, 25.0–26.5 °N; 6,119 MWS, 313,956 lines; long pits): outlets agreeing with the
  graph rise from 3,966 to 4,380 (76.9% of the 5,696 with a downstream MWS); by polygon, the lines enter the graph's
  next MWS for 92.1%; the largest drainage on the lines is within 1% of the graph's (688,142 against 682,773 km²),
  so the main stem carries through the bridged pits. Orders on the big rivers come out lower than CoRE's (the box
  cuts off upstream tributaries; judge orders only on whole basins); 22 lines sit in loops (order 0).

## Limits

- Where the raster walk passes the graph's next outlet without meeting its lines, the lines are kept and counted.
- Orders are only right on whole basins (a box or basin cut misses upstream tributaries).
- Rasters wait for SRTM flow directions (B6).
