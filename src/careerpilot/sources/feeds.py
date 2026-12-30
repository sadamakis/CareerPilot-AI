"""Job sources. Each yields JobPosting objects; nothing downstream knows where they came from.

To add a source, implement `fetch()` and add it to `configured_sources`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import httpx

from careerpilot.policy import FormField, FormReport
from careerpilot.schemas import AdzunaSearch, Discovery, EmploymentType, JobPosting, Salary
from careerpilot.sources.http import get_json
from careerpilot.text import html_to_text

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards"
LEVER_APIS = {
    "lever": "https://api.lever.co/v0/postings",
    "lever-eu": "https://api.eu.lever.co/v0/postings",
}
ADZUNA_API = "https://api.adzuna.com/v1/api/jobs"


class JobSource(Protocol):
    label: str

    def fetch(self) -> Iterator[JobPosting]: ...


@dataclass
class FetchReport:
    postings: list[JobPosting]
    retrieved: int
    invalid: int


class PartialFetchError(Exception):
    """A source failed after returning records; none of them were saved."""

    def __init__(self, retrieved: int, invalid: int):
        self.retrieved = retrieved
        self.invalid = invalid
        super().__init__("The source failed after returning some records")


def _collect_postings(
    items: Iterator[object], parse: Callable[[dict], JobPosting], *, id_field: str, title_field: str
) -> FetchReport:
    postings: list[JobPosting] = []
    retrieved = invalid = 0
    try:
        for raw in items:
            retrieved += 1
            try:
                if not isinstance(raw, dict):
                    raise ValueError("Invalid posting")
                identifier, title = raw.get(id_field), raw.get(title_field)
                if (
                    isinstance(identifier, bool)
                    or not isinstance(identifier, (int, str))
                    or not str(identifier).strip()
                    or not isinstance(title, str)
                    or not title.strip()
                ):
                    raise ValueError("Missing posting identity")
                postings.append(parse(raw))
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                invalid += 1
    except (
        httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OverflowError
    ) as error:
        if retrieved:
            raise PartialFetchError(retrieved, invalid) from error
        raise
    return FetchReport(postings, retrieved, invalid)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def employer_key(name: str | None) -> str:
    """Compare employers without spacing, punctuation or legal suffixes."""
    suffixes = r"\b(the|inc|llc|ltd|limited|corp|corporation|company|co|holdings?|group|plc|gmbh)\b"
    words = re.sub(r"[^\w]+", " ", (name or "").casefold())
    return re.sub(suffixes, "", words).replace(" ", "") or words.replace(" ", "")


def requisition_key(employer: str | None, requisition_id: object) -> list[str]:
    """An employer's own requisition number, unless it is a placeholder ("See Opening ID")."""
    value = re.sub(r"\s+", "", str(requisition_id or "")).casefold()
    if not employer or len(value) < 2 or not re.search(r"\d", value):
        return []
    return [f"req:{employer_key(employer)}:{value}"]


def parse_employment_type(value: str | None) -> EmploymentType | None:
    text = (value or "").lower().replace("_", " ").replace("-", " ")
    for needle, result in (
        ("intern", "internship"),
        ("contract", "contract"),
        ("freelance", "contract"),
        ("temp", "temporary"),
        ("part time", "part_time"),
        ("full time", "permanent"),
        ("permanent", "permanent"),
        ("regular", "permanent"),
    ):
        if needle in text:
            return result
    return None


_GREENHOUSE_KINDS = {
    "input_file": "file", "input_text": "text", "textarea": "text",
    "multi_value_single_select": "select", "multi_value_multi_select": "multiselect",
}  # fmt: skip


def greenhouse_form(raw: dict) -> FormReport:
    """Translate every kind of question Greenhouse publishes into our own form description."""
    form = FormReport()

    def add(name: str, label: str, kind: str, required: bool, options: list | None = None) -> None:
        label = " ".join(html_to_text(label).rstrip("* ").split()) or name
        choices = [" ".join(str(o["label"]).split()) for o in options or []]
        form.fields.append(
            FormField(name=name, label=label, kind=kind, required=required, options=choices)
        )

    standard = list(raw.get("questions") or [])
    for group in raw.get("compliance") or []:
        standard += group.get("questions") or []
    for question in standard:
        fields = question["fields"]
        # A resume can be a file or pasted text; the file is what we send.
        chosen = next((f for f in fields if f["type"] == "input_file"), fields[0])
        kind = _GREENHOUSE_KINDS.get(chosen["type"])
        if kind is None:
            form.unsupported_fields.append(question["label"])
            continue
        add(chosen["name"], question["label"], kind, bool(question["required"]), chosen["values"])

    for question in raw.get("location_questions") or []:
        # The coordinates come from choosing a suggested place, so typing text is not enough.
        if question["fields"][0]["type"] != "input_hidden":
            add("location", question["label"], "lookup", bool(question["required"]))
    for question in (raw.get("demographic_questions") or {}).get("questions") or []:
        kind = _GREENHOUSE_KINDS.get(question["type"], "lookup")
        add(f"demographic_{question['id']}", question["label"], kind, bool(question["required"]),
            question.get("answer_options"))  # fmt: skip
    for rule in raw.get("data_compliance") or []:
        for purpose in ("processing", "retention"):
            if rule.get(f"requires_{purpose}_consent"):
                add(f"{rule['type']}_{purpose}", f"I consent to the {purpose} of my personal data",
                    "checkbox", True)  # fmt: skip
    return form


