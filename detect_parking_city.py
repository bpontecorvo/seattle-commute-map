"""
Photo-based street parking estimate for Seattle (SDOT legal-space counts) and the close-in suburbs
(spaces estimated from street length by build_suburb_spaces.py).
Same method as detect_parking.py (Ballard), but photos are fetched per street segment instead of
downloading every photo in the area.

Per street segment (both sides of one block, with legal spaces):
  1. Ask Mapillary for photos in a small box around the segment; keep those within 15 m of it.
  2. Fix shifted timestamps: if the sun was down at the claimed time but the photo is bright,
     the camera saved local time as UTC, so add the offset back.
  3. Pick up to 3 photos on separate days: recent first, then evening/early-morning.
     Skip Sunday daytime photos on paid/time-limited streets (markets, closures).
  4. Count nearby vehicles with Mapillary's detections; median over photos / legal spaces.
Easy / medium / hard = thirds of all Seattle segments.

Resumable: every API answer is cached under data/. Writes data/parking_photo_estimate.geojson.
"""
import hashlib
import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
import shapely
from PIL import Image, ImageStat
from shapely.geometry import Point

from detect_parking import count_vehicles, detections, SPOTS
from fix_photo_times import sun_altitude

ROOT = Path(__file__).parent
DATA = ROOT / "data"
SEG_CACHE = DATA / "mapillary_segments"
BRIGHT_CACHE = DATA / "mapillary_brightness.json"
TOKEN = (ROOT / ".mapillary_key").read_text().strip()
SNAP_M = 15
CANDIDATES = 8
PHOTOS = 3
BRIGHT = 80
SMOOTH_M = 200
HEAD = {"Authorization": f"OAuth {TOKEN}"}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def segment_photos(item):
    key, (x0, y0, x1, y1) = item
    path = SEG_CACHE / f"{hashlib.md5(key.encode()).hexdigest()}.json"
    if path.exists():
        try:
            return key, json.loads(path.read_text())
        except ValueError:
            pass
    for _ in range(3):
        try:
            r = requests.get("https://graph.mapillary.com/images", timeout=90, headers=HEAD, params={
                "bbox": f"{x0:.6f},{y0:.6f},{x1:.6f},{y1:.6f}", "limit": 500,
                "fields": "id,captured_at,geometry,sequence"})
            if r.ok:
                data = [{"id": d["id"], "t": d["captured_at"], "seq": d.get("sequence"),
                         "lon": d["geometry"]["coordinates"][0], "lat": d["geometry"]["coordinates"][1]}
                        for d in r.json().get("data", [])]
                tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(data))
                tmp.replace(path)
                return key, data
        except requests.RequestException:
            pass
        time.sleep(2)
    return key, None


def thumb_brightness(ids, cache):
    todo = [i for i in ids if i not in cache]
    for k in range(0, len(todo), 100):
        r = requests.get("https://graph.mapillary.com/images", timeout=120, headers=HEAD,
                         params={"image_ids": ",".join(todo[k:k + 100]), "fields": "id,thumb_256_url"})
        if not r.ok:
            continue
        def one(m):
            try:
                img = Image.open(io.BytesIO(requests.get(m["thumb_256_url"], timeout=60).content)).convert("L")
                return m["id"], ImageStat.Stat(img).mean[0]
            except Exception:
                return m["id"], None
        with ThreadPoolExecutor(16) as ex:
            for i, b in ex.map(one, r.json().get("data", [])):
                cache[i] = b
    return cache


