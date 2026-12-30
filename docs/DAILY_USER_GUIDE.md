# How do I use CareerPilot every day?

**The other guides:** [Install](INSTALLATION_GUIDE.md) · [Set up your job search](CANDIDATE_GETTING_STARTED.md) ·
[A complete example](EXAMPLE_WALKTHROUGH.md)

## The day in short

1. [Open CareerPilot](#open-careerpilot) and check that **your** name is selected.
2. Look at the page **Start**. It lists what needs you today.
3. [Add jobs](#add-a-job) you found, and look at their [scores](#look-at-the-scores).
4. If you like, [adapt your resume and write a letter](#adapt-your-resume-and-write-a-letter).
5. [Prepare a kit](#prepare-an-application-kit) and apply yourself on the employer's website.
6. [Say what happened](#say-what-happened).
7. [Add messages](#messages-from-recruiters) from recruiters.
8. [Close CareerPilot](INSTALLATION_GUIDE.md#close-and-restart). Everything is saved.

## What works today, and what does not

CareerPilot starts **offline**: it contacts nothing outside your computer.

| Works today | Does not work today |
|---|---|
| Adding jobs by copying their details | Live discovery has not yet been validated with real employers |
| Scores and explanations | Reading a job page from its link |
| Application kits, history, messages, follow-ups | Sending applications to real employers |
| Backups of **fictional** data | Protected backups of real people's data |
| Automatic applications to **simulated** employers, for testing | |

What works was tested with fictional people and invented jobs, not yet with real ones.

**Apply to real jobs yourself.** Automatic applications to real employers would need the permission of the
website and the employer, yours, and that of whoever runs CareerPilot. That is not the case today. If you see
instructions elsewhere for connecting CareerPilot to the internet, leave that decision to the
[administrator](ADMINISTRATION_GUIDE.md). On a work computer, IT must agree first.

## Open CareerPilot

1. Double-click **Start CareerPilot**. Leave the black window open while you work.
2. At the top left, open the **Candidate** list and choose your name.

The pages are listed on the left. Click a name to open it. The page **Start** tells you what needs you today, for example
a message to decide about or an application that may not have arrived. **Open** takes you there.

![The page Start on an ordinary day](images/start-daily.png)

## Add a job

1. Find a job in your own browser, as usual.
2. In CareerPilot, open **Add a job**. Copy the link, the job title, the employer and the place into the boxes.
3. Copy the **whole** description, including requirements and pay. What is missing cannot be scored.
4. Click **Save and show the score**. The score, the reasons and any warning about a double application appear below.

![The form for a job](images/add-a-job.png)

If something is missing, CareerPilot says so, and what you typed stays. Without a link, leave that box empty.

**Many jobs at once:** open **Several links at once, or job-alert emails**, paste the links and click **Add**. Only the links are
saved. For each one, open the page **Jobs**, tick the box at the left of its row, paste the text into **Description** and click
**Save and score**.

**When searching is available:** if your administrator is allowed to connect CareerPilot, use **Search job websites** on the
same page.

## Discover jobs

Broad discovery uses your existing target titles and other job preferences without configuring each employer.
On **Jobs**, choose a **Broad-search country** and save it; a country is never inferred. Adzuna is currently
blocked because its access has not been reviewed and authorized. Its coverage, licensing, and live behavior
have not been verified. Offline mode also blocks discovery. Configuring a country does not authorize access.

When an authorized broad source is available, clearly excluded jobs are filtered out and uncertain jobs are
saved with verification reasons. Only new potentially relevant jobs with complete descriptions are automatically
assessed. Adzuna supplies snippets, not complete descriptions, so its jobs wait for candidate review and a full
description before assessment. The source link can be an aggregator redirect, not a verified employer posting.
Discovery does not submit applications.

Optionally, configure individual Greenhouse and Lever boards as supporting sources:

1. Select your candidate and open **Jobs**, then **Configure employers**.
2. Select **Add an employer**, enter its display name, choose **greenhouse**, **lever**, or **lever-eu**, and enter its
   board or site identifier (not the full web address). Use the identifier provided by the employer or administrator.
3. Check **Enabled for discovery** and click **Save employer**. To stop searching an employer later, select it in the
   same list, clear the checkbox, and save. Adding or enabling an employer does not contact it.
4. CareerPilot starts offline. The discovery button is disabled while offline; existing jobs remain available.
   External discovery requires separate IT and source authorization.
5. Click **Discover jobs now** once. The result reports sources, retrieved, excluded, newly saved, preserved, invalid,
   verification, and failure counts. One source's failure does not stop the others; partial failed fetches are not saved.
6. By default, CareerPilot automatically assesses up to 25 newly saved jobs that have complete descriptions. The summary
   reports how many were assessed, are waiting, have incomplete descriptions, or could not be assessed. It processes them
   in discovery order, not in order of suitability. Jobs beyond the limit remain saved.
7. Select a job in the table to read its description and open its source link. To assess a waiting job, click
   **Assess job**; if the description is incomplete, provide it first. To update an existing assessment, click
   **Recalculate match**.

Open **Automatic evaluation** on **Jobs** to turn automatic assessment off or set a lower batch limit. A later discovery
does not automatically assess older waiting jobs. To assess waiting jobs, including previously failed assessments, click
**Evaluate remaining jobs** on **Jobs**. Each click processes up to the configured limit (at most 25), even when automatic
assessment is off. Incomplete descriptions are skipped; remaining includes those jobs and failures. The result reports
failed job IDs and general error categories; correct the issue and retry. Existing assessments are not recalculated.
Scoring uses local candidate facts and preferences; it does not contact an AI service or submit, shortlist, or approve
anything.

The same source posting is not added twice. Existing edits, assessments and application history are kept; available source
metadata may be updated. Possible duplicates across sources are flagged rather than merged. Check warnings before applying.
Some employers use other platforms, have no public board, or are not authorized under the current platform policy.
Invalid postings are counted separately from already-saved postings. If the audit cannot be saved, CareerPilot reports the
problem; jobs saved for earlier employers remain available.

### Personal-computer acceptance check

Only after you are authorized to install and use this build:

1. Close CareerPilot completely. Preserve the previous working application files and a complete copy of the data folder in
   a separate safe location. The usual data folder is `%LOCALAPPDATA%\CareerPilot\prod`; if your installation uses a custom
   location, copy that instead. The existing CareerPilot backup is not encrypted and is only suitable for fictional data.
2. Update the application using the [installation guide](INSTALLATION_GUIDE.md). Opening this build upgrades the database
   to revision `0006`; a previous version may not be able to read it. If anything goes wrong, stop and restore both the
   previous application and the matching pre-update data copy. Do not copy an old application over a migrated database.
3. First check that your existing candidate, documents, facts, jobs, assessments and application history are present.
   Do not delete the copies until you have verified them.
4. On an authorized personal computer, close CareerPilot and open a new PowerShell window. For this window only, enter the
   commands below, replacing `name of authorizing person` with the actual authorization. Testing mode permits approved
   outside reads but does not permit submissions; it applies to the whole installation, not just one candidate.

   ```powershell
   $env:CAREERPILOT_MODE = "testing"
   $env:CAREERPILOT_MODE_AUTHORIZED_BY = "name of authorizing person"
   & "$env:LOCALAPPDATA\CareerPilot\venv\Scripts\careerpilot.exe" dashboard
   ```

5. Use a fictional candidate and an employer whose board you are permitted to read. Configure and enable its identifier as
   above, then click **Discover jobs now**. Check the source link, description, evaluation summary, ranking choices and
   manual reassessment. Run discovery a second time and check that no duplicate source posting is created.
6. Disable the employer and close CareerPilot and that PowerShell window. Starting normally without those variables returns
   to offline mode, unless they are configured elsewhere. Report errors rather than assuming live discovery works. This
   acceptance check has not yet been performed.

## Look at the scores

The **Jobs** page lists assessed and unassessed jobs. Select a row to see its details.

Use **Rank jobs by** to choose **Best opportunities to pursue**, **Highest professional-fit score**, or **Highest adjusted
score**. Your choice is saved for your candidate. The default puts jobs with no restriction found before those needing
verification, then uses adjusted score, professional fit, confidence, discovery time and job ID to break ties. Jobs that
have not been assessed stay visible without an invented score. Use the evaluation, eligibility and strong-fit filters
to narrow the list.

The existing assessment combines candidate preferences and possible restrictions without identifying which were confirmed
by an employer. Therefore, a listed restriction or relevant unknown is shown as **Needs verification**, not as a confirmed
disqualification. **No restriction found** does not confirm eligibility or work authorization. Read the restriction
reasons and the original posting before deciding. Ranking does not change application status or submit an application.

![The details of a job with a score of 97](images/job-details.png)

| Word | Meaning |
|---|---|
| **Score** | The adjusted application score, from 0 to 100; it may be capped for missing mandatory requirements or restrictions |
| **Confidence** | How much CareerPilot could check. A high score with low confidence means "promising, but read it" |
| **Strong** | Fits very well: 80 or more, and enough is known |
| **Good** | 68 or more |
| **Possible** | 50 or more. Read the gaps first |
| **Weak** | Less than 50, or there is no description yet |
| **You prefer** | An employer or industry you named as preferred. It does not change the score |
| **Reject** | Something you excluded, such as a kind of job, a place or a word in the title. The reason is in red |

The page separates the **Professional-fit score** from **Application restrictions**. Professional fit is calculated before
caps for missing mandatory requirements or restrictions. The breakdown shows both configured weights and effective
percentages. Location, compensation or other restrictions are shown separately; an unknown remote arrangement is not
automatically a confirmed disqualification.

- **Why it fits** and **Gaps** give the reasons. Open **Requirements** to see each one: *met*,
  *transferable* (you have something similar), *uncertain* or *missing*.
- *Uncertain* means that CareerPilot does not know. You may well meet it.
- The score supports your decision. It does not replace reading the job.

You can change these numbers on **My job search**. With **Minimum score** and the lists above the table you can hide what
you do not want to see.

When you want to apply, click **Shortlist**, then **Prepare the application**. If a yellow message says **Already applied** or **Possible
duplicate**, stop and read [Avoid applying twice](#avoid-applying-twice).

## Adapt your resume, and write a letter

Both are optional, and both only count for **one job**. Nothing is used until you have read and approved the finished document.
Open **Applications** and choose the job under **Application**.

### Your resume

On **My resume**, choose **Always use my original resume** or **Let CareerPilot decide**. The original option never tailors a
resume. The decide option evaluates the job automatically and shows **Use original resume** or **Tailoring recommended**.
Nothing is used until you approve it.

1. Under **Resume for this job**, open **Adapt my resume to this job**.
2. Each suggestion shows your **Original**, what is **Proposed**, and the reason. Tick **Use this change** where you agree, or click
   **Accept all of these**.
3. Click **Make this version**. You see how many words are different.
4. Click **Show the finished document**. This takes about 20 seconds. CareerPilot checks the pages, the text and the layout.
5. Click **Read the PDF** and read it completely.
6. Tick **I have read this resume** ... and click **Approve this resume**.

![A suggestion: a skill the posting asks for comes first](images/tailoring-suggestion.png)

- **No small change would clearly improve your resume for this posting** is normal and often the best answer. Your original
  is used.
- **Use my original** takes you back at any time.
- If your resume, the job, a fact or your limits change, the approval ends and your original is used again.
- With the setting *Moderate*, **Change something myself** lets you reword a statement. If it is protected, for example an
  achievement, you are asked about it a second time.

### A cover letter

1. Under **Cover letter for this job**, open **Write a cover letter**.
2. Under **Results to mention, word for word**, choose what fits best. CareerPilot picks those that share words with the posting;
   you know better.
3. Read the letter and change whatever you like. A **personal sentence** makes the biggest difference.
4. Click **Make this letter**, then **Show the finished document**, read it, and click **Approve this cover letter**.

![Writing a cover letter for one job](images/cover-letter.png)

- If a red message says **not in your confirmed facts**, the letter claims something you have not confirmed. Correct it, or confirm it
  on **Additional information** first.
- **Use the style of an earlier letter** takes only the greeting, the ending and the length. CareerPilot cannot imitate your way of
  writing, so that part is yours.
- Without an approved letter none is included. If an employer requires one, the application waits as **Needs you**.

### If Word is not installed

Open **Make the PDF myself**. Get the finished document and your original, save both as PDF with your own program, add the two files
and click **Check the PDF**. Without a PDF nothing can be approved.

## Prepare an application kit

A kit is everything you need to fill in the employer's form.

1. Open **Applications**. Under **Application**, choose the job.
2. Under **Apply yourself**, click **Prepare a kit**. Nothing is sent.

![An application kit with answers and the option to save it](images/application-kit.png)

3. Open **Copy-ready professional and application information**. Review the structured employment,
   education, qualifications, skills, and approved answers. In **My facts**, you can add or correct job
   employment status when known, responsibilities, leadership experience, technologies, methodologies,
   and accomplishments. This information is not submitted by CareerPilot.
4. Open **Answers** and read each answer. The internal review shows supporting My Facts IDs. Use those IDs
   to find the facts on **My facts**; an ID does not approve an answer.
5. If you see **Only you can answer these**, add a confirmed answer on **My answers**, prepare the kit
   again, or answer the employer yourself. Unsupported or ambiguous questions stay unanswered.
6. Check the question-source label: it says whether questions were previously inspected, published only,
   or are uninspected and unknown. A generic kit may be incomplete; it does not establish that the
   employer's application is complete. Do not upload the kit as a substitute for the employer's form.
7. Open **Save the kit as a file**, read the warnings, review the information and tick **I reviewed this
   information and approve this kit for my manual use**. Click **Save to my data folder**. A line starting
   with `C:\` shows where the file is.
8. Click in that line and copy it. Open File Explorer, paste it into the address bar at the top and press
   **Enter**.

Inside are your separately approved resume, your cover letter if you approved one, and a page called
`Application` with copy-ready information and answers. Internal My Facts IDs are not included.

- The resume is the version you approved for this job, otherwise your original from the page **My resume**.
- If you change the letter in Word afterwards, CareerPilot does not know about it. It is better to change it on the page.
- Other sensitive candidate information and optional sensitive answers, such as salary or work rights,
  are left out unless you tick **Include other sensitive candidate information and optional sensitive
  answers**. Required sensitive answers are included unless you also tick **Also leave out sensitive
  answers the form requires**. Demographic answers are always excluded unless you separately tick
  **Include my explicitly saved demographic disclosures**. CareerPilot never infers demographic answers
  or uses them for job matching/scoring. Automatic form completion does not include them.
- Approval of a kit is only for manual use; it does not authorize CareerPilot to submit an application.
- The file is not protected by a password. Do not send it to anyone.

## Apply, and say what happened

### Apply yourself

1. On the **Applications** page, go to **Status**. Under **Change status to**, choose **Handed over: I will submit
   it myself** and click **Update status**. CareerPilot now leaves this application to you.
2. Click **Open the application page** and fill in the employer's form, using your kit.
3. Send it, and look for a confirmation.

### Say what happened

Opening a page or saving a kit records nothing. CareerPilot only knows what you tell it.

![The choices under Say what happened](images/say-what-happened.png)

Go back to the application. Under **Say what happened**, choose one and click **Update status**:

| Choose | When | What CareerPilot does |
|---|---|---|
| **I submitted it** | You saw a confirmation | Adds it to your history. Enter the date and confirmation number |
| **I am not sure it went through** | The page froze, or there was no confirmation | Marks it as uncertain and blocks applying again |
| **I did not submit it, and release it** | You changed your mind for now | Back to your shortlist |
| **I no longer want this** | You are not interested any more | Closes it |

### When you are not sure

**Do not send it again yet.** Look for a confirmation email, also in your spam folder, or ask the employer. Then
open the application and choose:

- **It arrived**, if you found out that it did;
- **It did not arrive**, if you are certain. Then change the status to **Shortlisted** to try again.

## Avoid applying twice

- Record **every** application, including those you send without CareerPilot, on the **History** page.
- **Already applied** means the same position. Do not apply again.
- **Possible duplicate** means the same employer and title, perhaps another opening. Compare the two. If they
  are different, open the application and click **This is a different position**.
- Some employers accept only a few applications per person. If the posting says so, the kit reminds you.

## Look at your history

Click **History** to see everything you applied to. If you recorded something by mistake, use **Correct a mistake**
at the bottom. The entry stays visible, but no longer counts.

**Export to Excel**, at the bottom left, saves your jobs, applications and history in one file.

## Messages from recruiters

CareerPilot does not read your mailbox. You give it the messages that matter.

1. In your email program, save the message as a file ending in `.eml`. This differs between programs; often it
   is **Save as** or **Download**.
2. In CareerPilot, click **Messages**, then **Upload**, choose the file and click **Add**.
3. CareerPilot suggests what the message means, shows the sentence it relied on, and names the application.
4. If it is right, click **Accept**. The status changes. If not, click **Change nothing**.

![A message recognized as an invitation to an interview](images/messages.png)

If it could not tell which job is meant, choose the application first and click **It is about this one**.
**Not clear; please read it** means that you must decide yourself. English messages are understood best.

### Ask for news

Under **Time to ask for news** you see applications without an answer after 10 days, or on the date you set under
**Follow up** on the **Applications** page.

1. Click the application to open a draft.
2. Check the address and the text, copy them into your email program, and send it yourself.
3. Set a date under **Remind me again on** and click **Set the date**.

CareerPilot never sends email.

## Supervised applications

This is **only possible with simulated employers** today, and the administrator starts it. If you are asked to try
it:

1. Click **Applications** and choose the application.
2. Under **Approve this application**, read the address and all answers. Open each document with **Read ...**.
3. Tick **I have read this application** and click **Approve this application**.

Your approval is valid for this exact application, once, for 24 hours. If anything changes, it ends and the page
says so. **Withdraw my approval** takes it back.

## Pause or stop

![The side bar with the emergency stop and a pause switched on](images/stopped.png)

| Button | Effect | Undo |
|---|---|---|
| **Pause this candidate** | Nothing more is sent automatically for this person | **Resume for this candidate** |
| **Emergency stop** | Nothing more is sent automatically for **anyone** | **Lift the emergency stop** |

What has already been sent cannot be called back. You can still use all pages.

CareerPilot also pauses by itself when it is unsure whether an application arrived, or after three failures.
Find out what happened before you resume.

## Readiness: what do the numbers mean?

This is an expert page. Switch on **Show expert pages** at the bottom left to see it. It shows how far CareerPilot could go
**by itself**. You do not need it to apply.

| Number | In plain words |
|---|---|
| **Assisted readiness (you submit)** | Suitable jobs for which your kit is complete |
| **Question answerability** | How many required questions you have already answered |
| **Blocked: information from you** | Jobs waiting for an answer from you. This is the one you can improve |
| **Blocked: platform restrictions** | Jobs on websites that do not clearly permit automatic applications |
| **Autonomous readiness (AARR)** | Jobs CareerPilot could apply to without help. For real jobs this is 0% today |

`n/a` means that there is nothing to measure yet. While CareerPilot is offline it does not know the questions of
real employers, so low numbers are normal and say nothing about you.

## Keep your data safe

A **backup** is one file with everything about one person: facts, wishes, jobs, applications, history and documents. With it
you can move to another computer.

> **Only for fictional data.** The file is not encrypted: anyone who gets it can read everything. Protected backups for real
> people are not available yet. Until then, ask your administrator how your computer is protected.

### Make a backup

1. Open **My data**.
2. Tick **This is fictional data for trying out CareerPilot. No real person's data is in it**, if that is true.
3. Click **Make a backup now**. CareerPilot checks the file and says **Saved and checked**.
4. Click **Save a copy** and keep that file somewhere else, for example on a USB stick. The original is lost if this computer
   breaks.

### Restore a backup

This only works while CareerPilot is empty, so that nothing can be overwritten.

1. Start CareerPilot. The page **New candidate** opens. Do **not** create a profile.
2. At the bottom, open **I have a backup and want to restore it**.
3. Click **Upload** and choose the file. Its name starts with `CareerPilot-backup`. CareerPilot checks it and shows what is in it.
4. Click **Restore it**. The page **Start** opens with your name at the top left.
5. On the left you see **Paused: Restored from a backup**. Open **History** and record every application you sent after that
   day. Otherwise you might apply twice.
6. Click **Resume for this candidate**.

If you do not see **I have a backup and want to restore it**, there is already a candidate. Ask your administrator. To test a
file without restoring it, use **Check a backup file** on the page **My data**.

**Export to Excel** is not a backup: it cannot be restored.

## The status words

| Status | Meaning |
|---|---|
| New | You have not decided yet |
| Description missing | Only the link is known. Add the description on **Jobs** |
| Shortlisted | You want to apply |
| You are applying | You have taken it over |
| Submitted | Sent |
| Not sure it arrived | Find out before you do anything else |
| Under review, Interviewing, Offer, Accepted, Rejected, Withdrawn | What happened next |
| Needs you | CareerPilot stopped. The reasons are shown |
| Approved, not sent yet; Being sent; Did not work; Needs a check by you | Only used for automatic applications |

## If something is not right

| What you see | What to do |
|---|---|
| Somebody else's jobs | Choose your name in the **Candidate** list |
| All scores are low | Check on **My facts** that your facts are confirmed |
| **Only a link or snippet is available** | Paste the job's text into **Description** and click **Save and score** |
| **No text found; a scanned resume needs OCR first** | The file contains a picture. Use the Word file, or a PDF made from it |
| **Could not read .pdf file**, or **The file is larger than 10 MB** | Open it in Word and save it as a smaller `.docx` file |
| **Replace the text marked REVIEW before you confirm this** | On **My facts**, click **Correct** at the marked entry |
| **It cannot be approved without a PDF** | See [If Word is not installed](#if-word-is-not-installed). Your original is used meanwhile |
| **The sections of this resume cannot be recognized reliably** | Give the headings, such as *Summary* and *Skills*, their own look in Word. Until then your original is used |
| **The document contains tracked changes** or **comments** | In Word, accept or reject the changes and remove the comments, then upload it again |
| Resume or cover letter **(needs your approval)** | The employer requires it. Approve it, set the status to **Shortlisted**, and prepare the application again |
| **Choose what happened first** | Choose something under **Change status to**, then click **Update status** |
| **This application is already recorded** | Nothing to do: it is in your history |
| **Paused** at the left | Read the reason there. It only stops automatic applications; see [Pause or stop](#pause-or-stop) |
| **Choose a candidate** | Nobody is selected, for example because a profile was deleted. Click your name |
| **Search now** is grey | Normal: CareerPilot is offline |
| **Prepare the kit again** | Something changed since the kit was made. Click the button |
| The details of a job disappeared | Tick the box at the left of its row again |
| The page does not react, or says "Connection error" | Press **F5**. If that does not help, [restart CareerPilot](INSTALLATION_GUIDE.md#close-and-restart) |
