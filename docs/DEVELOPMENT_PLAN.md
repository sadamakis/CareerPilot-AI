# Development plan

## Milestone 1: recruitment engine (done)

- Candidate profiles, resume drafting and fact confirmation
- Greenhouse, Lever and Adzuna sources; links; saved job-alert emails
- Requirement, pay and working-arrangement extraction
- Explained, configurable scoring with leadership detection
- Authorization rules, application states and audit log
- Dashboard, command line and Excel export

The authorization rules and audit log were moved forward from Milestone 3. Every later feature
depends on them, and they are hard to add safely afterwards.

## Phase A: safe execution (done)

- Application history and duplicate prevention, including applications made elsewhere
- Frozen, versioned application packages
- Attempts with retry limits, crash recovery and separate failure types
- Every rule checked again immediately before submitting
- Database migrations

## Phase B: end-to-end prototype (done)

- Local test website with realistic questions, uploads, errors and confirmation
- Browser runner: reads the form, fills it, checks it against the approved package, sends it once
- Template resume and cover letter from confirmed facts, without AI
- Tests that break it on purpose at every stage
- Explicit confirmation, warning and export before deleting a candidate

## Phase C: real application questions (done)

`careerpilot assess` reads the application questions that employers publish through Greenhouse and
compares them with a candidate's confirmed facts. Nothing is filled in or sent.

**Measured on 2026-12-26:** 320 applications (40 each, spread over everything advertised) at SoFi,
Affirm, Stripe, Coinbase, GitLab, Oscar Health, Instacart and Datadog, for the fictional demo
candidate. 6,697 questions, of which 4,746 are required (about 15 per application).

| | Required | Optional |
|---|---|---|
| Answerable today | 33.8% | 28.9% |
| Possible with AI interpretation | 18.5% | 3.2% |
| Needs candidate information | 32.0% | 64.8% |
| Needs candidate authorization | 7.2% | 0.1% |
| Unsupported field type | 8.4% | 3.1% |

| Whole applications that could be completed | Share |
|---|---|
| Today | 0% |
| If every field type were supported | 0.3% |
| ... plus AI interpretation | 0.6% |
| ... plus saved answers from the candidate | 39.7% |
| ... plus approved declarations | 100% |
| Without AI: 50 / 75 / 100 saved answers, plus approved declarations | 37% / 68% / 75% |

**What this shows**

- One open question is enough to stop an application, so answering a third of the questions
  completes almost none. AI alone changes little, because nearly every form also asks something only
  the candidate knows.
- Employers repeat themselves. Most open questions are the same few dozen: where you live, work
  authorization, sponsorship, whether you worked there before, how you heard about the job. Answering
  them once is worth more than AI.
- AI is useful for the long tail: 164 of the 252 open wordings were asked only once.
- **Human verification is the largest obstacle.** In a separate check of one form from each of 15
  employers, 13 loaded reCAPTCHA in its invisible form. CareerPilot does not work around it.
- Real pages differ from the test website. Greenhouse's own fields have no names, its dropdowns are
  custom controls, SoFi embeds the form in a frame, and Stripe has its own page. The form reader
  reported these as unsupported instead of guessing.
- Some employers restrict AI: "Do not use ChatGPT or AI-generated content in your application".

**How far to trust the numbers**

- Eight technology, finance and health companies that use Greenhouse are not the whole job market.
- They depend on the candidate. The demo candidate has two saved answers.
- "Possible with AI" means the facts cover the topic, not that AI would get it right.
- The saved-answer shares are upper estimates: some of those answers are only true for certain
  countries, and all of them assume every field type works.
- The questions come from Greenhouse's data, not from the web page, so they do not include obstacles
  on the page such as human verification.

## Phase D: answers, AI and readiness (done)

- **D1** Structured facts and saved answers with rules for when they apply
- **D2** Custom dropdowns, search boxes, multiple choice, conditional questions, several pages, and
  pausing for human verification
