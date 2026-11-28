"""
Build data/suburb_spaces.geojson: estimated on-street parking spaces on every street block in the
close-in suburbs (outside Seattle), in the same shape as data/legal_spaces.geojson so that
detect_parking_city.py can treat both alike.

Outside Seattle there is no public count of legal spaces, so they are estimated:
  1. Streets from OpenStreetMap (residential to primary), split into blocks at intersections.
  2. Spaces per meter of block, by street class, calibrated on Seattle: OSM blocks matched to
     SDOT's counted blocks. Where OSM says parking is not allowed on a side, that side counts 0.
  3. Main roads (primary, secondary) are left out unless OSM tags them with parking: in the suburbs
     they rarely allow it, and counting them would make busy arterials look like easy parking.
Rough on purpose: driveways, bus stops and no-parking stretches vary from city to city.

Sources: OpenStreetMap (Overpass API), Census TIGER 2024 places (city limits). No keys needed.
"""
import json
import time
from collections import Counter
from pathlib import Path

import geopandas as gpd
import numpy as np
import requests
from shapely.geometry import LineString, box

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OSM_CACHE = DATA / "osm_streets"
PLACES = DATA / "places" / "tl_2024_53_place.zip"
PLACES_URL = "https://www2.census.gov/geo/tiger/TIGER2024/PLACE/tl_2024_53_place.zip"
# Close-in suburbs: Shoreline and Lake Forest Park to Burien, Tukwila and Renton; Mercer Island to Redmond
BBOX = (-122.42, 47.43, -122.05, 47.78)          # lon0, lat0, lon1, lat1
CLASSES = ["primary", "secondary", "tertiary", "unclassified", "residential", "living_street"]
MIN_LEN_M = 20
MATCH_M = 12
OVERPASS = "https://overpass-api.de/api/interpreter"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def overpass_tile(lon0, lat0, lon1, lat1):
    path = OSM_CACHE / f"{lon0:.3f}_{lat0:.3f}_{lon1:.3f}_{lat1:.3f}.json"
    if path.exists():
        return json.loads(path.read_text())
    q = (f'[out:json][timeout:600];way["highway"~"^({"|".join(CLASSES)})$"]["area"!="yes"]["access"!="private"]'
         f'({lat0},{lon0},{lat1},{lon1});out body;>;out skel qt;')
    for attempt in range(5):
        r = requests.post(OVERPASS, data={"data": q}, timeout=900,
                          headers={"User-Agent": "seattle-commute-map (personal research)"})
        if r.ok:
            path.write_text(r.text)
            return r.json()
        log(f"  overpass {r.status_code}, retrying")
        time.sleep(30 * (attempt + 1))
    r.raise_for_status()


def side_factor(tags):
    """Share of the two curb sides where OSM does not say parking is forbidden (1.0 if untagged)."""
    def side(s):
        for k in (f"parking:{s}", f"parking:lane:{s}"):
            if k in tags:
                return 0.0 if tags[k] in ("no", "no_parking", "no_stopping", "separate") else 1.0
        for k in ("parking:both", "parking:lane:both"):
            if k in tags:
                return 0.0 if tags[k] in ("no", "no_parking", "no_stopping", "separate") else 1.0
        return 1.0
    return (side("left") + side("right")) / 2


NO = ("no", "no_parking", "no_stopping", "separate")


def parking_tagged(tags):
    """True if OSM explicitly says parking is allowed on at least one side."""
    return any(k.startswith("parking") and v not in NO for k, v in tags.items())


def blocks():
    """OSM streets in BBOX, split into blocks at intersections. UTM 10N (meters)."""
    OSM_CACHE.mkdir(exist_ok=True)
    lon0, lat0, lon1, lat1 = BBOX[0] - 0.02, BBOX[1], BBOX[2], BBOX[3] + 0.01
    xs, ys = np.linspace(lon0, lon1, 3), np.linspace(lat0, lat1, 3)
    ways, nodes = {}, {}
    for i in range(2):
        for j in range(2):
            d = overpass_tile(xs[i], ys[j], xs[i + 1], ys[j + 1])
            for e in d["elements"]:
                if e["type"] == "way":
                    ways[e["id"]] = e
                else:
                    nodes[e["id"]] = (e["lon"], e["lat"])
            log(f"  OSM tile {i * 2 + j + 1}/4: {len(ways):,} streets so far")
    uses = Counter(n for w in ways.values() for n in w["nodes"])
    rows = []
    for wid, w in ways.items():
        ids, tags = w["nodes"], w.get("tags", {})
        start = 0
        for k in range(1, len(ids)):
            if k == len(ids) - 1 or uses[ids[k]] > 1:
                pts = [nodes[n] for n in ids[start:k + 1] if n in nodes]
                if len(pts) >= 2:
                    rows.append({"way": wid, "part": len(rows), "name": tags.get("name", "Unnamed street"),
                                 "highway": tags["highway"], "sides": side_factor(tags),
                                 "tagged": parking_tagged(tags), "geometry": LineString(pts)})
                start = k
    g = gpd.GeoDataFrame(rows, crs=4326).to_crs(32610)
    g["length"] = g.length
    return g[g["length"] >= MIN_LEN_M].reset_index(drop=True)


