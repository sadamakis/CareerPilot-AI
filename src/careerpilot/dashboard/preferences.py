"""What the candidate is looking for, and how CareerPilot may apply, as an ordinary form.

Settings that are not on the form keep their value. They can be changed in the profile text.
"""

from __future__ import annotations

import streamlit as st

from careerpilot import modes
from careerpilot.dashboard.common import lines, readable, saving
from careerpilot.matching.config import load_scoring
from careerpilot.places import with_short_forms, without_short_forms
from careerpilot.schemas import CandidateProfile
from careerpilot.services import save_settings
from careerpilot.sites import platforms, site_rule
from careerpilot.workspace import CandidateWorkspace

_LEVELS = {
    "vp": "Vice president",
    "svp": "Senior vice president",
    "c_level": "Executive (CEO, CFO)",
}
_ARRANGEMENTS = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}
_EMPLOYMENT = {
    "permanent": "Permanent",
    "contract": "Contract",
    "temporary": "Temporary",
    "part_time": "Part-time",
    "internship": "Internship",
}
_PERIODS = {"year": "per year", "month": "per month", "day": "per day", "hour": "per hour"}
_MODES = {
    "off": "I apply myself. CareerPilot prepares everything",
    "supervised": "CareerPilot applies, but asks me before each application",
    "auto": "CareerPilot applies by itself, within the limits below",
}
_REPORT_ONLY = {"dry_run": "CareerPilot only reports what it would send"}


def _level(name: str | None) -> str:
    return _LEVELS.get(name, readable(name)) if name else "No preference"


def _pay(columns, label: str, pay: dict, owner: str) -> dict:
    amount = columns[0].number_input(
        label, min_value=0.0, value=pay.get("minimum"), step=1000.0, format="%.0f",
        placeholder="No minimum",
    )  # fmt: skip
    currency = columns[1].text_input("Currency", pay.get("currency") or "USD", key=f"{owner}-cur")
    period = columns[2].selectbox(
        "Period", list(_PERIODS), list(_PERIODS).index(pay.get("period") or "year"),
        format_func=_PERIODS.get, key=f"{owner}-per",
    )  # fmt: skip
    return {"minimum": amount or None, "currency": currency.strip().upper(), "period": period}


def _websites(chosen: list[str]) -> list[str]:
    """Only websites known to permit it, plus whatever was chosen before."""
    allowed = [k for k in platforms() if site_rule(k).submit.status == "authorized"]
    return list(dict.fromkeys([*allowed, *chosen]))