- **D3** Interchangeable AI providers for matching, drafting and judging requirements
- **D4** Readiness per application and the metrics defined in [Architecture](ARCHITECTURE.md)

**Measured on 2026-12-26** with the same employers, number of applications and method as Phase C:

| Required questions | Phase C | Phase D |
|---|---|---|
| Answerable | 33.8% | **62.3%** |
| Possible with AI interpretation | 18.5% | 3.3% |
| Needs candidate information | 32.0% | 27.2% |
| Needs candidate authorization | 7.2% | 7.2% |
| Unsupported field type | 8.4% | 0% |

| Applications completable without AI | Phase C | Phase D |
|---|---|---|
| Today | 0% | 0.6% |
| With 25 more saved answers and approved declarations | 0.9% | 41% |
| With 50 | 37% | 73% |

The gain has two causes: better rules, and a demo candidate who now also states where they live, may
work and have worked, plus three saved answers. Neither would help without the other.

**On real pages** (read only, one form from each of 15 employers), the form reader recognized 193 of
204 required questions under the same name. Before Phase D it recognized almost none.

**AARR on real postings is 0%** (0 of 2 eligible jobs for the demo candidate; 54% of their required
questions answered). It will stay 0% for Greenhouse until its rules on automated applications have
been reviewed, whatever else improves. On the local test website it is 100%.

**Not shown yet:** the quality of AI replies. No AI model was available, so AI was tested with
scripted replies. That shows wrong replies are caught, not how often a real model is right.

## Phase E: real websites (done)

**E1, permissions: done.** Findings, sources and the full recommendation are in
[Platforms](PLATFORMS.md).

- No platform reviewed clearly authorizes a candidate's software to submit. Official submission APIs
  need the employer's key or a partnership.
- Finding jobs is clearly allowed on Greenhouse and Lever, and reading questions on Greenhouse.
- Three of 23 employers limit how often a person may apply. CareerPilot now respects that.

**E2, applying by hand with a complete kit: completed and approved on 2026-12-27.** The accepted baseline is
commit `b16dd75`. Its remaining limitations are listed under "Known limits" and do not reopen it.
Approved design:

| Step | Result | Status |
|---|---|---|
| 1-4 | Handoff to the candidate: confirm, release, or say that the outcome is uncertain | Done |
| 5 | Each package records where its form came from, and each attempt checks the live form | Done |
| 6 | Application kits, with protection for sensitive answers | Done |
| 7 | Assisted readiness, measured separately from AARR | Done |
| 8 | Permission checked per platform, employer and route: web form, API or email | Done |
| 9 | Dashboard and command line | Done |
| 10 | Harder forms, on the local test website only | Done |

Rules that must keep holding:

- Handed over does not mean submitted. Opening a link, exporting a kit or waiting changes nothing.
- An uncertain outcome blocks applying again, automatically or by a new handoff, until the candidate
  resolves it.
- **Published** questions allow a kit only. An **inspected** form allows asking for authorization. A form
  **validated** in the same attempt, just before sending, allows sending.
- Kits stay in the local data folder, are never sent anywhere by CareerPilot, and are exported only after
  a warning. Optional sensitive answers are left out unless the candidate includes them.
- Permission for one route, employer or platform never applies to another. Unknown is refused.

Also needed: a real candidate profile, and a trial with a real AI model.

**Acceptance review, 2026-12-27,** with a fictional candidate and local websites only. It used the
existing tests, extra edge cases, and a walk through the real dashboard. Defects found and corrected:

| Defect | Correction |
|---|---|
| Birth date, Social Security, passport, religion, marital status and health questions were not treated as sensitive | Added to the sensitive topics |
| A general "no sponsorship needed" was also used for jobs in countries where the candidate may not work | Such answers are used only where the candidate's work rights are known |
| Two documents with the same name overwrote each other when a kit was unpacked | Each gets its own name |
| A kit did not say that the form refuses the resume's file type | Listed as missing |
| "I submitted it" was preselected after a handoff | Nothing is preselected |

