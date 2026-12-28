"""What a candidate would especially like, pointed out next to the score.

It never changes the score: how much a wish should count has not been measured.
"""

from __future__ import annotations

from careerpilot.schemas import Preferences
from careerpilot.text import contains_term


def preferred(company: str | None, description: str | None, wishes: Preferences) -> list[str]:
    """Which wishes this job meets, for example "employer: Example Bank"."""
    text = f"{company or ''}\n{description or ''}"
    return [
        *(f"employer: {c}" for c in wishes.preferred_companies if contains_term(c, company or "")),
        *(f"industry: {i}" for i in wishes.preferred_industries if contains_term(i, text)),
    ]
