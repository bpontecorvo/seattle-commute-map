"""
Drive rings by time of day, with typical traffic: TomTom (now) or TravelTime (if a key arrives).

For the default work pin (333 Dexter Ave N), for every hour from 6:00 to 21:00:
  - To work:   where you can start from to ARRIVE at work by that time (arrival search).
  - Home:      where you can get to after LEAVING work at that time (departure search).
Each slot has the same 20-90 minute bands as the no-traffic rings, cleaned the same way
(isochrones.band_rings: smoothed, clipped to land, each band only its own ring).

TravelTime models historic, time-of-day traffic (not live; the weekday does not matter).
Free "Basic" key: research and personal use, 120 isochrones per minute.

TomTom (Calculate Reachable Range) only works outward from a point, so it gives the "Home"
direction only: where you can get to after leaving work at each hour, on a typical Wednesday,
with historic traffic. One time budget per request: 8 bands x 17 hours = 136 requests
(free tier: 2,500 a month). 3 am is included as the no-traffic baseline.

Needs:  .traveltime_keys  (line 1: Application ID, line 2: API key; git-ignored), or
        .tomtom_key       (one line: API key; git-ignored)
Writes: data/traveltime/*.json or data/tomtom/*.json (raw answers, cached)
        and output/traffic_isochrones.json
"""
import json
import sys
import time
from pathlib import Path

import requests
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from isochrones import DESTINATION, MINUTES, band_rings

ROOT = Path(__file__).parent
CACHE = ROOT / "data" / "traveltime"
OUT = ROOT / "output" / "traffic_isochrones.json"
URL = "https://api.traveltimeapp.com/v4/time-map"
HOURS = list(range(6, 22))
DAY = "2026-12-02"            # a Wednesday; TravelTime uses only the time of day
TZ = "-08:00"                 # Seattle standard time
PER_MINUTE = 120              # free-key limit (one isochrone = one hit)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


TOMTOM_URL = "https://api.tomtom.com/routing/1/calculateReachableRange/{lat},{lon}/json"
TOMTOM_HOURS = [3] + HOURS     # 3 am: free-flow baseline
TOMTOM_CACHE = ROOT / "data" / "tomtom"


def tomtom_fetch(hour, minutes, key):
    path = TOMTOM_CACHE / f"from_{hour:02d}_{minutes}.json"
    if path.exists():
        return json.loads(path.read_text()), False
    for attempt in range(5):
        r = requests.get(TOMTOM_URL.format(lat=DESTINATION["lat"], lon=DESTINATION["lon"]), timeout=120, params={
            "key": key, "timeBudgetInSec": minutes * 60, "travelMode": "car", "traffic": "true",
            "routeType": "fastest", "departAt": f"{DAY}T{hour:02d}:00:00{TZ}"})
        if r.ok:
            TOMTOM_CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(r.text)
            return r.json(), True
        if r.status_code in (429, 503):
            time.sleep(5 * (attempt + 1))
            continue
        sys.exit(f"TomTom error {r.status_code}: {r.text[:400]}")
    sys.exit("TomTom kept refusing; try again later.")


def tomtom_main(key):
    """TomTom's reachable-range outlines are coarse (straight edges, long spikes along highways).
    Traffic can only slow a trip down, so each traffic ring is trimmed to the no-traffic area for
    the same minutes (OpenRouteService, output/isochrones_drive.geojson): spikes beyond it go, and
    wherever traffic does not shrink the area, the detailed no-traffic edge is kept.
    'None' (the baseline) is the no-traffic rings themselves."""
    ors = json.loads((ROOT / "output" / "isochrones_drive.geojson").read_text())
    bands = {f["properties"]["minutes"]: shape(f["geometry"]).buffer(0) for f in ors["features"]}
    # the saved file holds each band on its own: the full area for m minutes is all bands up to m
    free = {m: unary_union([g for k, g in bands.items() if k <= m]) for m in bands}
    out = {"source": "TomTom (historic traffic, typical Wednesday), trimmed to OpenRouteService no-traffic areas",
           "minutes": MINUTES, "directions": ["home"], "baseline": 3, "home": {}}
    for hour in TOMTOM_HOURS:
        feats = []
        for m in MINUTES:
            d, fresh = tomtom_fetch(hour, m, key)
            if hour == TOMTOM_HOURS[0]:
                geom = free[m]
            else:
                pts = [(p["longitude"], p["latitude"]) for p in d["reachableRange"]["boundary"]]
                geom = shape({"type": "Polygon", "coordinates": [pts + pts[:1]]}).buffer(0).intersection(free[m])
            feats.append({"type": "Feature", "properties": {"minutes": m}, "geometry": mapping(geom)})
            if fresh:
                time.sleep(0.3)
        rings = band_rings({"type": "FeatureCollection", "features": feats})
        out["home"][str(hour)] = [{"minutes": f["properties"]["minutes"],
                                   "geometry": mapping(shape(f["geometry"]).simplify(0.0002))}
                                  for f in rings["features"]]
        area = {f["properties"]["minutes"]: shape(f["geometry"]).area for f in feats}
        log(f"leave work {hour:02d}:00  30-min area {area[30] * 1e4:,.0f}, 60-min area {area[60] * 1e4:,.0f} (relative)")
    tomtom_inbound(key, free, out)
    return out


