"""Reading, planning, filling and checking an application form.

Reading is generic: it uses labels and standard HTML controls, not one site's layout. Planning is
deterministic and only uses confirmed facts. A question no rule can answer stays unanswered, which
sends the application to the candidate. That is also where AI could later propose an answer.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from careerpilot.answers import (
    Answer,
    JobContext,
    find_answer,
    is_demographic,
    is_demographic_answer,
    plain_words,
)
from careerpilot.db import Document, Fact
from careerpilot.packages import (
    PackageAnswer,
    PackageContent,
    PackageDeclaration,
    PackageDocument,
    upload_kind,
)
from careerpilot.places import country_names, state_names
from careerpilot.policy import FormField, FormReport
from careerpilot.workspace import CandidateWorkspace

# A form can be on the page itself or in a page embedded in it.
Window = Page | Frame

# --- Reading ----------------------------------------------------------------------------

# Every field gets a key that survives re-reading, because many real forms have unnamed inputs.
_READ = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const textOf = node => {
    if (!node) return '';
    const copy = node.cloneNode(true);
    copy.querySelectorAll('input,select,textarea,button,script,style,[role=listbox]')
      .forEach(n => n.remove());
    return clean(copy.textContent);
  };
  const byIds = ids => clean((ids || '').split(/\s+/).filter(Boolean)
    .map(id => textOf(document.getElementById(id))).join(' '));
  const labelOf = el => textOf(el.labels && el.labels[0]) || byIds(el.getAttribute('aria-labelledby'))
    || clean(el.getAttribute('aria-label')) || clean(el.placeholder);
  const groupLabel = el => {
    const group = el.closest('fieldset, [role=group], [role=radiogroup]');
    return group ? textOf(group.querySelector('legend')) || byIds(group.getAttribute('aria-labelledby'))
      || clean(group.getAttribute('aria-label')) : '';
  };
  const visible = el => el.checkVisibility({opacityProperty: true, visibilityProperty: true})
    && el.getBoundingClientRect().width > 1 && el.getBoundingClientRect().right > 0;
  const controls = f => [...f.elements].filter(e => ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.tagName)
    && !['hidden', 'submit', 'button', 'image', 'reset'].includes(e.type) && !e.disabled
    && e.getAttribute('aria-hidden') !== 'true');
  const form = document.querySelector('form[data-cp-form]')
    || [...document.forms].sort((a, b) => controls(b).length - controls(a).length)[0];
  const invisibleCheck = !!document.querySelector(
    '[data-sitekey][data-size=invisible], iframe[src*="captcha" i][src*="size=invisible"], .grecaptcha-badge');
  // Only a check on this page: longer forms may show it later.
  const challenge = [...document.querySelectorAll(
    '[data-sitekey], iframe[src*="captcha" i], .g-recaptcha, .h-captcha, .cf-turnstile')]
    .some(e => e.checkVisibility());
  const human = invisibleCheck ? 'invisible' : challenge ? 'challenge' : 'none';
  if (!form || !controls(form).length) return {found: false, human, login: false};
  form.setAttribute('data-cp-form', '');

  const fields = [], unsupported = [], hidden = [], seen = new Map();
  let login = false;
  const all = controls(form);
  for (const el of all) {
    if (el.type === 'password') { login = true; continue; }
    const peers = el.name && el.type === 'checkbox'
      ? all.filter(e => e.type === 'checkbox' && e.name === el.name).length : 1;
    const group = el.type === 'radio' || peers > 1;
    let label = group ? groupLabel(el) || labelOf(el) : labelOf(el);
    if (el.type === 'file' && (!label || /^(attach|upload|choose|browse|select)\b/i.test(label)))
      label = groupLabel(el) || label;
    const required = el.required || el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(label);
    label = clean(label.replace(/\*\s*$/, ''));
    // "I acknowledge" means nothing without the heading that says what.
    if (el.type === 'checkbox' && !group) {
      const about = clean(groupLabel(el).replace(/\*\s*$/, ''));
      if (about && about !== label) label = `${about}: ${label}`;
    }
    const key = el.dataset.cpKey
      || (el.name || el.id || label.toLowerCase().replace(/\W+/g, '-').slice(0, 60)).replace(/["\\]/g, '');
    // Invisible fields are traps for bots, not in use, or on a later page.
    // File inputs are often hidden by design.
    if (el.type !== 'file' && !visible(el)) {
      if (required) hidden.push([key, label || key]);
      continue;
    }
    if (el.type === 'file' && !visible(el) && !(el.labels[0] && visible(el.labels[0]))
        && !(el.parentElement && visible(el.parentElement))) {
      if (required) hidden.push([key, label || key]);
      continue;
    }
    if (group && seen.has(key)) {
      const known = seen.get(key);
      el.dataset.cpKey = key; el.dataset.cpKind = known.kind;
      known.options.push(labelOf(el));
      known.required ||= required;
      known.prefilled ||= el.checked;
      continue;
    }
    if (!key || !label || seen.has(key)) {
      unsupported.push(label || key || 'Unnamed field');
      continue;
    }
    const kind = (el.multiple && el.type !== 'file') || peers > 1 ? 'multiselect'
      : el.getAttribute('role') === 'combobox' ? 'lookup'
      : el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'text'
      : ['checkbox', 'radio', 'file'].includes(el.type) ? el.type : 'text';
    el.dataset.cpKey = key; el.dataset.cpKind = kind;
    const item = {
      name: key, label, kind, required,
      options: el.tagName === 'SELECT' ? [...el.options].filter(o => o.value).map(o => clean(o.label))
        : group ? [labelOf(el)] : [],
      prefilled: ['checkbox', 'radio'].includes(el.type) ? el.checked : kind !== 'file' && !!el.value,
      accept: clean(el.accept),
    };
    seen.set(key, item);
    fields.push(item);
  }
  // Dropdowns built from a button instead of an input.
  form.querySelectorAll('[role="combobox"]:not(input):not(select)').forEach(el => {
    if (!visible(el)) return;
    const raw = labelOf(el), label = clean(raw.replace(/\*\s*$/, ''));
    const key = el.dataset.cpKey
      || (el.id || label.toLowerCase().replace(/\W+/g, '-').slice(0, 60)).replace(/["\\]/g, '');
    if (!key || !label || seen.has(key)) { unsupported.push(label || 'Custom control'); return; }
    el.dataset.cpKey = key; el.dataset.cpKind = 'lookup';
    const text = clean(el.textContent);
    const item = {name: key, label, kind: 'lookup', options: [], accept: '',
      required: el.getAttribute('aria-required') === 'true' || /\*\s*$/.test(raw),
      prefilled: !!text && !el.hasAttribute('data-placeholder') && !/^(please )?(select|choose)\b/i.test(text)};
    seen.set(key, item);
    fields.push(item);
  });
  form.querySelectorAll('[contenteditable="true"]')
    .forEach(el => { if (visible(el)) unsupported.push(labelOf(el) || 'Custom control'); });
  const buttons = [...document.querySelectorAll('button, input[type=submit], input[type=button]')]
    .filter(b => (b.form === form || form.contains(b)) && visible(b) && !b.disabled);
  const says = b => clean(b.textContent || b.value);
  const next = buttons.filter(b => /^(next|continue|save (and|&) continue)\b/i.test(says(b)));
  const submit = buttons.filter(b => b.type === 'submit' && !next.includes(b));
  form.querySelectorAll('[data-cp-next],[data-cp-submit]').forEach(b => {
    b.removeAttribute('data-cp-next'); b.removeAttribute('data-cp-submit'); });
  if (next.length === 1) next[0].setAttribute('data-cp-next', '');
  if (submit.length === 1) submit[0].setAttribute('data-cp-submit', '');
  return {found: true, human, login, fields, unsupported, hidden, action: form.action,
    next: next.length, submit: submit.length};
}
"""

