"""The web app: sign-in, job view, and a protected approval screen."""
import json
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from overseer.approvals import pending_approvals, propose
from overseer.daily_loop import create_job, job_lock, run_job
from overseer.mailbox import Mailbox
from overseer.webapp import create_app
from tests.fakes import fake_embed, fake_planner, fake_specialist

ROOT = Path(__file__).parent.parent
PASSWORD = "correct-horse"
HEADERS = {"X-Overseer": "1"}


@pytest.fixture
def mailbox(temp_state, monkeypatch):
    monkeypatch.setenv("OVERSEER_MAILBOX", str(temp_state / "mail.db"))
    return Mailbox(temp_state / "mail.db")


@pytest.fixture
def client(mailbox):
    return TestClient(create_app(PASSWORD), base_url="http://127.0.0.1")


def login(client, password=PASSWORD):
    return client.post("/api/login", json={"password": password}, headers=HEADERS)


def pending_po(job="web-1"):
    create_job(job, seed=42)
    propose(job, "send_po", "contact@vendor-a.invalid", {"amount": 50000}, "po-1")
    return pending_approvals(job)[0]["id"]


def decide(client, approval_id, headers=HEADERS, **changes):
    body = {"decision": "approve", "name": "Meera", "confirm": "yes", "password": PASSWORD}
    return client.post(f"/api/approvals/{approval_id}", json={**body, **changes}, headers=headers)


@pytest.mark.parametrize("path", ["/api/jobs", "/api/jobs/web-1"])
def test_data_needs_sign_in(client, path):
    assert client.get(path).status_code == 401


def test_actions_need_sign_in(client):
    approval_id = pending_po()
    assert decide(client, approval_id).status_code == 401
    assert client.post("/api/jobs", json={"name": "x"}, headers=HEADERS).status_code == 401
    assert len(pending_approvals()) == 1


def test_wrong_password(client):
    assert login(client, "nope").status_code == 401
    assert client.get("/api/jobs").status_code == 401


def test_sign_in_cookie_is_protected_and_sign_out_works(client):
    cookie = login(client).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/jobs").status_code == 200
    client.post("/api/logout", json={}, headers=HEADERS)
    assert client.get("/api/jobs").status_code == 401


def test_repeated_wrong_passwords_are_locked_out(client):
    for _ in range(5):
        login(client, "nope")
    assert login(client).status_code == 429


def test_other_websites_cannot_post(client):
    login(client)
    approval_id = pending_po()
    assert decide(client, approval_id, headers={}).status_code == 403
    assert len(pending_approvals()) == 1


def test_unknown_host_name_is_refused(mailbox):
    outside = TestClient(create_app(PASSWORD), base_url="http://evil.example")
    assert outside.get("/").status_code == 400


@pytest.mark.parametrize("changes", [
    {"confirm": "y"}, {"confirm": ""}, {"name": "  "}, {"password": "nope"},
    {"decision": "yes"}, {"name": None}, {"password": None},
])
def test_approval_needs_name_yes_and_password(client, changes):
    login(client)
    approval_id = pending_po()
    assert decide(client, approval_id, **changes).status_code in (400, 403)
    assert len(pending_approvals()) == 1


def test_approve_sends_exactly_once(client, mailbox):
    login(client)
    approval_id = pending_po()
    assert decide(client, approval_id).status_code == 200
    assert decide(client, approval_id).status_code == 409
    assert mailbox.delivered_keys() == [approval_id]
    view = client.get("/api/jobs/web-1").json()
    assert view["integrity"] == {"delivered": 1, "unique": 1}
    assert any("Meera" in row["detail"] for row in view["log"])


def test_approve_while_a_job_runs_leaves_sending_to_the_runner(client, mailbox):
    login(client)
    approval_id = pending_po()
    with job_lock():
        assert decide(client, approval_id).status_code == 200
    assert mailbox.delivered_keys() == []


def test_reject_sends_nothing(client, mailbox):
    login(client)
    assert decide(client, pending_po(), decision="reject").status_code == 200
    assert mailbox.delivered_keys() == [] and pending_approvals() == []


def test_job_view(client, mailbox):
    login(client)
    create_job("web-2", seed=42, load_scenario=True)
    run_job("web-2", fake_planner, fake_specialist, fake_embed, mailbox)
    view = client.get("/api/jobs/web-2?day=12").json()
    assert view["days_done"] == 21 and view["running"] is False
    assert view["status"]["day"] == 12 and view["status"]["forecasts"]
    assert view["facts"] and all(f["source_text"] for f in view["facts"])
    assert view["sent"] and view["approvals"][0]["payload"]
    assert view["integrity"]["delivered"] == view["integrity"]["unique"] > 0
    assert [j["id"] for j in client.get("/api/jobs").json()["jobs"]] == ["web-2"]


def test_missing_job_and_bad_day(client):
    login(client)
    assert client.get("/api/jobs/nope").status_code == 404
    pending_po()
    assert client.get("/api/jobs/web-1?day=abc").status_code == 400


@pytest.mark.parametrize("body", [
    {"name": "../x"}, {"name": "-x"}, {"name": "a b"}, {"name": "x" * 41}, {"name": 7}, {},
    {"name": "ok", "pace": 99},
])
def test_bad_job_requests_start_nothing(client, monkeypatch, body):
    login(client)
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("started"))
    assert client.post("/api/jobs", json=body, headers=HEADERS).status_code == 400


