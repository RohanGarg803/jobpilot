"""Open an application form in a headless browser, fill it from your profile, upload the resume, submit.

Works by reading every visible field's label, so the same code handles Greenhouse, Lever and Ashby
forms (and most simple career pages). If a required question has no answer, or a CAPTCHA / email
code blocks the submit, nothing is sent and the job is handed back to you with the reason.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright

from .answers import CONSENT, Answerer, best_option

log = logging.getLogger(__name__)

SUCCESS = re.compile(
    r"thank(s| you)( so much)? for (applying|your (application|interest))|application (has been |was )?"
    r"(submitted|received|sent)|we('ve| have) received your application|successfully (submitted|applied)|"
    r"you('ve| have) (successfully )?applied", re.I)
CLOSED = re.compile(
    r"no longer (accepting|available|open)|job (is )?(not found|closed)|position (has been )?(filled|closed)|"
    r"page (you('re| are) looking for )?(can't|cannot|could not) be found|404", re.I)
EMAIL_CODE = re.compile(r"(security|verification|confirmation) code|code (was |has been )?sent to your email", re.I)

# JS: tag every fillable control and describe it (label, type, required, options, group question).
SCAN_JS = r"""
() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return (r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none') ||
           (el.type === 'file') || (el.type === 'radio' || el.type === 'checkbox'); };
  const txt = n => (n && (n.innerText || n.textContent) || '').replace(/\s+/g, ' ').trim();
  const containerOf = el => el.closest('.application-question, fieldset, .field, [class*="question"], ' +
     '[class*="Question"], [class*="field-wrapper"], [class*="_fieldEntry"], .form-group, li');
  const QSEL = '.application-question, fieldset, .field, [class*="question"], [class*="Question"], ' +
               '[class*="field-wrapper"], [class*="_fieldEntry"], .form-group, li';
  const questionOf = el => {
    for (let c = el.parentElement; c && c !== document.body; c = c.parentElement) {
      if (!c.matches(QSEL)) continue;
      const cands = [...c.querySelectorAll('legend, .application-label, [class*="label"]:not(input), label')]
        .filter(l => !l.contains(el) && !l.querySelector('input, select, textarea'));
      if (cands.length) return txt(cands[0]);
    }
    return '';
  };
  const labelOf = el => {
    let t = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = txt(l); }
    if (!t && el.getAttribute('aria-label')) t = el.getAttribute('aria-label');
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => txt(document.getElementById(i))).join(' ');
    if (!t) { const l = el.closest('label'); if (l) t = txt(l); }
    if (!t) t = questionOf(el);
    if (!t) t = el.placeholder || el.name || '';
    return t.trim();
  };
  const out = []; let n = 0;
  document.querySelectorAll('input, textarea, select').forEach(el => {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type) || el.disabled) return;
    if (!vis(el)) return;
    const id = 'jp' + (n++); el.setAttribute('data-jp', id);
    const c = el.type === 'radio' || el.type === 'checkbox'
      ? (el.closest('.application-question, fieldset, [class*="question"], .field') || containerOf(el)) : containerOf(el);
    const required = !!(el.required || el.getAttribute('aria-required') === 'true' ||
       (c && /\*|✱|required/i.test(txt(c.querySelector('label, legend, .application-label')) || '')) ||
       /[*✱]\s*$/.test(labelOf(el)));
    const d = { id, tag: el.tagName.toLowerCase(), type, name: el.name || '', elid: el.id || '',
      label: labelOf(el), question: questionOf(el), required, value: el.value || '',
      role: el.getAttribute('role') || '', checked: !!el.checked,
      placeholder: el.placeholder || '' };
    if (c && c.querySelector('[class*="single-value"], [class*="multi-value"]') && !d.value) d.value = 'selected';
    if (el.tagName === 'SELECT') d.options = [...el.options].map(o => txt(o));
    out.push(d);
  });
  return out;
}
"""


@dataclass
class Result:
    status: str                 # applied | needs_you | failed | closed | dry_run
    reason: str = ""
    screenshot: str = ""
    unanswered: list[str] = field(default_factory=list)


class Applier:
    def __init__(self, answerer: Answerer, resume_path: str, screens_dir: str = "data/screens",
                 headless: bool = True, dry_run: bool = False, slow_mo: int = 0):
        self.ans = answerer
        self.resume = str(Path(resume_path).resolve())
        self.screens = Path(screens_dir)
        self.screens.mkdir(parents=True, exist_ok=True)
        self.headless, self.dry_run, self.slow_mo = headless, dry_run, slow_mo
        self._pw = self._browser = None

    def __enter__(self):
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless, slow_mo=self.slow_mo,
                                                 args=["--disable-blink-features=AutomationControlled"])
        return self

    def __exit__(self, *a):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    # ------------------------------------------------------------------ public
    def apply(self, apply_url: str, ctx: dict, uid: str = "job") -> Result:
        ctxt = self._browser.new_context(
            viewport={"width": 1280, "height": 1800}, locale="en-IN", timezone_id="Asia/Kolkata",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36")
        page = ctxt.new_page()
        shot = str(self.screens / (re.sub(r"[^a-zA-Z0-9_-]+", "_", uid)[:80] + ".png"))
        try:
            return self._apply(page, apply_url, ctx, shot)
        except PWTimeout as e:
            self._shot(page, shot)
            return Result("failed", f"timed out: {str(e).splitlines()[0][:150]}", shot)
        except Exception as e:  # never let one form kill the run
            log.exception("apply crashed")
            self._shot(page, shot)
            return Result("failed", f"error: {type(e).__name__}: {str(e)[:150]}", shot)
        finally:
            ctxt.close()

    # ----------------------------------------------------------------- private
    def _apply(self, page: Page, url: str, ctx: dict, shot: str) -> Result:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        self._settle(page)
        if (resp and resp.status == 404) or CLOSED.search(page.title() + " " + self._body(page)[:3000]):
            if not self._has_form(page):
                return Result("closed", "posting closed")
        if not self._has_form(page):
            self._click_apply_button(page)
        if not self._has_form(page):
            self._shot(page, shot)
            return Result("needs_you", "couldn't find the application form", shot)

        self._upload_resume(page)
        self._fill_all(page, ctx)
        # second pass: answers can reveal follow-up questions, and it reports what is still empty
        unanswered = self._fill_all(page, ctx)
        self._shot(page, shot)

        if unanswered:
            return Result("needs_you", "unanswered required questions: " + "; ".join(unanswered[:6]), shot, unanswered)
        if self.dry_run:
            return Result("dry_run", "form filled, not submitted (dry run)", shot)

        before = page.url
        if not self._click_submit(page):
            return Result("needs_you", "couldn't find the submit button", shot)
        return self._wait_outcome(page, before, shot)

    def _settle(self, page: Page, ms: int = 1500):
        try:
            page.wait_for_load_state("networkidle", timeout=12000)
        except PWTimeout:
            pass
        page.wait_for_timeout(ms)

    @staticmethod
    def _body(page: Page) -> str:
        try:
            return page.inner_text("body", timeout=5000)
        except Exception:
            return ""

    @staticmethod
    def _shot(page: Page, path: str):
        try:
            page.screenshot(path=path, full_page=True, timeout=15000)
        except Exception:
            pass

    @staticmethod
    def _has_form(page: Page) -> bool:
        return page.locator("input[type=file], input[name*=email i], input[type=email], input[id*=email i]").count() > 0

    def _click_apply_button(self, page: Page):
        for sel in ["a:has-text('Apply for this job')", "button:has-text('Apply for this job')",
                    "a:has-text('Apply now')", "button:has-text('Apply now')", "a:has-text('Apply')",
                    "button:has-text('Apply')", "[data-testid*=apply i]"]:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                try:
                    loc.click(timeout=5000)
                    self._settle(page)
                    if self._has_form(page):
                        return
                except Exception:
                    continue

    def _upload_resume(self, page: Page):
        files = page.locator("input[type=file]")
        n = files.count()
        if not n:
            return
        target = None
        for i in range(n):
            f = files.nth(i)
            meta = " ".join(filter(None, [f.get_attribute("name"), f.get_attribute("id"),
                                          f.get_attribute("aria-label"), f.get_attribute("data-qa")])).lower()
            if re.search(r"resume|cv", meta):
                target = f
                break
        if target is None:
            # pick the first file input that isn't clearly for a cover letter / photo
            for i in range(n):
                meta = (files.nth(i).get_attribute("name") or "") + (files.nth(i).get_attribute("id") or "")
                if not re.search(r"cover|photo|image|avatar", meta, re.I):
                    target = files.nth(i)
                    break
        if target is not None:
            target.set_input_files(self.resume)
            page.wait_for_timeout(3500)  # Lever/Ashby parse the resume and autofill

    def _scan(self, page: Page) -> list[dict]:
        return page.evaluate(SCAN_JS)

    def _fill_all(self, page: Page, ctx: dict) -> list[str]:
        fields = self._scan(page)
        unanswered: list[str] = []
        radio_groups: dict[str, list[dict]] = {}
        check_groups: dict[str, list[dict]] = {}
        for f in fields:
            if f["type"] == "radio":
                radio_groups.setdefault(f["name"] or f["question"], []).append(f)
                continue
            if f["type"] == "checkbox":
                check_groups.setdefault(f["name"] or f["question"], []).append(f)
                continue
            if f["type"] == "file":
                continue
            loc = page.locator(f'[data-jp="{f["id"]}"]')
            label = f["label"] or f["question"]
            ans = self.ans.answer(label, ctx)
            for alt in (f["question"], f["placeholder"]):
                if ans is None and alt and alt != label:
                    ans = self.ans.answer(alt, ctx)
            if ans is None:
                if f["required"] and not f["value"]:
                    unanswered.append(_short(label))
                continue
            try:
                if f["tag"] == "select":
                    idx = best_option(ans, f.get("options", []))
                    if idx is None:
                        if f["required"]:
                            unanswered.append(f"{_short(label)} (no option matches '{ans}')")
                        continue
                    loc.select_option(index=idx, timeout=5000)
                elif f["role"] == "combobox" or "select__input" in (f["elid"] + f["name"]):
                    if not f["value"]:
                        self._fill_combobox(page, loc, ans)
                else:
                    if f["value"] and f["value"].strip() == ans.strip():
                        continue
                    loc.fill(ans, timeout=5000)
                    if f["type"] in ("tel", "text") and re.search(r"location|city", label, re.I):
                        self._pick_autocomplete(page)
            except Exception as e:
                log.debug("fill failed for %s: %s", label, e)
                if f["required"]:
                    unanswered.append(_short(label))

        for name, group in radio_groups.items():
            if any(g["checked"] for g in group):
                continue
            q = group[0]["question"] or name
            ans = self.ans.answer(q, ctx)
            opts = [g["label"] for g in group]
            idx = best_option(ans, opts) if ans is not None else None
            if idx is None:
                if any(g["required"] for g in group) or "*" in q:
                    unanswered.append(_short(q))
                continue
            page.locator(f'[data-jp="{group[idx]["id"]}"]').check(force=True, timeout=5000)

        for name, group in check_groups.items():
            if len(group) == 1:
                g = group[0]
                if not g["checked"] and (CONSENT.search(g["label"]) and (g["required"] or "*" in g["label"])):
                    page.locator(f'[data-jp="{g["id"]}"]').check(force=True, timeout=5000)
                elif not g["checked"] and g["required"]:
                    ans = self.ans.answer(g["label"], ctx)
                    if ans and ans.lower() in ("yes", "true", "1", "agree"):
                        page.locator(f'[data-jp="{g["id"]}"]').check(force=True, timeout=5000)
                    else:
                        unanswered.append(_short(g["label"]))
                continue
            if any(g["checked"] for g in group):
                continue
            q = group[0]["question"] or name
            ans = self.ans.answer(q, ctx)
            if ans is None:
                if any(g["required"] for g in group):
                    unanswered.append(_short(q))
                continue
            wanted = [a.strip() for a in re.split(r"[;|]", ans) if a.strip()]
            hit = False
            for w in wanted:
                idx = best_option(w, [g["label"] for g in group])
                if idx is not None:
                    page.locator(f'[data-jp="{group[idx]["id"]}"]').check(force=True, timeout=5000)
                    hit = True
            if not hit and any(g["required"] for g in group):
                unanswered.append(_short(q))

        self._answer_yes_no_buttons(page, ctx, unanswered)
        return list(dict.fromkeys(unanswered))

    def _fill_combobox(self, page: Page, loc, ans: str):
        loc.click(timeout=5000)
        loc.fill("", timeout=3000)
        loc.type(ans[:40], delay=30)
        page.wait_for_timeout(700)
        opts = page.locator("[role=option]")
        if opts.count():
            texts = [opts.nth(i).inner_text() for i in range(min(opts.count(), 50))]
            idx = best_option(ans, texts)
            opts.nth(idx if idx is not None else 0).click(timeout=5000)
        else:
            page.keyboard.press("Enter")

    def _pick_autocomplete(self, page: Page):
        page.wait_for_timeout(800)
        opt = page.locator("[role=option], .pac-item, [class*=suggestion] li").first
        if opt.count() and opt.is_visible():
            try:
                opt.click(timeout=3000)
            except Exception:
                pass

    def _answer_yes_no_buttons(self, page: Page, ctx: dict, unanswered: list[str]):
        """Ashby renders yes/no questions as a pair of buttons, not inputs."""
        groups = page.evaluate(r"""() => {
            const out = []; let n = 0;
            document.querySelectorAll('fieldset, [class*="question"], [class*="_fieldEntry"]').forEach(c => {
              const btns = [...c.querySelectorAll(':scope button')].filter(b => /^(yes|no)$/i.test(b.innerText.trim()));
              if (btns.length !== 2 || c.querySelector('input:not([type=hidden]), select, textarea')) return;
              const lab = c.querySelector('label, legend, [class*="label"]');
              const q = (lab ? lab.innerText : c.innerText).replace(/\s+/g, ' ').trim();
              const pressed = btns.some(b => b.getAttribute('aria-pressed') === 'true' || /active|selected/i.test(b.className));
              btns.forEach(b => b.setAttribute('data-jpb', 'b' + (n) + '_' + b.innerText.trim().toLowerCase()));
              out.push({ key: 'b' + (n++), q, pressed });
            });
            return out; }""")
        for g in groups:
            if g["pressed"]:
                continue
            ans = (self.ans.answer(g["q"], ctx) or "").strip().lower()
            if ans.startswith("yes") or ans.startswith("no"):
                page.locator(f'[data-jpb="{g["key"]}_{"yes" if ans.startswith("yes") else "no"}"]').click(timeout=5000)
            elif "*" in g["q"]:
                unanswered.append(_short(g["q"]))

    def _click_submit(self, page: Page) -> bool:
        for sel in ["#btn-submit", "button[type=submit]:has-text('Submit')", "button:has-text('Submit application')",
                    "button:has-text('Submit Application')", "input[type=submit]", "button[type=submit]",
                    "button:has-text('Submit')", "button:has-text('Apply')"]:
            loc = page.locator(sel).last
            if loc.count() and loc.is_visible():
                loc.scroll_into_view_if_needed(timeout=5000)
                loc.click(timeout=10000)
                return True
        return False

    def _wait_outcome(self, page: Page, before_url: str, shot: str) -> Result:
        deadline = time.time() + 30
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            body = self._body(page)
            if SUCCESS.search(body) or re.search(r"/(thanks|thank-you|confirmation|submitted|success)\b", page.url):
                self._shot(page, shot)
                return Result("applied", "submitted", shot)
            if EMAIL_CODE.search(body):
                self._shot(page, shot)
                return Result("needs_you", "the site emailed you a verification code — finish it by hand", shot)
            if self._captcha_challenge(page):
                self._shot(page, shot)
                return Result("needs_you", "blocked by a CAPTCHA", shot)
        errors = page.evaluate(r"""() => [...document.querySelectorAll(
            '[aria-invalid=true], .error, .error-message, [class*=error]:not(:empty), [role=alert]')]
            .map(e => (e.innerText || e.getAttribute('aria-label') || '').trim()).filter(Boolean).slice(0, 5)""")
        self._shot(page, shot)
        if errors:
            return Result("needs_you", "form rejected: " + "; ".join(e[:80] for e in errors), shot)
        return Result("needs_you", "submitted but no confirmation seen — check the screenshot", shot)

    @staticmethod
    def _captcha_challenge(page: Page) -> bool:
        for fr in page.frames:
            u = fr.url or ""
            if ("hcaptcha.com" in u and "challenge" in u) or ("recaptcha" in u and "bframe" in u):
                try:
                    el = page.locator(f'iframe[src="{u}"]').first
                    if el.count() and el.is_visible():
                        box = el.bounding_box()
                        if box and box["width"] > 100 and box["height"] > 100:
                            return True
                except Exception:
                    continue
        return False


def _short(s: str, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", re.sub(r"[*✱]", "", s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"
