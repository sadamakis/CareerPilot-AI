"""Five fictional executives, their resumes in different layouts, and fictional postings.

Nobody here exists. The layouts are the point: plain, formatted by hand, tables, and two that cannot
be changed safely.
"""

import io
from dataclasses import dataclass, field

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from careerpilot.automation.documents import to_bytes


@dataclass
class Executive:
    slug: str
    name: str
    layout: str
    summary: str
    skills: list[str]
    roles: list[tuple[str, str, str, str, list[str]]]
    education: str
    certification: str
    # Prepared by the candidate: summary sentences, sentences for letters, other accomplishments.
    prepared: list[str] = field(default_factory=list)
    letter: list[str] = field(default_factory=list)
    results: list[tuple[str, str]] = field(default_factory=list)
    # Confirmed skills that the resume does not mention, or calls differently.
    aliases: dict[str, list[str]] = field(default_factory=dict)
    unlisted: list[str] = field(default_factory=list)


OPERATIONS = Executive(
    "jordan-sample", "Jordan Sample", "plain",
    "Operations executive with 22 years in regulated industries. Known for calm judgement and clear "
    "communication across functions. Led organizations of up to 1,400 people and budgets of $310M.",
    ["Strategic planning", "Vendor governance", "Budgeting", "Change management", "Lean",
     "Process improvement", "Supply chain", "Six Sigma"],
    [
        ("Chief Operating Officer", "Northwind Example Logistics", "January 2018", "Present", [
            "Lead 1,400 employees in 11 sites with a yearly operating budget of $310M.",
            "Cut the cost per shipment by 18% in three years while on-time delivery rose from 91% to 97.5%.",
            "Moved four regional warehouses into one network without losing a single key customer.",
            "Negotiated carrier contracts worth $64M, saving $7.2M a year from the first quarter.",
            "Built a safety program that reduced reportable incidents by 43% in 24 months.",
        ]),
        ("Vice President, Operations", "Placeholder Freight Group", "March 2011", "December 2017", [
            "Turned around a division with a loss of $9M into a profit of $5.4M within two years.",
            "Opened 6 distribution centers on schedule and 4% below the approved budget of $48M.",
            "Introduced daily performance reviews that were later adopted by the whole group.",
            "Managed 380 people through a merger and kept 94% of the critical staff.",
        ]),
        ("Director, Service Delivery", "Sample Parcel Company", "June 2004", "February 2011", [
            "Raised customer satisfaction from 71 to 88 points across 2.1 million deliveries a year.",
            "Redesigned the night operation, which shortened the average transit time by 9 hours.",
            "Trained 45 supervisors who later filled most of the regional management positions.",
        ]),
    ],
    "Master of Business Administration, Example State University",
    "PMP",
    prepared=["Comfortable with supply chain resilience, procurement governance and logistics networks."],
    letter=["I value plain words and decisions that hold."],
    results=[("Northwind Example Logistics", "Recovered $3.1M in disputed carrier charges within one year.")],
    unlisted=["Procurement"],
)  # fmt: skip

ANALYTICS = Executive(
    "casey-fictional", "Casey Fictional", "manual",
    "Analytics leader with 16 years in insurance and banking. A pragmatic partner for business teams "
    "who value evidence. Built three analytics organizations from the ground up.",
    ["SQL", "Python", "ML", "PowerBI", "Tableau", "Snowflake", "Data governance", "Forecasting"],
    [
        ("Senior Vice President, Analytics", "Fictional Mutual Insurance", "May 2017", "Present", [
            "Lead 62 analysts and engineers in 4 teams with a yearly budget of $14.5M.",
            "Built a pricing model that improved the loss ratio by 3.2 points, worth $26M a year.",
            "Reduced fraud losses by 31% by scoring every claim within two minutes of its arrival.",
            "Replaced 140 manual reports with 12 dashboards used by 900 managers every week.",
            "Won the group's innovation award for a claims triage service that saved 41,000 hours.",
        ]),
        ("Director, Customer Analytics", "Sample Bank Holdings", "August 2011", "April 2017", [
            "Increased retention by 6.4 points through models that covered 3.8 million customers.",
            "Grew the team from 5 to 28 people and kept yearly turnover below 7%.",
            "Presented quarterly findings to the board's risk committee for five years.",
        ]),
        ("Manager, Reporting", "Placeholder Credit Union", "January 2008", "July 2011", [
            "Shortened the monthly closing report from 9 days to 2 days.",
            "Introduced the first common definitions of 60 key figures across all departments.",
        ]),
    ],
    "Master of Science in Statistics, Fictional Institute of Technology",
    "CFA",
    prepared=["Practised in machine learning governance, model risk and responsible reporting to regulators."],
    letter=["I like problems where the data is messy and the decision is urgent."],
    results=[("Fictional Mutual Insurance", "Passed 3 regulatory model reviews in a row without a finding.")],
    aliases={"PowerBI": ["Power BI"], "ML": ["machine learning"]},
    unlisted=["Model risk"],
)  # fmt: skip