class FakeProcess:
    def __init__(self, command, **kwargs):
        self.command, self.code = command, None

    def poll(self):
        return self.code

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


def test_start_stop_and_one_runner_at_a_time(client, monkeypatch):
    login(client)
    made = []
    monkeypatch.setattr("subprocess.Popen",
                        lambda *a, **k: made.append(FakeProcess(*a, **k)) or made[-1])
    start = lambda name: client.post("/api/jobs", json={"name": name, "pace": 1}, headers=HEADERS)
    assert start("web-3").status_code == 200
    assert made[0].command[1:3] == ["-m", "overseer.main"] and "--demo" in made[0].command
    assert start("web-4").status_code == 409
    assert client.post("/api/jobs/web-4/stop", json={}, headers=HEADERS).status_code == 409
    assert client.post("/api/jobs/web-3/stop", json={}, headers=HEADERS).status_code == 200
    assert made[0].code == -9
    assert start("web-3").status_code == 200


def test_page_loads_nothing_from_the_internet_and_never_writes_html():
    web = ROOT / "overseer" / "web"
    for path in web.iterdir():
        text = path.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
        assert not re.search(r"https?://", text), path.name
        assert "innerHTML" not in text and "insertAdjacentHTML" not in text, path.name


def test_page_is_served_with_a_content_policy(client):
    response = client.get("/")
    assert "TEST DATA" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
    for font in ("archivo.woff2", "source-serif-4-italic.woff2"):
        assert client.get("/fonts/" + font).headers["content-type"] == "font/woff2"


def test_approval_cards_warn_about_a_lapsed_quote():
    source = (Path(__file__).parent.parent / "overseer" / "webapp.py").read_text(encoding="utf-8")
    assert "live_warnings" in source


# --- upload tests ---

@pytest.fixture
def authed(client, monkeypatch):
    # Patch llm so upload tests never call real ollama
    import overseer.llm as _llm
    monkeypatch.setattr(_llm, "call_specialist",
                        lambda p, **_: fake_specialist(p))
    monkeypatch.setattr(_llm, "embed", fake_embed)
    login(client)
    create_job("web-upload", seed=42)
    return client


def _upload(client, job_id, vendor, filename, content, content_type="text/plain"):
    return client.post(
        f"/api/jobs/{job_id}/upload",
        content=content.encode() if isinstance(content, str) else content,
        headers={"X-Overseer": "1",
                 "X-Upload-Vendor": vendor,
                 "X-Upload-Filename": filename,
                 "Content-Type": content_type})


def test_upload_requires_auth(client):
    r = _upload(client, "web-upload", "TEST-VENDOR-A", "doc.txt", "hello")
    assert r.status_code == 401


def test_upload_known_job(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "quote_test.txt",
                "Date: 1 June 2027\nTotal price: INR 5,000,000")
    assert r.status_code == 200
    data = r.json()
    assert data.get("event_id")
    # Rule 3: a document sent to a job through the assistant waits for a person
    assert data.get("pending_approval") is True and data.get("approval_id")


def test_upload_inserts_event(authed, temp_state):
    from overseer.db import get_conn
    _upload(authed, "web-upload", "TEST-VENDOR-A", "email_test.txt",
            "Shipment delayed 3 weeks")
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM events WHERE job_id='web-upload' AND event_type='document_received'"
        " AND vendor='TEST-VENDOR-A'").fetchall()
    conn.close()
    assert len(rows) >= 1


def test_upload_rejects_unknown_job(authed):
    r = _upload(authed, "no-such-job", "TEST-VENDOR-A", "doc.txt", "hello")
    assert r.status_code == 404


def test_upload_rejects_missing_vendor(authed):
    r = client_upload_raw(authed, "web-upload", "", "doc.txt", "hello")
    assert r.status_code == 400


def client_upload_raw(client, job_id, vendor, filename, content):
    return client.post(
        f"/api/jobs/{job_id}/upload",
        content=content.encode() if isinstance(content, str) else content,
        headers={"X-Overseer": "1",
                 "X-Upload-Vendor": vendor,
                 "X-Upload-Filename": filename,
                 "Content-Type": "text/plain"})


def test_upload_rejects_bad_extension(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "file.exe", "data")
    assert r.status_code == 400


def test_upload_rejects_empty_file(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "quote_empty.txt", "")
    assert r.status_code == 400


def test_upload_rejects_oversized_file(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "quote_big.txt",
                b"x" * (10 * 1024 * 1024 + 1))
    assert r.status_code == 413


def test_upload_rejects_undecodable_text(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "quote_bad.txt", b"\xff\xfe\x80\x81")
    assert r.status_code == 400


def test_upload_rejects_corrupt_pdf(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "quote_bad.pdf", b"not a pdf")
    assert r.status_code == 400


def test_upload_filename_cannot_escape_the_job_folder(authed):
    r = _upload(authed, "web-upload", "TEST-VENDOR-A", "../../evil.txt", "Total price: INR 5,000")
    assert r.status_code == 200
    saved = ROOT / "data" / "uploads" / "web-upload" / "evil.txt"
    try:
        assert not (ROOT / "data" / "evil.txt").exists()
        assert saved.exists()
    finally:
        saved.unlink(missing_ok=True)


def test_the_page_script_is_valid_javascript():
    """A syntax error stops the whole page: nothing, not even sign-in, would work."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = ROOT / "overseer" / "web" / "app.js"
    done = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
