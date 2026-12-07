"""SQLite state: runs, crawl frontier (for resume), raw rows, validated items, issues."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, spider TEXT NOT NULL, status TEXT NOT NULL,
  started_at TEXT NOT NULL, finished_at TEXT, elapsed REAL DEFAULT 0, retries INTEGER DEFAULT 0,
  simulated INTEGER DEFAULT 0, note TEXT, stats TEXT);
CREATE TABLE IF NOT EXISTS frontier(
  run_id INTEGER, url TEXT, kind TEXT, ctx TEXT, status TEXT DEFAULT 'pending', error TEXT,
  seq INTEGER, PRIMARY KEY(run_id, url));
CREATE TABLE IF NOT EXISTS raw(
  run_id INTEGER, seq INTEGER, key TEXT, data TEXT, PRIMARY KEY(run_id, seq));
CREATE INDEX IF NOT EXISTS raw_key ON raw(run_id, key);
CREATE TABLE IF NOT EXISTS items(
  run_id INTEGER, key TEXT, label TEXT, data TEXT, PRIMARY KEY(run_id, key));
CREATE TABLE IF NOT EXISTS issues(
  run_id INTEGER, key TEXT, label TEXT, kind TEXT, field TEXT, detail TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # -- runs -----------------------------------------------------------
    def create_run(self, spider: str, simulated: bool = False, note: str | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO runs(spider,status,started_at,simulated,note) VALUES(?,?,?,?,?)",
            (spider, "running", now(), int(simulated), note))
        self.db.commit()
        return cur.lastrowid

    def get_run(self, run_id: int) -> dict[str, Any]:
        r = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if r is None:
            raise KeyError(f"no run {run_id}")
        d = dict(r)
        d["stats"] = json.loads(d["stats"]) if d["stats"] else {}
        return d

    def runs(self, spider: str, status: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT id FROM runs WHERE spider=?", [spider]
        if status:
            q += " AND status=?"
            args.append(status)
        return [self.get_run(r["id"]) for r in self.db.execute(q + " ORDER BY id", args)]

    def latest_run(self, spider: str, status: str = "complete") -> dict[str, Any] | None:
        rs = self.runs(spider, status)
        return rs[-1] if rs else None

    def resumable_run(self, spider: str) -> dict[str, Any] | None:
        rs = [r for r in self.runs(spider) if r["status"] in ("running", "interrupted")]
        return rs[-1] if rs else None

    def finish_run(self, run_id: int, status: str, elapsed_add: float = 0.0, retries_add: int = 0,
                   stats: dict | None = None) -> None:
        self.db.execute(
            "UPDATE runs SET status=?, finished_at=?, elapsed=elapsed+?, retries=retries+?, stats=COALESCE(?,stats) WHERE id=?",
            (status, now(), elapsed_add, retries_add, json.dumps(stats) if stats is not None else None, run_id))
        self.db.commit()

    # -- frontier -------------------------------------------------------
    def enqueue(self, run_id: int, url: str, kind: str, ctx: str | None = None) -> bool:
        seq = self.db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM frontier WHERE run_id=?", (run_id,)).fetchone()[0]
        cur = self.db.execute(
            "INSERT OR IGNORE INTO frontier(run_id,url,kind,ctx,seq) VALUES(?,?,?,?,?)", (run_id, url, kind, ctx, seq))
        return cur.rowcount > 0

    def next_pending(self, run_id: int):
        return self.db.execute(
            "SELECT url,kind,ctx FROM frontier WHERE run_id=? AND status='pending' ORDER BY seq LIMIT 1", (run_id,)).fetchone()

    def mark(self, run_id: int, url: str, status: str, error: str | None = None) -> None:
        self.db.execute("UPDATE frontier SET status=?, error=? WHERE run_id=? AND url=?", (status, error, run_id, url))

    def requeue(self, run_id: int) -> int:
        cur = self.db.execute(
            "UPDATE frontier SET status='pending', error=NULL WHERE run_id=? AND status IN ('failed','active')", (run_id,))
        self.db.commit()
        return cur.rowcount

    def frontier_counts(self, run_id: int) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self.db.execute(
            "SELECT status, COUNT(*) n FROM frontier WHERE run_id=? GROUP BY status", (run_id,))}

    def frontier_errors(self, run_id: int, limit: int = 20) -> list[tuple[str, str, str]]:
        return [(r["url"], r["status"], r["error"] or "") for r in self.db.execute(
            "SELECT url,status,error FROM frontier WHERE run_id=? AND status IN ('failed','blocked') LIMIT ?", (run_id, limit))]

    # -- raw ------------------------------------------------------------
    def add_raw(self, run_id: int, key: str, data: dict) -> None:
        seq = self.db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM raw WHERE run_id=?", (run_id,)).fetchone()[0]
        self.db.execute("INSERT INTO raw VALUES(?,?,?,?)", (run_id, seq, key, json.dumps(data)))

    def merge_raw(self, run_id: int, key: str, extra: dict) -> None:
        for r in self.db.execute("SELECT seq,data FROM raw WHERE run_id=? AND key=?", (run_id, key)).fetchall():
            d = json.loads(r["data"])
            d.update(extra)
            self.db.execute("UPDATE raw SET data=? WHERE run_id=? AND seq=?", (json.dumps(d), run_id, r["seq"]))

    def raw_rows(self, run_id: int) -> list[tuple[str, dict]]:
        return [(r["key"], json.loads(r["data"])) for r in self.db.execute(
            "SELECT key,data FROM raw WHERE run_id=? ORDER BY seq", (run_id,))]

    # -- results --------------------------------------------------------
    def save_results(self, run_id: int, items: Iterable[tuple[str, str, dict]], issues: Iterable[dict]) -> None:
        self.db.execute("DELETE FROM items WHERE run_id=?", (run_id,))
        self.db.execute("DELETE FROM issues WHERE run_id=?", (run_id,))
        self.db.executemany("INSERT INTO items VALUES(?,?,?,?)",
                            [(run_id, k, lab, json.dumps(d)) for k, lab, d in items])
        self.db.executemany(
            "INSERT INTO issues VALUES(?,?,?,?,?,?)",
            [(run_id, i["key"], i["label"], i["kind"], i["field"], i["detail"]) for i in issues])
        self.db.commit()

    def items(self, run_id: int) -> dict[str, dict]:
        """key -> {'label':..., 'data': {...}}"""
        return {r["key"]: {"label": r["label"], "data": json.loads(r["data"])}
                for r in self.db.execute("SELECT key,label,data FROM items WHERE run_id=? ORDER BY rowid", (run_id,))}

    def issues(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT key,label,kind,field,detail FROM issues WHERE run_id=? ORDER BY rowid", (run_id,))]
