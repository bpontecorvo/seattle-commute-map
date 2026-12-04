"""
The full map on MapLibre GL (the style lab's look plus the redesign's interface).

Data comes from the classic map's own build (plot_combined_map.py), so colors, class breaks, tooltips and
layer descriptions are the same in both. The classic map is kept as a fallback for browsers without WebGL.

    python build_app.py            -> output/app/ (index.html, data/, traffic/, surface/, classic/)

Serve over http to try it locally (python -m http.server --directory output/app).
"""
import json
import re
import shutil
import tempfile
from pathlib import Path

import folium
import numpy as np

import build_style_lab as lab
import plot_combined_map as pcm
import build_transit
import redesign

ROOT = Path(__file__).parent
OUT = ROOT / "output" / "app"
CHORO = {   # key: (number format, unit)
    "rent": ("money", "/mo"), "rentsize": ("money", "/mo"), "ppsf": ("money", "/sq ft"), "home": ("money", ""),
    "income": ("money", ""), "renters": ("pct", ""), "zrent": ("money", "/mo"), "zhome": ("money", "")}

TRANSIT_INFO = ("An estimate of door-to-door time by bus, light rail and streetcar to the work pin, on a weekday morning. "
                "It walks to a stop (up to 1 km, at an easy pace), waits half the time between trips, rides, transfers on foot "
                "if needed, and walks to work. Only routes that run every 30 minutes or better between 6:30 and 8:30 am are "
                "included: Link light rail, RapidRide, the streetcars and frequent Metro and ST Express buses. Not a trip planner: "
                "real trips depend on exact timetables and can be faster (good connections) or slower (missed ones), and places "
                "served only by infrequent routes look farther than they are. It recalculates in your browser when you move the "
                "pin. Source: King County Metro and Sound Transit schedules (GTFS), fall 2026.")


def js(name, obj):
    return f"__dl({json.dumps(name)},{json.dumps(obj, separators=(',', ':'))});\n"


def rnd(o, nd=5):
    return json.loads(json.dumps(o), parse_float=lambda v: round(float(v), nd))


def features_of(group):
    out = []
    for c in group._children.values():
        if isinstance(c, folium.GeoJson):
            d = c.data
            out += d["features"] if d.get("type") == "FeatureCollection" else [d]
    return out


def short(v, kind, unit=""):
    if kind == "pct":
        return f"{v:.0f}%"
    if v >= 1e6:
        return f"${v / 1e6:.1f}M".replace(".0M", "M")
    if v >= 1e4:
        return f"${v / 1e3:.0f}k"
    if v >= 1e3:
        return f"${v / 1e3:.1f}k"
    return f"${v:,.0f}"


def choro_layer(key, group):
    """Features with k (class index) or t (0-1 on the ramp), h (hatched: less reliable), v (value), tip.
    Colors are chosen in the page, per theme. Plus a legend (labels; colors come from the page too)."""
    from shapely.geometry import mapping, shape
    kind, unit = CHORO[key]
    feats, classes = [], {}
    for f in features_of(group):
        p = f["properties"]
        fill = p["fill"]
        m = re.match(r"url\(#hatch-([0-9a-fA-F]{6})\)", fill)
        color, hatched = (f"#{m.group(1)}", 1) if m else (fill, 0)
        v = p.get("v")
        geom = mapping(shape(f["geometry"]).simplify(0.00003, preserve_topology=True))     # ~3 m: invisible, much smaller
        feats.append({"type": "Feature", "properties": {"c": color, "h": hatched, "v": v, "tip": p["tip"]},
                      "geometry": rnd(geom)})
        if v is not None:
            lo, hi = classes.get(color, (v, v))
            classes[color] = (min(lo, v), max(hi, v))
    if len(classes) <= 6:            # classed: one swatch per color, labeled by its range
        rows = sorted(classes.items(), key=lambda kv: kv[1][0])
        legend = {"type": "classes", "items": []}
        for i, (color, (lo, hi)) in enumerate(rows):
            if i == 0:
                label = f"under {short(rows[1][1][0], kind)}" if len(rows) > 1 else short(lo, kind)
            elif i == len(rows) - 1:
                label = f"{short(lo, kind)}+"
            else:
                label = f"{short(lo, kind)}–{short(rows[i + 1][1][0], kind)}"
            legend["items"].append({"c": color, "l": label})
    else:                           # continuous (ZIP layers): gradient from the lowest to the highest value
        vals = sorted((f["properties"]["v"], f["properties"]["c"]) for f in feats if f["properties"]["v"] is not None)
        stops = [vals[int(q * (len(vals) - 1))][1] for q in np.linspace(0, 1, 6)]
        legend = {"type": "gradient", "stops": stops, "lo": short(vals[0][0], kind), "hi": short(vals[-1][0], kind)}
    if legend["type"] == "classes":
        index = {color: i for i, (color, _) in enumerate(sorted(classes.items(), key=lambda kv: kv[1][0]))}
        for f in feats:
            f["properties"]["k"] = index.get(f["properties"].pop("c"), 0)
        for it in legend["items"]:
            it.pop("c")
    else:
        vs = [f["properties"]["v"] for f in feats if f["properties"]["v"] is not None]
        lo, hi = pcm.clip_domain(vs)
        for f in feats:
            v = f["properties"]["v"]
            f["properties"].pop("c")
            f["properties"]["t"] = round(min(1, max(0, (v - lo) / (hi - lo))), 3) if v is not None else 0
        legend.pop("stops"); legend["lo"], legend["hi"] = short(lo, kind), short(hi, kind)
    legend["unit"] = unit
    legend["hatched"] = any(f["properties"]["h"] for f in feats)
    return {"type": "FeatureCollection", "features": feats}, legend


