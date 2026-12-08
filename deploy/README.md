# Deploying the web tool

How the public instance (tsaytshriftn.yiddish.nu) is deployed; adapt the paths to your server. The app runs in Docker,
in `~/periodicals`, behind Apache (with mod_proxy) under DirectAdmin's nginx:

| On the server | From this repo |
|---|---|
| `~/periodicals/holdings_search/` | the app (search engine + `web/`) |
| `~/periodicals/Dockerfile`, `compose.yaml`, `requirements.txt`, `.dockerignore` | container recipe (Python 3.12 + YAZ) |
| `~/periodicals/cache/` | HTTP cache, Otzar title list, search jobs (created by the app) |
| `~/periodicals/holdings_search/*.json` | saved title lists from other institutions (see the main README): built with `scripts/build_*.py`, copied to the server, not in git |
| `~/domains/tsaytshriftn.yiddish.nu/public_html/.htaccess` | `deploy/htaccess-tsaytshriftn` — serves the public pages from `site/`, forwards everything else to the container |
| `~/periodicals/build_site.sh` | `deploy/build_site.sh` — writes the public pages to `public_html/site/` |
| `~/domains/tsaytshriftn.yiddish.nu/public_html/site/` | built on the server by `build_site.sh` at every deploy, never edited by hand |

## Deploying a change

From the root of this checkout:

```bash
sh deploy/deploy.sh --dry-run     # optional: what the copy would change or delete on the server
sh deploy/deploy.sh
```

The script reads the server from `deploy/target`: one line, `<user>@<server>`. That file is git-ignored, so the
server stays out of the repository; `DEPLOY_TARGET=<user>@<server>` works too. It does these steps:

1. **Copy the code to the server.** Only what the app needs, including the git-ignored title lists in
   `holdings_search/`:

   ```bash
   rsync -az --delete --exclude __pycache__ --exclude .DS_Store holdings_search Dockerfile compose.yaml requirements.txt .dockerignore deploy/build_site.sh <user>@<server>:periodicals/
   ```

2. **Rebuild and restart the app, then rebuild the static pages:**

   ```bash
   ssh <user>@<server> 'cd periodicals && docker build -q --network host -t periodicals-web . && docker compose up -d --force-recreate && sh build_site.sh'
   ```

3. **Check the site answers:** `curl -s -o /dev/null -w "%{http_code}\n" https://<site>/healthz` gives 200 (401 if you
   have put a password on the app, below).

The secret files on the server (`nli_key`, `europeana_key`) are never copied: `compose.yaml` hands
them to the container, and a deploy leaves them alone. `.htaccess` is copied by hand, only when
`deploy/htaccess-tsaytshriftn` changes. Pushing to GitHub doesn't deploy anything.

`build_site.sh` re-renders the four public pages (search form, About, Preparing a list, Libraries & sources),
`robots.txt` and `/static/` into the web root, where Apache serves them directly; skip it and those pages keep
showing the previous deploy. Searches and results always come from the app.

The site is open. To put it behind a password again (for a private test instance, say): write the password to
`~/periodicals/web_password` (one line, chmod 600, any characters), add `HOLDINGS_WEB_PASSWORD_FILE:
/run/secrets/web_password` to the environment and a `web_password` secret to `compose.yaml`, and run the
`docker compose up -d --force-recreate` line. The app then asks for user `beta` (or `HOLDINGS_WEB_USER`) and that
password; the static pages need a password set in Apache as well.

Fallback if Apache's proxy module is off: add the `location /` block from
`deploy/nginx-tsaytshriftn.yiddish.nu.conf` in DirectAdmin → Admin → Custom HTTPD Configurations → tsaytshriftn.yiddish.nu (nginx).
