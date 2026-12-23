"""Export the application log as an encrypted JSON file for the dashboard website (docs/index.html).

The site is public (GitHub Pages), so the data is encrypted with AES-256-GCM using a key derived from
the dashboard password (PBKDF2-SHA256). The page asks for the password and decrypts in the browser.
"""
from __future__ import annotations

import base64
import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .db import DB

ITERATIONS = 250_000


def _rows(db: DB, sql: str, *args) -> list[dict]:
    return [dict(r) for r in db.conn.execute(sql, args).fetchall()]


def build(cfg: dict, db: DB) -> dict:
    job_cols = "uid, company, title, location, url, apply_url, score, matched_skills, status, reason, updated_at, first_seen"
    counts = db.counts()
    runs = _rows(db, "SELECT * FROM runs ORDER BY at DESC LIMIT 120")
    skipped = Counter()
    for (reason,) in db.conn.execute("SELECT reason FROM jobs WHERE status='skipped'"):
        r = re.sub(r"\d+%", "N%", reason or "other")
        r = re.sub(r"^location: .*", "location outside India", r)
        r = re.sub(r"^for .* batch$", "for a different batch", r)
        r = re.sub(r"^asks for \d+\+ years.*", "asks for experience", r)
        r = re.sub(r"^low match .*", "low resume match", r)
        r = re.sub(r"^title doesn't look like a CS role$", "not a CS/engineering role", r)
        r = re.sub(r"^full-time \(only internships wanted\)$", "full-time role", r)
        skipped[r] += 1
    today = datetime.now(timezone.utc).date()
    per_day = {(today - timedelta(days=i)).isoformat(): 0 for i in range(29, -1, -1)}
    for (d,) in db.conn.execute("SELECT substr(updated_at,1,10) FROM jobs WHERE status='applied'"):
        if d in per_day:
            per_day[d] += 1
    companies = cfg.get("companies") or {}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "name": f"{cfg.get('profile', {}).get('first_name', '')} {cfg.get('profile', {}).get('last_name', '')}".strip(),
        "repo": os.environ.get("GITHUB_REPOSITORY", "RohanGarg803/jobpilot"),
        "counts": counts,
        "companies": sum(len(v or []) for v in companies.values()),
        "filters": {k: cfg.get("filters", {}).get(k) for k in ("job_types", "min_match", "graduation_year")},
        "daily_limit": cfg.get("apply", {}).get("daily_limit"),
        "runs": runs,
        "applied_per_day": [{"date": k, "n": v} for k, v in per_day.items()],
        "skip_reasons": skipped.most_common(8),
        "applied": _rows(db, f"SELECT {job_cols} FROM jobs WHERE status='applied' ORDER BY updated_at DESC LIMIT 300"),
        "needs_you": _rows(db, f"SELECT {job_cols} FROM jobs WHERE status='needs_you' ORDER BY updated_at DESC LIMIT 100"),
        "queued": _rows(db, f"SELECT {job_cols} FROM jobs WHERE status='queued' ORDER BY score DESC LIMIT 100"),
        "recent_matches": _rows(db, f"SELECT {job_cols} FROM jobs WHERE score IS NOT NULL ORDER BY first_seen DESC LIMIT 40"),
    }


def encrypt(payload: dict, password: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS).derive(password.encode())
    ct = AESGCM(key).encrypt(iv, json.dumps(payload, separators=(",", ":")).encode(), None)
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITERATIONS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def export(cfg: dict, db: DB, password: str, out: str | None = None) -> str:
    out = out or str(Path(cfg["_root"]) / "docs" / "data.enc.json")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(encrypt(build(cfg, db), password)))
    return out
