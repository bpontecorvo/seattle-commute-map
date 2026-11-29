"""
data/assessor/parcel_points.csv: MAJOR, MINOR, LAT, LON for every King County parcel
(King County GIS, Parcels for King County with Address, public feature service). No key needed.
"""
import csv
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

URL = ("https://services.arcgis.com/Ej0PsM5Aw677QF1W/arcgis/rest/services/"
       "PARCEL_ADDRESS_PUB_AREA_3069/FeatureServer/0/query")
OUT = Path(__file__).parent / "data" / "assessor"
CACHE = OUT / "parcel_pages"
PAGE = 1000


def page(offset):
    path = CACHE / f"{offset:07d}.json"
    if path.exists():
        return json.loads(path.read_text())
    params = {"where": "1=1", "outFields": "MAJOR,MINOR,LAT,LON", "returnGeometry": "false",
              "orderByFields": "OBJECTID", "resultOffset": offset, "resultRecordCount": PAGE, "f": "json"}
    for attempt in range(5):
        try:
            r = requests.get(URL, params=params, timeout=120)
            d = r.json()
            if "features" in d:
                rows = [[f["attributes"][k] for k in ("MAJOR", "MINOR", "LAT", "LON")] for f in d["features"]]
                path.write_text(json.dumps(rows))
                return rows
        except Exception:
            pass
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"page {offset} failed")


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    n = requests.get(URL, params={"where": "1=1", "returnCountOnly": "true", "f": "json"}, timeout=60).json()["count"]
    offsets = list(range(0, n, PAGE))
    rows = []
    with ThreadPoolExecutor(4) as ex:
        for i, r in enumerate(ex.map(page, offsets)):
            rows += r
            if i % 100 == 0:
                print(f"{i}/{len(offsets)} pages", flush=True)
    with open(OUT / "parcel_points.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["MAJOR", "MINOR", "LAT", "LON"])
        w.writerows(rows)
    print(f"wrote {len(rows):,} parcels")


if __name__ == "__main__":
    main()
