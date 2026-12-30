# Architecture

## Shape of the system

```text
 sources/ ──► JobPosting ──► workspace ──► matching/ ──► policy ──► workflow ──► (submission)
 Greenhouse                  database      score and     may the     state
 Lever                       per           explain       agent act?  machine
 Adzuna                      candidate
 links, alert emails              ▲
                                  │
 manually entered facts ──► confirmed facts ──► matching and structured application answers
 optional resume extraction ──► review proposal ──► confirmed facts
 approved original resume ───────────────────────► separate application attachment

 cli.py and dashboard/ both call services.py and workflow.py; neither holds business rules.
```

It is one Python application with clear module boundaries, not a set of services or agents.

| Module | Responsibility |
|---|---|
| `schemas.py` | Validated domain objects; no database or network |
| `db.py` | Tables and constraints |
| `workspace.py` | The only route to candidate data; enforces isolation |
| `sources/` | Turn external sources into `JobPosting` objects |
| `broad_discovery.py` | Conservative candidate-preference checks before H2 assessment |
| `text.py` | HTML to text; extract requirements, pay and working arrangement |
| `matching/` | Deterministic, explained scoring |
| `policy.py` | Decides whether the agent may act |
| `history.py` | Every application ever sent, and whether a job is a duplicate of one |
| `packages.py` | Frozen application answers/documents plus review-only candidate information |
| `kit.py` | Everything the candidate needs to submit an application themselves |
| `sites.py`, `routes.py` | What platforms and employers permit, for each way of applying |
| `workflow.py` | Application states and who may change them |
| `modes.py` | Offline, testing or production, enforced for the whole program |
| `approvals.py` | The candidate's approval of one exact application |
| `safety.py` | Emergency stop, and pausing one candidate |
| `daily.py` | One command for a day's work, safe to interrupt and repeat |
| `followup.py` | Saved recruiter messages, and when to ask for news |
| `attempts.py` | Runs an approved application: final check, retries, crash recovery |
| `answers.py` | Answers questions from confirmed facts by fixed rules |
| `ai_providers.py` | Interchangeable AI services |
| `ai.py` | What AI is asked, and how its replies are checked |
| `onboarding.py` | The next step for a candidate, derived from what is stored |
| `resume.py`, `resume_update.py` | Reads a resume; compares a new one with what is known |
| `supporting.py` | Additional documents and the statements confirmed from them |
| `docx_text.py` | Reads and changes the words of a Word file, counts changes, and proves that nothing else differs |
| `tailoring.py` | What may change in a resume, what is protected, and suggestions for one job |
| `claims.py` | Finds claims in a text that no confirmed fact supports |
| `letters.py` | Cover letters from confirmed facts |
| `rendering.py` | Makes a PDF with Word and compares it with the original's |
| `versions.py`, `job_documents.py` | Versions for one job, their approval, and which document may be used |
| `backup.py` | Portable, verified backups, and restoring them |
| `matching/preferred.py` | Preferred employers and industries, outside the score |
| `dashboard/` | One module per group of pages. `common.py` holds what they share |
| `readiness.py` | How close each application is to autonomous submission, and why not |
| `assessment.py` | Measures how much of real application forms could be completed |
| `automation/runner.py` | Drives the browser: read, fill, check, send, record the answer |
| `automation/forms.py` | Understands forms and matches questions to confirmed facts |
| `automation/documents.py` | The document for an application, and a simple resume for people without one |
| `automation/testsite.py` | The local pretend employer website |
| `automation/market.py` | Five pretend employers with many jobs, for whole campaigns |
| `migrations/` | Database upgrades, applied automatically when the database is opened |
| `services.py` | Use cases shared by the command line and dashboard |

## Three layers

| Layer | Contains | Where |
|---|---|---|
| **Core** | Discovery, matching, form handling, AI, rules engine, workflow, metrics, security | `src/careerpilot`, `defaults/` |
| **Candidate configuration** | Target roles, pay, places, scoring weights, sources, what the agent may do, AI choice | `candidates.profile` |
| **Candidate evidence and history** | Facts, saved answers, documents, applications, submissions, recruiter details | Their own tables, one candidate each |

Core knows *kinds* of questions, places and platforms, never a person. A test fails if anything from
a candidate profile appears in it. The YAML profile holds configuration and evidence together for
convenience, but they are stored and used separately.

