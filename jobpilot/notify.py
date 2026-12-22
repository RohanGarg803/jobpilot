"""Tell you what happened: Telegram (instant, on your phone) and/or email."""
from __future__ import annotations

import html
import logging
import mimetypes
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

import requests

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, cfg: dict):
        tg = cfg.get("telegram") or {}
        em = cfg.get("email") or {}
        self.tg_token = tg.get("bot_token") or ""
        self.tg_chat = str(tg.get("chat_id") or "")
        self.em = em if em.get("smtp_user") and em.get("smtp_password") and em.get("to") else None
        self.console_only = not (self.tg_token and self.tg_chat) and not self.em
        self._email_buffer: list[tuple[str, str | None]] = []

    # ------------------------------------------------------------- messages
    def applied(self, row, score: float, shot: str | None):
        msg = (f"✅ <b>Applied</b>: {_e(row['title'])}\n🏢 {_e(row['company'])} · 📍 {_e(row['location'] or '—')}\n"
               f"🎯 Match {round(score * 100)}%" + (f" · {_e(row['matched_skills'])}" if row['matched_skills'] else "")
               + f"\n🔗 {row['url']}")
        self.send(msg, shot)

    def needs_you(self, row, reason: str, shot: str | None):
        msg = (f"🙋 <b>Needs you</b>: {_e(row['title'])} at {_e(row['company'])}\n"
               f"Why: {_e(reason)}\n👉 Apply here: {row['apply_url']}\n"
               f"<i>Tip: add answers to answers.yaml and I'll retry next run.</i>")
        self.send(msg, shot)

    def summary(self, scanned: int, new: int, matched: int, applied: int, needs: int, failed: int):
        self.send(f"📋 <b>JobPilot run</b>\nScanned {scanned} openings · {new} new · {matched} matched\n"
                  f"✅ {applied} applied · 🙋 {needs} need you · ❌ {failed} failed")

    # -------------------------------------------------------------- transport
    def send(self, text_html: str, image: str | None = None):
        if not os.environ.get("GITHUB_ACTIONS"):  # Actions logs are public on a public repo
            print(_plain(text_html) + "\n")
        if self.tg_token and self.tg_chat:
            self._telegram(text_html, image)
        if self.em:
            self._email_buffer.append((text_html, image))

    def flush(self):
        """Email goes out once per run as a digest (one mail, not twenty)."""
        if not self.em or not self._email_buffer:
            return
        applied = sum("Applied</b>" in t for t, _ in self._email_buffer)
        needs = sum("Needs you" in t for t, _ in self._email_buffer)
        msg = EmailMessage()
        msg["Subject"] = f"JobPilot: {applied} applied, {needs} need you"
        msg["From"] = self.em["smtp_user"]
        msg["To"] = self.em["to"]
        msg.set_content("\n\n".join(_plain(t) for t, _ in self._email_buffer))
        msg.add_alternative("<br><br>".join(t.replace("\n", "<br>") for t, _ in self._email_buffer), subtype="html")
        for _, img in self._email_buffer:
            if img and Path(img).exists():
                ctype = mimetypes.guess_type(img)[0] or "image/png"
                maintype, subtype = ctype.split("/")
                msg.add_attachment(Path(img).read_bytes(), maintype=maintype, subtype=subtype,
                                   filename=Path(img).name)
        try:
            with smtplib.SMTP_SSL(self.em.get("smtp_host", "smtp.gmail.com"), int(self.em.get("smtp_port", 465)),
                                  context=ssl.create_default_context()) as s:
                s.login(self.em["smtp_user"], self.em["smtp_password"])
                s.send_message(msg)
        except Exception as e:
            log.error("email failed: %s", e)
        self._email_buffer.clear()

    def _telegram(self, text_html: str, image: str | None):
        base = f"https://api.telegram.org/bot{self.tg_token}"
        try:
            if image and Path(image).exists() and Path(image).stat().st_size < 9_000_000:
                with open(image, "rb") as f:
                    r = requests.post(f"{base}/sendDocument", timeout=30,
                                      data={"chat_id": self.tg_chat, "caption": text_html[:1000], "parse_mode": "HTML"},
                                      files={"document": (Path(image).name, f, "image/png")})
            else:
                r = requests.post(f"{base}/sendMessage", timeout=30, data={
                    "chat_id": self.tg_chat, "text": text_html, "parse_mode": "HTML",
                    "disable_web_page_preview": "true"})
            if not r.ok:
                log.error("telegram %s: %s", r.status_code, r.text[:200])
        except requests.RequestException as e:
            log.error("telegram failed: %s", e)


def _e(s) -> str:
    return html.escape(str(s or ""))


def _plain(s: str) -> str:
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", s))
