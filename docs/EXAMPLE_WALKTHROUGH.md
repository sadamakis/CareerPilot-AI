# A complete example: Morgan Demo

Follow Morgan, who does not exist, from the first start to an invitation for an interview. You can do every step
yourself; nothing is sent anywhere. It takes about 20 minutes.

**You need:** CareerPilot, [installed and started](INSTALLATION_GUIDE.md), and the sample resume `morgan-demo-resume.docx`
in the `examples` folder inside the CareerPilot folder.

All people, employers and addresses are invented. The numbers below are what CareerPilot really showed on 2026-12-27. The
years of experience, and with them the scores, can change a little over time.

> **Not possible today:** finding these jobs with a search. CareerPilot is offline, so you copy them. Everything else in
> this example is done in CareerPilot itself.

## 1. Create the profile

1. Start CareerPilot. The page **New candidate** opens. If it does not, choose **New candidate** in the **Candidate** list.
2. Click **Upload** and choose `morgan-demo-resume.docx`. CareerPilot finds 3 jobs, 1 degree and 6 skills.
3. Click **Create my profile**. The page **Start** opens and says: **Check your facts**.
4. Morgan leaves **Always use my original resume** selected on **My resume**, so CareerPilot does not tailor automatically.

## 2. Check the facts

1. Click **Go there**. Eleven facts are waiting.
2. At **Analytics Manager**, click **Correct**. Under **How many people did you lead?** enter `4`, and click **Save. This is
   true**.
3. Correct the other two jobs in the same way, with `0`.
4. Tick **I have read everything below** and click **Confirm all 8**.

*You see:* **To check (0)** and **Confirmed (11)**. The three old versions are under **Not used**.

## 3. Say what Morgan is looking for

On the page **My job search**, enter:

| Field | Enter or choose |
|---|---|
| Job titles you want | `Analytics Manager` and, on the next line, `Data Manager` |
| Reject jobs with these words in the title | `intern` and, on the next line, `sales` |
| Lowest level, highest level | Lead, Senior manager |
| Kind of job | Permanent |
| How you want to work | Remote, Hybrid |
| Places for hybrid or on-site work | `Tampa` and, on the next line, `Florida` |
| Countries where you may work remotely | `United States` |
| Lowest pay you accept | `95000` |
| Employers you prefer | `Sunrise Example Health` |

Click **Save my job search**.

## 4. Answer the usual questions

1. On the page **My answers**, enter the city `Tampa`, the state `Florida`, the country `United States`, the notice period
   `2 weeks` and the salary `110000`. Click **Save. These statements are true**.
2. Under **Work rights**, enter `United States`, tick **I may legally work there** and click **Save. This is true**.
3. Go to **Start**. The next step is **Record where you already applied**. Click **I have not applied anywhere yet**.

## 5. Add three jobs

On the page **Add a job**, fill in the form and click **Save and show the score**. Do this for each of the three jobs.

**First job**

| Field | Enter |
|---|---|
| Link to the job | `https://careers.example.com/jobs/1001` |
| Job title | `Analytics Manager` |
| Employer | `Sunrise Example Health` |
| Place, as the posting says it | `Tampa, FL` |

```text
Sunrise Example Health is hiring an Analytics Manager. This is a hybrid role and a full-time position.

What you will do
- Lead a team of 5 analysts and conduct performance reviews.
- Build Tableau dashboards for managers.

Requirements
- 5+ years of experience in analytics.
- Experience with SQL.
- Bachelor's degree in Statistics or a related field.

Preferred
- Experience with Python.

Salary: $105,000 - $125,000 per year.
```

**Second job**

| Field | Enter |
|---|---|
| Link to the job | `https://careers.example.org/jobs/2002` |
| Job title | `Data Manager` |
| Employer | `Harbor Example Logistics` |
| Place, as the posting says it | `United States` |

```text
Harbor Example Logistics is looking for a Data Manager. This is a remote position within the United States. Permanent position.

Requirements
- 8+ years of experience in data analysis.
- Experience with Snowflake.
- PMP certification required.

Salary: $98,000 - $110,000 per year.
```

**Third job**

| Field | Enter |
|---|---|
| Link to the job | `https://careers.example.net/jobs/3003` |
| Job title | `Sales Analytics Intern` |
| Employer | `Bright Example Retail` |
| Place, as the posting says it | `Tampa, FL` |

```text
Internship in our sales team.

Requirements
- Experience with Excel.
```

## 6. Understand the scores

The page **Jobs** lists all three, the best first.

![The best job, with its score and the reasons](images/job-details.png)

