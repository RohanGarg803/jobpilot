"""JobPilot command line.

  python -m jobpilot run            scan every board, apply to new matches, notify you   (what the scheduler runs)
  python -m jobpilot scan           scan + score only, no applying
  python -m jobpilot try <url>      fill one application form in a visible browser, without submitting
  python -m jobpilot status         what has been applied to / needs you
  python -m jobpilot verify         check every company in companies.yaml still has a live board
  python -m jobpilot test-notify    send a test Telegram/WhatsApp/email message
  python -m jobpilot dashboard      rebuild the encrypted data file for the dashboard website
"""
from __future__ import annotations

import argparse
import os
import logging
import sys

from . import config as cfgmod
from .answers import Answerer
from .db import DB
from .filters import INDIA, evaluate
from .notify import Notifier
from .resume import read_resume, score
from .sources import fetch_all, verify

log = logging.getLogger("jobpilot")


def _answerer(cfg) -> Answerer:
    return Answerer(cfg.get("profile", {}), cfg.get("answers", []), cfg.get("cover_letter", ""))


def scan(cfg, db: DB) -> dict:
    resume_text = read_resume(cfg["paths"]["resume"])
    flt = cfg.get("filters", {})
    min_match = float(flt.get("min_match", 0.3))
    jobs = fetch_all(cfg["companies"])
    live = {j.uid for j in jobs}
    fetched_companies = {(j.source, j.company) for j in jobs}

    new = matched = 0
    for job in jobs:
        if db.known(job.uid):
            continue
        new += 1
        ok, why = evaluate(job, flt)
        if not ok:
            db.add(job, "skipped", why)
            continue
        s, skills = score(f"{job.title}\n{job.title}\n{job.description}", resume_text)
        if s < min_match:
            db.add(job, "skipped", f"low match {s:.0%}", s, skills)
            continue
        db.add(job, "queued", "", s, skills)
        matched += 1
        log.info("MATCH %3.0f%%  %s — %s (%s)", s * 100, job.company_name, job.title, job.location)

    # postings that disappeared before we got to them
    for row in db.queued(retry_needs_you=True, max_attempts=99):
        src, comp, _ = row["uid"].split(":", 2)
        if (src, comp) in fetched_companies and row["uid"] not in live:
            db.set_status(row["uid"], "closed", "posting removed")
    return {"scanned": len(jobs), "new": new, "matched": matched}


def apply_queue(cfg, db: DB, notifier: Notifier, dry_run: bool = False) -> dict:
    from .applier import Applier

    a = cfg.get("apply", {})
    cap = int(a.get("daily_limit", 15)) - db.applied_today()
    stats = {"applied": 0, "needs_you": 0, "failed": 0}
    if not a.get("enabled", True):
        log.info("auto-apply disabled in config; only notifying matches")
        for row in db.queued(False, 99):
            notifier.needs_you(row, "new match (auto-apply is off)", None)
            db.set_status(row["uid"], "needs_you", "auto-apply off")
            stats["needs_you"] += 1
        return stats
    if cap <= 0:
        log.info("daily limit reached")
        return stats
    rows = db.queued(retry_needs_you=bool(a.get("retry_needs_you", True)), max_attempts=int(a.get("max_attempts", 3)))
    rows = [r for r in rows if r["source"] in set(a.get("sources", ["greenhouse", "lever", "ashby"]))]
    # priority: internships in an Indian city first, then remote ones; best resume match first within each
    rows = sorted(rows, key=lambda r: (not INDIA.search(r["location"] or ""), -(r["score"] or 0)))[:cap]
    if not rows:
        return stats

    answerer = _answerer(cfg)
    with Applier(answerer, cfg["paths"]["resume"], cfg["paths"]["screenshots"],
                 headless=bool(a.get("headless", True)), dry_run=dry_run or bool(a.get("dry_run", False))) as ap:
        for row in rows:
            ctx = {"company": row["company"], "role": row["title"],
                   "skills": row["matched_skills"] or "software development"}
            log.info("applying: %s — %s", row["company"], row["title"])
            res = ap.apply(row["apply_url"], ctx, row["uid"])
            prev_reason = row["reason"]
            db.set_status(row["uid"], res.status if res.status != "dry_run" else "queued", res.reason, bump_attempt=True)
            if res.status == "applied":
                stats["applied"] += 1
                notifier.applied(row, row["score"] or 0, res.screenshot)
            elif res.status == "needs_you":
                stats["needs_you"] += 1
                if res.reason != prev_reason:  # don't nag about the same thing every run
                    notifier.needs_you(row, res.reason, res.screenshot)
            elif res.status == "dry_run":
                notifier.send(f"🧪 Dry run filled: {row['title']} at {row['company']}", res.screenshot)
            elif res.status == "failed":
                stats["failed"] += 1
            # closed: silent
    return stats


