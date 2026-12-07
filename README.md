# scrape-kit

**Problem:** one-off scraping scripts break silently, hand over messy data, and can't tell you what changed since last week.
**This kit** crawls politely, validates every record, resumes after a crash, and reports data quality and price changes between runs.

![Run report](docs/report-books-simulated.png)

*Run report for `books` (second run is simulated, see "Change detection" below). More: [real first run](docs/report-books.png), [quality-issue demo](docs/report-quality-issues.png).*

## Results (measured, one run each, 2026-12-07, home Windows laptop)

Only sites built for scraping practice were crawled, with a 0.25 s minimum delay between requests.

| Spider | Engine | Items scraped | Pages fetched | Run time | Validation pass rate |
|---|---|---:|---:|---:|---:|
| `books` (list pages + a product page per book) | httpx + selectolax | 1,000 | 1,050 | 491 s | 100% (1000/1000) |
| `quotes` | httpx + selectolax | 100 | 10 | 5.8 s | 100% |
| `quotes-js` (`/js`, rendered by JavaScript) | Playwright Chromium | 100 | 10 | 12.1 s | 100% |
| `quotes-scroll` (`/scroll`, infinite scroll) | Playwright Chromium | 100 | 1 (+ scrolling) | 9.4 s | 100% |

Honest notes on these numbers:
- The practice sites serve clean data, so a 100% pass rate here shows the pipeline works, not that validation is lenient. The validator's ability to catch problems is tested on a hand-made dirty page (`tests/fixtures/books_dirty.html`: 7 records, 1 duplicate, 5 invalid, 16.7% pass rate; see `docs/report-quality-issues.png`).
- Real finding: 2 of 1,000 books have no description (flagged in the missing-field table as optional).
- 0 retries and 0 failed pages occurred in these runs. Retry/backoff behaviour is proven in tests with a mocked transport, not by luck on the live site.
- Run time is dominated by the polite delay (one request at a time); 1,050 pages at about 2 pages/s. Lower `delay` for faster runs on sites that allow it.
- `quotes`, `quotes-js` and `quotes-scroll` all return the same 100 quotes, which is a useful cross-check between the static and browser engines.

## What it does

- **Config-driven spiders:** one YAML per site (start URL, item selector, fields, pagination, optional detail pages). See `configs/`.
- **Static and JS pages:** httpx + selectolax; Playwright Chromium for JavaScript rendering and infinite scroll.
- **Reliability:** robots.txt check per host (a missing file means allowed, an unreadable one means blocked), minimum delay with jitter, retries with exponential backoff (honours `Retry-After`), one failed page never kills a run.
- **Resumable:** the crawl queue and every parsed page are committed to SQLite; `scrape run books --resume` continues an interrupted run without refetching finished pages.
- **Clean data:** dedupe on a configured key, then pydantic validation. Per-run quality report: missing fields, bad prices, invalid values, duplicates, pass rate.
- **Change detection:** every run is stored; `scrape diff` lists new items, removed items and price changes (plus other field changes).
- **Exports:** CSV (Excel-safe UTF-8), formatted Excel (styled header, filters, frozen header row, currency format, hyperlinks, run-info sheet), JSON.
- **HTML run report:** self-contained static page with summary, quality issues, price-change table and run history.

## How to run

Needs Python 3.10+ and [uv](https://docs.astral.sh/uv/). No admin rights, Node or Docker.

```powershell
uv sync
uv run playwright install chromium        # only needed for the JS spiders

uv run scrape list                         # configured spiders
uv run scrape run books                    # also: quotes, quotes-js, quotes-scroll (or several at once)
uv run scrape run books --resume           # continue an interrupted run
uv run scrape diff                         # compare the last two runs of each spider
uv run scrape export --format xlsx         # or csv / json / all (default: all)
uv run scrape report books                 # rebuild reports/books.html
uv run pytest                              # offline tests
```

If your project path is long, put the environment elsewhere (Windows' 260-character limit can break venvs):
`$env:UV_PROJECT_ENVIRONMENT="C:\venvs\scrape"; $env:PLAYWRIGHT_BROWSERS_PATH="C:\venvs\scrape\browsers"`.

Output goes to `data/scrape.db` (all runs), `exports/` and `reports/`.

### Change detection and the simulated second run

Prices on a practice site don't move, so the second run in the screenshot is **simulated by perturbing the stored data** (random price changes, removals, 3 added items). It is flagged `simulated` in the database, labelled in the report, and never exported as real data:

```powershell
uv run scrape simulate books && uv run scrape diff books
```

The test suite does the same thing from saved fixtures. A real second `scrape run books` produces a real diff the same way.

## Tests

23 offline pytest tests using saved HTML (`tests/fixtures/`): field extraction, validation and quality counts on a dirty page, resume without refetching, retry/backoff and `Retry-After`, robots allow/block, rate limiting, diff logic, CSV/XLSX/JSON contents (frozen pane, filter, header style), report escaping, CLI, and the Playwright scroll logic against a local page (skipped automatically if Chromium isn't installed).

## Adapting to a client site

1. Copy `configs/books.yaml`, set `name`, `start_url`, `model`, `key`, `label`.
2. Fill in `listing.item` and `listing.fields` (CSS selectors; `type` can be `text`, `price`, `int`, `rating`, `instock`, `url`; `multi: true` for lists). Add `listing.next` for pagination, or `scroll: true` with `mode: js` for infinite scroll.
3. If product details live on another page, add a `detail:` block with the same field syntax.
4. Add a pydantic model in `src/scrapekit/models.py` (required vs optional fields, value ranges) and name it in `model:`.
5. `uv run scrape run <name> --max-pages 2`, read the quality report, tighten selectors, then run in full.

For an engagement this is typically an hour or two of selector work; the reliability, validation, diffing and export layers are reused unchanged.

## Legal and robots note

Only scrape sites you are allowed to scrape. Check the site's terms of service and `robots.txt`; this kit honours robots.txt by default (`respect_robots: true`) and rate-limits itself. Don't collect personal data without a lawful basis, don't bypass logins, paywalls or bot protection, and prefer an official API when one exists. The bundled spiders target only books.toscrape.com and quotes.toscrape.com, which exist for scraping practice. This is general guidance, not legal advice.

## Layout

```
configs/   YAML spiders          src/scrapekit/   fetch, engine, extract, quality, store, diff, export, report, cli
tests/     offline tests         docs/            report screenshots
```
