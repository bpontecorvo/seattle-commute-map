"""
Redesign prototype: a guided interface on top of the combined map (plot_combined_map.py).

  - Three mode cards (Commute, Parking, Cost) instead of a layer checklist; each picks its layers
    and flies the map to a view chosen for it. "All layers" opens the full list.
  - A rush-hour timeline along the bottom (play button, sky-colored track, live stat), driving
    the existing traffic rings.
  - Click anywhere for a place card: drive time by hour, bike time, parking, rent and price.
  - A short guided tour on the first visit.

Writes output/redesign/index.html (plus its data files). The live map is not touched.
    python redesign.py
"""
import base64
import json
from pathlib import Path

import folium
import geopandas as gpd
import numpy as np
from pyproj import Geod
from shapely.geometry import shape
from shapely.ops import unary_union

import plot_combined_map as pcm

ROOT = Path(__file__).parent
OUT = ROOT / "output" / "redesign" / "index.html"
STAT_MIN = 30                      # the timeline's stat: area within a 30-minute drive
GRID_DEG = (0.0009, 0.0013)        # parking lookup grid, about 100 m


def traffic_stats():
    """Share of the area within STAT_MIN minutes, compared with empty roads, for each hour and direction."""
    t = json.loads((ROOT / "output" / "traffic_isochrones.json").read_text())
    geod = Geod(ellps="WGS84")

    def area(feats):
        g = unary_union([shape(f["geometry"]).buffer(0) for f in feats if f["minutes"] <= STAT_MIN])
        return abs(geod.geometry_area_perimeter(g)[0]) / 1e6

    free = area(t["home"][str(t["baseline"])])
    out = {"free_km2": round(free), "minutes": STAT_MIN}
    for d in ("to", "home"):
        for h, feats in t.get(d, {}).items():
            a = area(feats)
            out[f"{d}{h}"] = {"km2": round(a), "pct": round(100 * (a / free - 1))}
    return out


def parking_grid():
    """Percentile of street-parking pressure (200 m median, cars per legal space) on a ~100 m grid.
    Bytes 0-100; 255 = no photographed block within 200 m."""
    meta = json.loads((ROOT / "output" / "parking_surface.json").read_text())
    (lat0, lon0), (lat1, lon1) = meta["bounds"]
    est = gpd.read_file(ROOT / "data" / "parking_photo_estimate.geojson")[["UNITDESC", "ratio", "geometry"]]
    est = est.dropna(subset=["ratio"]).drop_duplicates("UNITDESC").to_crs(32610)
    est["geometry"] = est.geometry.interpolate(0.5, normalized=True)
    est["pctl"] = (est["ratio"].rank(pct=True) * 100).round().clip(0, 100).astype(int)
    lats = np.arange(lat0, lat1, GRID_DEG[0])
    lons = np.arange(lon0, lon1, GRID_DEG[1])
    LON, LAT = np.meshgrid(lons, lats)
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(LON.ravel(), LAT.ravel()), crs=4326).to_crs(32610)
    j = gpd.sjoin_nearest(pts, est[["pctl", "geometry"]], max_distance=200, how="left")
    j = j[~j.index.duplicated()]
    vals = j["pctl"].fillna(255).astype(np.uint8).to_numpy()
    return {"lat0": lat0, "lon0": lon0, "dlat": GRID_DEG[0], "dlon": GRID_DEG[1],
            "nlat": len(lats), "nlon": len(lons), "data": base64.b64encode(vals.tobytes()).decode()}


ICONS = {
    "commute": '<svg viewBox="0 0 24 24"><path d="M5 16V11l2-5h10l2 5v5M5 16h14M5 16v2.5M19 16v2.5M7.5 13.2h.01M16.5 13.2h.01M5 11h14"/></svg>',
    "parking": '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="4"/><path d="M10 16.5v-9h3.2a2.7 2.7 0 0 1 0 5.4H10"/></svg>',
    "cost": '<svg viewBox="0 0 24 24"><path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/><path d="M13.6 11.2c-.4-.6-1-.9-1.7-.9-.9 0-1.7.5-1.7 1.3 0 1.8 3.5 1 3.5 2.8 0 .8-.8 1.3-1.8 1.3-.8 0-1.5-.4-1.8-1M12 9.4v1M12 15.7v1"/></svg>',
}

