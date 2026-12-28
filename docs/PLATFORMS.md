# Platform permissions (Phase E1)

What each application platform allows software to do for a candidate, reviewed on **2026-12-26**.
The working copy is [sites.yaml](../src/careerpilot/defaults/sites.yaml), which CareerPilot enforces.
`careerpilot platforms` prints the matrix, and `careerpilot platforms greenhouse` prints the evidence.

This is a careful reading of public documents, not legal advice. The decision to rely on it is yours.

## Conclusion

**None of the platforms reviewed clearly authorizes a candidate's own software to submit applications.**

- Every official interface found for sending applications needs a key or token from the *employer*, or
  a partnership with the platform.
- For the web forms, no permission was found on any platform. Workday, SmartRecruiters and LinkedIn are
  closed to it in practice or by their rules.
- Finding jobs is clearly allowed on Greenhouse and Lever. Reading application questions is clearly
  allowed on Greenhouse.

So AARR for real postings stays at 0% for now. The reason is permission, not technology.

## Matrix

| Platform | Overall | Discover | Inspect form | Fill in form | Submit form | API |
| --- | --- | --- | --- | --- | --- | --- |
| Greenhouse | Conditional | Authorized | Authorized | Unknown | Unknown | Conditional |
| Lever | Conditional | Authorized | Unknown | Unknown | Unknown | Conditional |
| Ashby | Unknown | Unknown | Unknown | Unknown | Unknown | Unknown |
| Workday | Manual only | Unknown | Manual only | Manual only | Manual only | Unknown |
| SmartRecruiters | Conditional | Conditional | Conditional | Manual only | Manual only | Conditional |
| Recruitee | Conditional | Conditional | Conditional | Unknown | Unknown | Conditional |
| LinkedIn | Manual only | Manual only | Manual only | Manual only | Manual only | Unknown |
| Indeed | Manual only | Manual only | Manual only | Manual only | Manual only | Unknown |
| Glassdoor | Manual only | Manual only | Manual only | Manual only | Manual only | Unknown |

**Overall** is the best documented way to apply without a person. "Conditional" always means an API
that needs the employer's or a partner's credentials, which a candidate does not have. Indeed and
Glassdoor were not reviewed; they are closed as a precaution. Anything not listed is unknown.

Only "Authorized" lets CareerPilot act alone. A candidate cannot change that.

## Evidence

Links and the publishers' own dates are in `sites.yaml`.

### Greenhouse
- **Discover and inspect:** the Job Board API documentation says only the submission endpoint needs a
  key. Jobs and their questions can be read without one.
- **API:** submitting needs the employer's key, which the documentation calls a secret. The Candidate
  Ingestion API is for sourcing partners who share a customer with Greenhouse. Greenhouse's MCP
  server is for employers' own tools.
- **Web form:** the published terms bind employers, not applicants. The privacy policy covers data. No
  rule on automated applications was found either way.
- **Checks:** 13 of 15 forms load invisible reCAPTCHA. Employers can turn on a fraud report for each
  application, which uses signals such as IP address and browser.
- **For candidates:** a free MyGreenhouse account autofills applications at participating employers
  ("Quick Apply"). This is an official feature that the candidate operates.

### Lever
- **Discover:** the documentation says published postings "may be scraped by third parties".
- **Inspect:** the API does not publish custom questions, so they are only visible on the form.
- **API:** applying needs a key that only the employer's Super Admin can create.
- **Checks:** 4 of 4 forms load hCaptcha.
- **AI:** `robots.txt` forbids using page content to train AI. CareerPilot does not train models.

### Ashby
Its documentation, terms and `robots.txt` all refused the connection from this computer and from the
web-reading tool. That was not worked around. Someone needs to open them in a normal browser.

### Workday
- **Sign-in:** the one form checked (Capital One) starts with creating an account, then six more steps.
  Accounts belong to one employer.
- **Terms:** Workday's terms for its own sites forbid robots that extract data and applications that
  interact with its sites without written consent. They do not say whether employers' career sites
  are included.
- **For candidates:** the form offers "Autofill with Resume" and "Use My Last Application".

### SmartRecruiters
- **API:** it returns the questions, accepts applications and reports their status, which is everything
  CareerPilot would need. It is offered to customers and partners, with credentials.
- **Web form:** job pages opened, but both application forms refused an automated browser with HTTP
  403 and a DataDome check.
