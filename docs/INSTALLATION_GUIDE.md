# How do I install CareerPilot?

This guide is for people who have never installed a program like this. If someone has already installed CareerPilot
for you, go straight to [Start CareerPilot](#start-careerpilot).

**The other guides:** [Set up your job search](CANDIDATE_GETTING_STARTED.md) ·
[Use it every day](DAILY_USER_GUIDE.md) · [A complete example](EXAMPLE_WALKTHROUGH.md)

## What CareerPilot does

CareerPilot is a program on your computer that helps you with a job search. It:

- reads your resume and keeps a list of facts about you that you have confirmed;
- compares jobs with what you want, gives each a score, and explains the score;
- prepares what you need to apply: answers, resume and cover letter;
- remembers where you applied, so that you do not apply twice by mistake.

**What it does not do today:**

- It starts **offline**, which means it contacts nothing outside your computer. You can add jobs yourself. Discovery from
  configured Greenhouse and Lever boards requires authorized network access and has not yet been validated with live employers.
- It does not send applications to real employers. You do that yourself, with what it prepares.

## Before you start

| You need | |
|---|---|
| A computer with Windows 10 or 11 | |
| Permission to install programs | On a work computer, ask your IT department first |
| The CareerPilot folder | The person responsible for CareerPilot gives it to you |
| An internet connection, for the installation only | CareerPilot downloads the building blocks it needs |
| About 1 GB of free space | |
| A web browser, such as Edge or Chrome | |
| Microsoft Word, if you have it | Useful for adapting your resume and for cover letters. Without it you make the PDFs yourself |

> **Use your own computer if you can.** An employer may be able to see files on a work computer.

> **The installation is not validated yet.** It was prepared and tested as far as possible without downloading anything,
> but nobody has completed it on a new computer. CareerPilot itself is tested; see [What was tested](#what-was-tested).
> If a step does not work as described, use [the other way](#the-other-way-to-install) or ask the person responsible.

## Install

### Step 1. Get the CareerPilot folder

1. Ask the person responsible for CareerPilot for the **CareerPilot folder**. It is not available from a public
   website or app store.
2. If you receive a file ending in `.zip`, right-click it, choose **Extract All**, then **Extract**.
3. Move the folder to a place where it can stay, for example **Documents**.

*Check:* open the folder. You should see **Install CareerPilot** and **Start CareerPilot**. If you only see another folder
called `CareerPilot`, open that one. Windows may show the names with `.cmd` at the end.

### Step 2. Install Python

**Python** is a free program that CareerPilot needs in order to run, as a film needs a player.

1. Open [python.org/downloads/windows](https://www.python.org/downloads/windows/) in your browser. On a work computer, ask
   IT to do this.
2. Choose a version that starts with **3.14**, for example 3.14.4, and download the **Windows installer (64-bit)**. CareerPilot
   was tested with 3.14. With a newer version, some building blocks may not be available yet.
3. Open the downloaded file and click **Install Now**.

The website and the installer may look a little different from this description.

If you are not sure whether you have it already, go to Step 3. The installation tells you if it is missing.

### Step 3. Install CareerPilot

1. In the CareerPilot folder, double-click **Install CareerPilot**. Do not do this inside the `.zip` file.
2. Windows may show a blue warning, because it does not know the file. If you received the folder from the person
   responsible, click **More info**, then **Run anyway**. On a work computer, ask IT instead.
3. A black window opens and says `Step 1 of 2`, then `Step 2 of 2`. Many lines appear. Wait; this can take several minutes.
4. When it says `DONE`, press any key. If it says `PROBLEM` instead, see
   [If something goes wrong](#if-something-goes-wrong).

The installer updates the program; it does not intentionally delete candidate data. Opening an updated version can
automatically migrate the database schema, so an older version may no longer be able to read it. Before updating, close
CareerPilot and preserve a complete copy of the data and the previous program; see the backup and rollback precautions in
the [daily guide](DAILY_USER_GUIDE.md#personal-computer-acceptance-check).

## Start CareerPilot

Double-click **Start CareerPilot** in the CareerPilot folder.

*What should happen:* a black window opens with the text below, and CareerPilot opens in your web browser. The first
time can take up to a minute. **Leave the black window open** while you work.

```text
CareerPilot opens in your web browser. If it does not, go to http://127.0.0.1:8501
Keep this window open while you use it. To stop CareerPilot, press Ctrl+C here.
```

More lines follow, for example about "Streamlit". That is the building block that shows the pages; you can ignore them.

`127.0.0.1` always means "this computer". CareerPilot is in your browser, but it is not on the internet.

![The first screen of CareerPilot, titled New candidate](images/first-screen.png)

### Did it work?

- [ ] The browser shows **CareerPilot** at the top left.
- [ ] Below it, a blue box says **Offline: nothing outside this computer is contacted.**
- [ ] The page is called **New candidate**.

Then continue with [Set up your job search](CANDIDATE_GETTING_STARTED.md). If you have a backup from another computer,
[restore it](DAILY_USER_GUIDE.md#restore-a-backup) first, before you create a profile.

**Put it on your desktop (optional):** right-click **Start CareerPilot**, choose **Show more options** (only in Windows 11),
**Send to**, **Desktop (create shortcut)**.

## Close and restart

**To close:** click in the black window, hold **Ctrl** and press **C**. If Windows asks whether to end the batch job,
type `y` and press **Enter**. Then close the browser tab. Closing only the browser tab does not stop CareerPilot.

Everything you saved is kept. **To restart,** double-click **Start CareerPilot** again.

## If something goes wrong

| What you see | What to do |
|---|---|
| `This file must stay inside the CareerPilot folder` | You opened it inside a `.zip` file. Extract the folder first; see Step 1 |
| `Python 3.12 or later was not found` | Do Step 2, then start the installation again |
| `The place could not be prepared` | Check that there is free space, then try again. If it stays, ask the person responsible |
| `The installation did not finish` | Check your internet connection and try again. At work, IT may block the download; ask them. If the text above says `Failed to build`, your Python may be too new: use version 3.14 |
| `CareerPilot was installed but does not start` | Send the person responsible a picture of the window |
| `CareerPilot is not installed yet` | Do Step 3 first |
| `Port 8501 is not available` | CareerPilot is probably running already. Go to <http://127.0.0.1:8501> |
| The browser does not open by itself | Open it yourself and go to <http://127.0.0.1:8501> |
| The page says "Connection error" or stays empty | The black window was closed. Start CareerPilot again |
| `This data was written by a newer CareerPilot` | You have an old folder. Ask for the newest one and install it |

If none of this helps, send the person responsible for CareerPilot a picture of the black window. Do not send pictures
of CareerPilot itself; they can show personal information.

## The other way to install

If double-clicking does not work, you can do the same by hand.

1. Click the Windows **Start** button, type `PowerShell` and click **Windows PowerShell**. This is a window, already
   part of Windows, where you paste instructions.
2. Copy this line, paste it with the right mouse button, and press **Enter**. It prepares a separate place for
   CareerPilot, so that it does not disturb other programs:

   ```powershell
   py -m venv "$env:LOCALAPPDATA\CareerPilot\venv"
   ```

3. In File Explorer, hold **Shift**, right-click the CareerPilot folder and choose **Copy as path**.
4. Paste this line, but do not press Enter yet:

   ```powershell
   & "$env:LOCALAPPDATA\CareerPilot\venv\Scripts\python.exe" -m pip install
   ```

5. Type a space, paste the path of the folder and press **Enter**. At the end you should see
   `Successfully installed` and a list that includes `careerpilot`.

Then double-click **Start CareerPilot**.

## Local and hosted: what is the difference?

| | Local (today) | Hosted (not available) |
|---|---|---|
| Where it runs | On your computer | On a server on the internet |
| How you open it | Start it yourself | Go to a web address and sign in |
| Installation | The steps above | None |
| Who can see your data | Anyone who uses your Windows account | Would need accounts and protection that do not exist yet |

## What was tested

On Windows 11 with Python 3.14:

| Tested | Waiting for a test on a new computer |
|---|---|
| Starting, stopping, starting twice | Installing Python as described in Step 2 |
| Starting before installing, and starting inside a `.zip` file | The download, and everything after it up to `DONE` |
| The message when Python is missing, and when the download fails | The blue Windows warning |
| Preparing the separate place for CareerPilot | The other way to install, from start to end |
| Running CareerPilot from a fresh copy of the folder, with no earlier data | Windows 10, and other versions of Python |