FINANCE = Executive(
    "robin-placeholder", "Robin Placeholder", "table",
    "Finance executive with 19 years in listed and private companies. Trusted adviser to boards, "
    "lenders and auditors in demanding situations. Raised $420M of capital in five transactions.",
    ["Treasury", "GAAP", "Investor relations", "FP&A", "Budgeting", "Financial reporting",
     "Valuation", "Tax planning"],
    [
        ("Chief Financial Officer", "Invented Medical Devices", "February 2016", "Present", [
            "Raised $260M in two rounds and lowered the average cost of debt from 7.1% to 4.6%.",
            "Led the finance side of 5 acquisitions with a combined value of $185M.",
            "Shortened the quarterly close from 14 to 6 working days with the same 38 people.",
            "Improved free cash flow by $22M within 18 months by renegotiating payment terms.",
        ]),
        ("Vice President, Finance", "Example Consumer Brands", "July 2009", "January 2016", [
            "Managed budgets of $640M in 9 countries with a forecast accuracy of 98%.",
            "Closed 3 unprofitable product lines, which raised the operating margin by 2.8 points.",
            "Built the first investor relations function and tripled analyst coverage.",
        ]),
        ("Controller", "Sample Industrial Works", "April 2005", "June 2009", [
            "Passed 4 yearly audits without a material weakness.",
            "Automated 70% of the account reconciliations and saved 5,200 hours a year.",
        ]),
    ],
    "Bachelor of Science in Accounting, Placeholder University",
    "CPA",
    prepared=["At home in financial planning, treasury risk and audit committee reporting."],
    letter=["I explain numbers so that people can act on them."],
    results=[("Invented Medical Devices", "Refinanced $90M of loans four months before they were due.")],
    aliases={"FP&A": ["financial planning and analysis"]},
    unlisted=["IFRS"],
)  # fmt: skip

TECHNOLOGY = Executive(
    "taylor-invented", "Taylor Invented", "textbox",
    "Technology executive with 20 years in retail and payments. Direct, curious and reliable in a "
    "crisis. Ran platforms that process $11B a year.",
    ["AWS", "Kubernetes", "Security", "Architecture", "Agile", "Python"],
    [
        ("Chief Information Officer", "Example Retail Group", "March 2015", "Present", [
            "Moved 230 applications to the cloud in 26 months and cut hosting costs by 34%.",
            "Lead 510 engineers in 6 countries with a yearly budget of $88M.",
            "Raised the availability of the checkout service from 99.5% to 99.98%.",
        ]),
        ("Vice President, Engineering", "Placeholder Payments", "May 2006", "February 2015", [
            "Scaled the payment platform from 2 to 45 million transactions a day.",
            "Built a security team of 24 people and passed every yearly inspection.",
        ]),
    ],
    "Bachelor of Engineering, Invented Technical College",
    "CISSP",
)  # fmt: skip

