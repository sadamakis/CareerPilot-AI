# Testing

```powershell
pytest                 # everything except the campaign and Word; about 25 minutes
pytest tests/test_workflow.py              # one file
pytest -m acceptance -s                    # the full campaign; about 40 minutes
pytest -m word -s                          # starts Word for fictional documents; about 5 minutes
ruff check .
ruff format .
```

| File | Covers |
|---|---|
| `tests/test_matching.py` | Requirements, leadership, pay, location and scoring |
| `tests/test_workflow.py` | Authorization rules, states, isolation, deletion and audit |
| `tests/test_history.py` | Recognizing duplicates, never reapplying, keeping and importing history |
| `tests/test_sites.py` | Platform and employer rules, and employers' application limits |
| `tests/test_modes.py` | Execution modes and the network lock, in a separate process |
| `tests/test_approvals.py` | Supervised mode: what ends an approval |
| `tests/test_safety.py` | Emergency stop, pauses and what counts as a failure |
| `tests/test_daily.py` | The daily run: repeated, interrupted, killed, and two at once |
| `tests/test_followup.py` | Recruiter messages and follow-ups |
| `tests/test_simulation.py` | Small campaigns against five pretend employers |
| `tests/test_campaign.py` | The full campaign, only with `-m acceptance` |
| `tests/test_handoff.py` | Taking over an application and saying how it ended |
| `tests/test_kit.py` | Kits: contents, staying current, sensitive answers, export |
| `tests/test_routes.py` | Permission for each way of applying, and email drafts |
| `tests/test_attempts.py` | Packages, final check, crashes, retries and simultaneous submissions |
| `tests/test_sources_and_io.py` | Sources, access rules, resumes, export and command line |
| `tests/test_answers.py` | Real wordings answered from facts, and when to stay silent |
| `tests/test_ai.py` | AI providers and checks, with scripted replies |
| `tests/test_readiness.py` | Readiness conditions, metrics and history |
| `tests/test_assessment.py` | Reading, classifying and reporting application questions |
| `tests/test_end_to_end.py` | Complete applications in a real browser, and every way they can fail |
| `tests/test_dashboard_preferences.py` | The form for wishes, limits and ways of applying |
| `tests/test_dashboard_isolation.py` | No input is shared by two candidates, on any page |
| `tests/test_facts.py` | Correcting facts, their origin, and misread resumes |
| `tests/test_resume_update.py` | Comparing a new resume without losing anything |
| `tests/test_add_job.py` | Entering one job in one form |
| `tests/test_onboarding.py` | The next step, for the right person |
| `tests/test_backup.py` | Backups: complete, private, checked, and safe to restore |
| `tests/test_install.py` | The two files to double-click, without downloads, and updating the data |
| `tests/test_supporting.py` | Additional documents and confirmed statements |
| `tests/test_tailoring.py` | Counting words, protection, suggestions and planted errors |
| `tests/test_rendering.py` | PDFs, pages and layout; with the real Word if marked `word` |
| `tests/test_versions.py` | Versions for one job: approval, what ends it, isolation |
| `tests/test_letters.py` | Letters: quoted results and refused claims |
| `tests/test_tailoring_acceptance.py` | 22 postings and 5 executives with the real Word, judged by separate code |
| `tests/test_versions.py` | G8.8 resume strategies, recommendation fingerprints and package selection |
| `tests/test_dashboard.py` | Every page and the main actions |

Tests use a temporary database, a fake HTTP transport and a website on this computer.
The end-to-end tests need Chrome or Edge. They must never contact a real site or
use a real person's details. `conftest.py` makes every connection or name lookup that would leave this
computer fail, and the browser is started so that it can only find this computer.

`AppTest` does not show everything: unsaved text lives in the browser. After changing a page, also try it there, with two
candidates.

Tests write to the project folder, to `%TEMP%\pytest-of-<you>`, and to a temporary browser profile.

## The test website

`automation/testsite.py` records what it receives, so tests compare what was *sent* with what was
approved. It can misbehave on request: `captcha`, `login`, `new_question`, `unavailable`, `slow`,
`upload_error`, `reject`, `no_confirmation`, `drop_connection`, `silent_check` and
`ambiguous_place`. The job number chooses the kind of form:

| Number | Form |
|---|---|
| 100 | One page |
| 200 | Several pages, custom controls, questions that appear later |
| 300 | Embedded in another page, files sent to a separate host, a dropdown built from a button |
| 400 | The server stores each page before showing the next |

## Tailoring and letters

`tests/executives.py` has five fictional executives. Their resumes use different layouts: plain, formatted by hand, tables, a text box,
and one without recognizable headings. Most tests use a simple PDF from `tests/pdfs.py` instead of Word. The tests marked `word` need
Word and are never part of the normal run.

`test_tailoring_acceptance.py` does not use CareerPilot's own checks to judge the result. It reads the XML and the PDF itself, so a
mistake in those checks would be noticed.

## The campaign

`automation/market.py` gives five pretend employers many jobs, some posted twice, one with a limit of ten
applications per person. The full campaign has an autonomous and a supervised candidate working at the
same time while forms misbehave, runs are interrupted, the emergency stop is pressed and second runs
compete.

Afterwards `verify` in `test_simulation.py` compares what the employers received with what CareerPilot
recorded, application by application. A separate test checks that `verify` notices duplicates, another
person's document and missing arrivals; otherwise passing would prove nothing.

If you check the results yourself:

- **Connections:** Windows reuses process numbers. Count a process as belonging to the campaign only if it started after
  its parent. Otherwise your own browser can be counted by mistake.
- **Approvals:** when an application is approved again, its content is saved as a new version, while the approval names the
  version the candidate read. Compare `content_hash`, not version numbers.

## Watching one application

Start from a clean demo candidate:

```powershell
$env:CAREERPILOT_ENV = "dev"
careerpilot delete demo-candidate --confirm demo-candidate
careerpilot demo --fault no_confirmation
careerpilot dashboard
Remove-Item Env:CAREERPILOT_ENV
```

The most important rule to keep testing: once the submit button has been pressed, only a clear
answer from the site may lead to anything other than `submission_unknown`.

## When an application question is misclassified

`tests/fixtures/greenhouse_form.json` is a fictional form with the shapes real ones have. For a wrong
topic, add the wording to `test_topics` in `test_assessment.py`, then correct
`defaults/questions.yaml`. The first matching topic wins, so order matters. If in doubt, prefer
"needs the candidate".

## When a posting is misread

Real postings are the best source of test cases.

1. Reproduce it with the shortest text that shows the problem.
2. Add that text to "Cases found by running against real postings" in `test_matching.py`.
3. Fix the pattern in `scoring.yaml` or `text.py`.
4. Run the whole suite, because patterns interact.

If a rule cannot be made reliable, prefer *uncertain* to a wrong *met*. A false *met* could lead to
an application that should not have been sent.

## Trying it against live sources

Use the `dev` environment, which keeps its own data:

```powershell
$env:CAREERPILOT_ENV = "dev"
careerpilot import examples\alex-example.profile.yaml --confirm-facts
# Add employers in the dashboard: Show expert pages > Profile text > discovery. Then:
careerpilot discover alex-example
careerpilot delete alex-example --confirm alex-example
Remove-Item Env:CAREERPILOT_ENV
```
