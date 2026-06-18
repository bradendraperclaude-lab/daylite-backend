"""Shared test helpers. No test touches the live network — everything runs
through httpx.MockTransport.
"""

from __future__ import annotations

import pathlib

import httpx
import pytest

from friendly_fetch.politeness import FetchConfig, PolitenessManager

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def article_html() -> str:
    return load_fixture("static_article.html")


@pytest.fixture
def spa_html() -> str:
    return load_fixture("spa_shell.html")


@pytest.fixture
async def make_pm():
    """Factory: (handler, **config_kwargs) -> (config, PolitenessManager).

    The manager is wired to a MockTransport-backed httpx client. Created clients
    are closed on teardown.
    """
    clients: list[httpx.AsyncClient] = []

    def _factory(handler, **cfg_kwargs):
        config = FetchConfig(**cfg_kwargs)
        client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            headers=config.headers(),
            follow_redirects=True,
            timeout=config.timeout,
        )
        clients.append(client)
        pm = PolitenessManager(config, client=client)
        return config, pm

    yield _factory

    for client in clients:
        await client.aclose()
