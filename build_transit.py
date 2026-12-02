"""
Transit, estimated: the weekday morning network as compact data for the browser, which then finds the time to any
work location itself (so transit moves with the pin, like drive and bike).

Uses the published schedules (GTFS) of King County Metro (buses, Seattle Streetcar) and Sound Transit (Link light
rail, ST Express, Sounder). Keeps routes that run at least every 30 minutes between 6:30 and 8:30 am on a weekday;
for each, the stop-by-stop ride times and an average wait (half the time between trips). The page adds walking
at both ends and between stops. It is an estimate: no exact timetables, no infrequent routes.

    data/gtfs/kcm.zip  https://metro.kingcounty.gov/GTFS/google_transit.zip
    data/gtfs/st.zip   https://www.soundtransit.org/GTFS-rail/40_gtfs.zip

transit_data(bounds) -> dict for the page (stops, patterns, grid with land mask, route lines).
"""
import base64
import datetime as dt
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
GTFS = {"kcm": ROOT / "data" / "gtfs" / "kcm.zip", "st": ROOT / "data" / "gtfs" / "st.zip"}
DAY = dt.date(2026, 12, 8)                 # a regular Tuesday in the current schedules
WINDOW = (6.5 * 3600, 8.5 * 3600)          # trips starting 6:30-8:30 am
MIN_PER_HOUR = 2                            # every 30 minutes or better
CELL = (0.002, 0.00135)                     # grid cell, degrees lon/lat (about 150 m)


def read(z, name, **kw):
    with z.open(name) as f:
        return pd.read_csv(io.TextIOWrapper(f, "utf-8-sig"), dtype=str, **kw)


def services(z):
    ymd, wd = DAY.strftime("%Y%m%d"), DAY.strftime("%A").lower()
    on = set()
    if "calendar.txt" in z.namelist():
        c = read(z, "calendar.txt")
        on = set(c[(c[wd] == "1") & (c.start_date <= ymd) & (c.end_date >= ymd)].service_id)
    if "calendar_dates.txt" in z.namelist():
        d = read(z, "calendar_dates.txt")
        d = d[d.date == ymd]
        on |= set(d[d.exception_type == "1"].service_id)
        on -= set(d[d.exception_type == "2"].service_id)
    return on


def secs(s):
    h, m, x = s.str.split(":", expand=True).astype(int).values.T
    return h * 3600 + m * 60 + x


def feed(tag):
    z = zipfile.ZipFile(GTFS[tag])
    routes = read(z, "routes.txt")
    trips = read(z, "trips.txt")
    trips = trips[trips.service_id.isin(services(z))]
    st = read(z, "stop_times.txt", usecols=["trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"])
    st = st[st.trip_id.isin(trips.trip_id)].copy()
    st["seq"] = st.stop_sequence.astype(int)
    st["t"] = secs(st.departure_time.fillna(st.arrival_time))
    st = st.sort_values(["trip_id", "seq"])
    first = st.groupby("trip_id").t.first()
    keep = first[(first >= WINDOW[0]) & (first < WINDOW[1])].index
    st = st[st.trip_id.isin(keep)]
    stops = read(z, "stops.txt")[["stop_id", "stop_lat", "stop_lon"]]
    shapes = read(z, "shapes.txt") if "shapes.txt" in z.namelist() else None
    tr = trips.set_index("trip_id").loc[keep, ["route_id", "direction_id", "shape_id"]]
    tr = tr.join(routes.set_index("route_id")[["route_short_name", "route_type"]], on="route_id")
    return tag, st, stops, tr, shapes


