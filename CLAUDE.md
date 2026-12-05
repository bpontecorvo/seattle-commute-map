# seattlecommutemap.com

A MapLibre web map: if you work at a pin (default 333 Dexter Ave N), where should you live? It shows commute times by hour (drive, transit, bike), street parking, what housing costs, a "Find my spot" filter, a second place (partner's work, gym) and a Places overlay of points of interest.

## Where things are

- `app.html` is the whole app: HTML, CSS and JS in one file. Almost every change is here.
- `build_app.py` turns `app.html` plus the data into `output/app/` (the published page and its `data/`, `traffic/` and `surface/` files). It takes about 4 minutes and needs raw data and API keys that exist only on the owner's Mac.
- `build_*.py` are the data pipelines. `build_poi.py` handles Places, `build_bike_routes.py` bike routes, and `build_bedrooms.py` cost by bedrooms.
- `tools/` has these helpers:
  - `regen.py` rebuilds a page from `app.html` without the data pipeline.
  - `preview.sh` serves a local copy of the site.
  - `smoke.py` runs a browser test.
  - `keycheck.sh` checks for leaked keys.
  - `cloud-setup.sh` runs at the start of a cloud session.

## The live site

- GitHub Pages serves the `gh-pages` branch of this public repo at seattlecommutemap.com.
- The root is the app. `/classic/` is the old Leaflet site: never change or delete it. `/compare/` is a color test page.
- `.github/workflows/publish.yml` publishes automatically. Whenever `app.html` changes on `main`, it rebuilds `index.html` (`app.html` plus the config already in the live page) and pushes it to `gh-pages`. Pushing or merging to `main` is publishing.
- Data files (`data/*.js`, `traffic/`, `surface/`) are published by hand from the Mac after a full build.

## Rules

1. **Publishing needs the owner's go-ahead.** Work on a branch and open a pull request, or commit locally. Merge or push to `main` only when the owner says "publish". The owner reviews on the phone, so end with a short plain summary of what changed and how it was tested.
2. **Never publish or commit an API key.** The keys (`.tomtom_key`, `.mapillary_key`, `.ors_key`, `.census_key`, `.traveltime_keys`) are git-ignored and live only on the Mac. Run `tools/keycheck.sh <files>` before anything goes live; the publish workflow runs it too.
3. **Don't regenerate data in the cloud.** Without the keys and raw `data/` it can't be done. Changes to data or config (traffic times, census, places, bedrooms) wait for a session on the Mac.
4. **The repo is public.** Don't add personal details beyond what the owner wrote for the About panel.
5. **No AI attribution.** The owner wants commits and pull requests without Co-Authored-By, session links or "Generated with" lines. Keep code comments short and terse.

## Testing a change

```
tools/preview.sh                    # builds the page with your app.html and serves it at http://localhost:8766/
python3 tools/smoke.py               # desktop and phone: page errors, sideways overflow, screenshots
```

- Look at the screenshots, phone especially. Most visitors are on phones (390 to 430 px wide).
- In the browser, `window.__app.map()` is the MapLibre map and `window.__appReady` is set when the page has loaded.
- After changing `app.html`, rerun `tools/preview.sh --build` and reload.
- Map tiles come from tiles.openfreemap.org. If the smoke test says the map never became ready, the session probably can't reach it.

## Style

- The page speaks to home hunters in plain words.
- Changes are small and match the code around them (ES5-style JS, no build step, no frameworks).
- Phone and desktop layouts differ: CSS has `@media (max-width: 640px)` and JS has the `phone` flag.
