"""Core single-page fetcher.

scrape() is the one entry point. It walks the polite path in order: normalize
URL, check robots, wait for the rate-limit slot, GET, classify the response,
extract, optionally fall back to JS rendering, and return a fully-populated
FetchResult with provenance.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx

from . import extractor, js_fallback
from .models import FetchResult
from .politeness import (
    FetchConfig,
    PolitenessManager,
    looks_like_challenge,
    normalize_url,
)


def _utcnow() -> str:
    """ISO 8601 UTC timestamp, e.g. 2026-06-18T12:00:00Z."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _is_textual(content_type: str | None) -> bool:
    if not content_type:
        return True  # be lenient when servers omit the header
    ct = content_type.lower()
    return "html" in ct or "xml" in ct or ct.startswith("text/")


async def _get_with_backoff(pm: PolitenessManager, url: str, config: FetchConfig):
    """GET with polite backoff on 429/503.

    Returns (response, terminal). `terminal` is None on a normal response, or a
    (status, error) tuple when we gave up (network error, or exhausted retries
    on a slow-down signal — in which case the origin is marked blocked).
    """
    attempt = 0
    while True:
        await pm.wait_for_slot(url)
        try:
            resp = await pm.client.get(url, headers=config.headers())
        except httpx.HTTPError as exc:
            return None, ("error", f"request failed: {exc}")

        if resp.status_code in (429, 503):
            if attempt < config.max_retries:
                await asyncio.sleep(config.backoff_base * (2 ** attempt))
                attempt += 1
                continue
            pm.mark_blocked(url)
            return resp, (
                "blocked",
                f"slow-down signal (HTTP {resp.status_code}) persisted after "
                f"{config.max_retries} retries; backing off",
            )

        return resp, None


async def fetch_page(
    url: str,
    *,
    allow_js_fallback: bool = True,
    config: FetchConfig | None = None,
    politeness: PolitenessManager | None = None,
    _browser=None,
) -> tuple[FetchResult, str | None]:
    """Core worker: return (FetchResult, raw_html).

    raw_html is the server-rendered HTML when we got a usable 200 (used by the
    crawler for link discovery), else None. `scrape()` is the public wrapper
    that discards the HTML.
    """
    config = config or FetchConfig()
    own_pm = politeness is None
    pm = politeness or PolitenessManager(config)

    requested = url
    norm = normalize_url(url)

    try:
        # Origin already told us "no" earlier in this run — don't poke it again.
        if pm.is_blocked(norm):
            return (
                FetchResult(
                    url=norm,
                    requested_url=requested,
                    status="blocked",
                    fetched_at=_utcnow(),
                    error="origin previously marked blocked this run",
                ),
                None,
            )

        # robots.txt — checked before any content request fires.
        if not await pm.can_fetch(norm):
            return (
                FetchResult(
                    url=norm,
                    requested_url=requested,
                    status="skipped_robots",
                    fetched_at=_utcnow(),
                    error="disallowed by robots.txt",
                ),
                None,
            )

        # Serial per-origin: one request at a time, spaced by the rate gate.
        async with pm.lock_for(norm):
            resp, terminal = await _get_with_backoff(pm, norm, config)

        fetched_at = _utcnow()

        if terminal is not None:
            status, error = terminal
            return (
                FetchResult(
                    url=norm,
                    requested_url=requested,
                    status=status,
                    fetched_at=fetched_at,
                    http_status=resp.status_code if resp is not None else None,
                    content_type=(resp.headers.get("content-type") if resp is not None else None),
                    error=error,
                ),
                None,
            )

        final_url = str(resp.url)
        content_type = resp.headers.get("content-type")
        http_status = resp.status_code

        base = dict(
            url=final_url,
            requested_url=requested,
            fetched_at=fetched_at,
            http_status=http_status,
            content_type=content_type,
        )

        # 403 or a challenge interstitial: the site said no. Accept it, no retry.
        if http_status == 403:
            pm.mark_blocked(norm)
            return FetchResult(status="blocked", error="HTTP 403 forbidden", **base), None

        if http_status != 200:
            return FetchResult(status="error", error=f"HTTP {http_status}", **base), None

        html = resp.text

        if looks_like_challenge(html):
            pm.mark_blocked(norm)
            return (
                FetchResult(
                    status="blocked",
                    error="anti-bot challenge page detected; not escalating",
                    **base,
                ),
                None,
            )

        if not _is_textual(content_type):
            return (
                FetchResult(status="empty", error=f"non-textual content-type: {content_type}", **base),
                None,
            )

        markdown, title, canonical, method = extractor.extract(html, final_url)
        wc = extractor.word_count(markdown)

        status = "ok"
        if markdown is None or wc < config.thin_word_threshold:
            recovered = False
            if (
                allow_js_fallback
                and js_fallback.playwright_available()
                and extractor.looks_like_spa_shell(html, config.thin_word_threshold)
            ):
                md2, t2, c2, m2, rendered = await js_fallback.render_and_extract(
                    final_url,
                    user_agent=config.user_agent,
                    timeout=config.timeout,
                    browser=_browser,
                )
                if md2 is not None and extractor.word_count(md2) >= config.thin_word_threshold:
                    markdown, method = md2, m2
                    title = title or t2
                    canonical = canonical or c2
                    wc = extractor.word_count(markdown)
                    if rendered:
                        html = rendered  # let the crawler discover JS-injected links
                    recovered = True
            if not recovered:
                status = "empty"

        result = FetchResult(
            status=status,
            markdown=markdown,
            title=title,
            extraction_method=method,
            word_count=wc,
            canonical_url=canonical,
            **base,
        )
        return result, html
    finally:
        if own_pm:
            await pm.aclose()


async def scrape(
    url: str,
    *,
    allow_js_fallback: bool = True,
    config: FetchConfig | None = None,
    politeness: PolitenessManager | None = None,
    _browser=None,
) -> FetchResult:
    """Fetch a single page politely and return a FetchResult with provenance.

    `politeness` may be supplied so a crawl shares one manager (coherent robots
    cache / rate-limit state); otherwise a private one is created and closed.
    """
    result, _html = await fetch_page(
        url,
        allow_js_fallback=allow_js_fallback,
        config=config,
        politeness=politeness,
        _browser=_browser,
    )
    return result


def scrape_sync(url: str, *, allow_js_fallback: bool = True, config: FetchConfig | None = None) -> FetchResult:
    """Blocking convenience wrapper around scrape() for non-async callers."""
    return asyncio.run(scrape(url, allow_js_fallback=allow_js_fallback, config=config))
