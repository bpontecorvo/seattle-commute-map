"""
Rebuild a published index.html from app.html without the data pipeline.

The built page is app.html with __CONFIG__ replaced by the config JSON that build_app.py wrote.
This keeps the config from an already-built page (the live gh-pages index.html, or output/app/index.html)
and swaps in the current app.html around it. Use it for any change to app.html; a change to the data
or config needs the full build_app.py run on the Mac (keys and raw data live there).

    python3 tools/regen.py app.html <built index.html to update in place>
"""
import sys
from pathlib import Path

src_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
src, cur = src_path.read_text(), out_path.read_text()
pre, post = src.split("__CONFIG__")
a = src.index("__CONFIG__")
before, after = src[a - 60:a], src[a + 10:a + 70]
i = cur.index(before) + len(before)
j = cur.index(after, i)
out_path.write_text(pre + cur[i:j] + post)
print(f"regen ok: config {j - i:,} chars, page {len(pre + cur[i:j] + post):,} chars")
