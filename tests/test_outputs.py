"""Change detection, exports, report, CLI, and the Playwright scroll path."""
from __future__ import annotations

import csv
import http.server
import json
import shutil
import threading
from functools import partial
from pathlib import Path

import pytest
from openpyxl import load_workbook

from conftest import BOOKS_P1, BOOKS_P2, FIX, ROOT, FixtureFetcher, read
from scrapekit.cli import main
from scrapekit.config import SpiderConfig, load_config
from scrapekit.diff import diff_items, diff_latest, diff_runs, format_text
from scrapekit.engine import Runner
from scrapekit.export import export_run
from scrapekit.fetch import BrowserFetcher
from scrapekit.report import render_report
from scrapekit.simulate import perturb_run
from scrapekit.store import Store


# ---------- change detection (second run = perturbed stored data) ----------
def test_diff_on_perturbed_run(store, books_cfg, books_run):
    base = store.items(books_run)
    run2 = perturb_run(store, books_cfg.name, books_run, seed=3, price_change_frac=0.2, remove_frac=0.1, add=3)
    d = diff_runs(store, books_run, run2)
    s = d.summary()
    assert s["new"] == 3
    assert 1 <= s["removed"] <= 12
    assert s["price_changes"] >= 1
    for c in d.price_changes:                       # every reported change really changed, and old matches run 1
        assert c["old"] == base[c["key"]]["data"]["price"] != c["new"]
        assert c["delta"] == pytest.approx(c["new"] - c["old"], abs=0.01)
    # shared items = old - removed; each is exactly one of: price-changed or unchanged
    assert s["price_changes"] + s["unchanged"] == len(base) - s["removed"]
    assert all(r["key"] in base for r in d.removed)
    assert "price changes" in format_text(d, "£")


def test_identical_runs_have_empty_diff():
    items = {"a": {"label": "A", "data": {"price": 1.0, "title": "A"}}}
    d = diff_items(items, items)
    assert d.summary() == {"new": 0, "removed": 0, "price_changes": 0, "field_changes": 0, "unchanged": 1}


def test_field_change_detected():
    old = {"a": {"label": "A", "data": {"price": 1.0, "in_stock": True}}}
    new = {"a": {"label": "A", "data": {"price": 1.0, "in_stock": False}}}
    d = diff_items(old, new)
    assert d.field_changes[0]["field"] == "in_stock" and not d.price_changes


def test_diff_latest_needs_two_runs(store, books_cfg, books_run):
    assert diff_latest(store, books_cfg.name) is None
    perturb_run(store, books_cfg.name)
    assert diff_latest(store, books_cfg.name) is not None


# ---------- exports ----------
def test_exports(store, books_cfg, books_run, tmp_path):
    paths = export_run(store, books_cfg, books_run, "all", tmp_path)
    assert {p.suffix for p in paths} == {".csv", ".xlsx", ".json"}
    rows = list(csv.DictReader(open(tmp_path / "books.csv", encoding="utf-8-sig")))
    assert len(rows) == 40 and rows[0]["title"] == "A Light in the Attic" and rows[0]["price"] == "51.77"
    js = json.loads((tmp_path / "books.json").read_text(encoding="utf-8"))
    assert js["count"] == 40 and js["spider"] == "books" and js["items"][0]["rating"] == 3

    wb = load_workbook(tmp_path / "books.xlsx")
    ws = wb["Data"]
    assert ws.max_row == 41
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref.startswith("A1:") and ws.auto_filter.ref.endswith("41")
    head = ws["A1"]
    assert head.font.bold and head.fill.fgColor.rgb.endswith("0B1634")
    price_col = [c.value for c in ws[1]].index("Price") + 1
    assert ws.cell(2, price_col).value == 51.77 and "#,##0.00" in ws.cell(2, price_col).number_format
    assert "Run info" in wb.sheetnames


# ---------- report ----------
def test_report_contents(store, books_cfg, books_run):
    html = render_report(store, books_cfg, books_run)
    assert "First run for this spider" in html and "100.0%" in html and "#0B1634" in html and "Inter" in html
    r2 = perturb_run(store, books_cfg.name, books_run, price_change_frac=0.3)
    html2 = render_report(store, books_cfg, r2)
    assert "Simulated run" in html2 and "Price changes" in html2 and "<table" in html2


def test_report_escapes_html(store, books_cfg):
    pages = {BOOKS_P1: read("books_dirty.html").replace("Zero Price Book", "<script>alert(1)</script>")}
    run_id = Runner(books_cfg, store, FixtureFetcher(books_cfg, pages)).run()
    html = render_report(store, books_cfg, run_id)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


# ---------- CLI (offline: DB seeded from fixtures) ----------
def test_cli_diff_export_report(tmp_path, capsys):
    shutil.copytree(ROOT / "configs", tmp_path / "configs")
    cfg = load_config(tmp_path / "configs" / "books.yaml")
    cfg.detail, cfg.listing.max_pages = None, 2
    store = Store(tmp_path / "data" / "scrape.db")
    pages = {BOOKS_P1: read("books_page1.html"), BOOKS_P2: read("books_page2.html")}
    Runner(cfg, store, FixtureFetcher(cfg, pages)).run()
    store.close()

    assert main(["--root", str(tmp_path), "simulate", "books"]) == 0
    assert main(["--root", str(tmp_path), "diff", "books"]) == 0
    assert "price changes" in capsys.readouterr().out
    assert main(["--root", str(tmp_path), "export", "--format", "xlsx"]) == 0
    assert (tmp_path / "exports" / "books.xlsx").exists()
    assert not (tmp_path / "exports" / "books.csv").exists()
    assert (tmp_path / "reports" / "books-simulated.html").exists()


# ---------- Playwright: infinite scroll, against a local page ----------
SCROLL_PAGE = """<!doctype html><html><body style="margin:0"><div id="l"></div><script>
let n=0; function more(){ for(let i=0;i<10 && n<35;i++){ n++; const d=document.createElement('div'); d.className='quote';
 d.style.height='400px'; d.innerHTML='<span class="text">Quote '+n+'</span><small class="author">Author '+n+'</small>'; l.appendChild(d);} }
more(); let busy=false;
addEventListener('scroll',()=>{ if(!busy && n<35 && innerHeight+scrollY>=document.body.scrollHeight-50){ busy=true; setTimeout(()=>{more();busy=false},150);} });
</script></body></html>"""


@pytest.mark.browser
def test_browser_infinite_scroll(tmp_path):
    (tmp_path / "index.html").write_text(SCROLL_PAGE, encoding="utf-8")
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = SpiderConfig.model_validate({
            "name": "scroll-test", "start_url": f"http://127.0.0.1:{srv.server_port}/index.html", "mode": "js",
            "model": "quote", "key": ["text", "author"], "label": "text", "delay": 0, "jitter": 0, "respect_robots": False,
            "listing": {"item": "div.quote", "scroll": True,
                        "fields": {"text": {"selector": "span.text"}, "author": {"selector": "small.author"}}}})
        st = Store(":memory:")
        try:
            fetcher = BrowserFetcher(cfg)
            try:
                run_id = Runner(cfg, st, fetcher).run()
            except Exception as e:  # browser not installed in this environment
                if "Executable doesn't exist" in str(e):
                    pytest.skip("Playwright Chromium not installed")
                raise
            finally:
                fetcher.close()
            assert st.get_run(run_id)["stats"]["valid"] == 35      # 10 initial + 25 loaded by scrolling
        finally:
            st.close()
    finally:
        srv.shutdown()
