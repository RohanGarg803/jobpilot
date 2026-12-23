"""Tell you what happened: Telegram (instant, on your phone) and/or email."""
from __future__ import annotations

import html
import logging
import mimetypes
import os
import re
import time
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
        wa = cfg.get("whatsapp") or {}
        self.wa_phone = re.sub(r"[^\d+]", "", str(wa.get("phone") or ""))
        self.wa_key = str(wa.get("apikey") or "")
        self.console_only = not (self.tg_token and self.tg_chat) and not self.em and not (self.wa_phone and self.wa_key)
        self.dashboard_url = ""
        self._email_buffer: list[tuple[str, str | None]] = []
        self._wa_buffer: list[str] = []

    # ------------------------------------------------------------- messages
    def applied(self, row, score: float, shot: str | None):
        self._wa_buffer.append(f"✅ *Applied*: {row['title']}\n🏢 {row['company']} · 📍 {row['location'] or '—'}\n"
                               f"🎯 Match {round(score * 100)}%\n🔗 {row['url']}")
        msg = (f"✅ <b>Applied</b>: {_e(row['title'])}\n🏢 {_e(row['company'])} · 📍 {_e(row['location'] or '—')}\n"
               f"🎯 Match {round(score * 100)}%" + (f" · {_e(row['matched_skills'])}" if row['matched_skills'] else "")
               + f"\n🔗 {row['url']}")
        self.send(msg, shot)

    def needs_you(self, row, reason: str, shot: str | None):
        self._wa_buffer.append(f"🙋 *Needs you*: {row['title']} at {row['company']}\nWhy: {reason}\n👉 {row['apply_url']}")
        msg = (f"🙋 <b>Needs you</b>: {_e(row['title'])} at {_e(row['company'])}\n"
               f"Why: {_e(reason)}\n👉 Apply here: {row['apply_url']}\n"
               f"<i>Tip: add answers to answers.yaml and I'll retry next run.</i>")
        self.send(msg, shot)

    def summary(self, scanned: int, new: int, matched: int, applied: int, needs: int, failed: int):
        self._wa_buffer.append(f"📋 *JobPilot*: scanned {scanned} openings, {matched} new matches\n"
                               f"✅ {applied} applied · 🙋 {needs} need you"
                               + (f"\n📊 {self.dashboard_url}" if self.dashboard_url else ""))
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
        self._flush_whatsapp()
        self._flush_email()

    def _flush_whatsapp(self):
        """CallMeBot is a free shared service: send each alert, but fold big batches into one message."""
        if not (self.wa_phone and self.wa_key) or not self._wa_buffer:
            self._wa_buffer.clear()
            return
        msgs = self._wa_buffer if len(self._wa_buffer) <= 5 else ["\n\n".join(self._wa_buffer)[:3500]]
        for i, text in enumerate(msgs):
            if i:
                time.sleep(4)
            try:
                r = requests.get("https://api.callmebot.com/whatsapp.php", timeout=40,
                                 params={"phone": self.wa_phone, "apikey": self.wa_key, "text": text})
                if not r.ok or "error" in r.text.lower()[:300]:
                    log.error("whatsapp %s: %s", r.status_code, re.sub(r"<[^>]+>", " ", r.text)[:200])
            except requests.RequestException as e:
                log.error("whatsapp failed: %s", e)
        self._wa_buffer.clear()

    def _flush_email(self):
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
    return html.unescape(re.sub(r"<[^>]+>", "", s))
