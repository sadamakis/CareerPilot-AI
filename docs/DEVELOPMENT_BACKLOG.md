# Development backlog

The original H3 and H4 implementation milestones and **H3/H4-03 are complete**.
**H5 remains the next major development priority**, but H3/H4-03 is not a prerequisite for
all H5 work: broad discovery builds on H1/H2 and can proceed independently. H5 application-form
completion depends on H3/H4-03; authorized submission depends on form completion, permissions,
verification, and duplicate-prevention safeguards. H5-01 has an offline implementation in progress.
Each item requires scoped
implementation and validation. Listing an item does not authorize external access, production use, or a
particular platform integration.

| ID | Priority | Phase | Status | Prerequisites | Approved scope, expected outcome, and acceptance criteria |
|---|---|---|---|---|---|
| H3-01 | High | H3 | Done | Candidate-data architecture recorded | Education dates, professional memberships, and projects are stored as candidate-scoped facts; candidates can enter, correct, confirm, export, and re-import them without a new database or migration. |
| H3-02 | High | H3 | Done | H3-01 | Structured application answers use only confirmed facts; numbered employment, education, and other records map deterministically; unknown or ambiguous questions remain unanswered; package answers retain supporting fact IDs. |
| H3-03 | High | H3 | Done | H3-01, H3-02 | Fictional offline tests cover model/profile round trips, date validation, mapping and provenance, missing answers, candidate isolation, original-resume preservation, and application history/status invariants. The default offline regression suite and Ruff pass without installing dependencies. |
| H4-01 | High | H4 | Done | H3-03 validated | The internal application review shows which My Facts IDs support each answer; those IDs are visibly findable on My Facts. Exported employer-facing application content omits internal identifiers. |
| H4-02 | High | H4 | Done | H4-01 | Focused fictional offline tests verify visible provenance and preserve package review, approved documents, candidate isolation, application statuses, history, and the no-submission handoff. The default offline regression suite and Ruff pass without installing dependencies. |
| H3/H4-03 | High | H3/H4 | Done | H4-02; inspect existing My Facts and answer-mapping gaps | Prepare comprehensive, candidate-specific, copy-ready application information from existing confirmed My Facts and approved answers, beyond the two-page resume. Cover employment history and responsibilities, leadership, dates, technologies, methodologies, quantified accomplishments; education, certifications, professional development, publications, projects, skills, and professional memberships; and confirmed employment eligibility, work authorization, sponsorship, compensation expectations, and recurring/employer-specific screening answers. Support manual use in Workday, Greenhouse, Lever, and other employer applications. Candidate reviews and approves prepared information; clearly identify missing, ambiguous, or unsupported answers and whether employer questions are published, previously inspected, or uninspected. Warn that a generic kit does not establish application completeness. Optional gender, race/ethnicity, disability, and veteran disclosures must be separately protected, never inferred or used in matching/scoring, and included only under explicit candidate control. Preserve the approved original resume unchanged and separately attachable; keep optional tailoring approval-gated. H5 may reuse only approved information. Preserve isolation, verification, application approval/history/status, and H2 behavior; reuse existing architecture, not a second profile database. Fictional offline tests verify these boundaries; real-data protection remains subject to deployment review. |
| H5-01 | High | H5 | In progress | H1/H2; scoped source authorization | Discover jobs centrally across thousands of employers using candidate role, seniority, location, remote-work, compensation, and other preferences; retain Greenhouse/Lever and optional preferred-employer monitoring without requiring employer-by-employer setup. Evaluate authorized broad-search APIs, including Adzuna; lightly filter then apply full H2 scoring. Output source-attributed jobs isolated per candidate; report source failures without misrepresenting results. Discovery can proceed independently of H3/H4-03. **Offline implementation:** Adzuna remains blocked pending access review; permissions, coverage, licensing, scale, and live behavior remain unverified. |
| H5-02 | High | H5 | Pending | H5-01 shared ingestion; authorized source/method | Import LinkedIn and Indeed job alerts through authorized sources only, preserving source and candidate attribution. Unsupported or malformed imports must be reported, not silently treated as valid jobs; no prohibited platform interaction or automation. |
| H5-03 | High | H5 | Pending | H5-01 | Resolve aggregated jobs to original employer postings/requisitions and deduplicate across sources using source IDs, canonical URLs, and requisition IDs. Return a supported match or retain uncertainty for review; do not guess from title similarity alone. |
| H5-04 | High | H5 | Pending | H5-03; authorized destination sources | Resolve a job to an application destination, including Workday, and expose evidence or an unknown/ambiguous result for review rather than guessing. Destination identification alone does not authorize interaction with that site. |
| H5-05 | High | H5 | Pending | H3/H4-03; H5-04; platform/employer authorization | Complete supported employer forms using a reusable Playwright engine and Workday-specific integration, not employer-specific scripts. Use approved facts/answers and upload only approved resumes; reconcile autopopulated employment, education, certifications, and skills; enrich descriptions only from confirmed facts and prevent duplicate experience. Discover required fields/documents, conditional questions, and multipage flows; distinguish published, inspected, and live-validated forms; detect changes and revalidate. Pause on missing, ambiguous, unsupported answers, MFA, CAPTCHA, or required human verification. Optional demographics remain separate, candidate-controlled, and never inferred. Use candidate-approved account creation, secure revocable candidate/employer-isolated sessions, and no passwords in SQLite. Recover interruptions and preserve progress. Form completion prepares/reviews an application; it does not submit it. Generic kits are not presumed complete. |
| H5-06 | High | H5 | Pending | H5-05 complete; explicit platform, employer, route, and environment permission; verification and duplicate-prevention safeguards | Submit only after the required form is complete and authorization is checked and revalidated immediately before action. Start supervised; autonomous submission only when explicitly authorized. Verify confirmations, preserve audit/emergency-stop behavior, prevent duplicates, and never automatically retry an uncertain submission; report confirmed versus uncertain outcomes distinctly. Before real-world testing, pass fictional offline proofs for (1) basic resume upload/application, (2) parsing errors, employment corrections, and extra questions, and (3) authentication, conditional questions, interruption, and recovery. Real-world testing requires separate authorization. |
| H5-07 | Medium | Future | Pending | H2 scoring behavior; scoring explainability and regression plan | Let each candidate edit title, leadership, seniority, experience, skills, requirements, compensation, and location weights at `My job search > Scoring weights`. Show entered and normalized effective percentages; validate, reset to defaults, and persist per candidate. Explain professional-fit versus adjusted-score effects while keeping eligibility separate. Recalculate only on explicit request and never silently overwrite assessments. |
| H5-08 | High | Future | Pending | Backup/recovery threat model; authorized real-data environment | Provide protected backups for candidate data and verify restoration without cross-candidate disclosure or silent data loss; document recovery/key limitations. Fictional development is not production approval. |
| H5-09 | Medium | Future | Pending | Supported installation environment | Validate beginner installation, setup, update, backup, and rollback guidance on authorized machines. Preserve existing candidate data and state clearly that opening an updated version may automatically migrate the schema; report validation failures and recovery steps. |
| H5-10 | High | Future | Pending | Authentication/authorization design; explicit IT approval | Provide secure multi-user access with candidate isolation and appropriate access controls; unauthorized users must not access another candidate's data. Do not enable a deployment before its security and authorization review. |
| H5-11 | Medium | Future | Pending | H5-10; deployment/security review | Evaluate GitHub Actions, Neon PostgreSQL, and Streamlit Community Cloud for feasibility, security, privacy, authorization, operations, and cost; retain SQLite for local use and consider once-daily scheduling. Produce a recommendation, not an unapproved deployment; target near-zero operating cost. |
| H5-12 | Low | Future | Pending | Verify observations; concrete extraction defect/dependency | Resume extraction remains optional onboarding assistance, not a prerequisite; manual confirmed-fact entry remains supported, and extraction must not overwrite confirmed facts. **Personal-laptop acceptance observations requiring verification (not independently confirmed current defects or completed fixes):** degree extraction/classification, certification extraction, professional-development extraction, and multiple publications combined into one. Evaluate with authorized test material; propose extraction changes only if verification demonstrates a defect or dependency. |
| H5-13 | Medium | Future | Pending | Employer configuration/data lifecycle design | Let a candidate remove a configured employer after confirmation. Delete discovery configuration only; preserve jobs, assessments, candidate facts, and application history. Report completion/failure without silently changing related records. |

