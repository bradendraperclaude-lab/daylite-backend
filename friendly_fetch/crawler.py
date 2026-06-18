"""Breadth-first, polite crawler.

Shares one PolitenessManager across the whole crawl so robots caching and
per-origin rate limiting stay coherent. Per-origin concurrency is 1 (enforced
by the politeness locks); parallelism is only ever across distinct origins.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import extractor
from .fetcher import fetch_page
from .models import CrawlResult, FetchResult
from .politeness import (
    FetchConfig,
    PolitenessManager,
    normalize_url,
)
from .politeness import same_origin as _same_origin


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


async def crawl(
    root_url: str,
    *,
    max_pages: int = 50,
    max_depth: int = 2,
    same_origin: bool = True,
    allow_js_fallback: bool = True,
    config: FetchConfig | None = None,
    politeness: PolitenessManager | None = None,
) -> CrawlResult:
    config = config or FetchConfig()
    own_pm = politeness is None
    pm = politeness or PolitenessManager(config)

    root = normalize_url(root_url)
    same_origin_only = same_origin  # avoid shadowing the imported predicate

    started_at = _utcnow()
    pages: list[FetchResult] = []
    visited: set[str] = set()
    skipped = 0

    # Frontier of (url, depth). Start with the root at depth 0.
    frontier: list[tuple[str, int]] = [(root, 0)]
    visited.add(root)

    try:
        while frontier and len(pages) < max_pages:
            url, depth = frontier.pop(0)

            # robots check before fetching (it is also re-checked inside fetch).
            if not await pm.can_fetch(url):
                skipped += 1
                pages.append(
                    FetchResult(
                        url=url,
                        requested_url=url,
                        status="skipped_robots",
                        fetched_at=_utcnow(),
                        error="disallowed by robots.txt",
                    )
                )
                continue

            result, html = await fetch_page(
                url,
                allow_js_fallback=allow_js_fallback,
                config=config,
                politeness=pm,
            )
            pages.append(result)

            # Enqueue links only from successfully fetched pages within depth.
            if html and depth < max_depth and len(pages) + len(frontier) < max_pages:
                for link in extractor.extract_links(html, result.url):
                    nlink = normalize_url(link)
                    if nlink in visited:
                        continue
                    if same_origin_only and not _same_origin(nlink, root):
                        skipped += 1
                        continue
                    if not await pm.can_fetch(nlink):
                        skipped += 1
                        continue
                    visited.add(nlink)
                    frontier.append((nlink, depth + 1))

        # Anything still queued when we hit max_pages counts as skipped.
        skipped += len(frontier)
    finally:
        if own_pm:
            await pm.aclose()

    fetched = sum(1 for p in pages if p.status not in ("skipped_robots",))

    return CrawlResult(
        root_url=root,
        pages=pages,
        started_at=started_at,
        finished_at=_utcnow(),
        pages_fetched=fetched,
        pages_skipped=skipped,
        robots_respected=True,
    )
