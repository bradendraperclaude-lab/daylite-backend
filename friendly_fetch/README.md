# friendly_fetch

A lightweight, self-hosted web content fetcher for **cooperative ("friendly")
sites** — documentation, blogs, and public articles that don't actively defend
against automated access. It produces **clean markdown with provenance metadata
attached**, so downstream pipelines get audit-ready content rather than raw HTML.

## Design stance: be a good citizen of the web

`friendly_fetch` identifies itself honestly, respects `robots.txt`, rate-limits
politely, and degrades gracefully when it isn't welcome. It is explicitly **not**
an anti-bot / proxy-rotation / hostile-scraping system. When a site says "no"
(HTTP 403 or an anti-bot challenge page), we record the refusal and move on — we
do not fight. That is the design line that keeps this tool out of the arms race.

**Non-goals:** proxy rotation, fingerprint randomization, CAPTCHA solving, or
scraping sites that block us.

## Install

```bash
pip install -e .            # core static path, no browser required
pip install -e ".[js]"      # add the optional Playwright JS fallback
python -m playwright install chromium   # only if you installed the [js] extra
```

The core static path works with **zero browser install**. Playwright is detected
at runtime; if absent, the JS fallback is skipped with a note rather than an error.

## Library usage

```python
import asyncio
from friendly_fetch import scrape, scrape_sync, crawl

# async single page
result = asyncio.run(scrape("https://example.com/blog/post"))
print(result.status, result.extraction_method, result.word_count)
print(result.markdown)

# sync convenience wrapper
result = scrape_sync("https://example.com/blog/post")

# polite breadth-first crawl
crawl_result = asyncio.run(crawl("https://example.com/", max_pages=20, max_depth=2))
```

Every `FetchResult` carries provenance: final URL, requested URL, status,
`fetched_at` timestamp, HTTP status, content type, extraction method, word
count, and canonical URL.

## CLI

```bash
friendly-fetch scrape <url> [--no-js] [--out file.md] [--json]
friendly-fetch crawl  <url> [--max-pages N] [--max-depth N] [--out dir/] [--json]
```

- Default human output prints the markdown.
- `--json` emits the `FetchResult` / `CrawlResult` with full provenance — the
  machine path for piping into other tools.

## Politeness guarantees

- **robots.txt** is fetched, cached per-origin (1h TTL), and honored on *every*
  request. Disallowed URLs are never fetched. `Crawl-delay` is respected when
  present (integer values, per the stdlib parser).
- **Rate limiting:** one request at a time per origin, default 1 request / 2s.
  Parallelism only ever happens across distinct origins.
- **Backoff:** on 429/503, exponential backoff (max 3 retries) then `blocked`.
  On 403 / challenge page: `blocked` immediately, no retry, no escalation.

## Architecture

| Module | Responsibility |
|--------|----------------|
| `fetcher.py` | `scrape()` — the single-page polite fetch pipeline |
| `extractor.py` | HTML → (markdown, title, canonical, method); SPA/link heuristics |
| `crawler.py` | `crawl()` — BFS frontier, dedup, depth/page caps |
| `politeness.py` | robots cache, rate limiting, honest UA, backoff, config |
| `models.py` | `FetchResult` / `CrawlResult` dataclasses (provenance) |
| `js_fallback.py` | optional Playwright path, lazily imported |
| `cli.py` | thin command-line wrapper |

## Tests

```bash
pip install -e ".[test]"
pytest
```

All tests run **without network access** (via `httpx.MockTransport` and saved
HTML fixtures). The politeness and extraction logic — where the "good citizen"
guarantees live — are the most heavily covered.
