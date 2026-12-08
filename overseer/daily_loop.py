"""
overseer/daily_loop.py — the 21-day loop (P4)

Built so far: Read, fact extraction, Map the Chain, Forecast, Watch Clocks,
and Act or Ask. Conflict checking between facts comes later.

Resume safety (Rule 6): every write is either repeatable or part of one
transaction, and each model reply is saved before it is acted on.
"""
import json
import os
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from filelock import FileLock, Timeout

from overseer import reader
from overseer.approvals import propose, withdraw
from overseer.clocks import (compute_clocks, current_energization, extension_request,
                             refresh_clocks, sim_date)
from overseer.db import DB_PATH, get_conn
from overseer.forecast import vendor_forecasts
from overseer.outbox import dispatch_pending
from overseer.projects import job_instruction, job_project, job_steps, write_report
from overseer.planner import (build_prompt, injection_warnings, recipient_for,
                              validate)
from overseer.scenario import DAYS, ENERGIZATION_CHANGES, EVENTS
from overseer.specialists import build_prompt as specialist_prompt
from overseer.specialists import check_schedule, parse_reply, save_facts
from overseer.vectors import get_collections
from overseer.xray import analyse, capacity_question, find_links, build_graph, shared_suppliers


class AlreadyRunning(Exception):
    """Another process is running jobs against this database."""


@contextmanager
def job_lock():
    """One runner per database. The OS releases the lock if the process is killed."""
    path = os.getenv("OVERSEER_DB", str(DB_PATH)) + ".lock"
    lock = FileLock(path, timeout=0)
    try:
        lock.acquire()
    except Timeout:
        raise AlreadyRunning(path) from None
    try:
        yield
    finally:
        lock.release()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write(*statements):
    """Run statements in one transaction."""
    conn = get_conn()
    with conn:
        for sql, args in statements:
            conn.execute(sql, args)
    conn.close()


def _query(sql, *args) -> list:
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return rows


def create_job(job_id: str, seed: int, project_id: str = None, load_scenario: bool = False):
    """
    Add the job. Safe to repeat.
    load_scenario=True loads the fixed demo events (used by --demo and tests only).
    Real projects start empty; documents arrive via upload.
    """
    statements = [(
        "INSERT OR IGNORE INTO jobs (id, name, status, seed, created_at, updated_at, project_id)"
        " VALUES (?, 'New Job', 'pending', ?, ?, ?, ?)",
        (job_id, seed, _now(), _now(), project_id))]
    # a project's job reads the project's documents, never the demo script
    if load_scenario and _query("SELECT 1 FROM jobs WHERE id=? AND project_id IS NOT NULL", job_id):
        load_scenario = False
    if load_scenario:
        for day, vendor, doc_name, text in EVENTS:
            statements.append((
                "INSERT OR IGNORE INTO events (id, job_id, day, event_type, vendor, payload)"
                " VALUES (?, ?, ?, 'document_received', ?, ?)",
                (f"{job_id}:d{day:02d}:{vendor}", job_id, day, vendor,
                 json.dumps({"doc_name": doc_name, "text": text}))))
        for day, energization in ENERGIZATION_CHANGES:
            statements.append((
                "INSERT OR IGNORE INTO events (id, job_id, day, event_type, vendor, payload)"
                " VALUES (?, ?, ?, 'energization_changed', 'PROJECT', ?)",
                (f"{job_id}:d{day:02d}:energization", job_id, day,
                 json.dumps({"energization": energization}))))
    _write(*statements)


def _load_events(job_id: str, day: int) -> list:
    events = []
    for row in _query("SELECT * FROM events WHERE job_id=? AND day=?"
                      " AND event_type='document_received' ORDER BY id", job_id, day):
        payload = json.loads(row["payload"])
        text = payload["text"] or reader.read_text(reader.DATA / payload["doc_name"])
        events.append({"vendor": row["vendor"], "doc_name": payload["doc_name"], "text": text})
    return events


def _saved_reply(row_id: str, job_id: str, description: str, model, prompt: str) -> str:
    """Return the stored reply for this call, asking the model only if there is none."""
    rows = _query("SELECT result FROM plan_steps WHERE id=?", row_id)
    if rows:
        return rows[0]["result"]
    reply = model(prompt)
    # step_number stays NULL: these rows are not days
    _write(("INSERT OR IGNORE INTO plan_steps VALUES (?, ?, NULL, ?, 'saved', ?)",
            (row_id, job_id, description, reply)))
    return reply


