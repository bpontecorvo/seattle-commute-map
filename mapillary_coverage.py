"""
Coverage check: how many Ballard blockfaces have Mapillary street-level images, how recent,
and at what time of day. Decides whether image-based parked-car counts are worth building.

Needs .mapillary_key (Mapillary client access token, one line; git-ignored).
Writes data/mapillary_ballard_images.csv and data/mapillary_ballard_coverage.csv.
"""
import json
from pathlib import Path
import time

import geopandas as gpd
import pandas as pd
import requests

ROOT = Path(__file__).parent
DATA = ROOT / "data"
TOKEN = (ROOT / ".mapillary_key").read_text().strip()
BBOX = (-122.405, 47.660, -122.365, 47.690)   # Ballard: Shilshole to 8th Ave NW, Ballard Ave to NW 85th
STEP = 0.005
BLOCKFACE_URL = "https://services.arcgis.com/ZOyb2t4B0UYuYNYH/arcgis/rest/services/Blockface/FeatureServer/1/query"
SNAP_M = 15          # image must be within this distance of a blockface line
TZ = "America/Los_Angeles"


TILE_CACHE = DATA / "mapillary_tiles"


def get_tile(x0, y0, x1, y1, depth=0):
    """Images in one box. Dense boxes time out on Mapillary's side, so split them into four."""
    key = f"{x0:.5f}_{y0:.5f}_{x1:.5f}_{y1:.5f}"
    cache = TILE_CACHE / f"{key}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    data = None
    for attempt in range(2):
        try:
            r = requests.get("https://graph.mapillary.com/images", timeout=90,
                             headers={"Authorization": f"OAuth {TOKEN}"},
                             params={"bbox": f"{x0:.5f},{y0:.5f},{x1:.5f},{y1:.5f}", "limit": 2000,
                                     "fields": "id,captured_at,is_pano,compass_angle,geometry"})
            if r.ok:
                data = r.json().get("data", [])
                break
        except requests.RequestException:
            pass
        time.sleep(2)
    if data is None or len(data) >= 2000:
        if depth >= 5:
            print(f"warning: gave up on tile {key}")
            return data or []
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        data = []
        for bx in [(x0, xm), (xm, x1)]:
            for by in [(y0, ym), (ym, y1)]:
                data += get_tile(bx[0], by[0], bx[1], by[1], depth + 1)
    TILE_CACHE.mkdir(exist_ok=True)
    cache.write_text(json.dumps(data))
    return data


def fetch_images():
    rows = []
    x = BBOX[0]
    while x < BBOX[2] - 1e-9:
        y = BBOX[1]
        while y < BBOX[3] - 1e-9:
            for d in get_tile(x, y, min(x + STEP, BBOX[2]), min(y + STEP, BBOX[3])):
                lon, lat = d["geometry"]["coordinates"]
                rows.append({"id": d["id"], "captured_at": d["captured_at"], "is_pano": d.get("is_pano"),
                             "compass": d.get("compass_angle"), "lon": lon, "lat": lat})
            y += STEP
        x += STEP
    df = pd.DataFrame(rows).drop_duplicates("id")
    df["time"] = pd.to_datetime(df["captured_at"], unit="ms", utc=True).dt.tz_convert(TZ)
    return df


def fetch_blockfaces():
    feats, offset = [], 0
    while True:
        r = requests.get(BLOCKFACE_URL, timeout=120, params={
            "geometry": ",".join(map(str, BBOX)), "geometryType": "esriGeometryEnvelope", "inSR": 4326,
            "spatialRel": "esriSpatialRelIntersects", "outFields": "ELMNTKEY,UNITDESC,SIDE,PARKING_CATEGORY,TOTAL_SPACES,PARKING_SPACES",
            "outSR": 4326, "f": "geojson", "resultOffset": offset, "resultRecordCount": 2000})
        r.raise_for_status()
        batch = r.json()["features"]
        feats += batch
        if len(batch) < 2000:
            break
        offset += 2000
    return gpd.GeoDataFrame.from_features(feats, crs=4326)


