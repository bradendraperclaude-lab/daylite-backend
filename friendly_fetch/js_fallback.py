"""Optional Playwright-backed JS rendering path.

Kept fully isolated so the package imports cleanly with Playwright uninstalled.
All Playwright imports happen *inside* functions. This path runs only after the
caller has already cleared robots.txt and the rate-limit gate — it never
bypasses politeness.
"""

from __future__ import annotations

from . import extractor


def playwright_available() -> bool:
    """True if Playwright is importable. Cheap, side-effect-free probe."""
    try:
        import playwright  # noqa: F401
        from playwright.async_api import async_playwright  # noqa: F401
    except Exception:
        return False
    return True


async def render_and_extract(
    url: str,
    *,
    user_agent: str,
    timeout: float = 20.0,
    browser=None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """Render `url` with headless Chromium and run the standard extractor.

    Returns (markdown, title, canonical_url, method, rendered_html). On any
    failure returns all-None so the caller can fall back to "empty".

    If a `browser` instance is supplied it is reused (resource discipline within
    a crawl) and left open; otherwise a browser is launched and closed here.
    """
    from playwright.async_api import async_playwright

    timeout_ms = int(timeout * 1000)
    own_browser = browser is None
    playwright_ctx = None

    try:
        if own_browser:
            playwright_ctx = await async_playwright().start()
            browser = await playwright_ctx.chromium.launch(headless=True)

        context = await browser.new_context(user_agent=user_agent)
        try:
            page = await context.new_page()
            await page.goto(url, wait_until="networkidle", timeout=timeout_ms)
            rendered_html = await page.content()
        finally:
            await context.close()
    except Exception:
        return None, None, None, None, None
    finally:
        if own_browser and browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if playwright_ctx is not None:
            try:
                await playwright_ctx.stop()
            except Exception:
                pass

    markdown, title, canonical, _method = extractor.extract(rendered_html, url)
    if markdown is None:
        return None, title, canonical, None, rendered_html
    return markdown, title, canonical, "playwright", rendered_html