| Job | Score | Confidence | Recommendation | Why |
|---|---|---|---|---|
| Analytics Manager | 97.1 | 95% | Strong | Title, level, experience, skills, pay and place all fit. The employer is also one Morgan prefers |
| Data Manager | 70.5 | 93% | Good | Fits, but Snowflake and the PMP certificate are missing |
| Sales Analytics Intern | 35 | 77% | Reject | An internship, and "intern" and "sales" rule it out |

For the second job, **Gaps** says `Snowflake is not in the confirmed profile` and `No confirmed PMP certification`. Morgan
should check whether the certificate is really required before applying.

## 7. Resume and cover letter

1. On the page **Jobs**, tick the box at the left of **Analytics Manager**. Click **Shortlist**, then **Prepare the
   application**.
2. Under **Résumé recommendation**, Morgan sees **Use original resume** because the skills the employer wants are already in
   the front. CareerPilot does not need to make or approve a tailored copy.
3. Under **Cover letter for this job**, open **Write a cover letter**. Two of Morgan's results are chosen, word for word.
   Click **Make this letter**.
4. Click **Show the finished document** and wait about 20 seconds. (Without Word, see
   [If Word is not installed](DAILY_USER_GUIDE.md#if-word-is-not-installed).)
5. Click **Read the PDF**. Then tick **I have read this cover letter** ... and click **Approve this cover letter**.

*You see:* **Version 1 is used for this job.**

**To see a change to the resume (optional):** on **My resume**, switch to **Let CareerPilot decide**, keep Level 1 and the
10% and 2-page limits, then shortlist **Data Manager**. Open **Review suggested changes** under **Résumé recommendation**.
The posting asks for data analysis, so CareerPilot suggests to put it first in the list of skills: 4 of 100 words.

![A suggestion for the second job](images/tailoring-suggestion.png)

## 8. Prepare the application

1. For **Analytics Manager**, click **Prepare a kit**.
2. Open **Answers**. Three are marked as sensitive: work rights, sponsorship and salary.
3. Open **Save the kit as a file**. Read both warnings, tick **I have read this** and click **Save to my data folder**.

## 9. Read the documents

1. Copy the line that starts with `C:\`, paste it into the address bar of File Explorer and press **Enter**.
2. You see three files: `Application`, `morgan-demo-resume` and `Morgan-Demo-Cover-Letter`.
3. Open the cover letter. It says, among other things:

   > I am currently Analytics Manager at Example Insurance Group.
   >
   > Built Tableau dashboards used by 60 managers every week (Example Insurance Group).

It is short and correct. A personal sentence, added on the page before approving it, would make it better.

## 10. Record the application

This employer does not exist, so **pretend** that Morgan applied. Do not click **Open the application page**.

1. Under **Change status to**, choose **Handed over: I will submit it myself** and click **Update status**.
2. Under **Say what happened**, choose **I submitted it**. In **Note or confirmation number**, enter
   `Confirmation EX-1042`. Click **Update status**.

*You see:* **Status: Submitted**. The page **Start** now shows what needs Morgan today instead of the first steps.

## 11. Look at the history

Click **History**. The application is listed with the employer, the date and `Confirmation EX-1042`. If Morgan enters the
same job again, CareerPilot warns.

![The history with one application](images/history.png)

## 12. An answer arrives (optional)

1. Open **Notepad**, paste this text, and save it as `reply.eml`. As the file type, choose **All files**.

   ```text
   From: Dana Example <dana@sunrise.example>
   Subject: Your application at Sunrise Example Health

   Thank you for applying for Analytics Manager at Sunrise Example Health.
   We would like to invite you to an interview next week.
   ```

2. Click **Messages**, then **Upload**, choose `reply.eml` and click **Add**.
3. CareerPilot suggests **Invitation to an interview or call** and the status **Interviewing**. Click **Accept**.

## 13. Make a backup (optional)

Morgan is fictional, so a backup is allowed.

1. Open **My data** and tick **This is fictional data for trying out CareerPilot. No real person's data is in it**.
2. Click **Make a backup now**. CareerPilot says **Saved and checked** and shows where the file is.
3. Click **Save a copy**. Your browser saves the file, usually in **Downloads**.

## 14. Clean up

Open **My data**, then **Delete this candidate**. Type `morgan-demo` and click **Delete permanently**. Morgan's data is
erased, and the page **New candidate** opens. If there are other people, **Choose a candidate** opens instead.

**Restore Morgan (optional):** if you made a backup, you can now practice [restoring it](DAILY_USER_GUIDE.md#restore-a-backup).
Afterwards, delete Morgan again.

Then you can [start with your own profile](CANDIDATE_GETTING_STARTED.md).
