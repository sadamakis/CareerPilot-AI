"""Validated domain objects. These have no database or network knowledge."""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Arrangement = Literal["remote", "hybrid", "onsite"]
EmploymentType = Literal["permanent", "contract", "temporary", "part_time", "internship"]
PayPeriod = Literal["year", "month", "day", "hour"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Candidate -------------------------------------------------------------------------


class Contact(Model):
    email: str | None = None
    phone: str | None = None
    location: str | None = None
    links: list[str] = []


def _parse_month(value: object) -> object:
    if isinstance(value, int):
        return date(value, 1, 1)
    if isinstance(value, str) and re.fullmatch(r"\d{4}(-\d{1,2})?", value):
        year, _, month = value.partition("-")
        return date(int(year), int(month or 1), 1)
    return value


class Experience(Model):
    kind: Literal["experience"] = "experience"
    title: str
    company: str
    start: date
    end: date | None = None
    employment_status: str | None = Field(default=None, min_length=1, max_length=120)
    people_managed: int | None = Field(default=None, ge=0)
    domains: list[str] = []
    responsibilities: list[str] = []
    leadership: list[str] = []
    technologies: list[str] = []
    methodologies: list[str] = []
    highlights: list[str] = []

    _months = field_validator("start", "end", mode="before")(_parse_month)

    @field_validator("employment_status")
    @classmethod
    def _employment_status(cls, value: str | None) -> str | None:
        if value is not None:
            value = value.strip()
            if not value:
                raise ValueError("Employment status cannot be blank")
        return value

    @model_validator(mode="after")
    def _ordered(self) -> Experience:
        if self.end and self.end < self.start:
            raise ValueError(f"{self.title} at {self.company}: end date is before start date")
        return self


class Skill(Model):
    kind: Literal["skill"] = "skill"
    name: str
    years: float | None = Field(default=None, ge=0)
    aliases: list[str] = []


class Education(Model):
    kind: Literal["education"] = "education"
    level: Literal["secondary", "associate", "bachelor", "master", "doctorate"]
    field: str | None = None
    institution: str
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    completion_year: int | None = Field(default=None, ge=1900, le=2100)

    @model_validator(mode="after")
    def _ordered(self) -> Education:
        if self.start_year and self.completion_year and self.completion_year < self.start_year:
            raise ValueError("Education completion year is before its start year")
        return self


class Certification(Model):
    kind: Literal["certification"] = "certification"
    name: str
    aliases: list[str] = []
    organization: str | None = None
    issue_date: str | None = None
    expiration_date: str | None = None
    credential_id: str | None = None
    verification_url: str | None = None


class ProfessionalDevelopment(Model):
    kind: Literal["professional_development"] = "professional_development"
    course_title: str
    provider: str | None = None
    completion_year: int | None = Field(default=None, ge=1900, le=2100)
    completion_date: str | None = None
    topics: list[str] = []
    certificate_status: str | None = None


class Publication(Model):
    kind: Literal["publication"] = "publication"
    title: str
    citation: str | None = None
    authors: list[str] = []
    year: int | None = Field(default=None, ge=1000, le=2100)
    publication_name: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    doi: str | None = None
    url: str | None = None
    publication_type: str = "article"


class ProfessionalLink(Model):
    kind: Literal["professional_link"] = "professional_link"
    label: str
    url: str


class ProfessionalMembership(Model):
    kind: Literal["professional_membership"] = "professional_membership"
    name: str
    role: str | None = None
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    end_year: int | None = Field(default=None, ge=1900, le=2100)
    status: str | None = None

    @model_validator(mode="after")
    def _ordered(self) -> ProfessionalMembership:
        if self.start_year and self.end_year and self.end_year < self.start_year:
            raise ValueError("Membership end year is before its start year")
        return self


class Project(Model):
    kind: Literal["project"] = "project"
    name: str
    role: str | None = None
    start_year: int | None = Field(default=None, ge=1900, le=2100)
    end_year: int | None = Field(default=None, ge=1900, le=2100)
    description: str | None = None
    technologies: list[str] = []
    accomplishments: list[str] = []
    url: str | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Project:
        if self.start_year and self.end_year and self.end_year < self.start_year:
            raise ValueError("Project end year is before its start year")
        return self


class NeedsClassification(Model):
    kind: Literal["needs_classification"] = "needs_classification"
    text: str
    section: str | None = None


class Industry(Model):
    kind: Literal["industry"] = "industry"
    name: str
    aliases: list[str] = []


class Accomplishment(Model):
    """A result the candidate confirmed, in their own words. Quoted, never rewritten or scored."""

    kind: Literal["accomplishment"] = "accomplishment"
    text: str
    company: str | None = None


class Statement(Model):
    """A sentence the candidate wants to reuse in cover letters or in the resume's summary."""

    kind: Literal["statement"] = "statement"
    text: str
    use: Literal["letter", "summary"] = "letter"


class ApplicationAnswer(Model):
    """A reusable, candidate-approved answer to a common application question.

    Give the exact `question`, or a `topic` from questions.yaml to cover every usual wording.
    """

    kind: Literal["answer"] = "answer"
    question: str = ""
    topic: str | None = None
    answer: str
    # Other acceptable answers, tried in order when a form only offers certain options.
    alternatives: list[str] = []
    # Only use the answer for these employers.
    employers: list[str] = []
    # Only use the answer for jobs in these countries. Needed for questions such as "Are you
    # authorized to work where this role is located?", whose true answer depends on the job.
    countries: list[str] = []

    @field_validator("answer", mode="before")
    @classmethod
    def _yaml_boolean(cls, value: object) -> object:
        # YAML reads an unquoted Yes/No as a boolean.
        return {True: "Yes", False: "No"}[value] if isinstance(value, bool) else value

    @model_validator(mode="after")
    def _has_question(self) -> ApplicationAnswer:
        if not (self.question.strip() or self.topic):
            raise ValueError("an answer needs a question or a topic")
        return self


class Residence(Model):
    """Where the candidate lives now."""

    kind: Literal["residence"] = "residence"
    city: str
    state: str | None = None
    country: str
    street: str | None = None
    postal_code: str | None = None


class WorkAuthorization(Model):
    """The right to work in one country. Says nothing about any other."""

    kind: Literal["work_authorization"] = "work_authorization"
    country: str
    authorized: bool
    # Now or at any time in the future.
    needs_sponsorship: bool


class EmployerRecord(Model):
    """Everyone the candidate has worked for in any capacity, if `complete`."""

    kind: Literal["employer_record"] = "employer_record"
    employers: list[str]
    complete: bool = False


class Availability(Model):
    kind: Literal["availability"] = "availability"
    notice_period: str | None = None
    earliest_start: str | None = None


class SalaryExpectation(Model):
    """What to tell employers. Separate from the private minimum in the preferences."""

    kind: Literal["salary_expectation"] = "salary_expectation"
    amount: float = Field(gt=0)
    currency: str = "USD"
    period: PayPeriod = "year"


class ContactDetails(Contact):
    """Name and contact details, as a fact that must be confirmed before use in a form."""

    kind: Literal["contact"] = "contact"
    name: str


FactContent = Annotated[
    ContactDetails
    | Residence
    | WorkAuthorization
    | EmployerRecord
    | Availability
    | SalaryExpectation
    | Experience
    | Skill
    | Education
    | Certification
    | ProfessionalDevelopment
    | Publication
    | ProfessionalLink
    | ProfessionalMembership
    | Project
    | NeedsClassification
    | Industry
    | Accomplishment
    | Statement
    | ApplicationAnswer,
    Field(discriminator="kind"),
]
# A candidate has at most one of each of these; a new one replaces the old.
SINGLE_FACTS = {"contact", "residence", "employer_record", "availability", "salary_expectation"}


class CompensationPreference(Model):
    minimum: float | None = Field(default=None, gt=0)
    currency: str = "USD"
    period: PayPeriod = "year"


class Preferences(Model):
    job_ranking: Literal["opportunities", "professional_fit", "adjusted_score"] = "opportunities"
    target_titles: list[str] = []
    excluded_title_keywords: list[str] = []
    minimum_level: str | None = None
    maximum_level: str | None = None
    requires_people_leadership: bool = False
    compensation: CompensationPreference = CompensationPreference()
    contract_compensation: CompensationPreference | None = None
    locations: list[str] = []
    remote_regions: list[str] = []
    arrangements: list[Arrangement] = []
    employment_types: list[EmploymentType] = []
    excluded_companies: list[str] = []
    # Pointed out to the candidate, never part of the score. Wanted industries are not experience:
    # what the candidate has worked in is an `Industry` fact.
    preferred_companies: list[str] = []
    preferred_industries: list[str] = []

    @field_validator("minimum_level", "maximum_level", mode="before")
    @classmethod
    def _level_name(cls, value: object) -> object:
        # "Senior Manager" is what people write; the rules call it senior_manager.
        return "_".join(value.lower().split()) or None if isinstance(value, str) else value


class AuthorizationRules(Model):
    """What the agent may do unattended. Defaults authorize nothing.

    mode:
      off         assisted: CareerPilot prepares, the candidate submits
      dry_run     as off, but reports what would be sent
      supervised  CareerPilot submits after the candidate approves each exact application
      auto        autonomous: CareerPilot submits whatever all rules allow
    """

    mode: Literal["off", "dry_run", "supervised", "auto"] = "off"
    minimum_score: float = Field(default=80, ge=0, le=100)
    minimum_confidence: float = Field(default=0.7, ge=0, le=1)
    allow_unknown_compensation: bool = False
    allow_unconfirmed_requirements: bool = False
    maximum_per_day: int = Field(default=5, ge=0)
    allowed_platforms: list[str] = []
    allow_account_creation: bool = False
    # Some sites store each page as it is completed. Reading the later pages then means
    # sending the earlier ones before the application as a whole has been approved.
    allow_saving_drafts: bool = False
    approved_declarations: list[str] = []
    # Use an answer an AI matched to a confirmed fact without asking first. Sensitive topics, such
    # as work rights, always need approval.
    allow_ai_matched_answers: bool = False
    # Accept an AI's judgement that a confirmed fact meets a mandatory requirement.
    allow_ai_interpreted_requirements: bool = False
    expires: date | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def _yaml_boolean(cls, value: object) -> object:
        # YAML reads an unquoted off as False.
        names = {False: "off", "assisted": "off", "autonomous": "auto"}
        return names.get(value, value)


class Tailoring(Model):
    """How far a resume may be adapted to one job. Every version needs the candidate's approval.

    level:
      0  never: always the original
      1  minimal: order of skills, the posting's word for the same skill, prepared summary sentences
      2  moderate: also adds confirmed skills and allows the candidate's own changes
    Level 3, extensive rewriting, would need a language model and is not available.
    """

    level: int = Field(default=1, ge=0, le=2)
    # The most words that may differ, in percent of the original's words. A ceiling, not a target.
    maximum_change: float = Field(default=10, ge=0, le=100)
    # None: not more pages than the original.
    maximum_pages: int | None = Field(default=None, ge=1, le=20)


class AISettings(Model):
    provider: Literal["none", "ollama", "openai_compatible", "manual"] = "none"
    model: str = ""
    base_url: str | None = None
    # Consent to send career facts and application questions to a service on the internet.
    allow_external: bool = False
    minimum_confidence: float = Field(default=0.85, ge=0, le=1)


class AdzunaSearch(Model):
    country: str = "us"
    what: str
    where: str | None = None
    pages: int = Field(default=1, ge=1, le=10)


class DiscoveryEmployer(Model):
    name: str = Field(min_length=1, max_length=200)
    provider: Literal["greenhouse", "lever", "lever-eu"]
    identifier: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,38}$")
    enabled: bool = False

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter an employer name")
        return value.strip()