_VALUES = r"""
async () => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  // Custom dropdowns show the choice next to an empty input.
  const shown = el => {
    if (el.tagName !== 'INPUT') {
      const text = clean(el.textContent);
      return el.hasAttribute('data-placeholder') || /^(please )?(select|choose)\b/i.test(text) ? '' : text;
    }
    if (el.value) return clean(el.value);
    for (let box = el.parentElement, n = 0; box && n < 5; box = box.parentElement, n++) {
      const value = box.querySelector('[class*="single-value" i], [data-selected-value]');
      if (value) return clean(value.textContent);
    }
    return '';
  };
  const values = {};
  const form = document.querySelector('[data-cp-form]');
  for (const el of new Set([...form.elements, ...form.querySelectorAll('[data-cp-key]')])) {
    const key = el.dataset.cpKey, kind = el.dataset.cpKind;
    if (!key) continue;
    if (kind === 'multiselect') {
      values[key] ??= [];
      if (el.tagName === 'SELECT') values[key] = [...el.selectedOptions].map(o => clean(o.label));
      else if (el.checked) values[key].push(clean(el.labels[0]?.textContent));
    } else if (kind === 'checkbox') values[key] = el.checked;
    else if (kind === 'radio') {
      values[key] ??= '';
      if (el.checked) values[key] = clean(el.labels[0]?.textContent);
    } else if (kind === 'lookup') values[key] = shown(el);
    else if (kind === 'select') values[key] = el.value ? clean(el.selectedOptions[0].label) : '';
    else if (kind === 'file') {
      if (!el.files.length) { values[key] = ''; continue; }
      const hash = await crypto.subtle.digest('SHA-256', await el.files[0].arrayBuffer());
      values[key] = [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, '0')).join('');
    } else values[key] = el.value;
  }
  return values;
}
"""

