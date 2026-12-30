# Configuration

Candidates set almost everything in the dashboard; see [getting started](CANDIDATE_GETTING_STARTED.md). This page is the
reference for the profile text, for administrators and rare settings.

## Candidate profile

One YAML file per candidate, or the expert page **Profile text**.
[examples/alex-example.profile.yaml](../examples/alex-example.profile.yaml) shows every section.
Unknown keys are rejected, so typos are reported instead of ignored. Keep real profiles outside
the repository.

### Facts

| Section | Notes |
|---|---|
| `experience` | `start` and `end` as `YYYY-MM`; leave out `end` for a current job |
| `experience.people_managed` | Needed to count years of leadership; use `0` for none |
| `experience.domains` | Fields the job counts towards, for example `analytics`; used for "10 years in X" |
| `skills` | A name, or `{name, years, aliases}` |
| `education` | `level`: secondary, associate, bachelor, master or doctorate |
| `certifications`, `industries` | A name, or `{name, aliases}` |
| `residence` | `city`, `state`, `country`, and optionally `street` and `postal_code` |
| `work_authorization` | One entry per country: `country`, `authorized`, `needs_sponsorship` (now or later) |
| `employer_record` | `employers`, and `complete: true` if it lists everyone you ever worked for. Only a complete list can answer "have you worked here before?" with no |
| `availability` | `notice_period`, `earliest_start` |
| `salary_expectation` | `amount`, `currency`, `period`. What to tell employers; your minimum in `preferences` stays private |
| `accomplishments` | `text`, and `company` if it belongs to one. Quoted word for word in cover letters, never scored |
| `statements` | `text`, and `use`: `letter` or `summary`. Complete sentences you want to reuse |
| `answers` | See below |

The pages **My facts**, **My answers** and **Additional information** cover all of these without editing the file.

#### Saved answers

Give the exact `question`, or a `topic` to cover all its usual wordings:

```yaml
answers:
  - {topic: How you heard about the job, answer: Job board, alternatives: [Career page, Other]}
  - {topic: Demographic survey, answer: Decline to answer, alternatives: [I don't wish to answer]}
  - question: Why do you want to work here?
    answer: "..."
    employers: [Acme]
```

`alternatives` are used if a form only offers certain options. `countries` and `employers` limit
where an answer is used. Topics: How you heard about the job, Age, Pronouns, Preferred name, and
Demographic survey, which can only be declined.

### `preferences`

The page **My job search** covers these scoring preferences. Job ranking is selected separately on **Jobs**.
Leave out anything you have no preference about; it is then not scored.

| Key | Effect |
|---|---|
| `target_titles` | Compared by subject ("analytics"), not by level |
| `excluded_title_keywords`, `excluded_companies` | Reject the job |
| `minimum_level`, `maximum_level` | See `levels` in `scoring.yaml` |
| `requires_people_leadership` | Rejects individual-contributor roles |
| `compensation`, `contract_compensation` | `minimum`, `currency`, and `period` (year, month, day or hour) |
| `locations` | Places accepted for hybrid or on-site work |
| `remote_regions` | Where you can work remotely, including spellings such as `US` |
| `arrangements` | remote, hybrid, onsite |
| `employment_types` | permanent, contract, temporary, part_time, internship |
| `preferred_companies`, `preferred_industries` | Pointed out next to the score, never part of it. What you have *worked in* belongs under `industries` |

### `authorization`

Nothing is authorized by default. For now the only platform that can be automated is `testsite`, the
local test website.

| Key | Default | Meaning |
|---|---|---|
| `mode` | `off` | See below |
| `minimum_score` / `minimum_confidence` | 80 / 0.7 | Both must be reached |
| `allow_unknown_compensation` | false | Accept jobs that do not state pay |
| `allow_unconfirmed_requirements` | false | Accept uncertain or transferable mandatory requirements |
| `maximum_per_day` | 5 | Limit per calendar day, including jobs you mark as submitted yourself |
| `allowed_platforms` | none | For example `greenhouse`. LinkedIn, Indeed and Glassdoor are always refused |
| `allow_account_creation` | false | |
| `allow_saving_drafts` | false | Let sites store completed pages before the whole application is approved |
| `approved_declarations` | none | Exact text you agree to in advance, as shown on the form |
| `allow_ai_matched_answers` | false | Use AI matches without asking, except on sensitive topics |
| `allow_ai_interpreted_requirements` | false | Accept AI's judgement of mandatory requirements |
| `expires` | none | Date after which nothing is authorized |

| `mode` | Who submits |
|---|---|
| `off`, or `assisted` | You, with a kit |
| `dry_run` | Nobody; it reports what would be sent |
| `supervised` | CareerPilot, after you approve that exact application. Valid for 24 hours, and only until something changes |
| `auto`, or `autonomous` | CareerPilot, within all your rules |

Approve on the **Applications** page, or with `careerpilot approve your-slug`.

The platform itself must also allow it, according to
[sites.yaml](../src/careerpilot/defaults/sites.yaml). That list is part of CareerPilot, not of your
profile. See it with `careerpilot platforms`, and the reasons in [Platforms](PLATFORMS.md).

