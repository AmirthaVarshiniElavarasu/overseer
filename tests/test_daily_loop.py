"""P4: the 21-day loop completes, and survives SIGKILL at any moment."""
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

_KILL_CODE = 1 if sys.platform == "win32" else -signal.SIGKILL

import pytest

from overseer.approvals import pending_approvals, resolve
from overseer.daily_loop import DAYS, AlreadyRunning, create_job, job_lock, run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.vectors import get_collections
from tests.fakes import fake_embed, fake_planner, fake_specialist
from tests.loop_worker import JOB_ID

ROOT = Path(__file__).parent.parent


def rows(sql):
    conn = get_conn()
    out = [tuple(r) for r in conn.execute(sql)]
    conn.close()
    return out


def snapshot(mailbox_path):
    """Everything that must not depend on where the process was killed."""
    return {
        "job": rows("SELECT status FROM jobs"),
        "steps": rows("SELECT id, step_number, status, result FROM plan_steps ORDER BY id"),
        "events": rows("SELECT id, processed FROM events ORDER BY id"),
        "outbox": rows("SELECT idempotency_key, status, payload FROM outbox ORDER BY 1"),
        "approvals": rows("SELECT id, status, payload FROM approvals ORDER BY 1"),
        "log": rows("SELECT id, day, action, detail FROM action_log ORDER BY 1"),
        "delivered": sorted(Mailbox(mailbox_path).delivered_keys()),
        "chunks": sorted(get_collections()[0].get()["ids"]),
        "facts": rows("SELECT id, vendor, field, value, source_text FROM facts ORDER BY id"),
        "fact_vectors": sorted(get_collections()[1].get()["ids"]),
        "clocks": rows("SELECT * FROM clocks ORDER BY id"),
    }


def run(temp_state, planner=fake_planner):
    create_job(JOB_ID, seed=42, load_scenario=True)
    run_job(JOB_ID, planner, fake_specialist, fake_embed, Mailbox(temp_state / "mail.db"))


def test_full_run(temp_state):
    run(temp_state)
    snap = snapshot(temp_state / "mail.db")
    assert snap["job"] == [("done",)]
    assert [(n, s) for _, n, s, _ in snap["steps"] if n] == [(d, "done") for d in range(1, DAYS + 1)]
    assert snap["facts"] and len(snap["fact_vectors"]) == len(snap["facts"])
    assert all(source for *_, source in snap["facts"])
    assert all(processed == 1 for _, processed in snap["events"])
    n = rows("SELECT COUNT(*) FROM events WHERE event_type='document_received'")[0][0]
    assert len(snap["delivered"]) == n + 2    # only RFIs, two about the shared supplier
    assert len(snap["approvals"]) == n + 1    # every PO, and the storage extension
    assert snap["clocks"]
    assert snap["chunks"]


def test_rerun_changes_nothing(temp_state):
    run(temp_state)
    first = snapshot(temp_state / "mail.db")

    def must_not_be_called(prompt):
        raise AssertionError("planner called again")

    run(temp_state, must_not_be_called)
    assert snapshot(temp_state / "mail.db") == first


def test_stored_planner_answer_is_reused_after_a_crash(temp_state, monkeypatch):
    calls = []

    def counting(prompt):
        calls.append(prompt)
        return fake_planner(prompt)

    def crash(*args, **kwargs):
        raise RuntimeError("crash after the planner answered")

    monkeypatch.setattr("overseer.daily_loop.propose", crash)
    with pytest.raises(RuntimeError):
        run(temp_state, counting)
    monkeypatch.undo()
    monkeypatch.setenv("OVERSEER_DB", str(temp_state / "overseer.db"))
    monkeypatch.setenv("OVERSEER_CHROMA", str(temp_state / "chroma"))
    run(temp_state, counting)
    assert len(calls) == len(set(calls))


def test_approval_after_the_run_is_sent_on_next_run(temp_state):
    run(temp_state)
    mailbox = Mailbox(temp_state / "mail.db")
    before = len(mailbox.delivered_keys())
    resolve(pending_approvals(JOB_ID)[0]["id"], True, "tester")
    run(temp_state)
    run(temp_state)
    assert len(mailbox.delivered_keys()) == before + 1


def test_second_runner_is_refused():
    with job_lock():
        with pytest.raises(AlreadyRunning):
            with job_lock():
                pass


def start_worker(mailbox_path):
    proc = subprocess.Popen([sys.executable, "-m", "tests.loop_worker", str(mailbox_path)],
                            cwd=ROOT, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "ready"
    return proc


def test_killed_runs_end_identical_to_an_unkilled_run(temp_state, monkeypatch):
    def isolate(name):
        monkeypatch.setenv("OVERSEER_DB", str(temp_state / name / "overseer.db"))
        monkeypatch.setenv("OVERSEER_CHROMA", str(temp_state / name / "chroma"))
        (temp_state / name).mkdir()
        return temp_state / name / "mail.db"

    mail = isolate("reference")
    started = time.time()
    assert start_worker(mail).wait(timeout=60) == 0
    duration = time.time() - started
    reference = snapshot(mail)

    rng = random.Random(42)
    kills = 0
    for n in range(10):
        mail = isolate(f"run{n}")
        for _ in range(3):
            proc = start_worker(mail)
            time.sleep(rng.uniform(0.0, duration * 0.6))
            proc.kill()
            kills += proc.wait(timeout=60) == _KILL_CODE
        assert start_worker(mail).wait(timeout=60) == 0
        assert snapshot(mail) == reference, f"run {n} diverged"
    assert kills >= 10, f"only {kills} kills landed mid-run"
