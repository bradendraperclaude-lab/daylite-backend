"""friendly_fetch — a polite web content fetcher for cooperative sites.

Be a good citizen of the web: identify honestly, respect robots.txt, rate-limit
politely, and back off gracefully when a site isn't welcoming. Output is clean
markdown with provenance metadata attached.
"""

from __future__ import annotations

from .crawler import crawl
from .fetcher import scrape, scrape_sync
from .models import CrawlResult, FetchResult
from .politeness import DEFAULT_USER_AGENT, FetchConfig, PolitenessManager

__version__ = "0.1.0"

__all__ = [
    "scrape",
    "scrape_sync",
    "crawl",
    "FetchResult",
    "CrawlResult",
    "FetchConfig",
    "PolitenessManager",
    "DEFAULT_USER_AGENT",
    "__version__",
]
