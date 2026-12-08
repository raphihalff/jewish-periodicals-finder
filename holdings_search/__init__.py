"""
holdings_search -- find physical and digital holdings of Jewish periodicals
(and other titles) across library catalogs and digital collections.

One engine, many front ends: the web tool (holdings_search.web) and batch
scripts call the same connectors and matcher.

    from holdings_search import Query, get_connector
    alma = get_connector("brandeis")
    hits = alma.search(Query(title="Yungṿarg", title_original="יונגווארג"))
"""

from .models import Query, Hit, DigitalStatus
from .connectors import get_connector, list_connectors

__all__ = ["Query", "Hit", "DigitalStatus", "get_connector", "list_connectors"]