def preferences_page(ws: CandidateWorkspace) -> None:
    profile = ws.profile
    data = profile.model_dump(mode="json")
    wishes, rules = data["preferences"], data["authorization"]
    scoring, defaults = load_scoring(profile.scoring), load_scoring()
    bands = scoring.recommendation
    owner = f"wishes-{ws.candidate.id}"
    st.caption(
        "Leave empty whatever does not matter to you. In the large boxes, write one entry per line."
    )
    with st.form(owner):
        st.subheader("The job")
        left, right = st.columns(2)
        titles = left.text_area(
            "Job titles you want", "\n".join(wishes["target_titles"]),
            placeholder="Analytics Manager\nData Manager",
        )  # fmt: skip
        avoid = right.text_area(
            "Reject jobs with these words in the title",
            "\n".join(wishes["excluded_title_keywords"]), placeholder="intern\nsales",
        )  # fmt: skip
        levels = [None, *scoring.levels]
        lowest = left.selectbox(
            "Lowest level", levels, levels.index(wishes["minimum_level"]), format_func=_level
        )
        highest = right.selectbox(
            "Highest level", levels, levels.index(wishes["maximum_level"]), format_func=_level
        )
        employment = left.multiselect(
            "Kind of job", list(_EMPLOYMENT), wishes["employment_types"],
            format_func=_EMPLOYMENT.get, placeholder="Any",
        )  # fmt: skip
        leads = right.checkbox(
            "Only jobs where I lead people", wishes["requires_people_leadership"]
        )

        st.subheader("Where")
        arrangements = st.multiselect(
            "How you want to work", list(_ARRANGEMENTS), wishes["arrangements"],
            format_func=_ARRANGEMENTS.get, placeholder="Any",
        )  # fmt: skip
        left, right = st.columns(2)
        places = left.text_area(
            "Places for hybrid or on-site work",
            "\n".join(without_short_forms(wishes["locations"])), placeholder="Tampa\nFlorida",
        )  # fmt: skip
        regions = right.text_area(
            "Countries where you may work remotely",
            "\n".join(without_short_forms(wishes["remote_regions"])), placeholder="United States",
        )  # fmt: skip
        st.caption("Short forms such as FL, US and USA are added for you.")

        st.subheader("Pay")
        pay = _pay(st.columns(3), "Lowest pay you accept", wishes["compensation"], f"{owner}-pay")
        st.caption("Private. What you tell employers is on the page My answers.")
        with st.expander("Different pay for contract work"):
            contract = _pay(
                st.columns(3), "Lowest pay for contracts",
                wishes["contract_compensation"] or {"period": "hour"}, f"{owner}-contract",
            )  # fmt: skip

        st.subheader("Employers and industries")
        left, right = st.columns(2)
        liked = left.text_area("Employers you prefer", "\n".join(wishes["preferred_companies"]))
        unwanted = right.text_area(
            "Employers you do not want", "\n".join(wishes["excluded_companies"])
        )
        industries = left.text_area(
            "Industries you would like to work in", "\n".join(wishes["preferred_industries"])
        )
        st.caption(
            "Preferred employers and industries are pointed out, but do not change the score. "
            "Industries you have already worked in belong on the page My facts."
        )

        st.subheader("When is a job a good match?")
        a, b, c = st.columns(3)
        strong = a.number_input("Strong, from score", 0.0, 100.0, bands.strong, 1.0, "%.0f")
        good = b.number_input("Good, from score", 0.0, 100.0, bands.good, 1.0, "%.0f")
        possible = c.number_input("Possible, from score", 0.0, 100.0, bands.possible, 1.0, "%.0f")

        st.subheader("Who applies?")
        if modes.current() is modes.Mode.OFFLINE:
            st.info(
                "Today CareerPilot can only apply to simulated employers, for testing. For real "
                "jobs, choose the first option."
            )
        choices = _MODES | (_REPORT_ONLY if rules["mode"] == "dry_run" else {})
        mode = st.radio(
            "Who applies?", list(choices), list(choices).index(rules["mode"]),
            format_func=choices.get, label_visibility="collapsed",
        )  # fmt: skip
        with st.expander("Limits, if CareerPilot applies"):
            a, b, c = st.columns(3)
            per_day = a.number_input("At most per day", 0, None, rules["maximum_per_day"])
            score = b.number_input(
                "Only from this score", 0.0, 100.0, rules["minimum_score"], 1.0, "%.0f"
            )
            confidence = c.number_input(
                "Only from this confidence (%)", 0.0, 100.0,
                round(rules["minimum_confidence"] * 100, 1), 5.0, "%.0f",
            )  # fmt: skip
            websites = st.multiselect(
                "Websites CareerPilot may use", _websites(rules["allowed_platforms"]),
                rules["allowed_platforms"],
                format_func=lambda k: platforms()[k].name if k in platforms() else k,
                placeholder="None",
                help="Only websites that are known to permit it are offered.",
            )  # fmt: skip
            until = st.date_input("Until (empty means no end)", profile.authorization.expires)
        agreed = st.checkbox(
            "If CareerPilot applies by itself: I authorize this, within these limits",
            rules["mode"] == "auto",
        )
        if not st.form_submit_button("Save my job search", type="primary"):
            return

    with saving(ws.session, "Saved. All jobs have been scored again."):
        if mode == "auto" and not agreed:
            raise ValueError("Tick the authorization if CareerPilot should apply by itself")
        both = {c.lower() for c in lines(liked)} & {c.lower() for c in lines(unwanted)}
        if both:
            raise ValueError(f"Both preferred and unwanted: {', '.join(sorted(both))}")
        wishes |= {
            "target_titles": lines(titles),
            "excluded_title_keywords": lines(avoid),
            "minimum_level": lowest,
            "maximum_level": highest,
            "requires_people_leadership": leads,
            "compensation": pay,
            "contract_compensation": contract if contract["minimum"] else None,
            "locations": with_short_forms(lines(places)),
            "remote_regions": with_short_forms(lines(regions)),
            "arrangements": arrangements,
            "employment_types": employment,
            "preferred_companies": lines(liked),
            "excluded_companies": lines(unwanted),
            "preferred_industries": lines(industries),
        }
        rules |= {
            "mode": mode,
            "maximum_per_day": per_day,
            "minimum_score": score,
            "minimum_confidence": round(confidence / 100, 3),
            "allowed_platforms": websites,
            "expires": until,
        }
        # Store only what differs from CareerPilot's own values.
        own = {"strong": strong, "good": good, "possible": possible}
        kept = data["scoring"].get("recommendation", {}).items()
        thresholds = {k: v for k, v in kept if k not in own}
        thresholds |= {k: v for k, v in own.items() if v != getattr(defaults.recommendation, k)}
        data["scoring"].pop("recommendation", None)
        if thresholds:
            data["scoring"]["recommendation"] = thresholds
        load_scoring(data["scoring"])
        save_settings(ws, CandidateProfile.model_validate(data))
