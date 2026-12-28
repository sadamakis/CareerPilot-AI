"""What each application platform and employer allows software to do.

A registry of reviewed evidence (defaults/sites.yaml), not a preference. Candidates decide what
they want; this decides what is possible. Neither can loosen the other.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Literal

import yaml

from careerpilot.schemas import Model

Status = Literal["authorized", "conditional", "manual_only", "unknown"]
Route = Literal["web_form", "api", "email"]
ROUTES: tuple[Route, ...] = ("web_form", "api", "email")
ROUTE_NAMES = {"web_form": "Web form", "api": "Official interface", "email": "Email"}
CAPABILITIES = ("discover", "inspect", "complete", "submit", "api")
STATUS_NAMES = {
    "authorized": "Authorized",
    "conditional": "Conditional",
    "manual_only": "Manual only",
    "unknown": "Unknown",
}
# Pretend platforms on this computer. In code rather than in the registry, so that editing the
# registry can never make a real platform count as simulated.
SIMULATED = frozenset({"testsite"})
_STRICTNESS = ("authorized", "conditional", "unknown", "manual_only")


class Permission(Model):
    status: Status = "unknown"
    basis: str = "This has not been reviewed."


class Source(Model):
    title: str
    url: str
    # When the publisher last changed it, if stated.
    dated: date | None = None


class SiteRule(Model):
    name: str = ""
    discover: Permission = Permission()
    inspect: Permission = Permission()
    complete: Permission = Permission()
    submit: Permission = Permission()
    api: Permission = Permission()
    access: str = ""
    sources: list[Source] = []
    reviewed: date | None = None
    review_by: date | None = None

    @property
    def classification(self) -> Status:
        """The best documented way to apply without a person."""
        if self.submit.status == "authorized":
            return "authorized"
        if {self.submit.status, self.api.status} & {"authorized", "conditional"}:
            return "conditional"
        return self.submit.status


@lru_cache
def registry_text() -> str:
    return files("careerpilot").joinpath("defaults", "sites.yaml").read_text(encoding="utf-8")


@lru_cache
def _registry() -> dict[str, dict[str, SiteRule]]:
    data = yaml.safe_load(registry_text())
    return {
        group: {key: SiteRule.model_validate(value) for key, value in data[group].items()}
        for group in ("platforms", "employers")
    }


def platforms() -> dict[str, SiteRule]:
    return _registry()["platforms"]


def employers() -> dict[str, SiteRule]:
    return _registry()["employers"]


def _current(permission: Permission, rule: SiteRule, today: date) -> Permission:
    expired = rule.review_by is not None and today >= rule.review_by
    if not expired or permission.status not in ("authorized", "conditional"):
        return permission
    return Permission(basis=f"The review from {rule.reviewed} is out of date.")


def site_rule(
    platform: str | None, employer: str | None = None, today: date | None = None
) -> SiteRule:
    """The rule in force. `employer` is an `employer_key`; it can only make the rule stricter."""
    today = today or date.today()
    rule = platforms().get(platform or "", SiteRule())
    extra = employers().get(employer or "", SiteRule())
    changes = {}
    for name in CAPABILITIES:
        permission = _current(getattr(rule, name), rule, today)
        if name in extra.model_fields_set:
            both = (permission, getattr(extra, name))
            permission = max(both, key=lambda p: _STRICTNESS.index(p.status))
        changes[name] = permission
    return rule.model_copy(update=changes)


def route_permissions(rule: SiteRule, route: Route, *, invited: bool = False) -> list[Permission]:
    """Everything that must be authorized to use this route.

    `invited`: the candidate confirmed that this posting asks for applications by email.
    """
    if route == "web_form":
        return [rule.complete, rule.submit]
    if route == "api":
        return [rule.api]
    if invited:
        return [Permission(status="authorized", basis="The posting asks for it.")]
    return [Permission(basis="No confirmed invitation in the posting.")]


def matrix(today: date | None = None) -> str:
    """Every reviewed platform as a Markdown table, also shown in docs/PLATFORMS.md."""
    columns = ["Discover", "Inspect form", "Fill in form", "Submit form", "API"]
    rows = [["Platform", "Overall", *columns], ["---"] * (len(columns) + 2)]
    for key, entry in platforms().items():
        if key in SIMULATED:
            continue
        rule = site_rule(key, today=today)
        statuses = [rule.classification, *(getattr(rule, c).status for c in CAPABILITIES)]
        rows.append([entry.name, *(STATUS_NAMES[s] for s in statuses)])
    return "\n".join("| " + " | ".join(row) + " |" for row in rows)
