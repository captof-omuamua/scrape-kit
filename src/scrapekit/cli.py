"""`scrape` command line interface."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from .config import SpiderConfig, find_config, load_config
from .diff import diff_latest, diff_runs, format_text
from .engine import Runner
from .export import export_run
from .fetch import make_fetcher
from .report import write_report
from .simulate import perturb_run
from .store import Store


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scrape", description="Reliable config-driven scraping and price monitoring.")
    p.add_argument("--root", default=os.environ.get("SCRAPE_ROOT", "."), help="project folder holding configs/, data/, exports/, reports/")
    p.add_argument("--db", help="SQLite path (default <root>/data/scrape.db)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="crawl one or more spiders")
    r.add_argument("spiders", nargs="+", help="spider names (configs/<name>.yaml) or YAML paths")
    r.add_argument("--resume", action="store_true", help="continue the last unfinished run")
    r.add_argument("--max-pages", type=int, help="stop after N listing pages (quick tests)")
    r.add_argument("--no-report", action="store_true")

    d = sub.add_parser("diff", help="compare the last two runs (or chosen run ids)")
    d.add_argument("spider", nargs="?")
    d.add_argument("--old", type=int)
    d.add_argument("--new", type=int)
    d.add_argument("--json", action="store_true")

    x = sub.add_parser("export", help="write csv / xlsx / json from a stored run")
    x.add_argument("spider", nargs="?")
    x.add_argument("--format", "-f", default="all", choices=["csv", "xlsx", "json", "all"])
    x.add_argument("--run", type=int, help="run id (default: latest complete real run)")

    rp = sub.add_parser("report", help="(re)build the HTML report")
    rp.add_argument("spider", nargs="?")
    rp.add_argument("--run", type=int)

    s = sub.add_parser("simulate", help="DEMO: create a second run by perturbing stored data (no network)")
    s.add_argument("spider")
    s.add_argument("--seed", type=int, default=7)
    sub.add_parser("list", help="list configured spiders")
    return p


def _spiders(args, store: Store, cfg_dir: Path) -> list[SpiderConfig]:
    names = [args.spider] if getattr(args, "spider", None) else \
        [r[0] for r in store.db.execute("SELECT DISTINCT spider FROM runs ORDER BY spider")]
    if not names:
        sys.exit("No runs stored yet. Try: scrape run books")
    return [load_config(find_config(n, cfg_dir)) for n in names]


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root = Path(args.root).resolve()
    cfg_dir, out_exp, out_rep = root / "configs", root / "exports", root / "reports"
    if args.cmd == "list":
        for f in sorted(cfg_dir.glob("*.yaml")):
            c = load_config(f)
            print(f"{c.name:<16} {c.mode:<7} {c.description}")
        return 0
    store = Store(args.db or root / "data" / "scrape.db")
    try:
        if args.cmd == "run":
            code = 0
            for name in args.spiders:
                cfg = load_config(find_config(name, cfg_dir))
                with make_fetcher(cfg) as fetcher:
                    run_id = Runner(cfg, store, fetcher).run(resume=args.resume, max_pages=args.max_pages)
                run = store.get_run(run_id)
                s = run["stats"]
                print(f"[{cfg.name}] run {run_id}: {s['valid']} valid of {s['unique_records']} unique "
                      f"({s['pass_rate']:.1%}), {s['duplicates']} duplicates, {s['pages_fetched']} pages, "
                      f"{s['duration_s']:.1f}s, failed pages: {s['pages_failed'] + s['pages_blocked']}")
                if not args.no_report:
                    print("  report:", write_report(store, cfg, out_rep, run_id))
                if s["pages_failed"] or s["pages_blocked"]:
                    code = 2
            return code

        if args.cmd == "diff":
            for cfg in _spiders(args, store, cfg_dir):
                if args.old and args.new:
                    d = diff_runs(store, args.old, args.new)
                else:
                    d = diff_latest(store, cfg.name)
                if d is None:
                    print(f"[{cfg.name}] need two completed runs to diff")
                    continue
                print(f"[{cfg.name}]")
                print(json.dumps(d.to_dict(), indent=2) if args.json else format_text(d, cfg.currency))
            return 0

        if args.cmd == "export":
            for cfg in _spiders(args, store, cfg_dir):
                if args.run:
                    run_id = args.run
                else:
                    real = [r for r in store.runs(cfg.name, "complete") if not r["simulated"]]
                    run_id = real[-1]["id"] if real else None
                if run_id is None:
                    print(f"[{cfg.name}] no completed run")
                    continue
                for p in export_run(store, cfg, run_id, args.format, out_exp):
                    print(f"[{cfg.name}] wrote {p}")
            return 0

        if args.cmd == "report":
            for cfg in _spiders(args, store, cfg_dir):
                print(write_report(store, cfg, out_rep, args.run))
            return 0

        if args.cmd == "simulate":
            cfg = load_config(find_config(args.spider, cfg_dir))
            rid = perturb_run(store, cfg.name, seed=args.seed)
            print(f"[{cfg.name}] simulated run {rid} created from stored data (flagged as simulated)")
            print(format_text(diff_latest(store, cfg.name), cfg.currency, limit=8))
            print("  report:", write_report(store, cfg, out_rep, rid))
            return 0
    finally:
        store.close()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
