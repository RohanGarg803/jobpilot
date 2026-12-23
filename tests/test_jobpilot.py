"""Offline tests: filters, scoring, and the form filler against mock Lever/Greenhouse pages."""
import functools
import http.server
import shutil
import threading
from pathlib import Path

import pytest

from jobpilot import filters, resume
from jobpilot.answers import Answerer, best_option
from jobpilot.config import load_yaml
from jobpilot.models import Job

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures"
FLT = {"job_types": ["internship"], "graduation_year": 2028, "max_years_experience": 1, "allow_remote": True}


def job(title, loc="Bengaluru", desc="", etype="", **kw):
    return Job("lever", "acme", title.lower().replace(" ", "-"), title, loc, "u", "a", desc, etype, **kw)


# ----------------------------------------------------------------------------------------------- filters
@pytest.mark.parametrize("title,loc,desc,ok", [
    ("Software Engineering Intern", "Bengaluru", "", True),
    ("SDE Intern - Summer 2027", "Gurugram, India", "", True),
    ("Machine Learning Intern", "Remote - India", "", True),
    ("Data Science Internship", "Pune", "", True),
    ("Senior Software Engineer", "Bengaluru", "", False),
    ("Software Engineering Intern", "San Francisco, CA", "", False),
    ("Business Development Intern", "Mumbai", "", False),
    ("Collections Strategy Intern", "Bengaluru", "", False),
    ("Software Engineer Intern", "Hyderabad", "Open to 2025 and 2026 batch only", False),
    ("Software Engineer Intern", "Hyderabad", "Eligibility: 2027/2028 graduates", True),
    ("Backend Intern", "Noida", "Requires 3+ years of experience in Go", False),
    ("Associate Software Engineer", "Bengaluru", "", False),  # full-time, internships only by default
])
def test_filters(title, loc, desc, ok):
    assert filters.evaluate(job(title, loc, desc), FLT)[0] is ok


def test_fulltime_when_enabled():
    cfg = {**FLT, "job_types": ["internship", "fulltime"]}
    assert filters.evaluate(job("Associate Software Engineer", desc="0-1 years of experience"), cfg)[0]
    assert filters.evaluate(job("Software Engineer I"), cfg)[0]
    assert not filters.evaluate(job("Software Engineer II"), cfg)[0]
    assert not filters.evaluate(job("Software Engineer", desc="2+ years of professional experience"), cfg)[0]


def test_years_and_batch_parsing():
    assert filters.min_years_required("We need 0-1 years of experience") == 0
    assert filters.min_years_required("Minimum 2 years of relevant experience") == 2
    assert filters.min_years_required("no years here") is None
    assert filters.batch_years("open for 2025/2026 batch") == {2025, 2026}


# ------------------------------------------------------------------------------------------------ resume
def test_score_prefers_relevant_jobs(sample_resume):
    text = resume.read_resume(str(sample_resume))
    ml, _ = resume.score("ML Intern. Python, PyTorch, deep learning, EEG signal processing, scikit-learn.", text)
    ios, _ = resume.score("iOS Intern. Swift, SwiftUI, Xcode, Objective-C, UIKit.", text)
    assert ml > 0.5 > ios


# ------------------------------------------------------------------------------------------------ answers
def test_answers_and_options():
    cfg = load_yaml(ROOT / "config.yaml")
    a = Answerer(cfg["profile"], load_yaml(ROOT / "answers.yaml")["answers"], cfg["cover_letter"])
    assert a.answer("First Name*") == "Rohan"
    assert a.answer("Will you now or in the future require visa sponsorship?") == "No"
    assert a.answer("How did you hear about us?") == "Company careers page"
    assert a.answer("Describe a project you are proud of") is None
    assert "Acme" in a.answer("Cover Letter", {"company": "Acme", "role": "Intern", "skills": "python"})
    assert best_option("No", ["Select...", "Yes", "No"]) == 2
    assert best_option("Company careers page", ["LinkedIn", "Careers page / website", "Friend"]) == 1


# ------------------------------------------------------------------------------------- browser form tests
@pytest.fixture(scope="session")
def sample_resume(tmp_path_factory):
    from playwright.sync_api import sync_playwright
    out = tmp_path_factory.mktemp("cv") / "resume.pdf"
    html = """<h1>Anoushka Shridhar</h1><p>B.E. Computer Engineering, Thapar Institute (2028)</p>
    <h2>Skills</h2><p>Python, Java, C++, SQL, MySQL, PyTorch, TensorFlow, scikit-learn, pandas, NumPy, Spring Boot,
    React, Git, Linux, Docker, machine learning, deep learning, signal processing, EEG</p>
    <h2>Projects</h2><ul><li>EEG speech decoding with deep learning (IEEE EMBC target)</li>
    <li>Graph neural network node classification on Cora</li><li>Predictive maintenance on NASA C-MAPSS</li>
    <li>SmartBudget: Spring Boot budget tracker with MySQL</li><li>IPO listing-gain prediction with ML</li></ul>"""
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(); pg.set_content(html); pg.pdf(path=str(out)); b.close()
    return out


@pytest.fixture(scope="session")
def server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def applier(sample_resume, tmp_path):
    from jobpilot.applier import Applier
    cfg = load_yaml(ROOT / "config.yaml")
    cfg["profile"].update(email="anoushka@example.com", phone="+91 9876543210")
    ans = Answerer(cfg["profile"], load_yaml(ROOT / "answers.yaml")["answers"], cfg["cover_letter"])
    with Applier(ans, str(sample_resume), str(tmp_path)) as ap:
        yield ap


