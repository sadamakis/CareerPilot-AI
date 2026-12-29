"""Tailoring: what may change, how it is counted, and that nothing else can change unnoticed."""

import io
import zipfile
from types import SimpleNamespace

import pytest
from docx import Document
from executives import (
    ANALYTICS,
    EVERYBODY,
    FINANCE,
    OPERATIONS,
    PEOPLE,
    POSTINGS,
    TECHNOLOGY,
    resume_of,
    with_tracked_change,
)

from careerpilot.automation.documents import to_bytes
from careerpilot.claims import figures
from careerpilot.docx_text import (
    CannotChange,
    UnsupportedDocument,
    changed_words,
    differences,
    document_problem,
    measure,
    read_paragraphs,
    replace_text,
    words,
)
from careerpilot.schemas import Certification, Experience, Skill, Statement, Tailoring
from careerpilot.tailoring import (
    NOTHING,
    SkillList,
    apply,
    check,
    compose,
    find_areas,
    is_protected,
    own_change,
    protected_parts,
    suggest,
)

RULES = Tailoring(level=1, maximum_change=10)
MODERATE = Tailoring(level=2, maximum_change=10)


def confirmed(who):
    """The person's confirmed facts, without a database."""
    contents = [
        Experience(title=t, company=c, start="2010-01", end=None, highlights=b)
        for t, c, _, _, b in who.roles
    ]
    contents += [Skill(name=s, aliases=who.aliases.get(s, [])) for s in who.skills]
    contents += [Skill(name=s) for s in who.unlisted]
    contents += [Statement(text=s, use="summary") for s in who.prepared]
    contents.append(Certification(name=who.certification))
    return [
        SimpleNamespace(id=n, kind=c.kind, content=c.model_dump(mode="json"), fingerprint=str(n))
        for n, c in enumerate(contents, start=1)
    ]


def posting(identity):
    return SimpleNamespace(**next(p for p in POSTINGS if p["source_job_id"] == identity))


def proposal(who, identity, rules=RULES):
    return suggest(resume_of(who), posting(identity), confirmed(who), rules)


def paragraph(content, start):
    return next(p for p in read_paragraphs(content) if p.text.startswith(start))


# --- Counting ---


def test_what_counts_as_a_word():
    assert words("Grew sales to $2.5M (+35%), data-driven | - • “C++”.") == [
        "Grew", "sales", "to", "$2.5M", "+35%", "data-driven", "C++",
    ]  # fmt: skip
    assert words("-5% and 5%") == ["-5%", "and", "5%"]


@pytest.mark.parametrize(
    "before, after, count",
    [
        ("a b c", "a b c", 0),
        ("a b c", "a x b c", 1),
        ("a b c", "a c", 1),
        ("a b c", "a x c", 1),
        ("a b c", "a x y c", 2),
        ("a b c d", "d a b c", 2),  # One moved word: deleted and inserted.
        ("a b c", "c b a", 4),
        ("SQL, Python, Data Quality", "Data Quality, SQL, Python", 4),
        ("Led the team.", "Led the team", 0),
        ("the team", "The team", 1),
        ("saved 5%", "saved 50%", 1),
        ("one two", "three four five", 3),
        ("", "a b", 2),
    ],
)
def test_changed_words(before, after, count):
    assert changed_words(before, after) == count
    assert changed_words(after, before) == count


def test_the_agreed_example():
    """700 words, three moved skills of two words each: 12 words, 1.7 percent."""
    skills = "Alpha One, Beta Two, Gamma Three, Delta Four"
    assert changed_words(skills + ", Eta Five, Iota Six, Kappa Seven",
                         "Eta Five, Iota Six, Kappa Seven, " + skills) == 12  # fmt: skip


def test_headers_tables_and_text_boxes_are_counted():
    table = "\n".join(p.text for p in read_paragraphs(resume_of(FINANCE)))
    assert "$420M" in table and "robin-placeholder@example.com" in table
    manual = [p.part for p in read_paragraphs(resume_of(ANALYTICS))]
    assert {"word/header1.xml", "word/footer1.xml"} <= set(manual)
    box = [p for p in read_paragraphs(resume_of(TECHNOLOGY)) if p.text.startswith("AWS")]
    assert len(box) == 1 and not box[0].simple


