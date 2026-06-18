"""Core fetcher: response classification and provenance, all via MockTransport."""

from __future__ import annotations

import pathlib

import httpx
import pytest

from friendly_fetch import fetcher

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _site_handler(record: list[str] | None = None):
    article = load_fixture("static_article.html")
    spa = load_fixture("spa_shell.html")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if record is not None:
            record.append(path)
        if path == "/robots.txt":
            return httpx.Response(404)
        if path == "/article":
            return httpx.Response(200, html=article)
        if path == "/spa":
            return httpx.Response(200, html=spa)
        if path == "/redirect":
            return httpx.Response(302, headers={"location": "/article"})
        if path == "/forbidden":
            return httpx.Response(403, text="no")
        if path == "/challenge":
            return httpx.Response(200, html="<html><body><h1>Just a moment...</h1></body></html>")
        if path == "/missing":
            return httpx.Response(404, text="gone")
        return httpx.Response(404)

    return handler


async def test_static_article_returns_ok_with_provenance(make_pm):
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/article", config=config, politeness=pm)

    assert r.status == "ok"
    assert r.extraction_method == "trafilatura"
    assert r.markdown and r.markdown.startswith("# Tending a Friendlier Internet")
    assert r.title == "Tending a Friendlier Internet"
    assert r.canonical_url == "https://example.com/blog/friendlier-internet"
    assert r.http_status == 200
    assert r.content_type and "text/html" in r.content_type
    assert r.word_count and r.word_count > 50
    assert r.requested_url == "https://site.test/article"
    assert r.url == "https://site.test/article"
    # ISO-8601 UTC stamp present.
    assert r.fetched_at.endswith("Z")


async def test_robots_is_checked_before_the_content_request(make_pm):
    record: list[str] = []
    config, pm = make_pm(_site_handler(record))

    await fetcher.scrape("https://site.test/article", config=config, politeness=pm)

    assert record.index("/robots.txt") < record.index("/article")


async def test_redirect_sets_final_url(make_pm):
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/redirect", config=config, politeness=pm)

    assert r.status == "ok"
    assert r.requested_url == "https://site.test/redirect"
    assert r.url == "https://site.test/article"


async def test_403_returns_blocked(make_pm):
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/forbidden", config=config, politeness=pm)

    assert r.status == "blocked"
    assert r.http_status == 403


async def test_challenge_page_returns_blocked(make_pm):
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/challenge", config=config, politeness=pm)

    assert r.status == "blocked"
    assert "challenge" in (r.error or "").lower()


async def test_non_200_returns_error(make_pm):
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/missing", config=config, politeness=pm)

    assert r.status == "error"
    assert r.http_status == 404


async def test_spa_shell_without_playwright_is_empty(make_pm, monkeypatch):
    # Force the "Playwright unavailable" branch regardless of host environment.
    monkeypatch.setattr("friendly_fetch.fetcher.js_fallback.playwright_available", lambda: False)
    config, pm = make_pm(_site_handler())

    r = await fetcher.scrape("https://site.test/spa", config=config, politeness=pm)

    assert r.status == "empty"
    # Static path still produced a result object with provenance, just no body.
    assert r.http_status == 200


async def test_blocked_origin_short_circuits_subsequent_fetches(make_pm):
    config, pm = make_pm(_site_handler())

    first = await fetcher.scrape("https://site.test/forbidden", config=config, politeness=pm)
    assert first.status == "blocked"

    # A different path on the same (now-blocked) origin is not even requested.
    second = await fetcher.scrape("https://site.test/article", config=config, politeness=pm)
    assert second.status == "blocked"
    assert "previously marked blocked" in (second.error or "")
