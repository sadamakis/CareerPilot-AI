"""Places, as far as application questions need them."""

from __future__ import annotations

import re

from careerpilot.matching.config import load_scoring
from careerpilot.text import contains_term

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}  # fmt: skip

_SAME_COUNTRY = {
    "United States": ("United States", "United States of America", "USA", "US"),
    "United Kingdom": ("United Kingdom", "UK", "Great Britain"),
}
_US = r"\bU\.?S\.?(A\.?)?(?!\w)|\bUnited States\b"


def countries_in(text: str) -> set[str]:
    """Countries named in a text, with one name per country. US states count as the US."""
    found = {c for c in load_scoring().countries if contains_term(c, text)}
    if re.search(_US, text) or re.search(rf"[,-]\s*({'|'.join(US_STATES)})\b", text):
        found.add("United States")
    if "UK" in found:
        found.add("United Kingdom")
    return found - {"US", "USA", "UK"}


def country_names(country: str) -> tuple[str, ...]:
    """All the ways a form may list this country."""
    known = next(iter(countries_in(country)), country)
    return _SAME_COUNTRY.get(known, (known,))


def state_names(state: str) -> tuple[str, ...]:
    code = state.upper() if state.upper() in US_STATES else None
    code = code or next((c for c, n in US_STATES.items() if n.lower() == state.lower()), None)
    if code is None:
        return (state,)
    return (US_STATES[code], code, f"US {US_STATES[code]}", f"{US_STATES[code]} {code}")


def _spellings(place: str) -> tuple[str, ...]:
    """The usual ways a posting writes this place, the clearest one first."""
    for names in _SAME_COUNTRY.values():
        if place.lower() in (n.lower() for n in names):
            return names
    return state_names(place)[:2]


def with_short_forms(places: list[str]) -> list[str]:
    """Add the short forms of states and countries, so that "Florida" also finds "Tampa, FL"."""
    return list(dict.fromkeys(name for place in places for name in _spellings(place)))


def without_short_forms(places: list[str]) -> list[str]:
    return list(dict.fromkeys(_spellings(place)[0] for place in places))