To update an entry, read the platform's current rules, then set the status, basis, source, `reviewed`
and `review_by`. Employers' application limits need no setting; they are read from the postings.

### `tailoring`

How far your resume may be adapted to one job. The page **My resume** covers it. Every version still needs your approval.

`resume_strategy: original` is the safe default for new and existing candidates. `resume_strategy: decide` enables
automatic job-by-job recommendations. The value is stored separately for each candidate.

| Key | Default | Meaning |
|---|---|---|
| `level` | 1 | 0: never. 1: minimal. 2: moderate. Level 3, extensive rewriting, would need a language model and does not exist |
| `maximum_change` | 10 | The most words that may differ, in percent of the original. A ceiling, not a target |
| `maximum_pages` | none | None means: not more pages than the original |

**How words are counted.** A word is what stands between spaces, without punctuation around it. Each inserted, deleted or replaced
word counts once. A moved word is deleted and inserted, so it counts twice. Capital letters matter, punctuation alone does not.
The result is divided by all words of your original, including headers, footers, tables and text boxes, and not rounded. It is
always compared with your original, never with an earlier version, and your own changes count too.

### `ai`

Off by default. CareerPilot is useful without it.

| Key | Meaning |
|---|---|
| `provider` | `none`, `ollama`, `openai_compatible` or `manual` (copy and paste, for `interpret` and `run`) |
| `model` | The model's name at that provider |
| `base_url` | Only for `openai_compatible`: the service's address |
| `allow_external` | Your consent to send career facts and questions to a service on the internet |
| `minimum_confidence` | For using matches without asking; default 0.85 |

```yaml
ai: {provider: ollama, model: your-model}     # runs on this computer; install Ollama first
```

For an online service, set `base_url` and `allow_external: true`, then run
`careerpilot secret ai_api_key`. Suggestions appear on the page **My answers**. `careerpilot interpret
your-slug` lets AI judge unclear requirements of your best jobs.

### `discovery`

The **Jobs > Broad-search country** setting (`discovery.broad_country`) is unset by default; explicitly choose
`us`, `gb`, `ca`, or `au`. It uses the candidate's target titles, or discovery `title_keywords` if there are no
target titles, as Adzuna searches, one page of up to 50 results per title; no individual employer configuration is
required. Coverage and scale are unverified. The search checks
preferences conservatively, saves uncertain opportunities for review, and assesses only newly saved,
potentially relevant jobs with complete descriptions, subject to the existing evaluation limit. It does not
reassess existing jobs. Adzuna returns snippets and these remain waiting for a full description. Only explicitly
stated, non-predicted compensation is used. The result reports source, retrieval, exclusions, preserved jobs,
invalid postings, failures, and evaluation counts. A failed partial fetch is reported without saving its partial results.

Adzuna discovery is currently **not authorized** by the reviewed site-policy registry; selecting a country
does not authorize access. Provider licensing, region coverage, permissions, and live behavior have not been
validated. Offline mode prevents all external discovery. No security or execution setting should be changed
to bypass these controls. If separately authorized and reviewed in the future, credentials use the existing
`adzuna_app_id` and `adzuna_app_key` secret store, not profile files or Git.

#### Adzuna operational acceptance readiness

The fictional offline implementation is not operational acceptance. Before any live test, obtain separate
IT/environment and provider-access approval, review and record the applicable discovery permission, and
confirm licensing, allowed usage, costs, and request limits. Use authorized credentials through the existing
secret store; never put them in candidate profiles or Git. Validate coverage for the intended roles and regions.
The broad workflow currently requests only the first page (up to 50 results per title); validate pagination,
limits, and whether that scope is sufficient before claiming broad coverage. Confirm whether complete
descriptions are available through an authorized source: current Adzuna results are treated as snippets and
remain unscored until a full description is provided. Live tests and real-data use require separate approval;
none have been performed as part of this offline implementation.

The optional candidate-specific **Jobs > Configure employers** form controls `employers` for the same button.
Entries are disabled by default; `identifier` is the board or site name, not a URL. Duplicate identifiers for
the same provider are rejected. For example, using fictional identifiers:

```yaml
discovery:
  employers:
    - {name: Example Analytics, provider: greenhouse, identifier: example-analytics, enabled: true}
    - {name: Example Technology, provider: lever, identifier: example-technology, enabled: false}
```

`lever-eu` selects Lever's European API. The following older settings apply to the existing search/daily workflow;
`title_keywords` does not filter the new explicit discovery button.

`automatic_evaluation` defaults to `true` for explicit discovery, and `evaluation_limit` defaults to `25` for both
discovery and **Evaluate remaining jobs**. The limit may be set from 1 to 25. These settings are candidate-specific and
can also be changed on **Jobs**; the remaining-jobs action works even when automatic evaluation is off.
The candidate's `preferences.job_ranking` is `opportunities` by default, or `professional_fit` or `adjusted_score`.
Changing ranking does not recalculate scores. Eligibility labels are conservative: the current assessment does not
reliably distinguish confirmed employer restrictions from candidate preferences.

