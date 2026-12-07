"""Change detection between two stored runs of the same spider."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .store import Store


@dataclass
class Diff:
    old_run: int
    new_run: int
    new: list[dict] = field(default_factory=list)        # {key,label,data}
    removed: list[dict] = field(default_factory=list)
    price_changes: list[dict] = field(default_factory=list)  # {key,label,old,new,delta,pct}
    field_changes: list[dict] = field(default_factory=list)  # {key,label,field,old,new}
    unchanged: int = 0

    def summary(self) -> dict[str, int]:
        return {"new": len(self.new), "removed": len(self.removed),
                "price_changes": len(self.price_changes), "field_changes": len(self.field_changes),
                "unchanged": self.unchanged}

    def to_dict(self) -> dict[str, Any]:
        return {"old_run": self.old_run, "new_run": self.new_run, "summary": self.summary(),
                "new": self.new, "removed": self.removed,
                "price_changes": self.price_changes, "field_changes": self.field_changes}


def diff_items(old: dict[str, dict], new: dict[str, dict], old_run: int = 0, new_run: int = 0,
               price_field: str = "price") -> Diff:
    d = Diff(old_run, new_run)
    for key, rec in new.items():
        if key not in old:
            d.new.append({"key": key, "label": rec["label"], "data": rec["data"]})
    for key, rec in old.items():
        if key not in new:
            d.removed.append({"key": key, "label": rec["label"], "data": rec["data"]})
    for key, rec in new.items():
        if key not in old:
            continue
        a, b = old[key]["data"], rec["data"]
        changed = False
        pa, pb = a.get(price_field), b.get(price_field)
        if pa is not None and pb is not None and pa != pb:
            changed = True
            d.price_changes.append({"key": key, "label": rec["label"], "old": pa, "new": pb,
                                    "delta": round(pb - pa, 2), "pct": round((pb - pa) / pa * 100, 1) if pa else None})
        for f in sorted(set(a) | set(b)):
            if f == price_field or a.get(f) == b.get(f):
                continue
            changed = True
            d.field_changes.append({"key": key, "label": rec["label"], "field": f, "old": a.get(f), "new": b.get(f)})
        if not changed:
            d.unchanged += 1
    d.price_changes.sort(key=lambda c: -abs(c["delta"]))
    return d


def diff_runs(store: Store, old_run: int, new_run: int) -> Diff:
    return diff_items(store.items(old_run), store.items(new_run), old_run, new_run)


def diff_latest(store: Store, spider: str) -> Diff | None:
    runs = store.runs(spider, "complete")
    if len(runs) < 2:
        return None
    return diff_runs(store, runs[-2]["id"], runs[-1]["id"])


def format_text(d: Diff, currency: str = "", limit: int = 15) -> str:
    s = d.summary()
    lines = [f"Diff run {d.old_run} -> run {d.new_run}: {s['new']} new, {s['removed']} removed, "
             f"{s['price_changes']} price changes, {s['field_changes']} other field changes, {s['unchanged']} unchanged"]
    if d.price_changes:
        lines.append("\nPrice changes (largest first):")
        for c in d.price_changes[:limit]:
            lines.append(f"  {c['label'][:48]:<48} {currency}{c['old']:>8.2f} -> {currency}{c['new']:>8.2f}  ({c['delta']:+.2f}, {c['pct']:+.1f}%)")
    for title, rows in (("New items", d.new), ("Removed items", d.removed)):
        if rows:
            lines.append(f"\n{title}:")
            lines += [f"  {r['label']}" for r in rows[:limit]]
            if len(rows) > limit:
                lines.append(f"  ... and {len(rows) - limit} more")
    if d.field_changes:
        lines.append("\nOther field changes:")
        lines += [f"  {c['label'][:40]}: {c['field']} {c['old']!r} -> {c['new']!r}" for c in d.field_changes[:limit]]
    return "\n".join(lines)