def _check_facts(job_id: str, step_id: str, event: dict, specialist, embed, collection) -> list:
    """2. Extract facts with their source text, then check any delivery date."""
    name = event["doc_name"]
    reply = _saved_reply(f"{step_id}:{name}", job_id, f"Extract {name}",
                         specialist, specialist_prompt(event))
    result = parse_reply(reply, event)
    save_facts(job_id, event, result["facts"], collection, embed)
    log = [("fact", f"{name} {f['field']} = {f['value']}") for f in result["facts"]]
    log += [("fact_refused", f"{name} {reason}") for reason in result["refused"]]
    # conflicts are logged by truth_recall directly (INSERT OR IGNORE, deterministic id)
    # so they are NOT added here — avoiding index-shift on kill-resume
    for fact in result["facts"]:
        if fact["field"] == "delivery_date":
            check = check_schedule(fact)
            log.append(("schedule", f"{check['answer']}: {check['status']}"))
    return log


def _map_the_chain(job_id: str, day: int, embed=None, vendor_docs=None, ask=True) -> list:
    """3. Map the Chain: flag shared suppliers; if ask, ask each vendor about its capacity."""
    # before: regex-only on day-1 state (baseline for change detection, no semantic drift)
    before = shared_suppliers(build_graph(find_links(job_id, day - 1)))
    # shared: regex + semantic for current day (enhanced discovery)
    shared, _ = analyse(job_id, day, [], embed=embed, vendor_docs=vendor_docs)
    log = []
    for item in shared:
        sub, vendors = item["sub"], item["vendors"]
        if before.get(sub) != vendors:
            log.append(("xray", f"{sub} is shared by {', '.join(vendors)}"))
        for vendor in (vendors if ask else []):
            evidence = next(e for e in item["evidence"] if e["vendor"] == vendor)
            # one question per vendor and supplier: the fixed ref stops repeats
            propose(job_id, "send_rfi", recipient_for(vendor), capacity_question(sub, evidence),
                    f"xray:{sub}", [evidence["doc_name"]])
    return log


def _watch_clocks(job_id: str, day: int) -> list:
    """5. Watch Clocks: store them, report changes, and ask for an extension if needed."""
    def keyed(clocks):
        return {(c["vendor"], c["name"]): (c["due_date"], c["status"]) for c in clocks}

    # compared with the previous day's computation, so a rerun logs the same lines
    previous = compute_clocks(job_id, day - 1)
    before = keyed(previous)
    clocks = refresh_clocks(job_id, day)
    energization = current_energization(job_id, day)
    earlier = current_energization(job_id, day - 1)
    log = []
    if energization != earlier:
        log.append(("trigger", f"energization moved to {energization.isoformat()}"))
    for key, (due, status) in keyed(clocks).items():
        if before.get(key) != (due, status):
            log.append(("clock", f"{key[0]} {key[1]}: {due} ({status})"))
    for vendor in sorted({c["vendor"] for c in clocks}):
        request = extension_request(
            vendor, [c for c in clocks if c["vendor"] == vendor], energization, sim_date(day))
        old = extension_request(
            vendor, [c for c in previous if c["vendor"] == vendor], earlier, sim_date(max(day - 1, 1)))
        ref, old_ref = (r["ref"] if r else None for r in (request, old))
        # an older request quotes a date that is no longer true
        withdraw(job_id, "send_notice", recipient_for(vendor), "storage-extension:", ref)
        if old_ref and old_ref != ref:
            log.append(("withdrawn", f"send_notice {vendor}: {old_ref} is out of date"))
        if request:
            outcome = propose(job_id, "send_notice", recipient_for(vendor), request["payload"],
                              ref, [request["payload"]["document"]], request["review"])
            if ref != old_ref:
                log.append(("proposal", f"send_notice {vendor}: {outcome['status']}"))
    return log


def _run_day(job_id: str, day: int, planner, specialist, embed, collections):
    step_id = f"{job_id}:d{day:02d}"
    _write(("INSERT OR IGNORE INTO plan_steps VALUES (?, ?, ?, ?, 'running', NULL)",
            (step_id, job_id, day, f"Day {day}")))
    events = _load_events(job_id, day)
    steps = job_steps(job_id)       # which steps this kind of job runs
    log = []

    if events:
        for event in events:                                    # 1. Read
            reader.store(collections[0], embed, job_id, event)
        for event in events:                                    # 2. Check Facts
            log += _check_facts(job_id, step_id, event, specialist, embed, collections[1])

        raw = None
        if "plan" in steps:
            raw = _query("SELECT result FROM plan_steps WHERE id=?", step_id)[0]["result"]
            if raw is None:
                raw = planner(build_prompt(day, events, instruction=job_instruction(job_id),
                                           project=job_project(job_id),
                                           energization=current_energization(job_id, day)))
                _write(("UPDATE plan_steps SET result=? WHERE id=?", (raw, step_id)))

        if "forecast" in steps:                                 # 4. Forecast
            forecasts = vendor_forecasts(job_id, day)
            today = {e["vendor"] for e in events}
            log += [("forecast", f["answer"]) for f in forecasts if f["vendor"] in today]

        refused = []
        if "plan" in steps:                                     # 6. Act or Ask
            accepted, refused = validate(raw, events)
            for p in accepted:
                ref = f"d{day:02d}:{p['vendor']}"  # fixed by Python, so retries match
                outcome = propose(job_id, p["action_type"], p["recipient"], p["payload"],
                                  ref, p["sources"], p["review"])
                log.append(("proposal", f"{p['action_type']} {p['vendor']}: {outcome['status']}"))
        log += [("warning", w) for w in injection_warnings(events)]
        log += [("refused", reason) for reason in refused]

    if "chain" in steps:                                        # 3. Map the Chain
        log += _map_the_chain(job_id, day, embed=embed, vendor_docs=collections[0],
                              ask="ask" in steps)
    if "clocks" in steps:                                       # 5. Watch Clocks
        log += _watch_clocks(job_id, day)

    statements = [(
        "INSERT OR IGNORE INTO action_log VALUES (?, ?, ?, ?, ?, ?)",
        (f"{step_id}:{n}", job_id, day, action, detail, _now()))
        for n, (action, detail) in enumerate(log)]
    statements.append(("UPDATE events SET processed=1 WHERE job_id=? AND day=?", (job_id, day)))
    statements.append(("UPDATE plan_steps SET status='done' WHERE id=?", (step_id,)))
    _write(*statements)


