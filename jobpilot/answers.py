"""Turn a form question's label into an answer, from the profile and the answer bank."""
from __future__ import annotations

import difflib
import re

# (label regex, profile key). Order matters: first match wins.
PROFILE_RULES: list[tuple[str, str]] = [
    (r"\bfirst\s*name|given name|preferred (first )?name", "first_name"),
    (r"\blast\s*name|surname|family name", "last_name"),
    (r"^\s*(full\s*)?name\s*\*?\s*$|\bfull name|your name|legal name|candidate name", "full_name"),
    (r"e-?mail", "email"),
    (r"phone|mobile|contact (number|no)|whatsapp", "phone"),
    (r"linked\s*in", "linkedin"),
    (r"git\s*hub", "github"),
    (r"portfolio|personal (web)?site|website|blog|other (url|link|website)|^urls?\b", "portfolio"),
    (r"current (company|employer|organi[sz]ation)|^\s*(company|organi[sz]ation|org)\s*\*?\s*$", "current_company"),
    (r"college|university|school|institut(e|ion)|alma mater", "college"),
    (r"\bdegree\b|qualification|education level|highest education", "degree"),
    (r"discipline|major|branch|field of study|specialization|stream|department of study", "major"),
    (r"(graduation|passing|pass[- ]?out|completion)\s*(year|batch)|year of (graduation|passing)|\bbatch\b", "graduation_year"),
    (r"graduation date|expected graduation|when (will|do) you graduate|degree end", "graduation_date"),
    (r"\bc?gpa\b|\bcpi\b|cumulative grade|aggregate|percentage|marks", "cgpa"),
    (r"current (city|location)|location \(city\)|where are you (currently )?(based|located)|^\s*(city|location)\s*\*?\s*$", "city"),
    (r"^\s*country\s*\*?\s*$|country of residence", "country"),
    (r"pronoun", "pronouns"),
]

CONSENT = re.compile(r"agree|consent|acknowledge|privacy|terms|certify|confirm|accurate|true and correct|data (processing|protection)", re.I)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*✱]", "", s or "")).strip()


class Answerer:
    def __init__(self, profile: dict, bank: list[dict], cover_letter: str = ""):
        self.profile = {k: ("" if v is None else str(v)) for k, v in (profile or {}).items()}
        if not self.profile.get("full_name"):
            self.profile["full_name"] = f"{self.profile.get('first_name', '')} {self.profile.get('last_name', '')}".strip()
        self.bank = [(re.compile(b["q"], re.I), b["a"]) for b in (bank or []) if b.get("q") and "a" in b]
        self.cover_letter = cover_letter or ""

    def answer(self, label: str, ctx: dict | None = None) -> str | None:
        label = norm(label)
        if not label:
            return None
        # the answer bank wins (it is the user's explicit choice)
        for rx, a in self.bank:
            if rx.search(label):
                return self._fmt(str(a), ctx) or None
        if re.search(r"cover letter|why (do you want|are you interested)|tell us (about yourself|why)|motivation|"
                     r"additional information|anything else (you'd|you would) like", label, re.I):
            return self._fmt(self.cover_letter, ctx) if self.cover_letter else None
        for rx, key in PROFILE_RULES:
            if re.search(rx, label, re.I):
                v = self.profile.get(key, "")
                return v or None
        return None

    def _fmt(self, s: str, ctx: dict | None) -> str:
        ctx = {**self.profile, **(ctx or {})}
        try:
            return s.format(**ctx).strip()
        except (KeyError, IndexError, ValueError):
            return s.strip()


def best_option(answer: str, options: list[str]) -> int | None:
    """Index of the option that best matches the answer text, or None."""
    if not options or answer is None:
        return None
    a = norm(answer).lower()
    opts = [norm(o).lower() for o in options]
    real = [i for i, o in enumerate(opts) if o and not re.match(r"^(select|choose|please select|--|—)", o)]
    for i in real:
        if opts[i] == a:
            return i
    if a in ("yes", "no"):
        for i in real:
            if opts[i].startswith(a):
                return i
        return None
    for i in real:
        if opts[i].startswith(a) or a.startswith(opts[i]):
            return i
    for i in real:
        if a in opts[i] or opts[i] in a:
            return i
    close = difflib.get_close_matches(a, [opts[i] for i in real], n=1, cutoff=0.6)
    if close:
        return opts.index(close[0])
    words = lambda t: set(re.findall(r"[a-z0-9]{3,}", t))
    aw = words(a)
    best, best_j = None, 0.0
    for i in real:
        ow = words(opts[i])
        j = len(aw & ow) / len(aw | ow) if aw | ow else 0
        if j > best_j:
            best, best_j = i, j
    return best if best_j >= 0.4 else None