# --- Changing only the words ---


@pytest.mark.parametrize("who", [OPERATIONS, ANALYTICS, FINANCE], ids=lambda w: w.layout)
def test_only_the_words_of_one_paragraph_change(who):
    original = resume_of(who)
    old = next(p for p in read_paragraphs(original) if p.text == who.summary)
    new = old.text.replace("years", "seasons")
    changed = replace_text(original, {old.key: new})
    assert differences(original, changed, {old.key: new}) == []
    assert differences(original, changed, {}) == [f"Unexpected text: {new[:80]}"]
    assert measure(original, changed).changed == 1
    with zipfile.ZipFile(io.BytesIO(original)) as a, zipfile.ZipFile(io.BytesIO(changed)) as b:
        different = [n for n in a.namelist() if a.read(n) != b.read(n)]
    assert different == ["word/document.xml"]
    assert replace_text(original, {old.key: new}) == changed  # Always the same file.


def test_text_with_mixed_formatting_is_not_changed():
    d = Document()
    p = d.add_paragraph("Known for ")
    p.add_run("bold").bold = True
    p.add_run(" plans")
    target = io.BytesIO()
    d.save(target)
    key = read_paragraphs(target.getvalue())[0].key
    with pytest.raises(CannotChange, match="more than one way"):
        replace_text(target.getvalue(), {key: "Known for modest ideas"})
    done = replace_text(target.getvalue(), {key: "Known for bold ideas"})
    assert read_paragraphs(done)[0].text == "Known for bold ideas"


def edited(content, edit):
    d = Document(io.BytesIO(content))
    edit(d)
    target = io.BytesIO()
    d.save(target)
    return target.getvalue()


def resaved(content):
    return edited(content, lambda d: None)


@pytest.mark.parametrize(
    "edit, expected",
    [
        (lambda d: setattr(d.paragraphs[8].runs[0], "text", "Lead 1,500 employees."), "Unexpected"),
        (lambda d: d.paragraphs[8]._p.getparent().remove(d.paragraphs[8]._p), "Paragraphs were"),
        (lambda d: setattr(d.paragraphs[8].runs[0], "bold", True), "formatting"),
        (lambda d: setattr(d.sections[0], "left_margin", 1), "formatting"),
        (lambda d: setattr(d.styles["Normal"].font, "size", 100000), "word/styles.xml"),
    ],
    ids=["figure", "missing bullet", "bold", "margin", "smaller font"],
)
def test_planted_errors_are_found(edit, expected):
    original = resaved(resume_of(OPERATIONS))
    assert differences(original, resaved(original), {}) == []
    found = differences(original, edited(original, edit), {})
    assert any(expected in f for f in found), found


# --- Documents that must not be touched ---


def test_documents_that_are_not_changed():
    original = resume_of(OPERATIONS)
    assert document_problem(original) is None
    assert "tracked changes" in document_problem(with_tracked_change(original))
    assert "not a Word document" in document_problem(b"%PDF-1.7 a resume")
    with pytest.raises(UnsupportedDocument):
        replace_text(with_tracked_change(original), {})


def test_a_document_that_loads_something_is_refused():
    """Word would otherwise contact another computer while making the PDF."""
    source, target = io.BytesIO(resume_of(OPERATIONS)), io.BytesIO()
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(target, "w") as b:
        for name in a.namelist():
            data = a.read(name)
            if name == "word/_rels/document.xml.rels":
                link = (b'<Relationship Id="rId99" Type="http://x/relationships/image" '
                        b'Target="http://example.com/a.png" TargetMode="External"/></Relationships>')  # fmt: skip
                data = data.replace(b"</Relationships>", link)
            b.writestr(name, data)
    assert "another place" in document_problem(target.getvalue())


# --- Sections and protection ---


