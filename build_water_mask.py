"""
Build data/water_mask.geojson: large water bodies (Puget Sound, Lake Washington, Lake Union, etc.)
for King, Snohomish, Pierce, and Kitsap counties, from Census TIGER 2024 AREAWATER.
Used to clip commute rings so they don't extend over water.
"""
from pathlib import Path
import geopandas as gpd
import pandas as pd

DATA = Path(__file__).parent / "data"
MIN_AREA_M2 = 50_000   # skip ponds and small streams

parts = [gpd.read_file(f"zip://{z}") for z in sorted((DATA / "water").glob("tl_2024_*_areawater.zip"))]
water = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=parts[0].crs)
water = water[water["AWATER"] >= MIN_AREA_M2].to_crs(32610)          # UTM 10N, meters
mask = water.geometry.buffer(0).union_all().simplify(10)
gpd.GeoSeries([mask], crs=32610).to_crs(4326).to_file(DATA / "water_mask.geojson", driver="GeoJSON")
print(f"water mask from {len(water)} water bodies, {mask.area / 1e6:,.0f} km2")
