# CareerPilot

A reusable recruitment agent. It finds jobs, evaluates them against a candidate's confirmed
profile, explains each score, and tracks applications. The long-term goal is to submit
applications on the candidate's behalf, within rules the candidate sets.

## Getting started

**New here?** These guides need no technical knowledge. Read them in this order:

| Your question | Guide |
|---|---|
| **1. How do I install CareerPilot?** | [Installation guide](docs/INSTALLATION_GUIDE.md) |
| **2. How do I set it up for my job search?** | [Getting started as a candidate](docs/CANDIDATE_GETTING_STARTED.md) |
| **3. How do I use it every day?** | [Daily user guide](docs/DAILY_USER_GUIDE.md) |
| Can I see a complete example first? | [Morgan Demo, from resume to interview](docs/EXAMPLE_WALKTHROUGH.md) |

Do you install or maintain CareerPilot for others? See the [administration guide](docs/ADMINISTRATION_GUIDE.md).

Today CareerPilot is a tool on your own computer. It does not search live job sites, does not send applications to
real employers, and has no password.

## Status

**Phases A to G are approved. The installation (G7) is prepared, but not yet validated on a clean computer.**
**G8, resumes and cover letters for one job, is built and waits for approval.**
Also [outstanding](docs/DEVELOPMENT_PLAN.md#outstanding-validation): trials with beginners, protected backups for real
data, sign-in before any sharing, and everything involving real recruitment websites.

| Tested on one computer, with fictional data | Not validated |
|---|---|
| Profile, facts, resume updates, job search, scores, start page | Installation on a clean computer |
| Application kits, history, duplicate warnings, messages | Use by beginners, and real resumes |
| Backup and restore of fictional data | Backups of real data: not permitted until they are protected |
| Automatic applications to simulated employers | Real job searches and real automatic applications |
| Small changes to a resume for one job, and cover letters, with fictional documents | The same with real documents |

For real jobs, CareerPilot prepares a complete kit, which you submit yourself and then confirm. It can also find jobs and
apply by itself, with or without your approval of each application, but only at **simulated employers on your own computer**; see the
[results](docs/DEVELOPMENT_PLAN.md). A review of the main platforms found
[none that clearly lets a candidate's software submit](docs/PLATFORMS.md), so nothing is sent to
real employers. AI is optional and off by default.

**CareerPilot starts offline** and refuses every connection to the internet, so searching for real jobs
needs another [execution mode](docs/CONFIGURATION.md#execution-mode).
See [the development plan](docs/DEVELOPMENT_PLAN.md).

# For technical users

## Set up for development (Windows)

Needs Python 3.12 or later. Keep the environment outside OneDrive so it is not synced. `[dev]` adds the test tools;
ordinary users [install without it](docs/INSTALLATION_GUIDE.md).

```powershell
py -m venv "$env:LOCALAPPDATA\CareerPilot\venv"
& "$env:LOCALAPPDATA\CareerPilot\venv\Scripts\Activate.ps1"
pip install -e ".[dev]"
```

Run the `Activate.ps1` line in each new terminal before using `careerpilot`.

## Commands

The dashboard covers everything a candidate needs. Automatic runs are started with a command:

```powershell
careerpilot dashboard
```

See a complete application, with a fictional candidate and a pretend job:

```powershell
careerpilot demo
```

Or from the command line:

```powershell
careerpilot draft "C:\path\to\resume.docx"     # writes a draft profile to correct
careerpilot import "C:\path\to\you.profile.yaml" --confirm-facts
careerpilot discover your-slug                 # search the sources in your profile
careerpilot add your-slug https://boards.greenhouse.io/acme/jobs/123 alert.eml
careerpilot jobs your-slug
careerpilot kit your-slug 12                   # what you need to apply to job 12 yourself
careerpilot kit your-slug 12 --export          # save it, after confirming a warning
careerpilot handoff your-slug 12               # you take over; CareerPilot stays away
careerpilot handoff your-slug 12 submitted --date 2026-01-31   # or: unsure, release, withdraw
careerpilot applied your-slug past-applications.csv   # applications made elsewhere
careerpilot daily your-slug                    # a day's work: search, evaluate, apply, prepare kits
careerpilot approve your-slug                  # applications waiting for your approval
careerpilot stop                               # EMERGENCY STOP for everyone; undo with `resume`
careerpilot pause your-slug                    # for one candidate; undo with `resume your-slug`
careerpilot messages your-slug reply.eml       # what a saved recruiter email means
careerpilot followups your-slug                # whom to ask for news, with a draft
careerpilot run your-slug                      # carry out what your rules allow
careerpilot run your-slug --attended           # also those that need you to pass a verification
careerpilot readiness your-slug --read-forms 25  # how close applications are, and what is missing
careerpilot platforms                          # what each platform lets software do
careerpilot assess your-slug --boards sofi     # how much of real forms could be completed
careerpilot export your-slug                   # Excel workbook
careerpilot backup your-slug --fictional-data  # one file; not encrypted, so never for real people
careerpilot restore backup.zip                 # into an empty CareerPilot
```

`--confirm-facts` states that everything in the file is true. Without it, facts wait for your
confirmation on the page My facts and do not count towards matches.

**Record your past applications before turning automation on.** CareerPilot never automatically
applies twice to the same position, but it can only recognize applications it knows about.

Start with the page **My answers**: a few facts about you, such as where you live and may work, answer
most of what employers ask.

To try it with a fictional candidate, import
[examples/alex-example.profile.yaml](examples/alex-example.profile.yaml).

## Where data is kept

Personal data never goes in this folder. It is stored in `%LOCALAPPDATA%\CareerPilot\prod`.

## Documentation

| Document | Contents |
|---|---|
| [Installation](docs/INSTALLATION_GUIDE.md), [getting started](docs/CANDIDATE_GETTING_STARTED.md), [daily use](docs/DAILY_USER_GUIDE.md), [example](docs/EXAMPLE_WALKTHROUGH.md) | For everybody, without technical knowledge |
| [Administration](docs/ADMINISTRATION_GUIDE.md) | Handing over, validating the installation, backing up, updating and stopping |
| [Phase G gaps](docs/PHASE_G_USER_EXPERIENCE_GAPS.md) | What is easier now, and what is still missing for beginners |
| [Architecture](docs/ARCHITECTURE.md) | Design, reasoning and extension points |
| [Development plan](docs/DEVELOPMENT_PLAN.md) | Phases, costs and known limits |
| [Platforms](docs/PLATFORMS.md) | What each application platform permits, with sources |
| [Configuration](docs/CONFIGURATION.md) | Profile, scoring, sources and settings |
| [Security](docs/SECURITY.md) | Privacy, access rules and known gaps |
| [Testing](docs/TESTING.md) | Running and extending the tests |