## Decisions and reasons

### A workflow, not a group of agents
The process has a known order, so an explicit state machine is easier to test, audit and resume
than agents talking to each other. AI will be called at specific steps that need language
understanding. A real agent loop is planned in one place: navigating unfamiliar application forms.

### AI interprets, code decides
Permission to submit comes only from `policy.decide`, a pure function without AI. Job descriptions
are untrusted text that could contain instructions aimed at a model, so no model output can grant
permission.

### Facts are the source of truth
Each claim about a candidate is a `Fact` with a status. Only verified facts can satisfy a
requirement. Changing a fact creates a new unverified one. Generated text must cite fact
IDs, which makes invented experience detectable.

### Candidate facts and application resumes are separate
My Facts is the authoritative, candidate-specific record of professional qualifications and structured
application information. It has no page-count limit. It includes employment history and accomplishments,
education, certifications and courses, publications, skills, leadership and industry experience, work
authorization, and confirmed answers to application questions. Facts may be entered manually and must be
confirmed before they support matching or applications.

Employment facts may separately record an explicitly entered employment status, responsibilities,
leadership experience, technologies, and methodologies. The application kit snapshots verified candidate
information for review and manual copying; it is not sent by the application workflow. Changes to the
confirmed information make that snapshot stale.
The approved original resume remains a separate attachment. No second profile store or database migration
is used.

Demographic answers are stored only when the candidate explicitly provides them. They are excluded from
profile-file exports and job matching/scoring. Kits hide them unless the candidate separately opts in to
showing and exporting them; the kit audit records inclusion choices, never answer values. The existing
candidate-scoped SQLite store has no additional field-level encryption. Automatic form plans exclude
demographic answers; a manual-kit opt-in does not authorize them for automation.

The existing append-only approval audit records which information and answers were included in a confirmed
manual-kit export, bound to the exact package hash. `approved_kit_information` returns only that selection
while the kit remains current; earlier exports without a bound selection require renewed confirmation.
This manual-use approval cannot authorize automatic submission.

The approved resume is a separate application document: a concise summary for recruiters, normally limited
to two pages. Preserve the original. Resume extraction is an optional onboarding convenience, not a
prerequisite for matching or structured application preparation. Extraction proposes information for review
and must never overwrite confirmed facts. Resume tailoring is optional and requires approval.

Matching continues to use the complete available confirmed facts, not the contents or length of the resume.
Structured application fields must use confirmed facts and approved answers; never invent a qualification or
answer. Attach the approved resume separately. Do not assume an employer's ATS will use structured fields
instead of parsing that attachment.

### Facts are replaced, never edited
A correction creates a new confirmed fact and retires the old one, with a log entry that names the origin and the changed
fields. Packages store fingerprints of the facts they used, so they are outdated at once. The retired version stays, which
also keeps the same mistake from coming back with the next resume. Text the resume reader could not fill in can never be
confirmed.

### A new resume is a proposal
`resume_update.compare` pairs old and new entries by several signs, such as employer, title and start, so order and spelling do
not matter. Details the resume does not mention are kept. Without a choice nothing is changed or removed. Which file is sent is
a separate decision, stored as an entry in the log.

### Everything in a resume is protected, with two exceptions
A program can find "$4M", but not that "turned around a failing division" is an achievement. So `tailoring.py` does not look for
what to protect: only the summary and lists of skills can change, and even there sentences with figures, results, employers, titles
or qualifications stay word for word. Unchanged text is the only proof of unchanged meaning. If the sections are not clear, nothing
is suggested.

### The original file is the template
A tailored resume is not rebuilt. `docx_text.replace_text` replaces letters inside the candidate's own file and copies everything else
byte for byte. The check does not trust this: it compares both files, the structure without its text, and every paragraph.
*Trade-off:* text that is formatted in several ways, text boxes, fields and PDF files cannot be changed.

### Pages are counted on paper
A Word file does not know reliably how many pages it has. The PDF decides, and its text, fonts, sizes and positions are compared with
the original's PDF. Without a PDF there is no approval, and the original is used.

