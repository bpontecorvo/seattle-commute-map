"""
Combined map: everything on one page.

Color layers (one at a time, each with its own legend):
    Block groups (40 km):  median household income, renter share, median home value, median gross rent
    ZIP codes (25 km):     typical home value, typical rent
Overlays (checkboxes):
    Permit parking zones (RPZ), street parking occupancy, bike isochrones, drive isochrones
Always visible:
    Commute Times key (isochrone colors)

Output: output/combined_map.html
"""

import base64
import csv
import html
import json
import math
import re
from pathlib import Path

import branca.colormap as cm
import folium
import folium.plugins
import geopandas as gpd
import numpy as np

from build_parking_surface import ramp as surface_ramp

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OUT = ROOT / "output" / "combined_map.html"
DEST = (47.6219275, -122.3434557)  # 333 Dexter Ave N
BG_RADIUS_KM = 40
MISSING = -500000000
ISO_COLORS = {20: "#08306b", 30: "#08519c", 40: "#2171b5", 50: "#4292c6", 60: "#6baed6", 70: "#9ecae1", 80: "#c6dbef", 90: "#deebf7"}
# Satellite basemap only: bright plasma ramp (near = yellow, far = purple), white outlines, lighter fill
# Street parking occupancy classes (% of legal spaces filled). SDOT aims for 70-85%.
PARK_LAYER = "How full (SDOT counts, 2014–19)"
PPSF_LAYER = "Price per sq ft (home sales)"
RENT_SIZE_LAYER = "Rent, adjusted for home size"
PARK_BREAKS = [50, 70, 85, 100]
PARK_COLORS = ["#1a9850", "#91cf60", "#fee08b", "#fc8d59", "#d73027"]
# Photo-based parking estimate (Seattle)
EST_LAYER = "Street parking pressure (street photos)"
EST_ZOOM = 16   # block lines appear from this zoom; below it, only the smooth surface
# "Usually full" blocks, drawn red at every zoom: strong evidence only
FULL_RATIO = 0.5    # at least 1 car seen per 2 legal spaces (about as many as a street photo can show)
FULL_PHOTOS = 2     # agreed on by the median of 2+ photos taken on different days
FULL_SPACES = 8     # small blocks excluded: 2 cars on a 4-space block is not evidence
FULL_COLOR = "#e3001b"
ISO_COLORS_SAT = {20: "#f0f921", 30: "#fdca26", 40: "#fb9f3a", 50: "#ed7953", 60: "#d8576b", 70: "#bd3786", 80: "#9c179e", 90: "#7201a8"}


def haversine_km(a, b):
    R = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    d = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(d))


CENSUS = ("U.S. Census Bureau, American Community Survey 5-year estimates (2020–2024), "
          "block groups; pulled from the Census API")
ZILLOW = "Zillow Research, ZIP-level public data (latest month: Sept 2026)"
LAYER_INFO = {
    "Household income": f"Household income of residents in each block group, shown in five classes (quantiles). Source: {CENSUS} (table B19013).",
    "Share of renters": f"Share of occupied homes that are rented, by block group, shown in fixed classes (0–20%, 20–40%, 40–60%, 60–80%, 80–100%). Source: {CENSUS} (table B25003).",
    "Median home value": f"Median value of owner-occupied homes, by block group, shown in five classes (quantiles). Source: {CENSUS} (table B25077). Self-reported by owners, so may lag the market.",
    "Median rent": f"Median monthly rent including utilities, by block group. Source: {CENSUS} (table B25064).",
    RENT_SIZE_LAYER: "Median rent adjusted for home size, so areas full of studios don't look cheap and areas of 3-bedroom houses don't look expensive. For each census tract, the median rent for each bedroom count (studio to 4 bedrooms) is compared with the median for that size across the region; the comparisons are averaged by how many rentals of each size the tract has, then shown as the rent of a typical 1-bedroom at that level. Hover for the actual medians by size. By census tract: the Census does not publish rent by bedrooms for block groups. Hatched: margins of error above 30%. Source: Census ACS 2020–2024 (tables B25031, B25042).",
    PPSF_LAYER: "Sale price per square foot of living area: the median of recent ordinary home sales (houses and condos) in each block group, so small cheap condos don't look like bargains. Sales from the last 3 years, adjusted to today's prices with a countywide monthly index. Block groups with fewer than 8 sales use the nearest sales within 1.5 km (hatched). Hover for houses and condos separately. King County only. Source: King County Assessor (sales, building and condo unit records).",
    "Typical home value by ZIP": f"Typical home value in each ZIP code (Zillow Home Value Index, all homes). Source: {ZILLOW}.",
    "Typical rent by ZIP": f"Typical monthly rent in each ZIP code (Zillow Observed Rent Index, all rentals). Source: {ZILLOW}.",
    "Permit parking zones (RPZ)": "Seattle Residential Parking Zone (RPZ) areas, where street parking is limited to permit holders. Source: City of Seattle Department of Transportation, Restricted Parking Zones dataset (City of Seattle ArcGIS open data).",
    PARK_LAYER: "How full on-street parking typically is on each side of each block: parked cars divided by legal spaces, averaged over the study hours (about 8 am to 10 pm). Green = easy to find a spot, red = usually full; over 100% means cars parked in unmarked or illegal space. Covers only the neighborhoods SDOT studied, mostly paid-parking areas, and the newest counts are from 2019. Typical values, not live. Source: City of Seattle SDOT Annual Parking Study (2014–2019) and SDOT Blockface layer (City of Seattle open data).",
    EST_LAYER: "How hard street parking tends to be, as a smooth neighborhood-scale surface. Measure: cars seen in Mapillary street photos per legal space (SDOT Blockface), using Mapillary's automatic car detection, up to 3 photos per block, mostly daytime photos from 2019 to 2025. Background: each block takes the median of photographed blocks within 200 m (one block's photos are too noisy alone), blended into a continuous surface over about 100 m. Faded = few photographed blocks nearby; blank = no photographed block within 200 m, or water. Red streets = usually full: at least 1 car seen per 2 legal spaces in the median of 2 or more photos on different days, on blocks with 8+ legal spaces (about as packed as a street photo can show). Darker = more cars per space compared with the rest of the area; it is a relative measure, not a count of open spaces, and not live. Zoom in to street level to see each block's own numbers. Outside Seattle (Shoreline and Kenmore to Burien and Renton, east to Bellevue, Kirkland and Redmond) there is no count of legal spaces, so they are estimated from OpenStreetMap street length, calibrated on Seattle's counted blocks; suburban main roads are left out unless OpenStreetMap tags them with parking. Suburban values are rougher. Source: Mapillary images and detections (CC BY-SA); City of Seattle SDOT Blockface; OpenStreetMap.",
    "Bike to work": "How long it takes to bike to the work pin. Drag the pin or use Set work location to move it. Default pin (333 Dexter Ave N): 20–90 min, OpenRouteService. Moved pin: 20–60 min, calculated in your browser with the public Valhalla server. Both use OpenStreetMap roads.",
    "Drive time": "How long it takes to drive between home and the work pin. The Drive traffic slider sets the time of day: mornings show driving to work, arriving by that hour; afternoons and evenings show driving home, leaving work then (typical weekday traffic, TomTom historic data); None = empty roads. Default pin (333 Dexter Ave N): 20–90 min, empty roads from OpenRouteService. Drag the pin or use Set work location to move it: the moved pin's empty-road times are calculated in your browser with the public Valhalla server (up to 60 min), and its traffic times are approximate: slowed by as much as traffic slows trips from 333 Dexter at that hour. Both use OpenStreetMap roads.",
}

def iso_band_text(mins, prev):
    """Tooltip for one travel-time band: the ring between the previous band and this one."""
    span = f"{prev}–{mins} min" if prev else f"0–{mins} min"
    return f"{span} to the work pin. Each band shows only its own ring."

def clip_domain(values):
    ordered = sorted(values)
    return ordered[int(0.10 * (len(ordered) - 1))], ordered[int(0.90 * (len(ordered) - 1))]


def legend_html(legend_id, name, fmt, colors, lo, hi):
    gradient = ", ".join(colors)
    info = html.escape(LAYER_INFO.get(name, ""), quote=True)
    return f"""
    <div id="{legend_id}" class="map-legend color-legend">
      <b class="legend-title" title="{info}">{name}</b>
      <div class="grad" style="background:linear-gradient(to right, {gradient});"></div>
      <div class="grad-labels"><span>{fmt.format(lo)}</span><span>{fmt.format(hi)}</span></div>
      <div class="legend-note">Colors stretch across the 10th–90th percentile.</div>
    </div>
    """


def nice_street(desc):
    """SDOT 'NW 70TH ST BETWEEN 17TH AVE NW AND 18TH AVE NW' -> 'NW 70th St between 17th Ave NW and 18th Ave NW'."""
    desc = str(desc or "")
    if "(OSM block" in desc:                    # suburbs: 'NE 8th St, Bellevue (OSM block 123-45)'
        return desc.split(" (OSM block")[0]
    t = desc.title().replace(" Between ", " between ").replace(" And ", " and ")
    t = re.sub(r"\b(\d+)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), t)
    return re.sub(r"\b(Nw|Ne|Sw|Se|N|S|E|W)\b", lambda m: m.group(1).upper(), t)


def parking_color(occ):
    for brk, color in zip(PARK_BREAKS, PARK_COLORS):
        if occ < brk:
            return color
    return PARK_COLORS[-1]


def parking_tip(p):
    """Tooltip for one blockface of the parking study."""
    area = re.sub(r"\s*-?\s*(Weekday|Weekend|Saturday|Sunday|Event.*|20\d\d.*)$", "", str(p["study_area"])).strip()
    street = html.escape(nice_street(p["street"]))
    parts = [f"<b>{street}</b> ({html.escape(str(p['side']))} side)",
             f"{html.escape(area)} · {p['year']} study · {p['spaces']} spaces",
             f"<b>Typically {p['occ']}% full</b>"]
    if p.get("occ_day") is not None and p.get("occ_eve") is not None:
        parts.append(f"Daytime {p['occ_day']}% · Evening (5 pm+) {p['occ_eve']}%")
    return "<br>".join(parts)


def parking_legend_html():
    labels = ["under 50%", "50–70%", "70–85%", "85–100%", "over 100%"]
    items = "".join(f'<div class="cls"><div class="sw" style="background:{c};"></div><div class="lbl">{l}</div></div>'
                    for c, l in zip(PARK_COLORS, labels))
    info = html.escape(LAYER_INFO[PARK_LAYER], quote=True)
    return f"""
    <div id="park_legend" class="map-legend park-legend">
      <b class="legend-title" title="{info}">{PARK_LAYER}</b>
      <div class="cls-row">{items}</div>
      <div class="legend-note">Typical share of spaces filled (SDOT counts, 2014–2019). Not live.</div>
    </div>
    """


def estimate_tip(p):
    """Street-level hover: this block's own evidence, in plain numbers."""
    street = html.escape(nice_street(p.get("UNITDESC")))
    n = int(p.get("photos") or 0)
    est = bool(p.get("estimated"))
    spaces = f"about {p['seg_spaces']} spaces (estimated from street length)" if est else f"{p['seg_spaces']} legal spaces"
    return (f"<b>{street}</b><br>"
            f"{p['vehicles']:.0f} cars seen (median of {n} photo{'s' if n != 1 else ''}) · {spaces}<br>"
            f"= {p['block_ratio']:.2f} cars per {'space' if est else 'legal space'}<br>"
            f"<span style='color:#5b6672'>Latest photo {p.get('latest')} · {p.get('offhours', 0)} of {n} evening/early-morning</span>")


def estimate_legend_html(meta, n_full):
    grad = ", ".join(meta["stops"])
    info = html.escape(LAYER_INFO[EST_LAYER], quote=True)
    return f"""
    <div id="est_legend" class="map-legend est-legend">
      <b class="legend-title" title="{info}">Street parking pressure</b>
      <div class="cov-row"><span class="ln" style="background:{FULL_COLOR};height:4px;"></span>Usually full ({n_full:,} blocks): packed in 2+ photos</div>
      <div class="grad" style="background:linear-gradient(to right, {grad});"></div>
      <div class="grad-labels"><span>Easier</span><span>Harder</span></div>
      <div class="legend-note">Background: cars seen per space nearby (0 to {meta['vmax']:.2f}+), compared with the rest of the area. Seattle plus close-in suburbs (suburban spaces estimated).
        Faded = few photos nearby. Mostly daytime; not live. Zoom in for each block.</div>
    </div>
    """


def iso_key_html():
    times = sorted(ISO_COLORS)
    rows = "".join(
        f'<div class="iso-row" data-min="{m}" title="{html.escape(iso_band_text(m, times[i - 1] if i else 0), quote=True)}">'
        f'<span class="swatch" style="background:{ISO_COLORS[m]};"></span>{m}</div>'
        for i, m in enumerate(times)
    )
    title_text = html.escape(
        "Travel time between home and the work pin, by bike or car. Drag the pin to move it.", quote=True)
    return (
        '<div id="iso_legend" class="map-legend iso-key">'
        f'<b class="iso-title" title="{title_text}"><span class="iso-title-text">Drive time</span> <span class="unit">minutes</span></b>'
        f'<div class="iso-rows">{rows}</div></div>'
    )


def cv_unreliable(est, moe):
    """ACS margins are 90% confidence: standard error = MOE / 1.645. Unreliable if CV > 30%."""
    if est is None or moe is None or est == 0:
        return True
    return abs((moe / 1.645) / est) > 0.30


def share_unreliable(num, num_moe, den, den_moe):
    """Standard error of a ratio (ACS formula), then the coefficient of variation of the share."""
    if not den or num is None or num_moe is None or den_moe is None or num == 0:
        return True
    p = num / den
    se_n, se_d = num_moe / 1.645, den_moe / 1.645
    inner = se_n ** 2 - p ** 2 * se_d ** 2
    se_p = math.sqrt(inner if inner > 0 else se_n ** 2 + p ** 2 * se_d ** 2) / den
    return (se_p / p) > 0.30


def rent_by_size(bgs):
    """Size-adjusted rent by census tract: ({tract: 1-bedroom-equivalent rent}, {tract: tooltip}, {tract: unreliable},
    {tract: geometry}), or None if data/acs_tract_rent_bedrooms.json is missing."""
    path = DATA / "acs_tract_rent_bedrooms.json"
    if not path.exists():
        return None
    rows = json.loads(path.read_text())
    h, body = rows[0], rows[1:]
    sizes = ["studio", "1 bed", "2 bed", "3 bed", "4 bed"]
    def num(r, col):
        v = r[h.index(col)]
        return float(v) if v not in (None, "") and float(v) > MISSING else None
    tracts = set(bgs["GEOID"].str[:11])
    data = {}
    for r in body:
        t = r[h.index("state")] + r[h.index("county")] + r[h.index("tract")]
        if t not in tracts:
            continue
        data[t] = [(num(r, f"B25031_00{i + 2}E"), num(r, f"B25031_00{i + 2}M"), num(r, f"B25042_0{i + 10}E") or 0)
                   for i in range(len(sizes))]
    region = [float(np.median([d[i][0] for d in data.values() if d[i][0]])) for i in range(len(sizes))]
    vals, tips, flags = {}, {}, {}
    for t, d in data.items():
        use = [(i, med, moe, n) for i, (med, moe, n) in enumerate(d) if med and n > 0]
        w = sum(n for *_, n in use)
        if not use or w < 30:
            continue
        idx = sum(n * med / region[i] for i, med, _, n in use) / w
        vals[t] = idx * region[1]
        cv = sum(n * ((moe or 0) / 1.645 / med) for i, med, moe, n in use) / w
        capped = any(med >= 3501 for _, med, _, _ in use)      # Census reports rents above $3,500 as "$3,500+"
        flags[t] = cv > 0.30 or capped
        actual = " · ".join(f"{sizes[i]} " + ("$3,500+" if med >= 3501 else f"${med:,.0f}") for i, med, _, n in use)
        name = f"Census tract {int(t[5:9])}" + (f".{t[9:]}" if t[9:] != "00" else "")
        tips[t] = (f"{name}: ${vals[t]:,.0f}/mo for a typical 1-bedroom at this area's level "
                   f"({(idx - 1) * 100:+.0f}% vs region)<br>Actual medians: {actual}"
                   + ("<br>At least this much: the Census caps rents at $3,500+" if capped else "")
                   + ("<br>Less reliable: large margins of error" if cv > 0.30 else ""))
    g = bgs.assign(tract=bgs["GEOID"].str[:11])
    g = g[g["tract"].isin(vals)].dissolve(by="tract")
    geoms = {t: geom.simplify(0.0001).__geo_interface__ for t, geom in zip(g.index, g.geometry)}
    return vals, tips, flags, geoms


def load_bg_acs():
    rows = json.loads((DATA / "acs_bg_region.json").read_text())
    header, body = rows[0], rows[1:]
    idx = {n: i for i, n in enumerate(header)}
    out = {}
    for r in body:
        geoid = r[idx["state"]] + r[idx["county"]] + r[idx["tract"]] + r[idx["block group"]]

        def num(col):
            v = float(r[idx[col]])
            return None if v <= MISSING else v

        occ, ren = num("B25003_001E"), num("B25003_003E")
        occ_m, ren_m = num("B25003_001M"), num("B25003_003M")
        inc, inc_m = num("B19013_001E"), num("B19013_001M")
        hv, hv_m = num("B25077_001E"), num("B25077_001M")
        rent, rent_m = num("B25064_001E"), num("B25064_001M")
        share = (ren / occ) if (occ and ren is not None) else None
        out[geoid] = {
            "income": inc,
            "renter_share": share * 100 if share is not None else None,
            "home_value": hv,
            "rent": rent,
            "name": r[idx["NAME"]].split(";")[0],
            "unreliable": {
                "income": cv_unreliable(inc, inc_m),
                "renter_share": share_unreliable(ren, ren_m, occ, occ_m),
                "home_value": cv_unreliable(hv, hv_m),
                "rent": cv_unreliable(rent, rent_m),
            },
        }
    return out


import bisect
import numpy as np

# Perceptually uniform, colorblind-safe ramps (5 classes each)
CIVIDIS_5 = ["#00204d", "#414d6b", "#7c7b78", "#bcaf6f", "#ffea46"]   # cost layers (home value, rent)
VIRIDIS_5 = ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]   # income
ORANGE_5 = ["#fdd0a2", "#fdae6b", "#fd8d3c", "#e6550d", "#a63603"]    # renter share


