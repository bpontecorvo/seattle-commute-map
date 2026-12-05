"""
Smoke test: load the page on a desktop and a phone viewport, wait for the map, report page errors and
sideways overflow, save screenshots.   python3 tools/smoke.py [url] [outdir]
Needs: pip install playwright && python3 -m playwright install chromium   (the cloud setup hook does this)
"""
import sys
from playwright.sync_api import sync_playwright

url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8766/"
out = sys.argv[2] if len(sys.argv) > 2 else "."
bad = 0
with sync_playwright() as p:
    b = p.chromium.launch(args=["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    for name, vp, mob in (("desktop", {"width": 1440, "height": 900}, False), ("phone", {"width": 390, "height": 844}, True)):
        pg = b.new_page(viewport=vp, is_mobile=mob, has_touch=mob, device_scale_factor=2 if mob else 1)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))
        pg.add_init_script("localStorage.setItem('tour_v2','1')")      # skip the tour
        pg.goto(url, wait_until="load", timeout=120000)
        try:
            pg.wait_for_function("window.__appReady", timeout=90000)
        except Exception:
            errs.append("map never became ready (tiles blocked? check network access)")
        pg.wait_for_timeout(2500)
        over = pg.evaluate("document.body.scrollWidth - innerWidth")
        pg.screenshot(path=f"{out}/smoke_{name}.png")
        ok = not errs and over <= 0
        bad |= not ok
        print(f"{name}: {'ok' if ok else 'PROBLEM'}  errors={errs}  sideways overflow={over}px  -> {out}/smoke_{name}.png")
        pg.close()
    b.close()
sys.exit(1 if bad else 0)
