"""Conservative, inexpensive preference checks for broad-search results."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

from careerpilot.matching.config import ScoringConfig
from careerpilot.matching.engine import (
    _score_compensation,
    _score_location,
    _score_seniority,
    _score_title,
    classify_role,
)
from careerpilot.schemas import CandidateProfile, JobPosting, RoleType
from careerpilot.sources.feeds import employer_key
from careerpilot.text import contains_term


@dataclass(frozen=True)
class PreferenceCheck:
    status: Literal["excluded", "potential", "needs_verification"]
    reasons: tuple[str, ...] = ()


def check_preferences(
    posting: JobPosting, profile: CandidateProfile, rules: ScoringConfig
) -> PreferenceCheck:
    prefs = profile.preferences
    excluded = {employer_key(c) for c in prefs.excluded_companies if c.strip()}
    if posting.company and employer_key(posting.company) in excluded:
        return PreferenceCheck("excluded", ("Excluded employer",))
    if any(contains_term(k, posting.title) for k in prefs.excluded_title_keywords if k.strip()):
        return PreferenceCheck("excluded", ("Excluded title keyword",))
    if posting.employment_type and prefs.employment_types:
        if posting.employment_type not in prefs.employment_types:
            return PreferenceCheck("excluded", ("Employment type is not accepted",))
    if posting.arrangement and prefs.arrangements and posting.arrangement not in prefs.arrangements:
        return PreferenceCheck("excluded", ("Working arrangement is not accepted",))

    salary = posting.salary
    invalid_pay = bool(
        salary and (
            any(
                not math.isfinite(value) or value <= 0
                for value in (salary.minimum, salary.maximum) if value is not None
            )
            or (
                salary.minimum is not None and salary.maximum is not None
                and salary.minimum > salary.maximum
            )
        )
    )
    pay = _score_compensation(posting, profile, rules) if not invalid_pay else None
    contract_pay = (
        _score_compensation(
            posting.model_copy(update={"employment_type": "contract"}), profile, rules
        )
        if not invalid_pay and posting.employment_type is None and prefs.contract_compensation
        else pay
    )
    if (
        pay is not None and pay[0] == 0 and salary and salary.maximum is not None
        and contract_pay is not None and contract_pay[0] == 0
    ):
        return PreferenceCheck("excluded", ("Stated maximum compensation is below the minimum",))

    reasons: list[str] = []
    targets = [title.strip() for title in prefs.target_titles if title.strip()]
    if not targets:
        targets = [title.strip() for title in profile.discovery.title_keywords if title.strip()]
    if targets:
        clean_profile = profile.model_copy(update={
            "preferences": prefs.model_copy(update={"target_titles": targets})
        })
        title_score = _score_title(posting, clean_profile)
        if title_score is not None and title_score[0] == 0:
            reasons.append("Title may not match the target roles")
    if prefs.minimum_level or prefs.maximum_level:
        known_level = any(
            re.search(level.pattern, posting.title, re.I) for level in rules.title_levels
        )
        level_score = _score_seniority(posting, profile, rules) if known_level else None
        if level_score is None or level_score[0] != 1:
            reasons.append("Seniority needs verification")
    if (
        prefs.requires_people_leadership
        and classify_role(posting, rules)[0] is not RoleType.PEOPLE_LEADER
    ):
        reasons.append("People leadership needs verification")
    if prefs.locations or prefs.arrangements:
        location = _score_location(posting, profile, rules)
        if location is not None and location[0] != 1:
            reasons.append("Location or working arrangement needs verification")
    if posting.arrangement == "remote" and prefs.remote_regions:
        if not posting.location or not any(
            contains_term(region, posting.location)
            for region in prefs.remote_regions if region.strip()
        ):
            reasons.append("Remote eligibility needs verification")
    elif posting.arrangement is None and prefs.remote_regions:
        reasons.append("Remote eligibility needs verification")
    if (prefs.employment_types or prefs.contract_compensation) and not posting.employment_type:
        reasons.append("Employment type is not stated")
    if invalid_pay or (pay is not None and (pay[0] is None or pay[0] == 0)):
        reasons.append("Compensation needs verification")
    if not posting.description_complete or not posting.description.strip():
        reasons.append("Full description is unavailable")
    return PreferenceCheck("needs_verification" if reasons else "potential", tuple(reasons))
