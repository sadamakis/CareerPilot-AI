import io
import ipaddress
import socket
from datetime import date
from pathlib import Path

import pytest
from docx import Document

from careerpilot.attempts import record_validation, start_attempt
from careerpilot.db import open_database
from careerpilot.matching.engine import KnownFact
from careerpilot.policy import FormReport
from careerpilot.resume import profile_from_yaml
from careerpilot.schemas import JobPosting
from careerpilot.services import evaluate_jobs
from careerpilot.settings import Settings
from careerpilot.workflow import prepare_package, shortlist
from careerpilot.workspace import CandidateWorkspace

EXAMPLE = Path(__file__).parents[1] / "examples" / "alex-example.profile.yaml"
TODAY = date(2026, 1, 1)


@pytest.fixture
def fictional_extraction_docx():
    document = Document()
    document.add_paragraph("Robin Example")
    document.add_paragraph("Education & Certifications")
    document.add_paragraph("Northglass University")
    document.add_paragraph("PhD\u00a0in Oceanography")
    document.add_paragraph("Fictional Navigator Certification | Lantern Guild | 2021")
    table = document.add_table(rows=5, cols=2)
    for row, left, right in zip(
        table.rows,
        ["Education", "MSc in Cartography", "Southglass University", "Westglass College",
         "BSc in Astronomy"],
        [
            "Selected Publications",
            "Vale, A.; Frost, B. (2022). Mapping Tides. Journal of Fictional Seas, 12(3), 101-110.",
            "Frost, B. (2023). Quiet Lanterns. Fictional Review, 8(2), 24-31.",
            "",
            "",
        ],
        strict=True,
    ):
        row.cells[0].text, row.cells[1].text = left, right
    document.add_paragraph("Professional Training & Courses")
    document.add_paragraph("Lantern Craft | Example Academy | 2024-06-15")
    document.add_paragraph("Professional Links")
    document.add_paragraph("https://www.linkedin.com/in/robin-example")
    document.add_paragraph("https://github.com/robin-example")
    content = io.BytesIO()
    document.save(content)
    return content.getvalue()

DIRECTOR_DESCRIPTION = """
About the role
Lead a team of 10 analysts at our mortgage business. You will have 8 direct reports.
## Requirements
- 10+ years of experience in analytics
- 5+ years of people management experience
- Bachelor's degree in a quantitative field
- Strong SQL and Python
## Preferred qualifications
- Experience with Power BI
- Snowflake
Compensation: $180,000 - $220,000 per year. This is a full-time remote position.
"""


def _is_local(host) -> bool:
    host = host.decode() if isinstance(host, bytes) else host
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True, scope="session")
def only_this_computer():
    """Refuse every connection and name lookup that would leave this computer."""
    patch = pytest.MonkeyPatch()

    def guard(owner, name, host_of, allowed=_is_local):
        original = getattr(owner, name)

        def guarded(*args, **kwargs):
            host = host_of(args)
            if not allowed(host):
                raise RuntimeError(f"Tests must not contact {host}")
            return original(*args, **kwargs)

        patch.setattr(owner, name, guarded)

    for lookup in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        guard(socket, lookup, lambda args: args[0])
    # Asking for the name of an address goes to the network even for this computer's own.
    guard(socket, "gethostbyaddr", lambda args: args[0], allowed=lambda _: False)
    for method in ("connect", "connect_ex"):
        guard(
            socket.socket, method, lambda args: args[1][0] if isinstance(args[1], tuple) else None
        )
    yield
    patch.undo()


@pytest.fixture
def example():
    return profile_from_yaml(EXAMPLE.read_text(encoding="utf-8"))


@pytest.fixture
def facts(example):
    return [KnownFact(i, True, c) for i, c in enumerate(example.facts(), start=1)]


@pytest.fixture
def settings(tmp_path):
    # As in reality: one folder for each environment, with the database next to the documents.
    folder = tmp_path / "dev"
    folder.mkdir()
    return Settings("dev", folder, f"sqlite:///{(folder / 'test.db').as_posix()}")


@pytest.fixture
def session(settings):
    factory = open_database(settings.database_url)
    with factory() as session:
        yield session
    factory.kw["bind"].dispose()


@pytest.fixture
def ws(session, example, settings):
    workspace = CandidateWorkspace.import_profile(session, example, settings, confirm_facts=True)
    session.commit()
    return workspace


@pytest.fixture
def make_job():
    def build(**changes) -> JobPosting:
        values = {
            "source": "greenhouse:acme",
            "source_job_id": "1",
            "title": "Director, Data Analytics",
            "company": "Acme Lending",
            "location": "Remote - United States",
            "platform": "testsite",
            "url": "https://boards.greenhouse.io/acme/jobs/1",
            "description": DIRECTOR_DESCRIPTION,
        }
        return JobPosting(**values | changes)

    return build


@pytest.fixture
def authorize(ws):
    """Turn automation on, with rules the example job satisfies."""

    def configure(**changes):
        profile = ws.profile.model_dump(mode="json")
        rules = {"mode": "auto", "minimum_confidence": 0.5, "allowed_platforms": ["testsite"]}
        profile["authorization"] |= rules | changes
        ws.candidate.profile = profile
        ws.session.commit()

    configure()
    return configure


@pytest.fixture
def application(ws, make_job):
    job, _ = ws.save_job(make_job())
    evaluate_jobs(ws)
    return shortlist(ws, job.id)


@pytest.fixture
def prepared(ws):
    """Give an application a package and return the application's ID."""
    empty = FormReport()

    def build(application, form=empty, answers=(), documents=(), inspected=True):
        prepare_package(
            ws, application.id, documents=list(documents), answers=list(answers), form=form,
            inspected=inspected,
        )  # fmt: skip
        return application.id

    return build


def start_validated(ws, application_id, **options):
    """Start an attempt whose live form matched the package, for tests without a browser."""
    attempt = start_attempt(ws, application_id, **options)
    record_validation(ws, attempt.id)
    return attempt