Not shown yet: E2 was built and tested with fictional candidates, postings and websites on one computer.
Kits have not been tried with a real application form, and the harder forms only with the local test
website.

If a platform gives permission: read, rehearse and stop before the submit button first.

## Phase F: controlled autonomy, proven locally (done)

**Completed and approved on 2026-12-27.** The accepted baseline is commit `5d2f8b9`. Its remaining
limitations are listed under "Known limits" and do not reopen it. Everything ran on one computer, with
fictional candidates, employers and messages. `testing` and `production` need separate authorization.

| Step | Result | Status |
|---|---|---|
| F1 | Execution modes, enforced for the whole program | Done |
| F2 | Supervised submission: the candidate approves one exact application, for at most 24 hours | Done |
| F4 | Emergency stop, and a pause after 1 uncertain outcome or 3 failures in a row | Done |
| F5 | Five simulated employers and at least 200 simulated applications | Done |
| F3 | One command for a daily run that can be interrupted and repeated safely | Done |
| F6 | Follow-up: saved recruiter messages, reminders | Done |

**The campaign, 2026-12-27:** an autonomous and a supervised candidate, both fictional, worked at the same
time on 220 postings from five simulated employers for 35 minutes. Forms misbehaved at random, five
emergency stops were pressed, five runs were interrupted (three of them while sending) and six second runs
competed.

| | Autonomous | Supervised | Total |
|---|---|---|---|
| Confirmed | 137 | 90 | 227 |
| Uncertain | 12 | 11 | 23, of which 20 had arrived |
| Received by the employers | | | **247** |

| What must never happen | Found |
|---|---|
| The same position applied to twice | 0 |
| Sent without valid authorization | 0 |
| Tried again after an uncertain outcome | 0 |
| Supervised, but sent without a valid approval of that package | 0 |
| Sent while stopped or paused | 0 |
| Another candidate's data, document or approval used | 0 |
| More than the employer's limit | 0 (both candidates reached it: 10 each) |
| Connections to other computers | 0 seen |

- The employers' own records were compared with CareerPilot's, then checked again with separate database
  queries. Connections were sampled 471 times, about every four seconds, so a shorter one could be missed
  by the sampling. Python and the browser refuse them as well.
- The 23 uncertain outcomes were caused on purpose, by missing confirmations, dropped connections and
  interruptions. CareerPilot paused each time instead of trying again.
- 83 approvals were refused, all for the employer's limit or a repeated posting.

**Defect found by the campaign, and corrected:** while CareerPilot tried out a form, it could keep the
database locked for up to 8 seconds. With two candidates at work, the other run then failed. Once this
happened just after sending, which made a normal submission uncertain. Nothing was sent twice. Changes are
now saved before slow work, programs wait longer for their turn, and a test checks it.

**Dashboard review, 2026-12-27:** two fictional candidates and simulated employers, in a real browser that
could only reach this computer. It covered approving, everything that ends an approval, stopping, pausing,
daily summaries, messages, follow-ups and isolation. The rules behind the dashboard refused everything
they should. The dashboard itself had five defects, now corrected and tested:

| Defect | Correction |
|---|---|
| An approval that had expired or ended was still shown as valid | Shows that it ended, and why |
| The resume and cover letter could not be read before approving them | Each can be opened. They are the same files the employer receives |
| One candidate could be resumed but not paused | A pause button |
| Daily runs appeared only as raw log entries | A readable summary per run on the Activity page |
| Web addresses in recruiters' messages and job postings became links | Shown as plain text |

**What this does not show:** whether a real website accepts these applications, how often real forms
change, or that any platform permits it. AARR on real postings is still 0%.

Rules that must keep holding, in addition to those of Phase E:

