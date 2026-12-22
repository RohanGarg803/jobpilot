"""Decide whether an opening is a fresher / intern CS role in an acceptable location.

Every check returns (ok, reason) so skipped jobs carry an explanation in the DB.
"""
from __future__ import annotations

import re

from .models import Job

CS_ROLE = re.compile(
    r"\b(software|developer|engineer(ing)?|sde|swe|programmer|coder|backend|back-end|frontend|front-end|"
    r"full[\s-]?stack|web|mobile|android|ios|flutter|react|data|machine learning|ml|ai|artificial intelligence|"
    r"deep learning|nlp|computer vision|research|devops|sre|site reliability|cloud|platform|infrastructure|"
    r"security|cyber|qa|test|sdet|automation|analyst|analytics|database|embedded|firmware|blockchain|"
    r"product engineer|technical|tech|it)\b", re.I)

# Titles that look like CS but are not engineering roles.
NON_CS = re.compile(
    r"\b(sales|account executive|business development|bdr|sdr|marketing|recruit|talent|hr\b|human resources|"
    r"finance|accountant|legal|counsel|collections|customer success|customer support|operations executive|"
    r"field|warehouse|driver|designer|content writer|copywriter|category|merchandis|procurement|"
    r"mechanical|civil|electrical engineer|chemical)\b", re.I)

SENIOR = re.compile(
    r"\b(senior|sr\.?|staff|principal|lead|leader|manager|director|head|vp|vice president|architect|"
    r"expert|specialist ii|chief|founding)\b|\b(ii|iii|iv|l[4-9]|sde[\s-]?(2|3|ii|iii))\b", re.I)

INTERN = re.compile(r"\b(intern|internship|summer (analyst|engineer|associate)|co-?op|trainee|apprentice)\b", re.I)
FRESHER = re.compile(
    r"\b(fresher|freshers|new grad|new graduate|graduate|campus|university grad|entry[\s-]?level|junior|jr\.?|"
    r"associate (software|engineer|developer|data)|engineer i\b|sde[\s-]?(1|i)\b|software engineer 1|"
    r"early career|0\s*-\s*[12]\s*(yrs|years))", re.I)

INDIA = re.compile(
    r"\b(india|bengaluru|bangalore|hyderabad|pune|mumbai|navi mumbai|delhi|new delhi|ncr|gurgaon|gurugram|"
    r"noida|chennai|kolkata|ahmedabad|chandigarh|mohali|jaipur|kochi|trivandrum|thiruvananthapuram|"
    r"coimbatore|indore|bhubaneswar|nagpur|vadodara|surat|lucknow|goa|mysore|mysuru|patiala|karnataka|"
    r"telangana|maharashtra|tamil nadu|haryana|uttar pradesh|kerala|gujarat|punjab)\b", re.I)
REMOTE_OK = re.compile(r"\b(anywhere|worldwide|global|apac|asia)\b", re.I)

YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b[^.\n]{0,40}?"
    r"(?:experience|exp\b|of (?:professional|industry|relevant|hands-on|work))", re.I)
BATCH = re.compile(r"\b(?:batch|graduat\w*|pass(?:ing)?[\s-]?out|class of|year of graduation)\b[^.\n]{0,60}", re.I)
YEAR = re.compile(r"\b20[2-3]\d\b")


def min_years_required(text: str) -> int | None:
    """Smallest 'N years of experience' the description asks for, or None if it never says."""
    vals = []
    for m in YEARS.finditer(text or ""):
        lo = int(m.group(1))
        if lo <= 20:
            vals.append(lo)
    return min(vals) if vals else None


def batch_years(text: str) -> set[int]:
    years: set[int] = set()
    for m in BATCH.finditer(text or ""):
        years |= {int(y) for y in YEAR.findall(m.group(0))}
    # also catch "2025/2026 batch" where the year comes first
    for m in re.finditer(r"((?:20[2-3]\d\s*[/,&-]?\s*(?:and\s*)?)+)\s*(?:batch|pass[\s-]?outs?|graduates)", text or "", re.I):
        years |= {int(y) for y in YEAR.findall(m.group(1))}
    return years