| Key | Value |
|---|---|
| `title_keywords` | Keep only titles containing one of these; empty keeps everything |
| `greenhouse_boards` | The name in `boards.greenhouse.io/<name>` |
| `lever_sites`, `lever_eu_sites` | The name in `jobs.lever.co/<name>` or `jobs.eu.lever.co/<name>` |
| `adzuna_searches` | `{country, what, where, pages}`; needs a key |

The older Adzuna source configuration also requires credentials; its presence is not evidence that access is
authorized for the new broad-discovery workflow.

## Application documents

The resume chosen on the page **My resume** is sent unchanged; without a choice, the newest upload. For one job, a version you
approved is sent instead. If there is no resume, one can be written from your confirmed facts; it needs your approval as well.
A cover letter is only sent if you approved it for that job, in every mode. The short letter uses
[cover_letter.txt](../src/careerpilot/defaults/cover_letter.txt); a paragraph is left out if no
confirmed fact supports it.

## Past applications

CareerPilot blocks automatic applications to any position in your history. Add applications you made
elsewhere on the **History** page, or with `careerpilot applied <slug> file.csv`.

A `.csv` or `.xlsx` file needs `Employer` and `Title` columns, or a `Link` column. `Location`,
`Requisition ID`, `Date applied`, `Status` and `Notes` are optional. Common alternatives such as
`Company Name`, `Job Title`, `Job Url` and `Application Date` are also recognized. Links and
requisition IDs matter most, because they prove that two postings are the same position. Importing
the same file twice is safe, and rows that cannot be used are listed.

If you add something by mistake, void it on the History page. It stays visible but stops blocking.

## Assessing real application forms

```powershell
careerpilot assess your-slug --boards sofi affirm --limit 40
```

Prints a summary and saves an Excel workbook with every question found, how often it is asked and
whether your confirmed facts answer it. Without `--boards` it uses the Greenhouse boards in your
profile. The **Questions** sheet shows which saved answers would help most.

Some answers depend on where the job is. List the countries where they are true:

```yaml
answers:
  - question: Are you authorized to work in the country where this role is located?
    answer: "Yes"
    countries: [United States]
```

Without `countries`, CareerPilot does not use answers to questions like this. Topics are recognized
by [questions.yaml](../src/careerpilot/defaults/questions.yaml).

## Scoring

Defaults are in
[scoring.yaml](../src/careerpilot/defaults/scoring.yaml), and recognized skills are in
[taxonomy.yaml](../src/careerpilot/defaults/taxonomy.yaml). Override scoring per candidate:

```yaml
scoring:
  weights: {compensation: 15, industry: 0}
  recommendation: {strong: 85}
```

Mappings merge with the defaults; lists replace them. Run `careerpilot evaluate <slug>` after
editing the default files. Importing a profile re-scores automatically.

## Execution mode

The mode belongs to this installation, not to a candidate, and is fixed when a program starts.

| Mode | Outside contacts | Submitting |
|---|---|---|
| `offline` (default) | None: every connection and name lookup is refused | Simulated applications only |
| `testing` | Approved services may be read | Nothing |
| `production` | As the other rules allow | Real applications only, as the other rules allow |

Leaving `offline` needs two variables: `CAREERPILOT_MODE`, and `CAREERPILOT_MODE_AUTHORIZED_BY` naming
who authorized it. Anything missing or unclear means `offline`. **On an employer's computer, change the
mode only with IT's authorization.** A candidate's own rules can restrict the mode but never lift it.

Offline, searching for jobs and reading forms are unavailable, and links are saved without being read.
Opening a link yourself uses your own browser, which CareerPilot does not control.

## Stopping

| Command | Effect |
|---|---|
| `careerpilot stop` | Emergency stop: nothing more is sent, for any candidate. A file named `STOP` in the data folder does the same |
| `careerpilot pause your-slug` | The same for one candidate |
| `careerpilot resume your-slug`, `careerpilot resume` | Lifts the pause, or the emergency stop |

The dashboard has the same buttons in its side bar.

CareerPilot pauses a candidate by itself after one uncertain outcome or three failures in a row. Find out
what happened before resuming.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `CAREERPILOT_MODE`, `CAREERPILOT_MODE_AUTHORIZED_BY` | `offline` | See above |
| `CAREERPILOT_ENV` | `prod` | `dev` uses separate data and separate stored keys |
| `CAREERPILOT_DATA_DIR` | `%LOCALAPPDATA%\CareerPilot` | Parent folder for data |
| `CAREERPILOT_BROWSER` | Chrome, otherwise Edge | `chrome`, `msedge`, or `chromium` (needs `playwright install chromium`) |
| `CAREERPILOT_DATABASE_URL` | SQLite in the data folder | Any SQLAlchemy URL |
| `CAREERPILOT_ADZUNA_APP_ID`, `CAREERPILOT_ADZUNA_APP_KEY` | none | Override the stored keys |
