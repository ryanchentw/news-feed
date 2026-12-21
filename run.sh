#!/usr/bin/env bash
# Run every topic that is due (or the ones named), writing into ./site (the gh-pages checkout).
#   ./run.sh              all due topics
#   ./run.sh hn           only hn (if due)
#   ./run.sh --force ai   run ai now even if not due
# Env: CLAUDE_CODE_OAUTH_TOKEN (CI), SITE_URL, SLACK_WEBHOOK_URL, CLAUDE_MODEL (optional)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p site
exec python3 engine.py run --site site "$@"