class Discovery(Model):
    title_keywords: list[str] = []
    greenhouse_boards: list[str] = []
    lever_sites: list[str] = []
    lever_eu_sites: list[str] = []
    adzuna_searches: list[AdzunaSearch] = []
    broad_country: Literal["us", "gb", "ca", "au"] | None = None
    employers: list[DiscoveryEmployer] = []
    automatic_evaluation: bool = True
    evaluation_limit: int = Field(default=25, ge=1, le=25)

    @model_validator(mode="after")
    def _unique_employers(self) -> Discovery:
        identities = [(e.provider, e.identifier.casefold()) for e in self.employers]
        if len(identities) != len(set(identities)):
            raise ValueError("Each platform and employer identifier must be unique")
        return self


class CandidateProfile(Model):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,48}$")
    name: str
    contact: Contact = Contact()
    preferences: Preferences = Preferences()
    authorization: AuthorizationRules = AuthorizationRules()
    tailoring: Tailoring = Tailoring()
    resume_strategy: Literal["original", "decide"] = "original"
    discovery: Discovery = Discovery()
    ai: AISettings = AISettings()
    # Overrides merged over defaults/scoring.yaml.
    scoring: dict = {}


class ProfileFile(CandidateProfile):
    """On-disk YAML: the profile plus career facts, grouped for readability.

    `CandidateProfile` is configuration: what the candidate wants and allows. Everything added here
    is evidence: what is true about them. They are stored separately.
    """

    residence: Residence | None = None
    work_authorization: list[WorkAuthorization] = []
    employer_record: EmployerRecord | None = None
    availability: Availability | None = None
    salary_expectation: SalaryExpectation | None = None

    experience: list[Experience] = []
    skills: list[Skill | str] = []
    education: list[Education] = []
    certifications: list[Certification | str] = []
    professional_development: list[ProfessionalDevelopment] = []
    publications: list[Publication] = []
    professional_links: list[ProfessionalLink] = []
    professional_memberships: list[ProfessionalMembership] = []
    projects: list[Project] = []
    needs_classification: list[NeedsClassification] = []
    industries: list[Industry | str] = []
    accomplishments: list[Accomplishment] = []
    statements: list[Statement] = []
    answers: list[ApplicationAnswer] = []

    def facts(self) -> list[FactContent]:
        def named(cls, items):
            return [cls(name=i) if isinstance(i, str) else i for i in items]

        return [
            ContactDetails(name=self.name, **self.contact.model_dump()),
            *filter(None, [self.residence, self.employer_record]),
            *filter(None, [self.availability, self.salary_expectation]),
            *self.work_authorization,
            *self.experience,
            *named(Skill, self.skills),
            *self.education,
            *named(Certification, self.certifications),
            *self.professional_development,
            *self.publications,
            *self.professional_links,
            *self.professional_memberships,
            *self.projects,
            *self.needs_classification,
            *named(Industry, self.industries),
            *self.accomplishments,
            *self.statements,
            *self.answers,
        ]

    def profile(self) -> CandidateProfile:
        return CandidateProfile(**self.model_dump(include=set(CandidateProfile.model_fields)))


