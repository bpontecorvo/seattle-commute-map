"""
Photo-based street parking estimate for Ballard: count parked cars in Mapillary photos
(Mapillary's own object detections) and compare with SDOT's legal spaces on each street segment.

Per street segment (both sides of one block): pick up to 3 photos (recent, real evening/early-morning
first, separate days), count nearby vehicles in each, take the median, divide by legal spaces.
Then split segments into easy / medium / hard by thirds of that ratio.

Needs: .mapillary_key, data/mapillary_ballard_images.csv (mapillary_coverage.py),
       data/mapillary_time_fix.csv (fix_photo_times.py), data/legal_spaces.geojson (build_legal_spaces.py)
Writes: data/parking_photo_estimate.geojson (one line per blockface)
"""
import base64
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import mapbox_vector_tile
import pandas as pd
import requests
from shapely.geometry import shape

ROOT = Path(__file__).parent
DATA = ROOT / "data"
CACHE = DATA / "mapillary_detections"
TOKEN = (ROOT / ".mapillary_key").read_text().strip()
BBOX = (-122.405, 47.660, -122.365, 47.690)
SNAP_M = 15
PHOTOS = 3
VEHICLES = {"object--vehicle--car", "object--vehicle--truck", "object--vehicle--caravan"}
MIN_AREA = 0.0005          # share of the image; smaller detections are far-away cars
SPOTS = {"19th Ave NW at NW 70th St": (47.6797, -122.3826), "Ballard Ave NW": (47.6668, -122.3835)}


def detections(image_id):
    path = CACHE / f"{image_id}.json"
    if path.exists():
        try:
            return json.loads(path.read_text())
        except ValueError:
            pass                      # half-written by another thread: fetch again
    for _ in range(3):
        try:
            r = requests.get(f"https://graph.mapillary.com/{image_id}/detections", timeout=90,
                             headers={"Authorization": f"OAuth {TOKEN}"}, params={"fields": "value,geometry"})
            if r.ok:
                data = [d for d in r.json().get("data", []) if d["value"] in VEHICLES]
                tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(data))
                tmp.replace(path)     # atomic: readers never see a partial file
                return data
        except requests.RequestException:
            pass
    return None


def count_vehicles(dets):
    n = 0
    for d in dets:
        tile = mapbox_vector_tile.decode(base64.b64decode(d["geometry"]))
        for layer in tile.values():
            ext = layer.get("extent", 4096)
            for f in layer["features"]:
                if shape(f["geometry"]).area / ext ** 2 >= MIN_AREA:
                    n += 1
    return n


def main():
    CACHE.mkdir(exist_ok=True)
    imgs = pd.read_csv(DATA / "mapillary_ballard_images.csv", dtype={"id": str})
    fix = pd.read_csv(DATA / "mapillary_time_fix.csv", dtype={"id": str}).set_index("id")["captured_at_fixed"]
    imgs["captured_at"] = imgs["id"].map(fix).fillna(imgs["captured_at"]).astype("int64")
    imgs["time"] = pd.to_datetime(imgs["captured_at"], unit="ms", utc=True).dt.tz_convert("America/Los_Angeles")
    pts = gpd.GeoDataFrame(imgs, geometry=gpd.points_from_xy(imgs.lon, imgs.lat), crs=4326).to_crs(32610)

    bf = gpd.read_file(DATA / "legal_spaces.geojson").cx[BBOX[0]:BBOX[2], BBOX[1]:BBOX[3]].to_crs(32610)
    bf["busy_street"] = bf["PARKING_CATEGORY"].isin(["Paid Parking", "Time Limited Parking"])
    segs = bf.dissolve(by="UNITDESC", aggfunc={"PARKING_SPACES": "sum", "busy_street": "max"}).reset_index()
    segs = segs[segs["PARKING_SPACES"] > 0]

    j = gpd.sjoin_nearest(pts, segs[["UNITDESC", "busy_street", "geometry"]], max_distance=SNAP_M)
    # Sunday daytime on business streets: farmers market and other closures
    sunday = (j["time"].dt.dayofweek == 6) & j["time"].dt.hour.between(7, 15) & j["busy_street"]
    j = j[~sunday]
    j["offhours"] = (j["time"].dt.hour < 7) | (j["time"].dt.hour >= 17)
    j["recent"] = j["time"].dt.year >= 2023
    j["day"] = j["time"].dt.date
    j = j.sort_values(["UNITDESC", "recent", "offhours", "captured_at"], ascending=[True, False, False, False])
    picks = j.drop_duplicates(["UNITDESC", "day"]).groupby("UNITDESC").head(PHOTOS)
    print(f"{picks['UNITDESC'].nunique():,} street segments, {len(picks):,} photos to check")

    with ThreadPoolExecutor(12) as ex:
        dets = list(ex.map(detections, picks["id"]))
    picks = picks.assign(vehicles=[count_vehicles(d) if d is not None else None for d in dets]).dropna(subset=["vehicles"])

    per = picks.groupby("UNITDESC").agg(vehicles=("vehicles", "median"), photos=("id", "size"),
                                        latest=("time", "max"), offhours=("offhours", "sum"))
    segs = segs.merge(per, on="UNITDESC")
    segs["ratio"] = segs["vehicles"] / segs["PARKING_SPACES"]
    lo, hi = segs["ratio"].quantile([1 / 3, 2 / 3])
    segs["level"] = pd.cut(segs["ratio"], [-1, lo, hi, 1e9], labels=["Easy", "Medium", "Hard"]).astype(str)
    print(f"ratio cut points (cars seen per legal space): easy < {lo:.2f} <= medium < {hi:.2f} <= hard")

    for name, (lat, lon) in SPOTS.items():
        spot = gpd.GeoSeries(gpd.points_from_xy([lon], [lat]), crs=4326).to_crs(32610).iloc[0]
        near = segs[segs.distance(spot) < 300]
        print(f"{name}: {len(near)} segments within 300 m, median ratio {near['ratio'].median():.2f}, "
              f"levels {near['level'].value_counts().to_dict()}")

    out = bf[["UNITDESC", "SIDE", "PARKING_CATEGORY", "PARKING_SPACES", "geometry"]].merge(
        segs[["UNITDESC", "PARKING_SPACES", "vehicles", "photos", "latest", "offhours", "ratio", "level"]]
        .rename(columns={"PARKING_SPACES": "seg_spaces"}), on="UNITDESC")
    out["latest"] = out["latest"].dt.strftime("%Y-%m-%d %H:%M")
    out.to_crs(4326).to_file(DATA / "parking_photo_estimate.geojson", driver="GeoJSON")
    print(f"wrote {len(out):,} blockfaces; levels: {segs['level'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
