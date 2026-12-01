"""
Style lab: the map on MapLibre GL, to settle the look before porting the whole interface.

  - Basemap: OpenFreeMap vector tiles (OpenStreetMap data, no key), styled here from scratch,
    in a light "paper" theme and a dark "night" theme, plus satellite (Esri World Imagery).
  - Commute: drive rings by hour as soft fills with labeled contour lines ("30 min"), crossfading
    from hour to hour.
  - Parking: the pressure surface and block lines, with 3D buildings when tilted.
  - Cost: price per square foot by block group.
  - Labels: our own cities, Seattle districts and neighborhoods, with their outlines.

Writes output/lab/ (index.html plus data files). Serve it over http (python -m http.server), since
MapLibre loads images and data with fetch, which browsers block for files opened from disk.
"""
import json
import shutil
from pathlib import Path

import geopandas as gpd
import numpy as np
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

import plot_combined_map as pcm
from redesign import traffic_stats

ROOT = Path(__file__).parent
OUT = ROOT / "output" / "lab"


def rnd(geom, nd=5):
    return json.loads(json.dumps(mapping(geom)), parse_float=lambda v: round(float(v), nd))


def traffic():
    """Per timeline stop: band fills and cumulative contour lines (the outer edge of 'within m minutes')."""
    t = json.loads((ROOT / "output" / "traffic_isochrones.json").read_text())
    stops = [{"key": "free", "dir": "home", "h": t["baseline"], "none": True}]
    stops += [{"key": f"to{h}", "dir": "to", "h": int(h)} for h in sorted(t["to"], key=int)]
    stops += [{"key": f"home{h}", "dir": "home", "h": int(h)} for h in sorted(t["home"], key=int)
              if int(h) >= 12]
    fills, lines = {}, {}
    for st in stops:
        bands = t[st["dir"]][str(st["h"])]
        geoms = {f["minutes"]: shape(f["geometry"]).buffer(0) for f in bands}
        fills[st["key"]] = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"m": m}, "geometry": rnd(g.simplify(0.0002), 4)}
            for m, g in sorted(geoms.items())]}
        feats, acc = [], []
        for m in sorted(geoms):
            acc.append(geoms[m])
            edge = unary_union(acc).buffer(0.0008).buffer(-0.0008).boundary.simplify(0.0006)
            parts = [p for p in getattr(edge, "geoms", [edge]) if p.length > 0.04]     # skip tiny islands
            for p in parts:
                feats.append({"type": "Feature", "properties": {"m": m}, "geometry": rnd(p, 4)})
        lines[st["key"]] = {"type": "FeatureCollection", "features": feats}
    return {"stops": stops, "fills": fills, "lines": lines, "stats": traffic_stats(),
            "colors": {str(k): v for k, v in pcm.ISO_COLORS.items()}}


def ppsf():
    d = json.loads((ROOT / "data" / "price_per_sqft_bg.json").read_text())["bg"]
    bg = gpd.read_file(ROOT / "data" / "bg_region_rpz.geojson")[["GEOID", "geometry"]]
    bg = bg[bg["GEOID"].isin(d)]
    feats = []
    for gid, g in zip(bg["GEOID"], bg.geometry):
        o = d[gid]
        feats.append({"type": "Feature", "properties": {"v": o["ppsf"], "n": o["n"], "near": o["nearby"],
                                                        "house": o["house"], "condo": o["condo"]},
                      "geometry": rnd(g.simplify(0.00005))})
    return {"type": "FeatureCollection", "features": feats}


def parking():
    meta = json.loads((ROOT / "output" / "parking_surface.json").read_text())
    est = gpd.read_file(ROOT / "data" / "parking_photo_estimate.geojson")
    est = est.dissolve(by="UNITDESC", aggfunc={"seg_spaces": "first", "vehicles": "first", "photos": "first",
                                                "block_ratio": "first"}).reset_index()
    full = ((est["block_ratio"] >= pcm.FULL_RATIO) & (est["photos"] >= pcm.FULL_PHOTOS)
            & (est["seg_spaces"] >= pcm.FULL_SPACES))
    t = (est["block_ratio"].clip(upper=meta["cap"]) / meta["vmax"]).clip(0, 1)
    feats = [{"type": "Feature", "properties": {"t": round(float(tv), 3), "full": bool(f)},
              "geometry": rnd(g.simplify(0.00002))}
             for tv, f, g in zip(t, full, est.geometry)]
    (lat0, lon0), (lat1, lon1) = meta["bounds"]
    return {"type": "FeatureCollection", "features": feats}, {
        "corners": [[lon0, lat1], [lon1, lat1], [lon1, lat0], [lon0, lat0]], "stops": meta["stops"]}