_ERRORS = r"""
() => {
  const form = document.querySelector('[data-cp-form]');
  const seen = e => e.checkVisibility();
  const bad = e => e.getAttribute('aria-invalid') === 'true';
  const inputs = [...form.elements];
  const name = e => e.dataset.cpKey || e.name || e.id;
  return {
    upload: inputs.filter(e => e.type === 'file' && bad(e)).map(name),
    other: [
      ...inputs.filter(e => seen(e) && ((e.type !== 'file' && bad(e))
        || (e.willValidate && !e.checkValidity()))).map(name),
      ...[...document.querySelectorAll('[role=alert]')].filter(e => seen(e) && e.textContent.trim())
        .map(e => e.textContent.trim()),
    ],
  };
}
"""

_DECLARATION = re.compile(
    r"\b(certify|agree|acknowledge|consent|declare|attest|authori[sz]e|confirm that|terms)\b", re.I
)


def read_form(page: Window) -> FormReport:
    """Describe the page of the form that is visible now, without filling anything in."""
    raw = page.evaluate(_READ)
    if not raw["found"]:
        problems = [] if raw["human"] != "none" else ["No application form was found"]
        return FormReport(human_verification=raw["human"], unsupported_fields=problems)
    return FormReport(
        fields=[FormField(**f) for f in raw["fields"]],
        unsupported_fields=raw["unsupported"],
        requires_account=raw["login"],
        human_verification=raw["human"],
        action=raw["action"],
        hidden_required=dict(raw["hidden"]),
        last_page=raw["submit"] == 1 and raw["next"] == 0,
        has_next=raw["next"] == 1,
    )


def _control(page: Window, name: str) -> Locator:
    return page.locator(f'[data-cp-form] [data-cp-key="{name}"]')


OPTIONS = "[role=listbox] [role=option]:visible"


def list_options(page: Window, item: FormField) -> list[str]:
    """What a custom dropdown offers when opened. Empty for boxes that search as you type."""
    control = _control(page, item.name)
    control.click()
    options = page.locator(OPTIONS)
    try:
        options.first.wait_for(timeout=700)
        found = [" ".join(o.split()) for o in options.all_inner_texts()]
    except PlaywrightTimeout:
        found = []
    control.press("Escape")
    return found


