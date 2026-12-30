# Security and privacy

## Where personal data lives

| Data | Location |
|---|---|
| Database, resumes, exports, drafts | `%LOCALAPPDATA%\CareerPilot\<env>` |
| API keys | Windows Credential Manager |
| Source code and the fictional example | This repository |

`.gitignore` blocks common personal file types (resumes, spreadsheets, databases, saved emails and
`*.profile.yaml`) as a second line of defense. Check `git status` before committing.

### If you use an employer's computer

An employer may be able to see files, network traffic and Credential Manager on a managed device,
and content synced to its OneDrive. CareerPilot cannot prevent that. For a confidential job search,
use a personal device and account.

## Safeguards in place

- **Offline by default:** the whole program refuses every connection and name lookup that would leave
  this computer, before anything is sent. Python itself enforces it, so libraries are covered too, and
  it cannot be lifted while the program runs. The browser is limited separately, to listed hosts.
- **Emergency stop and automatic pause:** checked again immediately before sending. See
  [Configuration](CONFIGURATION.md#stopping).
- **Supervised approval** covers one exact application, for at most 24 hours. It is recorded in the audit
  log and ends if anything it was given for changes.
- **Simulated and real employers never mix:** offline can only send to simulated ones, production only
  to real ones.
- **Recruiter messages are untrusted:** links and images in them are never opened, and they change
  nothing until the candidate accepts them. No mailbox is read.
- **Isolation:** all access goes through a workspace limited to one candidate, and the database
  rejects links between candidates.
- **On the screen as well:** text or files entered for one candidate never stay on the page for another. Until 2026-12-27
  they did, so a file could have been saved for the wrong person. A test now covers every page.
- **Facts from a resume are only proposals.** Nothing confirmed is replaced without a choice, and placeholders cannot be
  confirmed.
- **Backups** are checked when they are made and before they are restored. They never overwrite people silently, and pause
  automation afterwards. A backup of one person holds nothing of the others.
- **Site rules:** the HTTP client refuses LinkedIn, Indeed and Glassdoor before sending anything,
  including after redirects. It also refuses private network addresses. `robots.txt` is followed for
  employer pages.
- **Tracking removed:** alert-email links can contain personal tokens, so tracking parameters are
  dropped before saving.
- **Default-deny authorization:** see [Architecture](ARCHITECTURE.md).
- **No repeat applications:** history is kept separately, checked again immediately before
  submitting, and enforced by the database. See [Architecture](ARCHITECTURE.md).
- **Read-only assessment:** `careerpilot assess` only reads questions that Greenhouse publishes for
  job seekers, at a limited pace. No candidate information is sent.
- **Human verification is respected:** a visible check waits for a person, and an invisible one is left
  to the candidate. Neither is worked around.
- **Website permission:** platforms count as not permitted until their rules have been reviewed, and
  again when the review is out of date. See [Platforms](PLATFORMS.md).
- **Employers' limits:** limits stated in a posting are respected, counting applications made
  anywhere.
- **AI sees little and decides nothing:** it is off by default, never gets contact details, address or
  salary, and its replies are checked against confirmed facts. Text from employers is treated as
  data, and a reply that follows instructions hidden in it still cannot get past these checks.
- **Restricted browser:** it can only contact the hosts listed for a platform, currently the local
  test website. The browser program itself cannot look up any other host, which covers its background
  traffic too. Each application uses a fresh session with no saved logins.
- **Nothing is submitted early:** the browser blocks submitting a form until the final check has passed.
  Storing single pages on a site needs the candidate's permission.
- **Sent once:** the final request is made without automatic retries, which browsers would add.
- **Audit log:** decisions, status changes, imports and searches are recorded. The application
  refuses to edit entries.
- **Untrusted text:** text from employers and recruiters is escaped in the dashboard, web addresses in it
  are not clickable, and formulas are neutralized in Excel exports.
- **Local dashboard:** it listens only on `127.0.0.1`.
- **Error messages** leave out request URLs, which can contain keys.

## Application kits

A kit contains contact details, answers and documents. The .zip file is **not encrypted**.

- It is saved only in the candidate's data folder, never inside a Git repository.
- Every export lists what it contains and must be confirmed.
- Optional sensitive answers, such as pay or work rights, are left out unless included. Required
  sensitive answers can be left out as well.
- Demographic disclosures are always left out unless separately and explicitly included. They are
  not inferred, exported in the general profile file, or sent to job matching/scoring.
- Automatic form plans block demographic answers and declarations, including in older packages.
  There is currently no authorization mechanism for automatic demographic disclosure.
- A confirmed kit export records a package-bound manual-use selection. It does not authorize submission.
- The audit log records sensitive question labels and inclusion choices, never answer values.
- CareerPilot cannot upload or email a kit. Deleting the candidate deletes their kits, but not copies
  made elsewhere.

## Documents for one job, and Word

- Only the candidate's own resume, or a version they approved for that job, can enter an application. This is checked when the
  application is prepared, when it is authorized, and again immediately before sending.
- Additional documents are never sent. Only statements the candidate confirmed are used.
- PDFs are made by Word from a temporary copy in CareerPilot's data folder, which is deleted afterwards. The PDF itself is kept with the
  candidate's documents and erased with them.
- Files with macros, embedded objects or links that load something are refused before Word opens them. A link to a template is
  removed from the copy.
- No setting of Word or Windows is changed, and no question of Word is answered.
- **Word is outside offline mode.** It is a separate program, may contact Microsoft as in normal use, and CareerPilot can neither see nor
  prevent that. It is started only when the candidate clicks.

## Records of what was sent

Each attempt keeps a picture of the completed form next to the candidate's documents, so you can see
exactly what was submitted. It contains personal details and is erased with the candidate.

## Resolved: name lookup by the test website (2026-12-27)

| | |
|---|---|
| **What happened** | Starting the local test website could ask the network for the name of `127.0.0.2`, an address of this computer. Windows may pass such a question to the configured DNS server. Whether it did was not observed. |
| **When** | During development of E2 step 10, before that code was committed. |
| **What it contained** | Only the address `127.0.0.2`. No candidate, project or employer data. |
| **Cause** | Python's `HTTPServer.server_bind` calls `socket.getfqdn`, which looks up the name of the address it listens on. Step 10 added a second pretend host on `127.0.0.2`. The first, on `127.0.0.1`, made the same call since Phase B. |
| **How it was found** | Each test took about 5 seconds longer to start. |
| **Correction** | `_LocalServer` in `testsite.py` skips the lookup. `conftest.py` refuses every reverse lookup, and every connection or lookup that would leave this computer. |

Evidence, from the E2 acceptance review:

- With the lookup replaced by a recorder, Python's standard server asks for `127.0.0.2`. CareerPilot's
  test website asks for nothing, and starts in about a thousandth of a second.
- All tests pass while reverse lookups are refused, so none depends on one or makes one from Python.
- During a complete test run, the test processes and their browsers were checked about every 3 seconds
  (137 times). All connections stayed on this computer, all 41 browsers seen had the host lock, and no
  related entry appeared in the Windows DNS cache. Something shorter than the interval could be missed.

To check the past, IT can search the DNS logs of 2026-12-27 for `2.0.0.127.in-addr.arpa`.

## Unresolved: two observations of the network check (2026-12-27)

During the Phase G campaigns, a separate script listed the connections of the test processes about every four seconds.
Two of its readings are not fully explained.

| | Outside address | Open UDP socket |
|---|---|---|
| **Seen** | `23.103.226.139`, port 443, in 2 of 479 samples. One of 416 browsers was listed without the host lock | Port 51039 on all addresses, in 1 of 507 samples |
| **When** | First campaign, 22:12 to 22:49 (UTC-5) | Second campaign, 22:50 to 23:27 (UTC-5) |
| **Probable cause** | The script counted another program, such as an open Edge window. It trusted parent process numbers, which Windows reuses | Unknown. A UDP listing shows no destination, and the program was not recorded |
| **For it** | CareerPilot starts browsers in one place, always with the lock. The partly recorded process number fits an Edge started three hours earlier. In the third campaign, the corrected script saw an unrelated Edge claim a reused number | |
| **Not proven** | The full process number was lost, and the owner of the address was not looked up | Whether anything was sent |

The corrected script saw no outside connection in the second and third campaigns (507 and 577 samples), and no UDP socket in
the third. In all three, the test itself found that Python connected only to this computer. Something shorter than the
interval could be missed.

**To settle it**, IT can search the firewall or proxy logs for that address and those times. If either appears again, record
the program, its command line and its start time.

## Known gaps

- **AI services keep their own copies.** If you allow one on the internet, its terms apply to the career
  facts and questions sent to it.

- **No encryption by the application.** Files rely on Windows account permissions and on BitLocker,
  if it is enabled.
- **Backups are not encrypted.** They are refused unless the user states that the data is fictional. There is no approved
  way to back up real data yet.
- **Claims are checked by words and figures, not by meaning.** A false statement that uses only confirmed words is not found. The
  candidate reads and approves every document.
- **Copies stay behind.** Backups, exports, the database copy made before an update, and data moved aside by a restore are
  not erased when a candidate is deleted.
- **No dashboard sign-in.** Anyone using your Windows session can see all candidates. Add sign-in
  before hosting it or sharing the computer.
- **The audit log is not tamper-proof.** Someone with direct database access can change it. Supervised
  approvals are stored there too.
- **Offline mode protects against mistakes, not against hostile code.** It covers Python and the browser
  that CareerPilot starts, not other programs. A firewall rule would be stronger, but is up to IT.
- **Saved messages** are stored unencrypted in the database and deleted with the candidate.
- **Host names are not resolved** before the private-address check, so a public name that points to a
  private address is not caught.

## Retention and deletion

```powershell
careerpilot purge your-slug --days 90    # postings not seen recently and never applied to
careerpilot export your-slug             # save the history first
careerpilot delete your-slug             # explains what will be lost; erases nothing
careerpilot delete your-slug --confirm your-slug
```

Deletion always needs the candidate's slug typed out, here and in the dashboard (page **My data**).
Nothing in CareerPilot deletes a candidate automatically.

`delete` does not remove exports, draft profiles, or files you saved elsewhere. It also erases that
candidate's audit log and application history, so CareerPilot would no longer recognize positions
that person has already applied to. `purge` keeps history.

## Rules for contributors

- Tests use fictional people only.
- Never bypass CAPTCHAs, sign-in protections or a site's terms.
- Get permission from anyone whose data you add as a candidate.
