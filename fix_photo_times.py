"""
Fix Mapillary photo times. Some cameras save Seattle local time as if it were UTC, which makes a
daytime photo look like a 2 am photo. Check only photos claiming evening/early morning:
if the sun was down at the claimed time but the photo is bright, the time is shifted, so add the
UTC offset back. Other photos from the same camera run (sequence) get the same fix.

Writes data/mapillary_time_fix.csv (id, captured_at corrected, in ms UTC).
"""
import io
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests
from PIL import Image, ImageStat

ROOT = Path(__file__).parent
DATA = ROOT / "data"
TOKEN = (ROOT / ".mapillary_key").read_text().strip()
LAT, LON = 47.67, -122.38
BRIGHT = 80          # mean gray level (0-255) above which a photo counts as daylight


def sun_altitude(ts_utc):
    """Approximate solar altitude in degrees over Ballard at a UTC time."""
    d = ts_utc.dayofyear + (ts_utc.hour + ts_utc.minute / 60) / 24
    decl = -23.44 * math.cos(2 * math.pi * (d + 10) / 365)
    solar_hour = ts_utc.hour + ts_utc.minute / 60 + LON / 15
    ha = math.radians(15 * (solar_hour - 12))
    la, de = math.radians(LAT), math.radians(decl)
    return math.degrees(math.asin(math.sin(la) * math.sin(de) + math.cos(la) * math.cos(de) * math.cos(ha)))


def meta(ids):
    r = requests.get("https://graph.mapillary.com/images", timeout=120, headers={"Authorization": f"OAuth {TOKEN}"},
                     params={"image_ids": ",".join(ids), "fields": "id,thumb_256_url,sequence"})
    r.raise_for_status()
    return r.json()["data"]


def brightness(url):
    try:
        img = Image.open(io.BytesIO(requests.get(url, timeout=60).content)).convert("L")
        return ImageStat.Stat(img).mean[0]
    except Exception:
        return None


def main():
    imgs = pd.read_csv(DATA / "mapillary_ballard_images.csv", dtype={"id": str})
    utc = pd.to_datetime(imgs["captured_at"], unit="ms", utc=True)
    local = utc.dt.tz_convert("America/Los_Angeles")
    imgs["offset_ms"] = -local.apply(lambda t: t.utcoffset().total_seconds() * 1000)   # 7 or 8 hours
    imgs["sun"] = utc.apply(sun_altitude)
    cand = imgs[(local.dt.hour < 7) | (local.dt.hour >= 17)].copy()
    print(f"checking {len(cand):,} photos that claim evening or early morning")

    ids = cand["id"].tolist()
    with ThreadPoolExecutor(8) as ex:
        rows = [m for batch in ex.map(meta, [ids[i:i + 100] for i in range(0, len(ids), 100)]) for m in batch]
    m = pd.DataFrame(rows).rename(columns={"thumb_256_url": "url"})
    with ThreadPoolExecutor(16) as ex:
        m["bright"] = list(ex.map(brightness, m["url"]))
    cand = cand.merge(m[["id", "sequence", "bright"]], on="id", how="left")

    # Shifted = sun clearly down at the claimed time, yet the photo looks like daylight
    cand["shifted"] = (cand["sun"] < -6) & (cand["bright"] > BRIGHT)
    bad_seqs = set(cand.loc[cand["shifted"], "sequence"].dropna())
    cand["shifted"] |= cand["sequence"].isin(bad_seqs)
    cand["captured_at_fixed"] = cand["captured_at"] + cand["shifted"] * cand["offset_ms"]

    cand[["id", "sequence", "captured_at", "captured_at_fixed", "sun", "bright", "shifted"]].to_csv(
        DATA / "mapillary_time_fix.csv", index=False)
    dark_ok = (cand["sun"] < -6) & (cand["bright"] <= BRIGHT)
    print(f"shifted (fixed): {cand['shifted'].sum():,} in {len(bad_seqs)} camera runs")
    print(f"genuinely dark night photos: {dark_ok.sum():,}")
    print(f"no thumbnail: {cand['bright'].isna().sum():,}")


if __name__ == "__main__":
    main()
