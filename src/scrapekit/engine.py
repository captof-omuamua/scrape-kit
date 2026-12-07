"""The crawl loop. Every fetched page is committed to SQLite, so a crash or Ctrl-C
loses at most one page and `--resume` continues where it stopped."""
from __future__ import annotations

import logging
import time

from .config import SpiderConfig
from .extract import extract_fields, next_page_url, parse_html
from .fetch import FetchError, PoliteFetcher, RobotsBlocked
from .quality import build_dataset, make_key
from .store import Store

log = logging.getLogger("scrapekit")


class Runner:
    def __init__(self, cfg: SpiderConfig, store: Store, fetcher: PoliteFetcher):
        self.cfg, self.store, self.fetcher = cfg, store, fetcher

    def run(self, resume: bool = False, max_pages: int | None = None, stop_after: int | None = None) -> int:
        """Crawl until the frontier is empty. `stop_after` pauses after N fetches (used to
        test resume). Returns the run id."""
        cfg, st = self.cfg, self.store
        prev = st.resumable_run(cfg.name) if resume else None
        if prev:
            run_id = prev["id"]
            n = st.requeue(run_id)
            log.info("resuming run %d (%d pages re-queued)", run_id, n)
        else:
            run_id = st.create_run(cfg.name)
            st.enqueue(run_id, cfg.start_url, "list")
            st.db.commit()
        t0 = time.monotonic()
        r0 = self.fetcher.retries
        list_pages = fetched = 0
        list_pages = st.db.execute("SELECT COUNT(*) FROM frontier WHERE run_id=? AND kind='list' AND status='done'", (run_id,)).fetchone()[0]
        limit = min(cfg.listing.max_pages, max_pages or cfg.listing.max_pages)
        try:
            while (row := st.next_pending(run_id)) is not None:
                if stop_after is not None and fetched >= stop_after:
                    st.finish_run(run_id, "interrupted", time.monotonic() - t0, self.fetcher.retries - r0)
                    return run_id
                url, kind, ctx = row["url"], row["kind"], row["ctx"]
                if kind == "list" and list_pages >= limit:
                    st.mark(run_id, url, "skipped", "max_pages reached")
                    st.db.commit()
                    continue
                st.mark(run_id, url, "active")
                try:
                    html = self.fetcher.get(url)
                except RobotsBlocked as e:
                    st.mark(run_id, url, "blocked", str(e))
                    st.db.commit()
                    log.warning("%s", e)
                    continue
                except FetchError as e:
                    st.mark(run_id, url, "failed", str(e))
                    st.db.commit()
                    log.error("failed %s: %s", url, e)
                    continue
                fetched += 1
                if kind == "list":
                    self._parse_list(run_id, url, html)
                    list_pages += 1
                else:
                    self._parse_detail(run_id, ctx, html, url)
                st.mark(run_id, url, "done")
                st.db.commit()
                if fetched % 25 == 0:
                    log.info("run %d: %d pages fetched, %d queued", run_id, fetched,
                             st.frontier_counts(run_id).get("pending", 0))
        except KeyboardInterrupt:
            st.finish_run(run_id, "interrupted", time.monotonic() - t0, self.fetcher.retries - r0)
            raise
        return self._finalize(run_id, time.monotonic() - t0, self.fetcher.retries - r0)

    # -- parsing --------------------------------------------------------
    def _parse_list(self, run_id: int, url: str, html: str) -> None:
        cfg, st = self.cfg, self.store
        tree = parse_html(html)
        for node in tree.css(cfg.listing.item):
            rec = extract_fields(node, cfg.listing.fields, url)
            key = make_key(cfg, rec)
            st.add_raw(run_id, key, rec)
            if cfg.detail and isinstance(rec.get(cfg.detail.url_field), str):
                st.enqueue(run_id, rec[cfg.detail.url_field], "detail", key)
        nxt = next_page_url(tree, cfg.listing.next, url)
        if nxt:
            st.enqueue(run_id, nxt, "list")

    def _parse_detail(self, run_id: int, key: str, html: str, url: str) -> None:
        tree = parse_html(html)
        extra = extract_fields(tree.root, self.cfg.detail.fields, url)
        self.store.merge_raw(run_id, key, extra)

    # -- finish ---------------------------------------------------------
    def _finalize(self, run_id: int, elapsed: float, retries: int) -> int:
        cfg, st = self.cfg, self.store
        valid, issues, stats = build_dataset(cfg, st.raw_rows(run_id))
        st.save_results(run_id, valid, issues)
        counts = st.frontier_counts(run_id)
        prior = st.get_run(run_id)
        stats.update({
            "pages_fetched": counts.get("done", 0),
            "pages_failed": counts.get("failed", 0),
            "pages_blocked": counts.get("blocked", 0),
            "pages_skipped": counts.get("skipped", 0),
            "failures": [{"url": u, "status": s, "error": e} for u, s, e in st.frontier_errors(run_id)],
            "mode": cfg.mode,
            "start_url": cfg.start_url,
        })
        total = prior["elapsed"] + elapsed
        stats["duration_s"] = round(total, 1)
        stats["retries"] = prior["retries"] + retries
        st.finish_run(run_id, "complete", elapsed, retries, stats)
        log.info("run %d complete: %d valid / %d unique (%.1f%%) in %.1fs",
                 run_id, stats["valid"], stats["unique_records"], stats["pass_rate"] * 100, total)
        return run_id