PEOPLE = Executive(
    "avery-madeup", "Avery Madeup", "unclear",
    "People executive with 18 years in health care. Warm, structured and discreet. Hired and kept "
    "leaders for 23 hospitals.",
    ["Talent acquisition", "Employee relations", "HRIS", "Onboarding", "Budgeting"],
    [
        ("Chief People Officer", "Made-Up Health Network", "April 2014", "Present", [
            "Reduced nurse turnover from 24% to 13%, which saved $17M a year.",
            "Lead 160 people who serve 12,500 employees in 23 hospitals.",
            "Negotiated 4 union agreements without a single day of strike.",
        ]),
        ("Director, Talent", "Sample Clinics", "June 2006", "March 2014", [
            "Filled 85% of leadership positions internally, up from 40%.",
            "Shortened the average time to hire from 74 to 39 days.",
        ]),
    ],
    "Master of Arts in Organizational Psychology, Example College",
    "SHRM-SCP",
)  # fmt: skip

EVERYBODY = [OPERATIONS, ANALYTICS, FINANCE, TECHNOLOGY, PEOPLE]


def _earlier(who: Executive, roles: int) -> None:
    """More positions with figures of their own, so that a resume fills nearly two pages."""
    first = 11 + 7 * EVERYBODY.index(who)
    for n in range(roles):
        k = first + 3 * n
        who.roles.append((
            ("Senior Manager", "Manager", "Team Lead", "Consultant")[n],
            f"{('Harbour', 'Meadow', 'Summit', 'Valley')[n]} Example Works",
            f"March {2004 - 3 * n}", f"February {2007 - 3 * n}", [
                f"Led a program of {k} projects worth ${k + 4}.{n + 1}M and finished {k - 2} of them early.",
                f"Lowered the yearly cost of external services by {k + 3}% without reducing their quality.",
                f"Prepared {k * 4} decisions for the management board, of which {k * 4 - 5} were approved.",
                f"Coached {k + 9} employees, {k - 4} of whom were promoted within three years.",
                f"Introduced a monthly review that found savings of ${k * 13},000 in its first year.",
            ],
        ))  # fmt: skip


for _who, _roles in ((OPERATIONS, 2), (ANALYTICS, 4), (FINANCE, 3)):
    _earlier(_who, _roles)


# --- Layouts ----------------------------------------------------------------------------


def _plain(who: Executive):
    d = Document()
    d.add_heading(who.name, 0)
    d.add_paragraph(f"Tampa, FL | {who.slug}@example.com | (555) 010-0100")
    d.add_heading("Professional Summary", 1)
    d.add_paragraph(who.summary)
    d.add_heading("Core Competencies", 1)
    d.add_paragraph(", ".join(who.skills))
    d.add_heading("Professional Experience", 1)
    for title, company, start, end, bullets in who.roles:
        d.add_heading(f"{title} | {company} | {start} - {end}", 2)
        for bullet in bullets:
            d.add_paragraph(bullet, style="List Bullet")
    d.add_heading("Education", 1)
    d.add_paragraph(who.education)
    d.add_heading("Certifications", 1)
    d.add_paragraph(who.certification)
    return d


def _manual(who: Executive):
    """Formatted by hand: narrow margins, own fonts, and words split over runs as Word does."""
    d = Document()
    for section in d.sections:
        section.left_margin = section.right_margin = Inches(0.7)
        section.top_margin = section.bottom_margin = Inches(0.6)
        section.header.paragraphs[0].text = f"{who.name} - confidential"
        section.footer.paragraphs[0].text = f"{who.slug}@example.com"

    def line(parts, *, bold=False, size=10.5, color=None, indent=0.0, center=False):
        p = d.add_paragraph()
        p.paragraph_format.space_after = Pt(3)
        p.paragraph_format.left_indent = Inches(indent)
        if center:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for text in parts:
            run = p.add_run(text)
            run.font.name, run.font.size, run.bold = "Georgia", Pt(size), bold
            if color:
                run.font.color.rgb = RGBColor.from_string(color)
        return p

    line([who.name.upper()], bold=True, size=18, center=True)
    line([f"Orlando, FL | {who.slug}@example.com | (555) 010-0101"], center=True)
    line(["EXECUTIVE PROFILE"], bold=True, size=12, color="1F3864")
    third = len(who.summary) // 3
    line([who.summary[:third], who.summary[third : 2 * third], who.summary[2 * third :]])
    line(["TECHNICAL SKILLS"], bold=True, size=12, color="1F3864")
    listed = " | ".join(who.skills)
    line([listed[:7], listed[7:20], listed[20:]])
    line(["CAREER HISTORY"], bold=True, size=12, color="1F3864")
    for title, company, start, end, bullets in who.roles:
        line([title, ", ", company], bold=True)
        line([f"{start} - {end}"])
        for bullet in bullets:
            line(["• ", bullet[:11], bullet[11:]], indent=0.25)
    line(["EDUCATION"], bold=True, size=12, color="1F3864")
    line([who.education])
    line(["CERTIFICATIONS"], bold=True, size=12, color="1F3864")
    line([who.certification])
    return d


