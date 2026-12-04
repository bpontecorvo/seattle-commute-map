"""
Places to toggle on the map (the 'Places' chips), from OpenStreetMap (© OpenStreetMap contributors, ODbL).

    data/poi/osm_raw.json  Overpass `out center tags` for the categories below (see QUERY; kept, the server is often busy)

Categories (c):  grocery, coffee, gym, park, transit (light rail + ferry), brewery, nightlife, date.
'date' = viewpoints, theaters, cinemas, museums, galleries, ice cream, wine and cocktail bars.
r = 1 for well-known places (a Wikidata/Wikipedia link, a big grocery chain, every station and ferry terminal), else 2;
the page shows r=1 places from further out.

poi() -> GeoJSON FeatureCollection of points {c, r, n: name}.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent
RAW = ROOT / "data" / "poi" / "osm_raw.json"
BIG_GROCERY = re.compile(r"trader joe|pcc|whole foods|qfc|safeway|fred meyer|uwajimaya|h mart|metropolitan market|"
                         r"town & country|central market|costco|winco|grocery outlet|haggen|madison market", re.I)
DATEY = re.compile(r"wine|cocktail|speakeasy|lounge|vino|cellar", re.I)


def category(t):
    a, s, l, to = t.get("amenity"), t.get("shop"), t.get("leisure"), t.get("tourism")
    if t.get("station") == "light_rail" or t.get("light_rail") == "yes" or a == "ferry_terminal":
        return "transit"
    if s == "supermarket":
        return "grocery"
    if a == "cafe":
        return "coffee"
    if l == "fitness_centre" or t.get("sport") == "climbing":
        return "gym"
    if l == "park" or t.get("natural") == "beach":
        return "park"
    if t.get("craft") == "brewery" or t.get("microbrewery") == "yes" or a == "biergarten":
        return "brewery"
    if a in ("bar", "pub", "nightclub"):
        return "date" if a == "bar" and (DATEY.search(t.get("name", "")) or t.get("cocktails") == "yes") else "nightlife"
    if to in ("viewpoint", "museum", "gallery") or a in ("theatre", "cinema", "ice_cream", "restaurant") or s == "ice_cream":
        return "date"
    return None


def poi():
    d = json.loads(RAW.read_text())
    feats, seen = [], set()
    for e in d["elements"]:
        t = e.get("tags", {})
        name = t.get("name")
        lat, lon = (e["lat"], e["lon"]) if "lat" in e else (e.get("center", {}).get("lat"), e.get("center", {}).get("lon"))
        c = category(t)
        if not name or lat is None or c is None or t.get("disused") or t.get("access") == "private":
            continue
        key = (c, name.lower(), round(lat, 3), round(lon, 3))         # a station mapped as node + area, etc.
        if key in seen:
            continue
        seen.add(key)
        r = 1 if (t.get("wikidata") or t.get("wikipedia") or c == "transit"
                  or (c == "grocery" and BIG_GROCERY.search(name))) else 2
        feats.append({"type": "Feature", "properties": {"c": c, "r": r, "n": name},
                      "geometry": {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]}})
    feats.sort(key=lambda f: f["properties"]["r"])
    by = {}
    for f in feats:
        by[f["properties"]["c"]] = by.get(f["properties"]["c"], 0) + 1
    print("places:", ", ".join(f"{k} {v}" for k, v in sorted(by.items())))
    return {"type": "FeatureCollection", "features": feats}


if __name__ == "__main__":
    fc = poi()
    print(f"{len(json.dumps(fc, separators=(',', ':'))) / 1e6:.2f} MB")
