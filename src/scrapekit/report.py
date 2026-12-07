"""Static, self-contained HTML run report (no JS, one optional web-font link)."""
from __future__ import annotations

from html import escape as e
from pathlib import Path

from .config import SpiderConfig
from .diff import Diff, diff_items
from .store import Store

CSS = """
:root{--ink:#0B1634;--navy:#1E3C6E;--slate:#8294A8;--sand:#EBAE7F;--ember:#E76C28;--paper:#F6F3EE;--line:#E1D8C7}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 Inter,"Segoe UI",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
header{background:var(--ink);color:#fff;padding:28px 0 26px;border-bottom:4px solid var(--ember)}
.wrap{max-width:1040px;margin:0 auto;padding:0 28px}
header .eyebrow{color:var(--sand);font-size:12px;letter-spacing:.14em;text-transform:uppercase;font-weight:600}
header h1{margin:6px 0 4px;font-size:30px;letter-spacing:-.02em;font-weight:700}
header p{margin:0;color:#c5cddb;font-size:14px}
header .meta{margin-top:14px;display:flex;gap:22px;flex-wrap:wrap;font-size:13px;color:var(--slate)}
header .meta b{color:#fff;font-weight:600}
h2{font-size:18px;margin:38px 0 4px;letter-spacing:-.01em}
h2+p.sub{margin:0 0 14px;color:var(--slate);font-size:13.5px}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin-top:-22px}
.kpi{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px;box-shadow:0 1px 0 rgba(11,22,52,.04)}
.kpi .v{font-size:26px;font-weight:700;letter-spacing:-.02em;color:var(--navy)}
.kpi .l{font-size:12px;color:var(--slate);text-transform:uppercase;letter-spacing:.08em;font-weight:600}
.kpi.good .v{color:#1d7a46}.kpi.warn .v{color:var(--ember)}
.banner{background:#fff4e8;border:1px solid var(--sand);border-left:4px solid var(--ember);border-radius:8px;padding:12px 16px;margin:22px 0 0;font-size:14px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;font-size:14px}
th{background:var(--navy);color:#fff;text-align:left;font-weight:600;font-size:12px;letter-spacing:.06em;text-transform:uppercase;padding:9px 12px}
td{padding:8px 12px;border-top:1px solid var(--line);vertical-align:top}
tr:nth-child(even) td{background:#fbf9f5}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.up{color:var(--ember);font-weight:600}.down{color:#1d7a46;font-weight:600}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:600;background:var(--line);color:var(--ink)}
.pill.bad{background:#fbe0cf;color:#9a3a08}.pill.ok{background:#dcefe3;color:#1d6a3f}
.bar{height:8px;background:var(--line);border-radius:4px;min-width:120px}.bar i{display:block;height:8px;background:var(--ember);border-radius:4px}
.sub{color:var(--slate);font-size:13.5px}.grid2{align-items:start;display:grid;grid-template-columns:1fr 1fr;gap:16px}
.chips{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.chip{background:#fff;border:1px solid var(--line);border-radius:8px;padding:8px 14px;font-size:13px;color:var(--slate)}
.chip b{display:block;font-size:20px;color:var(--ink);letter-spacing:-.01em}
.empty{background:#fff;border:1px dashed var(--line);border-radius:10px;padding:18px;color:var(--slate)}
footer{margin:46px 0 30px;color:var(--slate);font-size:12.5px;border-top:1px solid var(--line);padding-top:14px}
code{background:#ece6da;padding:1px 5px;border-radius:4px;font-size:12.5px}
@media(max-width:800px){.kpis{grid-template-columns:repeat(2,1fr)}.grid2{grid-template-columns:1fr}}
"""


def _money(cfg: SpiderConfig, v) -> str:
    return f"{e(cfg.currency)}{v:,.2f}" if isinstance(v, (int, float)) else "-"