### H5-05 safety acceptance test

Using fictional candidate data and offline forms, verify that unrecognized or ambiguous
personal-characteristic and demographic questions remain unanswered and are flagged for candidate
review. They must not be automatically answered or disclosed without explicit candidate authorization.

## Shared acceptance and control boundaries

- Pending items describe approved future outcomes, not existing capabilities or permission to begin work.
- Use candidate-scoped confirmed facts and explicitly authorized sources. Preserve provenance and isolation.
- Missing, ambiguous, unsupported, or uncertain inputs/results must be identified for review, not guessed
  or converted into success-shaped outputs.
- Add fictional offline tests with mocked external responses for software behavior. Live integrations,
  production data, and real-world acceptance require separate authorization; do not claim those results
  from offline tests.
- Preserve existing application approvals, history/status, original-resume protections, and H2 behavior
  unless a separately approved requirement explicitly changes them.

### H5 productivity measures (aspirational, not guarantees or release blockers)

Track automatically discovered relevant jobs, applications prepared without manual job entry,
authorized submissions, and human minutes per completed application. Pilot goals are 50 relevant jobs
discovered, 20 applications prepared, 10 authorized submissions, and fewer than 5 human minutes per
completed application. Report measured results; do not present these targets as guaranteed capability.
How to define the measurement period, relevance, and human-time boundaries remains open.

