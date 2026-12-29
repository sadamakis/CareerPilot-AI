"""A pretend employer website on this computer, for the demo and the end-to-end tests.

It records what it receives, so tests can compare that with what was approved. `fault` makes it
misbehave in ways real websites do.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from urllib.parse import unquote_plus

import httpx

from careerpilot.db import Job
from careerpilot.services import evaluate_jobs
from careerpilot.sources.links import posting_from_html
from careerpilot.workspace import CandidateWorkspace

FAULTS = {
    "captcha": "asks for human verification",
    "silent_check": "judges silently whether visitors are human",
    "ambiguous_place": "offers two matching places in a search box",
    "login": "asks for an account",
    "new_question": "has a question the candidate has not answered",
    "letter_required": "requires a cover letter",
    "unavailable": "answers with a server error",
    "down_once": "answers with a server error the second time it is opened",
    "slow": "takes too long to load",
    "upload_error": "refuses uploaded files",
    "reject": "refuses the submitted form",
    "no_confirmation": "accepts the form but shows no confirmation",
    "drop_connection": "accepts the form, then the connection breaks",
}
SLOW_SECONDS = 4

JOB = {
    "title": "Director of Analytics",
    "company": "Example Test Employer",
    "requisition": "REQ-1001",
    "description": """
<p>This is a fictional job on a local test website.</p>
<p>You will lead a team of 10 analysts and have 8 direct reports.</p>
<h3>Requirements</h3>
<ul><li>10+ years of experience in analytics</li>
<li>5+ years of people management experience</li>
<li>Bachelor's degree in a quantitative field</li>
<li>Strong SQL and Python</li></ul>
<h3>Preferred qualifications</h3><ul><li>Tableau</li></ul>
<p>Compensation: $180,000 - $220,000 per year. This is a full-time remote position.</p>
""",
}

_STYLE = """<style>body{font:16px system-ui;max-width:40rem;margin:2rem auto;padding:0 1rem}
label,legend{display:block;margin-top:1rem;font-weight:600}
input:not([type=checkbox]):not([type=radio]),select{width:100%;padding:.5rem;box-sizing:border-box}
label.check,fieldset label{font-weight:400}.trap{position:absolute;left:-9999px}
[role=alert]{color:#a40000}button{margin-top:1.5rem;padding:.6rem 1.2rem}</style>"""

_FORM = """
<h1>Apply: %(title)s</h1>%(errors)s
<form method="post" enctype="multipart/form-data">
<label for="first">First name *</label><input id="first" name="first_name" required>
<label for="last">Last name *</label><input id="last" name="last_name" required>
<label for="email">Email *</label><input id="email" name="email" type="email" required>
<label for="phone">Phone</label><input id="phone" name="phone" type="tel">
<label for="linkedin">LinkedIn profile</label><input id="linkedin" name="linkedin" type="url">
<div class="trap"><label for="fax">Fax</label><input id="fax" name="fax" tabindex="-1"></div>
<label for="auth">Are you legally authorized to work in the United States? *</label>
<select id="auth" name="work_authorization" required>
<option value="">Select...</option><option value="1">Yes</option><option value="0">No</option>
</select>
<fieldset><legend>Will you now or in the future require visa sponsorship? *</legend>
<label><input type="radio" name="sponsorship" value="1" required> Yes</label>
<label><input type="radio" name="sponsorship" value="0"> No</label></fieldset>
<label for="sql">How many years of experience do you have with SQL? *</label>
<input id="sql" name="sql_years" type="number" min="0" required>
%(extra)s
<label for="resume">Resume *</label>
<input id="resume" name="resume" type="file" accept=".pdf,.docx" required>
<span id="upload-note"></span>
<label for="letter">Cover letter</label>
<input id="letter" name="cover_letter" type="file" accept=".pdf,.docx">
<label for="source">How did you hear about this job?</label>
%(source)s
<label for="other">Anything else you would like us to know?</label>
<textarea id="other" name="other"></textarea>
<label class="check"><input type="checkbox" name="certify" required>
I certify that the information provided is true and complete. *</label>
<label class="check"><input type="checkbox" name="marketing" checked>
I agree to receive marketing emails.</label>
<button type="submit">Submit application</button></form>
<script>
const resume = document.getElementById('resume'), note = document.getElementById('upload-note');
resume.addEventListener('change', async () => {
  resume.form.setAttribute('aria-busy', 'true');
  try {
    const answer = await fetch('%(upload)s', {method: 'POST', body: resume.files[0]});
    resume.setAttribute('aria-invalid', String(!answer.ok));
    note.textContent = answer.ok ? 'Uploaded' : 'Upload failed';
  } finally { resume.form.setAttribute('aria-busy', 'false'); }
});
</script>"""

_SOURCE = """<select id="source" name="source"><option value="">Select...</option>
<option>Job board</option></select>"""

# Jobs numbered 300 and up: the form is embedded in another page, files go to a separate host, and
# one dropdown is built from a button.
_FRAME = """<h1>Careers at %(company)s</h1><form><input name="q" aria-label="Search jobs"></form>
<iframe src="%(form)s" title="Application" style="width:100%%;height:60rem;border:0"></iframe>"""
_BUTTON_SOURCE = """<button type="button" role="combobox" id="source" data-placeholder>Select...</button>
<input type="hidden" name="source"><div role="listbox" id="sources" hidden>
<div role="option">Job board</div><div role="option">Employee referral</div></div>
<script>{
  const button = document.getElementById('source'), list = document.getElementById('sources');
  button.addEventListener('click', () => { list.hidden = !list.hidden; });
  button.addEventListener('keydown', e => { if (e.key === 'Escape') list.hidden = true; });
  list.querySelectorAll('[role=option]').forEach(o => o.addEventListener('click', () => {
    button.textContent = o.textContent; button.removeAttribute('data-placeholder');
    document.querySelector('[type=hidden][name=source]').value = o.textContent; list.hidden = true;
  }));
}</script>"""

# Jobs numbered 400 and up: the server stores each page before it shows the next one.
_SAVED_PAGES = {
    1: """<label for="first">First name *</label><input id="first" name="first_name" required>
<label for="last">Last name *</label><input id="last" name="last_name" required>
<label for="email">Email *</label><input id="email" name="email" type="email" required>""",
    2: """<label for="auth">Are you legally authorized to work in the United States? *</label>
<select id="auth" name="work_authorization" required>
<option value="">Select...</option><option value="1">Yes</option><option value="0">No</option>
</select>""",
    3: """<label for="resume">Resume *</label>
<input id="resume" name="resume" type="file" accept=".pdf,.docx" required>
<label class="check"><input type="checkbox" name="certify" required>
I certify that the information provided is true and complete. *</label>""",
}
_SAVED_REQUIRED = ("first_name", "last_name", "email", "work_authorization", "resume", "certify")

# Jobs numbered 200 and up: several pages, custom controls and questions that appear later.
_LONG_FORM = """
<h1>Apply: %(title)s</h1>%(errors)s
<form method="post" enctype="multipart/form-data">
<section>
<h2>About you</h2>
<label for="first">First name *</label><input id="first" name="first_name" required>
<label for="last">Last name *</label><input id="last" name="last_name" required>
<label for="email">Email *</label><input id="email" name="email" type="email" required>
<div class="combo" data-search="/places"><label for="place">Location *</label><div class="shown"></div>
<input id="place" role="combobox" aria-required="true" autocomplete="off">
<input type="hidden" name="location"><div role="listbox" hidden></div></div>
<div class="combo" data-options="Canada|United States of America|Mexico">
<label for="c-in">Country of residence *</label><div class="shown"></div>
<input id="c-in" role="combobox" aria-required="true" autocomplete="off">
<input type="hidden" name="country"><div role="listbox" hidden></div></div>
<button type="button" class="next">Next</button>
</section>
<section hidden>
<h2>Questions</h2>
<label for="auth">Are you legally authorized to work in the United States? *</label>
<select id="auth" name="work_authorization" required>
<option value="">Select...</option><option value="1">Yes</option><option value="0">No</option>
</select>
<fieldset><legend>Which of these languages do you speak fluently? *</legend>
<label><input type="checkbox" name="languages" value="en"> English</label>
<label><input type="checkbox" name="languages" value="fr"> French</label>
<label><input type="checkbox" name="languages" value="es"> Spanish</label></fieldset>
<label for="source">How did you hear about this job? *</label>
<select id="source" name="source" required><option value="">Select...</option>
<option>Employee referral</option><option>Other</option></select>
<div id="more" hidden><label for="detail">Please say where you heard about this job *</label>
<input id="detail" name="source_detail"></div>
%(extra)s
<button type="button" class="next">Next</button>
</section>
<section hidden>
<h2>Documents</h2>
<div role="group" aria-labelledby="cv-label"><div id="cv-label">Resume/CV *</div>
<label for="resume">Attach</label>
<input id="resume" name="resume" type="file" accept=".pdf,.docx" required></div>
<label class="check"><input type="checkbox" name="certify" required>
I certify that the information provided is true and complete. *</label>
<button type="submit">Submit application</button>
</section></form>
<script>
const source = document.getElementById('source'), more = document.getElementById('more');
source.addEventListener('change', () => {
  more.hidden = source.value !== 'Other';
  document.getElementById('detail').required = !more.hidden;
});
document.querySelectorAll('.combo').forEach(combo => {
  const input = combo.querySelector('[role=combobox]'), list = combo.querySelector('[role=listbox]');
  const show = names => {
    list.replaceChildren(...names.map(name => {
      const option = document.createElement('div');
      option.setAttribute('role', 'option'); option.textContent = name;
      option.addEventListener('mousedown', e => e.preventDefault());
      option.addEventListener('click', () => {
        combo.querySelector('[type=hidden]').value = name;
        const value = document.createElement('div');
        value.className = 'select__single-value'; value.textContent = name;
        combo.querySelector('.shown').replaceChildren(value);
        input.value = ''; list.hidden = true;
      });
      return option;
    }));
    list.hidden = !names.length;
  };
  input.addEventListener('click', () => {
    if (combo.dataset.options) show(combo.dataset.options.split('|'));
  });
  input.addEventListener('input', async () => {
    if (!combo.dataset.search || input.value.length < 3) return;
    show(await (await fetch(combo.dataset.search + '?q=' + encodeURIComponent(input.value))).json());
  });
  input.addEventListener('keydown', e => { if (e.key === 'Escape') { list.hidden = true; input.value = ''; } });
});
document.querySelectorAll('.next').forEach(button => button.addEventListener('click', () => {
  const page = button.closest('section');
  const fields = [...page.querySelectorAll('input:not([type=hidden]),select')];
  const chosen = [...page.querySelectorAll('.combo')].every(c => c.querySelector('[type=hidden]').value);
  if (!chosen || !fields.every(f => f.reportValidity())) return;
  page.hidden = true; page.nextElementSibling.hidden = false;
}));
</script>"""
PLACES = ("Tampa, Florida, United States", "Tampa, Kansas, United States", "Tampico, Mexico")

_LONG_REQUIRED = ("first_name", "last_name", "email", "location", "country", "work_authorization",
                  "languages", "source", "resume", "certify")  # fmt: skip
_REQUIRED = ("first_name", "last_name", "email", "work_authorization", "sponsorship", "sql_years",
             "resume", "certify")  # fmt: skip


@dataclass
class Received:
    fields: dict[str, str] = field(default_factory=dict)
    # field name -> (filename, sha256)
    files: dict[str, tuple[str, str]] = field(default_factory=dict)
    job: int = 0


def _parse_multipart(body: bytes, content_type: str) -> Received:
    boundary = re.search(r"boundary=([^;]+)", content_type)[1].strip('"').encode()
    received = Received()
    for part in body.split(b"--" + boundary)[1:-1]:
        headers, _, content = part.removeprefix(b"\r\n").partition(b"\r\n\r\n")
        content = content.removesuffix(b"\r\n")
        name = re.search(rb'[; ]name="([^"]*)"', headers)[1].decode()
        filename = re.search(rb'filename="([^"]*)"', headers)
        if filename is None:
            value = content.decode()
            earlier = received.fields.get(name)
            received.fields[name] = f"{earlier},{value}" if earlier else value
        elif filename[1]:
            received.files[name] = (filename[1].decode(), hashlib.sha256(content).hexdigest())
    return received


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_) -> None:
        pass  # Requests contain candidate details.

    @property
    def _number(self) -> int:
        """The job this request is about. File uploads only say which page they come from."""
        for text in (self.path, self.headers.get("Referer", "")):
            if match := re.search(r"/jobs/(\d+)", text):
                return int(match[1])
        return 0

    @property
    def _job(self) -> dict:
        return self.server.postings.get(self._number, JOB)

    @property
    def _fault(self) -> str | None:
        return self.server.faults.get(self._number, self.server.fault)

    def _send(self, body: str, status: int = 200, content_type: str = "text/html") -> None:
        if content_type == "text/html":
            body = f"<!doctype html><html lang=en><meta charset=utf-8>{_STYLE}<body>{body}"
        page = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def _form(self, errors: list[str] | None = None) -> str:
        extra = {
            "new_question": '<label for="product">Which of our products do you use most? *</label>'
            '<input id="product" name="product" required>',
            "captcha": '<div class="g-recaptcha" data-sitekey="test">'
            '<button type="button" id="human">I am not a robot</button>'
            '<textarea name="g-recaptcha-response" hidden></textarea></div>'
            "<script>document.getElementById('human').addEventListener('click', () => {"
            "document.querySelector('[name=g-recaptcha-response]').value = 'passed'});</script>",
            "silent_check": '<div class="g-recaptcha" data-sitekey="test" data-size="invisible"></div>',
            "login": '<label for="pw">Password *</label><input id="pw" type="password" name="pw">',
        }.get(self._fault, "")
        shown = "".join(f"<li>{escape(e)}</li>" for e in errors or [])
        notice = f"<ul role=alert data-application-rejected>{shown}</ul>" if shown else ""
        page = _LONG_FORM if self._long else _FORM
        if self._fault == "letter_required":
            page = page.replace(
                'Cover letter</label>\n<input id="letter"',
                'Cover letter *</label>\n<input required id="letter"',
            )
        framed = self.path.startswith("/jobs/3")
        return page % {
            "title": escape(self._job["title"]),
            "extra": extra,
            "errors": notice,
            "source": _BUTTON_SOURCE if framed else _SOURCE,
            "upload": self.server.storage_url if framed else "/upload",
        }

    def _saved_page(self, number: int, draft: int) -> str:
        job = self.path.split("/")[2]
        last = number == max(_SAVED_PAGES)
        action = f"submit/{draft}" if last else f"save/{number}/{draft}"
        button = "Submit application" if last else "Save and continue"
        extra = ""
        if self._fault == "new_question" and number == 2:
            extra = '<label for="p">Which of our products do you use most? *</label>'
            extra += '<input id="p" name="product" required>'
        return (
            f"<h1>Apply: {escape(self._job['title'])}</h1><form method=post "
            f'enctype="multipart/form-data" action="/jobs/{job}/{action}">'
            f"{_SAVED_PAGES[number]}{extra}<button type=submit>{button}</button></form>"
        )

    def _redirect(self, path: str) -> None:
        self.send_response(303)
        self.send_header("Location", path)
        self.send_header("Content-Length", "0")
        self.end_headers()

    @property
    def _long(self) -> bool:
        return self.path.startswith("/jobs/2")

    def do_GET(self) -> None:
        fault = self._fault
        if re.fullmatch(r"/jobs/\d+/apply", self.path):
            with self.server.lock:
                self.server.opened[self._number] += 1
            if fault == "down_once" and self.server.opened[self._number] == 2:
                fault = "unavailable"
        if fault == "unavailable":
            return self._send("Temporarily unavailable", 503)
        if fault == "slow":
            time.sleep(SLOW_SECONDS)
        if self.path.startswith("/places?q="):
            place = unquote_plus(self.path.partition("=")[2]).lower()
            names = [p for p in PLACES if place in p.lower()]
            if fault == "ambiguous_place":
                names += ["Tampa Bay, Florida, United States"]
            return self._send(json.dumps(names), content_type="application/json")
        if match := re.fullmatch(r"/feeds/(\w+)", self.path):
            jobs = [
                {"number": number, **posting}
                for number, posting in self.server.postings.items()
                if posting["employer"] == match[1]
            ]
            return self._send(json.dumps(jobs), content_type="application/json")
        if match := re.fullmatch(r"(/jobs/3\d+)/apply", self.path):
            names = {"company": escape(self._job["company"]), "form": f"{match[1]}/form"}
            return self._send(_FRAME % names)
        if re.fullmatch(r"/jobs/4\d+/apply", self.path):
            return self._send(self._saved_page(1, 0))
        if match := re.fullmatch(r"/jobs/4\d+/draft/(\d+)/(\d)", self.path):
            return self._send(self._saved_page(int(match[2]), int(match[1])))
        if re.fullmatch(r"/jobs/\d+/(apply|form)", self.path):
            return self._send(self._form())
        if re.fullmatch(r"/jobs/\d+", self.path):
            data = {
                "@type": "JobPosting",
                "title": self._job["title"],
                "description": self._job["description"],
                "identifier": {"@type": "PropertyValue", "value": self._job["requisition"]},
                "hiringOrganization": {"name": self._job["company"]},
                "jobLocationType": "TELECOMMUTE",
                "jobLocation": {"address": {"addressCountry": "United States"}},
                "employmentType": "FULL_TIME",
            }
            script = f'<script type="application/ld+json">{json.dumps(data)}</script>'
            link = f'<p><a href="{self.path}/apply">Apply</a></p>'
            job = self._job
            return self._send(f"{script}<h1>{job['title']}</h1>{job['description']}{link}")
        if match := re.fullmatch(r"/received/(TEST-\d+)", self.path):
            return self._send(
                "<h1>Thank you</h1><p data-application-reference>Application received. "
                f"Reference {match[1]}</p>"
            )
        return self._send("Not found", 404)

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        fault = self._fault
        if self.path == "/upload":
            return self._send("", 500 if fault == "upload_error" else 200)
        received = _parse_multipart(body, self.headers["Content-Type"])
        received.job = self._number
        if match := re.fullmatch(r"(/jobs/4\d+)/save/(\d)/(\d+)", self.path):
            with self.server.lock:
                draft = int(match[3])
                if not draft:
                    self.server.drafts.append(Received())
                    draft = len(self.server.drafts)
                self.server.drafts[draft - 1].fields |= received.fields
            return self._redirect(f"{match[1]}/draft/{draft}/{int(match[2]) + 1}")
        required = _LONG_REQUIRED if self._long else _REQUIRED
        if match := re.fullmatch(r"/jobs/4\d+/submit/(\d+)", self.path):
            required = _SAVED_REQUIRED
            received.fields = self.server.drafts[int(match[1]) - 1].fields | received.fields
        present = {k for k, v in received.fields.items() if v} | set(received.files)
        errors = [f"{name} is required" for name in required if name not in present]
        if fault == "captcha" and "g-recaptcha-response" not in present:
            errors.append("The human verification is missing")
        if fault == "reject":
            errors.append("The phone number is not valid")
        if errors:
            return self._send(self._form(errors), 422)
        with self.server.lock:
            self.server.received.append(received)
            reference = f"TEST-{len(self.server.received):04d}"
        if fault == "drop_connection":
            self.close_connection = True
            return None
        if fault == "no_confirmation":
            return self._send(f"<h1>{escape(self._job['company'])}</h1>")
        return self._redirect(f"/received/{reference}")


