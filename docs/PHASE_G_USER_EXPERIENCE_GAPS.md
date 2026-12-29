# Phase G: user-experience gaps

What prevented a person without technical knowledge from using CareerPilot alone, what Phase G changed, and what is still
missing. Checked in the real dashboard with fictional candidates. **No real beginner has tried it yet.**

Phase G was approved on 2026-12-28. Everything in the first table is implemented and tested, except that the **installation is
prepared but not validated**. All outstanding validation, including real recruitment websites, is tracked in the
[development plan](DEVELOPMENT_PLAN.md#outstanding-validation).

## Closed in Phase G (2026-12-27)

| Gap | Before | Now |
|---|---|---|
| Job-search preferences | About 100 lines of structured text | A form for everything a candidate needs. Preferred employers and industries are new; they are pointed out but not scored |
| Resume onboarding | Corrections in the text; PDFs often misread | Facts are corrected, confirmed or added in forms. Doubtful entries are marked. A PDF without readable bullets is read like the Word file |
| A new resume | Removed details that had been typed in | A comparison. Nothing confirmed is lost without a choice. Replacing the file is a separate decision |
| Adding a job | Two pages and an "untitled lead" | One form, with the score and duplicate warnings at once |
| First steps | No guidance | A start page with one next step and what needs attention |
| Technical words | "exception", "slug", "AARR" on ordinary pages | Everyday words. Expert pages are hidden unless wanted |
| Backup and moving | By hand, only to the same folder | One checked file, for everybody or one person, for any folder or user name. Fictional data only |
| Installation | Commands to paste | A file to double-click. **Prepared, not validated** |

Found and corrected on the way: unsaved text and uploaded files stayed on the page when another candidate was selected, so
one person's resume could have been saved for another. The data itself was always separate.

Corrected on 2026-12-28, after the approval: when a candidate was deleted, the list kept the deleted name while another
candidate's pages were open. A new candidate could also be offered the deleted one's backup file. Now nobody is selected after a
deletion, and nothing is remembered.

## Still open

| # | Gap | Priority |
|---|---|---|
| 1 | The installation has not been tested on a clean computer | **1** |
| 2 | Nobody without technical knowledge has tried CareerPilot | **1** |
| 3 | No protected backup for real data | **1**, before real use |
| 4 | No accounts or sign-in | **1** before any sharing or hosting |
| 5 | Resumes from real programs and professions | **2** |
| 6 | Smaller points of the dashboard | **3** |
| 7 | Only local, no hosted version | **3** |

### 1. Installation

- **Expected:** download, double-click, done.
- **Works:** a file that finds Python, prepares its own place, and explains problems. Everything before the download was
  tested. It changes no Windows settings and bypasses nothing. A clean copy of the program runs with empty data.
- **Missing:** proof on a clean computer that the download, the installation and an update succeed, and an installation that brings Python along. Windows may warn about an unknown
  file, and a company may block it.
- **Why it matters:** without it, nobody can start alone.
- **Recommendation:** test on a personal computer with the
  [checklist](ADMINISTRATION_GUIDE.md#validate-the-installation-outstanding). Decide afterwards whether a package with Python
  inside is worth the effort.

### 2. Real beginners

- **Works:** the example with Morgan Demo was completed without editing text, following only what the pages say.
- **Missing:** two or three people without technical knowledge who do the same.
- **Why it matters:** whoever builds something cannot see what is unclear.

### 3. Backups for real data

- **Expected:** a backup that is safe if it gets into the wrong hands.
- **Works:** complete, checked backups. They are refused unless the user states that the data is fictional.
- **Missing:** encryption. It needs an additional, trusted component and a decision about lost passwords.
- **Why it matters:** the history prevents double applications. If the computer breaks, it is lost.

### 4. Accounts and sign-in

- **Expected:** register, sign in, and see only one's own data.
- **Works:** a separate profile for each person, strictly separated inside the program.
- **Missing:** registration, passwords, sign-in and roles. Anybody using the Windows account can open every profile.
- **Why it matters:** acceptable for one person on their own computer. **Not acceptable for shared or hosted use.**
- **Recommendation:** use an existing sign-in service instead of building one.

### 5. Reading resumes

- **Works:** fictional Word and PDF resumes with common layouts.
- **Missing:** tests with resumes from many programs and professions. Columns, tables and other languages can fail. Scans
  cannot be read.
- **Why it matters:** the first impression, and the work of correcting.

### 6. Dashboard

- The kit's documents can only be read after saving the kit.
- Pages do not refresh by themselves while a run is working.
- Phones and screen readers have not been tested.
- The page Applications has become long, since the resume and the letter for a job are there as well.
- Job sources and some rare settings still need the profile text, on an expert page.

### 7. Local or hosted

- **Missing:** everything a hosted version needs; see the
  [administration guide](ADMINISTRATION_GUIDE.md#hosting-not-available).
- **Recommendation:** decide after real use shows who wants CareerPilot.
