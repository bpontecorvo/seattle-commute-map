"""
Build data/parking_occupancy.geojson: how full on-street parking typically is, per blockface
(one side of one block), from SDOT's Annual Parking Study (2014-2019, mostly paid-parking areas).

Occupancy = parked vehicles / legal spaces, averaged over the study hours of each blockface's most
recent study year. Counts during construction or event closures are dropped. Values over 100%
mean cars were parked illegally or in unmarked space.

Sources (City of Seattle open data, no key needed):
    Annual Parking Study Data   https://data.seattle.gov/d/7jzm-ucez
    Blockface (street geometry)  services.arcgis.com/ZOyb2t4B0UYuYNYH/.../Blockface/FeatureServer/1
"""
import io
import json
from pathlib import Path

import pandas as pd
import requests

DATA = Path(__file__).parent / "data"
STUDY_CSV = DATA / "parking_study.csv"
OUT = DATA / "parking_occupancy.geojson"
STUDY_URL = "https://data.seattle.gov/resource/7jzm-ucez.csv"
BLOCKFACE_URL = "https://services.arcgis.com/ZOyb2t4B0UYuYNYH/arcgis/rest/services/Blockface/FeatureServer/1/query"
EVENING_FROM = 17  # 5 pm


def download_study():
    if STUDY_CSV.exists():
        return pd.read_csv(STUDY_CSV, dtype={"elmntkey": "Int64"})
    cols = "elmntkey,study_area,study_year,date_time,unitdesc,side,parking_spaces,total_vehicle_count,construction,event_closure"
    r = requests.get(STUDY_URL, params={"$select": cols, "$limit": 500_000}, timeout=300)
    r.raise_for_status()
    STUDY_CSV.write_text(r.text)
    return pd.read_csv(io.StringIO(r.text), dtype={"elmntkey": "Int64"})


def occupancy_table(df):
    df = df.dropna(subset=["elmntkey", "parking_spaces", "total_vehicle_count", "date_time"])
    df = df[(df["construction"] != "Yes") & (df["event_closure"] != "Yes") & (df["parking_spaces"] > 0)]
    df = df.assign(hour=pd.to_datetime(df["date_time"], format="%m/%d/%Y %H:%M", errors="coerce").dt.hour)
    df = df.dropna(subset=["hour"])
    latest = df.groupby("elmntkey")["study_year"].transform("max")
    df = df[df["study_year"] == latest]

    def occ(g):
        return g["total_vehicle_count"].sum() / g["parking_spaces"].sum()

    rows = []
    for key, g in df.groupby("elmntkey"):
        day, eve = g[g["hour"] < EVENING_FROM], g[g["hour"] >= EVENING_FROM]
        rows.append({
            "elmntkey": int(key),
            "study_area": g["study_area"].iloc[0],
            "year": int(g["study_year"].iloc[0]),
            "street": g["unitdesc"].iloc[0],
            "side": g["side"].iloc[0],
            "spaces": int(g["parking_spaces"].median()),
            "occ": round(occ(g) * 100),
            "occ_day": round(occ(day) * 100) if len(day) else None,
            "occ_eve": round(occ(eve) * 100) if len(eve) else None,
            "counts": len(g),
        })
    return pd.DataFrame(rows)


def blockface_geometry(keys):
    feats = []
    keys = sorted(keys)
    for i in range(0, len(keys), 200):
        chunk = ",".join(str(k) for k in keys[i:i + 200])
        r = requests.post(BLOCKFACE_URL, timeout=120, data={
            "where": f"ELMNTKEY IN ({chunk})", "outFields": "ELMNTKEY,PARKING_CATEGORY",
            "outSR": 4326, "f": "geojson"})
        r.raise_for_status()
        feats += r.json()["features"]
    return feats


def main():
    occ = occupancy_table(download_study()).set_index("elmntkey")
    feats = blockface_geometry(occ.index.tolist())
    out, seen = [], set()
    for f in feats:
        key = f["properties"]["ELMNTKEY"]
        if key in seen or key not in occ.index or not f.get("geometry"):
            continue
        seen.add(key)
        props = {k: (None if pd.isna(v) else v) for k, v in occ.loc[key].to_dict().items()}
        props["category"] = f["properties"].get("PARKING_CATEGORY")
        out.append({"type": "Feature", "geometry": f["geometry"], "properties": props})
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": out}))
    print(f"{len(out)} of {len(occ)} studied blockfaces mapped; "
          f"years {int(occ['year'].min())}-{int(occ['year'].max())}; median occupancy {occ['occ'].median():.0f}%")


if __name__ == "__main__":
    main()