# ---- Morning: drive TO work, arriving by each hour (TomTom routing from a grid of starting points) ----
ROUTE_URL = "https://api.tomtom.com/routing/1/calculateRoute/{lat},{lon}:{dlat},{dlon}/json"
TO_HOURS = [6, 7, 8, 9, 10, 11]
GRID = [(1000, 0, 12000), (2000, 12000, 35000), (4000, 35000, 1e9)]   # spacing, from, to (m from work)
CELL_M = 250                                                          # raster for contouring


def grid_points(free_all):
    """Starting points on land inside the no-traffic 90-minute area, denser near work."""
    import geopandas as gpd
    import numpy as np
    from shapely.geometry import Point
    area = gpd.GeoSeries([free_all], crs=4326).to_crs(32610).iloc[0]
    water = gpd.read_file(ROOT / "data" / "water_mask.geojson").to_crs(32610).union_all()
    c = gpd.GeoSeries([Point(DESTINATION["lon"], DESTINATION["lat"])], crs=4326).to_crs(32610).iloc[0]
    x0, y0, x1, y1 = area.bounds
    pts = []
    for sp, r0, r1 in GRID:
        X, Y = np.meshgrid(np.arange(x0, x1, sp), np.arange(y0, y1, sp))
        p = gpd.GeoSeries(gpd.points_from_xy(X.ravel(), Y.ravel()), crs=32610)
        d = p.distance(c)
        p = p[(d >= r0) & (d < r1)]
        pts.append(p[p.within(area) & ~p.within(water)])
    allp = gpd.GeoSeries(pd_concat(pts), crs=32610).to_crs(4326)
    return [(round(g.y, 5), round(g.x, 5)) for g in allp]


def pd_concat(parts):
    import pandas as pd
    return pd.concat(parts, ignore_index=True)


def route_time(args):
    """Seconds to drive from (lat, lon) to work, arriving at `hour` with historic traffic (cached)."""
    (lat, lon), hour, key = args
    path = TOMTOM_CACHE / "to" / f"{hour:02d}_{lat}_{lon}.json"
    if path.exists():
        return json.loads(path.read_text()).get("t")
    for attempt in range(5):
        try:
            r = requests.get(ROUTE_URL.format(lat=lat, lon=lon, dlat=DESTINATION["lat"], dlon=DESTINATION["lon"]),
                             timeout=60, params={"key": key, "travelMode": "car", "traffic": "true",
                                                 "routeRepresentation": "summaryOnly",
                                                 "arriveAt": f"{DAY}T{hour:02d}:00:00{TZ}"})
        except requests.RequestException:
            time.sleep(3)
            continue
        if r.status_code in (429, 503):
            time.sleep(2 * (attempt + 1))
            continue
        t = r.json()["routes"][0]["summary"]["travelTimeInSeconds"] if r.ok else None   # 400: no road route
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"t": t, "status": r.status_code}))
        return t
    return None


def contour_rings(pts, times, free):
    """Time surface from the grid (inverse-distance weighting), contoured at each band, trimmed to the
    no-traffic area for the same minutes (traffic never makes a place reachable sooner)."""
    import numpy as np
    import contourpy
    from pyproj import Transformer
    from shapely.geometry import Polygon
    from shapely.ops import transform
    to_utm = Transformer.from_crs(4326, 32610, always_xy=True).transform
    to_wgs = Transformer.from_crs(32610, 4326, always_xy=True).transform
    xy = np.array([to_utm(lon, lat) for lat, lon in pts])
    t = np.array(times, float) / 60
    x0, y0 = xy.min(0) - 3000
    x1, y1 = xy.max(0) + 3000
    gx, gy = np.arange(x0, x1, CELL_M), np.arange(y0, y1, CELL_M)
    X, Y = np.meshgrid(gx, gy)
    num, den = np.zeros(X.shape), np.zeros(X.shape)
    for (px, py), tv in zip(xy, t):                 # IDW, power 2, nearby points only
        d2 = (X - px) ** 2 + (Y - py) ** 2 + 250.0 ** 2
        w = np.where(d2 < 9000.0 ** 2, 1 / d2, 0)
        num += w * tv
        den += w
    Z = np.where(den > 0, num / np.maximum(den, 1e-30), 999)
    gen = contourpy.contour_generator(gx, gy, Z, fill_type=contourpy.FillType.OuterOffset)
    feats = []
    for m in MINUTES:
        polys, offsets = gen.filled(-1, m)
        parts = []
        for pts_, offs in zip(polys, offsets):
            rings = [pts_[offs[i]:offs[i + 1]] for i in range(len(offs) - 1)]
            parts.append(Polygon(rings[0], rings[1:]))
        geom = transform(to_wgs, unary_union(parts).buffer(0)) if parts else Polygon()
        feats.append({"type": "Feature", "properties": {"minutes": m},
                      "geometry": mapping(geom.intersection(free[m]))})
    return feats