def contour_lines(bands):
    """Outer edge of 'within m minutes' for each m (bands are rings: each only its own minutes)."""
    from shapely.geometry import shape
    from shapely.ops import unary_union
    geoms = {f["properties"]["minutes"]: shape(f["geometry"]).buffer(0) for f in bands}
    feats, acc = [], []
    for m in sorted(geoms):
        acc.append(geoms[m])
        edge = unary_union(acc).buffer(0.0008).buffer(-0.0008).boundary.simplify(0.0006)
        for p in getattr(edge, "geoms", [edge]):
            if p.length > 0.04:
                feats.append({"type": "Feature", "properties": {"m": m}, "geometry": rnd(p.__geo_interface__, 4)})
    return {"type": "FeatureCollection", "features": feats}


def grab(m, ctx):
    grab.ctx = ctx


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "data").mkdir(parents=True)
    (OUT / "traffic").mkdir()

    # 1. Build the classic map (also the fallback page) and keep its layer objects
    classic = OUT / "classic" / "index.html"
    pcm.main(out=classic, extras=lambda m, ctx: (grab(m, ctx), redesign.add_redesign(m, ctx)))
    ctx = grab.ctx
    obj = ctx["objects"]
    info = {k: pcm.LAYER_INFO.get(name, "") for k, name in ctx["info_names"].items()}

    # 2. Choropleths, permit zones, SDOT counts, parking blocks
    legends = {}
    fcs = {}
    for key in CHORO:
        if key in obj:
            fcs[key], legends[key] = choro_layer(key, obj[key])
    if "rentsize" in fcs and "ppsf" in fcs:          # cost by bedrooms, for Find my spot
        import build_bedrooms
        build_bedrooms.enrich(fcs["rentsize"], fcs["ppsf"])
    for key, fc in fcs.items():
        (OUT / "data" / f"{key}.js").write_text(js(key, fc))
    rpz = [{"type": "Feature", "properties": {"tip": "Permit zone " + str(f["properties"].get("NAME", ""))},
            "geometry": rnd(f["geometry"])} for f in features_of(obj["rpz"])]
    (OUT / "data" / "rpz.js").write_text(js("rpz", {"type": "FeatureCollection", "features": rpz}))
    sdot = [{"type": "Feature", "properties": {"c": pcm.parking_color(f["properties"]["occ"]), "tip": f["properties"]["tip"]},
             "geometry": rnd(f["geometry"])} for f in features_of(obj["sdot"])]
    (OUT / "data" / "sdot.js").write_text(js("sdot", {"type": "FeatureCollection", "features": sdot}))
    blocks = [{"type": "Feature", "properties": {"c": f["properties"].get("color", pcm.FULL_COLOR), "tip": f["properties"]["tip"],
                                                 "full": 0 if "color" in f["properties"] else 1},
               "geometry": rnd(f["geometry"])}
              for g in (obj["pressure"], obj["blocks"]) for f in features_of(g)]
    (OUT / "data" / "blocks.js").write_text(js("blocks", {"type": "FeatureCollection", "features": blocks}))
    n_full = sum(b["properties"]["full"] for b in blocks)
    meta = json.loads((ROOT / "output" / "parking_surface.json").read_text())
    legends["pressure"] = {"type": "pressure", "stops": meta["stops"], "full": pcm.FULL_COLOR, "n_full": n_full}
    legends["sdot"] = {"type": "classes", "unit": "", "items": [{"c": c, "l": l} for c, l in zip(
        pcm.PARK_COLORS, ["under 50%", "50–70%", "70–85%", "85–100%", "over 100%"])]}
    legends["rpz"] = {"type": "swatch", "c": "#c2a5cf", "line": "#7b3294", "l": "Residential permit zone"}

    # 3. Commute: drive by hour (one file per timeline stop), bike, the empty-road equivalents for a moved pin
    tr = lab.traffic()
    for st in tr["stops"]:
        (OUT / "traffic" / f"{st['key']}.js").write_text(js("t:" + st["key"], {"fills": tr["fills"][st["key"]],
                                                                              "lines": tr["lines"][st["key"]]}))
    t = json.loads((ROOT / "output" / "traffic_isochrones.json").read_text())
    bike = json.loads((ROOT / "output" / "isochrones_bike.geojson").read_text())
    from shapely.geometry import shape as _shape
    fills, lines = lab.ring_set({f["properties"]["minutes"]: _shape(f["geometry"]) for f in bike["features"]},
                                tol=0.0002, smooth=True)
    import build_bike_routes
    (OUT / "data" / "bike.js").write_text(js("bike", {"fills": fills, "lines": lines,
                                                      "routes": build_bike_routes.bike_routes()}))
    import build_poi
    (OUT / "data" / "poi.js").write_text(js("poi", build_poi.poi()))
    free = [shape for shape in tr["fills"]["free"]["features"]]
    xs = [c[0] for f in free for poly in (f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon"
                                          else [f["geometry"]["coordinates"]]) for c in poly[0]]
    ys = [c[1] for f in free for poly in (f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon"
                                          else [f["geometry"]["coordinates"]]) for c in poly[0]]

    # Transit: the weekday morning network; the page finds times to the pin itself
    bx = [[round(min(xs) - 0.02, 2), round(min(ys) - 0.02, 2)], [round(max(xs) + 0.02, 2), round(max(ys) + 0.02, 2)]]
    (OUT / "data" / "transit.js").write_text(js("transit", build_transit.transit_data(bx)))
    info["transit"] = TRANSIT_INFO

    # 4. Parking surface tiles, labels, map engine and libraries
    lab.surface_tiles(OUT / "surface")
    pl, bl = lab.places()
    for f in ("maplibre-gl.js", "maplibre-gl.css"):
        shutil.copy(ROOT / "vendor" / f, OUT / f)
    shutil.copytree(ROOT / "vendor" / "fonts", OUT / "fonts")          # Metropolis and Open Sans map glyphs
    pc = ROOT / "vendor" / "polygon-clipping.umd.min.js"
    if not pc.exists():
        import requests
        pc.write_bytes(requests.get("https://cdn.jsdelivr.net/npm/polygon-clipping@0.15.7/dist/polygon-clipping.umd.min.js",
                                    timeout=60).content)
    shutil.copy(pc, OUT / "polygon-clipping.js")
    shutil.copy(ROOT / "vendor" / "d3-contour-bundle.js", OUT / "d3-contour.js")      # d3-array + d3-contour (ISC)

    cfg = {
        "dest": [pcm.DEST[1], pcm.DEST[0]], "driveBounds": [[min(xs), min(ys)], [max(xs), max(ys)]],
        "stops": tr["stops"], "minutes": t["minutes"], "equiv": pcm.traffic_equiv(t),
        "places": {"type": "FeatureCollection", "features": [dict(f, properties=dict(f["properties"], r=i))
                                                             for i, f in enumerate(pl["features"])]}, "bounds": bl,
        "surfaceBounds": [meta["bounds"][0][1], meta["bounds"][0][0], meta["bounds"][1][1], meta["bounds"][1][0]],
        "legends": legends, "info": info, "park": redesign.parking_grid(),
        "water": json.loads(pcm.client_water_json()),
    }
    page = (ROOT / "app.html").read_text().replace("__CONFIG__", json.dumps(cfg, separators=(",", ":")))
    (OUT / "index.html").write_text(page)
    (OUT / "compare").mkdir(exist_ok=True)
    shutil.copy(ROOT / "compare.html", OUT / "compare" / "index.html")      # ring colors side by side
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"app: index.html {(OUT / 'index.html').stat().st_size / 1e6:.1f} MB, all files {total / 1e6:.0f} MB")
    for f in sorted((OUT / "data").iterdir()):
        print(f"  data/{f.name}: {f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
