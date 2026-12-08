"""
overseer/outbox.py — Idempotency key + outbox
Rule 5: Every external action goes through the outbox.
Rule 6: Key stored in SQLite — a kill cannot cause a duplicate.
"""
import hashlib
import json
import uuid
from datetime import datetime, timezone

from overseer.db import get_conn
from overseer.policy import needs_approval


class ApprovalRequired(Exception):
    """Raised when a gated action is queued without going through approvals."""


def make_key(job_id: str, action: str, recipient: str, ref: str) -> str:
    """Deterministic key: same inputs always produce same key."""
    raw = json.dumps([job_id, action, recipient, ref], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def insert_action(conn, job_id: str, key: str, action_type: str,
                  recipient: str, payload: dict) -> bool:
    """Add an outbox row inside the caller's transaction. False if the key exists."""
    # One atomic statement: the UNIQUE key decides, not a separate SELECT.
    return conn.execute(
        """INSERT INTO outbox
           (id, job_id, idempotency_key, action_type, recipient, payload, status, created_at)
           VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
           ON CONFLICT(idempotency_key) DO NOTHING""",
        (str(uuid.uuid4()), job_id, key, action_type, recipient,
         json.dumps(payload), datetime.now(timezone.utc).isoformat())
    ).rowcount == 1


def queue_action(job_id: str, action_type: str, recipient: str,
                 payload: dict, ref: str) -> dict:
    """
    Queue a reversible action once. A repeated key adds nothing.
    Gated actions raise ApprovalRequired: use approvals.propose().
    Returns: {"queued": True} or
             {"skipped": True, "reason": "already_queued" | "already_sent"}
    """
    if needs_approval(action_type):
        raise ApprovalRequired(action_type)
    key = make_key(job_id, action_type, recipient, ref)
    conn = get_conn()
    with conn:
        inserted = insert_action(conn, job_id, key, action_type, recipient, payload)
    if inserted:
        result = {"queued": True, "key": key}
    else:
        status = conn.execute(
            "SELECT status FROM outbox WHERE idempotency_key = ?", (key,)
        ).fetchone()["status"]
        reason = "already_sent" if status == "sent" else "already_queued"
        result = {"skipped": True, "reason": reason, "key": key}
    conn.close()
    return result


def mark_sent(key: str):
    conn = get_conn()
    conn.execute(
        "UPDATE outbox SET status='sent', sent_at=? WHERE idempotency_key=?",
        (datetime.now(timezone.utc).isoformat(), key)
    )
    conn.commit()
    conn.close()


def pending_actions(job_id: str) -> list:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM outbox WHERE job_id=? AND status='pending' ORDER BY rowid", (job_id,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _is_authorised(row: dict) -> bool:
    """A gated row must match an approved request exactly."""
    if not needs_approval(row["action_type"]):
        return True
    conn = get_conn()
    approval = conn.execute(
        "SELECT * FROM approvals WHERE id=? AND job_id=? AND action_type=? AND status='approved'",
        (row["idempotency_key"], row["job_id"], row["action_type"])
    ).fetchone()
    conn.close()
    if approval is None:
        return False
    request = json.loads(approval["payload"])
    return (request["recipient"] == row["recipient"]
            and request["payload"] == json.loads(row["payload"]))


def _log(job_id: str, action: str, detail: str):
    conn = get_conn()
    with conn:
        conn.execute(
            "INSERT INTO action_log (id, job_id, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), job_id, action, detail, datetime.now(timezone.utc).isoformat()))
    conn.close()


def _block(row: dict):
    conn = get_conn()
    with conn:
        conn.execute("UPDATE outbox SET status='failed' WHERE id=?", (row["id"],))
        conn.execute(
            "INSERT INTO action_log (id, job_id, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), row["job_id"], "blocked",
             f"{row['action_type']} to {row['recipient']}: no matching approval",
             datetime.now(timezone.utc).isoformat()))
    conn.close()


def dispatch_pending(job_id: str, transport) -> int:
    """
    Send every pending action. Safe to rerun after a kill at any line:
    if the transport already has the key, we only record it as sent.
    Assumes one dispatcher per job at a time.
    """
    sent = 0
    for row in pending_actions(job_id):
        key = row["idempotency_key"]
        if not _is_authorised(row):
            _block(row)
            continue
        if not transport.was_delivered(key):
            try:
                transport.send(key, row["recipient"], json.loads(row["payload"]))
            except Exception as exc:     # stays pending: the next dispatch retries it
                _log(row["job_id"], "send_failed", f"{row['action_type']} to {row['recipient']}: {exc}")
                continue
            sent += 1
        mark_sent(key)
    return sent
