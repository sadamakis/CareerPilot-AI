# Administration guide

For the person who installs, configures and maintains CareerPilot. Candidates do not need it; they start with the
[installation guide](INSTALLATION_GUIDE.md).

Each procedure is marked:

- **Tested**: carried out on Windows 11 with Python 3.14, offline, with fictional data.
- **Not tested**: should work according to the code or the tool's documentation, but nobody has tried it here.

Design and reasons are in [Architecture](ARCHITECTURE.md), all settings in [Configuration](CONFIGURATION.md), and
privacy in [Security](SECURITY.md). This guide does not repeat them.

## In short

| | |
|---|---|
| What it is | One Python program with a local web page. No server, no service, no accounts |
| Program | The project folder, plus the environment in `%LOCALAPPDATA%\CareerPilot\venv` |
| Data | `%LOCALAPPDATA%\CareerPilot\prod`: one database file and the documents |
| Default | `offline`: every connection to another computer is refused |
| Sign-in | None. Access control is the Windows account |

## Requirements

- Windows 10 or 11. Only Windows 11 was tested.
- Python 3.12 or later, as `pyproject.toml` requires. Only 3.14 was tested, so install that. For a newly released version,
  some packages may not offer ready-made files yet; pip then tries to build them and usually fails.
- Microsoft Word, optional. CareerPilot uses it to make PDFs of adapted resumes and cover letters. Without it, candidates add the
  PDFs themselves.
- About 1 GB of free space. The environment with the development tools takes about 580 MB.
- Chrome or Edge, for simulated applications and tests. The dashboard works in any modern browser.
- Access to PyPI, or an internal copy of it, during installation only.

## Install

### For ordinary use (prepared, not validated)

The user double-clicks `Install CareerPilot.cmd` in the project folder. It finds Python 3.12 or later, creates the environment
in `%LOCALAPPDATA%\CareerPilot\venv`, runs `pip install --upgrade` on the folder, and checks that the program loads. Starting it
again updates. It needs no administrator, changes no Windows settings and no execution policy, and does not touch the data.