- Candidates stay isolated: data, documents, approvals and history never cross.
- No position is applied to twice, and employers' application limits are respected.
- Permission is checked for each platform, employer and route.
- A supervised approval covers one exact package, lasts at most 24 hours, and ends if anything changes.
- The emergency stop and each candidate's pause are checked again immediately before sending.
- An uncertain submission is never tried again automatically.
- `offline` is the default execution mode, and a candidate cannot lift it.
- `allow_saving_drafts` is off by default.
- Simulated and real submissions are measured separately.

A real trial comes later. It needs permission from a platform or employer, and IT's authorization.

## Guides for beginners (done)

On 2026-12-27 the guides for candidates and administrators were written by following every step in the real dashboard
with a fictional candidate. Small faults found on the way were corrected.

## Phase G: usable without technical knowledge (done; installation not validated)

**Approved on 2026-12-28.** G1 to G6 are completed and approved. G7 is prepared and accepted, but its validation is
outstanding. The accepted baseline is commit `57f1e65`. This closes the part of Phase G that can be developed locally; what
is outstanding is tracked below and does not reopen it.

Nothing was redesigned: the forms use the existing validation, facts and rules.

| Step | Result | Status |
|---|---|---|
| G1 | Preferences, limits and ways of applying as a form; preferred employers and industries, not scored | Done |
| G2 | Facts are corrected, confirmed, rejected and added in the dashboard | Done |
| G3 | A new resume is compared; nothing confirmed is lost without a choice | Done |
| G4 | One form for a job, with the score and duplicate warnings at once | Done |
| G5 | A start page with the next step; plain words | Done |
| G6 | Portable, verified backups and safe restoring, for fictional data | Done |
| G7 | A file that installs and updates | **Prepared and accepted, not validated** |

**Tests, 2026-12-27:** all 799 regular tests pass. The example with Morgan Demo was completed in the real dashboard, from
the resume to the recorded application, without editing any structured text. No input on any page is shared by two
candidates.

**The campaign, repeated with the finished Phase G:** two fictional candidates, five simulated employers, 40 minutes, six
emergency stops, twelve interrupted runs (three while sending) and eight competing runs.

| | Autonomous | Supervised | Total |
|---|---|---|---|
| Confirmed | 138 | 77 | 215 |
| Uncertain | 12 | 11 | 23, of which 20 had arrived |
| Received by the employers | | | **235** |

| What must never happen | Found |
|---|---|
| The same position applied to twice | 0 |
| Sent without valid authorization | 0 |
| Tried again after an uncertain outcome | 0 |
| Supervised, but sent without a valid approval of exactly that content | 0 of 90 |
| Another candidate's job, package or history used | 0 |
| More than the employer's limit | 0 (both candidates reached it: 10 each) |
| Connections to other computers | 0 seen in 577 samples; all 441 browsers had the host lock |

The campaign was run three times:

1. It passed, but the connection check reported an outside address in two samples, and one browser without the host lock.
   Probably another program was counted by mistake, but this is **not proven**.
2. No violation, but it failed because the emergency stop, left to chance, never happened. The test now makes
   sure that every disturbance happens. One sample showed an open UDP socket. Its purpose is **unknown**.
3. It passed, and neither observation occurred again. The figures above are from this run.

