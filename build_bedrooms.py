"""
Cost by number of bedrooms, for Find my spot (people know bedrooms, not square feet).

Rent (by census tract, ACS 2020-2024 B25031): the median rent for a studio, 1, 2, 3 and 4 bedrooms. Where the Census
has no estimate for that size, or its margin of error is above 30%, the tract's size-adjusted rent level (the
'Rent, size-adjusted' layer) stands in: the regional median for that size, scaled by how the tract compares.

Buy (by block group, King County): the block group's price per square foot (recent sales, see build_price_per_sqft.py)
times the typical size of a home with that many bedrooms nearby: the median living area of the 25 nearest sold
homes with that bedroom count, within 3 km. So '3 bedrooms' means a typical local 3-bedroom, house or condo.

enrich(fc_rentsize, fc_ppsf) adds r = [studio, 1, 2, 3, 4+] ($/mo) and p = [1, 2, 3, 4+] ($) to the page's features.
"""
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import shape

import build_price_per_sqft as pps

ROOT = Path(__file__).parent
A = ROOT / "data" / "assessor"
NEAR_N, NEAR_M, MAX_MOE = 25, 3000, 0.30


def _bgs():
    return gpd.read_file(ROOT / "data" / "bg_region_rpz.geojson")[["GEOID", "geometry"]]


def _geoid_of(fc, bgs):
    """GEOID of the block group under each feature (its representative point)."""
    pts = gpd.GeoDataFrame(geometry=[shape(f["geometry"]).representative_point() for f in fc["features"]], crs=4326)
    j = gpd.sjoin(pts, bgs.to_crs(4326), predicate="within", how="left")
    j = j[~j.index.duplicated()]
    return list(j["GEOID"])


def rent_by_beds():
    rows = json.loads((ROOT / "data" / "acs_tract_rent_bedrooms.json").read_text())
    head, rows = rows[0], rows[1:]
    ix = {k: i for i, k in enumerate(head)}

    def num(r, k):
        try:
            v = float(r[ix[k]])
            return v if v > 0 else None
        except (TypeError, ValueError):
            return None
    out, region = {}, [[] for _ in range(5)]
    for r in rows:
        t = "53" + r[ix["county"]] + r[ix["tract"]]
        vals = []
        for b in range(5):                        # B25031_002..006: studio .. 4 bedrooms
            e, m = num(r, f"B25031_00{b + 2}E"), num(r, f"B25031_00{b + 2}M")
            units = num(r, f"B25042_0{b + 10}E") or 0
            ok = e is not None and m is not None and m / e <= MAX_MOE
            vals.append(e if ok else None)
            if ok:
                region[b] += [e] * max(1, int(units // 50))
        out[t] = vals
    med = [float(np.median(x)) for x in region]
    return out, med


def sqft_by_beds():
    s, _ = pps.sales()
    b = pd.read_csv(A / "EXTR_ResBldg.csv", usecols=["Major", "Minor", "SqFtTotLiving", "Bedrooms"], dtype=str,
                    encoding="latin-1").apply(lambda c: c.str.strip())
    b = b[b.groupby(["Major", "Minor"])["Major"].transform("size") == 1]
    b = b.rename(columns={"SqFtTotLiving": "sqft", "Bedrooms": "beds"})
    c = pd.read_csv(A / "EXTR_CondoUnit2.csv", usecols=["Major", "Minor", "Footage", "NbrBedrooms"], dtype=str,
                    encoding="latin-1").apply(lambda c: c.str.strip())
    c = c.rename(columns={"Footage": "sqft", "NbrBedrooms": "beds"})
    h = pd.concat([b, c])
    h["sqft"], h["beds"] = pd.to_numeric(h["sqft"], errors="coerce"), pd.to_numeric(h["beds"], errors="coerce")
    s = s.merge(h, on=["Major", "Minor"]).dropna(subset=["sqft", "beds"])
    s = s[(s["sqft"] >= 300) & (s["sqft"] <= 10_000) & (s["beds"] >= 1)]
    exact, by_major = pps.locations()
    key = pd.MultiIndex.from_frame(s[["Major", "Minor"]])
    ll = exact.reindex(key).to_numpy()
    miss = np.isnan(ll[:, 0])
    ll[miss] = by_major.reindex(s["Major"][miss]).to_numpy()
    s["lat"], s["lon"] = ll[:, 0], ll[:, 1]
    s = s.dropna(subset=["lat"])
    s["b"] = s["beds"].clip(upper=4).astype(int)
    print(f"bedrooms: {len(s):,} sales with bedrooms; median sq ft by bedrooms "
          + ", ".join(f"{b}: {s[s.b == b].sqft.median():.0f}" for b in range(1, 5)))
    return s


def enrich(rentsize, ppsf):
    bgs = _bgs()
    # rent
    rb, med = rent_by_beds()
    for f, g in zip(rentsize["features"], _geoid_of(rentsize, bgs)):
        vals = rb.get(g[:11]) if isinstance(g, str) else None
        level = f["properties"].get("v")              # a typical 1-bedroom at this area's level
        r = []
        for b in range(5):
            v = vals[b] if vals else None
            if v is None and level:
                v = level * med[b] / med[1]
            r.append(int(round(v / 10) * 10) if v else None)
        f["properties"]["r"] = r
    # buy
    s = sqft_by_beds()
    m = gpd.GeoSeries(gpd.points_from_xy(s["lon"], s["lat"]), crs=4326).to_crs(32610)
    xy = np.c_[m.x, m.y]
    trees = {b: (xy[s["b"].to_numpy() == b], s["sqft"].to_numpy()[s["b"].to_numpy() == b]) for b in range(1, 5)}
    cents = gpd.GeoSeries([shape(f["geometry"]).representative_point() for f in ppsf["features"]], crs=4326).to_crs(32610)
    for f, c in zip(ppsf["features"], cents):
        v, p = f["properties"].get("v"), []
        for b in range(1, 5):
            pts, sq = trees[b]
            d = np.hypot(pts[:, 0] - c.x, pts[:, 1] - c.y)
            i = np.argpartition(d, NEAR_N)[:NEAR_N]
            i = i[d[i] <= NEAR_M]
            p.append(int(round(v * float(np.median(sq[i])) / 5000) * 5000) if v and len(i) >= 8 else None)
        f["properties"]["p"] = p
    n = sum(1 for f in ppsf["features"] if f["properties"]["p"][2])
    print(f"bedrooms: rent for {len(rentsize['features'])} tracts (regional medians "
          + ", ".join(f"${x:,.0f}" for x in med) + f"); typical prices for {n}/{len(ppsf['features'])} block groups")


if __name__ == "__main__":
    import re
    load = lambda p: json.loads(re.match(r'__dl\("[^"]+",(.*)\);\s*$', Path(p).read_text(), re.S).group(1))
    r, pp = load("output/app/data/rentsize.js"), load("output/app/data/ppsf.js")
    enrich(r, pp)
    for name, fc in (("rentsize", r), ("ppsf", pp)):
        Path(f"output/app/data/{name}.js").write_text(f'__dl({json.dumps(name)},{json.dumps(fc, separators=(",", ":"))});\n')
    f = pp["features"][0]["properties"]; print(f["tip"], f["p"]); print(r["features"][0]["properties"]["tip"], r["features"][0]["properties"]["r"])