def short_value(v, kind):
    """Compact label for legend breaks: $473k, $1.4M, 40%."""
    if kind == "pct":
        return f"{v:.0f}%"
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e4:
        return f"${v / 1e3:.0f}k"
    if v >= 1e3:
        return f"${v / 1e3:.1f}k"
    return f"${v:.0f}"


def classed_layer(name, values, fmt, colors, breaks, geoms, show, kind, label_of, flags=None, hatch=False, tip_of=None):
    """Discrete choropleth: each block group gets one of len(colors) classes separated by breaks.
    Block groups flagged unreliable (flags[key] True) are hatched in their class color."""
    group = folium.FeatureGroup(name=name, show=show)
    flags = flags or {}
    feats = []
    for key, v in values.items():
        if key not in geoms:
            continue
        cls = bisect.bisect_right(breaks, v)
        unreliable = bool(flags.get(key))
        fill = f"url(#hatch-{colors[cls][1:]})" if (hatch and unreliable) else colors[cls]
        tip = f"{label_of(key)}: {fmt.format(v)}"
        if tip_of:
            tip = tip_of(key, v)
        elif unreliable:
            tip += " (less reliable: margin of error above 30% of the estimate)"
        feats.append({"type": "Feature", "id": str(key), "properties": {"tip": tip, "fill": fill, "v": round(float(v), 3)}, "geometry": geoms[key]})
    one_layer(feats, 0.85, "ov-bg").add_to(group)
    return group


def one_layer(feats, opacity, cls):
    """All areas of a choropleth as one GeoJSON layer (much smaller page than one layer per area)."""
    return folium.GeoJson(
        {"type": "FeatureCollection", "features": feats},
        style_function=lambda f: {"fillColor": f["properties"]["fill"], "color": "#333", "weight": 0.5,
                                  "fillOpacity": opacity, "className": cls},
        highlight_function=lambda _: {"weight": 2.5, "color": "#000"},
        tooltip=folium.GeoJsonTooltip(fields=["tip"], labels=False, sticky=True),
    )


def class_legend_html(legend_id, name, colors, breaks, kind, note=""):
    """Horizontal class legend: one swatch per class, with its range under it."""
    edges = [None] + list(breaks) + [None]
    items = []
    for i, c in enumerate(colors):
        if i == 0:
            rng = f"under {short_value(breaks[0], kind)}"
        elif i == len(colors) - 1:
            rng = f"{short_value(breaks[-1], kind)}+"
        else:
            rng = f"{short_value(breaks[i - 1], kind)}–{short_value(breaks[i], kind)}"
        items.append(f'<div class="cls"><div class="sw" style="background:{c};"></div><div class="lbl">{rng}</div></div>')
    info = html.escape(LAYER_INFO.get(name, ""), quote=True)
    return f"""
    <div id="{legend_id}" class="map-legend color-legend">
      <b class="legend-title" title="{info}">{name}</b>
      <div class="cls-row">{"".join(items)}</div>
      <div class="legend-note">{note}</div>
    </div>
    """


def color_layer(name, values, fmt, colors, geoms, show, tooltip_extra=None):
    """values: {zip_or_geoid: float}; geoms: {id: GeoJSON geometry dict}. Returns (group, lo, hi)."""
    lo, hi = clip_domain(list(values.values()))
    cmap = cm.LinearColormap(colors, vmin=lo, vmax=hi)
    group = folium.FeatureGroup(name=name, show=show)
    feats = []
    for key, v in values.items():
        if key not in geoms:
            continue
        fill = cmap(min(max(v, lo), hi))
        tip = f"{key}: {fmt.format(v)}"
        if tooltip_extra:
            tip = tooltip_extra(key, v, fmt)
        feats.append({"type": "Feature", "id": str(key), "properties": {"tip": tip, "fill": fill, "v": round(float(v), 3)}, "geometry": geoms[key]})
    one_layer(feats, 0.7, "ov-zip").add_to(group)
    return group, lo, hi


def hatch_svg(colors):
    """SVG patterns: each class color with dark diagonal lines, used for unreliable block groups."""
    pats = "".join(
        f'<pattern id="hatch-{c[1:]}" patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">'
        f'<rect width="6" height="6" fill="{c}"/>'
        f'<line x1="0" y1="0" x2="0" y2="6" stroke="#222" stroke-width="2" stroke-opacity="0.6"/></pattern>'
        for c in colors)
    return f'<svg width="0" height="0" style="position:absolute"><defs>{pats}</defs></svg>'


ESRI_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/"
ESRI_ATTR = "Tiles © Esri — Esri, HERE, Garmin, USGS, NGA, EPA, NPS"
# Each basemap: list of (service path, is_label_layer, opacity). Label layers sit above the data (markerPane), click-through.
BASEMAPS = {
    # Place names come from our own label layer (add_place_labels): cities and neighborhoods only
    "light": [("Canvas/World_Light_Gray_Base", False, 1.0)],
    "topo": [("World_Topo_Map", False, 1.0), ("Reference/World_Reference_Overlay", True, 1.0)],
    "relief": [("World_Topo_Map", False, 1.0), ("World_Shaded_Relief", False, 0.35),
               ("Reference/World_Reference_Overlay", True, 1.0)],
    "dark": [("Canvas/World_Dark_Gray_Base", False, 1.0), ("Canvas/World_Dark_Gray_Reference", True, 1.0)],
    "imagery": [("World_Imagery", False, 1.0), ("Reference/World_Boundaries_and_Places", True, 0.9)],
}


def add_basemap(m, key):
    """Add the chosen basemap. Base tiles go in the tile pane; label layers go above the data, click-through."""
    layers = []
    for path, is_label, opacity in BASEMAPS[key]:
        url = f"{ESRI_TILES}{path}/MapServer/tile/{{z}}/{{y}}/{{x}}"
        if is_label:
            layer = folium.TileLayer(tiles=url, attr="Labels © Esri", name="Place names", control=False,
                                     pane="markerPane", className="labels-ref", opacity=opacity,
                                     max_native_zoom=16, max_zoom=19)
        else:
            layer = folium.TileLayer(tiles=url, attr=ESRI_ATTR, name="Base map", control=False, opacity=opacity,
                                     max_native_zoom=16, max_zoom=19)
        layer.add_to(m)
        layers.append(layer)
    m.get_root().header.add_child(folium.Element("<style>.labels-ref { pointer-events: none; }</style>"))
    return layers


SAT_SWITCH_JS = """
window.addEventListener('load', function() {
  var map = __MAP__;
  var mapLayers = [__DEFAULT_LAYERS__];
  var ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/';
  var sat = L.tileLayer(ESRI + 'World_Imagery/MapServer/tile/{z}/{y}/{x}',
                        {attribution: 'Imagery © Esri, Maxar, Earthstar Geographics'});
  var satLabels = L.tileLayer(ESRI + 'Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
                              {pane: 'markerPane', className: 'labels-ref', opacity: 0.9, maxNativeZoom: 16, maxZoom: 19});
  var KEY = 'basemapChoice';
  var buttons = {};
  var bike = __BIKE__, drive = __DRIVE__;
  var PALETTES = {map: __ISO_MAP__, sat: __ISO_SAT__};
  var mode = 'map';

  // One place that decides how a commute ring looks on the current basemap
  window.isoStyleFor = function(mins) {
    if (mode === 'sat') {
      return {fillColor: PALETTES.sat[mins], color: '#ffffff', weight: 1.2, opacity: 0.9, fillOpacity: 0.35};
    }
    return {fillColor: PALETTES.map[mins], color: '#1b1b1b', weight: 0.8, opacity: 1, fillOpacity: 0.5};
  };
  function applyTo(l) {
    if (l.feature && l.feature.properties && l.feature.properties.minutes != null) {
      l.setStyle(window.isoStyleFor(l.feature.properties.minutes)); return;
    }
    if (l.options && l.options.mins != null) { l.setStyle(window.isoStyleFor(l.options.mins)); return; }
    if (l.eachLayer) l.eachLayer(applyTo);
  }
  window.restyleIsochrones = function() {
    map.getPane('overlayPane').style.setProperty('--iso-base', mode === 'sat' ? '0.35' : '0.5');
    [bike, drive].forEach(function(g) { g.eachLayer(applyTo); });
    document.querySelectorAll('#iso_legend .iso-row').forEach(function(r) {
      var sw = r.querySelector('.swatch');
      if (sw) sw.style.background = PALETTES[mode][r.getAttribute('data-min')];
    });
  };

  function use(next) {
    mode = next;
    if (mode === 'sat') {
      mapLayers.forEach(function(l) { if (map.hasLayer(l)) map.removeLayer(l); });
      sat.addTo(map);
    } else {
      if (map.hasLayer(sat)) map.removeLayer(sat);
      mapLayers.forEach(function(l) { if (!map.hasLayer(l)) l.addTo(map); });
    }
    map.getContainer().classList.toggle('sat-mode', mode === 'sat');
    buttons.map.classList.toggle('on', mode !== 'sat');
    buttons.sat.classList.toggle('on', mode === 'sat');
    window.restyleIsochrones();
    try { localStorage.setItem(KEY, mode); } catch (e) {}
  }

  var Switch = L.Control.extend({
    options: {position: 'topleft'},
    onAdd: function() {
      var div = L.DomUtil.create('div', 'bm-switch');
      [['map', 'Map'], ['sat', 'Satellite']].forEach(function(pair) {
        var b = L.DomUtil.create('button', '', div);
        b.type = 'button'; b.textContent = pair[1];
        b.addEventListener('click', function() { use(pair[0]); });
        buttons[pair[0]] = b;
      });
      L.DomEvent.disableClickPropagation(div);
      return div;
    }
  });
  map.addControl(new Switch());

  // Layer opacity slider (under the basemap switch): fades all data layers in the overlay pane.
  // Place labels and the work marker live in other panes, so they stay crisp.
  var OPACITY_KEY = 'layerOpacity';
  var Opacity = L.Control.extend({
    options: {position: 'topleft'},
    onAdd: function() {
      var div = L.DomUtil.create('div', 'opacity-ctl');
      var label = L.DomUtil.create('label', '', div);
      label.textContent = 'Layer opacity';
      var slider = L.DomUtil.create('input', '', div);
      slider.type = 'range'; slider.min = '10'; slider.max = '200'; slider.step = '5';
      var saved = 100;
      try { saved = parseInt(localStorage.getItem(OPACITY_KEY) || '100', 10); } catch (e) {}
      slider.value = String(saved);
      var ends = L.DomUtil.create('div', 'opacity-ends', div);
      ends.innerHTML = '<span>Lighter</span><span>Darker</span>';
      function apply(v) {
        var pane = map.getPane('overlayPane');
        if (v <= 100) {                       // fade everything
          pane.style.opacity = String(v / 100);
          pane.classList.remove('boost');
        } else {                              // make fills more solid
          pane.style.opacity = '1';
          pane.classList.add('boost');
          pane.style.setProperty('--boost', String(v / 100));
        }
        try { localStorage.setItem(OPACITY_KEY, String(v)); } catch (e) {}
      }
      slider.addEventListener('input', function() { apply(parseInt(slider.value, 10)); });
      apply(saved);
      L.DomEvent.disableClickPropagation(div);
      L.DomEvent.disableScrollPropagation(div);
      return div;
    }
  });
  map.addControl(new Opacity());
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) {}
  use(saved === 'sat' ? 'sat' : 'map');
});
"""