def main():
    SEG_CACHE.mkdir(exist_ok=True)
    bf = gpd.read_file(DATA / "legal_spaces.geojson").to_crs(32610)
    bf["estimated"] = False
    sub = DATA / "suburb_spaces.geojson"     # close-in suburbs, spaces estimated (build_suburb_spaces.py)
    if sub.exists():
        bf = gpd.GeoDataFrame(pd.concat([bf, gpd.read_file(sub).to_crs(32610)], ignore_index=True), crs=32610)
        bf["estimated"] = bf["estimated"].fillna(False).astype(bool)
    bf["busy_street"] = bf["PARKING_CATEGORY"].isin(["Paid Parking", "Time Limited Parking"])
    segs = bf.dissolve(by="UNITDESC", aggfunc={"PARKING_SPACES": "sum", "busy_street": "max"}).reset_index()
    segs = segs[segs["PARKING_SPACES"] > 0].reset_index(drop=True)
    boxes = segs.geometry.buffer(SNAP_M).to_crs(4326).bounds
    items = list(zip(segs["UNITDESC"], boxes.itertuples(index=False, name=None)))
    log(f"{len(segs):,} street segments with legal parking")

    # 1. Photos per segment
    photos, done = {}, 0
    with ThreadPoolExecutor(64) as ex:
        for key, data in ex.map(segment_photos, items):
            photos[key] = data
            done += 1
            if done % 2000 == 0:
                log(f"  photos fetched for {done:,} / {len(items):,} segments")
    failed = sum(v is None for v in photos.values())
    rows = [dict(p, UNITDESC=k) for k, v in photos.items() if v for p in v]
    imgs = pd.DataFrame(rows).drop_duplicates(["UNITDESC", "id"])
    log(f"{len(imgs):,} photo-segment pairs; {failed} segments failed to fetch")

    # keep photos within SNAP_M of their own segment
    pts = gpd.GeoSeries(gpd.points_from_xy(imgs.lon, imgs.lat), crs=4326).to_crs(32610)
    idx = pd.Index(segs["UNITDESC"]).get_indexer(imgs["UNITDESC"])
    imgs["d"] = shapely.distance(pts.values, segs.geometry.values[idx])
    imgs = imgs[imgs["d"] <= SNAP_M].copy()
    log(f"{len(imgs):,} photos within {SNAP_M} m of their segment")

    # 2. Time fix (only for candidate photos that claim the sun was down)
    utc = pd.to_datetime(imgs["t"], unit="ms", utc=True)
    loc = utc.dt.tz_convert("America/Los_Angeles")
    imgs["offset"] = -(loc.dt.tz_localize(None) - utc.dt.tz_localize(None)).dt.total_seconds() * 1000
    imgs["day"] = loc.dt.date
    imgs = imgs.sort_values("t", ascending=False)
    cand = imgs.drop_duplicates(["UNITDESC", "day"]).groupby("UNITDESC").head(CANDIDATES).copy()
    cand["sun"] = pd.to_datetime(cand["t"], unit="ms", utc=True).apply(sun_altitude)
    dark_claim = cand.loc[cand["sun"] < -6, "id"].unique().tolist()
    cache = json.loads(BRIGHT_CACHE.read_text()) if BRIGHT_CACHE.exists() else {}
    log(f"checking brightness of {len(set(dark_claim) - set(cache)):,} photos that claim night")
    cache = thumb_brightness(dark_claim, cache)
    BRIGHT_CACHE.write_text(json.dumps(cache))
    bright = cand["id"].map(cache)
    shifted_seq = set(cand.loc[(cand["sun"] < -6) & (bright > BRIGHT), "seq"].dropna())
    cand["shifted"] = cand["seq"].isin(shifted_seq)
    cand["t"] = cand["t"] + cand["shifted"] * cand["offset"]
    cand["time"] = pd.to_datetime(cand["t"], unit="ms", utc=True).dt.tz_convert("America/Los_Angeles")
    log(f"fixed times in {len(shifted_seq):,} camera runs")

    # 3. Pick photos
    cand = cand.merge(segs[["UNITDESC", "busy_street"]], on="UNITDESC")
    sunday = (cand["time"].dt.day_of_week == 6) & cand["time"].dt.hour.between(7, 15) & cand["busy_street"]
    cand = cand[~sunday]
    cand["offhours"] = (cand["time"].dt.hour < 7) | (cand["time"].dt.hour >= 17)
    cand["recent"] = cand["time"].dt.year >= 2023
    picks = (cand.sort_values(["UNITDESC", "recent", "offhours", "t"], ascending=[True, False, False, False])
             .groupby("UNITDESC").head(PHOTOS))
    log(f"{picks['UNITDESC'].nunique():,} segments have photos; checking {len(picks):,} photos for cars")

    # 4. Detections
    counts, done = [], 0
    with ThreadPoolExecutor(64) as ex:
        for d in ex.map(detections, picks["id"]):
            counts.append(count_vehicles(d) if d is not None else None)
            done += 1
            if done % 5000 == 0:
                log(f"  detections for {done:,} / {len(picks):,} photos")
    picks = picks.assign(vehicles=counts).dropna(subset=["vehicles"])

    per = picks.groupby("UNITDESC").agg(vehicles=("vehicles", "median"), photos=("id", "size"),
                                        latest=("time", "max"), offhours=("offhours", "sum"))
    segs = segs.merge(per, on="UNITDESC")
    segs["block_ratio"] = segs["vehicles"] / segs["PARKING_SPACES"]
    # Smooth single-block noise: median of all photographed blocks within SMOOTH_M (including itself)
    cent = gpd.GeoDataFrame({"i": range(len(segs))}, geometry=segs.geometry.centroid, crs=32610)
    pairs = gpd.sjoin(cent, gpd.GeoDataFrame({"j": range(len(segs))}, geometry=cent.buffer(SMOOTH_M), crs=32610),
                      predicate="within")
    pairs["r"] = segs["block_ratio"].values[pairs["j"].values]
    segs["ratio"] = pairs.groupby("i")["r"].median().reindex(range(len(segs))).values
    segs["neighbors"] = pairs.groupby("i").size().reindex(range(len(segs))).values
    lo, hi = segs["ratio"].quantile([1 / 3, 2 / 3])
    segs["level"] = pd.cut(segs["ratio"], [-1, lo, hi, 1e9], labels=["Easy", "Medium", "Hard"]).astype(str)
    log(f"cut points (cars seen per legal space): easy < {lo:.2f} <= medium < {hi:.2f} <= hard")
    for name, (lat, lon) in SPOTS.items():
        spot = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(32610).iloc[0]
        near = segs[segs.distance(spot) < 300]
        log(f"{name}: {len(near)} segments, median ratio {near['ratio'].median():.2f}, {near['level'].value_counts().to_dict()}")

    out = bf[["UNITDESC", "SIDE", "PARKING_CATEGORY", "PARKING_SPACES", "estimated", "geometry"]].merge(
        segs[["UNITDESC", "PARKING_SPACES", "vehicles", "photos", "latest", "offhours", "block_ratio", "ratio", "neighbors", "level"]]
        .rename(columns={"PARKING_SPACES": "seg_spaces"}),
        on="UNITDESC")
    out["latest"] = out["latest"].dt.strftime("%Y-%m-%d %H:%M")
    out["geometry"] = out.geometry.simplify(2)
    out.to_crs(4326).to_file(DATA / "parking_photo_estimate.geojson", driver="GeoJSON")
    log(f"wrote {len(out):,} blockfaces; segments by level: {segs['level'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