### Approval of a document is not approval of an application
A `JobDocument` is one frozen version for one job. Its approval ends when the resume, the posting, a fact it uses or the limits
change. `usable_document` is the only way to a document, for kits, for the browser and for the last check before sending, so nothing
unapproved can be included in any mode. The approval of the application, and its 24 hours, come on top.

### Rules write letters, the candidate gives them a voice
Without a language model CareerPilot can choose and quote, but not write well. Results are therefore quoted word for word, and
the candidate edits the text. `claims.py` refuses figures, results, skills and qualifications without a confirmed fact. It compares
figures with their units, but it cannot judge meaning. That stays with the candidate.

### Wishes that are not scored
Preferred employers and industries are shown next to the score. How much they should count has not been measured, and an
unmeasured weight would make every score harder to explain.

### Inputs belong to one candidate
Streamlit keeps what was typed or uploaded as long as an input looks the same, even if another candidate is selected. So every
form, and every input outside a form, has the candidate's ID in its key. A test compares all inputs of two candidates on every
page.

### Unknown is a result
The engine reports requirements as met, transferable, missing or **uncertain**. Uncertain items
lower *confidence*, which is separate from *score*: 75 at 40% confidence means something different
from 75 at 90%. Automatic applications need both. Uncertain requirements are what AI will
interpret in Phase D.

### Leadership comes from duties, not titles
`classify_role` looks for evidence such as direct reports, managing staff and budgets, and quotes
it. A "Vice President" posting without any is *unclear*, not leadership.

### Never applying twice
Application history is its own table, separate from application status and from jobs. Withdrawing,
being rejected, or deleting old postings does not touch it. Each entry keeps its own copy of the
position's details. Entries can be voided, with a reason, but not edited or deleted.

| Evidence | Result |
|---|---|
| Same requisition ID, posting ID or job link | Same position: always blocked, cannot be overridden |
| Same employer and title, not proven either way | Possible duplicate: the candidate decides |
| Same employer and title, but another ID in the same hiring system **and** another place | New position |
| No ID or specific link at all | Not automated, because a duplicate could not be detected |

- **Requisitions matter more than postings.** One opening is often advertised several times. In a
  sample of 202 Affirm postings there were 135 openings. Greenhouse's internal job ID links them.
  Employer requisition numbers are also used, except placeholders such as "See Opening ID".
- **The database enforces it.** Sending first claims the position's identifiers in a table with a
  unique constraint. If two processes race, one claim fails and nothing is sent.
- *Trade-off:* the same requisition advertised in two countries counts as one position. Some
  legitimate second applications must therefore be sent by hand.

### Approve exactly what is sent
An `ApplicationPackage` holds the documents (with fingerprints), answers (with supporting facts) and
form details. It is frozen when prepared, before approval, so nothing can differ between what was
judged and what is sent. Approval also stores the rules in force. A change means a new version and a
new approval.

### Save the intention before pressing submit

```text
authorized ──► applying ──► submitting ──► submitted
                  │              │
        failed / exception   submission_unknown
```

`begin_submission` locks the database, repeats every check on current data, claims the position, and
saves `submitting`. Only then may the button be pressed. A crash before that is safe to retry; a
crash after it is uncertain. After the button is pressed, only a confirmation counts as submitted
and only an explicit rejection by the site counts as not submitted.

| Ending | State | Retry |
|---|---|---|
| Crash, timeout or site down before submitting | `failed` | Up to 3 attempts, 15 minutes apart |
| Unsupported form, rejected upload or rejected form | `failed` | Needs the candidate |
| Login or new question; or a rule refuses | `exception` | Needs the candidate |
| Visible human verification | `needs_verification` | Continues with `--attended` |
| Anything unclear after submitting | `submission_unknown` | Never |

### Send exactly once, even if the browser disagrees
Browsers resend a form by themselves when a connection drops without an answer. In testing, one click
delivered two applications this way. The runner therefore takes over the final request, sends it
once with retries disabled, and refuses repetitions and "send it again elsewhere" redirects.
*Trade-off:* the final request comes from Playwright rather than the browser's own network code. A
real platform that depends on the difference would need its own solution.

