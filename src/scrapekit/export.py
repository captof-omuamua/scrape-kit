"""CSV, formatted Excel and JSON exports of a run's validated items."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import SpiderConfig
from .store import Store

INK, NAVY, LINE, PAPER = "0B1634", "1E3C6E", "E1D8C7", "F6F3EE"


def _columns(cfg: SpiderConfig, rows: list[dict]) -> list[str]:
    declared = list(cfg.all_fields())
    extra = sorted({k for r in rows for k in r} - set(declared))
    return [c for c in declared if any(c in r for r in rows)] + extra


def _cell(v: Any) -> Any:
    return "; ".join(map(str, v)) if isinstance(v, list) else v


def export_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:  # BOM so Excel opens UTF-8 correctly
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([_cell(r.get(c)) for c in cols])


def export_json(path: Path, meta: dict, rows: list[dict]) -> None:
    path.write_text(json.dumps({**meta, "count": len(rows), "items": rows}, indent=2, ensure_ascii=False), encoding="utf-8")


def export_xlsx(path: Path, cfg: SpiderConfig, cols: list[str], rows: list[dict], meta: dict, stats: dict) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    head_font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
    head_fill = PatternFill("solid", fgColor=INK)
    thin = Side(style="thin", color=LINE)
    ws.append([c.replace("_", " ").title() for c in cols])
    for c in ws[1]:
        c.font, c.fill = head_font, head_fill
        c.alignment = Alignment(vertical="center", horizontal="left")
    ws.row_dimensions[1].height = 24
    for r in rows:
        ws.append([_cell(r.get(c)) for c in cols])

    money = f'"{cfg.currency}"#,##0.00' if cfg.currency else "#,##0.00"
    for ci, col in enumerate(cols, start=1):
        letter = get_column_letter(ci)
        vals = [str(_cell(r.get(col)) or "") for r in rows[:300]]
        width = min(max([len(col)] + [len(v) for v in vals]) + 3, 60)
        ws.column_dimensions[letter].width = max(width, 10)
        for rr in range(2, len(rows) + 2):
            cell = ws.cell(rr, ci)
            cell.border = Border(bottom=thin)
            if col == "price":
                cell.number_format = money
                cell.alignment = Alignment(horizontal="right")
            elif col in ("url", "author_url") and isinstance(cell.value, str) and cell.value.startswith("http"):
                cell.hyperlink = cell.value
                cell.font = Font(color=NAVY, underline="single")
            elif col in ("description", "text"):
                cell.alignment = Alignment(wrap_text=False)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{len(rows) + 1}"

    q = wb.create_sheet("Run info")
    q.append(["Item", "Value"])
    info = [("Spider", meta["spider"]), ("Run id", meta["run_id"]), ("Finished (UTC)", meta["scraped_at"]),
            ("Records exported", len(rows)), ("Validation pass rate", f"{stats.get('pass_rate', 0):.1%}"),
            ("Duplicates removed", stats.get("duplicates", 0)), ("Invalid records excluded", stats.get("invalid", 0))]
    if meta.get("simulated"):
        info.append(("NOTE", "Simulated run (demo data derived from stored items)"))
    for row in info:
        q.append(list(row))
    for c in q[1]:
        c.font, c.fill = head_font, head_fill
    q.column_dimensions["A"].width = 28
    q.column_dimensions["B"].width = 52
    wb.save(path)


def export_run(store: Store, cfg: SpiderConfig, run_id: int, fmt: str, out_dir: Path) -> list[Path]:
    run = store.get_run(run_id)
    rows = [rec["data"] for rec in store.items(run_id).values()]
    cols = _columns(cfg, rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"spider": cfg.name, "run_id": run_id, "scraped_at": run["finished_at"], "simulated": bool(run["simulated"])}
    base = out_dir / cfg.name
    written: list[Path] = []
    fmts = ["csv", "xlsx", "json"] if fmt == "all" else [fmt]
    for f in fmts:
        p = base.with_suffix(f".{f}")
        if f == "csv":
            export_csv(p, cols, rows)
        elif f == "json":
            export_json(p, meta, rows)
        elif f == "xlsx":
            export_xlsx(p, cfg, cols, rows, meta, run["stats"])
        else:
            raise ValueError(f"unknown format {f}")
        written.append(p)
    return written
