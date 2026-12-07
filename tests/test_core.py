"""Extraction, validation, resume, retries, robots, rate limiting."""
from __future__ import annotations

import httpx
import pytest

from conftest import BOOKS_D1, BOOKS_P1, BOOKS_P2, FixtureFetcher, read
from scrapekit.config import load_config
from scrapekit.engine import Runner
from scrapekit.extract import extract_fields, next_page_url, parse_html
from scrapekit.fetch import FetchError, HttpFetcher, RobotsBlocked, PoliteFetcher

from conftest import ROOT


# ---------- extraction ----------
def test_list_extraction(books_cfg):
    tree = parse_html(read("books_page1.html"))
    nodes = tree.css(books_cfg.listing.item)
    assert len(nodes) == 20
    rec = extract_fields(nodes[0], books_cfg.listing.fields, BOOKS_P1)
    assert rec["title"] == "A Light in the Attic"
    assert rec["price"] == 51.77
    assert rec["rating"] == 3
    assert rec["in_stock"] is True
    assert rec["url"] == BOOKS_D1
    assert next_page_url(tree, books_cfg.listing.next, BOOKS_P1) == BOOKS_P2


def test_detail_extraction():
    cfg = load_config(ROOT / "configs" / "books.yaml")
    rec = extract_fields(parse_html(read("books_detail1.html")).root, cfg.detail.fields, BOOKS_D1)
    assert rec["upc"] == "a897fe39b1053632"
    assert rec["category"] == "Poetry"
    assert rec["stock_count"] == 22
    assert rec["description"].startswith("It's hard to imagine")


def test_quotes_extraction():
    cfg = load_config(ROOT / "configs" / "quotes.yaml")
    node = parse_html(read("quotes_page1.html")).css(cfg.listing.item)[0]
    rec = extract_fields(node, cfg.listing.fields, "https://quotes.toscrape.com/")
    assert rec["author"] == "Albert Einstein"
    assert rec["tags"] == ["change", "deep-thoughts", "thinking", "world"]
    assert not rec["text"].startswith("“")  # curly quotes stripped


# ---------- pipeline + validation ----------
def test_books_pipeline(store, books_run):
    st = store.get_run(books_run)["stats"]
    assert st["valid"] == 40 and st["pass_rate"] == 1.0
    assert st["pages_fetched"] == 2 and st["pages_failed"] == 0
    assert len(store.items(books_run)) == 40


def test_quality_report_flags_every_defect(store, books_cfg):
    pages = {BOOKS_P1: read("books_dirty.html")}
    run_id = Runner(books_cfg, store, FixtureFetcher(books_cfg, pages)).run()
    st = store.get_run(run_id)["stats"]
    assert st["raw_records"] == 7 and st["duplicates"] == 1 and st["unique_records"] == 6
    assert st["valid"] == 1 and st["invalid"] == 5 and st["pass_rate"] == pytest.approx(1 / 6, abs=1e-3)
    by = {(i["kind"], i["field"]) for i in store.issues(run_id)}
    assert ("duplicate", "") in by
    assert ("bad_price", "price") in by                 # "N/A" and "0.00"
    assert ("missing_field", "title") in by
    assert ("missing_field", "rating") in by
    assert ("missing_field", "price") in by
    assert st["issue_counts"]["bad_price"] == 2
    assert st["missing_by_field"]["title"] == 1


def test_detail_pages_merge_and_missing_detail_does_not_kill_run(store, books_cfg, books_pages):
    cfg = load_config(ROOT / "configs" / "books.yaml")
    cfg.listing.max_pages = 1
    pages = {BOOKS_P1: books_pages[BOOKS_P1], BOOKS_D1: read("books_detail1.html")}
    run_id = Runner(cfg, store, FixtureFetcher(cfg, pages)).run()
    st = store.get_run(run_id)["stats"]
    assert st["pages_failed"] == 19 and st["valid"] == 20      # 19 detail 404s recorded, run completes
    first = next(iter(store.items(run_id).values()))["data"]
    assert first["upc"] == "a897fe39b1053632" and first["category"] == "Poetry"


