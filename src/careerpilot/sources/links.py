"""Turn links and job-alert emails into postings.

A link to an open platform becomes a full posting. A link to a site that prohibits automation
(LinkedIn) becomes a lead: we keep the link and whatever the alert email said, and the
candidate supplies the description or, better, the employer's own link.
"""

from __future__ import annotations

import hashlib
import json
import re
from email import message_from_bytes, policy
from urllib.parse import parse_qs, urlsplit

import httpx
from bs4 import BeautifulSoup

from careerpilot.schemas import JobPosting, Salary
from careerpilot.sources.feeds import (
    GreenhouseBoard,
    LeverSite,
    _parse_datetime,
    parse_employment_type,
    requisition_key,
)
from careerpilot.sources.http import AccessNotAllowed, get_page, host_matches, is_no_automation_url
from careerpilot.text import html_to_text

PLATFORM_DOMAINS = {
    "linkedin": ("linkedin.com", "lnkd.in"),
    "indeed": ("indeed.com",),
    "glassdoor": ("glassdoor.com",),
    "greenhouse": ("greenhouse.io",),
    "lever": ("lever.co",),
    "ashby": ("ashbyhq.com",),
    "workday": ("myworkdayjobs.com", "myworkdaysite.com"),
    "smartrecruiters": ("smartrecruiters.com",),
    "icims": ("icims.com",),
    "workable": ("workable.com",),
    "recruitee": ("recruitee.com",),
}
URL_PATTERN = re.compile(r"https?://[^\s<>\"')\]]+")


def detect_platform(url: str) -> str | None:
    host = urlsplit(url).hostname or ""
    return next((name for name, d in PLATFORM_DOMAINS.items() if host_matches(host, d)), None)


def canonical_url(url: str) -> str:
    """Drop tracking parameters. Alert-email links can embed personal login tokens."""
    parts = urlsplit(url.rstrip(".,;"))
    if detect_platform(url) == "linkedin":
        match = re.search(r"/jobs/view/(?:[^/?]*-)?(\d+)", parts.path)
        job_id = match.group(1) if match else parse_qs(parts.query).get("currentJobId", [None])[0]
        if job_id and job_id.isdigit():
            return f"https://www.linkedin.com/jobs/view/{job_id}/"
        return f"https://{parts.netloc}{parts.path}"
    query = parse_qs(parts.query)
    if detect_platform(url) == "greenhouse" and "/embed/" in parts.path and "token" in query:
        # Here "token" is the job ID, not a secret.
        board = query.get("for", ["embed"])[0]
        return f"https://boards.greenhouse.io/{board}/jobs/{query['token'][0]}"
    kept = "&".join(
        p
        for p in parts.query.split("&")
        if p
        and not re.match(
            r"(utm_\w+|trk\w*|tracking\w*|ref|source|src|gh_src|lever-\w+|token|otp\w*)(=|$)",
            p,
            re.I,
        )
    )
    return f"{parts.scheme}://{parts.netloc}{parts.path}" + (f"?{kept}" if kept else "")


def _link_id(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def make_lead(url: str, title: str | None = None) -> JobPosting:
    url = canonical_url(url)
    return JobPosting(
        source="link",
        source_job_id=_link_id(url),
        title=title or f"Untitled lead from {urlsplit(url).hostname}",
        url=url,
        platform=detect_platform(url),
        description_complete=False,
    )


def resolve_link(url: str, client: httpx.Client | None) -> tuple[JobPosting, str | None]:
    """Returns the best posting available and, if it is only a lead, the reason why.

    Without a client nothing is read.
    """
    if not re.match(r"https?://", url):
        raise ValueError(f"Not a web link: {url}")
    url = canonical_url(url)
    if is_no_automation_url(url):
        return make_lead(url), "This site prohibits automated access, so only the link was saved."
    if client is None:
        return make_lead(url), "CareerPilot is OFFLINE, so only the link was saved."

    if match := re.search(r"greenhouse\.io/(?!embed)([\w-]+)/jobs/(\d+)", url):
        return GreenhouseBoard(client, match[1]).fetch_one(match[2]), None
    if match := re.search(r"jobs\.(eu\.)?lever\.co/([\w.-]+)/([0-9a-f-]{36})", url):
        site = LeverSite(client, match[2], "lever-eu" if match[1] else "lever")
        return site.fetch_one(match[3]), None

    try:
        final_url, html = get_page(client, url)
    except (AccessNotAllowed, httpx.HTTPError) as error:
        return make_lead(url), str(error)
    posting = posting_from_html(final_url, html)
    if posting is None:
        return make_lead(final_url), "The page has no structured job data."
    return posting, None


def _structured_job(html: str) -> dict | None:
    """Find a schema.org JobPosting, which employers publish for search engines."""
    for script in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "", strict=False)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            kinds = item.get("@type") if isinstance(item, dict) else None
            if "JobPosting" in (kinds if isinstance(kinds, list) else [kinds]):
                return item
    return None