RD_CSS = """
<style>
  /* ---------- Redesign prototype ---------- */
  body.rd .leaflet-control-layers, body.rd .traffic-ctl { display: none !important; }
  body.rd.rd-all .leaflet-control-layers { display: block !important; margin-top: 64px !important; }

  /* Phones: the map on top, a bottom sheet with the modes, the timeline and the legend */
  body.rd-phone .toggle-band, body.rd-phone .opacity-ctl, body.rd-phone .leaflet-control-zoom { display: none !important; }
  .rd-sheet { order: 5; flex: none; position: relative; z-index: 1001; background: #fff; font-family: var(--ui-font);
    border-top: 1px solid #dde2e8; box-shadow: 0 -6px 18px rgba(20,33,47,.10); padding: 10px 0 calc(8px + env(safe-area-inset-bottom)); }
  .rd-tabs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; padding: 0 10px; }
  .rd-tab { all: unset; box-sizing: border-box; display: flex; align-items: center; justify-content: center; gap: 7px;
    padding: 7px 4px; border-radius: 12px; font-size: 13.5px; font-weight: 650; color: #2c3a49; background: #f1f4f7; cursor: pointer; }
  .rd-tab .rd-ico { width: 26px; height: 26px; border-radius: 8px; }
  .rd-tab .rd-ico svg { width: 17px; height: 17px; }
  .rd-tab.on { background: color-mix(in srgb, var(--c) 10%, white); color: var(--c); box-shadow: inset 0 0 0 1.5px var(--c); }
  .rd-tab.on .rd-ico { background: var(--c); color: #fff; }
  .rd-chiprow { display: flex; gap: 6px; overflow-x: auto; padding: 9px 10px 2px; scrollbar-width: none; }
  .rd-chiprow::-webkit-scrollbar { display: none; }
  .rd-chiprow .rd-chip { flex: none; font-size: 12.5px; padding: 5px 11px; }
  .rd-chiprow .rd-tourlink { background: none; color: #1d4f86; font-weight: 600; margin-left: auto; }
  body.rd-phone .rd-tl { position: relative; left: auto; bottom: auto; transform: none; width: auto; min-width: 0;
    margin: 8px 10px 0; box-shadow: none; background: #f5f7fa; border-radius: 12px;
    grid-template-columns: auto 1fr auto; gap: 2px 10px; padding: 8px 10px 2px; }
  body.rd-phone .rd-tl.hide { display: none; }
  body.rd-phone .rd-track { grid-column: 1 / -1; margin: 12px 9px 0; }
  body.rd-phone .rd-play { grid-row: 1; grid-column: 1; }
  body.rd-phone .rd-now { grid-row: 1; grid-column: 2; }
  body.rd-phone .rd-stat { grid-row: 1; grid-column: 3; }
  body.rd-phone .rd-track { grid-row: 2; }
  body.rd-phone .app-title .rd-tour-btn { display: none; }
  body.rd-phone .rd-play { width: 36px; height: 36px; }
  body.rd-phone .rd-time { font-size: 20px; }
  body.rd-phone .rd-stat b { font-size: 22px; }
  body.rd-phone .rd-stat small { max-width: 130px; margin-left: auto; }
  body.rd-phone .rd-none { display: none; }
  body.rd-phone .rd-rush span { font-size: 8.5px; }
  .rd-legends .map-legend { position: static !important; width: auto !important; margin: 6px 12px 0 !important; padding: 2px 0 !important;
    border: none !important; box-shadow: none !important; background: transparent !important; }
  .rd-legends .legend-note { display: none; }
  body.rd-phone .rd-place { left: 8px; right: 8px; top: auto; bottom: 22px; width: auto; max-height: 74%; }
  body.rd-phone .rd-tour { left: 8px; right: 8px; top: 8px; width: auto; padding: 14px 16px 12px; }
  body.rd-phone .rd-tour h2 { font-size: 17px; }
  body.rd-phone .rd-tour p { font-size: 13px; }

  .rd-dock { position: absolute; top: 10px; right: 10px; z-index: 1001; width: 272px; font-family: var(--ui-font);
    display: flex; flex-direction: column; gap: 8px; }
  .rd-card { all: unset; box-sizing: border-box; cursor: pointer; display: block; background: rgba(255,255,255,.96);
    border-radius: 14px; box-shadow: 0 1px 2px rgba(20,33,47,.08), 0 4px 16px rgba(20,33,47,.10);
    border: 1.5px solid transparent; transition: border-color .2s, box-shadow .2s, transform .2s; overflow: hidden; }
  .rd-card:hover { transform: translateY(-1px); box-shadow: 0 2px 4px rgba(20,33,47,.10), 0 8px 24px rgba(20,33,47,.14); }
  .rd-card.on { border-color: var(--c); }
  .rd-card-top { display: flex; gap: 12px; align-items: center; padding: 11px 13px; }
  .rd-ico { flex: none; width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center;
    background: color-mix(in srgb, var(--c) 13%, white); color: var(--c); transition: background .2s, color .2s; }
  .rd-card.on .rd-ico { background: var(--c); color: #fff; }
  .rd-ico svg { width: 22px; height: 22px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
  .rd-txt b { display: block; font-size: 14.5px; font-weight: 700; color: #14212f; letter-spacing: -.01em; }
  .rd-txt small { display: block; font-size: 12px; color: #5b6674; margin-top: 1px; line-height: 1.3; }
  .rd-ramp { height: 4px; margin: 0 13px; border-radius: 2px; opacity: .9; }
  .rd-card:not(.on) .rd-ramp { opacity: .35; }
  .rd-chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 10px 13px 12px; }
  .rd-card:not(.on) .rd-chips { display: none; }
  .rd-chip { all: unset; cursor: pointer; font-size: 12px; padding: 4px 10px; border-radius: 999px; color: #2c3a49;
    background: #eef1f5; transition: background .15s, color .15s; }
  .rd-chip:hover { background: #e2e7ee; }
  .rd-chip.on { background: var(--c); color: #fff; }
  .rd-chip { display: inline-flex; align-items: center; gap: 6px; }
  .rd-chip .mk { flex: none; width: 11px; height: 11px; box-sizing: border-box; border: 1.5px solid #8794a3; background: #fff; }
  .rd-chip.rad .mk { border-radius: 50%; }
  .rd-chip.chk .mk { border-radius: 3px; position: relative; }
  .rd-chip.on .mk { border-color: #fff; }
  .rd-chip.rad.on .mk { background: #fff; box-shadow: inset 0 0 0 2.5px var(--c); }
  .rd-chip.chk.on .mk { background: #fff; }
  .rd-chip.chk.on .mk::after { content: ''; position: absolute; left: 2.5px; top: 0px; width: 3px; height: 6px;
    border: solid var(--c); border-width: 0 2px 2px 0; transform: rotate(45deg); }
  input.rd-radio { -webkit-appearance: none; appearance: none; width: 13px; height: 13px; border-radius: 50%;
    border: 1.5px solid #6b7684; background: #fff; vertical-align: -2px; margin: 0 2px 0 0; cursor: pointer; }
  input.rd-radio:checked { border-color: #1d4f86; box-shadow: inset 0 0 0 2.5px #fff; background: #1d4f86; }
  .rd-foot { display: flex; justify-content: space-between; padding: 0 4px; }
  .rd-link { all: unset; cursor: pointer; font-size: 12px; color: #3b5168; padding: 3px 6px; border-radius: 6px;
    background: rgba(255,255,255,.85); }
  .rd-link:hover { color: #14212f; background: #fff; }
  body.rd-all .rd-card { display: none; }

  /* Rush-hour timeline */
  .rd-tl { position: absolute; left: 50%; bottom: 18px; transform: translateX(-50%); z-index: 1001;
    width: min(720px, calc(100% - 640px)); min-width: 520px; font-family: var(--ui-font); background: rgba(255,255,255,.97);
    border-radius: 16px; box-shadow: 0 2px 6px rgba(20,33,47,.10), 0 10px 30px rgba(20,33,47,.16);
    display: grid; grid-template-columns: auto 118px 1fr 112px; gap: 14px; align-items: center; padding: 12px 16px 10px 12px;
    transition: opacity .3s, transform .3s; }
  .rd-tl.hide { opacity: 0; pointer-events: none; transform: translate(-50%, 12px); }
  .rd-play { all: unset; cursor: pointer; width: 42px; height: 42px; border-radius: 50%; background: #1d4f86; color: #fff;
    display: grid; place-items: center; box-shadow: 0 2px 8px rgba(29,79,134,.35); transition: transform .15s, background .15s; }
  .rd-play:hover { transform: scale(1.06); background: #173f6c; }
  .rd-play svg { width: 18px; height: 18px; fill: currentColor; }
  .rd-now .rd-dir { font-size: 11px; color: #5b6674; line-height: 1.25; }
  .rd-now .rd-time { font-size: 24px; font-weight: 750; color: #14212f; letter-spacing: -.02em; line-height: 1.1;
    font-variant-numeric: tabular-nums; }
  .rd-track { position: relative; height: 46px; }
  .rd-sky { position: absolute; left: 0; right: 0; top: 8px; height: 16px; border-radius: 8px;
    background: linear-gradient(90deg, #f3b98a 0%, #f8dcb5 10%, #d6e9f8 26%, #cfe5f7 62%, #f7cf96 80%, #d7889a 88%, #5d5a9c 95%, #2e2f5c 100%); }
  .rd-rush { position: absolute; top: 4px; height: 24px; border-radius: 6px; border: 1.5px dashed rgba(170,40,60,.55); }
  .rd-rush span { position: absolute; top: -15px; left: 50%; transform: translateX(-50%); font-size: 9.5px; font-weight: 650;
    letter-spacing: .06em; text-transform: uppercase; color: #a8283c; white-space: nowrap; }
  .rd-range { -webkit-appearance: none; appearance: none; position: absolute; left: -9px; right: -9px; width: calc(100% + 18px);
    top: 4px; height: 24px; background: transparent; margin: 0; cursor: pointer; }
  .rd-range::-webkit-slider-thumb { -webkit-appearance: none; width: 18px; height: 26px; border-radius: 6px; background: #fff;
    border: 2px solid #14212f; box-shadow: 0 1px 4px rgba(0,0,0,.3); }
  .rd-range::-moz-range-thumb { width: 18px; height: 26px; border-radius: 6px; background: #fff; border: 2px solid #14212f; }
  .rd-ticks { position: absolute; left: 0; right: 0; top: 30px; height: 14px; font-size: 10px; color: #6b7684; }
  .rd-ticks span { position: absolute; transform: translateX(-50%); white-space: nowrap; }
  .rd-stat { text-align: right; }
  .rd-stat b { display: block; font-size: 26px; font-weight: 800; letter-spacing: -.03em; color: #a8283c; line-height: 1;
    font-variant-numeric: tabular-nums; transition: color .3s; }
  .rd-stat b.good { color: #1d6b4f; }
  .rd-stat small { display: block; font-size: 10.5px; color: #5b6674; line-height: 1.25; margin-top: 3px; }
  .rd-none { all: unset; cursor: pointer; position: absolute; right: 14px; top: -26px; font-size: 11px; color: #3b5168;
    background: rgba(255,255,255,.95); padding: 3px 9px; border-radius: 999px; box-shadow: 0 1px 4px rgba(20,33,47,.15); }
  .rd-none.on { background: #14212f; color: #fff; }

  /* Place card */
  .rd-place { position: absolute; left: 10px; top: 222px; z-index: 1002; width: 300px; max-height: calc(100% - 250px); overflow: auto; font-family: var(--ui-font);
    background: rgba(255,255,255,.98); border-radius: 16px; box-shadow: 0 2px 6px rgba(20,33,47,.10), 0 12px 32px rgba(20,33,47,.18);
    padding: 14px 16px 12px; animation: rdUp .25s ease-out; }
  @keyframes rdUp { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
  .rd-place h3 { margin: 0; font-size: 16px; font-weight: 750; color: #14212f; letter-spacing: -.01em; padding-right: 22px; }
  .rd-place .sub { font-size: 11.5px; color: #6b7684; margin-top: 1px; }
  .rd-place .x { all: unset; cursor: pointer; position: absolute; top: 10px; right: 12px; font-size: 20px; color: #8a94a1; line-height: 1; }
  .rd-place h4 { margin: 12px 0 4px; font-size: 10.5px; letter-spacing: .07em; text-transform: uppercase; color: #6b7684; font-weight: 650; }
  .rd-place .sum { font-size: 12px; color: #2c3a49; margin-top: 2px; }
  .rd-place .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 12px; }
  .rd-kv span { display: block; font-size: 11px; color: #6b7684; }
  .rd-kv b { display: block; font-size: 15px; font-weight: 700; color: #14212f; font-variant-numeric: tabular-nums; }
  .rd-kv small { display: block; font-size: 10.5px; color: #6b7684; }
  .rd-kv small.up { color: #a8283c; } .rd-kv small.down { color: #1d6b4f; }
  .rd-place .muted { font-size: 11px; color: #8a94a1; }
  .rd-pin { width: 16px !important; height: 16px !important; margin: -8px 0 0 -8px !important; border-radius: 50%;
    background: #fff; border: 3px solid #14212f; box-shadow: 0 1px 6px rgba(0,0,0,.35); }

  /* Tour */
  .rd-tour { position: absolute; left: 10px; top: 222px; z-index: 1003; width: 340px;
    font-family: var(--ui-font); background: #14212f; color: #fff; border-radius: 16px; padding: 18px 20px 14px;
    box-shadow: 0 16px 40px rgba(10,20,30,.35); animation: rdUp .3s ease-out; }
  .rd-tour .step { font-size: 10.5px; letter-spacing: .08em; text-transform: uppercase; color: #9fb3c8; font-weight: 650; }
  .rd-tour h2 { margin: 4px 0 6px; font-size: 20px; font-weight: 750; letter-spacing: -.02em; }
  .rd-tour p { margin: 0; font-size: 13.5px; line-height: 1.45; color: #d9e2ec; }
  .rd-tour .row { display: flex; align-items: center; justify-content: space-between; margin-top: 14px; }
  .rd-tour .dots i { display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: #41546a; margin-right: 5px; }
  .rd-tour .dots i.on { background: #fff; }
  .rd-tour button { all: unset; cursor: pointer; font-size: 13px; padding: 7px 14px; border-radius: 999px; }
  .rd-tour .skip { color: #9fb3c8; } .rd-tour .skip:hover { color: #fff; }
  .rd-tour .next { background: #fff; color: #14212f; font-weight: 650; margin-left: 6px; }
  .rd-tour-btn { all: unset; pointer-events: auto; cursor: pointer; display: inline-block; margin-top: 6px; font-size: 12px; font-weight: 600;
    color: #1d4f86; }
  .rd-tour-btn:hover { text-decoration: underline; }
  .leaflet-marker-icon.rd-pulse { animation: rdPulse 1.2s ease-in-out 3; }
  @keyframes rdPulse { 50% { filter: drop-shadow(0 0 10px rgba(29,79,134,.9)); transform-origin: bottom; } }
  @media (prefers-reduced-motion: reduce) { .rd-place, .rd-tour { animation: none; } }
</style>
"""