def is_intern(job: Job) -> bool:
    return bool(INTERN.search(job.title) or INTERN.search(job.employment_type))


def check_role(job: Job) -> tuple[bool, str]:
    if NON_CS.search(job.title):
        return False, "not a CS/engineering role"
    if not CS_ROLE.search(job.title):
        return False, "title doesn't look like a CS role"
    if SENIOR.search(job.title):
        return False, "senior/lead title"
    return True, ""


def check_level(job: Job, cfg: dict) -> tuple[bool, str]:
    want = set(cfg.get("job_types", ["internship"]))
    max_years = cfg.get("max_years_experience", 1)
    intern = is_intern(job)
    if intern:
        if "internship" not in want:
            return False, "internship (not wanted)"
    else:
        if "fulltime" not in want:
            return False, "full-time (only internships wanted)"
    yrs = min_years_required(job.description)
    if yrs is not None and yrs > max_years:
        return False, f"asks for {yrs}+ years experience"
    if intern or FRESHER.search(job.title):
        return True, ""
    if yrs is not None:  # neutral title but explicitly 0-1 years
        return True, ""
    if FRESHER.search(job.description[:1500]):
        return True, ""
    if cfg.get("include_unspecified_level", False):
        return True, ""
    return False, "level not stated as fresher/entry"


def check_batch(job: Job, cfg: dict) -> tuple[bool, str]:
    mine = cfg.get("graduation_year")
    if not mine:
        return True, ""
    years = batch_years(job.description)
    if years and int(mine) not in years:
        return False, f"for {'/'.join(map(str, sorted(years)))} batch"
    return True, ""


def check_location(job: Job, cfg: dict) -> tuple[bool, str]:
    loc = job.location or ""
    if job.country and job.country.upper() in ("IN", "IND", "INDIA"):
        return True, ""
    if INDIA.search(loc):
        return True, ""
    extra = [l.lower() for l in cfg.get("extra_locations", [])]
    if any(e in loc.lower() for e in extra):
        return True, ""
    # vague labels ("Hybrid", "In-Office", "N/A"): look for an Indian city in the title / top of the posting
    if re.fullmatch(r"\s*(hybrid|in[- ]office|on[- ]?site|n/?a|multiple locations?|various|flexible)?\s*", loc, re.I):
        if INDIA.search(job.title) or INDIA.search(job.description[:2500]):
            return True, ""
    if cfg.get("allow_remote", True) and (job.remote or re.search(r"\bremote\b", loc, re.I)):
        # only remote roles open to India: "Remote - India/APAC/Anywhere", or a bare "Remote" whose posting mentions India
        if REMOTE_OK.search(loc):
            return True, ""
        if re.fullmatch(r"\s*(fully\s+)?remote\s*", loc, re.I) and INDIA.search(job.description):
            return True, ""
    return False, f"location: {loc or 'unknown'}"


def check_keywords(job: Job, cfg: dict) -> tuple[bool, str]:
    text = f"{job.title}\n{job.description}".lower()
    for bad in cfg.get("exclude_keywords", []):
        if bad.lower() in text:
            return False, f"excluded keyword '{bad}'"
    for bad in cfg.get("exclude_companies", []):
        if bad.lower() in (job.company.lower(), job.company_name.lower()):
            return False, "excluded company"
    return True, ""


def evaluate(job: Job, cfg: dict) -> tuple[bool, str]:
    for check in (lambda j: check_role(j), lambda j: check_location(j, cfg), lambda j: check_level(j, cfg),
                  lambda j: check_batch(j, cfg), lambda j: check_keywords(j, cfg)):
        ok, why = check(job)
        if not ok:
            return False, why
    return True, "ok"