SAT_SWITCH_CSS = """
<style>
  .bm-switch { display: flex; background: #fff; border-radius: 4px; overflow: hidden;
    box-shadow: 0 1px 4px rgba(0,0,0,.3); }
  .bm-switch button { border: none; background: #fff; color: #222; padding: 5px 10px; font: 12px var(--ui-font); cursor: pointer; }
  .bm-switch button + button { border-left: 1px solid #ccc; }
  .bm-switch button.on { background: #2b5c8a; color: #fff; }
  .opacity-ctl { background: #fff; border-radius: 4px; padding: 4px 8px; box-shadow: 0 1px 4px rgba(0,0,0,.3);
    font: 11px var(--ui-font); color: #222; display: flex; flex-direction: column; gap: 2px; }
  .opacity-ctl input { width: 120px; margin: 0; }
  .opacity-ends { display: flex; justify-content: space-between; font-size: 9px; color: #666; }
  /* Above 100%: raise each layer's fill opacity from its normal level, up to fully solid */
  .leaflet-overlay-pane.boost path.ov-bg  { fill-opacity: min(1, calc(0.85 * var(--boost))); }
  .leaflet-overlay-pane.boost path.ov-zip { fill-opacity: min(1, calc(0.7 * var(--boost))); }
  .leaflet-overlay-pane.boost path.ov-iso { fill-opacity: min(1, calc(var(--iso-base, 0.5) * var(--boost))); }
  .leaflet-overlay-pane.boost path.ov-rpz { fill-opacity: min(1, calc(0.25 * var(--boost))); }
</style>
"""


def add_satellite_switch(m, base_layers, bike_name, drive_name):
    """Map | Satellite switch inside the map (top-left, under the zoom buttons). Choice saved in the browser."""
    js = (SAT_SWITCH_JS.replace("__MAP__", m.get_name())
          .replace("__DEFAULT_LAYERS__", ", ".join(l.get_name() for l in base_layers))
          .replace("__BIKE__", bike_name).replace("__DRIVE__", drive_name)
          .replace("__ISO_MAP__", json.dumps({str(k): v for k, v in ISO_COLORS.items()}))
          .replace("__ISO_SAT__", json.dumps({str(k): v for k, v in ISO_COLORS_SAT.items()})))
    m.get_root().script.add_child(folium.Element(js))
    m.get_root().header.add_child(folium.Element(SAT_SWITCH_CSS))


PLACES_OSM = DATA / "places_osm" / "places.json"
# Smallest zoom at which each kind of place is labeled (OpenStreetMap place tags)
PLACE_ZOOM = {"big": 8, "city": 8, "town": 9.5, "village": 11, "suburb": 11, "quarter": 12.5, "neighbourhood": 13}
PLACE_SKIP = ("Campus", "Greek Row")      # UW campus sections, not neighborhoods
NMA = DATA / "neighborhoods"              # City of Seattle Neighborhood Map Atlas (districts and neighborhoods)
TIGER_PLACES = DATA / "places" / "tl_2024_53_place.zip"
REGION = (-123.4, 46.85, -120.9, 48.6)    # lon0, lat0, lon1, lat1: the area the drive rings cover
DISTRICT_ZOOM, HOOD_ZOOM, CITY_LINE_ZOOM = 11, 12.5, 9


def seattle_hoods():
    """(districts, neighborhoods) GeoDataFrames in lon/lat, or (None, None) if not downloaded."""
    main, sub = NMA / "seattle_nma_main.geojson", NMA / "seattle_nma_sub.geojson"
    if not (main.exists() and sub.exists()):
        return None, None
    return gpd.read_file(main).to_crs(4326), gpd.read_file(sub).to_crs(4326)


def place_labels():
    """Cities and neighborhoods to label: [lat, lon, name, min zoom, kind]. Ordered most important first.
    Inside Seattle: the city's official districts and neighborhoods. Elsewhere: OpenStreetMap place names."""
    if not PLACES_OSM.exists():
        return []
    districts, hoods = seattle_hoods()
    seattle = districts.union_all() if districts is not None else None
    rows = []
    if districts is not None:
        for g, rank in ((districts, DISTRICT_ZOOM), (hoods, HOOD_ZOOM)):
            col = "S_HOOD" if "S_HOOD" in g.columns else "L_HOOD"
            for name, geom, big in zip(g[col], g.geometry, g.get("L_HOOD", g[col])):
                if rank == HOOD_ZOOM and name == big:      # same name as its district: one label is enough
                    continue
                pt = geom.representative_point()
                rows.append((rank, -geom.area * 1e6, round(pt.y, 5), round(pt.x, 5), name,
                             "district" if rank == DISTRICT_ZOOM else "hood"))
    from shapely.geometry import Point
    for e in json.loads(PLACES_OSM.read_text())["elements"]:
        t = e["tags"]
        name, kind = t.get("name"), t["place"]
        if not name or any(w in name for w in PLACE_SKIP):
            continue
        if seattle is not None and kind not in ("city",) and seattle.contains(Point(e["lon"], e["lat"])):
            continue
        try:
            pop = int(str(t.get("population", "0")).replace(",", ""))
        except ValueError:
            pop = 0
        if kind in ("city", "town") and pop >= 50000:
            kind = "big"
        rows.append((PLACE_ZOOM[kind], -pop, round(e["lat"], 5), round(e["lon"], 5), name,
                     "city" if kind in ("big", "city", "town") else "town" if kind == "village" else "hood"))
    rows.sort()
    return [[lat, lon, name, z, k] for z, _, lat, lon, name, k in rows]


def boundary_lines():
    """Outlines: incorporated city limits (Census), Seattle districts and neighborhoods (City of Seattle)."""
    from shapely.geometry import box, mapping
    def simple(gdf, meters):
        g = gpd.GeoSeries(gdf.geometry.to_crs(32610).boundary.simplify(meters), crs=32610).to_crs(4326)
        return [json.loads(json.dumps(mapping(x)), parse_float=lambda v: round(float(v), 5)) for x in g if not x.is_empty]
    out = {}
    if TIGER_PLACES.exists():
        pl = gpd.read_file(f"zip://{TIGER_PLACES}").to_crs(4326)
        pl = pl[(pl["FUNCSTAT"] == "A") & pl.intersects(box(*REGION))]      # active city governments, not CDPs
        out["city"] = simple(pl, 30)
    districts, hoods = seattle_hoods()
    if districts is not None:
        out["district"] = simple(districts, 10)
        out["hood"] = simple(hoods, 10)
    return out


PLACE_JS = """
window.addEventListener('load', function() {
  var map = __MAP__;
  var PLACES = __PLACES__;          // [lat, lon, name, min zoom, kind], most important first
  map.createPane('placeLabels');
  var pane = map.getPane('placeLabels');
  pane.style.zIndex = 450; pane.style.pointerEvents = 'none';   // above the data, below the work pin
  var labels = PLACES.map(function(p) {
    var m = L.marker([p[0], p[1]], {pane: 'placeLabels', interactive: false, keyboard: false,
      icon: L.divIcon({className: 'pl pl-' + p[4], html: '<span>' + p[2] + '</span>', iconSize: null})});
    m.minZoom = p[3]; m.kind = p[4]; m.text = p[2];
    return m;
  });
  map.createPane('placeLines');
  var lp = map.getPane('placeLines');
  lp.style.zIndex = 445; lp.style.pointerEvents = 'none';
  var LINES = __LINES__;
  var LINE_ZOOM = {city: __CITY_Z__, district: __DISTRICT_Z__, hood: __HOOD_Z__};
  var lineLayers = {};
  Object.keys(LINES).forEach(function(k) {
    lineLayers[k] = L.geoJSON({type: 'GeometryCollection', geometries: LINES[k]},
      {pane: 'placeLines', interactive: false, className: 'bl bl-' + k, style: function() { return {}; }});
  });
  function refreshLines() {
    var z = map.getZoom();
    Object.keys(lineLayers).forEach(function(k) {
      var on = z >= LINE_ZOOM[k];
      if (on && !map.hasLayer(lineLayers[k])) lineLayers[k].addTo(map);
      if (!on && map.hasLayer(lineLayers[k])) map.removeLayer(lineLayers[k]);
    });
  }
  // Street names only when zoomed far in (Esri label tiles; the gray map's own names, white on satellite)
  var STREET_ZOOM = 16;
  map.createPane('streetNames');
  map.getPane('streetNames').style.zIndex = 440; map.getPane('streetNames').style.pointerEvents = 'none';
  var ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services/';
  var streets = {
    map: L.tileLayer(ESRI + 'Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}',
                     {pane: 'streetNames', minZoom: STREET_ZOOM, maxNativeZoom: 16, maxZoom: 19, attribution: 'Street names © Esri'}),
    sat: L.tileLayer(ESRI + 'Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}',
                     {pane: 'streetNames', minZoom: STREET_ZOOM, maxNativeZoom: 19, maxZoom: 19, attribution: 'Street names © Esri'})
  };
  function refreshStreets() {
    var want = map.getZoom() >= STREET_ZOOM ? (map.getContainer().classList.contains('sat-mode') ? 'sat' : 'map') : null;
    Object.keys(streets).forEach(function(k) {
      if (k === want && !map.hasLayer(streets[k])) streets[k].addTo(map);
      if (k !== want && map.hasLayer(streets[k])) map.removeLayer(streets[k]);
    });
  }
  new MutationObserver(refreshStreets).observe(map.getContainer(), {attributes: true, attributeFilter: ['class']});
  var group = L.layerGroup().addTo(map);
  // Show places allowed at this zoom; skip any that would overlap a more important one already shown
  function refresh() {
    var z = map.getZoom(), boxes = [];
    group.clearLayers();
    labels.forEach(function(m) {
      if (z < m.minZoom) return;
      var pt = map.latLngToLayerPoint(m.getLatLng());
      var w = m.text.length * (m.kind === 'city' ? 7.6 : m.kind === 'district' ? 7.4 : 6.4) / 2 + 6, h = m.kind === 'city' ? 10 : 9;
      var b = [pt.x - w, pt.y - h, pt.x + w, pt.y + h];
      for (var i = 0; i < boxes.length; i++) {
        var o = boxes[i];
        if (b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) return;
      }
      boxes.push(b);
      group.addLayer(m);
    });
  }
  map.on('zoomend', function() { refresh(); refreshLines(); refreshStreets(); });
  refresh(); refreshLines(); refreshStreets();
});
"""

PLACE_CSS = """
<style>
  .pl { background: none; border: none; white-space: nowrap; }
  .pl span { position: relative; display: inline-block; transform: translate(-50%, -50%); font-family: var(--ui-font, sans-serif);
             color: #2b2b2b; text-shadow: 0 0 3px #fff, 0 0 3px #fff, 0 0 2px #fff; }
  .pl-city span { font-size: 13px; font-weight: 700; letter-spacing: 0.2px; }
  .pl-town span { font-size: 11.5px; font-weight: 600; color: #3a3a3a; }
  .pl-district span { font-size: 12px; font-weight: 700; color: #4a3a2a; text-transform: uppercase; letter-spacing: 0.8px; }
  .pl-hood span { font-size: 11px; font-weight: 600; color: #3f3326; }
  /* Outlines: fixed style, set in CSS so the basemap switch can restyle them */
  path.bl { fill: none; stroke-linejoin: round; }
  path.bl-city { stroke: #3d3d3d; stroke-width: 1.6px; stroke-opacity: 0.55; }
  path.bl-district { stroke: #6a4f33; stroke-width: 1.3px; stroke-opacity: 0.55; }
  path.bl-hood { stroke: #6a4f33; stroke-width: 0.9px; stroke-opacity: 0.45; stroke-dasharray: 3 3; }
  .sat-mode path.bl { stroke: #fff; stroke-opacity: 0.7; }
  .sat-mode .pl span { color: #fff; text-shadow: 0 0 3px #000, 0 0 3px #000, 0 0 2px #000; }
</style>
"""


def add_place_labels(m):
    js = (PLACE_JS.replace("__LINES__", json.dumps(boundary_lines(), separators=(",", ":")))
          .replace("__CITY_Z__", str(CITY_LINE_ZOOM)).replace("__DISTRICT_Z__", str(DISTRICT_ZOOM))
          .replace("__HOOD_Z__", str(HOOD_ZOOM)))
    js = js.replace("__MAP__", m.get_name()).replace(
        "__PLACES__", json.dumps(place_labels(), ensure_ascii=False, separators=(",", ":")))
    m.get_root().script.add_child(folium.Element(js))
    m.get_root().header.add_child(folium.Element(PLACE_CSS))


WORK_HTML = """
<div id="work-modal" class="work-modal" style="display:none;">
  <div class="work-card">
    <b>Where do you work?</b>
    <p class="work-note">Type an address, or close this and drag the pin on the map. Bike and drive times recalculate (up to 60 minutes). The map always opens at 333 Dexter.</p>
    <input id="work-input" type="text" placeholder="e.g. 400 Broad St, Seattle" autocomplete="off">
    <div id="work-msg" class="work-msg"></div>
    <div class="work-actions">
      <button id="work-reset" type="button">Reset to 333 Dexter</button>
      <button id="work-skip" type="button">Not now</button>
      <button id="work-save" type="button">Set</button>
    </div>
  </div>
</div>
"""

