"""Write the four public pages (search form, About, Preparing a list, Libraries &
sources), robots.txt and the static assets as plain files, so the web server in
front of the app can serve them directly: they then load instantly while the
app is busy with long list searches, and stay up while it restarts. Searches
(/search) and results (/jobs/...) still go to the app.

    python -m holdings_search.web.build_static OUT_DIR

Run at every deploy (see deploy/README.md); the pages are rendered from the
same templates and data as the app's own routes.
"""

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from .app import HERE, PUBLIC_PAGES, ROBOTS, templates


def build(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    for path, (name, template, context) in PUBLIC_PAGES.items():
        request = SimpleNamespace(url=SimpleNamespace(path=path))     # the nav marks the current page
        html = templates.env.get_template(template).render(request=request, **context())
        (out / name).write_text(html, encoding="utf-8")
    (out / "robots.txt").write_text(ROBOTS, encoding="utf-8")
    shutil.copytree(HERE / "static", out / "static", dirs_exist_ok=True)
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


if __name__ == "__main__":
    for f in build(Path(sys.argv[1])):
        print(f)
