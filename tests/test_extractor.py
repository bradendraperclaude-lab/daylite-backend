"""Extraction logic: trafilatura primary, readability fallback, SPA detection."""

from __future__ import annotations

from friendly_fetch import extractor


def test_static_article_yields_clean_markdown(article_html):
    md, title, canonical, method = extractor.extract(
        article_html, "https://example.com/blog/friendlier-internet"
    )

    assert method == "trafilatura"
    assert title == "Tending a Friendlier Internet"
    assert canonical == "https://example.com/blog/friendlier-internet"
    assert md is not None
    # Heading and real body content survive; nav/footer chrome does not dominate.
    assert md.startswith("# Tending a Friendlier Internet")
    assert "quiet social contract" in md
    assert extractor.word_count(md) > 50


def test_spa_shell_is_thin_and_detected(spa_html):
    md, _title, _canonical, _method = extractor.extract(spa_html, "https://spa.example.com/app")

    # Whatever comes out is below the thin threshold...
    assert extractor.word_count(md) < 50
    # ...and the SPA heuristic recognises the shell so a JS fallback is warranted.
    assert extractor.looks_like_spa_shell(spa_html) is True


def test_static_article_is_not_mistaken_for_spa(article_html):
    assert extractor.looks_like_spa_shell(article_html) is False


def test_readability_fallback_engages_when_trafilatura_returns_nothing(article_html, monkeypatch):
    # Simulate trafilatura choking on the input.
    monkeypatch.setattr(extractor, "_try_trafilatura", lambda html, url: None)

    md, title, _canonical, method = extractor.extract(article_html, "https://example.com/x")

    assert method == "readability"
    assert md is not None
    assert title == "Tending a Friendlier Internet"
    assert "open web works" in md


def test_returns_none_when_no_content(monkeypatch):
    monkeypatch.setattr(extractor, "_try_trafilatura", lambda html, url: None)
    monkeypatch.setattr(extractor, "_try_readability", lambda html: None)

    md, _title, _canonical, method = extractor.extract("<html><body></body></html>", "https://x")

    assert md is None
    assert method is None


def test_normalize_markdown_strips_empty_links():
    cleaned = extractor._normalize_markdown("Hello [](http://x)  \n\n\n\nWorld")
    assert "[]" not in cleaned
    assert "\n\n\n" not in cleaned
    assert cleaned == "Hello\n\nWorld"


def test_extract_links_resolves_and_filters(article_html):
    links = extractor.extract_links(article_html, "https://example.com/blog/friendlier-internet")
    assert "https://example.com/about" in links
    assert "https://example.com/privacy" in links
    # mailto/js/anchors filtered; all results absolute http(s).
    assert all(link.startswith("http") for link in links)
