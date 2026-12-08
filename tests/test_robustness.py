"""A long unattended run fails loudly, recovers, and never hangs on a dependency."""
import json
import socket
import threading
import time

import pytest
from starlette.testclient import TestClient

from overseer import llm
from overseer.approvals import pending_approvals, propose
from overseer.daily_loop import create_job, run_job
from overseer.db import get_conn
from overseer.mailbox import Mailbox

HEADERS = {"X-Overseer": "1"}
PASSWORD = "pw-for-tests"


def test_a_model_call_to_a_hung_server_times_out():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    threading.Thread(target=lambda: server.accept() and time.sleep(30), daemon=True).start()
    client = llm.make_client(f"http://127.0.0.1:{server.getsockname()[1]}", timeout=0.5)
    started = time.time()
    with pytest.raises(Exception):
        client.chat(model="x", messages=[{"role": "user", "content": "hi"}])
    assert time.time() - started < 5
    server.close()


def test_a_crashing_job_is_marked_failed_and_logged(tmp_path):
    create_job("boom", seed=42, load_scenario=True)

    def planner(_):
        raise RuntimeError("model went away")

    with pytest.raises(RuntimeError):
        run_job("boom", planner, lambda p: '{"fields": []}', lambda t: [0.0] * 8, Mailbox(tmp_path / "m.db"))
    conn = get_conn()
    assert conn.execute("SELECT status FROM jobs WHERE id='boom'").fetchone()["status"] == "failed"
    assert conn.execute("SELECT detail FROM action_log WHERE job_id='boom' AND action='job_failed'").fetchone()
    conn.close()


def test_demo_embeddings_need_no_running_model(monkeypatch, tmp_path):
    cache = tmp_path / "embeddings.json"
    cache.write_text(json.dumps({llm._cache_key(llm.EMBED_MODEL, "hello"): [0.25, 0.5]}))
    monkeypatch.setattr(llm, "EMBED_CACHE_FILE", cache)
    monkeypatch.setattr(llm, "DEMO_MODE", True)
    monkeypatch.setattr(llm, "_embed_cache", None)
    monkeypatch.setattr(llm._client, "embeddings", lambda **k: (_ for _ in ()).throw(ConnectionError("down")))
    assert llm.embed("hello") == [0.25, 0.5]


def test_the_demo_cache_location_can_be_moved(monkeypatch, tmp_path):
    import importlib
    monkeypatch.setenv("OVERSEER_DEMO_CACHE", str(tmp_path / "c.json"))
    try:
        assert importlib.reload(llm).CACHE_FILE == tmp_path / "c.json"
    finally:
        monkeypatch.delenv("OVERSEER_DEMO_CACHE")
        importlib.reload(llm)


@pytest.fixture
def client():
    from overseer import webapp
    app = TestClient(webapp.create_app(PASSWORD), base_url="http://127.0.0.1")
    app.post("/api/login", json={"password": PASSWORD}, headers=HEADERS)
    return app


def test_a_failed_document_approval_can_be_tried_again(client, monkeypatch):
    from overseer import webapp
    create_job("docs", seed=42)
    approval_id = "doc-approval-1"        # stored the way the upload route stores it
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO approvals (id, job_id, action_type, description, payload, status, requested_at)"
                     " VALUES (?, 'docs', 'process_document', 'Process q.txt', ?, 'pending', '2026-12-08')",
                     (approval_id, json.dumps({"vendor": "TEST-VENDOR-A", "doc_name": "q.txt",
                                               "text": "Delivery date: 1 May 2027.", "payload": {}})))
    conn.close()
    calls = []
    body = {"decision": "approve", "name": "T", "confirm": "yes", "password": PASSWORD}

    def broken(*a, **k):
        calls.append(a)
        raise ConnectionError("model down")

    monkeypatch.setattr(webapp, "process_document", broken)
    response = client.post(f"/api/approvals/{approval_id}", json=body, headers=HEADERS)
    assert response.status_code == 503 and "model down" in response.json()["error"] and calls
    assert pending_approvals("docs")[0]["id"] == approval_id
    monkeypatch.setattr(webapp, "process_document", lambda *a, **k: ([], []))
    assert client.post(f"/api/approvals/{approval_id}", json=body, headers=HEADERS).status_code == 200
    assert not pending_approvals("docs")


def test_an_oversized_upload_is_refused_before_it_is_read(client):
    create_job("big", seed=42)
    headers = {**HEADERS, "X-Upload-Vendor": "TEST-VENDOR-A", "X-Upload-Filename": "big.txt",
               "Content-Length": str(500 * 1024 * 1024)}

    def body():                      # would take minutes if the server read it all
        yield b"x" * 1024

    response = client.post("/api/jobs/big/upload", content=body(), headers=headers)
    assert response.status_code == 413
