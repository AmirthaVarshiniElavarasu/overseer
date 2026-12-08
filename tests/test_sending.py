"""Delivery is recorded only when it really happened, and approved messages always go out."""
import json
import threading
import time

import pytest
from starlette.testclient import TestClient

from overseer import mailbox as mailbox_mod
from overseer.approvals import pending_approvals, propose
from overseer.daily_loop import create_job, job_lock
from overseer.db import get_conn
from overseer.outbox import dispatch_pending, make_key, queue_action

HEADERS = {"X-Overseer": "1"}
PASSWORD = "pw-for-tests"


class FakeSMTP:
    """Stands in for smtplib.SMTP. Set FakeSMTP.down to make every send fail."""
    down = False
    sent: list = []

    def __init__(self, *a, **k):
        if FakeSMTP.down:
            raise OSError("connection refused")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, *a):
        pass

    def sendmail(self, sender, to, body):
        FakeSMTP.sent.append(to)


@pytest.fixture
def smtp(monkeypatch, tmp_path):
    for k, v in {"HOST": "smtp.example.org", "USER": "u", "PASS": "p"}.items():
        monkeypatch.setenv("OVERSEER_SMTP_" + k, v)
    monkeypatch.setenv("OVERSEER_MAILBOX", str(tmp_path / "mailbox.db"))
    monkeypatch.setattr(mailbox_mod.smtplib, "SMTP", FakeSMTP)
    FakeSMTP.down, FakeSMTP.sent = False, []
    return FakeSMTP


def _status(key):
    conn = get_conn()
    row = conn.execute("SELECT status FROM outbox WHERE idempotency_key=?", (key,)).fetchone()
    conn.close()
    return row["status"]


def test_a_failed_email_stays_queued_and_is_retried(smtp):
    create_job("mail-1", seed=42)
    key = queue_action("mail-1", "send_rfi", "contact@vendor-a.invalid", {"message": "Date?"}, "q1")["key"]
    transport = mailbox_mod.transport()
    smtp.down = True
    assert dispatch_pending("mail-1", transport) == 0
    assert _status(key) == "pending" and not transport.was_delivered(key)
    conn = get_conn()
    assert conn.execute("SELECT 1 FROM action_log WHERE action='send_failed'").fetchone()
    conn.close()
    smtp.down = False
    assert dispatch_pending("mail-1", transport) == 1
    assert _status(key) == "sent" and len(smtp.sent) == 1


def test_the_transport_uses_email_only_when_configured(monkeypatch, tmp_path):
    monkeypatch.delenv("OVERSEER_SMTP_HOST", raising=False)
    assert type(mailbox_mod.transport(tmp_path / "m.db")) is mailbox_mod.Mailbox
    monkeypatch.setenv("OVERSEER_SMTP_HOST", "smtp.example.org")
    assert type(mailbox_mod.transport(tmp_path / "m.db")) is mailbox_mod.SmtpMailbox


@pytest.fixture
def client(monkeypatch):
    from overseer import webapp
    monkeypatch.setattr(webapp, "SEND_RETRY_SECONDS", 0.05)
    app = TestClient(webapp.create_app(PASSWORD), base_url="http://127.0.0.1")
    app.post("/api/login", json={"password": PASSWORD}, headers=HEADERS)
    return app


def _approve(client, approval_id):
    return client.post(f"/api/approvals/{approval_id}", headers=HEADERS,
                       json={"decision": "approve", "name": "Test", "confirm": "yes", "password": PASSWORD})


def test_a_web_approval_is_emailed_when_email_is_on(smtp, client):
    create_job("mail-2", seed=42)
    propose("mail-2", "send_po", "contact@vendor-b.invalid", {"message": "PO 7"}, "po-7")
    assert _approve(client, pending_approvals("mail-2")[0]["id"]).json()["sent_now"]
    assert smtp.sent == [["contact@vendor-b.invalid"]]


def test_an_approval_given_while_a_job_runs_is_sent_once_the_job_stops(client):
    create_job("mail-3", seed=42)
    propose("mail-3", "send_po", "contact@vendor-c.invalid", {"message": "PO 8"}, "po-8")
    key = make_key("mail-3", "send_po", "contact@vendor-c.invalid", "po-8")
    holding, release = threading.Event(), threading.Event()

    def runner():                        # stands in for a running job
        with job_lock():
            holding.set()
            release.wait(5)

    threading.Thread(target=runner, daemon=True).start()
    holding.wait(5)
    assert _approve(client, pending_approvals("mail-3")[0]["id"]).json()["sent_now"] is False
    release.set()
    for _ in range(100):
        if _status(key) == "sent":
            break
        time.sleep(0.05)
    assert _status(key) == "sent"


def test_the_command_line_approval_sends_at_once(monkeypatch, tmp_path):
    from overseer import approve
    monkeypatch.delenv("OVERSEER_SMTP_HOST", raising=False)
    monkeypatch.setenv("OVERSEER_MAILBOX", str(tmp_path / "mailbox.db"))
    create_job("mail-4", seed=42)
    propose("mail-4", "send_notice", "contact@vendor-d.invalid", {"message": "Notice"}, "n-1")
    approval_id = pending_approvals("mail-4")[0]["id"]
    monkeypatch.setattr(approve.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    assert approve.main(["approve", approval_id[:10]]) == 0
    assert mailbox_mod.Mailbox(tmp_path / "mailbox.db").was_delivered(approval_id)
    assert _status(approval_id) == "sent"
