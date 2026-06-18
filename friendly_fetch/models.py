"""Data models for friendly_fetch.

Provenance is first-class here: every fetch records *where* content came from
and *how* it was obtained, so downstream pipelines get audit-ready records
rather than anonymous blobs of markdown.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


# Allowed values for FetchResult.status — kept as a tuple for cheap validation
# and so callers/tests can reference the canonical set.
FETCH_STATUSES = (
    "ok",
    "blocked",
    "empty",
    "error",
    "skipped_robots",
)

EXTRACTION_METHODS = (
    "trafilatura",
    "readability",
    "playwright",
)


@dataclass
class FetchResult:
    url: str                          # final URL after redirects
    requested_url: str               # the URL we were asked to fetch
    status: str                       # one of FETCH_STATUSES
    markdown: str | None = None       # clean extracted content
    title: str | None = None
    fetched_at: str = ""             # ISO 8601 UTC timestamp
    http_status: int | None = None
    content_type: str | None = None
    extraction_method: str | None = None  # one of EXTRACTION_METHODS or None
    word_count: int | None = None
    error: str | None = None          # human-readable reason on failure
    canonical_url: str | None = None  # from <link rel=canonical> if present

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CrawlResult:
    root_url: str
    pages: list[FetchResult] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    pages_fetched: int = 0
    pages_skipped: int = 0            # robots-disallowed, off-domain, dupes, over-limit
    robots_respected: bool = True     # always True; surfaced for auditability

    def to_dict(self) -> dict:
        return asdict(self)