def surface_tiles(out, zooms=range(9, 14)):
    """Cut the parking surface (one Web Mercator image) into XYZ map tiles, so it drapes over terrain."""
    import math
    from PIL import Image
    meta = json.loads((ROOT / "output" / "parking_surface.json").read_text())
    img = Image.open(ROOT / "output" / "parking_surface.png").convert("RGBA")
    (lat0, lon0), (lat1, lon1) = meta["bounds"]
    def merc(lat, lon):          # world fraction 0..1
        x = (lon + 180) / 360
        y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2
        return x, y
    x0, y0 = merc(lat1, lon0)    # top-left of the image
    x1, y1 = merc(lat0, lon1)    # bottom-right
    W, H = img.size
    shutil.rmtree(out, ignore_errors=True)
    n = 0
    for z in zooms:
        N = 2 ** z
        for tx in range(int(x0 * N), int(x1 * N) + 1):
            for ty in range(int(y0 * N), int(y1 * N) + 1):
                # this tile's corners in image pixels
                px0, py0 = (tx / N - x0) / (x1 - x0) * W, (ty / N - y0) / (y1 - y0) * H
                px1, py1 = ((tx + 1) / N - x0) / (x1 - x0) * W, ((ty + 1) / N - y0) / (y1 - y0) * H
                tile = img.transform((256, 256), Image.Transform.EXTENT, (px0, py0, px1, py1), Image.Resampling.BILINEAR)
                if tile.getextrema()[3][1] == 0:
                    continue                      # fully transparent: skip
                p = out / str(z) / str(tx)
                p.mkdir(parents=True, exist_ok=True)
                tile.save(p / f"{ty}.png", optimize=True)
                n += 1
    return n


def places():
    pts = [{"type": "Feature", "properties": {"name": n, "z": z, "k": k},
            "geometry": {"type": "Point", "coordinates": [lon, lat]}} for lat, lon, n, z, k in pcm.place_labels()]
    lines = [{"type": "Feature", "properties": {"k": k}, "geometry": g}
             for k, geoms in pcm.boundary_lines().items() for g in geoms]
    return ({"type": "FeatureCollection", "features": pts}, {"type": "FeatureCollection", "features": lines})


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tr = traffic()
    (OUT / "traffic.js").write_text("window.__lab_traffic = " + json.dumps(tr, separators=(",", ":")) + ";\n")
    print(f"traffic: {(OUT / 'traffic.js').stat().st_size / 1e6:.1f} MB, {len(tr['stops'])} stops")
    (OUT / "ppsf.js").write_text("window.__lab_ppsf = " + json.dumps(ppsf(), separators=(",", ":")) + ";\n")
    lines, surf = parking()
    (OUT / "parking.js").write_text("window.__lab_parking = " + json.dumps(lines, separators=(",", ":")) + ";\n")
    shutil.copy(ROOT / "output" / "parking_surface.png", OUT / "parking_surface.png")
    print(f"surface tiles: {surface_tiles(OUT / 'surface')}")
    for f in ("maplibre-gl.js", "maplibre-gl.css"):          # hosted with the page, not from a CDN
        shutil.copy(ROOT / "vendor" / f, OUT / f)
    pl, bl = places()
    labels = {"places": pl, "bounds": bl, "surface": surf, "dest": [pcm.DEST[1], pcm.DEST[0]],
              "cividis": pcm.CIVIDIS_5, "ppsf_breaks": [350, 450, 550, 700]}
    page = (ROOT / "style_lab.html").read_text().replace("__LABELS__", json.dumps(labels, separators=(",", ":")))
    (OUT / "index.html").write_text(page)
    for f in sorted(OUT.iterdir()):
        print(f"  {f.name}: {f.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