def tomtom_inbound(key, free, out):
    from concurrent.futures import ThreadPoolExecutor
    pts = grid_points(free[max(free)])
    log(f"morning: {len(pts):,} starting points x {len(TO_HOURS)} hours = {len(pts) * len(TO_HOURS):,} routes")
    out["to"] = {}
    for hour in TO_HOURS:
        with ThreadPoolExecutor(4) as ex:
            times = list(ex.map(route_time, [(p, hour, key) for p in pts]))
        ok = [(p, t) for p, t in zip(pts, times) if t is not None]
        feats = contour_rings([p for p, _ in ok], [t for _, t in ok], free)
        rings = band_rings({"type": "FeatureCollection", "features": feats})
        out["to"][str(hour)] = [{"minutes": f["properties"]["minutes"],
                                 "geometry": mapping(shape(f["geometry"]).simplify(0.0002))}
                                for f in rings["features"]]
        med = sorted(t for _, t in ok)[len(ok) // 2] / 60
        log(f"arrive at work {hour:02d}:00  {len(ok):,} routes, median {med:.0f} min")
    out["directions"] = ["to", "home"]


def write(out):
    text = json.dumps(json.loads(json.dumps(out), parse_float=lambda x: round(float(x), 5)), separators=(",", ":"))
    OUT.write_text(text)
    log(f"wrote {OUT.name}: {OUT.stat().st_size / 1e6:.1f} MB")


def keys():
    path = ROOT / ".traveltime_keys"
    if not path.exists():
        sys.exit("Save your TravelTime Application ID and API key in .traveltime_keys (two lines).")
    lines = [l.strip() for l in path.read_text().splitlines() if l.strip()]
    return lines[0].split("=")[-1].strip(), lines[1].split("=")[-1].strip()


def fetch(direction, hour, app_id, api_key):
    path = CACHE / f"{direction}_{hour:02d}.json"
    if path.exists():
        return json.loads(path.read_text()), False
    when = f"{DAY}T{hour:02d}:00:00{TZ}"
    loc = {"lat": DESTINATION["lat"], "lng": DESTINATION["lon"]}
    searches = [{"id": str(m), "coords": loc, "transportation": {"type": "driving"},
                 "travel_time": m * 60, ("arrival_time" if direction == "to" else "departure_time"): when}
                for m in MINUTES]
    body = {("arrival_searches" if direction == "to" else "departure_searches"): searches}
    for attempt in range(4):
        r = requests.post(URL, json=body, timeout=180, headers={
            "X-Application-Id": app_id, "X-Api-Key": api_key,
            "Content-Type": "application/json", "Accept": "application/geo+json"})
        if r.ok:
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(r.text)
            return r.json(), True
        if r.status_code == 429:
            log("  rate limit, waiting 60 s")
            time.sleep(60)
            continue
        sys.exit(f"TravelTime error {r.status_code}: {r.text[:400]}")
    sys.exit("TravelTime kept rate-limiting; try again in a few minutes.")


def search_minutes(props):
    """Which search (20, 30, ... minutes) a GeoJSON feature belongs to."""
    for k in ("search_id", "id"):
        if k in props:
            return int(props[k])
    raise KeyError(f"no search id in {props}")


def main():
    if not (ROOT / ".traveltime_keys").exists() and (ROOT / ".tomtom_key").exists():
        return write(tomtom_main((ROOT / ".tomtom_key").read_text().strip()))
    app_id, api_key = keys()
    out = {"source": "TravelTime (typical traffic by time of day)", "minutes": MINUTES,
           "directions": ["to", "home"], "baseline": None, "to": {}, "home": {}}
    for direction in ("to", "home"):
        for hour in HOURS:
            fc, fresh = fetch("to" if direction == "to" else "from", hour, app_id, api_key)
            feats = [{"type": "Feature", "geometry": f["geometry"],
                      "properties": {"minutes": search_minutes(f["properties"])}} for f in fc["features"]]
            rings = band_rings({"type": "FeatureCollection", "features": feats})
            out[direction][str(hour)] = [
                {"minutes": f["properties"]["minutes"],
                 "geometry": mapping(shape(f["geometry"]).simplify(0.0002))} for f in rings["features"]]
            area = {f["properties"]["minutes"]: shape(f["geometry"]).area for f in feats}
            log(f"{direction:>4} {hour:02d}:00  60-min area {area.get(60, 0) * 1e4:,.0f} (relative units)")
            if fresh:
                time.sleep(60 / (PER_MINUTE / len(MINUTES)) + 0.5)
    write(out)


if __name__ == "__main__":
    main()
