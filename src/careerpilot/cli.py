"""Command line interface."""

from __future__ import annotations

import argparse
import getpass
import subprocess
import sys
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path

import httpx
from pydantic import ValidationError

from careerpilot import modes
from careerpilot.ai_providers import make_provider
from careerpilot.attempts import recover_interrupted
from careerpilot.backup import WARNING, check_backup, create_backup, restore_backup, save_backup
from careerpilot.db import Application, Job, open_database
from careerpilot.followup import (
    KINDS,
    accept,
    add_message,
    assign,
    dismiss,
    draft_follow_up,
    due_follow_ups,
    messages,
    suggested_changes,
)
from careerpilot.history import describe, import_history, record_external, submissions
from careerpilot.kit import (
    QUESTION_SOURCES,
    ExportNotConfirmed,
    export_kit,
    prepare_kit,
    read_kit,
)
from careerpilot.packages import content_of, latest_package
from careerpilot.readiness import (
    METRIC_NAMES,
    measure,
    read_published_forms,
    record_snapshot,
    show,
)
from careerpilot.reporting import export_workbook, jobs_table, write_workbook
from careerpilot.resume import draft_profile, profile_from_yaml, profile_to_yaml, read_resume
from careerpilot.safety import (
    lift_emergency_stop,
    pause,
    resume,
    stop_everything,
    stop_problem,
)
from careerpilot.services import add_links, discover, evaluate_jobs, interpret_jobs
from careerpilot.settings import KNOWN_SECRETS, Settings, get_secret, load_settings, set_secret
from careerpilot.sites import (
    CAPABILITIES,
    STATUS_NAMES,
    employers,
    matrix,
    platforms,
    site_rule,
)
from careerpilot.sources.feeds import configured_sources
from careerpilot.sources.http import make_client
from careerpilot.sources.links import links_from_email, links_from_text
from careerpilot.versions import choose_resume
from careerpilot.workflow import (
    approve,
    awaiting_approval,
    move,
    shortlist,
    waiting_handoffs,
    withdraw_approval,
)
from careerpilot.workspace import CandidateWorkspace, NotFound, list_candidates

