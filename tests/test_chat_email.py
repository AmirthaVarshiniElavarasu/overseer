"""Chat emails follow Rules 3 and 5: a person approves, the outbox sends once, the
recipient comes from the vendor list and never from the browser."""
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from overseer.approvals import pending_approvals
from overseer.daily_loop import create_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox
from overseer.webapp import create_app

PASSWORD = "correct-horse"
HEADERS = {"X-Overseer": "1"}
SOURCE = (Path(__file__).parent.parent / "overseer" / "webapp.py").read_text(encoding="utf-8")


@pytest.fixture
def mailbox(temp_state, monkeypatch):
    monkeypatch.setenv("OVERSEER_MAILBOX", str(temp_state / "mail.db"))
    return Mailbox(temp_state / "mail.db")


@pytest.fixture
def client(mailbox):
    c = TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")
    assert c.post("/api/login", json={"password": PASSWORD}, headers=HEADERS).status_code == 200
    create_job("chat-1", seed=42)
    return c


def send(client, draft=None, job="chat-1"):
    draft = {"vendor_code": "TEST-VENDOR-A", "subject": "Delivery date",
             "body": "Please confirm the delivery date.", **(draft or {})}
    return client.post("/api/chat/email", json={"draft": draft, "job_id": job}, headers=HEADERS)


def test_needs_sign_in(mailbox):
    anon = TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")
    assert send(anon).status_code == 401


def test_sending_a_draft_asks_a_person_and_sends_nothing(client, mailbox):
    reply = send(client)
    assert reply.status_code == 200 and reply.json()["ok"] is True
    assert reply.json()["waiting_for_approval"] is True
    assert mailbox.delivered_keys() == []
    waiting = pending_approvals("chat-1")
    assert len(waiting) == 1 and waiting[0]["action_type"] == "send_email"


def test_recipient_comes_from_the_vendor_list_not_the_browser(client):
    send(client, {"to_email": "someone@elsewhere.example"})
    request = json.loads(pending_approvals("chat-1")[0]["payload"])
    assert request["recipient"] == "contact@vendor-a.invalid"


def test_unknown_vendor_or_job_is_refused(client):
    assert send(client, {"vendor_code": "NOT-A-VENDOR"}).status_code == 400
    assert send(client, {"vendor_code": ""}).status_code == 400
    assert send(client, job="no-such-job").status_code == 404
    assert send(client, job="").status_code == 404
    assert pending_approvals() == []


def test_empty_subject_or_body_is_refused(client):
    assert send(client, {"subject": " "}).status_code == 400
    assert send(client, {"body": ""}).status_code == 400


def test_clicking_send_twice_makes_one_request(client):
    send(client)
    send(client)
    assert len(pending_approvals("chat-1")) == 1


def test_approving_delivers_exactly_once(client, mailbox):
    send(client)
    approval = pending_approvals("chat-1")[0]["id"]
    body = {"decision": "approve", "name": "Meera", "confirm": "yes", "password": PASSWORD}
    first = client.post(f"/api/approvals/{approval}", json=body, headers=HEADERS)
    assert first.status_code == 200
    assert client.post(f"/api/approvals/{approval}", json=body, headers=HEADERS).status_code == 409
    assert mailbox.delivered_keys() == [approval]
    conn = get_conn()
    sent = conn.execute("SELECT payload FROM outbox WHERE status='sent'").fetchall()
    conn.close()
    assert json.loads(sent[0]["payload"])["message"] == "Please confirm the delivery date."


def test_the_web_app_cannot_send_mail_by_any_other_route():
    assert "smtplib" not in SOURCE
    assert "sendmail" not in SOURCE
