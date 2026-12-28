"""Five pretend employers on this computer, with job feeds, for testing whole campaigns.

They differ in the kind of form, one limits applications, some positions are advertised twice, and
single jobs can misbehave. Everything is fictional. The website keeps its own record of what
arrives, so it can be compared with CareerPilot's history.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from careerpilot.automation.testsite import JOB, LocalSite
from careerpilot.schemas import JobPosting
from careerpilot.sources.feeds import requisition_key
from careerpilot.text import html_to_text


@dataclass(frozen=True)
class Employer:
    key: str
    name: str
    # The first digit of its job numbers, which chooses the kind of form; see testsite.py.
    form: int
    # At most this many applications per person in 90 days.
    limit: int | None = None


EMPLOYERS = (
    Employer("acorn", "Acorn Example Bank", 1),
    Employer("birch", "Birch Example Insurance", 2),
    Employer("cedar", "Cedar Example Health", 3),
    Employer("dogwood", "Dogwood Example Retail", 4),
    Employer("elm", "Elm Example Energy", 1, limit=10),
)


class Market(LocalSite):
    """All five employers on one local website.

    `reposts`: how many of each employer's positions are advertised again under a new number.
    `faults`: job number -> how that job misbehaves; see FAULTS in testsite.py.
    """

    def __init__(self, positions: int, reposts: int = 0, faults: dict[int, str] | None = None):
        super().__init__()
        self.faults |= faults or {}
        for index, employer in enumerate(EMPLOYERS):
            for n in range(positions + reposts):
                position = n if n < positions else n - positions
                limit = (
                    f"<p>Application limit: Candidates may submit no more than {employer.limit} "
                    "applications in any 90 days.</p>"
                    if employer.limit
                    else ""
                )
                again = " (new)" if n >= positions else ""
                self.postings[number(index, n)] = {
                    "employer": employer.key,
                    "title": f"Director of Analytics, Unit {position + 1}{again}",
                    "company": employer.name,
                    "requisition": f"{employer.key.upper()}-{position + 1}",
                    "description": JOB["description"] + limit,
                }

    def feeds(self) -> list[Feed]:
        return [Feed(self, employer) for employer in EMPLOYERS]


def number(employer: int, position: int) -> int:
    """The job number of an employer's position, both counted from 0."""
    return EMPLOYERS[employer].form * 10_000 + employer * 1_000 + position


class Feed:
    """One employer's published jobs, read like any other job source."""

    def __init__(self, site: LocalSite, employer: Employer):
        self.site, self.employer = site, employer
        self.label = f"simulated:{employer.key}"

    def fetch(self) -> Iterator[JobPosting]:
        # The normal client refuses addresses on this computer, so this uses its own request.
        url = f"{self.site.url}/feeds/{self.employer.key}"
        for raw in httpx.get(url, trust_env=False).raise_for_status().json():
            address = f"{self.site.url}/jobs/{raw['number']}"
            yield JobPosting(
                source=self.label,
                source_job_id=str(raw["number"]),
                title=raw["title"],
                company=raw["company"],
                location="United States",
                url=address,
                apply_url=f"{address}/apply",
                platform="testsite",
                description=html_to_text(raw["description"]),
                arrangement="remote",
                requisition_keys=requisition_key(raw["company"], raw["requisition"]),
            )
