"""
Smooth street-parking pressure surface for the map (from detect_parking_city.py's photo estimate).

Each photographed street segment (both sides of one block) has a value: cars seen in its street photos
per legal space. Single blocks are noisy, so each block first takes the median of the photographed
blocks within 200 m (detect_parking_city.py's "ratio"; robust to one-off outliers). That is then
blended into a continuous surface with a tight distance-weighted average (Gaussian, sigma 100 m,
cut off at 300 m): street-scale detail, without trusting any single block.
  - Faded where few photographed blocks are nearby (weak evidence).
  - Blank more than 200 m from any photographed block, and on water.
Grid is regular in Web Mercator (the map's projection), so it lines up as a Leaflet image overlay.

Writes output/parking_surface.png (RGBA) and output/parking_surface.json (bounds, color scale).
"""
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer
from shapely.geometry import box

ROOT = Path(__file__).parent
DATA, OUT = ROOT / "data", ROOT / "output"
CELL_M = 20            # ground meters per pixel
SIGMA_M = 100          # blending radius (values are already 200 m medians, so this can be tight)
CUTOFF_M = 300         # neighbors farther than this do not count
MASK_M = 200           # blank if no photographed block within this distance
CAP = 0.6              # cars per legal space above this (top ~10%) is mostly noise: driveways, lots in view
FULL_N = 2.0           # this many nearby blocks (weighted) = fully opaque
MAX_ALPHA = 0.7
# Light (easier) -> dark (harder): sequential, colorblind-safe, distinct from the blue commute layer
STOPS = ["#fff1a8", "#fdb863", "#f0703c", "#c2305a", "#6a1b6f"]


def kernel(radius_px, sigma_px=None):
    r = int(np.ceil(radius_px))
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    d2 = x * x + y * y
    k = np.exp(-d2 / (2 * sigma_px ** 2)) if sigma_px else np.ones_like(d2, float)
    k[d2 > radius_px ** 2] = 0
    return k


def convolve(a, k):
    """2-D convolution (same size) with FFT."""
    h, w = a.shape
    kh, kw = k.shape
    fh, fw = h + kh, w + kw
    out = np.fft.irfft2(np.fft.rfft2(a, (fh, fw)) * np.fft.rfft2(k, (fh, fw)), (fh, fw))
    return out[kh // 2:kh // 2 + h, kw // 2:kw // 2 + w]


def ramp(t):
    """t in [0, 1] -> RGB array, linear between STOPS."""
    rgb = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in STOPS], float)
    pos = np.clip(t, 0, 1) * (len(STOPS) - 1)
    i = np.minimum(pos.astype(int), len(STOPS) - 2)
    f = (pos - i)[..., None]
    return rgb[i] * (1 - f) + rgb[i + 1] * f


def main():
    est = gpd.read_file(DATA / "parking_photo_estimate.geojson")
    segs = est.dissolve(by="UNITDESC", aggfunc={"ratio": "first"}).reset_index().to_crs(3857)
    pts = segs.geometry.centroid
    vals = np.minimum(segs["ratio"].to_numpy(float), CAP)

    lat0 = 47.62
    scale = 1 / np.cos(np.radians(lat0))         # Web Mercator meters per ground meter
    cell = CELL_M * scale
    x0, y0, x1, y1 = segs.total_bounds
    pad = CUTOFF_M * scale
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    w, h = int(np.ceil((x1 - x0) / cell)), int(np.ceil((y1 - y0) / cell))
    col = ((pts.x - x0) / cell).astype(int).to_numpy()
    row = ((y1 - pts.y) / cell).astype(int).to_numpy()

    total, count = np.zeros((h, w)), np.zeros((h, w))
    np.add.at(total, (row, col), vals)
    np.add.at(count, (row, col), 1)

    g = kernel(CUTOFF_M / CELL_M, SIGMA_M / CELL_M)
    wsum = convolve(count, g)
    value = np.where(wsum > 1e-6, convolve(total, g) / np.maximum(wsum, 1e-6), 0)
    near = convolve(count, kernel(MASK_M / CELL_M)) > 0.5

    # Water: blank
    to_merc = Transformer.from_crs(4326, 3857, always_xy=True).transform
    water = gpd.read_file(DATA / "water_mask.geojson").to_crs(3857)
    water = water.clip(box(x0, y0, x1, y1))
    wimg = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(wimg)
    for geom in water.geometry:
        for poly in getattr(geom, "geoms", [geom]):
            if poly.geom_type != "Polygon":
                continue
            draw.polygon([((x - x0) / cell, (y1 - y) / cell) for x, y in poly.exterior.coords], fill=255)
            for hole in poly.interiors:
                draw.polygon([((x - x0) / cell, (y1 - y) / cell) for x, y in hole.coords], fill=0)
    on_land = np.array(wimg) == 0

    show = near & on_land & (wsum > 0.05)
    vmax = float(np.percentile(value[show & (wsum >= 1)], 95))
    rgb = ramp(value / vmax)
    alpha = MAX_ALPHA * np.clip(wsum / FULL_N, 0.2, 1.0) * show
    img = np.dstack([rgb, alpha * 255]).round().astype(np.uint8)
    Image.fromarray(img, "RGBA").save(OUT / "parking_surface.png", optimize=True)

    to_ll = Transformer.from_crs(3857, 4326, always_xy=True).transform
    (lon0, lat_s), (lon1, lat_n) = to_ll(x0, y0), to_ll(x1, y1)
    meta = {"bounds": [[lat_s, lon0], [lat_n, lon1]], "vmax": round(vmax, 3), "stops": STOPS,
            "cell_m": CELL_M, "sigma_m": SIGMA_M, "cutoff_m": CUTOFF_M, "mask_m": MASK_M, "cap": CAP}
    (OUT / "parking_surface.json").write_text(json.dumps(meta, indent=1))
    print(f"{w}x{h} px, {len(segs):,} blocks, color scale 0 to {vmax:.2f} cars per legal space, "
          f"{(OUT / 'parking_surface.png').stat().st_size / 1e3:.0f} kB")


if __name__ == "__main__":
    main()
