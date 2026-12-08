"""
Kill-and-resume gate (P3)
Gate: 0 duplicates in 10 random SIGKILL runs.
Run: pytest tests/test_kill_resume.py -v
"""
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

_KILL_CODE = 1 if sys.platform == "win32" else -signal.SIGKILL

from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.outbox import mark_sent, pending_actions, queue_action
from tests.kill_worker import JOB_ID, N_ACTIONS

ROOT = Path(__file__).parent.parent
SEED = 42


def count_rows(job_id):
    conn = get_conn()
    n = conn.execute("SELECT COUNT(*) FROM outbox WHERE job_id=?", (job_id,)).fetchone()[0]
    conn.close()
    return n


def start_worker(mailbox_path, *flags):
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.kill_worker", str(mailbox_path), *flags],
        cwd=ROOT, stdout=subprocess.PIPE, text=True,
    )
    assert proc.stdout.readline().strip() == "ready"
    return proc


def assert_exactly_once(mailbox):
    keys = mailbox.delivered_keys()
    assert len(keys) - len(set(keys)) == 0, "duplicate delivery"
    assert len(set(keys)) == N_ACTIONS, "lost delivery"
    assert pending_actions(JOB_ID) == []
    assert count_rows(JOB_ID) == N_ACTIONS


def test_idempotency_key_no_duplicate():
    r1 = queue_action("job-1", "send_rfi", "vendor@test.invalid", {"body": "hi"}, "ref-001")
    r2 = queue_action("job-1", "send_rfi", "vendor@test.invalid", {"body": "hi"}, "ref-001")
    assert r1["queued"] is True
    assert r2["skipped"] is True
    assert r2["reason"] == "already_queued"
    assert count_rows("job-1") == 1


def test_sent_action_not_resent():
    r1 = queue_action("job-2", "send_rfi", "vendor@test.invalid", {"n": 1}, "ref-001")
    mark_sent(r1["key"])
    r2 = queue_action("job-2", "send_rfi", "vendor@test.invalid", {"n": 1}, "ref-001")
    assert r2["skipped"] is True
    assert r2["reason"] == "already_sent"


def test_different_refs_are_different_actions():
    r1 = queue_action("job-3", "send_rfi", "vendor@test.invalid", {"n": 1}, "ref-A")
    r2 = queue_action("job-3", "send_rfi", "vendor@test.invalid", {"n": 1}, "ref-B")
    assert r1["queued"] and r2["queued"]
    assert r1["key"] != r2["key"]


def test_pending_actions_returned():
    queue_action("job-4", "send_rfi", "vendor@test.invalid", {"q": "lead time"}, "rfi-001")
    pending = pending_actions("job-4")
    assert len(pending) == 1
    assert pending[0]["action_type"] == "send_rfi"


def test_kill_between_send_and_mark_sent(temp_state):
    mailbox_path = temp_state / "mailbox.db"
    first = start_worker(mailbox_path, "--die-after-send")
    assert first.wait(timeout=30) == _KILL_CODE
    assert len(Mailbox(mailbox_path).delivered_keys()) == 1
    assert len(pending_actions(JOB_ID)) == N_ACTIONS  # nothing marked sent yet

    assert start_worker(mailbox_path).wait(timeout=30) == 0
    assert_exactly_once(Mailbox(mailbox_path))


def test_10_random_sigkill_runs_no_duplicates(temp_state, monkeypatch):
    rng = random.Random(SEED)
    kills = 0
    for run in range(10):
        monkeypatch.setenv("OVERSEER_DB", str(temp_state / f"run{run}.db"))
        mailbox_path = temp_state / f"mail{run}.db"

        # Kill the same job several times at random moments, then let it finish.
        for _ in range(3):
            proc = start_worker(mailbox_path)
            time.sleep(rng.uniform(0.0, 0.25))
            proc.kill()
            kills += proc.wait(timeout=30) == _KILL_CODE

        assert start_worker(mailbox_path).wait(timeout=30) == 0
        assert_exactly_once(Mailbox(mailbox_path))

    assert kills >= 10, f"only {kills} kills landed mid-run; the test proves too little"