NO_CONTEXT = JobContext()

# --- Planning ---------------------------------------------------------------------------


@dataclass
class Plan:
    form: FormReport
    answers: list[PackageAnswer] = field(default_factory=list)
    declarations: list[PackageDeclaration] = field(default_factory=list)
    # Which document each upload field needs: field name -> "resume" or "cover_letter".
    uploads: dict[str, str] = field(default_factory=dict)
    documents: list[PackageDocument] = field(default_factory=list)


def plan_answers(
    form: FormReport,
    facts: list[Fact],
    context: JobContext = NO_CONTEXT,
    interpret: Callable[[FormField], Answer | None] | None = None,
    *,
    manual_kit: bool = False,
) -> Plan:
    """Match each field to a confirmed fact. `facts` must contain verified facts only.

    `interpret` is asked about required questions that no rule can answer.
    """
    form = form.model_copy(deep=True)
    demographic_ids = {
        f.id for f in facts if f.kind == "answer" and is_demographic_answer(f.content)
    }
    demographic_questions = {
        plain_words(f.content.get("question") or "")
        for f in facts if f.id in demographic_ids and f.content.get("question")
    }
    plan = Plan(form)
    for item in form.fields:
        # A value the site filled in would be a statement by the candidate, so it needs an answer.
        needed = item.required or (item.prefilled and item.kind != "checkbox")
        if item.kind == "file":
            if kind := upload_kind(item.label):
                plan.uploads[item.name] = kind
            elif needed:
                form.unanswered_questions.append(item.label)
            continue
        if not manual_kit and (
            is_demographic(item.label) or plain_words(item.label) in demographic_questions
        ):
            if needed:
                form.unanswered_questions.append(item.label)
            continue
        if item.kind == "checkbox" and _DECLARATION.search(item.label):
            if needed:
                form.declarations.append(item.label)
                plan.declarations.append(PackageDeclaration(field=item.name, text=item.label))
            continue

        found = find_answer(item, facts, context)
        if found and not manual_kit and demographic_ids.intersection(found.fact_ids):
            if needed:
                form.unanswered_questions.append(item.label)
            continue
        if found is None and needed and interpret:
            found = interpret(item)
            if found and not manual_kit and demographic_ids.intersection(found.fact_ids):
                found = None
        if found:
            plan.answers.append(
                PackageAnswer(
                    field=item.name,
                    question=item.label,
                    answer="; ".join(found.values),
                    fact_ids=list(found.fact_ids),
                    choices=list(found.values) if item.kind == "multiselect" else [],
                    date_format=found.date_format,
                    source=found.source,
                )
            )
        elif needed:
            form.unanswered_questions.append(item.label)
    return plan


# --- Filling and checking ---------------------------------------------------------------


Value = str | bool | list[str]


def expected_values(content: PackageContent | Plan) -> dict[str, Value]:
    """What every field must contain, including those that must stay empty."""
    kinds = {f.name: f.kind for f in content.form.fields}
    empty: dict[str, Value] = {"checkbox": False, "multiselect": []}
    values: dict[str, Value] = {n: empty.get(k, "") for n, k in kinds.items()}
    for a in content.answers:
        kind = kinds.get(a.field)
        if kind == "checkbox":
            values[a.field] = plain_words(a.answer) == "yes"
        else:
            values[a.field] = a.choices if kind == "multiselect" else a.answer
    values |= {d.field: True for d in content.declarations}
    values |= {d.field: d.sha256 for d in content.documents if d.field}
    return values


def document_bytes(ws: CandidateWorkspace, item: PackageDocument) -> bytes:
    content = ws.file_of(ws.get(Document, item.document_id)).read_bytes()
    if hashlib.sha256(content).hexdigest() != item.sha256:
        raise ValueError("A document has changed since it was approved")
    return content