def _table(head: list[tuple[str, bool]], rows: list[list[str]]) -> str:
    th = "".join(f'<th class="num">{e(h)}</th>' if n else f"<th>{e(h)}</th>" for h, n in head)
    nums = [n for _, n in head]
    body = "".join("<tr>" + "".join(f'<td class="num">{c}</td>' if nums[i] else f"<td>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def render_report(store: Store, cfg: SpiderConfig, run_id: int | None = None) -> str:
    run = store.get_run(run_id) if run_id else store.latest_run(cfg.name)
    if run is None:
        raise ValueError(f"no completed run for {cfg.name}")
    st = run["stats"]
    issues = store.issues(run["id"])
    prev_runs = [r for r in store.runs(cfg.name, "complete") if r["id"] < run["id"]]
    diff: Diff | None = None
    if prev_runs:
        diff = diff_items(store.items(prev_runs[-1]["id"]), store.items(run["id"]), prev_runs[-1]["id"], run["id"])
    sim = bool(run["simulated"])
    rate = st.get("pass_rate", 0.0)

    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>Run report - {e(cfg.name)} #{run["id"]}</title>'
           '<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
           f"<style>{CSS}</style></head><body>"]
    out.append(f'<header><div class="wrap"><div class="eyebrow">Scrape run report</div><h1>{e(cfg.name)}</h1>'
               f'<p>{e(cfg.description)}</p><div class="meta"><span>Run <b>#{run["id"]}</b></span>'
               f'<span>Finished <b>{e((run["finished_at"] or "")[:19].replace("T", " "))} UTC</b></span>'
               f'<span>Engine <b>{"Playwright (Chromium)" if cfg.mode == "js" else "httpx + selectolax"}</b></span>'
               f'<span>Source <b>{e(cfg.start_url)}</b></span></div></div></header><div class="wrap">')

    fails = st.get("pages_failed", 0) + st.get("pages_blocked", 0)
    out.append('<div class="kpis">')
    if sim:  # crawl metrics do not exist for a simulated run: show change counts instead
        s_ = diff.summary() if diff else {}
        tiles = [(f'{st.get("valid", 0):,}', "Items in run", "")] + [
            (f"{s_[k]:,}", lab, "warn" if k in ("removed", "price_changes") and s_[k] else "")
            for k, lab in (("new", "New items"), ("removed", "Removed"), ("price_changes", "Price changes"), ("unchanged", "Unchanged")) if k in s_]
    else:
        tiles = [
            (f'{st.get("valid", 0):,}', "Valid items", ""),
            (f"{rate:.1%}", "Validation pass rate", "good" if rate >= 0.99 else "warn"),
            (f'{st.get("duration_s", 0):.0f}s', "Run time", ""),
            (f'{st.get("pages_fetched", 0):,}', "Pages fetched", ""),
            (f'{fails}', "Failed / blocked pages", "good" if fails == 0 else "warn"),
        ]
    for val, lab, cls in tiles:
        out.append(f'<div class="kpi {cls}"><div class="v">{val}</div><div class="l">{lab}</div></div>')
    out.append("</div>")
    if sim:
        out.append(f'<div class="banner"><b>Simulated run.</b> {e(run["note"] or "")}. These figures demonstrate change detection; '
                   "they are not freshly scraped data.</div>")

    # ---- quality
    q_start = len(out)
    out.append('<h2>Data quality</h2><p class="sub">Every record is deduplicated on its key and validated against a pydantic schema before export.</p>')
    out.append('<div class="chips">')
    for lab, v in (("Raw records", st.get("raw_records", 0)), ("Duplicates dropped", st.get("duplicates", 0)),
                   ("Unique records", st.get("unique_records", 0)), ("Failed validation", st.get("invalid", 0)),
                   ("Retries used", st.get("retries", 0))):
        out.append(f'<div class="chip"><b>{v:,}</b>{lab}</div>')
    out.append("</div>")
    miss = st.get("missing_by_field", {})
    req = set(st.get("required_fields", []))
    uniq = max(st.get("raw_records", 0), 1)
    if miss:
        rows = []
        for f, n in miss.items():
            pct = n / uniq * 100
            rows.append([f"<code>{e(f)}</code>", "required" if f in req else "optional", f"{n:,}",
                         f'<div class="bar"><i style="width:{min(pct, 100):.1f}%"></i></div>'])
        out.append(_table([("Field", False), ("Kind", False), ("Missing", True), ("Share of records", False)], rows))
    if issues:
        out.append('<h2>Quality issues</h2><p class="sub">First 25 shown; all issues are stored in the run database.</p>')
        counts = st.get("issue_counts", {})
        out.append('<div class="chips">' + "".join(f'<div class="chip"><b>{n}</b>{e(k.replace("_", " "))}</div>' for k, n in counts.items()) + "</div>")
        out.append(_table([("Record", False), ("Issue", False), ("Field", False), ("Detail", False)],
                          [[e(i["label"]), f'<span class="pill bad">{e(i["kind"].replace("_", " "))}</span>', f'<code>{e(i["field"])}</code>' if i["field"] else "-", e(i["detail"])] for i in issues[:25]]))
    elif not sim:
        out.append('<div class="empty" style="margin-top:14px">No quality issues: no missing required fields, bad prices or duplicates in this run.</div>')
    if st.get("failures"):
        out.append("<h2>Failed pages</h2>" + _table([("URL", False), ("Status", False), ("Error", False)],
                   [[e(f["url"]), e(f["status"]), e(f["error"])] for f in st["failures"]]))

    if sim:  # quality figures of a simulated run would just be copies; do not present them
        del out[q_start:]

    # ---- changes
    out.append("<h2>Changes since the previous run</h2>")
    if diff is None:
        out.append('<div class="empty">First run for this spider: nothing to compare yet. Run it again (or <code>scrape simulate</code>) to see a diff.</div>')
    else:
        s = diff.summary()
        out.append(f'<p class="sub">Run #{diff.old_run} to run #{diff.new_run}</p><div class="chips">'
                   + "".join(f'<div class="chip"><b>{s[k]:,}</b>{lab}</div>' for k, lab in
                             (("new", "New items"), ("removed", "Removed"), ("price_changes", "Price changes"),
                              ("field_changes", "Other field changes"), ("unchanged", "Unchanged")))
                   + "</div>")
        if diff.price_changes:
            rows = []
            for c in diff.price_changes[:20]:
                cls = "up" if c["delta"] > 0 else "down"
                pct = f'{c["pct"]:+.1f}%' if c["pct"] is not None else "-"
                rows.append([e(c["label"]), _money(cfg, c["old"]), _money(cfg, c["new"]),
                             f'<span class="{cls}">{c["delta"]:+.2f}</span>', f'<span class="{cls}">{pct}</span>'])
            out.append(_table([("Item", False), ("Before", True), ("After", True), ("Change", True), ("%", True)], rows))
            if len(diff.price_changes) > 20:
                out.append(f'<p class="sub" style="margin-top:8px">Showing 20 of {len(diff.price_changes)} price changes, largest first.</p>')
        else:
            out.append('<div class="empty">No price changes between these runs.</div>')
        if diff.new or diff.removed:
            out.append('<div class="grid2" style="margin-top:18px">')
            for title, rows_ in (("New items", diff.new), ("Removed items", diff.removed)):
                items = "".join(f"<tr><td>{e(r['label'])}</td></tr>" for r in rows_[:10]) or "<tr><td>none</td></tr>"
                more = f'<tr><td class="sub">... and {len(rows_) - 10} more</td></tr>' if len(rows_) > 10 else ""
                out.append(f"<table><thead><tr><th>{title} ({len(rows_)})</th></tr></thead><tbody>{items}{more}</tbody></table>")
            out.append("</div>")

    # ---- history
    hist = store.runs(cfg.name, "complete")[-8:][::-1]
    out.append('<h2>Run history</h2>')
    out.append(_table([("Run", False), ("Finished (UTC)", False), ("Valid items", True), ("Pass rate", True), ("Time", True), ("Type", False)],
                      [[f'#{r["id"]}', e((r["finished_at"] or "")[:19].replace("T", " ")), f'{r["stats"].get("valid", 0):,}',
                        f'{r["stats"].get("pass_rate", 0):.1%}', f'{r["stats"].get("duration_s", 0):.0f}s',
                        '<span class="pill">simulated</span>' if r["simulated"] else '<span class="pill ok">scraped</span>'] for r in hist]))
    out.append('<footer>Generated by scrape-kit. Scrapes practice sites built for the purpose; robots.txt is checked before every host, requests are rate-limited and retried with backoff.</footer></div></body></html>')
    return "".join(out)


def write_report(store: Store, cfg: SpiderConfig, out_dir: Path, run_id: int | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    run = store.get_run(run_id) if run_id else store.latest_run(cfg.name)
    p = out_dir / f"{cfg.name}{'-simulated' if run and run['simulated'] else ''}.html"
    p.write_text(render_report(store, cfg, run_id), encoding="utf-8")
    return p
