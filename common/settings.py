"""Machine-specific settings, read from .env at the repository root (see .env.example).

Every value is a path (or a worker count); keys are never stored here, only the paths of the files that hold them.
A variable already set in the shell wins over .env, and each script's own command-line flag wins over both.
"""
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _load_env(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env(REPO / ".env")


def path(name, default):
    """Path from the environment, relative paths taken from the repository folder."""
    v = os.environ.get(name) or default
    p = Path(os.path.expanduser(str(v)))
    return p if p.is_absolute() else (REPO / p).resolve()


DATA_DIR = path("DATA_DIR", "data")
RAW = DATA_DIR / "raw"
OUT_DIR = path("OUT_DIR", "out")
ASSETS = OUT_DIR / "assets"
STORE = OUT_DIR / "store"
SAMPLE = OUT_DIR / "sample"          # what a fetch script's --sample run writes (never mixed with real downloads)
CORE_ROOT = path("CORE_ROOT", "/mnt/act4d/core_stack_data")
DATA_GOV_KEY_FILE = path("DATA_GOV_KEY_FILE", "data.gov.in.txt")
CORE_API_KEY_FILE = path("CORE_API_KEY_FILE", "core-stack-key.txt")
WORKERS = int(os.environ.get("WORKERS", "4"))

# CoRE base layers used across datasets (relative to CORE_ROOT)
MWS_FGB = "base_layers/Microwatershed_v2_with_details.fgb"
BASINS_GPKG = "base_layers/basins/pan_india_basins.gpkg"
CATCHMENT_RASTER_DIR = ("original/pan_india/drainage_layers/"
                        "catchment_area_single_flow_maps_raster_catchment_area_singleflow")
CORE_CONNECTIVITY = "original/pan_india/hydrological_boundaries/mws_connectivity_vector.geojson"


def raw_dir(dataset, sample=False):
    """Folder for a dataset's raw downloads; a --sample run gets its own folder so tests never touch real data."""
    d = (SAMPLE / "raw" / dataset) if sample else (RAW / dataset)
    return d


def asset_dir(dataset):
    d = ASSETS / dataset
    d.mkdir(parents=True, exist_ok=True)
    return d
