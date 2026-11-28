"""
Parking pilot, step 1: pick street segments near the two reference spots and the best Mapillary
photos of each, then download them for manual car counts.

Writes data/pilot/segments.csv and data/pilot/img/<area>_<n>_<k>.jpg
"""
import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from PIL import Image

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OUT = DATA / "pilot"
TOKEN = (ROOT / ".mapillary_key").read_text().strip()
SPOTS = {"19th": (47.6797, -122.3826), "ballard": (47.6668, -122.3835)}
PER_AREA = 12
PHOTOS_PER_SEG = 2
SNAP_M = 15


def main():
    (OUT / "img").mkdir(parents=True, exist_ok=True)
    legal = gpd.read_file(DATA / "legal_spaces.geojson")
    legal = legal.cx[-122.405:-122.365, 47.660:47.690].to_crs(32610)
    imgs = pd.read_csv(DATA / "mapillary_ballard_images.csv")
    imgs["time"] = pd.to_datetime(imgs["captured_at"], unit="ms", utc=True).dt.tz_convert("America/Los_Angeles")
    pts = gpd.GeoDataFrame(imgs, geometry=gpd.points_from_xy(imgs.lon, imgs.lat), crs=4326).to_crs(32610)

    # One street segment = both sides of one block (same UNITDESC)
    segs = legal.dissolve(by="UNITDESC", aggfunc={"PARKING_SPACES": "sum", "BLOCKFACE_LENGTH": "max"}).reset_index()
    segs = segs[(segs["PARKING_SPACES"] > 0) & (segs["BLOCKFACE_LENGTH"] > 150)]
    near = gpd.sjoin_nearest(pts, segs[["UNITDESC", "geometry"]], max_distance=SNAP_M, distance_col="d")

    rows = []
    for area, (lat, lon) in SPOTS.items():
        spot = gpd.GeoSeries(gpd.points_from_xy([lon], [lat]), crs=4326).to_crs(32610).iloc[0]
        cand = segs.assign(dist=segs.distance(spot)).sort_values("dist")
        cand = cand[cand["UNITDESC"].isin(near["UNITDESC"])].head(PER_AREA)
        for n, seg in enumerate(cand.itertuples(), 1):
            ims = near[near["UNITDESC"] == seg.UNITDESC].copy()
            mid = seg.geometry.interpolate(0.5, normalized=True)
            ims["mid_d"] = ims.distance(mid)
            ims["offhours"] = (ims["time"].dt.hour < 7) | (ims["time"].dt.hour >= 17)
            ims["recent"] = ims["time"].dt.year >= 2023
            ims["day"] = ims["time"].dt.date
            ims = ims.sort_values(["offhours", "recent", "mid_d"], ascending=[False, False, True])
            picked = ims.drop_duplicates("day").head(PHOTOS_PER_SEG)
            for k, im in enumerate(picked.itertuples(), 1):
                meta = requests.get(f"https://graph.mapillary.com/{im.id}", timeout=60,
                                    headers={"Authorization": f"OAuth {TOKEN}"},
                                    params={"fields": "thumb_2048_url,thumb_1024_url,is_pano"}).json()
                url = meta.get("thumb_2048_url") if meta.get("is_pano") else meta.get("thumb_1024_url")
                path = OUT / "img" / f"{area}_{n:02d}_{k}.jpg"
                path.write_bytes(requests.get(url, timeout=60).content)
                if meta.get("is_pano"):
                    # Equirectangular: keep the horizon band, where parked cars are
                    with Image.open(path) as p:
                        w, h = p.size
                        p.crop((0, int(h * 0.42), w, int(h * 0.68))).save(path, quality=88)
                rows.append({"area": area, "seg": n, "photo": k, "street": seg.UNITDESC,
                             "legal_spaces_both_sides": int(seg.PARKING_SPACES), "dist_m": round(seg.dist),
                             "image_id": im.id, "taken": im.time.strftime("%Y-%m-%d %H:%M"),
                             "pano": bool(meta.get("is_pano")), "file": path.name})
    pd.DataFrame(rows).to_csv(OUT / "segments.csv", index=False)
    print(pd.DataFrame(rows).drop(columns=["image_id"]).to_string())


if __name__ == "__main__":
    main()
