"""
Price per square foot of recent home sales, by block group (King County).

  data/assessor/*.csv     King County Assessor data download (sales, houses, condo units)
  data/assessor/parcel_points.csv   parcel locations (fetch_parcel_points.py)
  -> data/price_per_sqft_bg.json   {GEOID: {ppsf, n, house, n_house, condo, n_condo, nearby}}

Sales: last 3 years, houses and condos, ordinary sales only (warranty deed, no special reason, no
assessor warning, one parcel per sale), building not built or rebuilt after the sale.
Square feet: total living area for houses (one building on the parcel), unit footage for condos.
Each sale is adjusted to today's prices with a countywide monthly index (median $/sq ft by month),
so a sale from 2024 counts as if it sold now.
Block groups with fewer than MIN_SALES sales use the nearest sales (up to 1.5 km) and are flagged.
"""
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
A = ROOT / "data" / "assessor"
YEARS = 3
MIN_SALES = 8
NEAR_M = 1500


def log(msg):
    print(msg, flush=True)


def sales():
    cols = ["ExciseTaxNbr", "Major", "Minor", "DocumentDate", "SalePrice", "PropertyType", "PrincipalUse",
            "SaleInstrument", "SaleReason", "SaleWarning"]
    s = pd.read_csv(A / "EXTR_RPSale.csv", usecols=cols, dtype=str, encoding="latin-1")
    s = s.apply(lambda c: c.str.strip())
    s["date"] = pd.to_datetime(s["DocumentDate"], format="%m/%d/%Y", errors="coerce")
    end = s["date"].max()
    s = s[s["date"] > end - pd.DateOffset(years=YEARS)]
    s["price"] = pd.to_numeric(s["SalePrice"], errors="coerce")
    multi = s["ExciseTaxNbr"].map(s["ExciseTaxNbr"].value_counts()) > 1
    ok = (s["PrincipalUse"].isin(["6", "2"]) & s["PropertyType"].isin(["11", "14"])
          & s["SaleInstrument"].isin(["2", "3", "4", "5"]) & (s["SaleReason"] == "1")
          & (s["SaleWarning"].fillna("") == "") & ~multi & (s["price"] >= 100_000))
    s = s[ok].copy()
    s["kind"] = np.where(s["PrincipalUse"] == "2", "condo", "house")
    log(f"{len(s):,} ordinary house and condo sales, {s['date'].min():%b %Y} to {end:%b %Y}")
    return s[["Major", "Minor", "date", "price", "kind"]], end


def living_area():
    b = pd.read_csv(A / "EXTR_ResBldg.csv", usecols=["Major", "Minor", "SqFtTotLiving", "YrBuilt", "YrRenovated"],
                    dtype=str, encoding="latin-1").apply(lambda c: c.str.strip())
    b = b[b.groupby(["Major", "Minor"])["Major"].transform("size") == 1]      # one building on the parcel
    b["sqft"] = pd.to_numeric(b["SqFtTotLiving"], errors="coerce")
    b["built"] = pd.to_numeric(b[["YrBuilt", "YrRenovated"]].apply(pd.to_numeric, errors="coerce").max(axis=1))
    c = pd.read_csv(A / "EXTR_CondoUnit2.csv", usecols=["Major", "Minor", "Footage", "YrBuilt"],
                    dtype=str, encoding="latin-1").apply(lambda c: c.str.strip())
    c["sqft"] = pd.to_numeric(c["Footage"], errors="coerce")
    c["built"] = pd.to_numeric(c["YrBuilt"], errors="coerce")
    return pd.concat([b[["Major", "Minor", "sqft", "built"]], c[["Major", "Minor", "sqft", "built"]]])


def locations():
    p = pd.read_csv(A / "parcel_points.csv", dtype={"MAJOR": str, "MINOR": str}).dropna(subset=["LAT", "LON"])
    p["Major"], p["Minor"] = p["MAJOR"].str.zfill(6), p["MINOR"].str.zfill(4)
    exact = p.drop_duplicates(["Major", "Minor"]).set_index(["Major", "Minor"])[["LAT", "LON"]]
    by_major = p.groupby("Major")[["LAT", "LON"]].median()              # condo units: their building's parcel
    return exact, by_major