def main():
    imgs = fetch_images()
    fix_path = DATA / "mapillary_time_fix.csv"     # from fix_photo_times.py
    if fix_path.exists():
        fix = pd.read_csv(fix_path, dtype={"id": str}).set_index("id")["captured_at_fixed"]
        imgs["id"] = imgs["id"].astype(str)
        imgs["captured_at"] = imgs["id"].map(fix).fillna(imgs["captured_at"]).astype("int64")
        imgs["time"] = pd.to_datetime(imgs["captured_at"], unit="ms", utc=True).dt.tz_convert(TZ)
    imgs.drop(columns="time").to_csv(DATA / "mapillary_ballard_images.csv", index=False)
    bf = fetch_blockfaces().to_crs(32610)
    bf = bf[bf["PARKING_CATEGORY"].fillna("") != "None"]   # skip blockfaces with no parking at all
    pts = gpd.GeoDataFrame(imgs, geometry=gpd.points_from_xy(imgs.lon, imgs.lat), crs=4326).to_crs(32610)
    j = gpd.sjoin_nearest(pts, bf[["ELMNTKEY", "geometry"]], max_distance=SNAP_M, how="inner")
    j["year"] = j["time"].dt.year
    j["hour"] = j["time"].dt.hour
    j["day"] = j["time"].dt.date

    per = j.groupby("ELMNTKEY").agg(images=("id", "nunique"), days=("day", "nunique"),
                                     latest=("time", "max"), evening=("hour", lambda h: (h >= 17).sum()),
                                     night=("hour", lambda h: (h < 7).sum()))
    cov = bf[["ELMNTKEY", "UNITDESC", "SIDE", "PARKING_CATEGORY", "TOTAL_SPACES"]].merge(per, on="ELMNTKEY", how="left")
    cov.to_csv(DATA / "mapillary_ballard_coverage.csv", index=False)
    # Map version: one line per blockface with its coverage numbers
    geo = bf[["ELMNTKEY", "geometry"]].merge(cov, on="ELMNTKEY").to_crs(4326)
    geo["latest"] = geo["latest"].dt.strftime("%Y-%m-%d")
    for c in ["images", "days", "evening", "night"]:
        geo[c] = geo[c].fillna(0).astype(int)
    geo.to_file(DATA / "mapillary_ballard_coverage.geojson", driver="GeoJSON")

    n = len(cov)
    has = cov["images"].notna()
    recent = cov["latest"].notna() & (cov["latest"].dt.year >= 2023)
    print(f"Images in Ballard box: {len(imgs):,} ({imgs['is_pano'].mean():.0%} 360°); snapped to a blockface: {len(j):,}")
    print(f"Blockfaces with parking: {n:,}")
    print(f"  with any image:          {has.sum():,} ({has.mean():.0%})")
    print(f"  with an image 2023+:     {recent.sum():,} ({recent.mean():.0%})")
    print(f"  with 2+ capture days:    {(cov['days'] >= 2).sum():,} ({(cov['days'] >= 2).mean():.0%})")
    print(f"  with an evening image:   {(cov['evening'] > 0).sum():,} ({(cov['evening'] > 0).mean():.0%})")
    print("\nSnapped images by year:\n" + j.groupby("year")["id"].nunique().to_string())
    hours = j.groupby("hour")["id"].nunique()
    print("\nSnapped images by local hour:\n" + hours.to_string())
    for name, (lat, lon) in {"7024 19th Ave NW": (47.6797, -122.3826), "Ballard Ave NW": (47.6668, -122.3835)}.items():
        p = gpd.GeoSeries(gpd.points_from_xy([lon], [lat]), crs=4326).to_crs(32610).iloc[0]
        near = bf[bf.distance(p) < 250]["ELMNTKEY"]
        c = cov[cov["ELMNTKEY"].isin(near)]
        print(f"\nWithin 250 m of {name}: {len(c)} blockfaces, {c['images'].notna().sum()} with images, "
              f"{(c['latest'].dt.year >= 2023).sum()} with 2023+ images")


if __name__ == "__main__":
    main()