WORK_CSS = """
<style>
  .work-pin { background: none; border: none; cursor: grab; }
  .work-pin:active { cursor: grabbing; }
  .work-pin svg { filter: drop-shadow(0 2px 3px rgba(0,0,0,.45)); display: block; }
  .work-tip { font-weight: 700; font-size: 13px; }
  .work-tip small { display: block; font-weight: 400; font-size: 10px; color: #666; }
</style>
<style>
  .work-btn { background: #2b5c8a; color: #fff; border: none; border-radius: 4px; padding: 6px 10px;
    font: 600 12px var(--ui-font); cursor: pointer; box-shadow: 0 1px 4px rgba(0,0,0,.3); }
  .work-modal { position: fixed; inset: 0; background: rgba(0,0,0,.35); z-index: 20000; align-items: center; justify-content: center; }
  .work-modal.open { display: flex !important; }
  .work-card { background: #fff; padding: 16px; border-radius: 8px; width: min(360px, 90vw); font: 14px var(--ui-font); box-sizing: border-box; }
  .work-note { font-size: 12px; color: #444; margin: 6px 0 8px; }
  #work-input { width: 100%; padding: 8px; box-sizing: border-box; font-size: 14px; }
  .work-msg { font-size: 12px; color: #a00; min-height: 16px; margin-top: 4px; }
  .traffic-ctl { background: rgba(255,255,255,.95); border-radius: 10px; padding: 8px 10px; width: 210px;
    font: 12px var(--ui-font); box-shadow: var(--ui-shadow, 0 1px 4px rgba(0,0,0,.3)); }
  .traffic-ctl .t-title { font-weight: 600; font-size: 11px; color: #333; }
  .traffic-ctl .t-val { font-weight: 700; font-size: 13px; color: #08306b; margin: 2px 0 4px; }
  .traffic-ctl input { width: 100%; margin: 0; accent-color: #2b5c8a; }
  .traffic-ctl .t-ticks { position: relative; height: 13px; margin: 1px 7px 0; font-size: 10px; color: #555; }
  .traffic-ctl .t-ticks span { position: absolute; transform: translateX(-50%); white-space: nowrap; }
  .traffic-ctl .t-note { font-size: 10px; color: #666; margin-top: 4px; line-height: 1.3; }
  .traffic-ctl.off .t-val, .traffic-ctl.off input { opacity: .45; }
  .calc-banner { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); z-index: 1200;
    display: none; align-items: center; gap: 10px; padding: 12px 18px; border-radius: 999px;
    background: rgba(20,24,32,.88); color: #fff; font: 600 14px var(--ui-font);
    box-shadow: 0 6px 24px rgba(0,0,0,.3); pointer-events: none; white-space: nowrap; }
  .calc-banner.on { display: flex; }
  .calc-banner small { font-weight: 400; opacity: .75; font-size: 12px; }
  .calc-spin { width: 16px; height: 16px; border-radius: 50%; border: 2px solid rgba(255,255,255,.3);
    border-top-color: #fff; animation: calc-spin .8s linear infinite; flex: none; }
  @keyframes calc-spin { to { transform: rotate(360deg); } }
  .work-actions { display: flex; gap: 8px; justify-content: flex-end; align-items: center; margin-top: 8px; flex-wrap: wrap; }
  .work-actions button { padding: 6px 10px; font: 12px var(--ui-font); cursor: pointer; }
  #work-save { background: #2b5c8a; color: #fff; border: none; border-radius: 4px; }
</style>
"""