# What the candidate can say about an application -> the status it gets.
HANDOFF = {
    "take": "handed_over",
    "submitted": "submitted",
    "unsure": "submission_unknown",
    "release": "shortlisted",
    "withdraw": "withdrawn",
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="careerpilot", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str, candidate: bool = True) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text)
        if candidate:
            command.add_argument("candidate", help="candidate slug")
        return command

    add("candidates", "list candidates", candidate=False)

    command = add("draft", "draft a profile from a resume", candidate=False)
    command.add_argument("resume", type=Path)
    command.add_argument("-o", "--output", type=Path, help="default: profiles folder in data dir")

    command = add("import", "create or update a candidate from a profile file", candidate=False)
    command.add_argument("profile", type=Path)
    command.add_argument("--resume", type=Path, help="also store this resume document")
    command.add_argument(
        "--confirm-facts",
        action="store_true",
        help="confirm that every fact in the file is true and may be used in applications",
    )

    add("discover", "search all configured job sources")
    command = add("add", "add jobs from links or a saved job-alert email (.eml)")
    command.add_argument("items", nargs="+", help="web links or .eml/.txt files")
    add("evaluate", "re-score all jobs, for example after a profile change")
    command = add("jobs", "list the best matches")
    command.add_argument("-n", "--limit", type=int, default=20)
    command = add("applied", "record applications you made outside CareerPilot")
    command.add_argument("file", nargs="?", type=Path, help=".csv or .xlsx of past applications")
    command.add_argument("--employer")
    command.add_argument("--title")
    command.add_argument("--location")
    command.add_argument("--url", help="link to the specific job")
    command.add_argument("--requisition", help="the employer's job or requisition ID")
    command.add_argument("--date", type=date.fromisoformat, help="YYYY-MM-DD")
    command.add_argument("--note")
    command = add("export", "export jobs and applications to Excel")
    command.add_argument("-o", "--output", type=Path)
    command = add("purge", "delete old jobs that were never applied to")
    command.add_argument("--days", type=int, default=90)
    command = add("delete", "permanently erase a candidate, their history and documents")
    command.add_argument("--confirm", metavar="SLUG", help="repeat the slug to confirm")
    command = add("backup", "save everything, or one candidate, in one file", candidate=False)
    command.add_argument("candidate", nargs="?", help="only this candidate")
    command.add_argument(
        "--fictional-data",
        action="store_true",
        help="confirm that no real person's data is in it, because the file is not encrypted",
    )
    command = add("check-backup", "test whether a backup can be restored", candidate=False)
    command.add_argument("file", type=Path)
    command = add("restore", "bring a backup back; never overwrites silently", candidate=False)
    command.add_argument("file", type=Path)
    command.add_argument(
        "--replace",
        action="store_true",
        help="put it in place of the candidates here; their data is moved to another folder",
    )
    command = add("run", "carry out every application your rules allow")
    command.add_argument(
        "--attended",
        action="store_true",
        help="show the browser and wait for you where a site asks for human verification",
    )
    command = add("kit", "prepare what you need to submit an application yourself")
    command.add_argument("job", type=int, help="job ID, as shown by `jobs`")
    command.add_argument(
        "--export", action="store_true", help="save it as a .zip in your data folder"
    )
    command.add_argument("--confirm", type=int, metavar="VERSION", help="confirm the warnings")
    command.add_argument("--include-sensitive", action="store_true",
                         help="include optional sensitive answers")  # fmt: skip
    command.add_argument("--leave-out-sensitive", action="store_true",
                         help="also leave out sensitive answers the form requires")  # fmt: skip
    command.add_argument("--include-demographic", action="store_true",
                         help="explicitly include saved demographic disclosures")  # fmt: skip
    command = add("approve", "let CareerPilot submit one exact application (supervised mode)")
    command.add_argument("job", type=int, nargs="?", help="job ID; leave out to list")
    command.add_argument("--confirm", type=int, metavar="VERSION", help="approve this version")
    command.add_argument("--withdraw", action="store_true", help="take an approval back")
    command = add("handoff", "take over an application, or say how it ended")
    command.add_argument("job", type=int, nargs="?", help="job ID; leave out to list open ones")
    command.add_argument("outcome", nargs="?", choices=HANDOFF, default="take")
    command.add_argument("--date", type=date.fromisoformat, help="when you sent it, YYYY-MM-DD")
    command.add_argument("--note", help="for example a confirmation number")
    command = add("assess", "measure how much of real application forms could be completed")
    command.add_argument("--boards", nargs="+", help="Greenhouse boards; default: your profile's")
    command.add_argument("--limit", type=int, default=25, help="applications per employer")
    command.add_argument("-o", "--output", type=Path)
    command = add("readiness", "show how close applications are to autonomous submission")
    command.add_argument("--read-forms", type=int, metavar="N", default=0,
                         help="first read the published questions of up to N jobs")  # fmt: skip
    command.add_argument("--label", default="", help="name this measurement, such as 'Phase D'")
    command = add("interpret", "let AI judge unclear requirements of the most promising jobs")
    command.add_argument("--limit", type=int, default=10, help="number of jobs")
    command = add("platforms", "show what each platform lets software do", candidate=False)
    command.add_argument("name", nargs="?", help="a platform or employer, to see evidence")
    command = add("messages", "add saved recruiter emails, or decide about them")
    command.add_argument("files", nargs="*", type=Path, help=".eml files; leave out to list")
    command.add_argument("--accept", type=int, metavar="ID", help="the suggestion is right")
    command.add_argument("--dismiss", type=int, metavar="ID", help="change nothing")
    command.add_argument("--job", type=int, help="with --accept: the job it is about")
    add("followups", "show which applications to ask about, with a draft")
    command = add("daily", "do a day's work for one candidate, or for all", candidate=False)
    command.add_argument("candidate", nargs="?", help="leave out for all candidates")
    command = add("stop", "EMERGENCY STOP: nothing more is sent, for anyone", candidate=False)
    command.add_argument("--reason", default="")
    command = add("pause", "pause automation for one candidate")
    command.add_argument("--reason", default="You paused it")
    command = add("resume", "lift a pause, or the emergency stop", candidate=False)
    command.add_argument("candidate", nargs="?", help="leave out to lift the emergency stop")
    command = add("demo", "apply to a pretend job on this computer", candidate=False)
    command.add_argument("--fault", help="make the test website misbehave; see TESTING.md")

    command = add("secret", "store an API key in the OS credential store", candidate=False)
    command.add_argument("name", choices=KNOWN_SECRETS)
    command = add("dashboard", "open the dashboard", candidate=False)
    command.add_argument("--port", type=int, default=8501)
    return parser