def process_document(job_id: str, event: dict,
                     specialist=None, embed=None, demo: bool = True) -> tuple:
    """
    Process a single uploaded document outside the day loop:
    Read → CheckFacts → Truth Recall. Returns (facts, conflicts).
    Does not require the job lock (upload is an add-only operation).
    specialist and embed default to the llm module's functions when omitted.
    """
    if specialist is None or embed is None:
        import os
        if demo:
            os.environ.setdefault("OVERSEER_DEMO", "1")
        from overseer import llm as _llm
        specialist = specialist or (lambda p: _llm.call_specialist(p, json_mode=True))
        embed = embed or _llm.embed
    collections = get_collections()
    reader.store(collections[0], embed, job_id, event)
    step_id = f"{job_id}:upload:{event['doc_name']}"
    reply = _saved_reply(step_id, job_id, f"Upload extract {event['doc_name']}",
                         specialist, specialist_prompt(event))
    result = parse_reply(reply, event)
    conflicts = save_facts(job_id, event, result["facts"], collections[1], embed)
    now = _now()
    conn = get_conn()
    with conn:
        for n, fact in enumerate(result["facts"]):
            conn.execute(
                "INSERT OR IGNORE INTO action_log (id, job_id, action, detail, created_at)"
                " VALUES (?, ?, 'fact', ?, ?)",
                (f"{step_id}:f{n}", job_id,
                 f"{event['doc_name']} {fact['field']} = {fact['value']}", now))
        for n, c in enumerate(conflicts):
            conn.execute(
                "INSERT OR IGNORE INTO action_log (id, job_id, action, detail, created_at)"
                " VALUES (?, ?, 'conflict', ?, ?)",
                (f"{step_id}:c{n}", job_id,
                 f"{c['vendor']} {c['field']}: {c['old']['value']} → superseded", now))
    conn.close()
    return result["facts"], conflicts


def run_job(job_id: str, planner, specialist, embed, transport, on_day=None):
    """Run or resume a job. On a finished job this only sends newly approved actions."""
    with job_lock():
        try:
            _run_locked(job_id, planner, specialist, embed, transport, on_day)
        except BaseException as exc:        # includes Ctrl-C; a SIGKILL never reaches here
            _write(("UPDATE jobs SET status='failed', updated_at=? WHERE id=?", (_now(), job_id)),
                   ("INSERT INTO action_log (id, job_id, day, action, detail, created_at)"
                    " VALUES (?, ?, 0, 'job_failed', ?, ?)",
                    (str(uuid.uuid4()), job_id, f"{type(exc).__name__}: {exc}"[:500], _now())))
            raise


def _run_locked(job_id: str, planner, specialist, embed, transport, on_day):
    collections = get_collections()
    done = {r["step_number"] for r in _query(
        "SELECT step_number FROM plan_steps WHERE job_id=? AND status='done'", job_id)}
    if len(done) < DAYS:
        _write(("UPDATE jobs SET status='running', updated_at=? WHERE id=?", (_now(), job_id)))
    dispatch_pending(job_id, transport)
    for day in range(1, DAYS + 1):
        if day in done:
            continue
        _run_day(job_id, day, planner, specialist, embed, collections)
        dispatch_pending(job_id, transport)
        if on_day:
            on_day(day)
    if "report" in job_steps(job_id):       # a custom job ends with its answer
        write_report(job_id, planner)
    dispatch_pending(job_id, transport)      # approvals given during the last day
    _write(("UPDATE jobs SET status='done', updated_at=? WHERE id=? AND status!='done'",
            (_now(), job_id)))