WORK_JS = """
window.addEventListener('load', function() {
  var map = __MAP__;
  var marker = __MARKER__;
  var bikeGroup = __BIKE__;
  var driveGroup = __DRIVE__;
  var ISO_COLORS = __ISO_COLORS__;
  var DEFAULT = {lat: __LAT__, lon: __LON__};
  var DEFAULT_LABEL = "Work · 333 Dexter Ave N";
  var KEY = "workLocation";
  var ISO_KEY = "workIsochrones_v2";   // v2: smoothed, clipped rings (older saved copies are ignored)
  var CUSTOM_BANDS = [20, 30, 40, 50, 60];   // the public routing server caps isochrones at 60 minutes
  // Drive from a moved pin: empty-road areas every 5 minutes, so traffic can be approximated by picking a shorter one
  // Two requests of 4 (server limit per request): every 5 minutes up to 30, then every 10
  var DRIVE_TIMES = [10, 15, 20, 25, 30, 40, 50, 60];
  function nearestDriveTime(e) {
    return DRIVE_TIMES.reduce(function(a, b) { return Math.abs(b - e) < Math.abs(a - e) ? b : a; });
  }
  try { localStorage.removeItem('workIsochrones'); } catch (e) {}
  var original = {bike: bikeGroup.getLayers().slice(), drive: driveGroup.getLayers().slice()};
  var modal = document.getElementById('work-modal');
  var input = document.getElementById('work-input');
  var msg = document.getElementById('work-msg');
  // 'Set work location' button inside the map (top-left, under the zoom and basemap buttons)
  var WorkControl = L.Control.extend({
    options: {position: 'topleft'},
    onAdd: function() {
      var b = L.DomUtil.create('button', 'work-btn');
      b.id = 'work-open'; b.type = 'button'; b.textContent = 'Set work location';
      L.DomEvent.disableClickPropagation(b);
      return b;
    }
  });
  map.addControl(new WorkControl());
  var btn = document.getElementById('work-open');
  var calcBanner = L.DomUtil.create('div', 'calc-banner', map.getContainer());
  var CALC_TEXT = {calc: 'Calculating drive times<small> · about 3 seconds</small>',
                   bike: 'Adding bike times<small> · a few more seconds</small>'};
  // calculating('calc' | 'bike' | false): one status, centered on the map
  function calculating(step) {
    if (step) calcBanner.innerHTML = '<span class="calc-spin"></span><span>' + CALC_TEXT[step] + '</span>';
    calcBanner.classList.toggle('on', !!step);
  }

  // Larger work pin (dark, briefcase), draggable: drop it anywhere and the commute rings recalculate
  marker.setIcon(L.divIcon({
    className: 'work-pin', iconSize: [44, 54], iconAnchor: [22, 52], tooltipAnchor: [18, -32],
    html: '<svg width="44" height="54" viewBox="0 0 44 54">' +
          '<path d="M22 52C22 52 4 33 4 20A18 18 0 1 1 40 20C40 33 22 52 22 52Z" fill="#14212f" stroke="#fff" stroke-width="2.5"/>' +
          '<rect x="17" y="11.5" width="10" height="6" rx="1.5" fill="none" stroke="#fff" stroke-width="2"/>' +
          '<rect x="11.5" y="15" width="21" height="13" rx="2" fill="#fff"/>' +
          '<rect x="11.5" y="20.5" width="21" height="1.6" fill="#14212f"/></svg>'}));
  marker.setZIndexOffset(1000);
  if (marker.dragging) marker.dragging.enable();

  function setMarker(lat, lon, label) {
    marker.setLatLng([lat, lon]);
    marker.unbindTooltip();
    marker.bindTooltip('<div class="work-tip">' + label + '<small>Drag to move</small></div>',
                       {permanent: true, direction: 'auto'});
  }
  setMarker(DEFAULT.lat, DEFAULT.lon, DEFAULT_LABEL);

  // Drop: snap to the nearest drivable road, name it, save it, recalculate the rings
  function shortAddress(a) {
    if (!a) return null;
    var street = [a.house_number, a.road].filter(Boolean).join(' ');
    var place = a.neighbourhood || a.suburb || a.city || a.town || '';
    return street ? street + (place ? ', ' + place : '') : null;
  }
  // Public routing server: at most about 1 request started per second. Requests are spaced by their start
  // times and overlap, rather than each one waiting for the previous answer.
  var nextSlot = 0;
  function valhalla(path, q) {
    var now = Date.now(), at = Math.max(now, nextSlot);
    nextSlot = at + 1050;
    return wait(at - now).then(function() {
      return fetch('https://valhalla1.openstreetmap.de/' + path + '?json=' + encodeURIComponent(JSON.stringify(q)));
    });
  }
  function addressAt(ll) {
    var url = 'https://nominatim.openstreetmap.org/reverse?format=json&zoom=18&addressdetails=1&lat=' +
              ll.lat.toFixed(6) + '&lon=' + ll.lng.toFixed(6);
    return fetch(url).then(function(r) { return r.json(); })
      .then(function(h) { return shortAddress(h && h.address) || 'Your work'; })
      .catch(function() { return 'Your work'; });
  }
  marker.on('dragstart', function() { marker.closeTooltip(); });
  // Drop: calculate right away. The first ring answer also says where the pin meets the road, and the pin
  // moves there; the address lookup (another server) runs alongside.
  marker.on('dragend', function() {
    var ll = marker.getLatLng(), my = runId + 1, snapped = ll;
    var label = addressAt(ll);
    recompute(ll.lat, ll.lng, function(pt) { if (my === runId) { snapped = pt; marker.setLatLng(pt); } })
      .then(function() { return label; })
      .then(function(text) {
        if (my !== runId) return;
        setMarker(snapped.lat, snapped.lng, text);
        localStorage.setItem(KEY, JSON.stringify({lat: snapped.lat, lon: snapped.lng, label: text}));
      });
  });

  function open() { modal.classList.add('open'); msg.textContent = ''; input.focus(); }
  function close() { modal.classList.remove('open'); }
  function wait(ms) { return new Promise(function(res) { setTimeout(res, ms); }); }

  // ---- Geometry helpers (custom-address rings) ----
  // Valhalla geometry -> MultiPolygon coordinates ([lon, lat])
  function asMulti(geom) { return geom.type === 'Polygon' ? [geom.coordinates] : geom.coordinates; }

  // Chaikin corner cutting: rounds off the grid stair-steps (2 passes)
  function smoothRing(ring) {
    var pts = ring.slice(0, -1);
    for (var pass = 0; pass < 2; pass++) {
      var next = [];
      for (var i = 0; i < pts.length; i++) {
        var p0 = pts[i], p1 = pts[(i + 1) % pts.length];
        next.push([0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]]);
        next.push([0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]]);
      }
      pts = next;
    }
    pts.push(pts[0]);
    return pts;
  }
  function smoothMulti(multi) {
    return multi.map(function(poly) { return poly.map(function(r) { return r.length > 3 ? smoothRing(r) : r; }); });
  }
  function bboxOf(multi) {
    var b = [Infinity, Infinity, -Infinity, -Infinity];
    multi.forEach(function(poly) { poly[0].forEach(function(c) {
      if (c[0] < b[0]) b[0] = c[0]; if (c[1] < b[1]) b[1] = c[1];
      if (c[0] > b[2]) b[2] = c[0]; if (c[1] > b[3]) b[3] = c[1];
    }); });
    return b;
  }
  // Water polygons (Puget Sound, lakes) with their bounding boxes, for quick filtering
  var WATER = (__WATER__).map(function(poly) { return {poly: poly, bbox: bboxOf([poly])}; });
  function waterNear(b) {
    return WATER.filter(function(w) {
      return !(w.bbox[0] > b[2] || w.bbox[2] < b[0] || w.bbox[1] > b[3] || w.bbox[3] < b[1]);
    }).map(function(w) { return w.poly; });
  }

  function drawBands(group, label, bands) {
    group.clearLayers();
    bands.forEach(function(b) {
      var st = window.isoStyleFor ? window.isoStyleFor(b.mins)
                                  : {fillColor: ISO_COLORS[b.mins], color: '#1b1b1b', weight: 0.8, fillOpacity: 0.5};
      st.className = 'ov-iso';
      var layer = L.geoJSON({type: 'Feature', properties: {minutes: b.mins},
                             geometry: {type: 'MultiPolygon', coordinates: b.coords}}, {style: st});
      layer.bindTooltip(label + ': ' + b.mins + ' min', {sticky: true});
      group.addLayer(layer);
    });
  }

  function fetchContours(costing, lat, lon, times, onSnap) {
    var q = {locations: [{lat: lat, lon: lon}], costing: costing,
             contours: times.map(function(t) { return {time: t}; }), polygons: true, show_locations: !!onSnap,
             denoise: 0.5, generalize: 50};   // drop small islands; simplify edges (meters)
    return valhalla('isochrone', q)
      .then(function(r) { return r.json(); })
      .then(function(d) {
        if (d.error) throw new Error(d.error);
        var byMin = {};
        d.features.forEach(function(f) {
          if (f.properties.contour != null) byMin[Math.round(f.properties.contour)] = f.geometry;
          else if (onSnap && f.properties.type === 'snapped') {     // where the pin meets the road
            var c = f.geometry.coordinates[0];
            onSnap(L.latLng(c[1], c[0]));
          }
        });
        return byMin;
      });
  }

  // Server limits: up to 4 contours per request, at most 1 request per second.
  // Each cumulative area is smoothed, clipped to land, and forced to contain the shorter areas;
  // each ring is then this area minus the previous one, so neighbors share exactly the same edge.
  function computeMode(costing, lat, lon, times, onSnap) {
    var all = {};
    var PC = window.polygonClipping;
    var asks = [];
    for (var i = 0; i < times.length; i += 4) {
      asks.push(fetchContours(costing, lat, lon, times.slice(i, i + 4), i === 0 ? onSnap : null)
        .then(function(c) { Object.assign(all, c); }));
    }
    return Promise.all(asks)
      .then(function() {
        var bands = [], prev = null;
        times.forEach(function(mins) {
          var g = all[mins];
          if (!g) return;
          var area = smoothMulti(asMulti(g));
          if (PC) {
            // polygon-clipping can fail on some shapes: drop the water clip, then the ring cut-out, before giving up
            var raw = area, ring;
            try {
              var water = waterNear(bboxOf(area));
              if (water.length) area = PC.difference(area, water);
              if (prev) area = PC.union(area, prev);
              ring = prev ? PC.difference(area, prev) : area;
            } catch (e1) {
              // retry on coordinates rounded to ~1 m (fixes most precision failures), still clipping water
              var r5 = function(m) { return m.map(function(poly) { return poly.map(function(ring) {
                return ring.map(function(c) { return [Math.round(c[0] * 1e5) / 1e5, Math.round(c[1] * 1e5) / 1e5]; }); }); }); };
              try {
                area = r5(raw);
                var w2 = waterNear(bboxOf(area));
                if (w2.length) area = PC.difference(area, w2.map(function(w) { return r5([w])[0]; }));
                if (prev) area = PC.union(area, r5(prev));
                ring = prev ? PC.difference(area, r5(prev)) : area;
              } catch (e2) {
                try {   // without the water clip
                  area = prev ? PC.union(r5(raw), r5(prev)) : r5(raw);
                  ring = prev ? PC.difference(area, r5(prev)) : area;
                } catch (e3) {   // last resort: draw only the new part's outline area, never stacked fills
                  area = raw; ring = prev ? [] : raw;
                }
              }
            }
            bands.push({mins: mins, coords: ring, area: area});
            prev = area;
          } else {
            bands.push({mins: mins, coords: area, area: area});   // library unavailable: smoothed, not clipped
          }
        });
        return bands;
      });
  }

  function setKeyBands(maxMin) {
    document.querySelectorAll('#iso_legend .iso-row').forEach(function(r) {
      var m = parseInt(r.getAttribute('data-min'), 10);
      r.style.display = (maxMin && m > maxMin) ? 'none' : '';
    });
  }
  // Rings from a moved pin's cumulative areas. picks: [{mins: minutes shown, t: empty-road minutes}], t rising.
  // Each ring is its area minus the previous pick's area.
  function ringsFrom(bands, picks) {
    var PC = window.polygonClipping, byT = {}, out = [], prev = null;
    bands.forEach(function(b) { byT[b.mins] = b; });
    picks.forEach(function(p) {
      var b = byT[p.t];
      if (!b) return;
      var ring = b.coords;
      var adjacent = prev && DRIVE_TIMES.indexOf(b.mins) - DRIVE_TIMES.indexOf(prev.mins) === 1;
      if (prev && PC && !adjacent) {
        try { ring = PC.difference(b.area, prev.area); } catch (e) { ring = b.coords; }
      } else if (!prev && PC) {
        ring = b.area;
      }
      out.push({mins: p.mins, coords: ring});
      prev = b;
    });
    return out;
  }
  function freeRings(res) {
    return ringsFrom(res.drive, CUSTOM_BANDS.map(function(m) { return {mins: m, t: m}; }));
  }
  var customRes = null, approxCache = {};
  function applyDrive(res) {
    customRes = res; approxCache = {};
    if (!TRAFFIC) { drawBands(driveGroup, 'Drive time', freeRings(res)); setKeyBands(60); }
    trafficSync(false);
  }
  function applyBike(bands) {
    drawBands(bikeGroup, 'Bike to work', bands);
    if (window.restyleIsochrones) window.restyleIsochrones();
  }
  function restoreOriginal() {
    bikeGroup.clearLayers(); original.bike.forEach(function(l) { bikeGroup.addLayer(l); });
    driveGroup.clearLayers(); original.drive.forEach(function(l) { driveGroup.addLayer(l); });
    setKeyBands(null);
    customRes = null; approxCache = {};
    if (window.restyleIsochrones) window.restyleIsochrones();
    trafficSync(true);
  }

  // ---- Time-of-day traffic slider (default pin only: rings are calculated ahead of time) ----
  var TRAFFIC = null;   // filled by traffic_data.js
  var atDefault = true;
  function trafficSync(isDefault) { atDefault = isDefault; if (TRAFFIC) showTraffic(); }
  var tStops, hoursOf, hasTo, TKEY, fmtHour, shortHour, ticks, TrafficControl, tCtl, tRange, saveStop, startAt, syncVisible;
  function initTraffic() {
    // One timeline: mornings = driving TO work (arriving by that hour), afternoons/evenings = driving home
    tStops = [{dir: 'home', h: TRAFFIC.baseline, none: true}];
    hoursOf = function(d) { return TRAFFIC[d] ? Object.keys(TRAFFIC[d]).map(Number).sort(function(a, b) { return a - b; }) : []; };
    hasTo = !!TRAFFIC.to;
    hoursOf('to').forEach(function(h) { tStops.push({dir: 'to', h: h}); });
    hoursOf('home').forEach(function(h) {
      if (h !== TRAFFIC.baseline && (!hasTo || h >= 12)) tStops.push({dir: 'home', h: h});
    });
    TKEY = 'trafficStop_v2';
    fmtHour = function(h) { return (h % 12 || 12) + (h < 12 ? ' am' : ' pm'); };
    shortHour = function(h) { return h === 12 ? 'noon' : (h % 12 || 12) + (h < 12 ? 'a' : 'p'); };
    ticks = tStops.map(function(st, i) {
      if (st.none) return '<span style="left:0%;transform:none">none</span>';
      if (st.h % 3 !== 0 || i === 1) return '';    // step 1 sits right next to 'none'
      var pct = 100 * i / (tStops.length - 1);
      return '<span style="left:' + pct + '%">' + shortHour(st.h) + '</span>';
    }).join('');
    TrafficControl = L.Control.extend({
      options: {position: 'topleft'},
      onAdd: function() {
        var d = L.DomUtil.create('div', 'traffic-ctl');
        d.innerHTML = '<div class="t-title">Drive time with traffic</div><div class="t-val" id="t-val"></div>' +
          '<input id="t-range" type="range" min="0" max="' + (tStops.length - 1) + '" step="1">' +
          '<div class="t-ticks">' + ticks + '</div><div class="t-note" id="t-note"></div>';
        L.DomEvent.disableClickPropagation(d);
        L.DomEvent.disableScrollPropagation(d);
        return d;
      }
    });
    tCtl = new TrafficControl();
    map.addControl(tCtl);
    tRange = document.getElementById('t-range');
    saveStop = null;
    try { saveStop = localStorage.getItem(TKEY); } catch (e) {}
    startAt = 0;
    tStops.forEach(function(st, i) { if (st.dir === (hasTo ? 'to' : 'home') && st.h === (hasTo ? 8 : 17)) startAt = i; });
    tRange.value = saveStop !== null && +saveStop < tStops.length ? saveStop : String(startAt);
    tRange.addEventListener('input', function() {
      try { localStorage.setItem(TKEY, tRange.value); } catch (e) {}
      showTraffic();
    });
    syncVisible = function() { tCtl.getContainer().style.display = map.hasLayer(driveGroup) ? '' : 'none'; };
    map.on('overlayadd overlayremove', syncVisible);
    syncVisible();
  }
  // The rings are a separate file (traffic_data.js), loaded after the page opens: keeps the page small.
  // A script tag (not fetch) so it also works when the map is opened from disk.
  window.__trafficLoaded = function(T) {
    TRAFFIC = T; initTraffic(); trafficSync(atDefault);
    // For add-on interfaces (redesign.py): the rings, the timeline stops and the hidden range input
    window.__traffic = {data: T, stops: tStops, range: tRange, startAt: startAt, fmtHour: fmtHour,
                        atDefault: function() { return atDefault; }};
    document.dispatchEvent(new Event('traffic-ready'));
  };
  var tScript = document.createElement('script');
  tScript.src = 'traffic_data.js'; tScript.async = true;
  document.head.appendChild(tScript);
  function showTraffic() {
    var box = tCtl.getContainer(), i = +tRange.value, st = tStops[i];
    var val = document.getElementById('t-val'), note = document.getElementById('t-note');
    var approx = !atDefault;
    window.__driveTitle = st.none ? 'Drive, no traffic' :
      (st.dir === 'to' ? 'Drive to work, arriving ' : 'Drive home, leaving ') + fmtHour(st.h);
    if (window.syncIsoTitle) window.syncIsoTitle();
    if (approx && !(customRes && TRAFFIC.equiv)) {     // moved pin still calculating
      box.classList.add('off'); tRange.disabled = true;
      val.textContent = 'No traffic'; note.textContent = 'Calculating for the new pin…';
      return;
    }
    box.classList.remove('off'); tRange.disabled = false;
    if (approx) {
      val.textContent = st.none ? 'No traffic' : (st.dir === 'to' ? 'To work, arriving ' : 'Home, leaving ') + fmtHour(st.h) + ' (approx.)';
      note.textContent = st.none ? 'Empty roads, like 3 am.' :
        'Approximate: this pin’s empty-road times, slowed as much as traffic slows trips from 333 Dexter at this hour.';
      if (!approxCache[i]) {
        var picks = [], lastT = 0;
        if (st.none) picks = CUSTOM_BANDS.map(function(m) { return {mins: m, t: m}; });
        else TRAFFIC.minutes.forEach(function(m) {
          var e = TRAFFIC.equiv[st.dir][String(st.h)][String(m)];
          var t = nearestDriveTime(e);
          if (e > DRIVE_TIMES[DRIVE_TIMES.length - 1] + 2.5 || t <= lastT) return;
          picks.push({mins: m, t: t}); lastT = t;
        });
        approxCache[i] = ringsFrom(customRes.drive, picks);
      }
      var rings = approxCache[i];
      drawBands(driveGroup, st.none ? 'Drive, no traffic' :
        (st.dir === 'to' ? 'Drive to work, arriving by ' : 'Drive home, leaving work at ') + fmtHour(st.h) + ' (approximate)', rings);
      setKeyBands(rings.length ? rings[rings.length - 1].mins : 60);
      if (window.restyleIsochrones) window.restyleIsochrones();
      return;
    }
    var label = st.none ? 'Drive, no traffic' :
      st.dir === 'to' ? 'Drive to work, arriving by ' + fmtHour(st.h) : 'Drive home, leaving work at ' + fmtHour(st.h);
    val.textContent = st.none ? 'No traffic' : (st.dir === 'to' ? 'To work, arriving ' : 'Home, leaving ') + fmtHour(st.h);
    note.textContent = st.none ? 'Empty roads, like 3 am.' :
      'Typical weekday traffic. ' + (st.dir === 'to' ? 'Mornings: driving to work.' : 'Afternoons: driving home.');
    drawBands(driveGroup, label, TRAFFIC[st.dir][String(st.h)].map(function(f) {
      var g = f.geometry;
      return {mins: f.minutes, coords: g.type === 'Polygon' ? [g.coordinates] : g.coordinates};
    }));
    setKeyBands(null);
    if (window.restyleIsochrones) window.restyleIsochrones();
  }


  var runId = 0;   // a newer drop or address wins over an older calculation still in flight
  function recompute(lat, lon, onSnap) {
    var my = ++runId;
    calculating('calc');
    var res = {lat: lat, lon: lon};
    // Drive first (the layer shown at start), drawn as soon as it is ready; bike follows in the background.
    // Requests are spaced by the scheduler, so bike's are already on the way while drive's shapes are processed.
    var driveDone = false, bikeDone = false;
    var bikeOn = function() { return map.hasLayer(bikeGroup); };
    var drive = computeMode('auto', lat, lon, DRIVE_TIMES, onSnap).then(function(d) {
      if (my !== runId) return;
      res.drive = d; driveDone = true;
      applyDrive(res);
      btn.textContent = 'Change work location';
      calculating(bikeDone || !bikeOn() ? false : 'bike');
    });
    var bike = computeMode('bicycle', lat, lon, CUSTOM_BANDS).then(function(b) {
      if (my !== runId) return;
      bikeDone = true;
      applyBike(b);
      if (driveDone) calculating(false);
    });
    return Promise.all([drive, bike])
      .catch(function(err) {
        if (my !== runId) return;
        btn.textContent = 'Change work location';
        calculating(false);
        restoreOriginal();
        alert('Could not recalculate commute times (' + err.message + '). Showing times from 333 Dexter instead.');
      });
  }

  // Always start at the default pin (333 Dexter) with its precomputed rings; drag or Set work location to move it.
  // Moved pins last only for this visit.
  try { localStorage.removeItem(KEY); localStorage.removeItem(ISO_KEY); } catch (e) {}
  trafficSync(true);
  var DRIVE_EXTENT = L.latLngBounds([]);   // the whole 90-minute empty-road drive area
  original.drive.forEach(function(l) { if (l.getBounds) DRIVE_EXTENT.extend(l.getBounds()); });
  window.__driveExtent = function() { return DRIVE_EXTENT; };
  function fitDrive() {      // quarter-step zoom so the whole area fills the screen
    if (!DRIVE_EXTENT.isValid()) return;
    var snap = map.options.zoomSnap;
    map.options.zoomSnap = 0.25;
    map.fitBounds(DRIVE_EXTENT, {padding: [8, 8], animate: false});
    map.options.zoomSnap = snap;
  }
  fitDrive();

  btn.addEventListener('click', open);
  document.getElementById('work-skip').addEventListener('click', close);
  document.getElementById('work-reset').addEventListener('click', function() {
    localStorage.removeItem(KEY);
    localStorage.removeItem(ISO_KEY);
    btn.textContent = 'Set work location';
    setMarker(DEFAULT.lat, DEFAULT.lon, DEFAULT_LABEL);
    restoreOriginal();
    fitDrive();
    close();
  });
  input.addEventListener('keydown', function(e) { if (e.key === 'Enter') save(); });
  document.getElementById('work-save').addEventListener('click', save);

  function save() {
    var q = input.value.trim();
    if (!q) { msg.textContent = 'Type an address first.'; return; }
    msg.textContent = 'Finding address...';
    var url = 'https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=us&q=' + encodeURIComponent(q);
    fetch(url).then(function(r) { return r.json(); }).then(function(hits) {
      if (!hits.length) { msg.textContent = 'Address not found. Try adding the city, e.g. "Seattle, WA".'; return; }
      var lat = parseFloat(hits[0].lat), lon = parseFloat(hits[0].lon);
      setMarker(lat, lon, "Your work");
      map.setView([lat, lon], 10);
      localStorage.setItem(KEY, JSON.stringify({lat: lat, lon: lon}));
      close();
      recompute(lat, lon);
    }).catch(function() { msg.textContent = 'Could not reach the address service. Try again.'; });
  }
});
"""


def traffic_equiv(t):
    """For a moved pin (no traffic data of its own): for each slider hour and ring m, the empty-road minutes
    whose area from 333 Dexter matches the m-minute traffic area there. The browser then draws the
    moved pin's empty-road ring for those minutes as its approximate m-minute traffic ring."""
    from shapely.geometry import shape
    from shapely.ops import unary_union

    def cum(feats):
        g = gpd.GeoSeries([shape(f["geometry"]).buffer(0) for f in feats], crs=4326).to_crs(32610)
        mins = [f["minutes"] for f in feats]
        return {m: unary_union([g.iloc[i] for i, mm in enumerate(mins) if mm <= m]).area
                for m in sorted(set(mins))}

    free = cum(t["home"][str(t["baseline"])])
    ft = np.array(sorted(free), float)
    fa = np.array([free[k] for k in sorted(free)])
    def equiv(a):        # below the smallest ring, area grows about with time squared
        return ft[0] * np.sqrt(a / fa[0]) if a < fa[0] else float(np.interp(a, fa, ft))
    return {d: {h: {str(m): round(min(m, equiv(a)), 1) for m, a in cum(feats).items()}
                for h, feats in t[d].items()} for d in ("to", "home") if d in t}


def traffic_json():
    """Drive rings by time of day for the default pin (build_traffic_isochrones.py), or 'null'."""
    path = ROOT / "output" / "traffic_isochrones.json"
    if not path.exists():
        return "null"
    t = json.loads(path.read_text())
    if "to" in t:        # mornings are shown as driving TO work: drop the unused morning drives home
        t["home"] = {h: v for h, v in t["home"].items() if int(h) >= 12 or int(h) == t["baseline"]}
    t["equiv"] = traffic_equiv(t)
    return json.dumps(json.loads(json.dumps(t), parse_float=lambda x: round(float(x), 4)), separators=(",", ":"))


