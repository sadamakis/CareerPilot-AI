"""Compare a new resume with what is known, without changing anything until the candidate decides.

A resume rarely says everything the candidate has confirmed or added, such as team sizes. So what it
does not mention is kept, and a different version never replaces a confirmed one by itself.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from pydantic import TypeAdapter

from careerpilot.db import Fact
from careerpilot.matching.config import load_taxonomy
from careerpilot.resume import doubts
from careerpilot.schemas import FactContent, ProfileFile
from careerpilot.workspace import PLACEHOLDER, CandidateWorkspace, digest

_CONTENT = TypeAdapter(FactContent)
# What the resume reader looks for. Nothing else can be "missing" from a resume.
READ = (
    "contact",
    "experience",
    "education",
    "skill",
    "certification",
    "professional_development",
    "publication",
    "professional_link",
    "needs_classification",
)
_EMPTY = (None, "", [])


@dataclass(frozen=True)
class Change:
    action: Literal["new", "changed", "missing"]
    # The version the candidate would get. For "missing", what would be removed.
    content: FactContent
    old: Fact | None = None
    # Which details differ: name -> (now, in the new resume).
    fields: tuple[tuple[str, object, object], ...] = ()

    @property
    def key(self) -> str:
        """Identifies exactly this choice, so that a decision never applies to something else."""
        return digest(self.action, self.old.id if self.old else None, self.content.model_dump())[
            :16
        ]

    @property
    def doubts(self) -> list[str]:
        return doubts(self.content) if self.action != "missing" else []


@dataclass(frozen=True)
class Comparison:
    changes: list[Change]
    same: int
    # Found in the resume, but the candidate said earlier that it is not true.
    refused: int


def _plain(value: object) -> str:
    return " ".join(re.findall(r"\w+", str(value or "").casefold()))


def _likeness(kind: str, a: dict, b: dict) -> int:
    """How surely two facts describe the same thing. 3 or more is enough."""

    def equal(key: str) -> bool:
        return bool(_plain(a[key])) and _plain(a[key]) == _plain(b[key])

    if kind == "contact":
        return 3
    if kind == "skill":
        names = [
            {_plain(load_taxonomy().canonical(n)) for n in (x["name"], *x["aliases"])}
            for x in (a, b)
        ]
        return 3 if names[0] & names[1] else 0
    if kind == "education":
        if not equal("level"):
            return 0
        if (PLACEHOLDER not in a["institution"] and PLACEHOLDER not in b["institution"]
                and not equal("institution")):
            return 0
        return 2 * equal("level") + 2 * equal("institution") + equal("field")
    if kind == "certification":
        return 3 if equal("name") else 0
    if kind == "professional_development":
        return 3 if equal("course_title") else 0
    if kind == "publication":
        return 3 if equal("title") else 0
    if kind == "professional_link":
        return 3 if equal("url") else 0
    if kind == "needs_classification":
        return 3 if equal("text") else 0
    overlap = a["start"] < (b["end"] or "9999") and b["start"] < (a["end"] or "9999")
    return 2 * equal("company") + 2 * equal("title") + 2 * equal("start") + overlap


def _merge(kind: str, old: dict, new: dict) -> dict:
    """The new version, with everything the resume does not say taken from the old one."""
    merged = {}
    for key, value in new.items():
        silent = value in _EMPTY or PLACEHOLDER in str(value)
        if kind == "experience" and key == "end":
            silent = False  # Without an end, it is the present job.
        merged[key] = old.get(key) if silent else value
        if _plain(old.get(key)) == _plain(merged[key]):
            merged[key] = old.get(key)  # Only written differently.
    if kind == "skill":
        merged["name"], merged["aliases"] = old["name"], old["aliases"]
    return merged


def compare(ws: CandidateWorkspace, draft: ProfileFile) -> Comparison:
    facts = [f for f in ws.facts() if f.kind in READ]
    refused = {f.fingerprint for f in facts if f.status == "rejected"}
    known = [f for f in facts if f.status != "rejected"]
    found = [c for c in draft.facts() if c.kind in READ]

    pairs = sorted(
        (
            (-_likeness(old.kind, old.content, new.model_dump(mode="json")), n, m)
            for n, new in enumerate(found)
            for m, old in enumerate(known)
            if new.kind == old.kind
        ),
    )
    partner: dict[int, int] = {}
    for likeness, n, m in pairs:
        if -likeness >= 3 and n not in partner and m not in partner.values():
            partner[n] = m

    changes, same, ignored = [], 0, 0
    for n, new in enumerate(found):
        if n not in partner:
            if ws.fingerprint(new) in refused:
                ignored += 1
            else:
                changes.append(Change("new", new))
            continue
        old = known[partner[n]]
        merged = _merge(old.kind, old.content, new.model_dump(mode="json"))
        fields = tuple(
            (k, old.content.get(k), v)
            for k, v in merged.items()
            if v != old.content.get(k) and k != "kind"
        )
        if not fields:
            same += 1
        elif ws.fingerprint(new) in refused:
            ignored += 1  # The version the candidate has already corrected.
        else:
            changes.append(Change("changed", _CONTENT.validate_python(merged), old, fields))
    for m, old in enumerate(known):
        if m not in partner.values() and old.kind not in (
            "contact",
            "certification",
            "professional_development",
            "publication",
            "professional_link",
            "needs_classification",
        ):
            changes.append(Change("missing", _CONTENT.validate_python(old.content), old))
    order = {"new": 0, "changed": 1, "missing": 2}
    changes.sort(key=lambda c: (order[c.action], READ.index(c.content.kind)))
    return Comparison(changes, same, ignored)


def apply(ws: CandidateWorkspace, changes: Iterable[Change], source: str) -> int:
    """Carry out what the candidate chose and declared to be true. Returns how many need a check."""
    to_check = 0
    counts = {"new": 0, "changed": 0, "missing": 0}
    for change in changes:
        counts[change.action] += 1
        if change.action == "missing":
            ws.set_fact_status(change.old.id, "rejected")
        elif change.action == "changed":
            ws.correct_fact(change.old.id, change.content)
        else:
            fact = ws.add_fact(change.content, f"resume: {source}"[:200])
            if change.doubts:
                to_check += 1  # Possibly misread, so it has to be looked at on its own.
            else:
                ws.set_fact_status(fact.id, "verified")
    ws.audit("candidate", "resume.compared", detail={"chosen": counts})
    ws.session.flush()
    return to_check
