"""Crawler: BFS frontier, dedup, depth/page caps, same-origin and robots skips."""

from __future__ import annotations

import httpx
import pytest

from friendly_fetch import crawler
from friendly_fetch.politeness import FetchConfig, PolitenessManager

LONG = (
    "The cooperative majority of the web stays open precisely because the "
    "well behaved tools do not spoil it for everyone else who depends on it. "
    "Polite clients announce themselves and tread lightly across every host."
)


def _page(links: list[str]) -> str:
    anchors = "".join(f'<a href="{h}">link</a>' for h in links)
    return (
        f"<html><head><title>Page</title></head><body><article>"
        f"<h1>Heading</h1><p>{LONG}</p>{anchors}</article></body></html>"
    )


def _handler() -> "callable":
    pages = {
        "/": _page(["/a", "/b", "/a", "https://other.test/x", "/private/secret"]),
        "/a": _page(["/c", "/a"]),
        "/b": _page(["/a"]),
        "/c": _page(["/a"]),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        body = pages.get(request.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, html=body)

    return handler


async def _crawl(**kwargs):
    """Run crawl() against the MockTransport site via an injected manager."""
    config = FetchConfig(default_delay=0.0)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(_handler()),
        headers=config.headers(),
        follow_redirects=True,
        timeout=config.timeout,
    )
    pm = PolitenessManager(config, client=client)
    try:
        return await crawler.crawl("https://site.test/", config=config, politeness=pm, **kwargs)
    finally:
        await client.aclose()


async def test_crawl_follows_same_origin_links_within_depth():
    result = await _crawl(max_pages=50, max_depth=2)

    fetched_urls = {p.url for p in result.pages}
    assert "https://site.test/" in fetched_urls
    assert "https://site.test/a" in fetched_urls
    assert "https://site.test/b" in fetched_urls
    assert "https://site.test/c" in fetched_urls
    assert result.robots_respected is True


async def test_crawl_skips_offorigin_and_robots_disallowed():
    result = await _crawl(max_pages=50, max_depth=2)

    urls = {p.url for p in result.pages}
    # Off-origin link never fetched.
    assert not any("other.test" in u for u in urls)
    # robots-disallowed path never fetched.
    assert not any("/private/" in u for u in urls)
    # Those skips are tallied.
    assert result.pages_skipped >= 2


async def test_crawl_dedups_repeated_links():
    result = await _crawl(max_pages=50, max_depth=3)
    urls = [p.url for p in result.pages]
    # /a is linked many times but fetched exactly once.
    assert urls.count("https://site.test/a") == 1


async def test_crawl_respects_max_pages():
    result = await _crawl(max_pages=2, max_depth=3)
    assert len(result.pages) <= 2


async def test_crawl_respects_max_depth():
    # depth 0 = root only; /a,/b,/c are at depth >= 1 and must not appear.
    result = await _crawl(max_pages=50, max_depth=0)
    urls = {p.url for p in result.pages}
    assert urls == {"https://site.test/"}