def client_water_json():
    """Compact water mask for the browser: water bodies over 0.2 km2, simplified to 40 m, 5-decimal coordinates.
    Returned as a JSON list of polygons (each a list of [lon, lat] rings)."""
    from pyproj import Transformer
    from shapely.geometry import mapping, shape
    from shapely.ops import transform, unary_union
    to_utm = Transformer.from_crs(4326, 32610, always_xy=True).transform
    to_wgs = Transformer.from_crs(32610, 4326, always_xy=True).transform
    wfc = json.loads((DATA / "water_mask.geojson").read_text())
    water = transform(to_utm, unary_union([shape(f["geometry"]) for f in wfc["features"]]))
    parts = [g for g in getattr(water, "geoms", [water]) if g.area >= 200_000]
    simple = transform(to_wgs, unary_union(parts).simplify(40))
    polys = list(simple.geoms) if hasattr(simple, "geoms") else [simple]
    out = []
    for poly in polys:
        rings = [poly.exterior] + list(poly.interiors)
        out.append([[[round(x, 5), round(y, 5)] for x, y in r.coords] for r in rings])
    return json.dumps(out, separators=(",", ":"))


def add_work_prompt(m, marker_name, bike_name, drive_name):
    """'Where do you work?' prompt. The address is saved only in this browser (localStorage).
    It moves the work marker, recenters the map, and recomputes bike and drive rings (20-60 min)
    with the public FOSSGIS Valhalla server (no key; max 60 minutes; about 1 request per second).
    Results are cached in the browser. Reset restores the 333 Dexter rings (20-90 min)."""
    m.get_root().html.add_child(folium.Element(WORK_HTML))
    m.get_root().header.add_child(folium.Element(WORK_CSS))
    js = (WORK_JS.replace("__MAP__", m.get_name()).replace("__MARKER__", marker_name)
          .replace("__BIKE__", bike_name).replace("__DRIVE__", drive_name)
          .replace("__ISO_COLORS__", json.dumps({str(k): v for k, v in ISO_COLORS.items()}))
          .replace("__LAT__", repr(DEST[0])).replace("__LON__", repr(DEST[1]))
          .replace("__WATER__", client_water_json()))
    m.get_root().header.add_child(folium.Element(
        '<script src="https://cdn.jsdelivr.net/npm/polygon-clipping@0.15.7/dist/polygon-clipping.umd.min.js"></script>'))
    m.get_root().script.add_child(folium.Element(js))


THEME_CSS = """
<style>
  :root {
    --ui-font: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", system-ui, "Segoe UI", Roboto, sans-serif;
    --ui-ink: #14212f; --ui-muted: #5b6672; --ui-accent: #2b5c8a; --ui-line: #e3e7ec;
    --ui-radius: 10px; --ui-shadow: 0 4px 16px rgba(20,33,47,.13), 0 1px 3px rgba(20,33,47,.10);
  }
  .leaflet-container, .leaflet-tooltip, .leaflet-control { font-family: var(--ui-font); }
  input[type=checkbox], input[type=range] { accent-color: var(--ui-accent); }

  /* Floating panels share one look */
  .map-legend, .leaflet-control-layers-expanded, .opacity-ctl, .bm-switch, .leaflet-bar {
    border: none !important; border-radius: var(--ui-radius) !important; box-shadow: var(--ui-shadow) !important; }
  .leaflet-bar { overflow: hidden; }
  .leaflet-bar a { color: var(--ui-ink); }
  .map-legend { padding: 10px 12px; color: var(--ui-ink); background: rgba(255,255,255,.96); }
  .iso-title .unit { font-weight: 400; color: var(--ui-muted); font-size: 11px; margin-left: 2px; }
  .iso-row { font-size: 10.5px; color: var(--ui-muted); }
  .legend-title, .iso-title { display: inline-block; border-bottom: none; font-weight: 650; font-size: 12.5px;
    margin-bottom: 2px; cursor: help; }
  .legend-note { color: var(--ui-muted); font-size: 11px; line-height: 1.35; }
  .cls .sw, .swatch { border: none !important; }
  .cls-row .cls:first-child .sw, .iso-rows .iso-row:first-child .swatch { border-radius: 4px 0 0 4px; }
  .cls-row .cls:last-child .sw, .iso-rows .iso-row:last-child .swatch { border-radius: 0 4px 4px 0; }

  /* Layer menu */
  .leaflet-control-layers-expanded { padding: 8px 12px 10px 10px; background: rgba(255,255,255,.95);
    -webkit-backdrop-filter: blur(8px); backdrop-filter: blur(8px); color: var(--ui-ink); font-size: 12.5px; }
  .leaflet-control-layers-group-name { display: block; margin: 8px 0 2px; font-size: 10.5px; font-weight: 700;
    letter-spacing: .08em; text-transform: uppercase; color: var(--ui-accent); }
  .leaflet-control-layers-group:first-child .leaflet-control-layers-group-name { margin-top: 0; }
  .leaflet-control-layers-overlays label { padding: 1px 0; }
  .info-ico { color: #8a96a3; font-weight: 400; }

  /* Buttons */
  .work-btn { border-radius: 8px !important; padding: 7px 12px !important; box-shadow: var(--ui-shadow) !important; }
  .bm-switch button { padding: 6px 12px; font-size: 12px; }
  .bm-switch button + button { border-left: 1px solid var(--ui-line); }

  /* Tooltips */
  .leaflet-tooltip { border: none; border-radius: 8px; box-shadow: var(--ui-shadow); padding: 6px 9px;
    color: var(--ui-ink); font-size: 12px; line-height: 1.4; }

  /* Work dialog */
  .work-modal { background: rgba(20,33,47,.35); -webkit-backdrop-filter: blur(2px); backdrop-filter: blur(2px); }
  .work-card { border-radius: 14px; padding: 18px; box-shadow: 0 12px 40px rgba(20,33,47,.25); color: var(--ui-ink); }
  .work-card b { font-size: 16px; }
  .work-note { color: var(--ui-muted); line-height: 1.45; }
  .work-card input { width: 100%; box-sizing: border-box; padding: 9px 11px; font: 14px var(--ui-font);
    border: 1px solid #cfd6de; border-radius: 8px; outline: none; }
  .work-card input:focus { border-color: var(--ui-accent); box-shadow: 0 0 0 3px rgba(43,92,138,.18); }
  .work-actions button { border-radius: 8px; border: 1px solid #cfd6de; background: #fff; color: var(--ui-ink);
    padding: 7px 12px; font: 13px var(--ui-font); }
  .work-actions #work-save { background: var(--ui-accent); border-color: var(--ui-accent); color: #fff; font-weight: 600; }

  /* Title */
  .app-title { border-left: none !important; border-radius: 12px !important; padding: 9px 16px 10px !important;
    box-shadow: var(--ui-shadow) !important; font-family: var(--ui-font) !important; text-align: center !important; }
  .app-title-main { font-size: 17px !important; font-weight: 700; letter-spacing: -.015em; }
  .app-title-sub { font-size: 12px !important; color: var(--ui-muted) !important; margin-top: 2px !important; }
  @media (max-width: 640px) {
    .app-title { border-radius: 0 !important; box-shadow: none !important; padding: 7px 10px !important; text-align: left !important; }
    .app-title-main { font-size: 15px !important; }
    .map-legend { box-shadow: none !important; border: 1px solid var(--ui-line) !important; }
    .toggle-band { font-family: var(--ui-font); }
    .tb-head { color: var(--ui-accent); text-transform: uppercase; letter-spacing: .06em; font-size: 9.5px; }
  }
</style>
"""


SURFACE_URL = "https://lazy.invalid/parking_surface.png"     # becomes a relative file URL after saving

LAZY_JS = """
window.addEventListener('load', function() {
  // Big layers that start hidden: their data lives in layers/*.js and loads the first time they are shown
  var map = __MAP__, lazy = __LAZY__, done = {};
  function load(n) {
    if (!done[n]) done[n] = new Promise(function(resolve) {
      var s = document.createElement('script'); s.src = 'layers/' + n + '.js'; s.async = true;
      s.onload = s.onerror = function() { resolve(); };
      document.head.appendChild(s);
    });
    return done[n];
  }
  window.__lazyLoad = function(n) { return lazy.indexOf(n) < 0 ? Promise.resolve() : load(n); };
  lazy.forEach(function(n) { if (window[n] && map.hasLayer(window[n])) load(n); });
  map.on('layeradd', function(e) { lazy.forEach(function(n) { if (e.layer === window[n]) load(n); }); });
});
"""


def lazy_names(groups):
    """Names of the GeoJSON layers inside these (hidden at start) groups."""
    return [c.get_name() for g in groups for c in g._children.values() if isinstance(c, folium.GeoJson)]


def split_lazy(path, names):
    """Move the data of the lazy layers out of the page into layers/<name>.js; point the parking
    surface at its own image file."""
    import shutil
    d = path.parent / "layers"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir()
    keep = []
    for line in path.read_text().split("\n"):
        name = line.strip().split("_add(", 1)[0]
        if name in names and line.strip().startswith(name + "_add({"):
            (d / f"{name}.js").write_text(line.strip() + "\n")
        else:
            keep.append(line)
    path.write_text("\n".join(keep).replace(SURFACE_URL, "parking_surface.png"))
    if path.parent.resolve() != (ROOT / "output").resolve():
        shutil.copy(ROOT / "output" / "parking_surface.png", path.parent / "parking_surface.png")


def shrink_coordinates(path):
    """Round map coordinates to 5 decimals (about 1 m) in the embedded GeoJSON: smaller file, faster load."""
    num = re.compile(r"(-?\d{1,3}\.\d{5})\d+")
    lines = path.read_text().split("\n")
    for i, line in enumerate(lines):
        if "_add({" in line and line.lstrip().startswith("geo_json_"):
            lines[i] = num.sub(r"\1", line)
    path.write_text("\n".join(lines))