def _run_dashboard(port: int) -> int:
    app = Path(__file__).parent / "dashboard" / "app.py"
    # Started through our own module, so the network lock is active before Streamlit loads.
    # Loopback only: the dashboard has no login and shows personal data.
    print(
        f"CareerPilot opens in your web browser. If it does not, go to http://127.0.0.1:{port}\n"
        "Keep this window open while you use it. To stop CareerPilot, press Ctrl+C here.",
        flush=True,
    )
    command = [
        sys.executable, "-m", "careerpilot.dashboard", "run", str(app),
        "--server.address", "127.0.0.1", "--server.port", str(port),
        "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal",
        # Otherwise the first start waits for an email address in the terminal.
        "--server.showEmailPrompt", "false",
    ]  # fmt: skip
    try:
        return subprocess.call(command)
    except KeyboardInterrupt:
        print("CareerPilot has stopped.")
        return 0


def _collect_links(items: list[str]) -> dict[str, str | None]:
    links: dict[str, str | None] = {}
    for item in items:
        if item.lower().endswith(".eml"):
            links |= links_from_email(Path(item).read_bytes())
        elif item.lower().endswith(".txt") and not item.startswith("http"):
            links |= links_from_text(Path(item).read_text(encoding="utf-8"))
        else:
            links[item] = None
    return links


def _print_results(results) -> None:
    for r in results:
        print(
            f"#{r.application_id} {r.title}: {r.state}" + (f"\n   {r.detail}" if r.detail else "")
        )
    if not results:
        print("Nothing is ready to be applied to.")


def _print_readiness(ws: CandidateWorkspace, label: str = "") -> None:
    metrics = measure(ws)
    record_snapshot(ws, metrics, label)
    for name, title in METRIC_NAMES.items():
        print(f"{title:<42}{show(getattr(metrics, name))}")
    for title, counts in (
        ("Eligible applications", metrics.statuses),
        ("In the way", metrics.blockers),
        ("Not counted", metrics.excluded),
    ):
        print(f"{title}:")
        for name, count in counts.items() or {"none": 0}.items():
            print(f"  {count:>4}  {name}")


def _paste(prompt: str) -> str:
    print("\nCopy this to your AI assistant:\n" + "-" * 60 + f"\n{prompt}\n" + "-" * 60)
    print("Paste its reply, then an empty line:")
    return "\n".join(iter(input, ""))


def _provider(ws: CandidateWorkspace, settings: Settings):
    return make_provider(ws.profile.ai, lambda n: get_secret(settings, n), ask=_paste)


def _run_assess(ws: CandidateWorkspace, args: argparse.Namespace, settings: Settings) -> None:
    from careerpilot.assessment import assess_board, report_tables

    boards = args.boards or ws.profile.discovery.greenhouse_boards
    if not boards:
        raise ValueError("Name some boards with --boards, or add greenhouse_boards to the profile")
    facts, rules, forms = ws.facts("verified"), ws.profile.authorization, []
    with make_client() as client:
        for board in boards:
            try:
                found = assess_board(client, board, facts, rules, limit=max(1, args.limit))
            except (httpx.HTTPError, KeyError, TypeError) as error:
                print(f"{board}: could not be read ({type(error).__name__})")
                continue
            print(f"{board}: {len(found)} applications")
            forms += found
    if not forms:
        raise ValueError("No application forms could be read")
    tables = report_tables(forms)
    for _, (name, count, share) in tables["Summary"].iterrows():
        print(f"{name:<72}{count:>7}" + ("" if share != share else f"{share:>8.1%}"))
    output = args.output or settings.exports_dir / f"assessment-{datetime.now():%Y%m%d-%H%M%S}.xlsx"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(write_workbook(tables))
    print(f"Details: {output}")


