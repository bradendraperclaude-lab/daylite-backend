"""Thin command-line wrapper.

    friendly-fetch scrape <url> [--no-js] [--out file.md] [--json]
    friendly-fetch crawl  <url> [--max-pages N] [--max-depth N] [--out dir/] [--json]

Human output prints markdown; --json dumps the dataclass (provenance included)
for piping into other tools.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from .crawler import crawl
from .fetcher import scrape
from .models import CrawlResult, FetchResult


def _slugify(url: str) -> str:
    keep = [c if c.isalnum() else "_" for c in url]
    slug = "".join(keep).strip("_")
    return (slug[:80] or "page")


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _run_scrape(args: argparse.Namespace) -> int:
    result: FetchResult = asyncio.run(scrape(args.url, allow_js_fallback=not args.no_js))

    if args.json:
        payload = json.dumps(result.to_dict(), indent=2, ensure_ascii=False)
        if args.out:
            _write(args.out, payload)
        else:
            print(payload)
        return 0 if result.status == "ok" else 1

    body = result.markdown or ""
    if args.out:
        _write(args.out, body)
        print(f"[{result.status}] wrote {result.word_count or 0} words to {args.out}", file=sys.stderr)
    else:
        if result.status != "ok":
            print(f"[{result.status}] {result.error or ''}".rstrip(), file=sys.stderr)
        print(body)
    return 0 if result.status == "ok" else 1


def _run_crawl(args: argparse.Namespace) -> int:
    result: CrawlResult = asyncio.run(
        crawl(
            args.url,
            max_pages=args.max_pages,
            max_depth=args.max_depth,
            same_origin=not args.cross_origin,
            allow_js_fallback=not args.no_js,
        )
    )

    if args.json:
        payload = json.dumps(result.to_dict(), indent=2, ensure_ascii=False)
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            _write(os.path.join(args.out, "crawl.json"), payload)
        else:
            print(payload)
        return 0

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        written = 0
        for page in result.pages:
            if page.status == "ok" and page.markdown:
                _write(os.path.join(args.out, _slugify(page.url) + ".md"), page.markdown)
                written += 1
        print(
            f"crawled {result.pages_fetched} pages "
            f"({result.pages_skipped} skipped); wrote {written} markdown files to {args.out}",
            file=sys.stderr,
        )
    else:
        for page in result.pages:
            print(f"## {page.status}: {page.url}")
            if page.markdown:
                print(page.markdown)
            print()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="friendly-fetch", description="A polite web content fetcher.")
    sub = parser.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("scrape", help="fetch a single page")
    sp.add_argument("url")
    sp.add_argument("--no-js", action="store_true", help="disable the Playwright JS fallback")
    sp.add_argument("--out", help="write output to this file instead of stdout")
    sp.add_argument("--json", action="store_true", help="emit JSON with full provenance")
    sp.set_defaults(func=_run_scrape)

    cp = sub.add_parser("crawl", help="crawl a site breadth-first")
    cp.add_argument("url")
    cp.add_argument("--max-pages", type=int, default=50)
    cp.add_argument("--max-depth", type=int, default=2)
    cp.add_argument("--cross-origin", action="store_true", help="follow links off the root origin")
    cp.add_argument("--no-js", action="store_true", help="disable the Playwright JS fallback")
    cp.add_argument("--out", help="write markdown files (or crawl.json) into this directory")
    cp.add_argument("--json", action="store_true", help="emit JSON with full provenance")
    cp.set_defaults(func=_run_crawl)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
