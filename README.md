# Seattle commute and housing maps

Maps of bike and drive commute times from 333 Dexter Ave N, Seattle, overlaid with Census block-group data, Zillow ZIP data, Seattle residential parking zones, and how full street parking typically is on each block.

## Setup

1. Create a Python environment and install the packages:
   ```
   python3 -m venv .venv
   ./.venv/bin/pip install requests folium geopandas pyogrio pyproj branca shapely
   ```
2. Get free keys:
   - OpenRouteService (isochrones): https://openrouteservice.org/dev/#/signup
   - US Census (demographics): https://api.census.gov/data/key_signup.html
3. Save each key in a file in this folder (keep these files private, they are git-ignored):
   - `.ors_key`: the OpenRouteService key on one line
   - `.census_key`: the Census key on one line

## Build the maps

Run in this order (the data files are downloaded or built by these scripts):

1. `python isochrones.py`: bike and drive travel-time bands, 20 to 90 minutes
2. `python build_zip_summary.py`: Zillow ZIP values within 25 km (needs `data/zillow_zhvi_zip.csv` and `data/zillow_zori_zip.csv` from zillow.com/research/data)
3. `python build_region_bg.py`: block-group boundaries and Census data (needs the ACS downloads described in that file)
4. `python build_parking_occupancy.py`: how full street parking is on each block side, from SDOT's Annual Parking Study (no key needed)
5. Street parking from street photos (needs a free Mapillary token in `.mapillary_key`, git-ignored):
   - `python build_legal_spaces.py`: legal on-street spaces on every Seattle block side (SDOT Blockface), Mapillary street-level images and object detections (CC BY-SA)
   - `python detect_parking_city.py`: counts parked cars in Mapillary photos of each block, compares them with legal spaces, and writes each block's cars seen per legal space. Takes about 30 minutes the first time; reruns use the cache in `data/`.
   - `python build_parking_surface.py`: turns those per-block values into the smooth parking-pressure surface on the map (`output/parking_surface.png`): distance-weighted average over about 250 m, faded where few blocks were photographed, blank more than 300 m from any photo
   - Optional, Ballard only: `fix_photo_times.py`, `detect_parking.py`, `pilot_select.py`, `mapillary_coverage.py` (photo coverage; no longer shown on the map)
6. `python plot_combined_map.py`: the combined map, saved to `output/combined_map.html`

Data sources: U.S. Census Bureau (ACS 5-year 2020–2024, TIGER 2024), Zillow Research (ZHVI, ZORI), City of Seattle SDOT (Restricted Parking Zones, Annual Parking Study 2014–2019, Blockface), OpenRouteService with OpenStreetMap roads.
