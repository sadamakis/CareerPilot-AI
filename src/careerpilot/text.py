"""Text handling and deterministic extraction of facts stated in a job description."""

from __future__ import annotations

import html
import re

from bs4 import BeautifulSoup

from careerpilot.schemas import Importance, JobPosting, Requirement, Salary

# --- HTML to structured plain text ------------------------------------------------------


def html_to_text(source: str, *, escaped: bool = False) -> str:
    """Convert to text, keeping headings as '## ' lines and list items as '- ' lines."""
    if escaped and re.search(r"&lt;/?\w+", source):
        source = html.unescape(source)
    soup = BeautifulSoup(source, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for tag in soup.find_all("br"):
        tag.replace_with("\n")
    for tag in soup.find_all(re.compile(r"^h[1-6]$")):
        tag.insert_before("\n## ")
        tag.insert_after("\n")
    for tag in soup.find_all("li"):
        tag.insert_before("\n- ")
        tag.insert_after("\n")
    for tag in soup.find_all(["p", "div", "ul", "ol", "tr"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = soup.get_text().replace("\xa0", " ")
    text = re.sub(r"(?m)^(- |## )\s*\n+\s*", r"\1", text)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line and line not in ("-", "##"))


def contains_term(term: str, text: str, *, case_sensitive: bool = False) -> bool:
    """Whole-term match that treats +, # and & as part of a word (C++, C#, R&D)."""
    flags = 0 if case_sensitive or len(term) <= 2 else re.IGNORECASE
    return bool(re.search(rf"(?<![\w&]){re.escape(term)}(?![\w+#&])", text, flags))


# --- Requirements -----------------------------------------------------------------------

_PREFERRED = re.compile(
    r"\b(preferred|nice[- ]to[- ]haves?|bonus|a plus|is a plus|desir(?:ed|able)|ideally"
    r"|advantage(?:ous)?|not required)\b",
    re.I,
)
_REQUIRED = re.compile(r"(?<!not )\b(required|must|mandatory|minimum|essential)\b", re.I)
_MANDATORY_HEADING = re.compile(
    r"\b(requirements?|(?<!preferred )qualifications?|must[- ]haves?|what you(?:'|’)?(?:ll)? "
    r"(?:need|bring)|what we(?:'|’)?re looking for|what we (?:need|look for)|who you are|you have"
    r"|about you|your (?:background|experience|profile)|skills|experience)\b",
    re.I,
)
_HEADING_WORDS = 9
_BOILERPLATE = re.compile(
    r"minimum requirements to be considered|preferred qualifications are a bonus|^#LI-"
    r"|\b(?:pay|equity) (?:grade|range)\b|\bequal opportunity\b",
    re.I,
)


def _heading(line: str) -> str | None:
    if line.startswith("## "):
        return line[3:]
    if line.startswith("- "):
        return None
    words = line.split()
    if line.endswith(":") and len(words) <= _HEADING_WORDS:
        return line[:-1]
    # An unmarked short line counts only if it is recognizably a section title.
    if len(words) <= 5 and not line.endswith((".", ",", ";")):
        if _MANDATORY_HEADING.search(line) or re.search(
            r"\b(responsibilities|benefits|about|nice to have|preferred|overview|perks)\b",
            line,
            re.I,
        ):
            return line
    return None


def _heading_importance(heading: str) -> Importance | None:
    if _PREFERRED.search(heading) and not _REQUIRED.search(heading):
        return Importance.PREFERRED
    if _MANDATORY_HEADING.search(heading):
        return Importance.MANDATORY
    return None


def extract_requirements(description: str) -> list[Requirement]:
    """Lines in requirement sections, plus explicitly required statements anywhere else."""
    found: dict[str, Requirement] = {}
    section: Importance | None = None
    in_list = False
    for line in description.splitlines():
        line = line.strip()
        if not line or _BOILERPLATE.search(line):
            continue
        if heading := _heading(line):
            section, in_list = _heading_importance(heading), False
            continue
        # Prose after a bulleted list is a new topic, even without a heading.
        if line.startswith("- "):
            in_list = True
        elif in_list:
            section = None
        text = re.sub(r"^[-•*·]\s*", "", line)
        if section is None:
            years = re.search(r"\b\d+\+? years?\b.*\b(experience|required)\b", text, re.I)
            binding = re.search(
                r"\b(is|are) required\b|\bmust (?:have|be|hold)\b|\bsponsorship\b|\bclearance\b",
                text,
                re.I,
            )
            if not (years or binding):
                continue
        importance = section or Importance.MANDATORY
        if _PREFERRED.search(text) and not _REQUIRED.search(text):
            importance = Importance.PREFERRED
        if len(text) >= 3:
            found.setdefault(text, Requirement(text=text[:600], importance=importance))
    return list(found.values())


# --- Pay, arrangement, employment type --------------------------------------------------

_CURRENCY = r"(?:CA\$|C\$|US\$|A\$|[$£€]|\b(?:USD|CAD|GBP|EUR|AUD)\b)"
_CURRENCY_CODES = {
    "CA$": "CAD", "C$": "CAD", "US$": "USD", "A$": "AUD", "$": "USD", "£": "GBP", "€": "EUR",
}  # fmt: skip
_AMOUNT = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:[ \t]?([kK])\b)?"
_NOT_SCALED = r"(?!\s?(?:million|billion|mm?\b|bn?\b|\+?\s?(?:million|billion)))"
_PAY = re.compile(
    rf"(?P<currency>{_CURRENCY})\s?{_AMOUNT}{_NOT_SCALED}"
    rf"(?:\s?(?:USD|CAD|GBP|EUR|AUD))?(?:\s?(?:per|/|an?)\s?(?:year|hour|annum|hr))?"
    rf"(?:\s*(?:-|–|—|to|and)\s*(?:{_CURRENCY})?\s?{_AMOUNT}{_NOT_SCALED})?"
    r"(?P<after>.{0,40})",
    re.I,
)
_PERIODS = (
    ("hour", r"(?:per|/|an?)\s*(?:hour|hr)\b|\bhourly\b"),
    ("day", r"(?:per|/|a)\s*day\b|\bdaily\b"),
    ("month", r"(?:per|/|a)\s*month\b|\bmonthly\b"),
    ("year", r"(?:per|/|a)\s*(?:year|annum|yr)\b|\bannual(?:ly|ized)?\b|\bbase\b|\bsalary\b"),
)


# Places where a bare "$" probably does not mean US dollars.
_OTHER_DOLLARS = re.compile(
    r"\b(Canada|Toronto|Vancouver|Montreal|Ottawa|Calgary|Ontario|Quebec|British Columbia|Australia"
    r"|Sydney|Melbourne|Brisbane|New Zealand|Auckland|Singapore|Hong Kong|Mexico)\b",
    re.I,
)
_NOT_BASE_PAY = re.compile(
    r"\b(bonus|stipend|reimburse\w*|equity|401|refresh|grant|stock|allowance)\b", re.I
)


def extract_salary(description: str, location: str = "") -> Salary | None:
    """Base pay stated in the text.

    Postings often list a range per region. Without knowing which applies, report the full
    span instead of the first (usually highest) one.
    """
    found: list[Salary] = []
    for match in _PAY.finditer(description):
        _, low, low_k, high, high_k, after = match.groups()
        minimum = float(low.replace(",", "")) * (1000 if low_k or (high and high_k) else 1)
        maximum = float(high.replace(",", "")) * (1000 if high_k else 1) if high else None
        line_start = description.rfind("\n", 0, match.start()) + 1
        before = description[max(line_start, match.start() - 60) : match.start()]
        context = before + match.group(0)
        period = next((p for p, pattern in _PERIODS if re.search(pattern, context, re.I)), None)
        if maximum is None and period is None:
            continue
        if _NOT_BASE_PAY.search(before[-30:]) or _NOT_BASE_PAY.search(after[:25]):
            continue
        if period is None:
            period = "year" if minimum >= 15_000 else "hour" if 10 <= minimum <= 500 else None
        plausible = {"year": (15_000, 5_000_000), "hour": (7, 1_000)}.get(period, (1, 1e6))
        if period is None or not plausible[0] <= minimum <= plausible[1]:
            continue
        if maximum is not None and maximum < minimum:
            continue
        symbol = match["currency"].upper()
        code = re.search(r"\b(USD|CAD|GBP|EUR|AUD)\b", match.group(0), re.I)
        currency = code[1].upper() if code else _CURRENCY_CODES.get(symbol, symbol)
        if symbol == "$" and not code and _OTHER_DOLLARS.search(location):
            currency = None
        found.append(Salary(minimum=minimum, maximum=maximum, currency=currency, period=period))
    if not found:
        return None
    first = found[0]
    same = [s for s in found if (s.currency, s.period) == (first.currency, first.period)]
    highest = max(s.maximum or s.minimum for s in same)
    lowest = min(s.minimum for s in same)
    return first.model_copy(
        update={"minimum": lowest, "maximum": highest if highest > lowest else first.maximum}
    )


def extract_arrangement(location: str, description: str) -> str | None:
    if re.search(r"\bhybrid\b", location, re.I):
        return "hybrid"
    if re.search(r"\bremote\b", location, re.I):
        return "remote"
    if re.search(r"\b(not (?:a |eligible for )?remote|no remote|remote (?:work )?is not)\b",
                 description, re.I):  # fmt: skip
        return "onsite"
    if re.search(r"\bhybrid (?:role|position|work|schedule|model|environment|working)"
                 r"|\d\+? days (?:a|per|each) week (?:in|on|at)", description, re.I):  # fmt: skip
        return "hybrid"
    if re.search(r"\b(?:fully|100%|completely) remote|remote (?:role|position|opportunity|job)"
                 r"|(?:role|position|job) is remote\b", description, re.I):  # fmt: skip
        return "remote"
    if re.search(r"\b(?:on-?site|in-office) (?:role|position|job)|(?:role|position) is on-?site\b",
                 description, re.I):  # fmt: skip
        return "onsite"
    return None


def extract_employment_type(title: str, description: str) -> str | None:
    text = f"{title}\n{description}"
    if re.search(r"\bintern(?:ship)?\b", title, re.I):
        return "internship"
    if re.search(r"\bcontract\b", title, re.I) or re.search(
        r"\b(?:\d+[- ]month|w-?2|1099|c2c) contract|contract (?:role|position|assignment|to hire)"
        r"|contract-to-hire|(?:employment|job) type: contract",
        text,
        re.I,
    ):
        return "contract"
    if re.search(r"\bpart[- ]time (?:role|position|job)|type: part[- ]time", text, re.I):
        return "part_time"
    if re.search(r"\b(?:permanent|full[- ]time)\b", text, re.I):
        return "permanent"
    return None


def enrich(posting: JobPosting) -> JobPosting:
    """Fill fields the source left blank from the text. Never overrides the source."""
    updates = {}
    if posting.salary is None:
        updates["salary"] = extract_salary(posting.description, posting.location or "")
    if posting.arrangement is None:
        updates["arrangement"] = extract_arrangement(posting.location or "", posting.description)
    if posting.employment_type is None:
        updates["employment_type"] = extract_employment_type(posting.title, posting.description)
    return posting.model_copy(update=updates)