What is known about both observations is in
[Security](SECURITY.md#unresolved-two-observations-of-the-network-check-2026-12-27).

**Defects found in Phase G, and corrected:**

| Defect | Correction |
|---|---|
| Unsaved text and uploaded files stayed on the page after switching candidates (older than Phase G) | Every input belongs to one candidate, checked on all pages |
| Uploading a new resume removed details the candidate had entered | Compared first; nothing confirmed is lost without a choice |
| An employer's name could become a skill | Employer names are no longer read as skills |
| A fact with an unfilled placeholder could be confirmed | Refused until it is filled in |

**Corrected on 2026-12-28, after the approval and with separate permission:**

| Defect | Correction |
|---|---|
| After a candidate was deleted, the list still showed that name while another candidate's pages were open | Nobody is selected; the candidate is chosen on a separate page |
| The database gives a new candidate the number of a deleted one. Until the page was reloaded, the new one was offered the deleted one's backup file | After a deletion, the dashboard forgets everything it had remembered |

**What this does not show:** that the installation works on a clean computer, that real beginners manage alone, or that
real resumes are read well.

Rules that must keep holding, in addition to those of Phases E and F:

- CareerPilot itself stays independent of any person; everything personal is in the candidate's own profile.
- Candidates stay isolated on the screen too, including unsaved text and uploaded files.
- Every fact keeps its origin. When a fact changes, applications prepared with it must be prepared again.
- Nothing a candidate confirmed or entered is replaced without their choice.
- Preferred employers and industries are not experience, and do not change the score.
- Unencrypted backups are only for fictional data, and restoring never overwrites data unasked.

### Outstanding validation

These need people, computers or permissions outside local development. None has been started.

| # | Outstanding | Needed before |
|---|---|---|
| 1 | Installing on a clean, authorized computer | Calling the installation validated, or giving it to others |
| 2 | Two or three people without technical knowledge try CareerPilot | Calling it easy for beginners |
| 3 | Encryption and privacy controls for backups | Backing up real candidates' data |
| 4 | Secure sign-in | Any shared or hosted use |
| 5 | Real recruitment websites and autonomous applications there: permission from the platform, IT's authorization, and a trial | Any real submission by CareerPilot |

Details are in [Phase G user-experience gaps](PHASE_G_USER_EXPERIENCE_GAPS.md). Phase H, external integrations and
deployment each need separate authorization.

## Phase G8: resumes and letters for one job (built, waiting for approval)

Approved on 2026-12-28. The version for the G7 installation test is commit `05226cb`, tagged `g7-baseline`; G8 is not part of it.

| Step | Result | Status |
|---|---|---|
| G8.1 | Limits for each candidate; additional documents, whose statements count after confirmation | Done |
| G8.2 | Exact counting of changed words, protected content, and a check of the finished file | Done |
| G8.3 | PDFs made with Word; pages, text and layout compared with the original | Done |
| G8.4 | Suggestions with reasons, accepted one by one; frozen versions; approval of the finished document | Done |
| G8.5 | Cover letters from confirmed facts, approved one by one | Done |
| G8.6 | Only approved documents enter an application, in every mode | Done |
| G8.7 | Acceptance, guides and screenshots | Done |

**Changed behavior:** the short standard letter was added without asking. Now no letter is included unless the candidate approved it. If a
form requires one, the application stops as *Needs you*. The same holds for a resume CareerPilot wrote from facts, which is now the
same for every job.

**Acceptance with the real Word, 2026-12-28:** 22 fictional postings and 5 fictional executives, with minimal tailoring, at most 10% of the words and
at most 2 pages. Separate code read the files and the PDFs.

| | Result |
|---|---|
| Postings with useful tailoring | 8 of 22 (36%) |
| Postings with the original | 14 of 22 (64%): 10 without a clear benefit, 4 with a layout that cannot be read reliably |
| Words changed | 2.4% on average, 4.9% at most |
| Pages | All 8 versions have 2 pages, as their originals |
| Refused because of the PDF | 0 in this run; separate tests with too many pages, missing text and another layout were all refused |
| Cover letters | 22 of 22 on one page; 14 with results from the resume, 8 without a matching one |

| What must never happen | Found |
|---|---|
| A protected statement changed, or a figure, employer, title, date or qualification lost | 0 |
| A version over the word limit or the page limit approved | 0 |
| An original file changed | 0 |
| A document without approval in an application | 0 |
| An unsupported figure in a letter | 0 |
| An approval that survived a change | 0 |
| A document of one candidate at another | 0 |

**Final runs, 2026-12-28, commit `dc16f03`:**

| Run | Result |
|---|---|
| Regular tests | 1,036 passed |
| Tests with the real Word | 8 passed; the figures above are from this run |
| Campaign: simulated employers, 2 fictional candidates, 35 simulated days | Passed: 256 applications received, 239 confirmed, 19 with an unknown outcome and none of them sent again |
| Approved in the campaign | 61 tailored resumes and 57 letters |
| Separate check of the campaign database, 266 attempts to send | 44 used a tailored resume and 25 a letter, each approved for that job before sending; no duplicates, no mixed candidates, all 29 files unchanged |
| Connections during the campaign, 575 samples | None outside this computer |

An independent review of the code found 22 defects in three rounds. All were corrected and have tests. The worst were: words added
to a protected title were accepted, "$3 B" passed for "$3 M", and an approval survived a changed fact. The review only shows
what was found, not that nothing is left.

The campaign used simulated PDFs, and all its tailored resumes had a reordered skill list. Other kinds of changes were tested separately.

## Phase G8.8: application resume strategy (done, waiting for final approval)

G8.8 adds two per-candidate choices:

| Strategy | Behavior |
|---|---|
| Always use my original resume | Uses the primary resume unchanged and does not evaluate or select tailoring |
| Let CareerPilot decide | Evaluates each relevant job, recommends the original or a conservative tailored version, and requires approval before package use |

The default is **Always use my original resume** for new and existing candidates. The strategy changes future package
selection only. Submitted applications and audit history remain unchanged.

Implementation uses the existing tailoring engine, Word rendering checks, document versioning, approval invalidation,
candidate isolation and application-package safeguards. Tailored recommendations are not rendered until the candidate
prepares a version for review. The Level 3 restriction remains unchanged offline.

**Final validation, 2026-12-28:**

| Check | Result |
|---|---|
| Regression suite | 1043 passed; acceptance and Word markers excluded as separate runs |
| Real Word acceptance | 8 passed; 22 postings, 5 executives; 8 useful tailorings and 14 original fallbacks |
| Simulated campaign | Passed; 254 applications received, 238 submitted, 20 unknown outcomes, 13 failed and 155 exceptions |
| G8.8 strategy tests | Original selection ignores tailored versions; Decide selection uses only the approved version for the correct job |
| Screenshots | Both strategy choices are documented with local fictional-dashboard screenshots |

The G8.8 implementation is ready for your final G8.8 approval. It does not begin Phase H or deployment.

## Phase G8.9: résumé extraction and profile reconciliation (done)

G8.9 fixes real-user onboarding classifications and separates professional fit from application eligibility.

Implementation uses the existing resume reader, fact store, matching engine and dashboard. It adds structured fact kinds
for professional development, publications and professional links, plus a `Needs classification` review state. Ambiguous
DOCX content is preserved rather than silently discarded.

The first implementation increment adds:

- Section-aware degree, certification, course, publication and link extraction.
- MSc, BSc and PhD abbreviation recognition.
- Replacement reconciliation modes and a fresh-extraction review action.
- Change-category review for extracted facts.
- Comma-separated skill splitting.
- Professional-fit and eligibility separation.
- Effective normalized weights in the scoring breakdown.
- Assessment timestamps and a Recalculate match control.

**Final validation, 2026-12-28:**

| Check | Result |
|---|---|
| Regression suite | 1047 tests passed after G8.9; the supplied 86.75 example passed separately |
| Real Word acceptance | 8 passed; 22 postings and 5 executives |
| Simulated campaign | Passed; 256 applications received, 240 submitted, 19 unknown outcomes |
| Concurrency | Package preparation serialized; the campaign rerun had no duplicate-package warning |
| Fictional extraction | Three degrees, courses, certifications, publications and professional links are classified separately |
| Scoring transparency | Effective percentages, professional fit, eligibility restrictions and assessment timestamps are shown |

Local implementation commits:

| Increment | Commit |
|---|---|
| Extraction, reconciliation, skills and scoring foundation | `d982017` |
| Stable assessment timestamps | `314644d` |
| Concurrent package preparation protection | `5ffc6e3` |

**Limits, stated honestly:**

- Fixed rules can choose, reorder and quote. They cannot write good new sentences or imitate a tone. For most postings the original is
  the right answer.
- The claim check compares words and figures. It cannot judge meaning.
- Suggestions depend on common words. Results that fit in other words have to be chosen by the candidate.
- Resumes need clear headings and a Word file. Text boxes, mixed formatting and PDF files are not changed.
- Only fictional documents were used. How well real resumes work is unknown.
- Without Word, candidates make the PDFs themselves. This was tested with simulated PDFs only.

## Approved candidate-data architecture and H3 requirements

**Decision recorded 2026-12-29:** My Facts is the authoritative, candidate-specific source for confirmed
professional qualifications and structured application information. It is comprehensive and has no
two-page limit. The approved original resume remains a separate, concise application attachment; preserve
it, and keep tailoring optional and approval-gated. Resume extraction is optional onboarding assistance,
not a prerequisite for matching or structured application preparation, and may not replace confirmed facts.
H2 matching continues to use all available confirmed facts; its scoring, ranking, and eligibility behavior
are unchanged.

Before any H3 implementation, inspect the existing My Facts model and dashboard for their ability to capture,
confirm, and reuse:

- Complete employment history, titles, employers, dates, responsibilities, and quantified accomplishments.
- Education, certifications, professional courses, publications, skills, technologies, methodologies,
  leadership, and industry experience.
- Work authorization, salary expectations, and confirmed answers to common and employer-specific questions.
- Mapping from those confirmed facts and approved answers into structured application fields, with the
  approved resume attached separately.

Use the existing candidate-scoped fact and answer records. Identify concrete capture or mapping gaps first,
then propose only the smallest necessary extensions; do not create a second candidate-profile database.
H3 must preserve candidate isolation, verification, application approval, and resume-preservation safeguards.
Never invent qualifications or answers, and never assume an employer's ATS will rely on structured fields
instead of parsing an uploaded resume. Additional G8.9 extraction work is out of scope unless a concrete
H3 dependency or defect demonstrates it is required.

### H3 inspection findings and implementation

The pre-implementation inspection found that the existing candidate-scoped `Fact` rows, verification
states, `My facts` page, application packages, approved-document selection, and manual handoff provide
the right foundation. A second profile database or application state machine is not needed.

The concrete gaps were:

- Education facts had no start or completion year.
- Professional memberships and projects had no structured fact types or manual entry/edit fields.
- The deterministic application-answer planner did not map the full set of confirmed employment,
  education, certification, course, publication, membership, project, skill, and industry facts.
- Package answers already stored supporting fact IDs, but the candidate could not see those IDs in the
  application review or find them on the `My facts` page.

H3 adds education years and the missing membership/project fact types to the existing fact records and
profile-file import/export. My Facts exposes manual entry and correction with year validation. Structured
answers select individual numbered records only when unambiguous, use confirmed facts, retain their
supporting IDs, and leave unsupported or unknown fields unanswered. No database table or migration was
needed. The approved original resume remains a separate, unchanged attachment; kit preparation does not
submit an application or change application status.

H3 validation passed using the existing authorized local environment: the default offline pytest suite,
the focused fact/answer/kit/dashboard and assessment regressions, and `ruff check src tests`. No
dependencies were installed. H3 changes do not alter H2 scoring, ranking, or eligibility behavior.

### H4 review provenance

H4 exposes each prepared answer's existing supporting fact IDs in the internal application-kit review
and lets candidates find those IDs on My Facts cards. Internal database identifiers are omitted from
the exported, employer-facing application kit. H4 reuses the frozen package, current kit flow, and
candidate-scoped facts; it adds no profile store, package format, approval flow, or submission path.
The candidate guide explains the in-app cross-reference.

H4 validation passed using the existing authorized local environment: focused H3/H4, kit, dashboard,
and handoff regressions; the default offline pytest suite; and `ruff check src tests`. No dependencies
were installed. Application state and history remain unchanged by preparing or reviewing a kit.

### Deferred H3/H4-03: comprehensive application information preparation

The approved comprehensive structured-information preparation enhancement remains Pending and High
priority. It covers mapping the candidate's confirmed My Facts and approved answers into employer
application fields while keeping the approved original resume separate. It is distinct from preparing
and exporting a manual application kit and from any future browser automation or submission. Its scope
and safeguards are recorded in the [development backlog](DEVELOPMENT_BACKLOG.md).

H5 remains the next major development priority. Broad discovery builds on H1/H2 and can proceed
independently of H3/H4-03. H5 application-form completion depends on H3/H4-03; authorized submission
is a later step that depends on completed forms, permissions, verification, and duplicate-prevention
safeguards. Backlog entries do not authorize external integrations, production data, or live testing.

## What costs money

| Free | Possibly paid |
|---|---|
| Everything built so far | Hosted AI providers (check current free tiers) |
| Greenhouse and Lever postings | Hosting for unattended or multi-user use |
| Adzuna, with a free key (check its limits) | Commercial job-data feeds |
| Local AI models, Playwright | |

## Constraints that shape the design

- **LinkedIn prohibits automation** of its site, including by AI agents. It can be a source of leads
  through alert emails and pasted links, but Easy Apply is out of scope without an authorized
  integration.
- **There is no general API for candidates to apply.** Greenhouse and Lever submission APIs need the
  employer's key, so submission means using the public form in a browser.
- **CAPTCHAs, assessments and new legal declarations** go to the exception queue. Some applications
  will always need the candidate.

## Known limits

- Duplicates can only be found among applications CareerPilot knows about. The same holds for
  employers' limits, which also need the employer's name in the history. Limits an employer does not
  publish cannot be known.
- An employer listed under quite different names (a brand and its parent company) is matched only by
  requisition ID or link.
- Retries happen at the next run. Nothing starts `careerpilot daily` by itself; that needs a scheduled task
  in the operating system.
- The browser is only allowed to contact the local test website. Simulated employers show that CareerPilot
  keeps its rules, not that a real website accepts or permits its applications.
- Forms that store each page cannot be used in supervised mode.
- If a confirmed answer changes after an approval, the application stops and is shown as "Needs you". Set its status to
  shortlisted to have it prepared again.
- The dashboard does not refresh by itself while a run is working.
- An email address in a recruiter's message is clickable and opens the mail program.
- Recruiter messages are understood in common English wordings only, and must be saved as files by hand.
- If a site stores pages one by one, what it stored earlier is not read back before submitting. A crash
  starts again from the first page and can leave an unfinished draft on the site.
- After a document was approved for a stopped application, its status has to be set to shortlisted to have it prepared again.
- A kit made from published questions can miss some that only appear on the form.
- Kits have not been tried with a real application form or real candidate data, and the harder forms only
  with the local test website.
- `allow_saving_drafts` stays off unless a candidate turns it on, so forms that store each page count as
  not fully read.
- Kits and backups are not encrypted. Backups are only accepted for fictional data.
- A backup cannot be merged into existing data.
- Sensitive questions are recognized by their wording. An unusual one could be missed, so read the kit
  before sharing it.
- Email invitations are recognized only in common English wordings.
- Rules cover common English wordings. Others need AI or a saved answer.
- Names of more than two words are not split into first and last name; add saved answers for these.
- Many requirements are prose ("strong communicator") and are reported as uncertain.
- Extraction patterns assume English postings. Pay and place rules are strongest for the US.
- Resume reading depends on layout. Expect corrections, especially for columns, tables and other languages.
- Greenhouse and Lever are searched by employer. Broad keyword search needs Adzuna, which returns
  only snippets, so those jobs need the full description before scoring means much.
- Dimension weights are reasonable starting points, not tuned values.
