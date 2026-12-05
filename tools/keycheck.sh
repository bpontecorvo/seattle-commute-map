#!/usr/bin/env bash
# Fail if an API key could be in the files about to be published.  usage: tools/keycheck.sh <dir or file>...
# Prints only file names, never the matched text (GitHub logs are public).
# With the key files present (the Mac) it looks for the exact keys; anywhere else (GitHub, cloud) for their shapes.
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"; bad=0
for f in .tomtom_key .mapillary_key .ors_key .census_key; do
  [ -f "$root/$f" ] || continue
  k="$(tr -d '\n' < "$root/$f")"; [ -n "$k" ] && grep -rqF -- "$k" "$@" && { echo "KEY LEAK: $f found"; bad=1; }
done
for v in TOMTOM_KEY MAPILLARY_KEY; do
  k="${!v:-}"; [ -n "$k" ] && grep -rqF -- "$k" "$@" && { echo "KEY LEAK: $v found"; bad=1; }
done
grep -rlE 'MLY\|[0-9]{6,}\|[A-Za-z0-9]{20,}' "$@" | head -3 | grep . && { echo "KEY LEAK: Mapillary-style token"; bad=1; }
grep -rliE '(api\.tomtom\.com[^"'"'"' ]*key=|[?&](api_?key|key|access_token)=)[A-Za-z0-9_-]{20,}' "$@" | head -3 | grep . && { echo "KEY LEAK: key in a URL"; bad=1; }
[ $bad = 0 ] && echo "keys clean"
exit $bad
