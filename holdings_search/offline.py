"""Digital-collection sites whose scans can't be opened at the moment.

Links to them are still shown, labelled, but counted as on-site only rather
than open online. Shared by every connector that reports scan links
(Index to Yiddish Periodicals, Europeana). Recheck now and then; remove an
entry when the site is back.
"""

# host fragment -> (platform label, note for the holdings line). Checked 2026-11-16.
OFFLINE = {
    "cbj.jhi.pl": ("Central Jewish Library (Warsaw) — temporarily offline",
                   "temporarily offline: the Jewish Historical Institute is moving its digital collections to a "
                   "new repository; readable meanwhile in its Warsaw reading room"),
}


def offline(url_or_host):
    """(label, note) when the link points to an offline site, else None."""
    s = (url_or_host or "").lower()
    return next((v for k, v in OFFLINE.items() if k in s), None)
