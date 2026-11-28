"""
Pull ACS 5-year (2024) block-group estimates AND margins of error for King, Snohomish, Pierce, and Kitsap counties.
Writes data/acs_bg_region.json (header + rows). Needs the Census key in .census_key.
Columns: E = estimate, M = margin of error (90% confidence).
"""
import json
from pathlib import Path
import requests

ROOT = Path(__file__).parent
KEY = (ROOT / ".census_key").read_text().strip()
VARS = ["NAME", "B19013_001E", "B19013_001M", "B25003_001E", "B25003_001M", "B25003_003E", "B25003_003M",
        "B25077_001E", "B25077_001M", "B25064_001E", "B25064_001M"]
COUNTIES = ["033", "061", "053", "035"]  # King, Snohomish, Pierce, Kitsap

header, rows = None, []
for c in COUNTIES:
    r = requests.get("https://api.census.gov/data/2024/acs/acs5",
                     params={"get": ",".join(VARS), "for": "block group:*",
                             "in": f"state:53 county:{c} tract:*", "key": KEY}, timeout=120)
    r.raise_for_status()
    data = r.json()
    header = header or data[0]
    rows += data[1:]
(ROOT / "data" / "acs_bg_region.json").write_text(json.dumps([header] + rows))
print(f"wrote {len(rows)} block groups with margins of error")
