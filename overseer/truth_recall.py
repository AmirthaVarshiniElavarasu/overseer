"""
overseer/truth_recall.py — Truth Recall (P9)

When a later document states a different value for a field the same vendor
already gave us, the old fact is superseded. Any pending approvals for that
vendor are flagged so the reviewer knows the numbers may have changed. All
supersede events are written to action_log under action='conflict'.

Rules kept:
  Rule 1  — this is plain Python, no model
  Rule 6  — every write is in a transaction; a kill at any line is safe
  Rule 7  — source text is preserved on both old and new facts
"""
import hashlib
from datetime import datetime, timezone

from overseer.db import get_conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(*parts) -> str:
    """Deterministic ID from its inputs — same inputs always yield same ID."""
    raw = ":".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def check_conflict(job_id: str, vendor: str, field: str, new_fact_id: str):
    """
    Return the existing live fact for (job_id, vendor, field) if its value
    differs from the new fact, else None. Only looks at non-superseded facts.
    """
    conn = get_conn()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM facts WHERE job_id=? AND vendor=? AND field=?"
        " AND superseded_by IS NULL AND id!=?",
        (job_id, vendor, field, new_fact_id)).fetchall()]
    new_row = conn.execute("SELECT value FROM facts WHERE id=?",
                           (new_fact_id,)).fetchone()
    conn.close()
    if not rows or new_row is None:
        return None
    new_value = new_row["value"]
    for old in rows:
        if old["value"] != new_value:
            return old
    return None


def supersede_fact(old_fact_id: str, new_fact_id: str):
    """Mark the old fact as superseded by the new one."""
    conn = get_conn()
    with conn:
        conn.execute("UPDATE facts SET superseded_by=? WHERE id=?",
                     (new_fact_id, old_fact_id))
    conn.close()


def reopen_on_supersede(job_id: str, old_fact_id: str, new_fact_id: str) -> list:
    """
    Log the fact conflict to action_log. Returns list of log entry ids written.
    Also reopens any decisions (decisions table) that referenced the old fact.
    """
    conn = get_conn()
    old = conn.execute("SELECT vendor, field, value, doc_name FROM facts WHERE id=?",
                       (old_fact_id,)).fetchone()
    new = conn.execute("SELECT vendor, field, value, doc_name FROM facts WHERE id=?",
                       (new_fact_id,)).fetchone()
    if old is None or new is None:
        conn.close()
        return []

    log_id = _id(job_id, "conflict", old_fact_id, new_fact_id)
    detail = (f"{old['vendor']} {old['field']}: "
              f"{old['value']} ({old['doc_name']}) → {new['value']} ({new['doc_name']})")
    written = []
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO action_log (id, job_id, action, detail, created_at)"
            " VALUES (?, ?, 'conflict', ?, ?)",
            (log_id, job_id, detail, _now()))
        written.append(log_id)
        # reopen closed decisions that used the old fact
        for row in conn.execute(
                "SELECT d.id, d.description FROM decisions d"
                " JOIN decision_facts df ON d.id=df.decision_id"
                " WHERE df.fact_id=? AND d.status='closed'",
                (old_fact_id,)).fetchall():
            conn.execute("UPDATE decisions SET status='reopened' WHERE id=?", (row["id"],))
            reopen_id = _id(job_id, "reopened", row["id"], new_fact_id)
            conn.execute(
                "INSERT OR IGNORE INTO action_log (id, job_id, action, detail, created_at)"
                " VALUES (?, ?, 'reopened', ?, ?)",
                (reopen_id, job_id, f"decision reopened: {row['description']}", _now()))
            written.append(reopen_id)
    conn.close()
    return written


def flag_stale_approvals(job_id: str, vendor: str, old_fact_id: str = None) -> list:
    """
    When called with old_fact_id (production path), write a deterministic 'warning'
    action_log entry so kill-resume always produces the same log regardless of which
    approvals exist at the moment the conflict is detected (Rule 6 / kill-safety).

    Returns the ids of pending approvals for this vendor (used by tests and callers
    that need to know which approvals are affected).
    """
    if old_fact_id:
        # Stable log entry — same ID regardless of kill timing
        log_id = _id(job_id, "stale", old_fact_id, vendor)
        conn = get_conn()
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO action_log (id, job_id, action, detail, created_at)"
                " VALUES (?, ?, 'warning', ?, ?)",
                (log_id, job_id,
                 f"facts for {vendor} changed — check pending approvals",
                 _now()))
        conn.close()

    # Return matching pending approval IDs (for callers / tests that inspect them)
    import json
    conn = get_conn()
    pending = [dict(r) for r in conn.execute(
        "SELECT id, description, payload FROM approvals WHERE job_id=? AND status='pending'",
        (job_id,)).fetchall()]
    conn.close()
    vendor_lc = vendor.lower()
    flagged = []
    for row in pending:
        ref = json.loads(row["payload"]).get("ref", "")
        if (vendor_lc in row["description"].lower() or vendor_lc in ref.lower()):
            flagged.append(row["id"])
    return flagged


def link_facts_to_approval(approval_id: str, fact_ids: list):
    """Record which facts were live when this approval was created."""
    conn = get_conn()
    with conn:
        for fid in fact_ids:
            conn.execute(
                "INSERT OR IGNORE INTO decision_facts (decision_id, fact_id) VALUES (?, ?)",
                (approval_id, fid))
    conn.close()
