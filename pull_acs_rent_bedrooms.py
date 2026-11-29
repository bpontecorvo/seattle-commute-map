"""
ACS 5-year (2024) census tracts (not published for block groups): median gross rent by number of bedrooms (B25031) and renter homes by
number of bedrooms (B25042), for King, Snohomish, Pierce and Kitsap. -> data/acs_tract_rent_bedrooms.json
"""
import json
from pathlib import Path

import requests

ROOT = Path(__file__).parent
KEY = (ROOT / ".census_key").read_text().strip()
COUNTIES = ["033", "061", "053", "035"]
RENT = [f"B25031_00{i}E" for i in range(2, 8)] + [f"B25031_00{i}M" for i in range(2, 8)]   # studio, 1, 2, 3, 4, 5+
UNITS = [f"B25042_0{i}E" for i in range(10, 16)]                                          # renter homes, same sizes

rows = None
for c in COUNTIES:
    r = requests.get("https://api.census.gov/data/2024/acs/acs5",
                     params={"get": ",".join(["NAME"] + RENT + UNITS), "for": "tract:*",
                             "in": f"state:53 county:{c}", "key": KEY}, timeout=120)
    r.raise_for_status()
    d = r.json()
    rows = d if rows is None else rows + d[1:]
    print(c, len(d) - 1)
(ROOT / "data" / "acs_tract_rent_bedrooms.json").write_text(json.dumps(rows))