def main(basemap="light", out=None, extras=None):
    m = folium.Map(location=DEST, zoom_start=9, tiles=None)
    base_layers = add_basemap(m, basemap)
    m.get_root().html.add_child(folium.Element(hatch_svg(CIVIDIS_5 + VIRIDIS_5 + ORANGE_5)))
    m.get_root().header.add_child(folium.Element("<style>.labels-ref { pointer-events: none; }</style>"))
    work_marker = folium.Marker(DEST, tooltip=folium.Tooltip("Work · 333 Dexter Ave N", permanent=True), icon=folium.Icon(color="black", icon="briefcase"), draggable=True)
    work_marker.add_to(m)

    choro = {}   # layer name -> (group, legend_id, legend_html)
    legends = []

    # ---- Block-group choropleths ----
    acs = load_bg_acs()
    bgs = gpd.read_file(DATA / "bg_region_rpz.geojson")
    centers = bgs.to_crs(2926).geometry.centroid.to_crs(4326)
    bgs = bgs[[haversine_km(DEST, (c.y, c.x)) <= BG_RADIUS_KM for c in centers]].reset_index(drop=True)
    bg_geoms = {r["GEOID"]: r.geometry.__geo_interface__ for _, r in bgs.iterrows()}
    # (layer name, ACS key, format, ramp, class method, top-code note)
    #   quantile = breaks at the 20/40/60/80th percentiles of the 40 km block groups
    #   fixed    = breaks at meaningful thresholds
    bg_specs = [
        ("Household income", "income", "${:,.0f}", VIRIDIS_5, "quantile", "kind_money",
         "Census top-codes incomes above $250,000."),
        ("Share of renters", "renter_share", "{:.0f}%", ORANGE_5, [20, 40, 60, 80], "kind_pct", ""),
        ("Median home value", "home_value", "${:,.0f}", CIVIDIS_5, "quantile", "kind_money",
         "Census top-codes home values above $2,000,000."),
        ("Median rent", "rent", "${:,.0f}/mo", CIVIDIS_5, "quantile", "kind_money", ""),
    ]
    for name, key, fmt, colors, method, kind_tag, note in bg_specs:
        kind = "pct" if kind_tag == "kind_pct" else "money"
        vals = {g: acs[g][key] for g in bg_geoms if g in acs and acs[g][key] is not None}
        if method == "quantile":
            breaks = [float(np.percentile(list(vals.values()), q)) for q in (20, 40, 60, 80)]
        else:
            breaks = [float(b) for b in method]
        flags = {g: acs[g]["unreliable"][key] for g in vals}
        group = classed_layer(name, vals, fmt, colors, breaks, bg_geoms, show=False, kind=kind,
                              label_of=lambda g: acs[g]["name"], flags=flags, hatch=False)
        full_note = note
        choro[name] = (group, class_legend_html(f"legend_{len(choro)}", name, colors, breaks, kind, full_note))

    # ---- Test: rent adjusted for home size, by census tract ----
    rs = rent_by_size(bgs[bgs["GEOID"].isin(bg_geoms)])
    if rs:
        rvals, rtips, rflags, rgeoms = rs
        rbreaks = [float(np.percentile(list(rvals.values()), q)) for q in (20, 40, 60, 80)]
        group = classed_layer(RENT_SIZE_LAYER, rvals, "${:,.0f}/mo", CIVIDIS_5, rbreaks, rgeoms, show=False, kind="money",
                              label_of=lambda t: t, flags=rflags, hatch=True, tip_of=lambda t, v: rtips[t])
        choro[RENT_SIZE_LAYER] = (group, class_legend_html(
            f"legend_{len(choro)}", RENT_SIZE_LAYER, CIVIDIS_5, rbreaks, "money",
            "Test. Rent of a typical 1-bedroom at each tract's rent level, so home sizes compare fairly. "
            "Census tracts. Hatched: less reliable, or rents above the Census $3,500 cap."))

    # ---- Price per square foot of recent sales (King County Assessor; build_price_per_sqft.py) ----
    ppsf_path = DATA / "price_per_sqft_bg.json"
    if ppsf_path.exists():
        P = json.loads(ppsf_path.read_text())
        pb, pm = P["bg"], P["meta"]
        vals = {g: o["ppsf"] for g, o in pb.items() if g in bg_geoms}
        breaks = [350.0, 450.0, 550.0, 700.0]     # round dollars; spreads out the expensive end

        def ppsf_tip(g, v):
            o = pb[g]
            where = acs[g]["name"] if g in acs else g
            parts = [f"{where}: ${v:,.0f} per sq ft"]
            sub = [f"houses ${o['house']:,}" for _ in [0] if o["house"]] + [f"condos ${o['condo']:,}" for _ in [0] if o["condo"]]
            if sub:
                parts.append(" · ".join(sub))
            parts.append(f"{o['n']} sales ({o['n_house']} houses, {o['n_condo']} condos)"
                         + (", from nearby blocks: few sales here" if o["nearby"] else ""))
            return "<br>".join(parts)
        group = classed_layer(PPSF_LAYER, vals, "${:,.0f}/sq ft", CIVIDIS_5, breaks, bg_geoms, show=False, kind="money",
                              label_of=lambda g: g, flags={g: pb[g]["nearby"] for g in vals}, hatch=True, tip_of=ppsf_tip)
        choro[PPSF_LAYER] = (group, class_legend_html(
            f"legend_{len(choro)}", PPSF_LAYER, CIVIDIS_5, breaks, "money",
            f"Sales {pm['years']} years to {pm['end']}, adjusted to today's prices. King County only. "
            "Hatched: few sales, so nearby sales are used."))

    # ---- ZIP choropleths ----
    zrows = {r["zip"]: r for r in csv.DictReader(open(DATA / "zip_summary_radius.csv", newline=""))}
    zbounds = json.loads((DATA / "wa_zip_boundaries.geojson").read_text())["features"]
    zgeoms = {f["properties"]["ZCTA5CE10"]: f["geometry"] for f in zbounds if f["properties"]["ZCTA5CE10"] in zrows}
    zip_specs = [
        ("Typical home value by ZIP", "zhvi_home_value_latest", "${:,.0f}", ["#ffffb2", "#fecc5c", "#fd8d3c", "#e31a1c"]),
        ("Typical rent by ZIP", "zori_rent_latest", "${:,.0f}/mo", ["#f7fbff", "#9ecae1", "#4292c6", "#08306b"]),
    ]
    for name, col, fmt, colors in zip_specs:
        vals = {z: float(r[col]) for z, r in zrows.items() if r.get(col)}
        tip = lambda k, v, f, _rows=zrows: f"ZIP {k} ({_rows[k]['city']}): {f.format(v)}"
        group, lo, hi = color_layer(name, vals, fmt, colors, zgeoms, show=False, tooltip_extra=tip)
        choro[name] = (group, legend_html(f"legend_{len(choro)}", name, fmt, colors, lo, hi))

    # Default layer on
    for name, (group, leg) in choro.items():
        group.add_to(m)
        legends.append(leg)

    # ---- Overlays ----
    rpz = gpd.read_file(DATA / "rpz.geojson").set_crs(2926, allow_override=True).to_crs(4326)
    rpz_group = folium.FeatureGroup(name="Permit parking zones (RPZ)", show=False)
    folium.GeoJson(
        json.loads(rpz.to_json()),
        style_function=lambda _: {"color": "#7b3294", "weight": 2, "fillColor": "#c2a5cf", "fillOpacity": 0.25, "className": "ov-rpz"},
        tooltip=folium.GeoJsonTooltip(fields=["NAME"], aliases=["Zone:"]),
    ).add_to(rpz_group)
    rpz_group.add_to(m)

    park_group = folium.FeatureGroup(name=PARK_LAYER, show=False)
    park_path = DATA / "parking_occupancy.geojson"
    if park_path.exists():
        park = json.loads(park_path.read_text())
        for f in park["features"]:
            f["properties"] = {"occ": f["properties"]["occ"], "tip": parking_tip(f["properties"])}
        folium.GeoJson(
            park,
            style_function=lambda f: {"color": parking_color(f["properties"]["occ"]), "weight": 4, "opacity": 0.95,
                                      "lineCap": "butt", "className": "ov-park"},
            highlight_function=lambda _: {"weight": 7},
            tooltip=folium.GeoJsonTooltip(fields=["tip"], labels=False),
        ).add_to(park_group)
    else:
        print("note: data/parking_occupancy.geojson missing; run build_parking_occupancy.py")
    park_group.add_to(m)

    est_group = folium.FeatureGroup(name=EST_LAYER, show=False)
    est_blocks = folium.FeatureGroup(name="Street parking pressure: blocks", show=False, control=False)
    surf_meta = json.loads((ROOT / "output" / "parking_surface.json").read_text())
    folium.raster_layers.ImageOverlay(
        SURFACE_URL, bounds=surf_meta["bounds"], opacity=1, interactive=False,
        className="ov-surface", zindex=1).add_to(est_group)
    est = gpd.read_file(DATA / "parking_photo_estimate.geojson")
    est = est.dissolve(by="UNITDESC", aggfunc={"seg_spaces": "first", "vehicles": "first", "photos": "first",
                                                "latest": "first", "offhours": "first", "block_ratio": "first"}).reset_index()
    est["geometry"] = est.geometry.simplify(0.00002)
    t = (est["block_ratio"].clip(upper=surf_meta["cap"]) / surf_meta["vmax"]).to_numpy()
    est["color"] = ["#%02x%02x%02x" % tuple(int(round(c)) for c in rgb) for rgb in surface_ramp(t)]
    est["tip"] = [estimate_tip(r) for r in est.to_dict("records")]
    full = (est["block_ratio"] >= FULL_RATIO) & (est["photos"] >= FULL_PHOTOS) & (est["seg_spaces"] >= FULL_SPACES)
    est.loc[full, "tip"] = "<b style='color:#c00018'>Usually full</b> · " + est.loc[full, "tip"]
    folium.GeoJson(
        json.loads(est.loc[full, ["tip", "geometry"]].to_json()),
        style_function=lambda _: {"color": FULL_COLOR, "weight": 4, "opacity": 1, "lineCap": "round", "className": "ov-full"},
        highlight_function=lambda _: {"weight": 8},
        tooltip=folium.GeoJsonTooltip(fields=["tip"], labels=False),
    ).add_to(est_group)
    est = est[~full]
    folium.GeoJson(
        json.loads(est[["color", "tip", "geometry"]].to_json()),
        style_function=lambda f: {"color": f["properties"]["color"], "weight": 4, "opacity": 1,
                                  "lineCap": "round", "className": "ov-est"},
        highlight_function=lambda _: {"weight": 7},
        tooltip=folium.GeoJsonTooltip(fields=["tip"], labels=False),
    ).add_to(est_blocks)
    est_group.add_to(m)
    est_blocks.add_to(m)

    iso_groups = {}
    for label, fname in [("Bike to work", "isochrones_bike.geojson"), ("Drive time", "isochrones_drive.geojson")]:
        fc = json.loads((ROOT / "output" / fname).read_text())
        grp = folium.FeatureGroup(name=label, show=(label == "Drive time"))  # only drive on by default
        for feat in sorted(fc["features"], key=lambda f: -f["properties"]["minutes"]):
            mins = feat["properties"]["minutes"]
            folium.GeoJson(
                feat,
                style_function=lambda _, c=ISO_COLORS[mins]: {"fillColor": c, "color": "#1b1b1b", "weight": 0.8, "fillOpacity": 0.5, "className": "ov-iso"},
                tooltip=f"{label}: {mins} min",
            ).add_to(grp)
        grp.add_to(m)
        iso_groups[label] = grp

    # ---- Phone toggle band (above the map; hidden on desktop) ----
    band_columns = [
        ("Commute", [("Bike to work", "Bike"), ("Drive time", "Drive")]),
        ("Renting", [("Share of renters", "Share"), ("Median rent", "Rent"), (RENT_SIZE_LAYER, "Same size"),
                    ("Typical rent by ZIP", "ZIP")]),
        ("Parking", [(EST_LAYER, "Pressure"), ("Permit parking zones (RPZ)", "Permits"), (PARK_LAYER, "Full")]),
        ("Buying", [("Median home value", "Value"), (PPSF_LAYER, "$/sq ft"), ("Household income", "Income"),
                        ("Typical home value by ZIP", "ZIP")]),
    ]
    band_object = {**{k: v[0] for k, v in choro.items()}, "Permit parking zones (RPZ)": rpz_group, PARK_LAYER: park_group, EST_LAYER: est_group,
                   "Bike to work": iso_groups["Bike to work"], "Drive time": iso_groups["Drive time"]}
    cols_html = ""
    for heading, items in band_columns:
        rows = "".join(
            f'<label class="tb-item"><input type="checkbox" data-layer="{band_object[name].get_name()}">'
            f'<span>{html.escape(short)}</span></label>'
            for name, short in items)
        width_class = "tb-col-narrow" if heading == "Commute" else "tb-col-wide"
        cols_html += f'<div class="tb-col {width_class}"><div class="tb-head">{heading}</div><div class="tb-items">{rows}</div></div>'
    m.get_root().html.add_child(folium.Element(f'<div id="toggle-band" class="toggle-band">{cols_html}</div>'))

    add_work_prompt(m, work_marker.get_name(), iso_groups["Bike to work"].get_name(),
                    iso_groups["Drive time"].get_name())
    add_satellite_switch(m, base_layers, iso_groups["Bike to work"].get_name(),
                         iso_groups["Drive time"].get_name())
    add_place_labels(m)

    # Group the menu into four buckets. Each layer is listed once.
    bucket_members = {
        "Commute": [iso_groups["Bike to work"], iso_groups["Drive time"]],
        "Renting": [choro["Share of renters"][0], choro["Median rent"][0]]
                   + ([choro[RENT_SIZE_LAYER][0]] if RENT_SIZE_LAYER in choro else []) + [choro["Typical rent by ZIP"][0]],
        "Parking": [est_group, rpz_group, park_group],
        "Buying": [choro["Median home value"][0]] + ([choro[PPSF_LAYER][0]] if PPSF_LAYER in choro else [])
                  + [choro["Household income"][0], choro["Typical home value by ZIP"][0]],
    }
    lazy = lazy_names([g for k in bucket_members if k != "Commute" for g in bucket_members[k]] + [est_blocks])
    m.get_root().script.add_child(folium.Element(
        LAZY_JS.replace("__MAP__", m.get_name()).replace("__LAZY__", json.dumps(lazy))))
    folium.plugins.GroupedLayerControl(groups=bucket_members, collapsed=False, exclusive_groups=False).add_to(m)

    for leg in legends:
        m.get_root().html.add_child(folium.Element(leg))
    m.get_root().html.add_child(folium.Element(iso_key_html()))
    m.get_root().html.add_child(folium.Element(parking_legend_html()))
    m.get_root().html.add_child(folium.Element(estimate_legend_html(surf_meta, int(full.sum()))))
    # Block lines only at street level, and only while the parking-pressure layer is on
    m.get_root().html.add_child(folium.Element(f"""<script>
    window.addEventListener('load', function() {{
      var map = {m.get_name()}, surf = {est_group.get_name()}, blocks = {est_blocks.get_name()};
      function sync() {{
        var street = map.getZoom() >= {EST_ZOOM}, want = map.hasLayer(surf) && street;
        // At street level the surface steps back so the block lines and street names read clearly
        surf.eachLayer(function(l) {{ if (l.setOpacity) l.setOpacity(street ? 0.35 : 1); }});
        if (want && !map.hasLayer(blocks)) map.addLayer(blocks);
        if (!want && map.hasLayer(blocks)) map.removeLayer(blocks);
      }}
      map.on('zoomend', sync);
      map.on('overlayadd overlayremove', sync);
      surf.on('add remove', function() {{ setTimeout(sync, 0); }});
      sync();
    }});
    </script>"""))
    m.get_root().html.add_child(folium.Element(f"""<script>
    window.addEventListener('load', function() {{
      var map = {m.get_name()}, lyr = {est_group.get_name()}, leg = document.getElementById('est_legend');
      function sync() {{ leg.style.display = map.hasLayer(lyr) ? 'block' : 'none'; }}
      map.on('layeradd layerremove', sync); sync();
    }});
    </script>"""))
    m.get_root().html.add_child(folium.Element(f"""<script>
    window.addEventListener('load', function() {{
      var map = {m.get_name()}, lyr = {park_group.get_name()}, leg = document.getElementById('park_legend');
      function sync() {{ leg.style.display = map.hasLayer(lyr) ? 'block' : 'none'; }}
      map.on('layeradd layerremove', sync); sync();
    }});
    </script>"""))

    # ---- Only one color layer at a time; legend follows the active layer ----
    js_names = {i: g.get_name() for i, (name, (g, _)) in enumerate(choro.items())}
    label_names = {i: name for i, (name, _) in enumerate(choro.items())}
    legend_ids = {i: f"legend_{i}" for i in range(len(choro))}
    exclusive_js = f"""
    window.addEventListener('load', function() {{
      var map = {m.get_name()};
      var modes = {json.dumps(js_names)};
      var labelNames = {json.dumps(label_names)};
      var legendIds = {json.dumps(legend_ids)};
      var layerInfo = {json.dumps(LAYER_INFO)};
      function labelText(l) {{
        var c = l.cloneNode(true);
        c.querySelectorAll('.lyr-info, .info-ico').forEach(function(n) {{ n.remove(); }});
        return c.textContent.trim();
      }}
      document.querySelectorAll('.leaflet-control-layers label').forEach(function(l) {{
        var t = labelText(l);
        if (!layerInfo[t]) return;
        // Find the span holding just the layer name (not the checkbox), so hover applies to the words only
        var nameSpan = null;
        l.querySelectorAll('span').forEach(function(sp) {{
          if (!nameSpan && !sp.querySelector('input') && !sp.classList.contains('lyr-info') && sp.textContent.trim() === t) {{
            nameSpan = sp;
          }}
        }});
        if (!nameSpan) {{
          // Fallback: wrap the bare text nodes of the label in a span
          nameSpan = document.createElement('span');
          Array.from(l.childNodes).forEach(function(n) {{
            if (n.nodeType === 3 && n.textContent.trim()) nameSpan.appendChild(n);
          }});
          l.appendChild(nameSpan);
        }}
        nameSpan.classList.add('lyr-name');
        l.style.position = 'relative';
        // Visible info icon: works on touch screens, where there is no hover.
        var ico = document.createElement('span');
        ico.className = 'info-ico';
        ico.textContent = 'ⓘ';
        ico.addEventListener('click', function(e) {{
          e.preventDefault(); e.stopPropagation();   // don't tick the layer
          var wasOpen = nameSpan.classList.contains('open');
          document.querySelectorAll('.lyr-name.open').forEach(function(n) {{ n.classList.remove('open'); }});
          if (!wasOpen) nameSpan.classList.add('open');
        }});
        nameSpan.appendChild(ico);
        var pop = document.createElement('span');
        pop.className = 'lyr-info';
        pop.innerHTML = layerInfo[t].replace(' Source: ', '<br><b>Source:</b> ');
        l.appendChild(pop);  // sibling of the name, positioned against the whole row
      }});
      function untick(label) {{
        document.querySelectorAll('.leaflet-control-layers-overlays label').forEach(function(l) {{
          if (labelText(l) === label) {{
            var box = l.querySelector('input'); if (box) box.checked = false;
          }}
        }});
      }}
      function showLegendFor(key) {{
        for (var k in legendIds) {{
          var el = document.getElementById(legendIds[k]);
          if (el) el.style.display = (k === key) ? 'block' : 'none';
        }}
      }}
      for (var k in modes) {{
        if (map.hasLayer(window[modes[k]])) showLegendFor(k);
      }}

      var isoTitle = document.querySelector('#iso_legend .iso-title');
      if (isoTitle) isoTitle.addEventListener('click', function() {{
        document.getElementById('iso_legend').classList.toggle('open');
      }});
      document.addEventListener('click', function(e) {{
        if (!e.target.closest || !e.target.closest('.lyr-name')) {{
          document.querySelectorAll('.lyr-name.open').forEach(function(n) {{ n.classList.remove('open'); }});
        }}
      }});
      // Double-clicks on the layer menu and legends should not reach the map (which would zoom or recenter)
      document.querySelectorAll('.leaflet-control-container, .map-legend').forEach(function(el) {{
        el.addEventListener('dblclick', function(e) {{ e.stopPropagation(); }});
      }});
      // When a color layer is turned off, hide its legend
      map.on('layerremove', function(e) {{
        for (var mode in modes) {{
          if (e.layer === window[modes[mode]]) {{
            var el = document.getElementById(legendIds[mode]);
            if (el) el.style.display = 'none';
          }}
        }}
      }});
      map.on('layeradd', function(e) {{
        for (var mode in modes) {{
          var other = window[modes[mode]];
          if (other && e.layer === other) {{
            for (var m2 in modes) {{
              if (m2 !== mode) {{
                var lyr = window[modes[m2]];
                if (lyr && map.hasLayer(lyr)) {{ map.removeLayer(lyr); untick(labelNames[m2]); }}
              }}
            }}
            showLegendFor(mode);
          }}
        }}
      }});
    }});
    """
    m.get_root().script.add_child(folium.Element(exclusive_js))
    band_js = """
    window.addEventListener('load', function() {
      var map = __MAP__;
      var boxes = Array.prototype.slice.call(document.querySelectorAll('#toggle-band input[type=checkbox]'));
      boxes.forEach(function(b) {
        b.addEventListener('change', function() {
          var lyr = window[b.dataset.layer];
          if (b.checked) map.addLayer(lyr); else map.removeLayer(lyr);
        });
      });
      function sync() {
        boxes.forEach(function(b) { b.checked = map.hasLayer(window[b.dataset.layer]); });
      }
      map.on('layeradd layerremove', sync);
      sync();
    });
    """.replace("__MAP__", m.get_name())
    m.get_root().script.add_child(folium.Element(band_js))

    # Commute Times key: visible only while Bike or Drive is on (desktop and phone)
    key_js = """
    window.addEventListener('load', function() {
      var map = __MAP__;
      var commuteLayers = [window.__BIKE__, window.__DRIVE__];
      var key = document.getElementById('iso_legend');
      function syncKey() {
        var on = commuteLayers.some(function(l) { return map.hasLayer(l); });
        if (key) key.style.display = on ? 'block' : 'none';
        var t = key && key.querySelector('.iso-title-text');
        if (t) t.textContent = map.hasLayer(window.__BIKE__) ? 'Bike to work' : (window.__driveTitle || 'Drive time');
      }
      window.syncIsoTitle = syncKey;
      map.on('layeradd layerremove', syncKey);
      syncKey();
    });
    """.replace("__MAP__", m.get_name()).replace("__BIKE__", iso_groups["Bike to work"].get_name()).replace("__DRIVE__", iso_groups["Drive time"].get_name())
    m.get_root().script.add_child(folium.Element(key_js))

    # Bike and Drive are one-at-a-time: turning one on turns the other off (and unticks its box)
    commute_js = """
    window.addEventListener('load', function() {
      var map = __MAP__;
      var pair = [[window.__BIKE__, 'Bike to work'], [window.__DRIVE__, 'Drive time']];
      function nameOf(label) {
        var c = label.cloneNode(true);
        c.querySelectorAll('.lyr-info, .info-ico').forEach(function(n) { n.remove(); });
        return c.textContent.trim();
      }
      function untick(name) {
        document.querySelectorAll('.leaflet-control-layers-overlays label').forEach(function(l) {
          if (nameOf(l) === name) { var box = l.querySelector('input'); if (box) box.checked = false; }
        });
      }
      map.on('layeradd', function(e) {
        pair.forEach(function(p, i) {
          if (e.layer === p[0]) {
            var other = pair[1 - i];
            if (map.hasLayer(other[0])) { map.removeLayer(other[0]); untick(other[1]); }
          }
        });
      });
    });
    """.replace("__MAP__", m.get_name()).replace("__BIKE__", iso_groups["Bike to work"].get_name()).replace("__DRIVE__", iso_groups["Drive time"].get_name())
    m.get_root().script.add_child(folium.Element(commute_js))



    m.get_root().header.add_child(folium.Element("""
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
      /* Legends: desktop = bottom-left (values) and bottom-right (commute key) */
      .map-legend { position: fixed; z-index: 9999; background: #fff; padding: 10px 12px; border-radius: 6px;
        box-shadow: 0 0 6px rgba(0,0,0,.3); font: 12px var(--ui-font); width: 240px; box-sizing: border-box; }
      .color-legend { display: none; left: 50px; bottom: 30px; }
      .legend-title { border-bottom: 1px dotted #888; }
      .grad { width: 100%; height: 12px; margin: 6px 0 2px; }
      .grad-labels { display: flex; justify-content: space-between; }
      .legend-note { color: #666; margin-top: 4px; }
      .cls-row { display: flex; margin-top: 6px; }
      .cls { flex: 1 1 0; min-width: 0; text-align: center; }
      .cls .sw { height: 12px; border: 1px solid #555; }
      .cls .lbl { font-size: 9px; line-height: 1.2; margin-top: 2px; color: #222; }
      .iso-key { right: 20px; bottom: 30px; width: 290px; }
      .park-legend { display: none; left: 50px; bottom: 140px; }
      .est-legend { display: none; left: 300px; bottom: 170px; }
      .cov-row { display: flex; align-items: center; gap: 6px; margin-top: 4px; }
      .cov-row .ln { width: 22px; height: 4px; flex: none; }
      .iso-rows { display: flex; }
      .iso-row { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; align-items: stretch; text-align: center; font-size: 10px; color: #222; }
      .swatch { display: block; width: 100%; height: 12px; margin: 0; border: none; }

      /* Layer info popups */
      .info-ico { display: inline-block; margin-left: 4px; color: #2b5c8a; font-weight: bold; }
      .lyr-info {
        display: none; position: absolute; right: 100%; top: 0; margin-right: 14px; z-index: 10000;
        width: 280px; background: #fff; border: 1px solid #999; border-radius: 4px;
        padding: 8px 10px; box-shadow: 0 2px 8px rgba(0,0,0,.25);
        font: 12px/1.4 var(--ui-font); color: #222; white-space: normal;
      }
      .lyr-name { display: inline-block; margin-left: 6px; transform-origin: left center; transition: transform .12s ease; }
      .lyr-name:hover { transform: scale(1.08); }
      .lyr-name:hover ~ .lyr-info, .lyr-name.open ~ .lyr-info { display: block; }

      /* Phone toggle band: hidden everywhere by default; shown only on small screens (see below) */
      .toggle-band { display: none; }

      /* Phones and small tablets: map on top, legends in a panel below it (nothing floats over the map) */
      @media (max-width: 640px) {
        .leaflet-control-layers { display: none !important; }
        .toggle-band { display: grid; grid-template-columns: 0.6fr 1fr 1fr 1fr; order: 0; background: #fff;
          border-bottom: 1px solid #ccc; font: 12px var(--ui-font); }
        .tb-col { padding: 3px 4px; border-right: 1px solid #e0e0e0; }
        .tb-col:last-child { border-right: none; }
        .tb-items { display: block; }
        .tb-col-wide .tb-items { display: flex; flex-wrap: wrap; }
        .tb-col-wide .tb-item { width: 50%; box-sizing: border-box; padding-right: 4px; }
        .tb-head { font-weight: bold; font-size: 10px; color: #2b5c8a; text-align: center; margin-bottom: 1px; line-height: 1.2; }
        .tb-item { display: flex; align-items: center; gap: 3px; min-height: 18px; font-size: 10px; line-height: 1.1; color: #222; }
        .tb-item input { width: 13px; height: 13px; margin: 0; flex: 0 0 auto; }
        .folium-map { order: 1; }
        .map-legend { order: 2; }
        html, body { height: 100% !important; margin: 0; }
        .folium-map { flex: 1 1 auto; height: auto !important; min-height: 45vh; }
        /* Put the map first and the legends/commute key below it on phones */
        body { display: flex !important; flex-direction: column; }
        .folium-map { order: 0; }
        .map-legend { order: 1; }
        .map-legend { position: static !important; width: auto; margin: 8px; box-shadow: none; border: 1px solid #ddd; }
        .color-legend { display: none; }
        .iso-key { margin-top: 0; }
        /* One continuous band: colors meet edge to edge, with the minute labels directly below */
        .iso-rows { display: flex; gap: 0; }
        .iso-row { flex: 1 1 0; margin: 0; display: flex; flex-direction: column; align-items: stretch;
          text-align: center; font-size: 9px; line-height: 1.2; color: #333; min-width: 0; }
        .iso-row .swatch { display: block; width: 100%; height: 14px; margin: 0; border: none; }
        .leaflet-control-layers-list { max-height: 60vh; overflow-y: auto; }
        .lyr-info { right: auto; left: 0; top: 100%; margin: 4px 0 0 0; width: min(260px, 75vw); }
      }
    </style>
    """))

    # ---- Title: browser tab + header (floating on desktop, slim bar on phones) ----
    m.get_root().header.add_child(folium.Element("<title>Seattle Housing, Parking &amp; Commute</title>"))
    m.get_root().html.add_child(folium.Element(
        '<div class="app-title">'
        '<div class="app-title-main">Seattle Housing, Parking &amp; Commute</div>'
        '<div class="app-title-sub">Rent, street parking and time to work, block by block</div>'
        '</div>'))
    m.get_root().header.add_child(folium.Element("""
    <style>
      /* Map title: kicker / title / subtitle hierarchy on a translucent panel, accent bar in the UI blue */
      .app-title { position: absolute; top: 10px; left: 50%; transform: translateX(-50%); z-index: 1000;
        max-width: min(460px, 56vw); padding: 8px 14px 9px 12px; pointer-events: none;
        background: rgba(255,255,255,.86); -webkit-backdrop-filter: blur(6px); backdrop-filter: blur(6px);
        border-left: 3px solid #2b5c8a; border-radius: 4px; box-shadow: 0 2px 10px rgba(20,33,47,.18);
        font-family: "Inter", system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; text-align: left; }
      .app-kicker { font-size: 10px; font-weight: 700; letter-spacing: .14em; text-transform: uppercase; color: #2b5c8a; }
      .app-title-main { font-size: 18px; font-weight: 700; letter-spacing: -.01em; line-height: 1.15; color: #14212f; margin-top: 1px; }
      .app-title-sub { font-size: 11.5px; line-height: 1.35; color: #4a5562; margin-top: 3px; }
      @media (max-width: 640px) {
        .app-title { position: static; transform: none; order: -1; max-width: none; border-radius: 0; box-shadow: none;
          -webkit-backdrop-filter: none; backdrop-filter: none; background: #fff;
          border-left: none; border-bottom: 1px solid #dde2e8; padding: 6px 10px;
          display: flex; align-items: baseline; gap: 6px; }
        .app-kicker { font-size: 9px; }
        .app-kicker::after { content: "\\00b7"; margin-left: 6px; color: #9aa4ae; letter-spacing: 0; }
        .app-title-main { font-size: 14px; margin-top: 0; }
        .app-title-sub { display: none; }
      }
    </style>
    """))

    # ---- Theme: one font, soft rounded panels, consistent accent (added last so it wins) ----
    m.get_root().header.add_child(folium.Element(THEME_CSS))

    if extras:      # add-on interface (redesign.py): gets the map and the names of its layers
        layers = {"drive": iso_groups["Drive time"], "bike": iso_groups["Bike to work"], "pressure": est_group,
                  "rpz": rpz_group, "sdot": park_group, "rent": choro["Median rent"][0],
                  "home": choro["Median home value"][0], "income": choro["Household income"][0],
                  "renters": choro["Share of renters"][0]}
        if RENT_SIZE_LAYER in choro:
            layers["rentsize"] = choro[RENT_SIZE_LAYER][0]
        if PPSF_LAYER in choro:
            layers["ppsf"] = choro[PPSF_LAYER][0]
        layers["zrent"] = choro["Typical rent by ZIP"][0]
        layers["zhome"] = choro["Typical home value by ZIP"][0]
        extras(m, {"marker": work_marker.get_name(), "layers": {k: g.get_name() for k, g in layers.items()},
                   "parkingNames": [EST_LAYER, "Permit parking zones (RPZ)", PARK_LAYER],
                   "objects": dict(layers, blocks=est_blocks), "info_names": {
                       "drive": "Drive time", "bike": "Bike to work", "pressure": EST_LAYER, "rpz": "Permit parking zones (RPZ)",
                       "sdot": PARK_LAYER, "rent": "Median rent", "rentsize": RENT_SIZE_LAYER, "ppsf": PPSF_LAYER,
                       "home": "Median home value", "income": "Household income", "renters": "Share of renters",
                       "zrent": "Typical rent by ZIP", "zhome": "Typical home value by ZIP"},
                   "geo": {k: lazy_names([layers[k]]) for k in ("rent", "rentsize", "ppsf", "home", "income")
                           if k in layers}})
    Path(out or OUT).parent.mkdir(parents=True, exist_ok=True)
    m.save(str(out or OUT))
    t = traffic_json()
    if t != "null":
        (Path(out or OUT).parent / "traffic_data.js").write_text(f"window.__trafficLoaded({t});\n")
    shrink_coordinates(Path(out or OUT))
    split_lazy(Path(out or OUT), set(lazy))
    print(f"Saved {OUT}: {len(bg_geoms)} block groups, {len(zgeoms)} ZIPs, {len(choro)} color layers")


if __name__ == "__main__":
    main()