def _run_demo(fault: str | None) -> int:
    from careerpilot.automation import demo

    # Always the development data, so fictional results never mix with real ones.
    settings = load_settings("dev")
    print("A fictional candidate applies to a pretend job. Nothing leaves this computer.")
    with open_database(settings.database_url)() as session:
        _print_results(demo.run_demo(session, settings, fault, lambda step, _: print(f"  {step}")))
    print('To see the result: $env:CAREERPILOT_ENV = "dev"; careerpilot dashboard')
    return 0


def _run_kit(ws: CandidateWorkspace, args: argparse.Namespace) -> int:
    application = shortlist(ws, args.job)
    prepare_kit(ws, application.id)
    ws.session.commit()
    kit = read_kit(ws, application.id)
    version = kit.package.version
    answered = sum(q.answer is not None for q in kit.questions)
    print(f"{kit.job.title} at {kit.job.company or 'unknown employer'}, kit version {version}")
    print(f"{QUESTION_SOURCES[kit.source]}\nLink: {kit.link or 'unknown'}")
    print(f"{answered} answers, {len(kit.documents)} documents")
    print("Copy-ready candidate information (review-only; not submitted):")
    for item in kit.information:
        if item.demographic and not args.include_demographic:
            value = "[excluded; use --include-demographic to review and include]"
        elif item.sensitive and not item.demographic and not args.include_sensitive:
            value = "[excluded; use --include-sensitive to review and include]"
        else:
            value = item.value
        print(f"  {item.section}: {item.label}\n    {value}")
    print("This generic kit may be incomplete; it does not establish that the employer's "
          "application is complete.")
    for text in kit.waiting:
        print(f"  {text}")
    for title, texts in (
        ("Only you can answer", kit.missing),
        ("Professional information not recorded", kit.information_gaps),
        ("Information to review", kit.information_review),
        ("Read and decide yourself", kit.declarations),
        ("Before you apply", [*kit.duplicates, *kit.limits]),
    ):
        if texts:
            print(f"{title}:", *texts, sep="\n  - ")
    if not args.export:
        print("Add --export to save it with all answers. Nothing has been submitted.")
        return 0
    try:
        path = export_kit(
            ws, application.id, confirm=args.confirm, include_optional=args.include_sensitive,
            leave_out_required=args.leave_out_sensitive,
            include_demographic=args.include_demographic,
        )  # fmt: skip
    except ExportNotConfirmed as refused:
        print("Please read before exporting:", *refused.warnings, sep="\n  - ")
        print(f"To export it, repeat the command with --confirm {version}")
        return 1
    print(f"Saved: {path}\nNothing has been submitted.")
    return 0


def _run_daily(settings: Settings, slug: str | None) -> int:
    """Each candidate in turn, with a session of their own. A problem stays with that candidate."""
    from careerpilot.daily import AlreadyRunning, daily

    factory, problems = open_database(settings.database_url), 0
    with factory() as session:
        slugs = [slug] if slug else [c.slug for c in list_candidates(session)]
    for name in slugs:
        with factory() as session:
            ws = CandidateWorkspace.open(session, name, settings)
            print(f"{ws.candidate.name}:")
            try:
                if modes.current() is modes.Mode.OFFLINE:
                    print("  OFFLINE: job sites are not searched.")
                    summary = daily(ws)
                else:
                    with make_client() as client:
                        found = configured_sources(
                            ws.profile.discovery, client, lambda n: get_secret(settings, n)
                        )
                        summary = daily(ws, found, provider=_provider(ws, settings))
            except (AlreadyRunning, ValueError) as error:
                print(f"  Not run: {error}")
                problems += 1
                continue
            print(*(f"  {line}" for line in summary.lines()), sep="\n")
            problems += bool(summary.errors)
    return int(problems > 0)