@pytest.mark.parametrize("who", [OPERATIONS, ANALYTICS, FINANCE], ids=lambda w: w.layout)
def test_only_summary_and_skills_are_open(who):
    paragraphs = read_paragraphs(resume_of(who))
    areas = find_areas(paragraphs)
    texts = {area: [p.text for p in paragraphs if areas.get(p.key) == area]
             for area in ("summary", "skills")}  # fmt: skip
    assert texts["summary"] == [who.summary]
    assert ", ".join(who.skills).split(", ") == [
        i for t in texts["skills"] for i in SkillList.read(t).items
    ]
    facts = confirmed(who)
    for p in paragraphs:
        if p.key not in areas:
            assert protected_parts(p.text, None, facts) == [p.text]


def test_unclear_sections_and_text_boxes_lead_to_the_original():
    assert "cannot be recognized" in proposal(PEOPLE, "avery-madeup-1").reason
    assert proposal(TECHNOLOGY, "taylor-invented-1").changes == []


@pytest.mark.parametrize(
    "sentence, protected",
    [
        ("Known for calm judgement and clear communication across functions.", False),
        ("Led organizations of up to 1,400 people.", True),
        ("Doubled revenue in two years.", True),
        ("Turned around a failing division.", True),
        ("Worked for Northwind Example Logistics.", True),
        ("A certified PMP who likes order.", True),
        ("Holds an MBA from a good school.", True),
    ],
)
def test_protected_sentences(sentence, protected):
    assert is_protected(sentence, confirmed(OPERATIONS)) is protected


# --- Suggestions ---


def test_the_word_of_the_posting_is_suggested_for_the_same_skill():
    changes = proposal(ANALYTICS, "casey-fictional-1").changes
    terms = {(c.old, c.new) for c in changes if c.kind == "term"}
    assert terms == {("PowerBI", "Power BI"), ("ML", "machine learning")}
    assert all(c.fact_ids and "same skill" in c.reason for c in changes if c.kind == "term")


def test_skills_the_posting_asks_for_come_first():
    [change] = [c for c in proposal(OPERATIONS, "jordan-sample-2").changes if c.kind == "order"]
    assert change.after.startswith("Lean, Process improvement, Strategic planning")
    assert sorted(change.after.split(", ")) == sorted(change.before.split(", "))
    assert "Lean" in change.reason


def test_a_prepared_sentence_replaces_only_an_unprotected_one():
    [change] = [c for c in proposal(OPERATIONS, "jordan-sample-1").changes if c.kind == "sentence"]
    assert change.old.startswith("Known for calm") and change.new == OPERATIONS.prepared[0]
    assert "22 years in regulated" in change.after and "$310M" in change.after


def test_nothing_is_suggested_without_a_clear_benefit():
    for identity in ("jordan-sample-3", "jordan-sample-5", "casey-fictional-5"):
        who = next(e for e in EVERYBODY if identity.startswith(e.slug))
        result = proposal(who, identity)
        assert (result.changes, result.reason) == ([], NOTHING), identity


@pytest.mark.parametrize(
    "line", ["Certifications: PMP, CPA, CFA", "PMP, CPA, CFA", "Languages: English, French, German",
             "English, French (fluent), German"],
)  # fmt: skip
def test_skills_are_not_added_to_other_lists(line):
    d = Document()
    for heading, text in (("Summary", OPERATIONS.summary), ("Skills", "Tools: Lean, Jira, Excel"),
                          (None, line), ("Experience", "Chief of something long and wordy here")):  # fmt: skip
        if heading:
            d.add_heading(heading, 1)
        d.add_paragraph(text)
    original = to_bytes(d)
    result = suggest(original, posting("jordan-sample-1"), confirmed(OPERATIONS), MODERATE)
    added = [c for c in result.changes if c.kind == "skill"]
    assert added and all(c.before.startswith("Tools:") for c in added)


def test_a_sentence_with_a_written_figure_is_protected():
    assert is_protected("Finance professional with twenty years of experience.", [])


