# seattlecommutemap.com

A map for figuring out where to live in Seattle if you work at a given address. It shows drive times by hour of day (real traffic), transit and bike times, how full street parking gets, and what rent and homes cost, block by block. Live at [seattlecommutemap.com](https://seattlecommutemap.com); the original Leaflet version is still up at [/classic/](https://seattlecommutemap.com/classic/).

I'm a GIS specialist living in Seattle and built this on my own time while looking at the housing market. It's a personal project.

## How it's put together

- `app.html` is the whole front end: MapLibre GL, vanilla JS, no build step.
- `build_app.py` assembles `app.html` and the data into `output/app/`. That's what gets published to the `gh-pages` branch.
- `build_*.py` are the data pipelines:
  - drive-time rings from TomTom traffic (`build_traffic_isochrones.py`)
  - transit from King County Metro and Sound Transit GTFS (`build_transit.py`)
  - parking pressure from Mapillary street photos (`build_legal_spaces.py`, `detect_parking_city.py`, `build_parking_surface.py`)
  - prices from King County Assessor sales (`build_price_per_sqft.py`, `build_bedrooms.py`)
  - Census ACS (`build_region_bg.py`)
  - bike routes and places from OpenStreetMap (`build_bike_routes.py`, `build_poi.py`)
- `tools/preview.sh` serves a local copy with your `app.html`. `tools/smoke.py` loads it at desktop and phone sizes.

API keys (TomTom, Mapillary, OpenRouteService, Census) live in git-ignored dot files (`.tomtom_key` etc.) and raw downloads go in `data/` (also ignored), so a full rebuild needs your own keys. Front-end changes don't: `tools/regen.py` swaps a new `app.html` into the already-built page. Pushing `app.html` to `main` publishes it through a GitHub Action.

## Caveats

- Transit times are estimated from schedules, not measured.
- Census rents (2020–2024) lag current asking rents.
- Parking pressure depends on when the street photos were taken, and some blocks have only a few.

## Data

SDOT (blockfaces, parking study 2014–19, RPZs), U.S. Census ACS 2020–2024 and TIGER, King County Assessor, Zillow Research, TomTom, Mapillary (CC BY-SA), OpenStreetMap contributors (ODbL), OpenFreeMap, Valhalla, OpenRouteService, King County Metro and Sound Transit GTFS.

Bugs and ideas: [open an issue](https://github.com/bpontecorvo/seattle-commute-map/issues).