def _run_approve(ws: CandidateWorkspace, args: argparse.Namespace) -> int:
    if args.job is None:
        waiting = {a.job_id for a in awaiting_approval(ws)}
        for job in [j for j in ws.jobs() if j.id in waiting]:
            print(f"#{job.id} {job.title} at {job.company or 'unknown employer'}")
        if not waiting:
            print("Nothing is waiting for your approval.")
        return 0
    job = ws.get(Job, args.job)
    application = job.application
    package = latest_package(ws, application.id) if application else None
    if package is None:
        raise ValueError("Nothing has been prepared for this job yet; use `careerpilot run` first")
    if args.withdraw:
        withdraw_approval(ws, application.id)
        print("Approval withdrawn.")
        return 0
    content = content_of(package)
    if args.confirm is None:
        print(f"{job.title} at {job.company or 'unknown employer'}, version {package.version}")
        print(f"Sent to: {content.application_url}")
        print("Answers:", *(f"{a.question} {a.answer}" for a in content.answers), sep="\n  - ")
        print("Documents:", *(d.filename for d in content.documents), sep="\n  - ")
        print("You agree to:", *(d.text for d in content.declarations), sep="\n  - ")
        print(f"To approve exactly this for 24 hours, repeat with --confirm {package.version}")
        return 1
    approve(ws, application.id, args.confirm)
    print("Approved for 24 hours. `careerpilot run` submits it after checking everything again.")
    return 0


def _run_messages(ws: CandidateWorkspace, args: argparse.Namespace) -> None:
    if args.accept is not None:
        if args.job is not None:
            application = ws.get(Job, args.job).application
            if application is None:
                raise ValueError("You have not applied to this job")
            assign(ws, args.accept, application.id)
        changes = accept(ws, args.accept)
        print(f"Status is now {changes[-1].replace('_', ' ')}." if changes else "Noted.")
        return
    if args.dismiss is not None:
        dismiss(ws, args.dismiss)
        print("Dismissed. Nothing was changed.")
        return
    for file in args.files:
        _, created = add_message(ws, file.read_bytes())
        print(f"{file.name}: {'added' if created else 'already known'}")
    for message in messages(ws, "pending"):
        about = "unknown application"
        if message.application_id:
            job = ws.get(Job, ws.get(Application, message.application_id).job_id)
            about = f"#{job.id} {job.title} at {job.company}"
        changes = " then ".join(suggested_changes(ws, message)) or "no change"
        print(f"[{message.id}] {message.sender}: {message.subject}\n   {about}")
        print(f"   {KINDS[message.kind]}. {message.evidence}\n   Suggested status: {changes}")


def _run_follow_ups(ws: CandidateWorkspace) -> None:
    due = due_follow_ups(ws)
    for application, reason in due:
        draft = draft_follow_up(ws, application.id)
        print(f"#{application.job_id} {reason}\nTo: {draft.to or '(find the address yourself)'}")
        print(f"Subject: {draft.subject}\n\n{draft.body}\n" + "-" * 60)
    print("You send these yourself." if due else "Nothing to follow up on today.")


def _run_handoff(ws: CandidateWorkspace, args: argparse.Namespace) -> None:
    if args.job is None:
        late = {a.id for a in waiting_handoffs(ws)}
        held = [j for j in ws.jobs() if j.application and j.application.state == "handed_over"]
        for job in held:
            reminder = "  (what happened?)" if job.application.id in late else ""
            print(f"#{job.id} {job.title} at {job.company or 'unknown employer'}{reminder}")
        if not held:
            print("You are not dealing with any application at the moment.")
        return
    application = shortlist(ws, args.job)
    move(ws, application.id, HANDOFF[args.outcome], "candidate", args.note, args.date)
    print(
        {
            "take": "It is yours now. CareerPilot will not touch it until you say what happened.",
            "submitted": "Recorded as submitted.",
            "unsure": "Recorded as possibly submitted. Nobody applies again until you settle it.",
            "release": "Released. CareerPilot needs a new authorization before it may act.",
            "withdraw": "Withdrawn.",
        }[args.outcome]
    )


def _run_platforms(name: str | None) -> int:
    if name is None:
        print(matrix())
        print(f"\nStricter employers: {', '.join(e.name for e in employers().values())}")
        print("For the evidence:   careerpilot platforms greenhouse")
        return 0
    key = name.lower()
    rule = site_rule(key) if key in platforms() else employers().get(key)
    if rule is None:
        raise ValueError(f"{name} has not been reviewed, so it counts as not permitted")
    until = f", valid until {rule.review_by}" if rule.review_by else ""
    print(f"{rule.name}: {f'reviewed {rule.reviewed}{until}' if rule.reviewed else 'not reviewed'}")
    for capability in CAPABILITIES:
        permission = getattr(rule, capability)
        if capability in rule.model_fields_set:
            print(f"  {capability:<9}{STATUS_NAMES[permission.status]:<12}{permission.basis}")
    if rule.access:
        print(f"  Sign-in and human checks: {rule.access}")
    for source in rule.sources:
        print(f"  {source.title}{f' ({source.dated})' if source.dated else ''}: {source.url}")
    return 0


