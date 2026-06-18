"""Politeness guarantees: robots, rate limiting, backoff, and the no-escalation
line on 403."""

from __future__ import annotations

import time

import httpx
import pytest

from friendly_fetch import fetcher


def _robots(text: str):
    """Build a handler that serves robots.txt and 200s everything else."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=text, headers={"content-type": "text/plain"})
        return httpx.Response(200, html="<html><body><p>ok</p></body></html>")

    return handler


async def test_robots_disallow_blocks_can_fetch(make_pm):
    _config, pm = make_pm(_robots("User-agent: *\nDisallow: /private/\n"))

    assert await pm.can_fetch("https://site.test/public/page") is True
    assert await pm.can_fetch("https://site.test/private/secret") is False


async def test_scrape_returns_skipped_robots_for_disallowed(make_pm):
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        return httpx.Response(200, html="<html><body><p>secret</p></body></html>")

    config, pm = make_pm(handler)

    result = await fetcher.scrape("https://site.test/private/secret", config=config, politeness=pm)

    assert result.status == "skipped_robots"
    assert result.markdown is None
    # Crucially, robots was consulted but the disallowed page was never requested.
    assert "/robots.txt" in requested_paths
    assert "/private/secret" not in requested_paths


async def test_rate_limit_gate_enforces_minimum_interval(make_pm):
    _config, pm = make_pm(_robots("User-agent: *\nAllow: /\n"), default_delay=0.2)

    start = time.monotonic()
    await pm.wait_for_slot("https://site.test/a")  # first hit: immediate
    await pm.wait_for_slot("https://site.test/b")  # same origin: must wait
    elapsed = time.monotonic() - start

    assert elapsed >= 0.2


async def test_crawl_delay_from_robots_is_respected(make_pm):
    # Note: stdlib robotparser only accepts integer Crawl-delay values.
    _config, pm = make_pm(_robots("User-agent: *\nCrawl-delay: 1\n"), default_delay=0.05)
    # Effective delay should honour the larger robots Crawl-delay.
    assert await pm.crawl_delay_for("https://site.test/a") == 1.0


async def test_429_backs_off_then_marks_blocked(make_pm):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(429, text="slow down")

    config, pm = make_pm(handler, max_retries=2, backoff_base=0.01)

    result = await fetcher.scrape("https://site.test/page", config=config, politeness=pm)

    assert result.status == "blocked"
    assert result.http_status == 429
    # One initial attempt + max_retries retries.
    assert calls["n"] == 3
    assert pm.is_blocked("https://site.test/page") is True


async def test_503_also_backs_off_then_blocked(make_pm):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(503)

    config, pm = make_pm(handler, max_retries=1, backoff_base=0.01)
    result = await fetcher.scrape("https://site.test/page", config=config, politeness=pm)

    assert result.status == "blocked"
    assert calls["n"] == 2


async def test_403_does_not_retry_or_escalate(make_pm):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(403, text="forbidden")

    config, pm = make_pm(handler, max_retries=3, backoff_base=0.01)
    result = await fetcher.scrape("https://site.test/page", config=config, politeness=pm)

    assert result.status == "blocked"
    assert result.http_status == 403
    # The design line: a single request, no retry, no escalation.
    assert calls["n"] == 1
    assert pm.is_blocked("https://site.test/page") is True


async def test_unreachable_robots_defaults_to_allowed(make_pm):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            raise httpx.ConnectError("boom")
        return httpx.Response(200, html="<html><body><p>ok</p></body></html>")

    _config, pm = make_pm(handler)
    assert await pm.can_fetch("https://site.test/anything") is True
