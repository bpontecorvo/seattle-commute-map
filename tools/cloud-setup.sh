#!/usr/bin/env bash
# Runs at the start of a Claude Code cloud session (see .claude/settings.json): test tools + a preview server.
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$(dirname "$0")/.."
python3 -m pip install -q playwright >/dev/null 2>&1 && python3 -m playwright install --with-deps chromium >/dev/null 2>&1 || echo "playwright install failed"
tools/preview.sh >/dev/null 2>&1 || echo "preview failed"
echo "cloud setup done: preview at http://localhost:8766/, tests: python3 tools/smoke.py"
