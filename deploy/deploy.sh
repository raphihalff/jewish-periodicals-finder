#!/bin/sh
# Deploy the web tool from this checkout (see deploy/README.md).
#   sh deploy/deploy.sh             copy the code, rebuild and restart the app, rebuild the static pages
#   sh deploy/deploy.sh --dry-run   only show what the copy would change or delete on the server
# The server is read from deploy/target (one line, user@host; git-ignored) or $DEPLOY_TARGET.
set -e
cd "$(dirname "$0")/.."
TARGET="${DEPLOY_TARGET:-$(cat deploy/target 2>/dev/null || true)}"
[ -n "$TARGET" ] || { echo "deploy: put user@host in deploy/target (or set DEPLOY_TARGET)" >&2; exit 1; }
FILES="holdings_search Dockerfile compose.yaml requirements.txt .dockerignore deploy/build_site.sh"
if [ "$1" = "--dry-run" ]; then
  rsync -azn --delete --itemize-changes --exclude __pycache__ --exclude .DS_Store $FILES "$TARGET:periodicals/"
  exit
fi
rsync -az --delete --exclude __pycache__ --exclude .DS_Store $FILES "$TARGET:periodicals/"
ssh "$TARGET" 'cd periodicals && docker build -q --network host -t periodicals-web . >/dev/null && docker compose up -d --force-recreate && sh build_site.sh'
echo "deploy: done; the site answers $(curl -s -o /dev/null -w '%{http_code}' "${SITE_URL:-https://tsaytshriftn.yiddish.nu}/healthz") at /healthz (401 = up, password on)"