def test_missing_skills_only_at_level_two():
    assert not [c for c in proposal(FINANCE, "robin-placeholder-2").changes if c.kind == "skill"]
    [change] = [
        c for c in proposal(FINANCE, "robin-placeholder-2", MODERATE).changes if c.kind == "skill"
    ]
    assert change.after == change.before + "; IFRS"
    # Asked for, but not confirmed: never added.
    result = proposal(OPERATIONS, "jordan-sample-4", MODERATE)
    assert "Jira" not in " ".join(c.after for c in result.changes)


def test_level_zero_and_the_limit():
    assert proposal(ANALYTICS, "casey-fictional-1", Tailoring(level=0)).changes == []
    tight = proposal(ANALYTICS, "casey-fictional-1", Tailoring(maximum_change=0.5))
    assert tight.too_many > 0
    none = proposal(ANALYTICS, "casey-fictional-1", Tailoring(maximum_change=0))
    assert none.changes == [] and "exceed your limit" in none.reason


def test_a_list_that_reads_as_a_sentence_is_left_alone():
    assert SkillList.read("SQL, Python, and Tableau") is None
    assert SkillList.read("We use SQL; Python, Tableau") is None
    assert SkillList.read("Python (pandas, NumPy), SQL, R").items[0] == "Python (pandas, NumPy)"
    line = SkillList.read("Tools: SQL | Python | R.")
    assert line.write(reversed(line.items)) == "Tools: R | Python | SQL."


# --- The check of the finished document ---


@pytest.mark.parametrize("rules", [RULES, MODERATE], ids=["minimal", "moderate"])
@pytest.mark.parametrize("job", POSTINGS, ids=lambda p: p["source_job_id"])
def test_every_suggestion_passes_the_independent_check(job, rules):
    who = next(e for e in EVERYBODY if e.slug == job["who"])
    original, facts = resume_of(who), confirmed(who)
    changes = suggest(original, SimpleNamespace(**job), facts, rules).changes
    if not changes:
        return
    result = check(original, apply(original, changes), changes, facts, rules)
    assert result.problems == [] and result.altered == []
    assert 0 < result.measure.percent <= 10
    # Each one also works alone, because the candidate can refuse the others.
    for change in changes:
        alone = check(original, apply(original, [change]), [change], facts, rules)
        assert alone.problems == [], change


def test_a_protected_change_needs_its_own_approval():
    original, facts = resume_of(OPERATIONS), confirmed(OPERATIONS)
    bullet = paragraph(original, "Cut the cost per shipment")
    change = own_change(original, bullet.key, bullet.text.replace("18%", "28%"), facts)
    assert change.protected
    finished = apply(original, [change])
    result = check(original, finished, [change], facts, MODERATE)
    # 28% is nowhere confirmed, so approving it is not enough.
    assert result.problems == ["28%: not in your confirmed facts"]
    assert result.altered == ["18% → 28%"]
    hidden = check(
        original, finished, [change.model_copy(update={"protected": False})], facts, MODERATE
    )
    assert any("protected statement" in p for p in hidden.problems)
    assert any("figure is missing" in p for p in hidden.problems)


@pytest.mark.parametrize(
    "start, old, new",
    [
        ("Master of Business", "Master of", "Honorary Master of"),
        ("Chief Operating Officer |", "Chief Operating", "Group Chief Operating"),
        ("Cut the cost per shipment", "Cut the cost", "Personally cut the cost"),
        ("Operations executive", "Led organizations", "Successfully led organizations"),
        ("Operations executive", " and budgets of $310M.", "."),
    ],
)
def test_words_added_to_something_protected_change_it_too(start, old, new):
    original, facts = resume_of(OPERATIONS), confirmed(OPERATIONS)
    p = paragraph(original, start)
    change = own_change(original, p.key, p.text.replace(old, new), facts)
    assert change.protected
    hidden = change.model_copy(update={"protected": False})
    problems = check(original, apply(original, [hidden]), [hidden], facts, MODERATE).problems
    assert any("protected statement has changed" in p for p in problems)


def test_a_certification_in_the_skills_is_protected():
    original = resume_of(OPERATIONS)
    line = paragraph(original, "Strategic planning")
    with_pmp = replace_text(original, {line.key: "Strategic planning, PMP, Lean, Mentoring"})
    facts = confirmed(OPERATIONS)
    change = own_change(with_pmp, line.key, "Strategic planning, Lean, Mentoring", facts)
    assert change.protected
    change = own_change(with_pmp, line.key, "PMP, Strategic planning, Lean", facts)
    assert not change.protected  # Only an ordinary skill is gone.


