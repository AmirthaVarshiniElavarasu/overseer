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


def make_key(job_id: str, action: str, recipient: str, ref: str) -> str:
    """Deterministic key: same inputs always produce same key."""
    raw = json.dumps([job_id, action, recipient, ref], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def queue_action(job_id: str, action_type: str, recipient: str,
                 payload: dict, ref: str) -> dict:
    """
    Queue an outbox action once. A repeated key adds nothing.
    Returns: {"queued": True} or
             {"skipped": True, "reason": "already_queued" | "already_sent"}
    """
    key = make_key(job_id, action_type, recipient, ref)
    conn = get_conn()
    with conn:
        # One atomic statement: the UNIQUE key decides, not a separate SELECT.
        inserted = conn.execute(
            """INSERT INTO outbox
               (id, job_id, idempotency_key, action_type, recipient, payload, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
               ON CONFLICT(idempotency_key) DO NOTHING""",
            (str(uuid.uuid4()), job_id, key, action_type, recipient,
             json.dumps(payload), datetime.now(timezone.utc).isoformat())
        ).rowcount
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


def dispatch_pending(job_id: str, transport) -> int:
    """
    Send every pending action. Safe to rerun after a kill at any line:
    if the transport already has the key, we only record it as sent.
    Assumes one dispatcher per job at a time.
    """
    sent = 0
    for row in pending_actions(job_id):
        key = row["idempotency_key"]
        if not transport.was_delivered(key):
            transport.send(key, row["recipient"], json.loads(row["payload"]))
            sent += 1
        mark_sent(key)
    return sent
