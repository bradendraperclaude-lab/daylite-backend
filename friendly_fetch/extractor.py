"""HTML -> (markdown, title, canonical_url, method).

Two-tier strategy: trafilatura first (best-in-class main-content extraction),
readability-lxml + markdownify as a fallback. Title and canonical URL are
parsed independently so we keep them regardless of which body extractor wins.
"""

from __future__ import annotations

import re

from lxml import html as lxml_html


def _parse_title_and_canonical(html: str, base_url: str) -> tuple[str | None, str | None]:
    """Lightweight, failure-tolerant parse of <title> and <link rel=canonical>."""
    title: str | None = None
    canonical: str | None = None
    try:
        doc = lxml_html.fromstring(html)
    except Exception:
        return None, None

    title_nodes = doc.xpath("//title/text()")
    if title_nodes:
        title = title_nodes[0].strip() or None

    canon_nodes = doc.xpath("//link[@rel='canonical']/@href")
    if canon_nodes:
        href = canon_nodes[0].strip()
        if href:
            # Resolve relative canonical hrefs against the page URL.
            try:
                from urllib.parse import urljoin

                canonical = urljoin(base_url, href)
            except Exception:
                canonical = href

    return title, canonical


def _normalize_markdown(md: str | None) -> str | None:
    """Collapse excess blank lines and drop empty link artifacts like [](url)."""
    if not md:
        return None
    # Remove empty-text markdown links: [](...) and [ ](...).
    md = re.sub(r"\[\s*\]\([^)]*\)", "", md)
    # Trim trailing whitespace on each line.
    md = "\n".join(line.rstrip() for line in md.splitlines())
    # Collapse 3+ consecutive newlines into a blank-line separator.
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return md or None


def _try_trafilatura(html: str, url: str) -> str | None:
    try:
        import trafilatura
    except Exception:
        return None
    try:
        result = trafilatura.extract(
            html,
            url=url,
            output_format="markdown",
            include_links=True,
            include_tables=True,
        )
    except Exception:
        return None
    if result and result.strip():
        return result
    return None


def _try_readability(html: str) -> str | None:
    try:
        from readability import Document
        from markdownify import markdownify
    except Exception:
        return None
    try:
        doc = Document(html)
        article_html = doc.summary(html_partial=True)
    except Exception:
        return None
    if not article_html or not article_html.strip():
        return None
    try:
        md = markdownify(article_html, heading_style="ATX")
    except Exception:
        return None
    if md and md.strip():
        return md
    return None


def extract(html: str, url: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Return (markdown, title, canonical_url, method).

    method is "trafilatura", "readability", or None when nothing usable came out.
    """
    title, canonical = _parse_title_and_canonical(html, url)

    raw = _try_trafilatura(html, url)
    if raw is not None:
        return _normalize_markdown(raw), title, canonical, "trafilatura"

    raw = _try_readability(html)
    if raw is not None:
        return _normalize_markdown(raw), title, canonical, "readability"

    return None, title, canonical, None


def extract_links(html: str, base_url: str) -> list[str]:
    """Return absolute http(s) links found in anchor hrefs, de-duplicated.

    Parsed from the HTML (not the markdown) so we see every anchor, and run
    before markdown conversion as the crawler expects.
    """
    from urllib.parse import urljoin, urlparse

    try:
        doc = lxml_html.fromstring(html)
    except Exception:
        return []

    seen: list[str] = []
    seen_set: set[str] = set()
    for href in doc.xpath("//a/@href"):
        href = href.strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        absolute = urljoin(base_url, href)
        if urlparse(absolute).scheme not in ("http", "https"):
            continue
        if absolute not in seen_set:
            seen_set.add(absolute)
            seen.append(absolute)
    return seen


def word_count(markdown: str | None) -> int:
    if not markdown:
        return 0
    return len(markdown.split())


def looks_like_spa_shell(html: str, thin_word_threshold: int = 50) -> bool:
    """Heuristic: near-empty <body> text but a large <script> payload.

    A classic SPA shell ships almost no server-rendered text and a big JS
    bundle that paints the page client-side. We only use this to decide whether
    a JS fallback is worth attempting.
    """
    if not html:
        return False
    try:
        doc = lxml_html.fromstring(html)
    except Exception:
        return False

    # Measure the JS payload before stripping anything.
    scripts = doc.xpath("//script")
    script_chars = sum(len(s.text_content() or "") for s in scripts)
    # Also count external script references — many SPAs load bundles via src.
    script_srcs = doc.xpath("//script/@src")

    # Visible body text must exclude script/style/noscript, or an inlined bundle
    # would masquerade as page content and defeat the "thin body" test.
    for node in doc.xpath("//script | //style | //noscript"):
        parent = node.getparent()
        if parent is not None:
            parent.remove(node)

    body_nodes = doc.xpath("//body")
    body_text = body_nodes[0].text_content() if body_nodes else doc.text_content()
    body_words = len(body_text.split())

    thin_body = body_words < thin_word_threshold
    heavy_js = script_chars > 1000 or len(script_srcs) >= 1
    return thin_body and heavy_js
