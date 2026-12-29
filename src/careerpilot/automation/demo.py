"""The complete workflow against the local test website, with a fictional candidate."""

from __future__ import annotations

from importlib.resources import files

from sqlalchemy.orm import Session

from careerpilot.automation.documents import build_resume
from careerpilot.automation.runner import Observer, Result, run
from careerpilot.automation.testsite import FAULTS, LocalSite, import_test_job
from careerpilot.db import Document
from careerpilot.resume import profile_from_yaml
from careerpilot.settings import Settings
from careerpilot.workspace import CandidateWorkspace


def demo_profile():
    source = files("careerpilot.automation").joinpath("demo_candidate.yaml")
    return profile_from_yaml(source.read_text(encoding="utf-8"))


def give_resume(ws: CandidateWorkspace) -> Document:
    """The fictional candidate's own resume, as if they had uploaded it."""
    content, _ = build_resume(ws.facts("verified"))
    name = "-".join(ws.candidate.name.split())
    return ws.add_document("resume", f"{name}-Resume.docx", content)


def run_demo(
    session: Session, settings: Settings, fault: str | None = None, observe: Observer | None = None
) -> list[Result]:
    if fault and fault not in FAULTS:
        raise ValueError(f"Unknown fault; choose one of: {', '.join(FAULTS)}")
    ws = CandidateWorkspace.import_profile(session, demo_profile(), settings, confirm_facts=True)
    give_resume(ws)
    with LocalSite(port=8765, fault=fault) as site:
        job = import_test_job(ws, site, number=201)
        results = run(ws, timeout=3_000 if fault else 15_000, observe=observe)
    if not results and job.application:
        results = [Result(job.application.id, job.title, job.application.state,
                          "Already handled; CareerPilot does not apply twice.")]  # fmt: skip
    return results