def _run_backup(args: argparse.Namespace, settings: Settings) -> int:
    if args.command == "backup":
        data, manifest = create_backup(
            settings, fictional_data=args.fictional_data, only=args.candidate
        )
        print(f"Saved and checked: {save_backup(settings, data, manifest)}\n{WARNING}")
        return 0
    data = args.file.read_bytes()
    saved = None
    if args.command == "restore":
        manifest, saved = restore_backup(settings, data, replace=args.replace)
        print("Restored. Automation is paused until you have checked the history.")
    else:
        manifest = check_backup(settings, data)
        print("This backup can be restored.")
    print(f"Made {manifest.created:%Y-%m-%d %H:%M}, with {', '.join(manifest.candidates.values())}")
    if saved:
        print(f"The previous data is in {saved}")
    return 0


def _run(args: argparse.Namespace, settings: Settings) -> int:
    if args.command == "demo":
        return _run_demo(args.fault)
    if args.command == "platforms":
        return _run_platforms(args.name)
    if args.command == "daily":
        return _run_daily(settings, args.candidate)
    if args.command == "stop":
        stop_everything(settings, args.reason)
        print("STOPPED for all candidates. To lift it: careerpilot resume")
        return 0
    if args.command == "resume" and args.candidate is None:
        lifted = lift_emergency_stop(settings)
        print("Emergency stop lifted." if lifted else "There was no emergency stop.")
        return 0
    if args.command in ("backup", "check-backup", "restore"):
        return _run_backup(args, settings)
    if args.command == "dashboard":
        return _run_dashboard(args.port)
    if args.command == "secret":
        set_secret(settings, args.name, getpass.getpass(f"{args.name}: ").strip())
        print("Saved.")
        return 0
    if args.command == "draft":
        profile = draft_profile(read_resume(args.resume.name, args.resume.read_bytes()))
        output = args.output or settings.data_dir / "profiles" / f"{profile.slug}.profile.yaml"
        if output.exists():
            raise ValueError(f"{output} already exists; choose another path with -o")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(profile_to_yaml(profile), encoding="utf-8")
        print(f"Draft written to {output}\nCorrect it, add your preferences, then import it.")
        return 0

    with open_database(settings.database_url)() as session:
        if args.command == "candidates":
            for candidate in list_candidates(session):
                print(f"{candidate.slug}\t{candidate.name}")
            return 0
        if args.command == "import":
            data = profile_from_yaml(args.profile.read_text(encoding="utf-8"))
            ws = CandidateWorkspace.import_profile(
                session, data, settings, confirm_facts=args.confirm_facts
            )
            if args.resume:
                document = ws.add_document("resume", args.resume.name, args.resume.read_bytes())
                choose_resume(ws, document)
            evaluate_jobs(ws)
            session.commit()
            waiting = len(ws.facts("unverified"))
            print(f"Imported {data.name} ({data.slug}): {len(ws.facts())} facts.")
            if waiting:
                print(f"{waiting} facts await confirmation and do not count towards matches yet.")
            return 0

        ws = CandidateWorkspace.open(session, args.candidate, settings)
        if args.command == "discover":
            with make_client() as client:
                sources = configured_sources(
                    ws.profile.discovery, client, lambda name: get_secret(settings, name)
                )
                if not sources:
                    print("No sources configured under `discovery:` in the profile.")
                    return 1
                reports = discover(ws, sources)
            for r in reports:
                status = f"failed: {r.error}" if r.error else "ok"
                print(f"{r.label}: {r.found} found, {r.kept} relevant, {r.new} new ({status})")
            return int(all(r.error for r in reports))
        if args.command == "add":
            offline = modes.current() is modes.Mode.OFFLINE
            with nullcontext() if offline else make_client() as client:
                for job, reason in add_links(ws, _collect_links(args.items), client):
                    print(
                        f"#{job.id} {job.title}" + (f"\n   Lead only: {reason}" if reason else "")
                    )
        elif args.command == "evaluate":
            print(f"Evaluated {evaluate_jobs(ws)} jobs.")
        elif args.command == "jobs":
            table = jobs_table(ws).head(args.limit)
            columns = ["ID", "Score", "Confidence", "Recommendation", "Title", "Employer"]
            print(table[columns].to_string(index=False) if len(table) else "No jobs yet.")
        elif args.command == "applied" and args.file:
            report = import_history(ws, args.file.name, args.file.read_bytes())
            print(f"{report.added} recorded, {report.known} already known.")
            print(*report.problems, sep="\n", end="\n" if report.problems else "")
        elif args.command == "applied":
            entry, created = record_external(
                ws, employer=args.employer, title=args.title, location=args.location,
                url=args.url, requisition_id=args.requisition, submitted_on=args.date,
                note=args.note,
            )  # fmt: skip
            print(f"{'Recorded' if created else 'Already known'}: {describe(entry)}")
        elif args.command == "export":
            name = f"{ws.candidate.slug}-{datetime.now():%Y%m%d-%H%M%S}.xlsx"
            output = args.output or settings.exports_dir / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(export_workbook(ws))
            print(output)
        elif args.command == "purge":
            print(f"Deleted {ws.purge_stale_jobs(args.days)} jobs.")
        elif args.command == "kit":
            code = _run_kit(ws, args)
            session.commit()
            return code
        elif args.command == "messages":
            _run_messages(ws, args)
        elif args.command == "followups":
            _run_follow_ups(ws)
        elif args.command == "pause":
            pause(ws, args.reason)
            print("Paused. To continue: careerpilot resume " + ws.candidate.slug)
        elif args.command == "resume":
            resume(ws)
            print(stop_problem(ws) or "Automation may continue.")
        elif args.command == "approve":
            code = _run_approve(ws, args)
            session.commit()
            return code
        elif args.command == "handoff":
            _run_handoff(ws, args)
        elif args.command == "readiness":
            if args.read_forms:
                with make_client() as client:
                    print(f"Read {read_published_forms(ws, client, args.read_forms)} forms.")
            _print_readiness(ws, args.label)
        elif args.command == "interpret":
            provider = _provider(ws, settings)
            if provider is None:
                raise ValueError("No AI provider is set under `ai:` in the profile")
            jobs, clear = interpret_jobs(ws, provider, max(1, args.limit))
            print(f"{clear} unclear requirements judged in {jobs} jobs. Scores are updated.")
        elif args.command == "assess":
            _run_assess(ws, args, settings)
        elif args.command == "run":
            from careerpilot.automation.runner import run

            if ws.profile.authorization.mode == "off":
                print("Automatic applications are turned off in this profile.")
                return 1

            recover_interrupted(ws)
            if reason := stop_problem(ws):
                print(f"{reason}. See `careerpilot resume`.")
                return 1

            def report(step: str, _) -> None:
                waiting = step == "waiting_for_human"
                print(
                    "  Please complete the verification in the browser" if waiting else f"  {step}"
                )

            _print_results(
                run(
                    ws,
                    observe=report,
                    attended=args.attended,
                    provider=_provider(ws, settings),
                )
            )
            record_snapshot(ws, measure(ws))
        elif args.command == "delete":
            if args.confirm is None:
                slug = ws.candidate.slug
                print(
                    f"This permanently erases {ws.candidate.name}: profile, documents, "
                    f"{len(ws.jobs())} jobs and {len(submissions(ws, include_void=True))} entries "
                    "of application history.\nWithout that history, CareerPilot can no longer "
                    "prevent duplicate applications.\n"
                    f"First save a copy:  careerpilot export {slug}\n"
                    f"Then delete:        careerpilot delete {slug} --confirm {slug}"
                )
                return 1
            ws.delete_candidate(confirm=args.confirm)
            print("Candidate erased.")
            return 0
        session.commit()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args, load_settings())
    except ValidationError as error:
        # Input values may be personal data, so report only where the problem is.
        for issue in error.errors():
            print(f"{'.'.join(map(str, issue['loc']))}: {issue['msg']}", file=sys.stderr)
        return 2
    except (NotFound, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
