"""
Major bike routes for the Bike view, from OpenStreetMap (© OpenStreetMap contributors, ODbL).

Two tiers, from the signed route relations mapped in OSM:
  1 = regional trails (network=rcn/ncn: Burke-Gilman, Eastrail, I-90/Mountains to Sound, Interurban, ...)
  2 = city routes (network=lcn: neighborhood greenways, protected bike lanes, local trails)

    data/bike_routes/osm_raw.json  Overpass: relation[route=bicycle] in the region, `out geom`
    (fetch: see fetch() below; the public Overpass server is often busy, so the raw file is kept)

bike_routes() -> GeoJSON FeatureCollection of lines {t: tier, name}.
"""
import json
from pathlib import Path

from shapely.geometry import LineString, MultiLineString, mapping
from shapely.ops import linemerge, unary_union

ROOT = Path(__file__).parent
RAW = ROOT / "data" / "bike_routes" / "osm_raw.json"
BBOX = (47.35, -122.55, 47.85, -121.95)
SKIP = {"Mosquito Fleet Trail (proposed?)", "Bike Route Kitsap 30"}   # proposed, or ferry-side touring routes


def fetch():
    import subprocess
    q = (f'data=[out:json][timeout:170];relation["route"="bicycle"]{BBOX};out geom;').replace(" ", "")
    subprocess.run(["curl", "-s", "-m", "200", "-A", "seattle-commute-map-build", "--data-urlencode", q,
                    "https://overpass-api.de/api/interpreter", "-o", str(RAW)], check=True)


def _rnd(g):
    return json.loads(json.dumps(mapping(g)), parse_float=lambda v: round(float(v), 5))


def bike_routes():
    d = json.loads(RAW.read_text())
    tiers = {1: {}, 2: {}}
    for e in d["elements"]:
        if e["type"] != "relation":
            continue
        t = e.get("tags", {})
        name, net = t.get("name"), t.get("network")
        if not name or name in SKIP or t.get("state") == "proposed" or "proposed" in name.lower():
            continue
        tier = 1 if net in ("rcn", "ncn") else 2 if net == "lcn" else None
        if tier is None:
            continue
        segs = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]])
                for m in e.get("members", []) if m.get("type") == "way" and len(m.get("geometry") or []) > 1]
        if segs:
            tiers[tier].setdefault(name, []).extend(segs)
    feats, regional = [], []
    for tier in (1, 2):
        for name, segs in sorted(tiers[tier].items()):
            u = unary_union(segs)
            g = linemerge(u) if u.geom_type == "MultiLineString" else u
            if tier == 2 and regional:                       # a city route that runs on a regional trail: draw it once
                g = g.difference(regional_u.buffer(0.00008))
            g = g.simplify(0.00004)
            if g.is_empty or g.length < 0.002:
                continue
            if tier == 1:
                regional.append(g)
            feats.append({"type": "Feature", "properties": {"t": tier, "name": name}, "geometry": _rnd(g)})
        if tier == 1:
            regional_u = unary_union(regional)
    print(f"bike routes: {sum(f['properties']['t'] == 1 for f in feats)} regional, "
          f"{sum(f['properties']['t'] == 2 for f in feats)} city")
    return {"type": "FeatureCollection", "features": feats}


if __name__ == "__main__":
    fc = bike_routes()
    print(f"{len(json.dumps(fc, separators=(',', ':'))) / 1e6:.2f} MB")
