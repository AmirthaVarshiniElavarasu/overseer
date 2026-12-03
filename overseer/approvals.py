"""
overseer/approvals.py — the approval gate (Rules 2, 3, 4)

propose() is the only entry point for the planner and specialists.
resolve() records a human decision and is called by overseer/approve.py only.

An approval's id is the idempotency key of the action it allows, so repeating a
proposal after a kill changes nothing.
"""
import json
from datetime import datetime, timezone
import uuid

from overseer.db import get_conn
from overseer.outbox import insert_action, make_key, queue_action
from overseer.policy import needs_approval


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _result(answer, status, needs_human, sources, next_actions=()) -> dict:
    """Rule 11 tool format. Confidence is 1.0: these are policy checks, not guesses."""
    return {"answer": answer, "status": status, "confidence": 1.0,
            "needs_human": needs_human, "sources": list(sources or []),
            "next_actions": list(next_actions)}


def propose(job_id: str, action_type: str, recipient: str, payload: dict,
            ref: str, sources: list = None, review: dict = None) -> dict:
    """
    Check a proposed action against policy, then queue it or ask a human.
    review holds notes for the human only; it is never sent.
    """
    texts = (job_id, action_type, recipient, ref)
    if not all(isinstance(t, str) and t.strip() for t in texts) or not isinstance(payload, dict):
        return _result("Proposal refused: missing or malformed fields.",
                       "cannot_match", True, sources)

    if not needs_approval(action_type):
        queued = queue_action(job_id, action_type, recipient, payload, ref)
        return _result(f"Queued ({queued.get('reason', 'new')}).", "match", False, sources)

    key = make_key(job_id, action_type, recipient, ref)
    action = {"recipient": recipient, "ref": ref, "payload": payload}
    request = json.dumps({**action, "review": review}, sort_keys=True)
    description = f"{action_type} to {recipient} (ref {ref})"
    conn = get_conn()
    with conn:
        conn.execute(
            """INSERT INTO approvals
               (id, job_id, action_type, description, payload, status, requested_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)
               ON CONFLICT(id) DO NOTHING""",
            (key, job_id, action_type, description, request, _now()))
    row = conn.execute("SELECT status, payload FROM approvals WHERE id=?", (key,)).fetchone()
    conn.close()

    stored = json.loads(row["payload"])
    stored.pop("review", None)
    if stored != json.loads(json.dumps(action)):
        return _result(
            f"Ref {ref} already has a {row['status']} request with different content.",
            "flag", True, sources, ["propose the change under a new ref"])
    if row["status"] == "withdrawn":
        # needed again: back to a human. Rejected requests stay rejected.
        conn = get_conn()
        with conn:
            conn.execute("UPDATE approvals SET status='pending', resolved_at=NULL"
                         " WHERE id=? AND status='withdrawn'", (key,))
        conn.close()
    if row["status"] in ("pending", "withdrawn"):
        return _result(f"Waiting for human approval: {description}", "needs_approval",
                       True, sources, [f"human reviews approval {key[:8]}"])
    if row["status"] == "approved":
        return _result("Already approved and queued.", "match", False, sources)
    return _result("A human rejected this action.", "flag", True, sources)


def withdraw(job_id: str, action_type: str, recipient: str, ref_prefix: str,
             keep_ref: str = None):
    """
    Take back requests that are out of date. This only removes the chance to
    approve: nothing is ever approved here. Safe to repeat.
    """
    conn = get_conn()
    with conn:
        for row in conn.execute(
                "SELECT id, payload FROM approvals WHERE job_id=? AND action_type=?"
                " AND status='pending'", (job_id, action_type)).fetchall():
            request = json.loads(row["payload"])
            if (request["recipient"] == recipient and request["ref"].startswith(ref_prefix)
                    and request["ref"] != keep_ref):
                conn.execute("UPDATE approvals SET status='withdrawn', resolved_at=?"
                             " WHERE id=?", (_now(), row["id"]))
    conn.close()


def pending_approvals(job_id: str = None) -> list:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM approvals WHERE status='pending' AND (? IS NULL OR job_id=?) ORDER BY rowid",
        (job_id, job_id)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def resolve(approval_id: str, approved: bool, approver: str) -> bool:
    """
    Record a human decision. Returns False if the request is not pending.
    The decision, the outbox row and the log entry commit together or not at all.
    """
    if not isinstance(approved, bool) or not isinstance(approver, str) or not approver.strip():
        raise ValueError("need a True/False decision and the approver's name")
    status = "approved" if approved else "rejected"
    conn = get_conn()
    try:
        with conn:
            changed = conn.execute(
                "UPDATE approvals SET status=?, resolved_at=? WHERE id=? AND status='pending'",
                (status, _now(), approval_id)).rowcount
            if not changed:
                return False
            row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
            if approved:
                request = json.loads(row["payload"])
                insert_action(conn, row["job_id"], approval_id, row["action_type"],
                              request["recipient"], request["payload"])
            conn.execute(
                "INSERT INTO action_log (id, job_id, action, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), row["job_id"], status,
                 f"{row['description']} {status} by {approver}", _now()))
        return True
    finally:
        conn.close()