class CannotFill(Exception):
    """A field does not offer the answer."""


def _matches_place(option: str, value: str) -> bool:
    """Is "Tampa, Florida, United States" what "Tampa, FL, United States" means?"""
    words = set(plain_words(option).split())
    return all(
        any(
            set(plain_words(name).split()) <= words
            for name in {part, *state_names(part), *country_names(part)}
        )
        for part in (p.strip() for p in value.split(","))
        if part
    )


def _choose(page: Window, item: FormField, value: str) -> str:
    """Pick an entry in a custom dropdown or search box. Returns the text of what was picked."""
    control = _control(page, item.name)
    control.click()
    options = page.locator(OPTIONS)
    if not item.options:
        control.press_sequentially(value.split(",")[0], delay=20)
    options.first.wait_for()
    offered = [" ".join(o.split()) for o in options.all_inner_texts()]
    same = [i for i, o in enumerate(offered) if o == value]
    if not same and not item.options:
        same = [i for i, o in enumerate(offered) if _matches_place(o, value)]
    if len(same) != 1:
        control.press("Escape")
        raise CannotFill(f"{item.label}: no single matching entry")
    options.nth(same[0]).click()
    return offered[same[0]]


def fill_fields(
    page: Window,
    ws: CandidateWorkspace,
    fields: list[FormField],
    values: dict[str, Value],
    documents: dict[str, PackageDocument],
) -> dict[str, str]:
    """Fill in these fields. Returns the entries picked in search boxes."""
    picked = {}
    for item in fields:
        control, value = _control(page, item.name), values[item.name]
        if item.kind == "checkbox":
            # Also clears boxes the site ticked in advance, such as marketing consent.
            control.set_checked(bool(value))
        elif item.kind == "multiselect":
            if control.first.evaluate("e => e.tagName") == "SELECT":
                control.select_option(label=value)
            else:
                for number, option in enumerate(item.options):
                    control.nth(number).set_checked(option in value)
        elif not value:
            continue
        elif item.kind == "file":
            document = documents[item.name]
            control.set_input_files(
                {
                    "name": document.filename,
                    "mimeType": "application/octet-stream",
                    "buffer": document_bytes(ws, document),
                }
            )
        elif item.kind == "lookup":
            picked[item.name] = _choose(page, item, value)
        elif item.kind == "select":
            control.select_option(label=value)
        elif item.kind == "radio":
            control.nth(item.options.index(value)).check()
        else:
            control.fill(value)
    # Sites that upload immediately mark the form as busy meanwhile.
    page.wait_for_function("() => !document.querySelector('[aria-busy=true]')")
    return picked


def form_errors(page: Window) -> tuple[list[str], list[str]]:
    """(upload fields the site refused, other problems shown on the page)."""
    errors = page.evaluate(_ERRORS)
    return errors["upload"], errors["other"]


def differences(
    page: Window, values: dict[str, Value], fields: list[FormField], *, everything: bool = False
) -> list[str]:
    """Fields whose value in the browser is not exactly what was approved.

    With `everything`, also fields that are filled in although they were never approved.
    """
    actual = page.evaluate(_VALUES)
    wrong = [f.name for f in fields if f.name in actual and actual[f.name] != values[f.name]]
    if everything:
        wrong += [name for name, value in actual.items() if value and name not in values]
    return wrong


def next_page(page: Window, before: FormReport, timeout: int) -> FormReport | None:
    """Go to the next page of the form. None if the form does not move on."""
    page.locator("[data-cp-form] [data-cp-next]").click()
    shown = [f.name for f in before.fields]
    for _ in range(max(1, min(timeout, 5_000) // 100)):
        page.wait_for_timeout(100)
        try:
            now = read_form(page)
        except PlaywrightError as error:
            if re.search(r"context was destroyed|navigat", str(error)):
                continue  # The next page is a new document and is still loading.
            raise
        if [f.name for f in now.fields] != shown and (now.fields or now.last_page):
            return now
    return None