def cmd_run(cfg, args):
    db, notifier = DB(cfg["paths"]["database"]), Notifier(cfg.get("notify", {}))
    s = scan(cfg, db)
    st = apply_queue(cfg, db, notifier, dry_run=args.dry_run)
    db.record_run(s["scanned"], s["new"], s["matched"], st["applied"], st["needs_you"], st["failed"])
    _export_dashboard(cfg, db)
    print(f"scanned {s['scanned']} · new {s['new']} · matched {s['matched']} · applied {st['applied']} · "
          f"needs you {st['needs_you']} · failed {st['failed']}")
    if s["matched"] or any(st.values()) or cfg.get("notify", {}).get("summary_every_run", False):
        notifier.dashboard_url = cfg.get("dashboard_url", "")
        notifier.summary(s["scanned"], s["new"], s["matched"], st["applied"], st["needs_you"], st["failed"])
    notifier.flush()


def _export_dashboard(cfg, db: DB):
    password = os.environ.get("DASHBOARD_PASSWORD") or os.environ.get("RESUME_KEY")
    if not password:
        log.info("no DASHBOARD_PASSWORD/RESUME_KEY set; dashboard data not exported")
        return
    from .dashboard import export
    export(cfg, db, password)


def cmd_dashboard(cfg, args):
    db = DB(cfg["paths"]["database"])
    if not (os.environ.get("DASHBOARD_PASSWORD") or os.environ.get("RESUME_KEY")):
        sys.exit("set DASHBOARD_PASSWORD (or RESUME_KEY) first")
    _export_dashboard(cfg, db)
    print("wrote docs/data.enc.json")


def cmd_scan(cfg, args):
    db = DB(cfg["paths"]["database"])
    s = scan(cfg, db)
    print(f"scanned {s['scanned']} · new {s['new']} · matched {s['matched']}")
    for r in db.queued(True, 99)[:40]:
        print(f"  {r['score'] * 100:3.0f}%  {r['company']:<22} {r['title'][:60]:<60} {r['location'][:30]}")


def cmd_try(cfg, args):
    from .applier import Applier
    with Applier(_answerer(cfg), cfg["paths"]["resume"], cfg["paths"]["screenshots"],
                 headless=args.headless, dry_run=not args.submit, slow_mo=150) as ap:
        res = ap.apply(args.url, {"company": args.company or "the company", "role": args.role or "this role",
                                  "skills": "Python, machine learning"}, "try")
    print(f"{res.status}: {res.reason}\nscreenshot: {res.screenshot}")
    for u in res.unanswered:
        print("  unanswered:", u)


def cmd_status(cfg, args):
    db = DB(cfg["paths"]["database"])
    print(" · ".join(f"{k}: {v}" for k, v in sorted(db.counts().items())))
    for status, title in (("applied", "Applied"), ("needs_you", "Needs you"), ("queued", "Queued")):
        rows = db.recent(status, 25)
        if rows:
            print(f"\n{title}:")
            for r in rows:
                print(f"  {r['updated_at'][:16]}  {r['company']:<20} {r['title'][:55]:<55}  {r['reason'][:60]}")


def cmd_verify(cfg, args):
    for source, rows in verify(cfg["companies"]).items():
        for token, n in rows:
            print(f"{source:<10} {token:<28} {'NOT FOUND — remove or fix' if n is None else f'{n} openings'}")


def cmd_test_notify(cfg, args):
    n = Notifier(cfg.get("notify", {}))
    if n.console_only:
        print("No WhatsApp, Telegram or email configured: add the secrets first.")
    else:
        print("Sending test to:", ", ".join(x for x, on in (("WhatsApp", n.wa_phone and n.wa_key),
              ("Telegram", n.tg_token and n.tg_chat), ("email", n.em)) if on))
    n._wa_buffer.append("👋 *JobPilot test*: WhatsApp alerts are working.")
    n.send("👋 <b>JobPilot test</b> — notifications are working.")
    n.flush()


def main(argv=None):
    p = argparse.ArgumentParser(prog="jobpilot", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-c", "--config", default="config.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--dry-run", action="store_true", help="fill forms but never submit")
    sub.add_parser("scan")
    t = sub.add_parser("try"); t.add_argument("url"); t.add_argument("--submit", action="store_true")
    t.add_argument("--headless", action="store_true"); t.add_argument("--company"); t.add_argument("--role")
    sub.add_parser("status"); sub.add_parser("verify"); sub.add_parser("test-notify"); sub.add_parser("dashboard")
    args = p.parse_args(argv)
    quiet = bool(os.environ.get("GITHUB_ACTIONS")) and not args.verbose  # public logs: no job details
    logging.basicConfig(level=logging.DEBUG if args.verbose else (logging.WARNING if quiet else logging.INFO),
                        format="%(asctime)s %(levelname)-5s %(message)s", datefmt="%H:%M:%S")
    cfg = cfgmod.load(args.config)
    {"run": cmd_run, "scan": cmd_scan, "try": cmd_try, "status": cmd_status, "verify": cmd_verify,
     "test-notify": cmd_test_notify, "dashboard": cmd_dashboard}[args.cmd](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
