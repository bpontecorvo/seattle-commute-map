"""
Build data/legal_spaces.geojson: legal on-street parking spaces on every Seattle blockface
(one side of one block), with the parking rule, from SDOT's Blockface layer.

Note: SDOT counts on residential streets appear to be estimated from curb length
(about one space per 20-25 ft) and may not subtract every driveway.

Source: City of Seattle SDOT Blockface (open data, no key needed)
"""
import json
from pathlib import Path

import requests
from shapely.geometry import mapping, shape

DATA = Path(__file__).parent / "data"
OUT = DATA / "legal_spaces.geojson"
URL = "https://services.arcgis.com/ZOyb2t4B0UYuYNYH/arcgis/rest/services/Blockface/FeatureServer/1/query"
FIELDS = ["ELMNTKEY", "UNITDESC", "SIDE", "PARKING_CATEGORY", "PARKING_SPACES", "UNRESTRICTED", "PAID_SPACES",
          "RPZ_SPACES", "TL_SPACES", "CARPOOL_SPACES", "BLOCKFACE_LENGTH", "PARKING_TIME_LIMIT", "RPZ_ZONE"]


def main():
    feats, offset = [], 0
    while True:
        r = requests.get(URL, timeout=180, params={
            "where": "1=1", "outFields": ",".join(FIELDS), "outSR": 4326, "f": "geojson",
            "resultOffset": offset, "resultRecordCount": 2000, "orderByFields": "OBJECTID"})
        r.raise_for_status()
        batch = r.json()["features"]
        feats += batch
        if len(batch) < 2000:
            break
        offset += 2000
    out = []
    for f in feats:
        if not f.get("geometry"):
            continue
        g = shape(f["geometry"]).simplify(0.00002)       # ~2 m; keeps the file small
        geom = json.loads(json.dumps(mapping(g)), parse_float=lambda x: round(float(x), 6))
        props = {k: f["properties"].get(k) for k in FIELDS}
        out.append({"type": "Feature", "geometry": geom, "properties": props})
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": out}, separators=(",", ":")))
    total = sum(f["properties"]["PARKING_SPACES"] or 0 for f in out)
    print(f"{len(out):,} blockfaces, {total:,} legal on-street spaces; wrote {OUT.name} "
          f"({OUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