def test_a_change_only_fits_the_resume_it_was_made_for():
    facts = confirmed(OPERATIONS)
    first, second = resume_of(OPERATIONS), resume_of(ANALYTICS)
    bullet = paragraph(first, "Cut the cost per shipment")
    change = own_change(first, bullet.key, bullet.text.replace("Cut", "Lowered"), facts)
    with pytest.raises(CannotChange, match="has changed since"):
        apply(second, [change])
    with pytest.raises(CannotChange, match="has changed since"):
        check(second, second, [change], facts, MODERATE)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$4 M, $4 B, $4MM, $2.5bn", ["$4m", "$4b", "$4m", "$2.5b"]),
        ("€5mn and £5 million", ["€5m", "£5m"]),
        ("3x, 6.4 points, 10 percent", ["3x", "6.4points", "10%"]),
        ("twelve people, twenty-five sites, two minutes", ["12", "25", "2"]),
        ("maintenance and weight, one of them", []),
        ("a million, one hundred, five thousand, 5K", ["1m", "1hundred", "5k", "5k"]),
        ("50bps, 90 bps, 12 basis points", ["50bps", "90bps", "12bps"]),
        ("25yrs, 25 years, 40pct, USD 5M", ["25", "25", "40%", "$5m"]),
        ("B2B, COVID-19, 1st, 2015-2020, these two", ["1th", "2015", "2020"]),
    ],
)
def test_figures_keep_their_unit(text, expected):
    assert sorted(figures(text).elements()) == sorted(expected)


def test_own_changes_need_level_two_and_support():
    original, facts = resume_of(OPERATIONS), confirmed(OPERATIONS)
    summary = paragraph(original, "Operations executive")
    calm = summary.text.replace("calm judgement", "steady judgement")
    change = own_change(original, summary.key, calm, facts)
    assert not change.protected
    finished = apply(original, [change])
    assert check(original, finished, [change], facts, MODERATE).problems == []
    assert check(original, finished, [change], facts, RULES).problems == [
        "Your settings do not allow these changes"
    ]
    boast = summary.text.replace("calm judgement", "award-winning Snowflake projects")
    change = own_change(original, summary.key, boast, facts)
    problems = check(original, apply(original, [change]), [change], facts, MODERATE).problems
    assert {p.split(":")[0] for p in problems} == {"award-winning", "Snowflake"} or {
        p.split(":")[0] for p in problems
    } == {"award", "Snowflake"}


def test_the_limit_is_checked_on_the_finished_file():
    original, facts = resume_of(ANALYTICS), confirmed(ANALYTICS)
    changes = proposal(ANALYTICS, "casey-fictional-1").changes
    finished = apply(original, changes)
    size = measure(original, finished)
    exact = Tailoring(maximum_change=size.percent)
    assert not [p for p in check(original, finished, changes, facts, exact).problems if "%" in p]
    below = Tailoring(maximum_change=size.percent - 0.01)
    assert any("your limit" in p for p in check(original, finished, changes, facts, below).problems)


def test_an_added_or_lost_skill_is_found():
    original, facts = resume_of(OPERATIONS), confirmed(OPERATIONS)
    line = paragraph(original, "Strategic planning")
    [change] = [c for c in proposal(OPERATIONS, "jordan-sample-2").changes if c.kind == "order"]
    for wrong, expected in (
        (line.text.replace("Budgeting, ", ""), "A skill is missing: Budgeting"),
        (line.text + ", Juggling", "A skill was added: Juggling"),
    ):
        finished = replace_text(original, {line.key: wrong})
        assert expected in check(original, finished, [change], facts, RULES).problems


def test_refusing_everything_is_the_original():
    original = resume_of(OPERATIONS)
    assert compose(read_paragraphs(original), []) == {}
    assert differences(original, apply(original, []), {}) == []