def _table(who: Executive):
    """Contact details, competencies and figures in tables."""
    d = Document()
    top = d.add_table(rows=1, cols=2)
    top.cell(0, 0).text = who.name
    top.cell(0, 1).text = f"Miami, FL\n{who.slug}@example.com\n(555) 010-0102"
    d.add_heading("Summary", 1)
    d.add_paragraph(who.summary)
    d.add_heading("Areas of Expertise", 1)
    half = len(who.skills) // 2
    grid = d.add_table(rows=2, cols=1)
    grid.style = "Table Grid"
    for row, items in enumerate((who.skills[:half], who.skills[half:])):
        grid.cell(row, 0).text = "; ".join(items)
    d.add_heading("Experience", 1)
    for title, company, start, end, bullets in who.roles:
        t = d.add_table(rows=1, cols=2)
        t.cell(0, 0).text = f"{title}, {company}"
        t.cell(0, 1).text = f"{start} - {end}"
        for bullet in bullets:
            d.add_paragraph(bullet, style="List Bullet")
    d.add_heading("Key figures", 1)
    figures = d.add_table(rows=2, cols=2)
    figures.style = "Table Grid"
    for (r, c), text in {(0, 0): "Capital raised", (0, 1): "$420M", (1, 0): "Largest team",
                         (1, 1): "38 people"}.items():  # fmt: skip
        figures.cell(r, c).text = text
    d.add_heading("Education and Certifications", 1)
    d.add_paragraph(who.education)
    d.add_paragraph(who.certification)
    return d


def _textbox(who: Executive):
    """The skills stand in a text box, which cannot be changed safely."""
    d = _plain(who)
    skills = next(p for p in d.paragraphs if p.text == ", ".join(who.skills))
    skills.runs[0].text = ""
    picture = OxmlElement("w:pict")
    shape = OxmlElement("w:txbxContent")
    inner = OxmlElement("w:p")
    run, text = OxmlElement("w:r"), OxmlElement("w:t")
    text.text = ", ".join(who.skills)
    run.append(text)
    inner.append(run)
    shape.append(inner)
    box = picture.makeelement(
        "{urn:schemas-microsoft-com:vml}shape", {"style": "width:400pt;height:40pt"}
    )
    holder = picture.makeelement("{urn:schemas-microsoft-com:vml}textbox", {})
    holder.append(shape)
    box.append(holder)
    picture.append(box)
    skills.runs[0]._r.append(picture)
    return d


def _unclear(who: Executive):
    """Nothing tells headings from text."""
    d = Document()
    for text in (who.name, f"{who.slug}@example.com", "Summary", who.summary, "Skills",
                 ", ".join(who.skills), "Experience"):  # fmt: skip
        d.add_paragraph(text)
    for title, company, start, end, bullets in who.roles:
        d.add_paragraph(f"{title} | {company} | {start} - {end}")
        for bullet in bullets:
            d.add_paragraph(bullet)
    d.add_paragraph("Education")
    d.add_paragraph(who.education)
    d.add_paragraph(who.certification)
    return d


_LAYOUTS = {"plain": _plain, "manual": _manual, "table": _table, "textbox": _textbox,
            "unclear": _unclear}  # fmt: skip


def resume_of(who: Executive) -> bytes:
    return to_bytes(_LAYOUTS[who.layout](who))


def with_tracked_change(content: bytes) -> bytes:
    d = Document(io.BytesIO(content))
    run = d.paragraphs[3].runs[0]._r
    mark = OxmlElement("w:ins")
    mark.set(qn("w:id"), "1")
    mark.set(qn("w:author"), "Somebody")
    run.addprevious(mark)
    mark.append(run)
    return to_bytes(d)


