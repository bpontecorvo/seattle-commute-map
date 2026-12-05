#!/usr/bin/env bash
# Serve the site with the current app.html at http://localhost:8766/  (works on the Mac and in a cloud session)
# Takes the live site's data from the gh-pages branch (no keys or raw data needed), drops in app.html, serves it.
#   tools/preview.sh          build + serve in the background
#   tools/preview.sh --build  rebuild index.html only (the server picks it up)
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
port="${PREVIEW_PORT:-8766}"
dir="${PREVIEW_DIR:-${TMPDIR:-/tmp}/scm-site}"
if [ ! -d "$dir/.git" ]; then
  git clone -q --depth 1 --branch gh-pages --filter=blob:none --sparse "$(git -C "$root" remote get-url origin)" "$dir"
  git -C "$dir" sparse-checkout set --no-cone '/*' '!/classic/' '!/lab/'
else
  git -C "$dir" checkout -q -- index.html && git -C "$dir" pull -q --depth 1 || true
fi
python3 "$root/tools/regen.py" "$root/app.html" "$dir/index.html"
[ "${1:-}" = "--build" ] && exit 0
echo "$dir" > "$dir/.preview-id"
if [ "$(curl -s "localhost:$port/.preview-id")" != "$dir" ]; then
  if curl -s -o /dev/null "localhost:$port"; then echo "port $port is busy with another server: set PREVIEW_PORT" >&2; exit 1; fi
  (cd "$dir" && nohup python3 -m http.server "$port" >/dev/null 2>&1 &)
  sleep 1
fi
echo "preview: http://localhost:$port/  (files in $dir)"