RD_JS = """
window.addEventListener('load', function() {
  var phone = window.matchMedia('(max-width: 640px)').matches;       // same breakpoint as the classic phone layout
  var map = __MAP__, CTX = __CTX__, STATS = __STATS__, PARK = __PARK__, ISO = __ISO__, ICONS = __ICONS__;
  var RAMPS = __RAMPS__;
  var reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var L_ = function(k) { return window[CTX.layers[k]]; };
  var box = map.getContainer();
  document.body.classList.add('rd');
  if (phone) document.body.classList.add('rd-phone');
  var fitSoon = null;
  function refit() {             // phones: the sheet changes height, so the map must re-measure
    if (!phone) return;
    clearTimeout(fitSoon); fitSoon = setTimeout(function() { map.invalidateSize({pan: false}); }, 60);
  }

  // ---------------- Modes ----------------
  var MODES = {
    commute: {title: 'Commute', hook: 'How far can you get, and when?', color: '#1d4f86',
              chips: [['drive', 'Drive'], ['bike', 'Bike']], pick: 'drive', view: viewDrive},
    parking: {title: 'Parking', hook: 'Where finding a spot is hard', color: '#b0304f',
              chips: [['pressure', 'Street pressure'], ['rpz', 'Permit zones'], ['sdot', 'City counts']], pick: 'pressure',
              view: function() { fly([47.632, -122.33], 14); }},
    cost: {title: 'Cost', hook: 'What space costs, adjusted for size', color: '#8a6d1a',
           chips: [['ppsf', '$ per sq ft'], ['rentsize', 'Rent, size-adjusted'], ['rent', 'Median rent'],
                   ['home', 'Home value'], ['income', 'Income']], pick: 'ppsf',
           view: function() { fly([47.625, -122.31], 11); }}
  };
  Object.keys(MODES).forEach(function(m) {
    MODES[m].chips = MODES[m].chips.filter(function(c) { return CTX.layers[c[0]]; });
  });
  var state = {mode: 'commute'};

  function fly(center, zoom) {
    if (reduced) map.setView(center, zoom); else map.flyTo(center, zoom, {duration: 1.5});
  }
  function viewDrive() {
    var b = window.__driveExtent ? window.__driveExtent() : null;
    if (!b || !b.isValid()) return;
    var snap = map.options.zoomSnap; map.options.zoomSnap = 0.25;
    if (reduced) map.fitBounds(b, {padding: [8, 8]}); else map.flyToBounds(b, {padding: [8, 8], duration: 1.5});
    map.once('moveend', function() { map.options.zoomSnap = snap; });
  }
  // Layer rules: parking layers are checkboxes (any mix, on top of anything); every other layer is a
  // radio button (turning one on turns the others off), in the cards and in the full layer list.
  var CHECK = ['pressure', 'rpz', 'sdot'];
  var RADIO = Object.keys(CTX.layers).filter(function(k) { return CHECK.indexOf(k) < 0; });
  var isOn = function(k) { return !!L_(k) && map.hasLayer(L_(k)); };
  function add(k) { var l = L_(k); if (l && !map.hasLayer(l)) { map.addLayer(l); map.fire('overlayadd', {layer: l}); } }
  function drop(k) { var l = L_(k); if (l && map.hasLayer(l)) { map.removeLayer(l); map.fire('overlayremove', {layer: l}); } }
  map.on('layeradd', function(e) {
    var k = RADIO.filter(function(r) { return L_(r) === e.layer; })[0];
    if (k) RADIO.forEach(function(o) { if (o !== k) drop(o); });
  });
  var renderSoon = null;
  map.on('layeradd layerremove', function() { clearTimeout(renderSoon); renderSoon = setTimeout(function() { renderDock(); syncTimeline(); markRadios(); }, 30); });

  function setMode(m, opts) {
    opts = opts || {};
    state.mode = m;
    if (opts.clean) CHECK.forEach(drop);
    if (opts.layer && CHECK.indexOf(opts.layer) >= 0) { isOn(opts.layer) ? drop(opts.layer) : add(opts.layer); }
    else if (opts.layer) { MODES[m].pick = opts.layer; add(opts.layer); }
    else if (m === 'parking') {          // the parking view starts clean: no commute or cost colors under it
      RADIO.forEach(drop);
      if (!CHECK.some(isOn)) add('pressure');
    } else if (!MODES[m].chips.some(function(c) { return isOn(c[0]); })) add(MODES[m].pick);
    if (opts.fly !== false) MODES[m].view();
    renderDock(); syncTimeline();
  }
  function chipHtml(m, c) {
    var chk = CHECK.indexOf(c[0]) >= 0;
    return '<button class="rd-chip ' + (chk ? 'chk' : 'rad') + (isOn(c[0]) ? ' on' : '') + '" data-mode="' + m + '" data-layer="' + c[0] +
      '" role="' + (chk ? 'checkbox' : 'radio') + '" aria-checked="' + isOn(c[0]) + '"><i class="mk"></i>' + c[1] + '</button>';
  }
  // The full layer list: round radio buttons for the non-parking layers
  var CHECK_NAMES = CTX.parkingNames || [];
  function markRadios() {        // Leaflet rebuilds the list on every change, so this runs after each one
    document.querySelectorAll('.leaflet-control-layers label').forEach(function(lab) {
      var c = lab.cloneNode(true); c.querySelectorAll('.lyr-info, .info-ico').forEach(function(n) { n.remove(); });
      var inp = lab.querySelector('input');
      if (inp && CHECK_NAMES.indexOf(c.textContent.trim()) < 0) inp.classList.add('rd-radio');
    });
  }
  markRadios();

  var dock = document.createElement('div');
  dock.className = phone ? 'rd-sheet' : 'rd-dock';
  if (phone) {
    dock.innerHTML = '<div class="rd-tabs"></div><div class="rd-chiprow"></div><div class="rd-slot"></div><div class="rd-legends"></div>';
    document.body.appendChild(dock);
    document.querySelectorAll('.map-legend').forEach(function(el) { dock.querySelector('.rd-legends').appendChild(el); });
    map.on('layeradd layerremove', refit);
  } else box.appendChild(dock);
  L.DomEvent.disableClickPropagation(dock); L.DomEvent.disableScrollPropagation(dock);
  function renderDock() {
    if (phone) {
      dock.querySelector('.rd-tabs').innerHTML = Object.keys(MODES).map(function(m) {
        return '<button class="rd-tab' + (state.mode === m ? ' on' : '') + '" data-mode="' + m + '" style="--c:' + MODES[m].color + '">' +
          '<span class="rd-ico">' + ICONS[m] + '</span>' + MODES[m].title + '</button>';
      }).join('');
      var M = MODES[state.mode], row = dock.querySelector('.rd-chiprow');
      row.style.setProperty('--c', M.color);
      row.innerHTML = M.chips.map(function(c) { return chipHtml(state.mode, c); }).join('') + '<button class="rd-chip rd-tourlink">▶ Tour</button>';
      refit();
      return;
    }
    var h = '';
    Object.keys(MODES).forEach(function(m) {
      var M = MODES[m], on = state.mode === m;
      h += '<div class="rd-card' + (on ? ' on' : '') + '" data-mode="' + m + '" style="--c:' + M.color + '" role="button" tabindex="0">' +
        '<div class="rd-card-top"><span class="rd-ico">' + ICONS[m] + '</span>' +
        '<span class="rd-txt"><b>' + M.title + '</b><small>' + M.hook + '</small></span></div>' +
        '<div class="rd-ramp" style="background:linear-gradient(90deg,' + RAMPS[m].join(',') + ')"></div>' +
        '<div class="rd-chips">' + M.chips.map(function(c) { return chipHtml(m, c); }).join('') + '</div></div>';
    });
    var all = document.body.classList.contains('rd-all');
    h += '<div class="rd-foot"><button class="rd-link rd-alllink">' + (all ? '← Guided view' : 'All layers') + '</button>' +
         '<button class="rd-link rd-tourlink">Take the tour</button></div>';
    dock.innerHTML = h;
  }
  dock.addEventListener('click', function(e) {
    var chip = e.target.closest('.rd-chip[data-layer]'), card = e.target.closest('.rd-card, .rd-tab');
    if (e.target.closest('.rd-alllink')) { document.body.classList.toggle('rd-all'); renderDock(); return; }
    if (e.target.closest('.rd-tourlink')) { startTour(); return; }
    if (chip) { var cm = chip.dataset.mode; setMode(cm, {layer: chip.dataset.layer, fly: state.mode !== cm}); return; }
    if (card && card.dataset.mode !== state.mode) setMode(card.dataset.mode);
  });
  renderDock();

  // ---------------- Rush-hour timeline ----------------
  var T = null, tl = document.createElement('div');
  tl.className = 'rd-tl hide';
  (phone ? dock.querySelector('.rd-slot') : box).appendChild(tl);
  L.DomEvent.disableClickPropagation(tl); L.DomEvent.disableScrollPropagation(tl);
  var PLAY = '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>';
  var PAUSE = '<svg viewBox="0 0 24 24"><path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/></svg>';
  var timer = null, lastHour = null;

  function stopAt(i) { return T.stops[i]; }
  function setStop(i) {
    T.range.value = String(i);
    T.range.dispatchEvent(new Event('input'));
    updateTimeline();
  }
  function updateTimeline() {
    if (!T) return;
    var i = +T.range.value, st = stopAt(i), r = tl.querySelector('.rd-range');
    if (!st.none) { r.value = String(i); lastHour = i; }
    tl.querySelector('.rd-none').classList.toggle('on', !!st.none);
    tl.querySelector('.rd-time').textContent = st.none ? 'Empty roads' : T.fmtHour(st.h).toUpperCase();
    tl.querySelector('.rd-dir').textContent = st.none ? 'No traffic, like 3 am' :
      st.dir === 'to' ? 'Arriving at work by' : 'Leaving work at';
    var s = st.none ? null : STATS[st.dir + st.h], b = tl.querySelector('.rd-stat b'), sm = tl.querySelector('.rd-stat small');
    if (!s) { b.textContent = STATS.free_km2.toLocaleString(); b.className = 'good';
              sm.innerHTML = 'km² within a ' + STATS.minutes + '-min drive'; return; }
    b.textContent = (s.pct > 0 ? '+' : s.pct < 0 ? '−' : '') + Math.abs(s.pct) + '%';
    b.className = s.pct > -8 ? 'good' : '';
    sm.innerHTML = 'area within a ' + STATS.minutes + '-min drive vs. empty roads' + (T.atDefault() ? '' : ' (333 Dexter)');
  }
  function buildTimeline() {
    var n = T.stops.length - 1, pct = function(i) { return 100 * (i - 1) / (n - 1); };
    var ticks = '', rush = '';
    T.stops.forEach(function(st, i) {
      if (!st.none && st.h % 3 === 0) ticks += '<span style="left:' + pct(i) + '%">' +
        (st.h === 12 ? 'noon' : (st.h % 12 || 12) + (st.h < 12 ? ' am' : ' pm')) + '</span>';
    });
    function span(a, b, label) {
      var ia = -1, ib = -1;
      T.stops.forEach(function(st, i) { if (!st.none && st.h === a) ia = i; if (!st.none && st.h === b) ib = i; });
      if (ia < 0 || ib < 0) return '';
      return '<div class="rd-rush" style="left:calc(' + pct(ia) + '% - 8px);width:calc(' + (pct(ib) - pct(ia)) + '% + 16px)"><span>' + label + '</span></div>';
    }
    rush = span(7, 9, 'Morning rush') + span(16, 18, 'Evening rush');
    tl.innerHTML = '<button class="rd-play" aria-label="Play the day">' + PLAY + '</button>' +
      '<div class="rd-now"><div class="rd-dir"></div><div class="rd-time"></div></div>' +
      '<div class="rd-track"><div class="rd-sky"></div>' + rush +
      '<input class="rd-range" type="range" min="1" max="' + n + '" step="1" aria-label="Time of day"><div class="rd-ticks">' + ticks + '</div></div>' +
      '<div class="rd-stat"><b></b><small></small></div>' +
      '<button class="rd-none">Empty roads</button>';
    tl.querySelector('.rd-range').addEventListener('input', function(e) { stopPlay(); setStop(+e.target.value); });
    tl.querySelector('.rd-play').addEventListener('click', function() { timer ? stopPlay() : play(); });
    tl.querySelector('.rd-none').addEventListener('click', function() {
      stopPlay(); setStop(stopAt(+T.range.value).none ? (lastHour || T.startAt) : 0);
    });
    updateTimeline(); syncTimeline();
  }
  function play(from, to, then, ms) {
    stopPlay();
    var n = T.stops.length - 1, i = from || (+T.range.value >= n || stopAt(+T.range.value).none ? 1 : +T.range.value);
    to = to || n;
    tl.querySelector('.rd-play').innerHTML = PAUSE;
    setStop(i);
    timer = setInterval(function() {
      if (i >= to) { stopPlay(); if (then) then(); return; }
      setStop(++i);
    }, ms || 650);
  }
  function stopPlay() {
    if (timer) clearInterval(timer);
    timer = null;
    var p = tl.querySelector('.rd-play'); if (p) p.innerHTML = PLAY;
  }
  function syncTimeline() { tl.classList.toggle('hide', !T || !map.hasLayer(L_('drive'))); refit(); }
  map.on('layeradd layerremove', syncTimeline);
  function indexOfHour(dir, h) {
    var k = -1; T.stops.forEach(function(st, i) { if (!st.none && st.dir === dir && st.h === h) k = i; }); return k;
  }
  function onTraffic() {
    T = window.__traffic; buildTimeline();
    if (shouldTour()) setTimeout(startTour, 700);
    else if (!reduced && !sessionStorage.getItem('rd_played')) {
      sessionStorage.setItem('rd_played', '1');
      var back = +T.range.value;
      setTimeout(function() { play(1, null, function() { setTimeout(function() { setStop(back); }, 700); }, 420); }, 1200);
    }
  }
  if (window.__traffic) onTraffic(); else document.addEventListener('traffic-ready', onTraffic);

  // ---------------- Place card ----------------
  var card = null, pin = null;
  function inRing(x, y, ring) {
    var inside = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      var xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
      if (((yi > y) !== (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi) + xi)) inside = !inside;
    }
    return inside;
  }
  function inPoly(x, y, p) {
    if (!inRing(x, y, p[0])) return false;
    for (var k = 1; k < p.length; k++) if (inRing(x, y, p[k])) return false;
    return true;
  }
  function inGeom(ll, g) {
    if (!g) return false;
    if (g.type === 'Polygon') return inPoly(ll.lng, ll.lat, g.coordinates);
    if (g.type === 'MultiPolygon') return g.coordinates.some(function(p) { return inPoly(ll.lng, ll.lat, p); });
    return false;
  }
  function ringsOf(group) {          // [{mins, geom}] for the rings currently drawn in a commute layer
    var out = [];
    (function walk(l) {
      if (l.feature && l.feature.properties && l.feature.properties.minutes != null)
        out.push({mins: +l.feature.properties.minutes, geom: l.feature.geometry});
      else if (l.options && l.options.mins != null) out.push({mins: +l.options.mins, geom: l.toGeoJSON().geometry});
      else if (l.eachLayer) l.eachLayer(walk);
    })(group);
    return out.sort(function(a, b) { return a.mins - b.mins; });
  }
  function bandAt(rings, ll) {
    for (var i = 0; i < rings.length; i++) if (inGeom(ll, rings[i].geom)) return rings[i].mins;
    return null;
  }
  function bandText(m) {
    if (m == null) return 'over 90 min';
    var prev = Object.keys(ISO).map(Number).sort(function(a, b) { return a - b; }).filter(function(x) { return x < m; }).pop();
    return prev ? prev + '–' + m + ' min' : 'under ' + m + ' min';
  }
  function parkingAt(ll) {
    var r = Math.floor((ll.lat - PARK.lat0) / PARK.dlat), c = Math.floor((ll.lng - PARK.lon0) / PARK.dlon);
    if (r < 0 || c < 0 || r >= PARK.nlat || c >= PARK.nlon) return null;
    var v = PARK.bytes[r * PARK.nlon + c];
    return v === 255 ? null : v;
  }
  PARK.bytes = Uint8Array.from(atob(PARK.data), function(ch) { return ch.charCodeAt(0); });

  var medians = {};
  function valueAt(key, ll) {
    var names = CTX.geo[key] || [];
    return Promise.all(names.map(function(n) { return window.__lazyLoad(n); })).then(function() {
      var found = null, all = [];
      names.forEach(function(n) {
        var g = window[n]; if (!g) return;
        g.eachLayer(function(l) {
          var v = l.feature && l.feature.properties.v;
          if (v == null) return;
          if (!medians[key]) all.push(v);
          if (found == null && l.getBounds().contains(ll) && inGeom(ll, l.feature.geometry)) found = v;
        });
      });
      if (!medians[key] && all.length) { all.sort(function(a, b) { return a - b; }); medians[key] = all[all.length >> 1]; }
      return found;
    });
  }
  function money(v) { return v >= 1e6 ? '$' + (v / 1e6).toFixed(2) + 'M' : v >= 1e4 ? '$' + Math.round(v / 1e3) + 'k' : '$' + Math.round(v).toLocaleString(); }
  function vsRegion(key, v) {
    var m = medians[key]; if (!m || v == null) return '';
    var d = Math.round(100 * (v / m - 1));
    return '<small class="' + (d > 3 ? 'up' : d < -3 ? 'down' : '') + '">' + (d > 0 ? '+' : d < 0 ? '−' : '±') + Math.abs(d) + '% vs. region</small>';
  }
  function sparkline(ll) {
    var stops = T.stops.filter(function(s) { return !s.none; });
    var ring = function(d, h) { return T.data[d][String(h)].map(function(f) { return {mins: f.minutes, geom: f.geometry}; }); };
    var vals = stops.map(function(s) { return bandAt(ring(s.dir, s.h), ll); });
    var free = bandAt(ring('home', T.data.baseline), ll);
    var known = vals.filter(function(v) { return v != null; });
    if (!known.length) return '<div class="sum">More than 90 minutes at every hour.</div>';
    var top = Math.max.apply(null, known.concat(free || 0)), lo = Math.max(0, Math.min.apply(null, known.concat(free || 99)) - 20);
    var AX = 26, W = 268, H = 62, bw = (W - AX) / stops.length, cur = +T.range.value;
    var y = function(v) { return H - H * (v - lo) / (top - lo); };
    var svg = '<svg width="' + W + '" height="' + (H + 14) + '" style="display:block;overflow:visible">';
    for (var g = lo + 10; g <= top; g += 10) {
      svg += '<line x1="' + AX + '" x2="' + W + '" y1="' + y(g) + '" y2="' + y(g) + '" stroke="#e3e7ec"/>' +
        '<text x="' + (AX - 5) + '" y="' + (y(g) + 3.5) + '" font-size="9.5" fill="#6b7684" text-anchor="end">' + g + '</text>';
    }
    vals.forEach(function(v, i) {
      var x = AX + i * bw + 1.5, idx = T.stops.indexOf(stops[i]), vv = v == null ? top : v;
      svg += '<rect x="' + x + '" y="' + y(vv) + '" width="' + (bw - 3) + '" height="' + (H - y(vv)) + '" rx="2" fill="' +
        (v == null ? '#d5dae1' : ISO[String(v)] || '#888') + '"' + (idx === cur ? ' stroke="#14212f" stroke-width="2"' : '') +
        '><title>' + T.fmtHour(stops[i].h) + ': ' + bandText(v) + '</title></rect>';
      if (stops[i].h % 3 === 0) svg += '<text x="' + (x + bw / 2 - 1.5) + '" y="' + (H + 12) + '" font-size="9.5" fill="#6b7684" text-anchor="middle">' +
        (stops[i].h === 12 ? 'noon' : (stops[i].h % 12 || 12) + (stops[i].h < 12 ? 'a' : 'p')) + '</text>';
    });
    if (free != null) svg += '<line x1="' + AX + '" x2="' + W + '" y1="' + y(free) + '" y2="' + y(free) + '" stroke="#14212f" stroke-dasharray="3 3"/>';
    svg += '</svg>';
    var worst = null, best = null;
    vals.forEach(function(v, i) { if (v == null) return;
      if (!worst || v > worst.v) worst = {v: v, s: stops[i]}; if (!best || v < best.v) best = {v: v, s: stops[i]}; });
    var sum;
    if (worst.v === best.v) { var bt = bandText(worst.v); sum = bt.charAt(0).toUpperCase() + bt.slice(1) + ' at every hour: traffic barely changes this trip.'; }
    else sum = 'Worst ' + bandText(worst.v) + ' (' + (worst.s.dir === 'to' ? 'arriving ' : 'leaving ') + T.fmtHour(worst.s.h) +
      ') · best ' + bandText(best.v) + ' (' + T.fmtHour(best.s.h) + ')';
    if (free != null) sum += '<br><span class="muted">Minutes, in 10-minute steps · dashed line: empty roads</span>';
    return svg + '<div class="sum">' + sum + '</div>';
  }
  function closeCard() { if (card) card.remove(); card = null; if (pin) map.removeLayer(pin); pin = null; }
  function openCard(ll) {
    closeCard();
    pin = L.marker(ll, {icon: L.divIcon({className: 'rd-pin', iconSize: [16, 16]}), interactive: false, keyboard: false}).addTo(map);
    card = document.createElement('div');
    card.className = 'rd-place';
    box.appendChild(card);
    L.DomEvent.disableClickPropagation(card); L.DomEvent.disableScrollPropagation(card);
    var p = parkingAt(ll), bike = bandAt(ringsOf(L_('bike')), ll);
    var plabel = p == null ? 'No data' : p >= 90 ? 'Very hard' : p >= 66 ? 'Hard' : p >= 33 ? 'Moderate' : 'Easy';
    var drive = T && T.atDefault() ? sparkline(ll) :
      '<div class="rd-kv"><b>' + bandText(bandAt(ringsOf(L_('drive')), ll)) + '</b><small>at the selected hour (approximate for a moved pin)</small></div>';
    card.innerHTML = '<button class="x" aria-label="Close">×</button><h3>Looking up…</h3><div class="sub">' +
      ll.lat.toFixed(4) + ', ' + ll.lng.toFixed(4) + '</div>' +
      '<h4>Drive to work, by hour</h4>' + drive +
      '<div class="grid" style="margin-top:10px">' +
      '<div class="rd-kv"><span>Bike to work</span><b>' + bandText(bike) + '</b></div>' +
      '<div class="rd-kv"><span>Street parking</span><b>' + plabel + '</b>' +
        (p == null ? '' : '<small>busier than ' + p + '% of blocks</small>') + '</div></div>' +
      '<h4>Cost</h4><div class="grid rd-cost"><div class="muted">Loading…</div></div>';
    card.querySelector('.x').addEventListener('click', closeCard);
    var mine = card;
    var keys = [['rentsize', 'Rent, size-adjusted', function(v) { return money(v) + '/mo'; }],
                ['rent', 'Median rent', function(v) { return money(v) + '/mo'; }],
                ['ppsf', 'Price per sq ft', function(v) { return money(v); }],
                ['home', 'Home value', money]].filter(function(k) { return CTX.geo[k[0]]; });
    Promise.all(keys.map(function(k) { return valueAt(k[0], ll); })).then(function(vals) {
      if (card !== mine) return;
      card.querySelector('.rd-cost').innerHTML = keys.map(function(k, i) {
        return '<div class="rd-kv"><span>' + k[1] + '</span><b>' + (vals[i] == null ? '—' : k[2](vals[i])) + '</b>' + vsRegion(k[0], vals[i]) + '</div>';
      }).join('');
    });
    fetch('https://nominatim.openstreetmap.org/reverse?format=json&zoom=16&addressdetails=1&lat=' + ll.lat + '&lon=' + ll.lng)
      .then(function(r) { return r.json(); }).then(function(j) {
        if (card !== mine) return;
        var a = j.address || {};
        card.querySelector('h3').textContent = a.neighbourhood || a.suburb || a.quarter || a.hamlet || a.road || 'This spot';
        card.querySelector('.sub').textContent = [a.road && (a.neighbourhood || a.suburb) ? a.road : null,
          a.city || a.town || a.village || a.county].filter(Boolean).join(' · ');
      }).catch(function() { if (card === mine) card.querySelector('h3').textContent = 'This spot'; });
  }
  map.on('click', function(e) { if (!tourEl) openCard(e.latlng); });
  document.addEventListener('keydown', function(e) { if (e.key === 'Escape') closeCard(); });

  // ---------------- Tour ----------------
  var tourEl = null, step = 0;
  var STEPS = [
    {t: 'Where should you live?', p: 'If you work in South Lake Union, this map weighs three things for every block: the commute, the parking, and what space costs. A 30-second tour.',
     run: function() { setMode('commute', {layer: 'drive', clean: true}); }},
    {t: 'Start at the office', p: 'Everything is measured from this pin. Drag it anywhere, or use Set work location, to make the map yours.',
     run: function() { closeCard(); fly([47.6215, -122.339], 13);
       setTimeout(function() { var el = window[CTX.marker]._icon; if (el) { el.classList.remove('rd-pulse'); void el.offsetWidth; el.classList.add('rd-pulse'); } }, 1500); }},
    {t: 'Rush hour shrinks the map', p: 'Each ring is 10 more minutes of driving. Watch the rings pull in at 8 am and 5 pm. Use the timeline below any time.',
     run: function() { setMode('commute', {layer: 'drive', clean: true}); setTimeout(function() { play(1, indexOfHour('home', 17), null, 380); }, reduced ? 0 : 1600); }},
    {t: 'Parking, block by block', p: 'Street photos counted the parked cars on every block. Darker means more cars per legal space. Red streets were packed in more than one photo.',
     run: function() { stopPlay(); RADIO.forEach(drop); setMode('parking', {clean: true}); }},
    {t: 'What space really costs', p: 'Recent home sales, priced per square foot, so a cheap studio doesn’t look like a bargain next to a family house.',
     run: function() { setMode('cost', {layer: 'ppsf', clean: true}); }},
    {t: 'Now pick a spot', p: 'Click anywhere on the map for a card with drive times by hour, bike time, parking and prices for that place.',
     run: function() { setMode('commute', {layer: 'drive', clean: true}); }},
  ];
  function shouldTour() { try { return !localStorage.getItem('rd_tour_v1'); } catch (e) { return false; } }
  function renderTour() {
    var s = STEPS[step], last = step === STEPS.length - 1;
    tourEl.innerHTML = '<div class="step">' + (step + 1) + ' of ' + STEPS.length + '</div><h2>' + s.t + '</h2><p>' + s.p + '</p>' +
      '<div class="row"><div class="dots">' + STEPS.map(function(_, i) { return '<i class="' + (i === step ? 'on' : '') + '"></i>'; }).join('') +
      '</div><div><button class="skip">' + (last ? 'Close' : 'Skip') + '</button>' +
      (step ? '<button class="skip back">Back</button>' : '') +
      '<button class="next">' + (step === 0 ? 'Start' : last ? 'Explore' : 'Next') + '</button></div></div>';
    s.run();
  }
  function startTour() {
    closeCard();
    if (!tourEl) {
      tourEl = document.createElement('div'); tourEl.className = 'rd-tour';
      box.appendChild(tourEl);
      L.DomEvent.disableClickPropagation(tourEl); L.DomEvent.disableScrollPropagation(tourEl);
      tourEl.addEventListener('click', function(e) {
        if (e.target.closest('.next')) { if (step < STEPS.length - 1) { step++; renderTour(); } else endTour(); }
        else if (e.target.closest('.back')) { step--; renderTour(); }
        else if (e.target.closest('.skip')) endTour();
      });
    }
    step = 0; renderTour();
  }
  function endTour() {
    try { localStorage.setItem('rd_tour_v1', '1'); } catch (e) {}
    stopPlay(); if (tourEl) tourEl.remove(); tourEl = null;
  }
  var tb = document.querySelector('.app-title');
  if (tb) {
    var b = document.createElement('button'); b.className = 'rd-tour-btn'; b.textContent = '▶ Take the 30-second tour';
    b.addEventListener('click', startTour); tb.appendChild(b);
  }
});
"""


def add_redesign(m, ctx):
    ctx = dict(ctx, layers=dict(ctx["layers"]))
    ramps = {"commute": [pcm.ISO_COLORS[k] for k in sorted(pcm.ISO_COLORS)],
             "parking": json.loads((ROOT / "output" / "parking_surface.json").read_text())["stops"],
             "cost": pcm.CIVIDIS_5}
    m.get_root().header.add_child(folium.Element(RD_CSS))
    js = (RD_JS.replace("__MAP__", m.get_name()).replace("__CTX__", json.dumps(ctx))
          .replace("__STATS__", json.dumps(traffic_stats())).replace("__PARK__", json.dumps(parking_grid()))
          .replace("__ISO__", json.dumps({str(k): v for k, v in pcm.ISO_COLORS.items()}))
          .replace("__ICONS__", json.dumps(ICONS)).replace("__RAMPS__", json.dumps(ramps)))
    m.get_root().script.add_child(folium.Element(js))


if __name__ == "__main__":
    pcm.main(out=OUT, extras=add_redesign)
