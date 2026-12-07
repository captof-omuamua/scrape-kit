"""Simulate a second run by perturbing *stored* data (never by hitting the site again).

Used by the tests and by `scrape simulate`, which exists so change detection and the
price-change table can be demonstrated without waiting for real prices to move.
Simulated runs are flagged in the database and labelled as such in every report."""
from __future__ import annotations

import json
import random

from .store import Store

NOTE = "Built from the stored items of run {base} with perturbed prices, some removals and a few additions"


def perturb_run(store: Store, spider: str, base_run: int | None = None, seed: int = 7,
                price_change_frac: float = 0.06, remove_frac: float = 0.02, add: int = 3,
                price_field: str = "price") -> int:
    base = store.get_run(base_run) if base_run else store.latest_run(spider)
    if base is None:
        raise ValueError(f"no completed run for '{spider}' to perturb")
    rng = random.Random(seed)
    items = list(store.items(base["id"]).items())
    run_id = store.create_run(spider, simulated=True, note=NOTE.format(base=base["id"]))

    out = []
    for key, rec in items:
        if rng.random() < remove_frac:
            continue
        data = dict(rec["data"])
        if price_field in data and data[price_field] and rng.random() < price_change_frac:
            factor = 1 + rng.choice([-1, 1]) * rng.uniform(0.05, 0.25)
            data[price_field] = round(max(0.5, data[price_field] * factor), 2)
        out.append((key, rec["label"], data))
    template = dict(items[0][1]["data"]) if items else {}
    for i in range(add):
        data = dict(template)
        for f in ("title", "text"):
            if f in data:
                data[f] = f"[simulated new item {i + 1}]"
        if "url" in data:
            data["url"] = f"https://example.invalid/simulated-{i + 1}"
        if price_field in data:
            data[price_field] = round(rng.uniform(10, 60), 2)
        out.append((f"sim{i:013d}", f"[simulated new item {i + 1}]", data))
    store.save_results(run_id, out, [])
    stats = dict(base["stats"])
    stats.update({"valid": len(out), "unique_records": len(out), "raw_records": len(out), "duplicates": 0,
                  "invalid": 0, "pass_rate": 1.0, "issue_counts": {}, "duration_s": 0.0, "simulated": True,
                  "pages_fetched": 0, "pages_failed": 0, "pages_blocked": 0, "pages_skipped": 0,
                  "retries": 0, "failures": [], "missing_by_field": {}})
    store.finish_run(run_id, "complete", 0.0, 0, stats)
    return run_id