class GreenhouseBoard:
    """Public Greenhouse Job Board API; no key needed to read."""

    def __init__(self, client: httpx.Client, board: str, company: str | None = None):
        self.client, self.board = client, board
        self.company = company
        self.label = f"greenhouse:{board}"
        self.base = f"{GREENHOUSE_API}/{board}"

    def _raw_postings(self) -> Iterator[object]:
        data = get_json(self.client, f"{self.base}/jobs", {"content": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ValueError("Invalid Greenhouse posting list")
        yield from data["jobs"]

    def fetch(self) -> Iterator[JobPosting]:
        company = self.company or get_json(self.client, self.base).get("name")
        for raw in self._raw_postings():
            if not isinstance(raw, dict):
                raise ValueError("Invalid Greenhouse posting")
            yield self._posting(raw, company)

    def fetch_report(self) -> FetchReport:
        company = self.company or get_json(self.client, self.base).get("name")
        return _collect_postings(
            self._raw_postings(), lambda raw: self._posting(raw, company),
            id_field="id", title_field="title",
        )

    def fetch_one(self, job_id: str) -> JobPosting:
        company = get_json(self.client, self.base).get("name")
        return self._posting(get_json(self.client, f"{self.base}/jobs/{job_id}"), company)

    def list_jobs(self) -> list[dict]:
        return get_json(self.client, f"{self.base}/jobs")["jobs"]

    def fetch_form(self, job_id: str) -> tuple[JobPosting, FormReport]:
        """The job and what its application asks, as published by Greenhouse.

        Describes the questions, not how the web page presents them.
        """
        raw = get_json(self.client, f"{self.base}/jobs/{job_id}", {"questions": "true"})
        return self._posting(raw, raw.get("company_name")), greenhouse_form(raw)

    def _posting(self, raw: dict, company: str | None) -> JobPosting:
        company = raw.get("company_name") or company or self.board
        internal_id = raw.get("internal_job_id")
        description = html_to_text(raw.get("content") or "", escaped=True)
        workplace = (raw.get("workplace_type") or "").lower().replace("on-site", "onsite")
        return JobPosting(
            source=self.label,
            source_job_id=str(raw["id"]),
            title=raw["title"].strip(),
            company=company,
            location=(raw.get("location") or {}).get("name"),
            url=raw.get("absolute_url"),
            apply_url=raw.get("absolute_url"),
            platform="greenhouse",
            description=description,
            description_complete=bool(description.strip()),
            arrangement=workplace if workplace in ("remote", "hybrid", "onsite") else None,
            posted_at=_parse_datetime(raw.get("first_published") or raw.get("updated_at")),
            requisition_keys=[
                *([f"greenhouse-job:{internal_id}"] if internal_id else []),
                *requisition_key(company, raw.get("requisition_id")),
            ],
            source_metadata={
                key: raw[key]
                for key in ("departments", "offices", "workplace_type")
                if raw.get(key) is not None
            },
        )


class LeverSite:
    """Public Lever Postings API; no key needed to read."""

    PAGE = 100
    MAX_PAGES = 100

    def __init__(
        self, client: httpx.Client, site: str, instance: str = "lever", company: str | None = None
    ):
        self.client, self.site = client, site
        self.company = company
        self.label = f"{instance}:{site}"
        self.base = f"{LEVER_APIS[instance]}/{site}"

    def _raw_postings(self) -> Iterator[object]:
        skip = 0
        for _ in range(self.MAX_PAGES):
            page = get_json(
                self.client, self.base, {"mode": "json", "skip": skip, "limit": self.PAGE}
            )
            if not isinstance(page, list):
                raise ValueError("Invalid Lever posting list")
            yield from page
            if len(page) < self.PAGE:
                return
            skip += self.PAGE
        raise ValueError("Lever pagination exceeded the supported limit")

    def fetch(self) -> Iterator[JobPosting]:
        for raw in self._raw_postings():
            if not isinstance(raw, dict):
                raise ValueError("Invalid Lever posting")
            yield self._posting(raw)

    def fetch_report(self) -> FetchReport:
        return _collect_postings(
            self._raw_postings(), self._posting, id_field="id", title_field="text"
        )

    def fetch_one(self, job_id: str) -> JobPosting:
        return self._posting(get_json(self.client, f"{self.base}/{job_id}", {"mode": "json"}))

    def _posting(self, raw: dict) -> JobPosting:
        categories = raw.get("categories") or {}
        sections = [raw.get("description") or raw.get("descriptionPlain") or ""]
        sections += [
            f"<h3>{s.get('text') or ''}</h3>{s.get('content') or ''}"
            for s in raw.get("lists") or []
        ]
        sections.append(raw.get("additional") or raw.get("additionalPlain") or "")
        description = html_to_text("".join(sections))

        pay, salary = raw.get("salaryRange") or {}, None
        if pay.get("min") or pay.get("max"):
            interval = pay.get("interval") or ""
            period = next((p for p in ("year", "month", "day", "hour") if p in interval), None)
            salary = Salary(
                minimum=pay.get("min"),
                maximum=pay.get("max"),
                currency=pay.get("currency"),
                period=period,
            )
        locations = categories.get("allLocations") or [categories.get("location")]
        workplace = (raw.get("workplaceType") or "").replace("on-site", "onsite")
        created = raw.get("createdAt")
        return JobPosting(
            source=self.label,
            source_job_id=raw["id"],
            title=raw["text"].strip(),
            company=self.company or self.site.replace("-", " ").title(),
            location="; ".join(filter(None, locations)) or None,
            url=raw.get("hostedUrl"),
            apply_url=raw.get("applyUrl"),
            platform="lever",
            description=description,
            description_complete=bool(description.strip()),
            employment_type=parse_employment_type(categories.get("commitment")),
            arrangement=workplace if workplace in ("remote", "hybrid", "onsite") else None,
            salary=salary,
            posted_at=datetime.fromtimestamp(created / 1000, UTC) if created else None,
            source_metadata={
                key: value
                for key, value in {
                    "department": categories.get("department"),
                    "team": categories.get("team"),
                    "workplace_type": raw.get("workplaceType"),
                }.items()
                if value is not None
            },
        )


class Adzuna:
    """Adzuna search API. Returns description snippets only, so results are never 'complete'."""

    def __init__(self, client: httpx.Client, search: AdzunaSearch, app_id: str, app_key: str):
        self.client, self.search = client, search
        self.credentials = {"app_id": app_id, "app_key": app_key}
        self.label = f"adzuna:{search.what}"

    def _raw_postings(self) -> Iterator[object]:
        for page in range(1, self.search.pages + 1):
            params = {**self.credentials, "what": self.search.what, "results_per_page": 50}
            if self.search.where:
                params["where"] = self.search.where
            data = get_json(
                self.client, f"{ADZUNA_API}/{self.search.country}/search/{page}", params
            )
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise ValueError("Invalid Adzuna posting list")
            results = data["results"]
            yield from results
            if len(results) < 50:
                return

    def fetch(self) -> Iterator[JobPosting]:
        for raw in self._raw_postings():
            if not isinstance(raw, dict):
                raise ValueError("Invalid Adzuna posting")
            yield self._posting(raw)

    def fetch_report(self) -> FetchReport:
        return _collect_postings(
            self._raw_postings(), self._posting, id_field="id", title_field="title"
        )

    def _posting(self, raw: dict) -> JobPosting:
        # Predicted salaries are Adzuna's guess, not the employer's statement.
        stated = str(raw.get("salary_is_predicted", "")) == "0"
        salary = None
        if stated and (raw.get("salary_min") or raw.get("salary_max")):
            salary = Salary(
                minimum=raw.get("salary_min"),
                maximum=raw.get("salary_max"),
                currency={"us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD"}.get(
                    self.search.country
                ),
                period="year",
            )
        title = html_to_text(raw["title"]).replace("**", "").strip()
        if not title:
            raise ValueError("Missing posting title")
        return JobPosting(
            source="adzuna",
            source_job_id=str(raw["id"]),
            title=title,
            company=(raw.get("company") or {}).get("display_name"),
            location=(raw.get("location") or {}).get("display_name"),
            url=raw.get("redirect_url"),
            description=html_to_text(raw.get("description") or "").replace("**", ""),
            description_complete=False,
            employment_type=parse_employment_type(raw.get("contract_type")),
            salary=salary,
            posted_at=_parse_datetime(raw.get("created")),
        )


def configured_sources(
    discovery: Discovery, client: httpx.Client, secret: Callable[[str], str | None]
) -> list[JobSource]:
    sources: list[JobSource] = [
        *(GreenhouseBoard(client, b) for b in discovery.greenhouse_boards),
        *(LeverSite(client, s) for s in discovery.lever_sites),
        *(LeverSite(client, s, "lever-eu") for s in discovery.lever_eu_sites),
    ]
    if discovery.adzuna_searches:
        app_id, app_key = secret("adzuna_app_id"), secret("adzuna_app_key")
        if not (app_id and app_key):
            raise ValueError(
                "Adzuna searches are configured but its credentials are not. Run "
                "`careerpilot secret adzuna_app_id` and `careerpilot secret adzuna_app_key`."
            )
        sources += [Adzuna(client, s, app_id, app_key) for s in discovery.adzuna_searches]
    return sources