### Read forms generically, answer them strictly
`forms.py` uses labels and standard HTML controls, so the same code can describe real forms in
Phase C. Answers need an exact match: the candidate's saved answer to the same question, a contact
detail, or the years for a single named skill. Anything else required goes to the candidate, by
name. Boxes ticked in advance by the site are cleared unless approved, and other values filled in by
the site need a confirmed answer. AI can later propose answers at this one point; the facts, package
and policy checks stay the same.

After filling, the browser's actual values, including a fingerprint of each uploaded file, are
compared with the approved package. The form must also be identical to the one that was approved.

### Measure with the same code that applies
`assessment.py` runs the real planner on real questions, so "answerable" means exactly what the
runner would answer. Greenhouse questions are translated into the same `FormReport` that the browser
produces; another platform needs only its own translation. Topics are recognized by patterns in
`defaults/questions.yaml`. They are used for reporting only and never produce an answer.

Each question gets two judgements: whether it can be completed now, and whether the answer is known
if the field type were supported. They need different work, so they are counted separately.

### Some saved answers are only true in some countries
"Are you authorized to work in the country where this role is located?" has the same wording for a
job in Texas and one in Brazil. Such an answer is only used if it lists the countries where it holds
and the job's location is recognized as being in one of them.

### Answer topics, but only in wordings that are certain
One fact, such as "may work in the United States, needs no sponsorship", answers dozens of wordings.
`questions.yaml` has two patterns per topic: a broad one to recognize it, and a narrow one (`asks`)
for wordings whose meaning is certain. Only the narrow one leads to an answer. Rules check the job's
country, and an option is only chosen if it says nothing more than the fact: "Yes" but not "Yes, and
I am a citizen". Survey questions can be declined with one answer, never filled in by one.

### Handed over is not submitted
When the candidate takes over an application, it becomes `handed_over` and the agent cannot touch it.
It still blocks other postings of the position and counts towards the employer's limit.

| The candidate says | State | History |
|---|---|---|
| "I submitted it", with the date | `submitted` | Confirmed entry |
| "I am not sure it went through" | `submission_unknown` | Uncertain entry; blocks applying again |
| "I did not submit it" | `shortlisted` | None; the agent needs a new authorization |
| "I no longer want this" | `withdrawn` | None |

Nothing else ends it: not opening the link, exporting a kit, or time. After three days the candidate is
reminded. An application that is being sent cannot be taken over; if both happen at once, one fails.

### Three levels of knowing a form

| Level | Recorded on | Allows |
|---|---|---|
| Published: known questions only | Package | A kit |
| Inspected: these answers were tried in the real form | Package | Asking for authorization |
| Validated: the live form matches the package now | Attempt, for two minutes | Sending, in that attempt |

Packages from before this was recorded count as published. If the candidate makes a kit after an
approval, the next run inspects the form again before it does anything else.

### Kits are a view of a package
A kit adds no second store: it shows a frozen package, plus duplicates, limits and what is missing. It
is out of date as soon as a fact, question, document or link changes, and then cannot be exported.
Declarations are listed for the candidate to decide, never marked as accepted.

The review-only candidate-information snapshot shows supporting fact IDs inside CareerPilot; exported
application content omits those IDs. A generic kit warns that it may be incomplete and does not establish
that an employer's application is complete. Published questions, previously inspected questions, and
uninspected questions are labeled separately. Preparing or exporting a kit remains a manual handoff and
does not submit an application or change its status.

### Two switches: the installation's mode and the candidate's mode
The installation is `offline`, `testing` or `production`; each candidate is assisted, supervised or
autonomous. The first belongs to whoever runs CareerPilot, the second to the candidate, and an
application is sent only if both allow it. A candidate can never lift a restriction of the installation.

`modes.py` applies the first one when the package is loaded, below every library: a Python audit hook
refuses connections and name lookups. Offline allows only simulated employers, production only real
ones, so the two can never be mixed. Metrics keep them apart as well.

### Supervised approval is tied to what was seen
In supervised mode everything is prepared as in autonomous mode, then waits. The approval stores a
fingerprint of the package, destination, job, candidate rules, platform rule and execution mode. It is
compared again in the last step before sending, so any change ends the approval. It also ends after 24
hours and after one submission. It is an extra condition and never replaces another.

*Trade-off:* a site that stores each page before showing the next would receive data before the
approval, so such forms cannot be supervised. They need a kit or autonomous mode.

