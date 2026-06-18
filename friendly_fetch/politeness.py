"""Politeness layer: robots.txt, rate limiting, honest identification, backoff.

This is the heart of the "friendly" design. The contract:

* We identify ourselves honestly (no browser spoofing).
* We fetch and cache robots.txt per-origin and honor it on *every* request.
* We rate-limit politely, one request at a time per origin.
* When a site says "no" (403 / challenge), we accept it and move on. We do
  not fight. That refusal to escalate is the design line that keeps this tool
  out of the anti-bot arms race.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx


# Default honest user agent. <owner> is a placeholder a deployer should fill in.
DEFAULT_USER_AGENT = (
    "friendly_fetch/0.1 "
    "(+https://github.com/owner/friendly_fetch; respectful AI content fetcher)"
)

# Markers that betray an anti-bot interstitial / challenge page. If we see one
# of these on an otherwise-200 response we treat the site as "not welcome" and
# back off rather than trying to defeat it.
CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "cf-challenge",
    "_cf_chl_opt",
    "challenge-platform",
    "just a moment...",
    "checking your browser before",
    "attention required! | cloudflare",
    "ddos protection by",
    "please enable javascript and cookies to continue",
)


@dataclass
class FetchConfig:
    """Tunable knobs for fetching politely. Sensible defaults; all overridable."""

    user_agent: str = DEFAULT_USER_AGENT
    # Minimum seconds between requests to the same origin (unless robots asks
    # for more via Crawl-delay).
    default_delay: float = 2.0
    # HTTP request timeout in seconds.
    timeout: float = 20.0
    # How long a cached robots.txt stays fresh, in seconds.
    robots_ttl: float = 3600.0
    # Retry policy for soft "slow down" signals (429 / 503).
    max_retries: int = 3
    backoff_base: float = 2.0
    # Below this many words an extraction is considered "thin" / SPA-suspicious.
    thin_word_threshold: int = 50

    def headers(self) -> dict[str, str]:
        return {"User-Agent": self.user_agent}


# ── URL helpers ───────────────────────────────────────────────────────────


def normalize_url(url: str) -> str:
    """Strip fragments and ensure a scheme. Used for dedup and fetching."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    url, _frag = urldefrag(url)
    parsed = urlparse(url)
    # Lower-case scheme and host; leave path/query untouched.
    netloc = parsed.netloc.lower()
    return urlunparse(parsed._replace(scheme=parsed.scheme.lower(), netloc=netloc))


def origin_of(url: str) -> str:
    """scheme://host:port — the unit at which we cache robots & rate-limit."""
    parsed = urlparse(url if "://" in url else "https://" + url)
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    return f"{scheme}://{netloc}"


def same_origin(a: str, b: str) -> bool:
    return origin_of(a) == origin_of(b)


# ── robots cache entry ─────────────────────────────────────────────────────


@dataclass
class _RobotsEntry:
    parser: RobotFileParser
    fetched_at: float  # time.monotonic() stamp
    crawl_delay: float | None = None


class PolitenessManager:
    """Owns per-origin robots caches, rate-limit gates and serial locks.

    A single instance should be shared across a crawl so its per-origin state
    (last-request timestamps, robots cache, locks, blocklist) is coherent.
    """

    def __init__(self, config: FetchConfig | None = None, client: httpx.AsyncClient | None = None):
        self.config = config or FetchConfig()
        self._client = client
        self._owns_client = client is None
        self._robots: dict[str, _RobotsEntry] = {}
        self._last_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}
        self._blocked: set[str] = set()

    # -- client lifecycle ---------------------------------------------------

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers=self.config.headers(),
                follow_redirects=True,
                timeout=self.config.timeout,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    # -- robots -------------------------------------------------------------

    async def _get_robots(self, origin: str) -> _RobotsEntry:
        now = time.monotonic()
        entry = self._robots.get(origin)
        if entry is not None and (now - entry.fetched_at) < self.config.robots_ttl:
            return entry

        lock = self._robots_locks.setdefault(origin, asyncio.Lock())
        async with lock:
            # Re-check after acquiring the lock — another task may have filled it.
            entry = self._robots.get(origin)
            now = time.monotonic()
            if entry is not None and (now - entry.fetched_at) < self.config.robots_ttl:
                return entry

            parser = RobotFileParser()
            crawl_delay: float | None = None
            robots_url = origin + "/robots.txt"
            try:
                resp = await self.client.get(robots_url, headers=self.config.headers())
                if resp.status_code == 200 and resp.text.strip():
                    parser.parse(resp.text.splitlines())
                    raw_delay = parser.crawl_delay(self.config.user_agent)
                    crawl_delay = float(raw_delay) if raw_delay is not None else None
                else:
                    # 404 / empty / non-200: convention is "allowed".
                    parser.allow_all = True
            except Exception:
                # Network error reaching robots.txt: default to allowed, but
                # the default rate limit still applies elsewhere.
                parser.allow_all = True

            entry = _RobotsEntry(parser=parser, fetched_at=time.monotonic(), crawl_delay=crawl_delay)
            self._robots[origin] = entry
            return entry

    async def can_fetch(self, url: str) -> bool:
        entry = await self._get_robots(origin_of(url))
        return entry.parser.can_fetch(self.config.user_agent, url)

    async def crawl_delay_for(self, url: str) -> float:
        """Effective per-origin delay: the larger of robots Crawl-delay and default."""
        entry = await self._get_robots(origin_of(url))
        if entry.crawl_delay is not None:
            return max(entry.crawl_delay, self.config.default_delay)
        return self.config.default_delay

    # -- rate limiting & concurrency ---------------------------------------

    def lock_for(self, url: str) -> asyncio.Lock:
        """Per-origin lock enforcing concurrency == 1 per origin."""
        return self._locks.setdefault(origin_of(url), asyncio.Lock())

    async def wait_for_slot(self, url: str) -> None:
        """Block until enough time has passed since the last hit to this origin."""
        origin = origin_of(url)
        delay = await self.crawl_delay_for(url)
        last = self._last_request.get(origin)
        if last is not None:
            elapsed = time.monotonic() - last
            if elapsed < delay:
                await asyncio.sleep(delay - elapsed)
        self._last_request[origin] = time.monotonic()

    # -- blocklist ("not welcome") -----------------------------------------

    def mark_blocked(self, url: str) -> None:
        self._blocked.add(origin_of(url))

    def is_blocked(self, url: str) -> bool:
        return origin_of(url) in self._blocked


def looks_like_challenge(html: str) -> bool:
    """Heuristic: does this 200-response body look like an anti-bot interstitial?"""
    if not html:
        return False
    lowered = html.lower()
    return any(marker in lowered for marker in CHALLENGE_MARKERS)