- **Candidate terms:** they forbid "duplicative or unsolicited messages" and collecting other users'
  data by automatic means. They do not mention applying with software.

### Recruitee
Added because its Careers Site API creates applications "from candidate perspective". It is documented
for employers' own websites, and calls without the employer's token will be refused from 2027-02-10.
It is not a way in.

### Employers' own rules

| Employer | Rule | Effect |
|---|---|---|
| Robinhood | At most 3 applications in any 90 days | Enforced |
| Coinbase | At most 3 applications in 6 months | Enforced |
| Figma | At most 5 applications in any 30 days, and none to the same role within 90 days of a rejection | Enforced |
| Airbnb | Terms forbid bots on its websites, and its postings lead to its own site | Manual only |
| Airbnb | No AI tools during the interview process, unless allowed | A declaration only the candidate can make |
| SoFi, Stripe | The terms found cover their products, not their career pages | None |

Three of 23 employers read on Greenhouse state an application limit in their postings. CareerPilot now
reads that text and counts applications made anywhere. On 5,053 live postings it
read the limit on all 583 that state one, and reported none elsewhere. Greenhouse also lets employers set limits they
do not publish, which cannot be known in advance.

## Where automation is allowed today

| Opportunity | Allowed because | Size |
|---|---|---|
| Finding and scoring jobs on Greenhouse and Lever | Documented public APIs | 4,236 postings at 13 employers |
| Preparing complete answers for Greenhouse | The questions are published | 2,624 postings at 8 employers |
| Applying by email where a posting asks for it | The employer's own invitation | Small, see below |
| Using an API key from an employer or a partnership | The platform's API terms | None available now |

**Applying by email.** None of the 4,236 postings invites it. "Ask HN: Who is hiring?" is a monthly list
where employers often give an address: 92 of 225 posts in December 2026, of which 8 mention data or
analytics work, and 10 in November. Its rules ask readers to email only if "personally interested", so
the candidate should confirm each one.

## Which platform next

| Option | Relevant jobs | Permission | Interface | Effort | Cost |
|---|---|---|---|---|---|
| **Greenhouse, candidate submits** | High | Clear for everything CareerPilot does | Published questions | Low | Free |
| Email where invited | Low | Clear for each posting | Simple | Low to medium | Free |
| Lever, candidate submits | Medium | Clear for finding jobs | Custom questions unknown | Low | Free |
| Greenhouse, browser submits | High | Not confirmed | Good, but reCAPTCHA | Medium | Free |
| SmartRecruiters partner | High | Clear once accepted | Complete API | High | Needs a business relationship |
| Workday | High | Manual only | Account and 7 steps each | High | Free |

**Recommended for E2: Greenhouse, with the candidate submitting.**

1. CareerPilot prepares an application kit: every published question with its confirmed answer, ready to
   copy in the form's order, the right documents, and the link. The candidate sends it, with
   MyGreenhouse autofill if they like, and confirms with one click, which updates the history.
2. In parallel, the candidate asks Greenhouse and Lever for written permission. A yes becomes a change
   to `sites.yaml` with its source, and the browser workflow from Phases B to D can then be used.
3. Applying by email can follow as the first route where CareerPilot itself sends something real.

### Message to send to Greenhouse and Lever

> I am a job seeker building a personal tool that helps me complete my own applications. It uses only
> true information that I have approved, applies once per position, respects employers' application
> limits, and never bypasses CAPTCHA. May it (1) fill in and (2) submit your hosted application forms
> on my behalf? If there is an approved way for candidates to do this, please tell me about it. If
> only individual employers can decide, please say so.

## What changed in the design

- `sites.yaml` records five capabilities per platform instead of one, with sources and dates.
- Permissions expire six months after review, or earlier if a change is announced. Prohibitions do not.
- An employer's rule can make a platform's rule stricter, never looser.
- Employers' application limits are checked at approval and again just before sending.
- `careerpilot run` starts with the best match, so a limit is not used up on weaker ones.

The authorization check now knows which route is used, so each has its own permission.

## How it was reviewed

Public pages were read without signing in, solving a CAPTCHA, or sending any form. Pages were opened
no more than a few times. Checks of real forms are small samples and can differ between employers. Lever's help
centre needs a sign-in, and Coinbase's website is blocked on this network, so neither was read.