### Stopping must work when other things do not
The emergency stop is a file, not a database entry, so it works while the database is busy and can be
made by hand. If it cannot be checked, it counts as on. A pause belongs to one candidate. CareerPilot
sets it after one uncertain outcome or three failures in a row; only the candidate lifts it. Both are
read again in the last step before sending. A request that has already left cannot be called back.

### A day's work is a list of repeatable steps
`daily.py` recovers, searches, evaluates, submits, prepares kits and summarizes. Progress is what the
database holds, so there is nothing to resume: start it again. A failing step does not stop the others.
An operating-system lock allows one run per candidate and disappears if the program dies.

SQLite lets one program write at a time. Changes are therefore saved before anything slow, such as a page
in the browser or an AI reply; otherwise one candidate's run would make another's fail.

*Alternative considered:* a scheduler inside CareerPilot. The operating system already has one, and
using it would change system settings, which is the user's decision.

### Messages suggest, the candidate decides
Anyone can send an email that says "you were rejected". Fixed rules suggest a meaning and quote the
sentence; if several fit, the message is "unclear". It is linked to an application only if exactly one
fits. Nothing changes until the candidate accepts it. Follow-ups are drafts.

### Rehearse before approval
Forms reveal questions as they are filled in, on later pages or because of an earlier answer.
`prepare` therefore fills in the whole form in a browser that cannot send anything or leave the page.
What is approved is the complete form, including the exact entry chosen in a search box.

Some sites store each page before showing the next, so reading the whole form means sending part of
it. That needs three things: the site's draft addresses are known, the candidate set
`allow_saving_drafts`, and every other rule already allows the application. Otherwise the form counts as
not fully read. Submitting is blocked in the browser until the final check has passed.

### Pause for people, then check again
If a site asks for human verification, everything else is completed first. The application is then
put aside as `needs_verification`. `careerpilot run --attended` opens a visible browser, waits for a
person to pass the check, applies every rule again and continues by itself. Invisible checks give a
person nothing to do, so those applications are left to the candidate. No check is worked around.

### AI points, code decides
AI is used where rules end: matching a new wording to a confirmed fact, drafting a text about
experience, and judging unclear job requirements. A reply may only name a fact it was shown and an
option the form offers; anything else is discarded.

- Matches and drafts wait on the Answers page. Once approved they are saved answers, so the same
  question needs no AI again. The candidate can allow matches to be used directly, except for
  sensitive topics such as work rights.
- AI judgements affect a job's score, but do not count as confirmed for authorization unless the
  candidate allows it.
- Consent, declarations and personal characteristics are never given to AI. If an employer forbids
  AI in applications, it is not used for that employer.
- Contact details, postal address and salary are never sent. Services outside this computer need the
  candidate's explicit consent.
- Replies are stored with a fingerprint of everything they were based on.

*Alternative considered:* letting AI fill in forms directly. It would handle more forms, but nobody
could show afterwards why a statement was made.

### Measure readiness with the real rules
Each reason the rules engine gives has a category, and the metrics count those. So they cannot be
more optimistic than the agent.

| Metric | Definition |
|---|---|
| **AARR** | Eligible applications ready for autonomous submission / eligible applications |
| Assisted readiness | Eligible applications the candidate could submit now with a complete kit / eligible |
| Ready to prepare | Eligible applications whose form is known, answerable and supported / eligible |
| Question answerability | Required questions with a confirmed answer / required questions in known forms |
| Form automation coverage | Required fields the browser can fill in / required fields in pages it has read |
| Human intervention | Applications with something only the candidate can solve / applications with a known form |
| Blocked: information, technology, platform | Eligible applications with each kind of obstacle / eligible. One can have several |
| With an authorized route | Eligible applications with a clearly permitted way to send them / eligible |
| Confirmed autonomous submissions | Confirmed / attempted without a person, on real platforms only |
| Confirmed supervised submissions | The same, for applications the candidate approved one by one |
| Success on simulated employers | Confirmed / attempted without a person, on the local test website only |

- **Assisted readiness** needs known questions, every required answer, a link, confirmed contact details,
  and no duplicate or limit problem. What a website allows software to do, CAPTCHAs and controls the
  browser cannot handle do not count against it. They do count against AARR.