## Open implementation decisions

These are investigation questions, not additional product requirements or permission grants:

- **H3/H4-03:** The approved fact model, manual editor, kit snapshot, and explicit export controls are
  implemented. Demographic answers use existing candidate-scoped facts and are excluded from profile
  exports, matching/scoring, and automatic form plans; they are separately opt-in for kit exports.
  Package snapshots store demographic values alongside other information in SQLite without additional
  field-level encryption. Determine required at-rest protection before real-data deployment; do not
  infer a key-management design. There is no automatic demographic-disclosure authorization yet.
- **H5-01:** Which authorized APIs actually cover the target roles/regions and at what limits/cost?
  Define scale and preference normalization after source capabilities are verified.
- **H5-02:** Which authorized alert-import methods and formats are available, and what import cadence
  and retention are appropriate?
- **H5-03:** What evidence/confidence rule is sufficient to identify an original posting, and how should
  canonical URLs and conflicting requisition identifiers be handled?
- **H5-04:** Which authorized destination sources and confidence threshold are acceptable?
- **H5-05:** Which employer/platform forms and interactions are explicitly permitted? Determine supported
  form variants and secure session/secret handling without putting passwords in SQLite.
- **H5-06:** What authorization evidence and audit retention are required for each route, and how is an
  uncertain submission state reconciled without an automatic retry?
- **H5-07:** Define valid weight ranges, normalization behavior, and compatibility with existing
  assessments before implementation. This item approves only the specified candidate-specific weights,
  not a broader redesign of H2 scoring or ranking.
- **H5-08:** Determine backup location, protection, retention, recovery/key handling, and restore checks.
- **H5-09:** Determine supported installation environments and the exact migration/rollback validation
  matrix.
- **H5-10:** Select identity, role, access-review, and revocation requirements with IT approval.
- **H5-11:** Set comparable cost/operations assumptions and authorization criteria for the named hosting
  options; evaluation alone does not approve deployment.
- **H5-12:** Verify the four reported extraction observations with authorized test material before
  classifying any as a current defect or proposing a correction.
- **H5-13:** Determine how confirmation handles active monitoring or in-flight discovery while ensuring
  deletion remains limited to configuration.

## Inspection record

The existing `Fact` table, verification workflow, profile-file aggregation, application package, and
manual handoff are reused. Inspection identified missing education years and structured professional
membership/project records, incomplete deterministic mapping of confirmed facts, and hidden package
answer provenance. No second candidate-profile database or new application state machine is justified.

The H3/H4-03 delivery extends existing employment facts with responsibilities, leadership, technologies,
methodologies, and candidate-entered employment status; snapshots verified candidate information in the
application package for review and manual copying; and marks the snapshot stale when confirmed facts change.
The dashboard and CLI expose
the information without exporting internal fact IDs. Demographic values require separate opt-in for kit
display/export and are excluded from profile-file exports and scoring. This does not add browser form
automation or submission. Confirmed kit exports record a hash-bound, candidate-scoped manual-use selection
for future reuse; that selection does not authorize submission and becomes unavailable when the kit is stale.

## Delivery boundaries

- H3 and H4 were delivered and committed separately.
- Use fictional data and local offline tooling unless separately authorized.
- Do not install dependencies, access external or production services/data, or push code without separate
  authorization.
- H3/H4-03 is complete within the offline scope above. H5-01 has an offline implementation, but operational
  acceptance remains pending source authorization and validation. This does not change H2
  scoring, ranking, or eligibility; H5-07 remains an approved pending future enhancement, not
  authorization for a broader scoring redesign.
