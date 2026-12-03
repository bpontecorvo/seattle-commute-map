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
import shapely
from shapely.geometry import GeometryCollection, mapping, shape
from shapely.ops import linemerge, unary_union

import plot_combined_map as pcm
from redesign import traffic_stats

ROOT = Path(__file__).parent
OUT = ROOT / "output" / "lab"


def rnd(geom, nd=5):
    return json.loads(json.dumps(mapping(geom)), parse_float=lambda v: round(float(v), nd))


_WATER = None


def water():
    global _WATER
    if _WATER is None:
        w = json.loads((ROOT / "data" / "water_mask.geojson").read_text())
        _WATER = unary_union([shape(f["geometry"]) for f in w["features"]]).buffer(0)
    return _WATER


def _polys(g):
    ps = [p for p in getattr(g, "geoms", [g]) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(ps) if ps else GeometryCollection()


def smooth_areas(cum, res=(0.0011, 0.00075), blur=1.4):
    """The look of the transit rings, for any rings: each 'within m minutes' area drawn on a ~90 m grid, blurred by
    about one cell and traced back at the halfway level. Edges stay where they were (within a cell or so); corners
    and stair-steps round off. The areas stay nested, since blurring keeps a smaller area's values below a larger one's."""
    from contourpy import contour_generator
    from PIL import Image, ImageDraw, ImageFilter
    from shapely.geometry import Polygon
    x0, y0, x1, y1 = unary_union(list(cum.values())).bounds
    pad = 8
    x0, y0, x1, y1 = x0 - pad * res[0], y0 - pad * res[1], x1 + pad * res[0], y1 + pad * res[1]
    W, H = int((x1 - x0) / res[0]) + 1, int((y1 - y0) / res[1]) + 1
    px = lambda c: [((x - x0) / res[0], (y1 - y) / res[1]) for x, y in c]
    xs, ys = x0 + np.arange(W) * res[0], y1 - np.arange(H) * res[1]
    out = {}
    for m, g in cum.items():
        img = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(img)
        for p in sorted(getattr(g, "geoms", [g]), key=lambda p: -p.area):
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            d.polygon(px(p.exterior.coords), fill=255)
            for h in p.interiors:
                d.polygon(px(h.coords), fill=0)
        z = np.asarray(img.filter(ImageFilter.GaussianBlur(blur)), dtype=np.float32) / 255
        filled = contour_generator(xs, ys, z, fill_type="OuterOffset").filled(0.5, 2.0)
        polys = []
        for pts, offs in zip(*filled):
            rings = [pts[a:b] for a, b in zip(offs[:-1], offs[1:])]
            poly = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 4]).buffer(0)
            if poly.area > 4 * res[0] * res[1]:
                polys.append(poly)
        out[m] = unary_union(polys).difference(water()) if polys else GeometryCollection()     # never over water
    return out


def ring_set(geoms, tol=0.0002, smooth=False):
    """Rings that fit together exactly: simplify the nested 'within m minutes' areas, then cut each ring as
    the difference of two of them, so neighbors share one edge (no slivers, no overlaps). Contour lines are
    the edges of the same areas (labeled with minutes); shorelines and the edge of the data get unlabeled lines (e=1)."""
    ms, G = sorted(geoms), 1e-5                          # everything on a ~1 m grid, so rounding can't break shapes
    raw = {m: unary_union([geoms[k].buffer(0) for k in ms if k <= m]) for m in ms}
    if smooth:
        raw = smooth_areas(raw)
    cum, prev = {}, None
    for m in ms:
        a = shapely.set_precision(raw[m].simplify(tol).buffer(0), G)
        if prev is not None:
            a = shapely.union(a, prev, grid_size=G)         # stays nested after simplifying
        cum[m] = prev = _polys(a)
    fills, lines, prev, drawn, outlines = [], [], None, [], []
    wat = water().buffer(0.0007)                          # ~60 m: shorelines don't get contour lines
    for i, m in enumerate(ms):
        ring = cum[m] if prev is None else _polys(shapely.difference(cum[m], prev, grid_size=G))
        prev = cum[m]
        if not ring.is_empty:
            fills.append({"type": "Feature", "properties": {"m": m}, "geometry": rnd(ring, 5)})
        edge = cum[m].boundary
        edge = (edge.intersection(cum[ms[i + 1]].buffer(-0.00005)) if i + 1 < len(ms) else edge).difference(wat)
        edge = linemerge([g for g in getattr(edge, "geoms", [edge]) if g.geom_type == "LineString"]) if not edge.is_empty else edge
        for p in getattr(edge, "geoms", [edge]):
            if p.geom_type == "LineString" and p.length > 0.01:
                lines.append({"type": "Feature", "properties": {"m": m}, "geometry": rnd(p, 5)})
                drawn.append(p)
        if not ring.is_empty:
            outlines.append(ring.boundary)
    # every other edge of the colored area (shorelines, the edge of the data) gets a line too, without a minutes label
    rest = unary_union(outlines).difference(unary_union(drawn).buffer(0.00002)) if outlines else GeometryCollection()
    rest = linemerge([g for g in getattr(rest, "geoms", [rest]) if g.geom_type == "LineString"]) if not rest.is_empty else rest
    for p in getattr(rest, "geoms", [rest]):
        if p.geom_type == "LineString" and p.length > 0.0005:
            lines.append({"type": "Feature", "properties": {"m": 0, "e": 1}, "geometry": rnd(p, 5)})
    return ({"type": "FeatureCollection", "features": fills}, {"type": "FeatureCollection", "features": lines})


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
        geoms = {f["minutes"]: shape(f["geometry"]) for f in bands}
        fills[st["key"]], lines[st["key"]] = ring_set(geoms, tol=0.0002, smooth=True)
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