def main():
    if not PLACES.exists():
        PLACES.parent.mkdir(exist_ok=True)
        PLACES.write_bytes(requests.get(PLACES_URL, timeout=300).content)
    places = gpd.read_file(f"zip://{PLACES}").to_crs(32610)
    seattle = places.loc[places["NAME"] == "Seattle", "geometry"].union_all()

    g = blocks()
    mid = g.geometry.interpolate(0.5, normalized=True)
    in_seattle = mid.within(seattle).to_numpy()
    log(f"{len(g):,} OSM blocks, {in_seattle.sum():,} inside Seattle (calibration)")

    # Calibrate spaces per meter by street class on Seattle blocks matched to SDOT counts
    sdot = gpd.read_file(DATA / "legal_spaces.geojson").to_crs(32610)
    segs = sdot.dissolve(by="UNITDESC", aggfunc={"PARKING_SPACES": "sum"}).reset_index()
    segs["seg_len"] = segs.geometry.length / 2            # both sides drawn: about twice the block length
    cal = gpd.GeoDataFrame(g[in_seattle].drop(columns="geometry"), geometry=mid[in_seattle], crs=32610)
    m = gpd.sjoin_nearest(cal, segs[["UNITDESC", "PARKING_SPACES", "seg_len", "geometry"]], max_distance=MATCH_M)
    m = m[(m["seg_len"] / m["length"]).between(0.7, 1.4)].drop_duplicates("part")
    rate = (m.groupby("highway")["PARKING_SPACES"].sum() / m.groupby("highway")["length"].sum()).to_dict()
    overall = m["PARKING_SPACES"].sum() / m["length"].sum()
    for h in CLASSES:
        log(f"  {h:>13}: {rate.get(h, overall) * 100:.1f} spaces per 100 m of block "
            f"({(m['highway'] == h).sum():,} Seattle blocks matched)")

    # Suburbs: inside BBOX, outside Seattle, on land
    water = gpd.read_file(DATA / "water_mask.geojson").to_crs(32610).union_all()
    area = gpd.GeoSeries([box(*BBOX)], crs=4326).to_crs(32610).iloc[0].difference(seattle)
    keep = mid.within(area).to_numpy() & ~mid.within(water).to_numpy()
    # Suburban main roads (primary, secondary) mostly have no street parking, unlike Seattle's:
    # keep them only where OSM says parking is allowed
    main_road = g["highway"].isin(["primary", "secondary"]).to_numpy() & ~g["tagged"].to_numpy()
    keep &= ~main_road
    s = g[keep].copy()
    s["PARKING_SPACES"] = np.floor(s["highway"].map(rate).fillna(overall) * s["length"] * s["sides"]).astype(int)
    s = s[s["PARKING_SPACES"] > 0]
    city = gpd.sjoin(gpd.GeoDataFrame(geometry=mid[s.index], crs=32610), places[["NAME", "geometry"]],
                     how="left", predicate="within")
    city = city[~city.index.duplicated()]["NAME"].fillna("King County").reindex(s.index)
    s["UNITDESC"] = s["name"] + ", " + city + " (OSM block " + s["way"].astype(str) + "-" + s["part"].astype(str) + ")"
    s["SIDE"] = "Both"
    s["PARKING_CATEGORY"] = "Estimated from street length"
    s["estimated"] = True
    out = s[["UNITDESC", "SIDE", "PARKING_CATEGORY", "PARKING_SPACES", "estimated", "geometry"]]
    out.to_crs(4326).to_file(DATA / "suburb_spaces.geojson", driver="GeoJSON")
    log(f"wrote {len(out):,} suburban blocks, {out['PARKING_SPACES'].sum():,} estimated spaces; "
        f"by city: {city.value_counts().head(12).to_dict()}")
    meta = {"rate_per_m": {h: round(rate.get(h, overall), 4) for h in CLASSES}, "bbox": BBOX}
    (DATA / "suburb_spaces_meta.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
