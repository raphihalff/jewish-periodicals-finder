#!/bin/sh
# Run on the server in ~/periodicals after `docker compose up -d --force-recreate`:
# writes the public pages and static assets to the web root's site/ folder (see
# holdings_search/web/build_static.py and deploy/htaccess-tsaytshriftn), swapping it in whole.
set -e
ROOT="$HOME/domains/tsaytshriftn.yiddish.nu/public_html"
rm -rf "$ROOT/site.new" "$ROOT/site.old"
mkdir -p "$ROOT/site.new"
docker compose run --rm -T -v "$ROOT/site.new:/out" web python -m holdings_search.web.build_static /out >/dev/null
[ -f "$ROOT/site.new/index.html" ] || { echo "build_site: no index.html written" >&2; exit 1; }
chmod -R a+rX "$ROOT/site.new"
[ -d "$ROOT/site" ] && mv "$ROOT/site" "$ROOT/site.old"
mv "$ROOT/site.new" "$ROOT/site"
rm -rf "$ROOT/site.old"
echo "build_site: $(find "$ROOT/site" -type f | wc -l) files in $ROOT/site"