def main():
    s, end = sales()
    s = s.merge(living_area(), on=["Major", "Minor"], how="inner")
    s = s[(s["sqft"] >= 300) & (s["sqft"] <= 10_000) & ~(s["built"] > s["date"].dt.year)]
    s["ppsf"] = s["price"] / s["sqft"]
    s = s[s["ppsf"].between(80, 3000)]

    # Countywide monthly index: median $/sq ft by month, 3-month rolling; adjust each sale to the last month
    month = s["date"].dt.to_period("M")
    idx = s.groupby(month)["ppsf"].median().rolling(3, center=True, min_periods=1).median()
    s["adj"] = s["ppsf"] * float(idx.iloc[-1]) / month.map(idx).astype(float)
    log(f"index: {idx.iloc[0]:.0f} $/sq ft ({idx.index[0]}) -> {idx.iloc[-1]:.0f} ({idx.index[-1]})")

    exact, by_major = locations()
    key = pd.MultiIndex.from_frame(s[["Major", "Minor"]])
    ll = exact.reindex(key).to_numpy()
    miss = np.isnan(ll[:, 0])
    ll[miss] = by_major.reindex(s["Major"][miss]).to_numpy()
    s["lat"], s["lon"] = ll[:, 0], ll[:, 1]
    s = s.dropna(subset=["lat"])
    log(f"{len(s):,} sales with living area and location "
        f"({(s['kind'] == 'house').sum():,} houses, {(s['kind'] == 'condo').sum():,} condos)")

    pts = gpd.GeoDataFrame(s, geometry=gpd.points_from_xy(s["lon"], s["lat"]), crs=4326).to_crs(32610)
    bgs = gpd.read_file(ROOT / "data" / "bg_region_rpz.geojson")[["GEOID", "geometry"]].to_crs(32610)
    joined = gpd.sjoin(pts, bgs, predicate="within")
    in_bg = joined.groupby("GEOID")
    kc = bgs[bgs["GEOID"].str.startswith("53033")]
    xy = np.c_[pts.geometry.x, pts.geometry.y]
    out = {}
    for geoid, geom in zip(kc["GEOID"], kc.geometry):
        rows = in_bg.get_group(geoid) if geoid in in_bg.groups else pts.iloc[[]]
        nearby = len(rows) < MIN_SALES
        if nearby:      # too few sales inside: nearest sales to the block group's center, within 1.5 km
            c = geom.representative_point()
            d = np.hypot(xy[:, 0] - c.x, xy[:, 1] - c.y)
            take = np.argsort(d)[:MIN_SALES * 2]
            rows = pts.iloc[take[d[take] <= NEAR_M]]
            if len(rows) < MIN_SALES:
                continue
        h, k = rows[rows["kind"] == "house"]["adj"], rows[rows["kind"] == "condo"]["adj"]
        out[geoid] = {"ppsf": round(float(rows["adj"].median())), "n": int(len(rows)),
                      "house": round(float(h.median())) if len(h) >= 3 else None, "n_house": int(len(h)),
                      "condo": round(float(k.median())) if len(k) >= 3 else None, "n_condo": int(len(k)),
                      "nearby": bool(nearby)}
    meta = {"end": f"{end:%b %Y}", "years": YEARS, "index_latest": round(float(idx.iloc[-1]))}
    (ROOT / "data" / "price_per_sqft_bg.json").write_text(json.dumps({"meta": meta, "bg": out}))
    v = np.array([o["ppsf"] for o in out.values()])
    log(f"{len(out):,} King County block groups ({sum(o['nearby'] for o in out.values())} from nearby sales); "
        f"$/sq ft median {np.median(v):.0f}, 10th {np.percentile(v, 10):.0f}, 90th {np.percentile(v, 90):.0f}")


if __name__ == "__main__":
    main()