# --- Jobs ------------------------------------------------------------------------------


class Salary(Model):
    minimum: float | None = None
    maximum: float | None = None
    currency: str | None = None
    period: PayPeriod | None = None


class JobPosting(Model):
    """What every job source produces, regardless of origin."""

    source: str
    source_job_id: str
    title: str
    company: str | None = None
    location: str | None = None
    url: str | None = None
    apply_url: str | None = None
    platform: str | None = None
    description: str = ""
    # False for leads and for sources that only return a snippet.
    description_complete: bool = True
    employment_type: EmploymentType | None = None
    arrangement: Arrangement | None = None
    salary: Salary | None = None
    posted_at: datetime | None = None
    # Identifiers of the underlying opening, which may be advertised by several postings.
    requisition_keys: list[str] = []
    source_metadata: dict = {}


# --- Evaluation ------------------------------------------------------------------------


class Importance(StrEnum):
    MANDATORY = "mandatory"
    PREFERRED = "preferred"


class Match(StrEnum):
    MET = "met"
    TRANSFERABLE = "transferable"
    MISSING = "missing"
    UNCERTAIN = "uncertain"


class Requirement(Model):
    text: str
    importance: Importance


class RequirementResult(Model):
    text: str
    importance: Importance
    match: Match
    reason: str
    fact_ids: list[int] = []
    source: Literal["rule", "ai"] = "rule"


class DimensionResult(Model):
    name: str
    weight: float
    effective_percent: float | None = None
    # None means the posting or profile does not say.
    score: float | None
    reason: str


class RoleType(StrEnum):
    PEOPLE_LEADER = "people_leader"
    INDIVIDUAL_CONTRIBUTOR = "individual_contributor"
    UNCLEAR = "unclear"


class EvaluationResult(Model):
    score: float
    professional_score: float | None = None
    eligibility_restrictions: list[str] = []
    score_adjustments: list[str] = []
    assessment_timestamp: str | None = None
    confidence: float
    recommendation: Literal["strong", "good", "possible", "weak", "reject"]
    role_type: RoleType
    role_evidence: list[str] = []
    dimensions: list[DimensionResult]
    requirements: list[RequirementResult]
    blockers: list[str] = []
    strengths: list[str] = []
    gaps: list[str] = []
    unknowns: list[str] = []

    def dimension(self, name: str) -> DimensionResult | None:
        return next((d for d in self.dimensions if d.name == name), None)