# ---------- resume ----------
def test_resume_continues_without_refetching(store, books_cfg, books_pages):
    f1 = FixtureFetcher(books_cfg, books_pages)
    rid = Runner(books_cfg, store, f1).run(stop_after=1)
    assert store.get_run(rid)["status"] == "interrupted" and f1.requests == 1
    assert store.db.execute("SELECT COUNT(*) FROM raw WHERE run_id=?", (rid,)).fetchone()[0] == 20

    f2 = FixtureFetcher(books_cfg, books_pages)
    rid2 = Runner(books_cfg, store, f2).run(resume=True)
    assert rid2 == rid and f2.requests == 1                     # only the second page was fetched
    run = store.get_run(rid)
    assert run["status"] == "complete" and run["stats"]["valid"] == 40


def test_without_resume_flag_starts_a_new_run(store, books_cfg, books_pages):
    a = Runner(books_cfg, store, FixtureFetcher(books_cfg, books_pages)).run(stop_after=1)
    b = Runner(books_cfg, store, FixtureFetcher(books_cfg, books_pages)).run()
    assert a != b


# ---------- retries, robots, rate limit ----------
def _http_fetcher(handler, **cfg_over):
    cfg = load_config(ROOT / "configs" / "books.yaml").model_copy(update={"jitter": 0.0, "respect_robots": False, **cfg_over})
    sleeps: list[float] = []
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return HttpFetcher(cfg, client=client, sleep=sleeps.append), sleeps


def test_retries_with_exponential_backoff():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, text="<html>ok</html>")

    f, sleeps = _http_fetcher(handler, delay=0.0, backoff=1.0)
    assert f.get("https://x.test/a") == "<html>ok</html>"
    assert len(calls) == 3 and f.retries == 2
    backoffs = [s for s in sleeps if s >= 0.9]
    assert 1.0 <= backoffs[0] < 1.3 and 2.0 <= backoffs[1] < 2.3   # 1s then 2s (+ small jitter)


def test_gives_up_after_max_retries_and_honours_retry_after():
    def handler(req):
        return httpx.Response(429, headers={"Retry-After": "3"})

    f, sleeps = _http_fetcher(handler, delay=0.0, retries=2)
    with pytest.raises(FetchError, match="gave up"):
        f.get("https://x.test/a")
    assert f.requests == 3 and any(3.0 <= s < 3.4 for s in sleeps)


def test_404_is_not_retried():
    f, _ = _http_fetcher(lambda r: httpx.Response(404))
    with pytest.raises(FetchError):
        f.get("https://x.test/missing")
    assert f.requests == 1


def test_robots_disallow_blocks_and_engine_records_it(store, books_cfg, monkeypatch):
    robots = "User-agent: *\nDisallow: /catalogue/\n"
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, text=robots, request=httpx.Request("GET", url)))
    cfg = books_cfg.model_copy(update={"delay": 0.0, "jitter": 0.0})

    class F(PoliteFetcher):
        def _fetch(self, url):
            return read("books_page1.html")

    f = F(cfg, sleep=lambda s: None)
    assert f.allowed(BOOKS_P1) and not f.allowed(BOOKS_P2)
    with pytest.raises(RobotsBlocked):
        f.get(BOOKS_P2)
    run_id = Runner(cfg, store, f).run()
    st = store.get_run(run_id)["stats"]
    assert st["pages_fetched"] == 1 and st["pages_blocked"] == 1     # page 2 was never requested
    assert store.get_run(run_id)["status"] == "complete"


def test_robots_missing_means_allowed_and_5xx_means_blocked(monkeypatch):
    cfg = load_config(ROOT / "configs" / "books.yaml")
    for status, expect in ((404, True), (503, False)):
        monkeypatch.setattr(httpx, "get", lambda url, s=status, **kw: httpx.Response(s, request=httpx.Request("GET", url)))
        assert PoliteFetcher(cfg).allowed("https://a.test/x") is expect


def test_rate_limit_spaces_requests():
    t = [0.0]
    sleeps: list[float] = []
    cfg = load_config(ROOT / "configs" / "books.yaml").model_copy(update={"delay": 0.5, "jitter": 0.0, "respect_robots": False})

    def sleep(s):
        sleeps.append(s)
        t[0] += s

    class F(PoliteFetcher):
        def _fetch(self, url):
            return "x"

    f = F(cfg, sleep=sleep, clock=lambda: t[0])
    for _ in range(3):
        f.get("https://a.test/p")
    assert sleeps == pytest.approx([0.5, 0.5])        # first request immediate, then spaced by `delay`
