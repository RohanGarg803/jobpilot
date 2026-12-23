"""SQLite log of every opening seen and what happened to it, so nothing is applied to twice."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    uid TEXT PRIMARY KEY,
    source TEXT, company TEXT, title TEXT, location TEXT,
    url TEXT, apply_url TEXT,
    first_seen TEXT, score REAL, matched_skills TEXT,
    status TEXT,            -- skipped | queued | applied | needs_you | failed | reviewed
    reason TEXT,
    attempts INTEGER DEFAULT 0,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_status ON jobs(status);
CREATE TABLE IF NOT EXISTS runs (
    at TEXT PRIMARY KEY, scanned INTEGER, new INTEGER, matched INTEGER,
    applied INTEGER, needs_you INTEGER, failed INTEGER
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def known(self, uid: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM jobs WHERE uid=?", (uid,)).fetchone()

    def add(self, job: Job, status: str, reason: str = "", score: float | None = None, skills: list[str] | None = None):
        self.conn.execute(
            "INSERT OR IGNORE INTO jobs(uid,source,company,title,location,url,apply_url,first_seen,score,"
            "matched_skills,status,reason,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job.uid, job.source, job.company_name, job.title, job.location, job.url, job.apply_url, now(),
             score, ", ".join(skills or []), status, reason, now()))
        self.conn.commit()

    def set_status(self, uid: str, status: str, reason: str = "", bump_attempt: bool = False):
        self.conn.execute(
            f"UPDATE jobs SET status=?, reason=?, updated_at=?{', attempts=attempts+1' if bump_attempt else ''} WHERE uid=?",
            (status, reason, now(), uid))
        self.conn.commit()

    def queued(self, retry_needs_you: bool, max_attempts: int) -> list[sqlite3.Row]:
        statuses = ("queued", "needs_you") if retry_needs_you else ("queued",)
        q = f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(statuses))}) AND attempts < ? ORDER BY score DESC"
        return self.conn.execute(q, (*statuses, max_attempts)).fetchall()

    def applied_today(self) -> int:
        day = datetime.now(timezone.utc).date().isoformat()
        return self.conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status='applied' AND substr(updated_at,1,10)=?", (day,)).fetchone()[0]

    def record_run(self, scanned: int, new: int, matched: int, applied: int, needs_you: int, failed: int):
        self.conn.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?)",
                          (now(), scanned, new, matched, applied, needs_you, failed))
        self.conn.commit()

    def counts(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self.conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def recent(self, status: str, limit: int = 30) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM jobs WHERE status=? ORDER BY updated_at DESC LIMIT ?", (status, limit)).fetchall()
