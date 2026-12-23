# Drainage lines (planned)

CoRE's drainage-line layer has gaps between MWS polygons and zig-zags along rivers that form MWS boundaries (see
groundwater-modelling `docs/core_stack_issues.md` §7). The plan is to trace lines from the single-flow raster along
the same walks that build the MWS graph (derived/mws_connectivity), so lines and graph agree by construction:
one line per MWS from its outlet to its downstream MWS's outlet, along the raster path, with stream order from the
graph (Strahler over MWS) and the raster drainage area along it.