class _Storage(BaseHTTPRequestHandler):
    """A separate host that only takes files, as large recruitment platforms use."""

    def log_message(self, *_) -> None:
        pass

    def _answer(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self) -> None:
        self._answer(204)

    def do_POST(self) -> None:
        content = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.stored.append(hashlib.sha256(content).hexdigest())
        self._answer(200)


class _LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        # The standard version asks the network for this computer's name, which is slow and leaves
        # the computer.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class LocalSite(_LocalServer):
    request_queue_size = 128  # Browsers open spare connections; the default of 5 can fill up.

    def __init__(self, port: int = 0, fault: str | None = None):
        super().__init__(("127.0.0.1", port), _Handler)
        self.fault = fault
        # For several employers at once, by job number: see market.py.
        self.postings: dict[int, dict] = {}
        self.faults: dict[int, str] = {}
        self.opened: Counter[int] = Counter()
        self.received: list[Received] = []
        self.drafts: list[Received] = []
        # Another address of this computer, so the browser treats it as another host.
        self.storage = _LocalServer(("127.0.0.2", 0), _Storage)
        self.storage.stored = []
        self.storage_url = f"http://127.0.0.2:{self.storage.server_port}/files"
        self.lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address) -> None:
        pass  # Broken connections are expected here.

    def __enter__(self) -> LocalSite:
        for server in (self, self.storage):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        for server in (self, self.storage):
            server.shutdown()
            server.server_close()


def import_test_job(ws: CandidateWorkspace, site: LocalSite, number: int = 101) -> Job:
    """Read the test job the way an employer's page is read.

    The normal client refuses addresses on this computer, so this uses its own request.
    """
    url = f"{site.url}/jobs/{number}"
    posting = posting_from_html(url, httpx.get(url, trust_env=False).text)
    job, _ = ws.save_job(
        posting.model_copy(update={"platform": "testsite", "apply_url": f"{url}/apply"})
    )
    evaluate_jobs(ws, [job])
    ws.session.commit()
    return job
