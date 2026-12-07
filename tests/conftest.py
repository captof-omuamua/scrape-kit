"""Shared fixtures. Everything runs offline against saved HTML."""
from __future__ import annotations

from pathlib import Path

import pytest

from scrapekit.config import load_config
from scrapekit.engine import Runner
from scrapekit.fetch import FetchError, PoliteFetcher
from scrapekit.store import Store

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).parent / "fixtures"

BOOKS_P1 = "https://books.toscrape.com/index.html"
BOOKS_P2 = "https://books.toscrape.com/catalogue/page-2.html"
BOOKS_D1 = "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class FixtureFetcher(PoliteFetcher):
    """Serves saved HTML; anything else is a (non-retryable) fetch error."""

    def __init__(self, cfg, pages: dict[str, str]):
        cfg = cfg.model_copy(update={"delay": 0.0, "jitter": 0.0})
        super().__init__(cfg, sleep=lambda s: None)
        self.pages = pages

    def allowed(self, url):  # robots covered by its own tests
        return True

    def _fetch(self, url):
        if url not in self.pages:
            raise FetchError(f"HTTP 404 for {url}")
        return self.pages[url]


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


@pytest.fixture
def books_cfg():
    cfg = load_config(ROOT / "configs" / "books.yaml")
    cfg.detail = None          # list-page tests; detail pages have their own test
    cfg.listing.max_pages = 2
    return cfg


@pytest.fixture
def books_pages():
    return {BOOKS_P1: read("books_page1.html"), BOOKS_P2: read("books_page2.html")}


@pytest.fixture
def books_run(store, books_cfg, books_pages):
    run_id = Runner(books_cfg, store, FixtureFetcher(books_cfg, books_pages)).run()
    return run_id
