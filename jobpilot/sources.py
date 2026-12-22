"""Pull open jobs from public ATS job-board APIs (no login, no scraping of HTML).

Greenhouse: https://boards-api.greenhouse.io/v1/boards/<token>/jobs?content=true
Lever:      https://api.lever.co/v0/postings/<token>?mode=json
Ashby:      https://api.ashbyhq.com/posting-api/job-board/<token>
"""
from __future__ import annotations

import html
import logging
import re
import time

import requests

from .models import Job

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TIMEOUT = 25


def _strip_html(s: str) -> str:
    s = html.unescape(s or "")
    s = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


def _get(url: str):
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=TIMEOUT)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            if attempt == 2:
                log.warning("fetch failed %s: %s", url, e)
                return None
            time.sleep(2 * (attempt + 1))


VAGUE = re.compile(r"^\s*(hybrid|in[- ]office|on[- ]?site|remote|n/?a|multiple locations?|various|flexible)?\s*$", re.I)


def _gh_location(j: dict) -> str:
    loc = (j.get("location") or {}).get("name", "") or ""
    offices = [o.get("name", "") for o in j.get("offices") or [] if o.get("name")]
    if offices and (VAGUE.match(loc) or len(loc) < 4):
        return f"{loc} ({', '.join(offices)})" if loc else ", ".join(offices)
    return loc


def fetch_greenhouse(token: str) -> list[Job]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    if not data:
        return []
    jobs = []
    for j in data.get("jobs", []):
        jid = str(j.get("id"))
        url = j.get("absolute_url") or f"https://job-boards.greenhouse.io/{token}/jobs/{jid}"
        jobs.append(Job(
            source="greenhouse", company=token, job_id=jid,
            title=j.get("title", "").strip(),
            location=_gh_location(j),
            url=url,
            # Many companies embed the board on their own site; the hosted page always works.
            apply_url=f"https://job-boards.greenhouse.io/{token}/jobs/{jid}",
            description=_strip_html(j.get("content", "")),
            posted_at=j.get("first_published") or j.get("updated_at", ""),
            extra={"company_name": j.get("company_name", "")},
        ))
    return jobs


def fetch_lever(token: str) -> list[Job]:
    data = _get(f"https://api.lever.co/v0/postings/{token}?mode=json")
    if not data or not isinstance(data, list):
        return []
    jobs = []
    for j in data:
        cat = j.get("categories") or {}
        lists = "\n".join(
            f"{l.get('text', '')}\n{_strip_html(l.get('content', ''))}" for l in j.get("lists") or []
        )
        desc = "\n".join(filter(None, [
            j.get("openingPlain") or "", j.get("descriptionBodyPlain") or j.get("descriptionPlain") or "",
            lists, j.get("additionalPlain") or "",
        ]))
        locs = cat.get("allLocations") or [cat.get("location", "")]
        jobs.append(Job(
            source="lever", company=token, job_id=j["id"],
            title=(j.get("text") or "").strip(),
            location=", ".join(filter(None, locs)),
            url=j.get("hostedUrl", ""),
            apply_url=j.get("applyUrl") or (j.get("hostedUrl", "") + "/apply"),
            description=desc,
            employment_type=cat.get("commitment", "") or "",
            country=j.get("country", "") or "",
            remote=(j.get("workplaceType") == "remote"),
            posted_at=str(j.get("createdAt", "")),
        ))
    return jobs


def fetch_ashby(token: str) -> list[Job]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=false")
    if not data:
        return []
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        jobs.append(Job(
            source="ashby", company=token, job_id=j["id"],
            title=(j.get("title") or "").strip(),
            location=", ".join(filter(None, locs)),
            url=j.get("jobUrl", ""),
            apply_url=j.get("applyUrl") or j.get("jobUrl", "") + "/application",
            description=j.get("descriptionPlain") or _strip_html(j.get("descriptionHtml", "")),
            employment_type=j.get("employmentType", "") or "",
            country=addr.get("addressCountry", "") or "",
            remote=bool(j.get("isRemote")),
            posted_at=j.get("publishedAt", ""),
        ))
    return jobs


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def fetch_all(companies: dict[str, list[str]]) -> list[Job]:
    out: list[Job] = []
    for source, tokens in (companies or {}).items():
        fn = FETCHERS.get(source)
        if not fn:
            log.warning("unknown source %s", source)
            continue
        for token in tokens or []:
            jobs = fn(token)
            log.info("%-10s %-24s %3d openings", source, token, len(jobs))
            out.extend(jobs)
            time.sleep(0.4)  # be polite
    return out


def verify(companies: dict[str, list[str]]) -> dict[str, list[tuple[str, int | None]]]:
    """Return (token, job_count or None if the board doesn't exist) for every configured company."""
    report = {}
    for source, tokens in (companies or {}).items():
        fn = FETCHERS[source]
        rows = []
        for t in tokens or []:
            base = {
                "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs",
                "lever": f"https://api.lever.co/v0/postings/{t}?mode=json",
                "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{t}",
            }[source]
            data = _get(base)
            if data is None:
                rows.append((t, None))
            else:
                n = len(data) if isinstance(data, list) else len(data.get("jobs", []))
                rows.append((t, n))
        report[source] = rows
    return report