def transit_data(bounds):
    """bounds [[lon0, lat0], [lon1, lat1]]: the grid's extent."""
    (lon0, lat0), (lon1, lat1) = bounds
    all_stops, patterns, lines = {}, [], []
    hours = (WINDOW[1] - WINDOW[0]) / 3600
    for tag, st, stops, tr, shapes in map(feed, GTFS):
        seqs = st.groupby("trip_id").agg(stops=("stop_id", tuple), t=("t", list))
        seqs = seqs.join(tr)
        rd_n = seqs.groupby(["route_id", "direction_id"]).size()          # trips per route-direction in the window
        for (route, d, pat), g in seqs.groupby(["route_id", "direction_id", "stops"]):
            n = rd_n[(route, d)]
            if n / hours < MIN_PER_HOUR or len(pat) < 2:
                continue
            ts = np.array([np.array(x) - x[0] for x in g.t])
            cum = np.median(ts, axis=0).round().astype(int)
            cum = np.maximum.accumulate(cum)
            wait = int(min(900, max(90, 3600 / (n / hours) / 2)))         # half the gap between trips, 1.5-15 min
            ids = [f"{tag}:{s}" for s in pat]
            for s in ids:
                all_stops.setdefault(s, None)
            row = g.iloc[0]
            patterns.append({"ids": ids, "t": cum.tolist(), "w": wait, "n": len(g),
                             "rail": int(str(row.route_type) in ("0", "1", "2")), "name": row.route_short_name,
                             "shape": row.shape_id, "tag": tag, "rd": (route, d)})
        sx = stops.set_index("stop_id")
        for s in list(all_stops):
            t, sid = s.split(":", 1)
            if t == tag and sid in sx.index:
                all_stops[s] = (round(float(sx.at[sid, "stop_lon"]), 5), round(float(sx.at[sid, "stop_lat"]), 5))
        # route lines: one drawn shape per route-direction (its most common pattern)
        if shapes is not None:
            shapes["lat"] = shapes.shape_pt_lat.astype(float)
            shapes["lon"] = shapes.shape_pt_lon.astype(float)
            shapes["seq"] = shapes.shape_pt_sequence.astype(int)
            sh = {k: g.sort_values("seq")[["lon", "lat"]].values for k, g in shapes.groupby("shape_id")}
            best = {}
            for p in patterns:
                if p["tag"] == tag and (p["rd"] not in best or p["n"] > best[p["rd"]]["n"]):
                    best[p["rd"]] = p
            from shapely.geometry import LineString, mapping
            for p in best.values():
                if p["shape"] in sh and len(sh[p["shape"]]) > 1:
                    g = LineString(sh[p["shape"]]).simplify(0.0001)
                    lines.append({"type": "Feature", "properties": {"rail": p["rail"], "name": p["name"]},
                                  "geometry": json.loads(json.dumps(mapping(g)), parse_float=lambda v: round(float(v), 5))})
    ids = [s for s, xy in all_stops.items() if xy is not None]
    index = {s: i for i, s in enumerate(ids)}
    pats = []
    for p in patterns:
        if all(s in index for s in p["ids"]):
            t = p["t"]
            pats.append([p["w"], p["rail"], [index[s] for s in p["ids"]], [t[0]] + [b - a for a, b in zip(t, t[1:])]])
    stops = [all_stops[s] for s in ids]
    sx_, sy_ = [p[0] for p in stops], [p[1] for p in stops]     # grid: the network's extent (plus a walk), within bounds
    lon0, lat0 = max(lon0, round(min(sx_) - 0.015, 3)), max(lat0, round(min(sy_) - 0.01, 3))
    lon1, lat1 = min(lon1, round(max(sx_) + 0.015, 3)), min(lat1, round(max(sy_) + 0.01, 3))

    # land mask on the grid (1 = land), so rings don't spill over the lakes and the Sound
    from shapely import contains_xy
    from shapely.geometry import shape
    from shapely.ops import unary_union
    w = json.loads((ROOT / "data" / "water_mask.geojson").read_text())
    water = unary_union([shape(f["geometry"]) for f in w["features"]]).buffer(0)
    nx = int(np.ceil((lon1 - lon0) / CELL[0])) + 1
    ny = int(np.ceil((lat1 - lat0) / CELL[1])) + 1
    xs = lon0 + np.arange(nx) * CELL[0]
    ys = lat0 + np.arange(ny) * CELL[1]
    X, Y = np.meshgrid(xs, ys)
    land = ~contains_xy(water, X.ravel(), Y.ravel())
    mask = base64.b64encode(np.packbits(land.astype(np.uint8)).tobytes()).decode()
    print(f"transit: {len(stops)} stops, {len(pats)} route patterns ({sum(p[1] for p in pats)} rail), "
          f"{len(lines)} route lines, grid {nx}x{ny}")
    return {"stops": stops, "pats": pats, "grid": {"x0": lon0, "y0": lat0, "dx": CELL[0], "dy": CELL[1], "nx": nx, "ny": ny,
                                                    "land": mask},
            "lines": {"type": "FeatureCollection", "features": lines}, "day": DAY.isoformat()}


if __name__ == "__main__":
    import time
    t0 = time.time()
    d = transit_data([[-122.55, 47.35], [-121.95, 47.85]])
    s = json.dumps(d, separators=(",", ":"))
    print(f"{len(s) / 1e6:.2f} MB, {time.time() - t0:.0f} s")
