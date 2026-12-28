"""Decides whether the agent may submit an application without asking.

Default-deny: every condition must be shown to hold, and anything unknown counts against.
There is deliberately no AI here. A model may draft answers, but it cannot grant permission.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from careerpilot.modes import Mode, submission_problem
from careerpilot.schemas import AuthorizationRules, EvaluationResult, Importance, Match, Model
from careerpilot.sites import ROUTE_NAMES, SIMULATED, Route, route_permissions, site_rule

Category = Literal[
    "eligibility", "information", "declaration", "authorization", "duplicate", "unsupported",
    "verification", "permission", "limit", "form", "package", "mode", "stopped",
]  # fmt: skip


class FormField(Model):
    """`multiselect` allows several choices. `lookup` is a custom dropdown or a search box that only
    accepts entries it offers; it has no options if they appear while typing.
    """

    name: str
    label: str
    kind: Literal["text", "select", "radio", "checkbox", "file", "multiselect", "lookup"]
    required: bool = False
    options: list[str] = []
    # The site filled in a value before the candidate did anything.
    prefilled: bool = False
    accept: str = ""


class FormReport(Model):
    """What inspecting the real application form revealed."""

    fields: list[FormField] = []
    unsupported_fields: list[str] = []
    action: str | None = None
    unanswered_questions: list[str] = []
    unsupported_answers: list[str] = []
    declarations: list[str] = []
    requires_account: bool = False
    requires_assessment: bool = False
    # "challenge": a person must do something. "invisible": the site judges visitors silently.
    human_verification: Literal["none", "challenge", "invisible"] = "none"
    # Required fields that were not visible: field name -> label.
    hidden_required: dict[str, str] = {}
    last_page: bool = True
    has_next: bool = False
    # Later pages could not be reached, so there may be more questions.
    incomplete: bool = False


class Problem(Model):
    category: Category
    text: str


class Decision(Model):
    # needs_approval: every rule holds, and in supervised mode the candidate has the last word.
    outcome: Literal["authorized", "dry_run", "needs_approval", "exception"]
    reasons: list[str]
    problems: list[Problem] = []

    @property
    def only_stopped(self) -> bool:
        """Nothing speaks against the application itself; automation is stopped or paused."""
        return bool(self.problems) and {p.category for p in self.problems} == {"stopped"}


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def decide(
    rules: AuthorizationRules,
    evaluation: EvaluationResult,
    *,
    platform: str | None,
    employer: str | None,
    package_problems: list[str] | None,
    form: FormReport | None,
    form_inspected: bool,
    submitted_today: int,
    duplicates: list[str],
    employer_limits: list[str],
    today: date,
    verified_human: bool | None = None,
    ai_answers: int = 0,
    route: Route = "web_form",
    invited: bool = False,
    execution_mode: Mode = Mode.OFFLINE,
    approval_problem: str | None = "Not approved",
    stopped: str | None = None,
) -> Decision:
    """`verified_human` is None while approving, when there is nothing to verify yet.

    `route` is how the application would be sent. Permission for one route never covers another.
    `execution_mode` belongs to the installation; nothing a candidate sets can loosen it.
    `approval_problem` is None only if the candidate has approved exactly this application. It
    matters in supervised mode only, and never outweighs another rule.
    """
    problems: list[Problem] = []

    def add(category: Category, *texts: str) -> None:
        problems.extend(Problem(category=category, text=text) for text in texts)

    def require(condition: bool, category: Category, problem: str) -> None:
        if not condition:
            add(category, problem)

    if stopped:
        add("stopped", stopped)
    if problem := submission_problem(execution_mode, simulated=platform in SIMULATED):
        add("mode", problem)
    require(rules.mode != "off", "authorization", "Automatic applications are turned off")
    expired = rules.expires is not None and today > rules.expires
    require(not expired, "authorization", "The authorization has expired")

    require(not evaluation.blockers, "eligibility", "Blocked: " + "; ".join(evaluation.blockers))
    require(
        evaluation.score >= rules.minimum_score,
        "eligibility",
        f"Score {evaluation.score:g} is below {rules.minimum_score:g}",
    )
    require(
        evaluation.confidence >= rules.minimum_confidence,
        "eligibility",
        f"Confidence {evaluation.confidence:g} is below {rules.minimum_confidence:g}",
    )

    mandatory = [r for r in evaluation.requirements if r.importance is Importance.MANDATORY]
    missing = [r.text for r in mandatory if r.match is Match.MISSING]
    unconfirmed = [
        r.text
        for r in mandatory
        if r.match in (Match.UNCERTAIN, Match.TRANSFERABLE)
        or (
            r.source == "ai"
            and r.match is Match.MET
            and not rules.allow_ai_interpreted_requirements
        )
    ]
    require(not missing, "eligibility", f"{len(missing)} mandatory requirement(s) not met")
    require(
        rules.allow_unconfirmed_requirements or not unconfirmed,
        "eligibility",
        f"{len(unconfirmed)} mandatory requirement(s) could not be confirmed",
    )
    for name in ("leadership", "location", "compensation"):
        dimension = evaluation.dimension(name)
        allowed = name == "compensation" and rules.allow_unknown_compensation
        unknown = dimension is not None and dimension.score is None
        require(allowed or not unknown, "eligibility", f"{name.capitalize()} is unclear")

    site = site_rule(platform, employer, today)
    name = site.name or (platform or "this website").capitalize()
    # Filling in and sending are both needed; the strictest one explains why not.
    steps = {p.status: p for p in route_permissions(site, route, invited=invited)}
    how = "" if route == "web_form" else f" by {ROUTE_NAMES[route].lower()}"
    if step := steps.get("manual_only"):
        add("permission", f"{name} does not permit automated applications{how} here. {step.basis}")
    elif "unknown" in steps:
        add("permission", f"It is not confirmed that {name} permits automated applications{how}")
    elif step := steps.get("conditional"):
        add("permission", f"{name} permits this only under a condition. {step.basis}")
    require(route == "web_form", "unsupported", f"CareerPilot cannot send applications{how}")
    require(
        platform in rules.allowed_platforms,
        "authorization",
        f"Platform {platform or 'unknown'} is not on the candidate's allowed list",
    )

    if package_problems is None:
        add("package", "No application package has been prepared")
    if form is None:
        add("form", "The application form has not been inspected")
    else:
        if not form_inspected:
            add("form", "Only the published questions are known; the form has not been inspected")
        open_ = form.unanswered_questions
        require(not open_, "information", f"Required but unanswered: {'; '.join(open_)}")
        cannot = form.unsupported_fields
        require(not cannot, "unsupported", f"Cannot be filled in: {'; '.join(cannot)}")
        lacking = len(form.unsupported_answers)
        require(not lacking, "information", f"{lacking} answer(s) lack a confirmed fact")
        approved = {_normalized(d) for d in rules.approved_declarations}
        new = [d for d in form.declarations if _normalized(d) not in approved]
        require(not new, "declaration", f"Declarations not pre-approved: {'; '.join(new)}")
        account = rules.allow_account_creation or not form.requires_account
        require(account, "verification", "The site requires a new account")
        require(not form.requires_assessment, "unsupported", "The application has an assessment")
        require(not form.incomplete, "information", "Later pages of the form have not been read")
        require(
            form.human_verification != "invisible",
            "verification",
            "The site checks silently for human visitors; submit it yourself",
        )
        require(
            form.human_verification != "challenge" or verified_human is not False,
            "verification",
            "The human verification has not been completed",
        )

    require(
        rules.allow_ai_matched_answers or not ai_answers,
        "information",
        f"{ai_answers} answer(s) matched by AI need your approval",
    )
    add("package", *(package_problems or []))
    add("duplicate", *duplicates)
    add("limit", *employer_limits)
    require(
        submitted_today < rules.maximum_per_day,
        "authorization",
        f"The daily limit of {rules.maximum_per_day} has been reached",
    )

    if problems:
        texts = [p.text for p in problems]
        return Decision(outcome="exception", reasons=texts, problems=problems)
    if rules.mode == "supervised" and approval_problem:
        return Decision(outcome="needs_approval", reasons=[approval_problem])
    outcome = "authorized" if rules.mode in ("auto", "supervised") else "dry_run"
    return Decision(outcome=outcome, reasons=["All authorization rules are satisfied"])
