"""Polite fetching: robots.txt, rate limit, retry with exponential backoff.
Two engines share that behaviour: httpx (static) and Playwright (JS-rendered)."""
from __future__ import annotations

import logging
import random
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from .config import SpiderConfig

log = logging.getLogger("scrapekit")

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class FetchError(Exception):
    pass


class RobotsBlocked(FetchError):
    pass


class Retryable(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class PoliteFetcher:
    """Subclasses implement `_fetch(url) -> html` and raise Retryable / FetchError."""

    def __init__(self, cfg: SpiderConfig, sleep=time.sleep, clock=time.monotonic):
        self.cfg = cfg
        self._sleep, self._clock = sleep, clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, RobotFileParser | None] = {}
        self.requests = 0
        self.retries = 0

    # -- robots ---------------------------------------------------------
    def _load_robots(self, origin: str) -> RobotFileParser | None:
        """None means 'no restrictions' (robots.txt absent); a disallow-all parser is
        returned if the file cannot be read reliably (5xx / network error)."""
        rp = RobotFileParser()
        try:
            r = httpx.get(f"{origin}/robots.txt", timeout=self.cfg.timeout,
                          headers={"User-Agent": self.cfg.user_agent}, follow_redirects=True)
        except httpx.HTTPError:
            rp.parse(["User-agent: *", "Disallow: /"])
            return rp
        if r.status_code >= 500:
            rp.parse(["User-agent: *", "Disallow: /"])
            return rp
        if r.status_code >= 400:
            return None
        rp.parse(r.text.splitlines())
        return rp

    def allowed(self, url: str) -> bool:
        if not self.cfg.respect_robots:
            return True
        sp = urlsplit(url)
        origin = f"{sp.scheme}://{sp.netloc}"
        if origin not in self._robots:
            self._robots[origin] = self._load_robots(origin)
        rp = self._robots[origin]
        return True if rp is None else rp.can_fetch(self.cfg.user_agent, url)

    # -- throttle -------------------------------------------------------
    def _throttle(self, url: str) -> None:
        host = urlsplit(url).netloc
        wait = self.cfg.delay + random.uniform(0, self.cfg.jitter)
        last = self._last.get(host)
        if last is not None:
            gap = self._clock() - last
            if gap < wait:
                self._sleep(wait - gap)
        self._last[host] = self._clock()

    # -- public ---------------------------------------------------------
    def get(self, url: str) -> str:
        if not self.allowed(url):
            raise RobotsBlocked(f"disallowed by robots.txt: {url}")
        last_err = "unknown"
        for attempt in range(self.cfg.retries + 1):
            self._throttle(url)
            self.requests += 1
            try:
                return self._fetch(url)
            except Retryable as e:
                last_err = str(e)
                if attempt == self.cfg.retries:
                    break
                self.retries += 1
                delay = e.retry_after if e.retry_after is not None else self.cfg.backoff * (2 ** attempt)
                delay = min(delay, 60.0) + random.uniform(0, 0.25)
                log.warning("retry %d/%d for %s (%s) in %.1fs", attempt + 1, self.cfg.retries, url, last_err, delay)
                self._sleep(delay)
        raise FetchError(f"gave up after {self.cfg.retries + 1} attempts: {last_err}")

    def _fetch(self, url: str) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class HttpFetcher(PoliteFetcher):
    def __init__(self, cfg: SpiderConfig, client: httpx.Client | None = None, **kw):
        super().__init__(cfg, **kw)
        self.client = client or httpx.Client(
            headers={"User-Agent": cfg.user_agent, "Accept": "text/html,application/xhtml+xml"},
            timeout=cfg.timeout, follow_redirects=True)

    def _fetch(self, url: str) -> str:
        try:
            r = self.client.get(url)
        except httpx.TransportError as e:  # timeouts, resets, DNS
            raise Retryable(f"{type(e).__name__}: {e}")
        if r.status_code in RETRY_STATUS:
            ra = r.headers.get("Retry-After")
            raise Retryable(f"HTTP {r.status_code}", float(ra) if ra and ra.isdigit() else None)
        if r.status_code >= 400:
            raise FetchError(f"HTTP {r.status_code} for {url}")
        return r.content.decode("utf-8", errors="replace")

    def close(self) -> None:
        self.client.close()


class BrowserFetcher(PoliteFetcher):
    """Playwright Chromium for JS-rendered pages, optionally scrolling to load more."""

    def __init__(self, cfg: SpiderConfig, **kw):
        super().__init__(cfg, **kw)
        self._pw = self._browser = self._page = None

    def _ensure(self):
        if self._page is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
            ctx = self._browser.new_context(user_agent=self.cfg.user_agent)
            self._page = ctx.new_page()
            self._page.set_default_timeout(self.cfg.timeout * 1000)
        return self._page

    def _fetch(self, url: str) -> str:
        from playwright.sync_api import Error as PwError, TimeoutError as PwTimeout
        page = self._ensure()
        item_sel = self.cfg.wait_for or self.cfg.listing.item
        try:
            resp = page.goto(url, wait_until="domcontentloaded")
            if resp is not None and resp.status in RETRY_STATUS:
                raise Retryable(f"HTTP {resp.status}")
            if resp is not None and resp.status >= 400:
                raise FetchError(f"HTTP {resp.status} for {url}")
            page.wait_for_selector(item_sel)
            if self.cfg.listing.scroll:
                self._scroll(page, item_sel)
            return page.content()
        except PwTimeout as e:
            raise Retryable(f"timeout: {str(e).splitlines()[0]}")
        except PwError as e:
            raise Retryable(f"browser error: {str(e).splitlines()[0]}")

    def _scroll(self, page, item_sel: str) -> None:
        from playwright.sync_api import TimeoutError as PwTimeout
        for _ in range(self.cfg.listing.max_scrolls):
            n = page.eval_on_selector_all(item_sel, "els => els.length")
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            try:
                page.wait_for_function(
                    "([s, n]) => document.querySelectorAll(s).length > n", arg=[item_sel, n], timeout=4000)
            except PwTimeout:
                return  # nothing new loaded: reached the end

    def close(self) -> None:
        for obj in (self._browser, self._pw):
            try:
                if obj:
                    obj.close() if obj is self._browser else obj.stop()
            except Exception:  # pragma: no cover
                pass
        self._page = self._browser = self._pw = None


def make_fetcher(cfg: SpiderConfig) -> PoliteFetcher:
    return BrowserFetcher(cfg) if cfg.mode == "js" else HttpFetcher(cfg)