CTX = {"company": "CRED", "role": "Software Engineering Intern", "skills": "python, sql"}


def test_lever_form_submits(applier, server):
    res = applier.apply(f"{server}/lever_apply.html", CTX, "lever")
    assert res.status == "applied", res.reason
    assert Path(res.screenshot).exists()


def test_greenhouse_unknown_question_goes_to_user(applier, server):
    res = applier.apply(f"{server}/greenhouse_job.html", CTX, "gh")
    assert res.status == "needs_you"
    assert any("project you are proud of" in u for u in res.unanswered)
    assert not any("sponsorship" in u for u in res.unanswered)


def test_greenhouse_submits_once_answer_added(applier, server):
    applier.ans.bank.insert(0, (__import__("re").compile("project you are proud of", 2), "EEG speech decoding."))
    res = applier.apply(f"{server}/greenhouse_job.html", CTX, "gh2")
    assert res.status == "applied", res.reason


def test_dry_run_never_submits(applier, server):
    applier.dry_run = True
    res = applier.apply(f"{server}/lever_apply.html", CTX, "dry")
    assert res.status == "dry_run"


def test_closed_posting(applier, server):
    res = applier.apply(f"{server}/does_not_exist.html", CTX, "gone")
    assert res.status in ("closed", "needs_you")


# ------------------------------------------------------------------------------------------ whole pipeline
def test_full_run(tmp_path, sample_resume, server, monkeypatch, capsys):
    import jobpilot.__main__ as cli
    from jobpilot.db import DB
    for f in ("config.yaml", "answers.yaml", "companies.yaml"):
        shutil.copy(ROOT / f, tmp_path / f)
    shutil.copy(sample_resume, tmp_path / "resume.pdf")
    monkeypatch.setenv("MY_EMAIL", "anoushka@example.com")
    monkeypatch.setenv("MY_PHONE", "+91 9876543210")
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GMAIL_USER", "GMAIL_APP_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    ml = "Python, PyTorch, deep learning, machine learning, SQL, pandas, scikit-learn."
    board = [
        Job("lever", "cred", "1", "Machine Learning Intern", "Bengaluru", "u1", f"{server}/lever_apply.html", ml),
        Job("greenhouse", "postman", "2", "Software Engineering Intern", "Bengaluru, India", "u2",
            f"{server}/greenhouse_job.html", ml),
        Job("lever", "cred", "3", "Senior Backend Engineer", "Bengaluru", "u3", "x", ml),
        Job("lever", "cred", "4", "iOS Intern", "Pune", "u4", "x", "Swift, SwiftUI, UIKit, Objective-C, Xcode"),
    ]
    monkeypatch.setattr(cli, "fetch_all", lambda companies: board)
    cli.main(["-c", str(tmp_path / "config.yaml"), "run"])
    db = DB(str(tmp_path / "data/jobpilot.db"))
    st = {r["uid"].split(":")[-1]: r["status"] for r in db.conn.execute("SELECT uid,status FROM jobs")}
    assert st == {"1": "applied", "2": "needs_you", "3": "skipped", "4": "skipped"}, st
    out = capsys.readouterr().out
    assert "Applied" in out and "Needs you" in out and "project you are proud of" in out

    # second run: nothing is applied twice, and the same "needs you" isn't re-sent
    cli.main(["-c", str(tmp_path / "config.yaml"), "run"])
    out2 = capsys.readouterr().out
    assert "Applied:" not in out2 and "Needs you" not in out2


def test_vague_location_uses_description():
    j = job("Software Engineer Intern", loc="Hybrid", desc="This role is based in our Bengaluru office.")
    assert filters.evaluate(j, FLT)[0]
    assert not filters.evaluate(job("Software Engineer Intern", loc="In-Office", desc="Join us in Austin, TX."), FLT)[0]


def test_remote_us_roles_rejected():
    j = job("Software Engineer Intern", loc="San Francisco, California, New York, New York", remote=True,
            desc="We have offices worldwide including India.")
    assert not filters.evaluate(j, FLT)[0]
    assert filters.evaluate(job("ML Intern", loc="Remote - APAC"), FLT)[0]
    assert not filters.evaluate(job("ML Intern", loc="Remote - USA"), FLT)[0]


# --------------------------------------------------------------------------------------- dashboard + WhatsApp
def test_dashboard_roundtrip(tmp_path):
    import base64, json
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from jobpilot.dashboard import encrypt
    blob = encrypt({"hello": "world"}, "pw")
    b = lambda k: base64.b64decode(blob[k])
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b("salt"), iterations=blob["iter"]).derive(b"pw")
    assert json.loads(AESGCM(key).decrypt(b("iv"), b("ct"), None)) == {"hello": "world"}


def test_whatsapp_batches(monkeypatch):
    from jobpilot import notify
    sent = []
    monkeypatch.setattr(notify.requests, "get", lambda url, params, timeout: sent.append(params) or type("R", (), {"ok": True, "text": "Message queued"})())
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    n = notify.Notifier({"whatsapp": {"phone": "+91 98765 43210", "apikey": "123"}})
    row = {"title": "ML Intern", "company": "Sarvam", "location": "Bengaluru", "url": "u", "apply_url": "a", "matched_skills": ""}
    n.applied(row, 0.8, None); n.summary(10, 5, 1, 1, 0, 0); n.flush()
    assert len(sent) == 2 and sent[0]["phone"] == "+919876543210" and "ML Intern" in sent[0]["text"]
    for _ in range(8):
        n.applied(row, 0.8, None)
    n.flush()
    assert len(sent) == 3  # more than 5 alerts fold into one message