def _first(value):
    return value[0] if isinstance(value, list) and value else value


def posting_from_html(url: str, html: str) -> JobPosting | None:
    raw = _structured_job(html)
    if not raw or not raw.get("title"):
        return None

    places = raw.get("jobLocation") or []
    locations = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, str):
            locations.append(address)
        elif isinstance(address, dict):
            fields = [
                address.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")
            ]
            names = [f.get("name") if isinstance(f, dict) else f for f in fields]
            locations.append(", ".join(filter(None, names)))

    salary, base = None, raw.get("baseSalary")
    if isinstance(base, dict) and isinstance(value := base.get("value"), dict):
        unit = str(value.get("unitText") or "").lower()
        low = value.get("minValue") or value.get("value")
        high = value.get("maxValue") or value.get("value")
        try:
            salary = Salary(
                minimum=low,
                maximum=high,
                currency=base.get("currency"),
                period=unit if unit in ("year", "month", "day", "hour") else None,
            )
        except ValueError:
            salary = None
    employer = raw.get("hiringOrganization")
    employer = employer.get("name") if isinstance(employer, dict) else employer
    identifier = raw.get("identifier")
    identifier = identifier.get("value") if isinstance(identifier, dict) else identifier
    url = canonical_url(url)
    return JobPosting(
        source="link",
        source_job_id=_link_id(url),
        title=html_to_text(raw["title"]),
        company=employer,
        location="; ".join(filter(None, locations)) or None,
        url=url,
        apply_url=url,
        platform=detect_platform(url),
        description=html_to_text(raw.get("description") or "", escaped=True),
        description_complete=bool(raw.get("description")),
        employment_type=parse_employment_type(str(_first(raw.get("employmentType")) or "")),
        arrangement="remote" if raw.get("jobLocationType") == "TELECOMMUTE" else None,
        salary=salary,
        posted_at=_parse_datetime(raw.get("datePosted")),
        requisition_keys=requisition_key(employer, identifier),
    )


def links_from_text(text: str) -> dict[str, str | None]:
    return {canonical_url(url): None for url in URL_PATTERN.findall(text)}


def links_from_email(raw: bytes) -> dict[str, str | None]:
    """Job links in a saved alert email, with the visible link text as a provisional title."""
    message = message_from_bytes(raw, policy=policy.default)
    body = message.get_body(preferencelist=("html", "plain"))
    if body is None:
        return {}
    content = body.get_content()
    if body.get_content_type() == "text/plain":
        found = links_from_text(content).items()
    else:
        found = [
            (canonical_url(a["href"]), " ".join(a.get_text(" ").split()) or None)
            for a in BeautifulSoup(content, "html.parser").find_all("a", href=True)
            if a["href"].startswith(("http://", "https://"))
        ]
    links: dict[str, str | None] = {}
    for url, text in found:
        # Only recognized job pages; alert emails are full of settings and help links.
        platform = detect_platform(url)
        if platform is None or (platform == "linkedin" and "/jobs/view/" not in url):
            continue
        if text and re.fullmatch(r"(view|see|apply)\b.*", text, re.I):
            text = None
        links[url] = links.get(url) or (text[:200] if text else None)
    return links