- **Eligible** means evaluated, fits the preferences, no mandatory requirement known to be missing,
  at least the candidate's minimum score, and not already applied to. Changing the minimum score
  changes what is counted, so compare measurements made with the same settings.
- Ready needs all of: every mandatory requirement met, confirmed answers, valid documents, permission
  from the candidate, no duplicate, a supported form, no human verification, and a website known to
  permit it. A requirement the candidate merely accepts as unclear does not count as met.
- Nothing to measure is shown as "n/a", not 0%.
- Results are recalculated when facts, rules, the job, the form or the history change.

### Website permission is recorded, not assumed
`defaults/sites.yaml` records, for each platform, whether software may find jobs, read forms, fill
them in, submit them, or use an API. Each entry has a status, a reason, sources and a review date.
The findings are in [Platforms](PLATFORMS.md).

- Only `authorized` allows acting alone. Unlisted platforms are `unknown`, which does not.
- A candidate can forbid a platform but cannot permit one.
- An employer's own rule can make its platform's rule stricter, never looser.
- Permissions expire at their review date, because terms change. Prohibitions do not.
- Each route (web form, official interface, email) needs its own permission. Email is permitted only if
  the posting asks for it and the candidate has confirmed that sentence, for that position only.
  CareerPilot writes a draft; the candidate sends it.

### Employers' application limits come from the posting
Some employers accept only a few applications per person in a period, and say so in every posting.
`history.py` reads that sentence and counts applications from anywhere, at approval and again just
before sending. If a limit is announced but cannot be read, one application a year is assumed.

### Contact details are facts, and facts have fingerprints
Contact details need confirmation like any other claim, so changing an email address after approval
stops the application. Packages store a fingerprint for each fact because SQLite can give a new row
the ID of a deleted one; an ID alone could silently point at a different fact.

### The browser runs from the command line
The dashboard shows results but does not drive the browser. A long browser session inside a web page
request would be cut off by a refresh. This also suits scheduled runs later.

*Alternative considered:* a workflow engine such as Temporal. It would add a server to run, and it
cannot know whether an employer's website received a form, which is the difficult part.

### Backups pause automation
A backup is a consistent copy of the database with the documents and a fingerprint for each file. It is refused if anything
does not match. For one person, the others are deleted from the copy and the file is rewritten, so that nothing of them stays
readable. Documents are found by name in the candidate's folder, so data can move to another computer.

A restored copy does not know what was sent afterwards, which could lead to a second application. So everybody's automation is
paused until the history has been checked.

*Alternative considered:* merging a backup into existing data. Deciding which of two histories is right cannot be automated
safely.

### Jobs belong to candidates
Two candidates who find the same posting get separate rows. This uses slightly more space, but one
person's search can never reveal another's. Composite foreign keys enforce it in the database.

### Technology
| Choice | Reason |
|---|---|
| SQLite through SQLAlchemy | No server to run; the same models can target PostgreSQL |
| Pydantic | One validation layer for profiles, rules and, later, AI output |
| Streamlit | Fast to build in Python. Suits local use; replace it if this becomes a multi-user website |
| YAML profiles | Readable, editable and easy to compare |

## Extending it

- **Job source:** implement `fetch()` in `sources/feeds.py`, yield `JobPosting` objects, and add it
  to `configured_sources`. Always use `make_client()`, which applies the access rules.
- **Scoring:** change `defaults/scoring.yaml`, or override it per candidate.
- **AI provider:** a class with `complete(instructions, data, reply)` in `ai_providers.py`. Prompts are
  in `prompts/`; changing one makes stored replies expire.
- **Question topic:** an entry in `questions.yaml`, and a rule in `answers.py` if it uses a fact.
- **Application platform:** add a `Site` to `SITES` in `automation/runner.py`: its name, the hosts the
  browser may contact, how it shows acceptance and refusal, and if needed its upload hosts and the
  addresses that store a page without submitting. Only the local test website is listed now.
- **Database change:** edit `db.py`, then run `alembic revision --autogenerate -m "what changed"` and
  review the generated file. A test fails if the models and migrations differ.

## Moving to PostgreSQL

Set `CAREERPILOT_DATABASE_URL` and install a driver. The models avoid SQLite-specific features, but
PostgreSQL has not been tested. Run the whole test suite against it first, especially the race tests.
