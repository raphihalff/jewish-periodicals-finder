#!/usr/bin/env bash
# Monthly: refresh the local HathiTrust index from the Hathifiles.
# Runs on the server (cron) from the app folder, e.g. ~/periodicals. Downloads the newest
# full file with curl, builds cache/hathifiles.sqlite inside the app container
# (atomic swap), then deletes the download.
set -euo pipefail
cd "$(dirname "$0")/.."
LIST=https://www.hathitrust.org/files/hathifiles/hathi_file_list.json
url=$(curl -fsS "$LIST" | python3 -c '
import json,sys
d=[x for x in json.load(sys.stdin) if x.get("full")]
print(sorted(d, key=lambda x: x.get("created",""))[-1]["url"])')
name=$(basename "$url")
if [ -f cache/hathifiles.source ] && [ "$(cat cache/hathifiles.source)" = "$name" ]; then
  echo "$(date -Is) $name already indexed"; exit 0
fi
echo "$(date -Is) downloading $name"
curl -fsS -o "cache/$name" "$url"
docker exec periodicals-web python -m holdings_search.hathifiles build "cache/$name" cache/hathifiles.sqlite
echo "$name" > cache/hathifiles.source
rm -f "cache/$name"
echo "$(date -Is) done"