# --- Postings ---------------------------------------------------------------------------


def _posting(who, number, title, company, wanted, preferred=()):
    lines = "\n".join(f"- {w}" for w in wanted)
    extra = "\nPreferred\n" + "\n".join(f"- {p}" for p in preferred) if preferred else ""
    return {
        "who": who.slug,
        "source_job_id": f"{who.slug}-{number}",
        "title": title,
        "company": company,
        "location": "Tampa, FL",
        "description": f"{company} is looking for a {title}. This is a full-time position.\n\n"
        f"Requirements\n{lines}\n{extra}",
    }


POSTINGS = [
    _posting(OPERATIONS, 1, "Chief Operating Officer", "Harbor Example Foods", [
        "15+ years in operations leadership", "Deep supply chain and procurement knowledge",
        "Experience with logistics networks and governance", "Six Sigma"]),
    _posting(OPERATIONS, 2, "SVP Operations", "Example Rail Services", [
        "10+ years of people management", "Process improvement in large organizations", "Lean"]),
    _posting(OPERATIONS, 3, "Chief of Staff", "Sample Energy Holdings", [
        "Strategic planning at board level", "Vendor governance"]),
    _posting(OPERATIONS, 4, "VP Transformation", "Fictional Ports Authority", [
        "Change management in unionized environments", "Experience with Jira"]),
    _posting(OPERATIONS, 5, "Head of Store Design", "Invented Fashion House", [
        "Portfolio of retail interiors", "Fluent Italian"]),
    _posting(ANALYTICS, 1, "Chief Analytics Officer", "Harbor Example Insurance", [
        "Experience with machine learning in production", "Power BI for executives",
        "Model risk governance and reporting to regulators"]),
    _posting(ANALYTICS, 2, "Head of Data", "Example Savings Bank", [
        "Strong SQL and Snowflake", "Data governance", "Forecasting"]),
    _posting(ANALYTICS, 3, "VP Decision Science", "Sample Payments Company", [
        "Python and SQL", "Experience leading 20+ people"]),
    _posting(ANALYTICS, 4, "Director of BI", "Fictional Grocers", [
        "Power BI", "Tableau", "Experience with retail reporting"]),
    _posting(ANALYTICS, 5, "Head of Growth", "Invented Mobile Games", [
        "Paid media budgets", "SEO", "Experience with app stores"]),
    _posting(FINANCE, 1, "Chief Financial Officer", "Harbor Example Biotech", [
        "Financial planning and analysis for a listed company", "Investor relations",
        "Treasury risk and audit committee experience"]),
    _posting(FINANCE, 2, "SVP Finance", "Example Hotel Group", [
        "Budgeting in several countries", "Valuation of acquisitions", "IFRS"]),
    _posting(FINANCE, 3, "Group Controller", "Sample Steel Company", [
        "GAAP", "Financial reporting", "CPA"]),
    _posting(FINANCE, 4, "Head of Tax", "Fictional Shipping Lines", [
        "Tax planning for international groups", "10+ years in tax"]),
    _posting(TECHNOLOGY, 1, "Chief Information Officer", "Harbor Example Bank", [
        "AWS at scale", "Agile delivery", "CISSP"]),
    _posting(TECHNOLOGY, 2, "Chief Technology Officer", "Example Travel Portal", [
        "Kubernetes", "Python", "Architecture of payment systems"]),
    _posting(TECHNOLOGY, 3, "VP Platform", "Sample Telecom", ["Terraform", "AWS"]),
    _posting(TECHNOLOGY, 4, "Head of Security", "Fictional Water Works", ["Security", "NIST"]),
    _posting(PEOPLE, 1, "Chief People Officer", "Harbor Example Clinics", [
        "Employee relations in health care", "HRIS", "Onboarding of leaders"]),
    _posting(PEOPLE, 2, "SVP Human Resources", "Example Care Homes", [
        "Talent acquisition", "Union negotiations"]),
    _posting(PEOPLE, 3, "Head of Talent", "Sample Research Hospital", ["Talent acquisition"]),
    _posting(PEOPLE, 4, "HR Director", "Fictional Pharmacies", ["HRIS", "Budgeting"]),
]  # fmt: skip