**Tested** without downloads: no Python, started inside a .zip file, creating the environment, and a failing download. A
copied package works without the project folder. A clean copy, made as described [below](#hand-it-to-a-user), runs with empty
data. **Not tested:** a successful installation on a clean computer. Do that
[before handing it out](#validate-the-installation-outstanding).

Windows SmartScreen may warn, because the file is not signed. A company may block it; then use the commands from the
[installation guide](INSTALLATION_GUIDE.md#the-other-way-to-install) or your own software distribution.

### For development (this is how the existing environment was made)

```powershell
& "$env:LOCALAPPDATA\CareerPilot\venv\Scripts\python.exe" -m pip install -e ".[dev]"
```

`[dev]` adds pytest and Ruff, which users do not need. `-e` runs the program from the project folder, so changes work at once
and the folder must stay where it is. Do not start `Install CareerPilot.cmd` there: it would replace this kind of installation.

Keep the environment outside OneDrive. The commands below leave the path of `careerpilot.exe` out; either activate the
environment first or put the full path in front.

### Hand it to a user

There is no public download. Make a clean copy in the project folder. It contains only committed files, so no history, caches
or data (tested):

```powershell
git archive --format=zip --prefix=CareerPilot/ -o "$env:USERPROFILE\Downloads\CareerPilot.zip" HEAD
```

Never include `%LOCALAPPDATA%\CareerPilot`: that is somebody's data. Before you move the program from a work computer to a
private one, make sure that your employer permits it, and use a way that it allows.

### Validate the installation (outstanding)

On a clean computer that you may use for this, with fictional data only:

| # | Do | Expected |
|---|---|---|
| 1 | Write down the Windows version, the processor type, the Python version and the commit | |
| 2 | Before installing Python, double-click `Install CareerPilot.cmd` | `Python 3.12 or later was not found` |
| 3 | Follow the [installation guide](INSTALLATION_GUIDE.md) and nothing else. Write down every step that differs | `DONE` |
| 4 | Write down whether Windows warned, how long it took, and which versions were installed: `& "$env:LOCALAPPDATA\CareerPilot\venv\Scripts\python.exe" -m pip list` | |
| 5 | Start, and go through "Did it work?" | The page **New candidate**, offline |
| 6 | Disconnect from the internet and follow the [example](EXAMPLE_WALKTHROUGH.md) up to and including the backup, section 13 | The scores shown there; years of experience may change them a little |
| 7 | Stop, restart, and restart the computer | Everything is still there |
| 8 | Double-click `Install CareerPilot.cmd` again | `DONE`, and the data is unchanged |
| 9 | Rename the CareerPilot folder and start it from there | It still works |
| 10 | Follow section 14 of the example: delete Morgan and restore the backup | Morgan is back, and automatic applications are paused |

Record the result in the [development plan](DEVELOPMENT_PLAN.md#outstanding-validation). Only then is the installation
validated, and only for that version of Windows and Python.

## Start and stop (tested)

`Start CareerPilot.cmd` or `careerpilot dashboard` starts it on `http://127.0.0.1:8501`, `--port 8502` on another port. It only listens on this
computer. Stop it with Ctrl+C.

**A second dashboard** on the same port ends with `Port 8501 is not available`.

## Configuration

| What | Where |
|---|---|
| One candidate's wishes and permissions | The page **My job search** |
| Job sources, declarations, AI and rare settings | The expert page **Profile text**, or `careerpilot import` |
| Scoring, question topics, platform rules | `src/careerpilot/defaults/`. Applies to everyone; run `careerpilot evaluate <name>` afterwards |
| Data folder, database, environment, browser | Environment variables; see [Configuration](CONFIGURATION.md#environment-variables) |
| API keys, only outside `offline` | `careerpilot secret adzuna_app_id`, `careerpilot secret adzuna_app_key` or `careerpilot secret ai_api_key`, kept in Windows Credential Manager |

Never put one person's details in the defaults.

## Candidates

| Task | How |
|---|---|
| Create | **New candidate** in the dashboard, or `careerpilot draft resume.docx`, correct the file, then `careerpilot import file.yaml` |
| Export | `careerpilot export <name>`: jobs, applications and history as an Excel file |
| Remove old jobs | `careerpilot purge <name> --days 90`. Jobs with an application stay |
| Delete | **My data** in the dashboard. `careerpilot delete <name>` explains; `careerpilot delete <name> --confirm <name>` erases (tested) |

`<name>` is the candidate's `slug`, the first line of the profile.

Deleting erases the profile, documents, kits, history and log. It does not reach exports, backups, the
copies `*-before-update-*.db`, or copies made elsewhere. Without the history, CareerPilot cannot prevent repeat applications.

### Isolation

Every query is limited to one candidate, and the database refuses links between candidates. This protects against
mistakes in the program. **It does not protect against people:** whoever uses the Windows account can open every
candidate and the database file. Give each person their own Windows account.

## Authentication

There is none: no accounts, passwords or roles. Do not make the dashboard reachable from other computers, for example
with another `--server.address`, a tunnel or a shared desktop.

## Data

| Path below `%LOCALAPPDATA%\CareerPilot\prod` | Contents |
|---|---|
| `careerpilot.db` | Everything except files (SQLite) |
| `documents\<number>\` | Uploaded resumes, additional documents, versions for single jobs and their PDFs, `kits`, and pictures of forms in `attempts` |
| `pdf-*\` | Exists only while Word makes a PDF |
| `exports\` | Excel files and assessments |
| `profiles\` | Drafts made with `careerpilot draft` |
| `locks\` | Prevents two daily runs for one person |
| `backups\` | Backups made with CareerPilot |
| `careerpilot-before-update-*.db` | The database as it was before an update changed it |
| `replaced-*\` | Data that a restore with `--replace` moved aside |
| `STOP` | Exists only while the emergency stop is on |

The folders appear when they are first needed. `CAREERPILOT_ENV=dev` uses a separate `dev` folder for trials.

Nothing is encrypted by CareerPilot. Use BitLocker.

### Back up (tested)

```powershell
careerpilot backup --fictional-data              # everybody
careerpilot backup morgan-demo --fictional-data  # one person; nothing of the others is in the file
careerpilot check-backup "D:\CareerPilot-backup-....zip"
```

CareerPilot may be running. The file contains a consistent copy of the database, the documents, and a fingerprint of each
file. It is checked before it is reported as made. API keys, exports and the emergency stop are not included.

> **Backups are not encrypted, so they are only for fictional data.** The program refuses to make one unless this is stated.
> For real people there is no approved procedure yet. Do not work around this by copying the folder to an unprotected place.

### Restore (tested)

```powershell
careerpilot restore "D:\CareerPilot-backup-....zip"
```

- Everything is checked first. Damaged, changed or newer files are refused, and nothing is changed.
- It works on another computer, in another folder and under another user name.
- It is refused if there are candidates already. `--replace` is the explicit permission; their data is then moved to
  `replaced-<date>`, not deleted. A backup cannot be merged into existing data.
- In the dashboard, restoring is only offered while CareerPilot is empty.
- **Automation is paused for everybody.** The backup does not know what was sent afterwards. Let each person record those
  applications on **History** before they click **Resume for this candidate**.
- Do not keep using the old computer as well. Two copies do not know of each other's applications.

## Update

1. Stop CareerPilot.
2. Replace the project folder with the new version.
3. Start `Install CareerPilot.cmd` again (not validated). A development installation needs nothing more.
4. Start CareerPilot and look at **My facts**, **Jobs** and **History**.

### Database migrations (tested)

The database is upgraded automatically when it is opened. Before that, CareerPilot copies it to
`careerpilot-before-update-<version>.db` in the same folder. An older program refuses newer data and changes nothing.

To go back, stop CareerPilot, install the old version, and rename that copy to `careerpilot.db`. What was entered since the
update is then missing. Developers find the steps for a new migration in [Architecture](ARCHITECTURE.md#extending-it).

## Execution modes

| Mode | Contacts | Submits |
|---|---|---|
| `offline` (default) | Nothing | Simulated applications only |
| `testing` | Approved services, reading only | Nothing |
| `production` | As the rules allow | Real applications, as the rules allow |

The mode is fixed when the program starts and applies to everybody. A candidate cannot change it.

**On a company computer, stay in `offline`.** Another mode needs written permission from IT and a decision by the
person responsible. The [configuration reference](CONFIGURATION.md#execution-mode) describes the setting.
`testing` and `production` have **never been used**; only their restrictions were tested. No platform reviewed so far
clearly permits automatic submission; see [Platforms](PLATFORMS.md).

## Daily run (tested with simulated employers)

`careerpilot daily [name]` searches, evaluates, submits what is allowed, prepares kits and writes a summary to the
expert page **Activity**. It can be interrupted and repeated. Offline it finds no new real jobs.

Nothing starts it by itself. A Windows scheduled task would work, but that changes system settings and was not tested.

To show the browser workflow with a fictional candidate: `careerpilot demo`. It uses the `dev` data.

## Stopping (tested)

| Command | Effect | Undo |
|---|---|---|
| `careerpilot stop` | Nothing more is sent, for anyone | `careerpilot resume` |
| `careerpilot pause <name>` | The same for one person | `careerpilot resume <name>` |

A file named `STOP` in the data folder has the same effect as the first command, even if the program does not respond.

After an automatic pause, look at the application first. If its outcome is uncertain, ask the employer before anyone
applies again.

## Troubleshooting

| Problem | Cause and solution |
|---|---|
| The installation keeps failing | Stop CareerPilot, delete only the folder `%LOCALAPPDATA%\CareerPilot\venv`, and install again. **Never delete `prod`**: it holds the data |
| It stopped working after Python was removed or replaced | The same |
| `Port 8501 is not available` | Already running, or used by another program. Use `--port` |
| `CAREERPILOT_ENV must be one of ...`, or a message about `CAREERPILOT_MODE` | A variable is wrong. Remove it; CareerPilot refuses to guess |
| `CareerPilot is OFFLINE and refused to contact ...` | Works as intended |
| `Another daily run for this candidate is still working` | Wait. The lock disappears when that program ends |
| `database is locked` | Another program has held the database for over 30 seconds, for example a database viewer |
| Documents are "missing" | The folder `documents` was not moved together with the database |
| Resume text is mixed up | Use Word, or correct the entries on **My facts** |
| `No text found; a scanned resume needs OCR first` | The file contains pictures, not text |
| A fault you cannot explain | The expert page **Activity** and the text in the black window. Both can contain personal data |

## Word (tested with Microsoft 365 on Windows 11)

When a candidate clicks **Show the finished document**, CareerPilot starts a new, invisible Word, opens a temporary copy for reading
only, saves it as PDF and closes Word. It never happens by itself or in daily runs.

- It changes no setting of Word or Windows, and no permission. If Word shows a question, for example about security, CareerPilot waits
  two minutes, ends that hidden Word and reports it. It never answers.
- Files with macros, embedded objects, tracked changes, comments, or links that load something are refused beforehand.
- **Word is not covered by offline mode.** It is a separate program and may contact Microsoft, as in normal use.
- Your own open Word windows are left alone.

| Message | Solution |
|---|---|
| `Word is not installed on this computer` | Use **Make the PDF myself** |
| `Word did not answer in time` | Open Word once yourself, answer its question if you may, and close it |
| `Word is busy` | Close Word and try again |

## Known security limits

No sign-in, no encryption by the application, kits without a password, a log that somebody with access to the database
can change, and AI services that keep their own copies if they are ever enabled. Details: [Security](SECURITY.md).

## Not available yet

### PostgreSQL (not tested)

The code is written so that it could use PostgreSQL through `CAREERPILOT_DATABASE_URL`. It has never been run with it.
Before real use: install a driver, run the complete test suite against it, and plan how to move existing data. There is
no tool for that.

### Hosting (not available)

CareerPilot must not be put on a server as it is. At least these are needed first:

- sign-in, and a check that each person can open only their own profile;
- PostgreSQL, tested, with backups;
- documents outside the local disk;
- encryption in transit and at rest, and a safe place for keys;
- a worker for browser runs, separate from the dashboard;
- a privacy review, rules for deleting data, and a decision about who is responsible.

What is missing for candidates is listed in [Phase G user-experience gaps](PHASE_G_USER_EXPERIENCE_GAPS.md).
