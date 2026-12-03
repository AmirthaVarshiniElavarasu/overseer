"""
Readable daily status: what happened, what is waiting, what is at risk.

    python -m overseer.status --job NAME [--day N]
"""
import argparse
import json

from overseer.approvals import pending_approvals
from overseer.clocks import compute_clocks, current_energization, sim_date
from overseer.db import get_conn, init_db
from overseer.forecast import (DELAY_COST_PER_DAY_INR, MITIGATION_COST_INR,
                               vendor_forecasts)


def daily_status(job_id: str, day: int = None) -> dict:
    """Rule 11 format. Approvals are as of now; the rest is as of the chosen day."""
    conn = get_conn()
    job = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
    if job is None:
        conn.close()
        return {"answer": f"No job called {job_id}", "status": "cannot_match", "confidence": 1.0,
                "needs_human": True, "sources": [], "next_actions": ["check the job name"]}
    if day is None:
        day = conn.execute("SELECT COALESCE(MAX(step_number), 0) FROM plan_steps"
                           " WHERE job_id=? AND status='done'", (job_id,)).fetchone()[0]
    happened = [f"{r['action']}: {r['detail']}" for r in conn.execute(
        "SELECT action, detail FROM action_log WHERE job_id=? AND day=?"
        " AND action IN ('proposal', 'warning', 'schedule', 'trigger', 'clock') ORDER BY id", (job_id, day))]
    conn.close()

    pending = []
    for item in pending_approvals(job_id):
        review = json.loads(item["payload"]).get("review") or {}
        pending.append({"id": item["id"][:8], "description": item["description"],
                        "warnings": review.get("warnings", [])})
    forecasts = vendor_forecasts(job_id, day)
    clocks = sorted(compute_clocks(job_id, day), key=lambda c: c["due_date"])
    fired = [c for c in clocks if c["status"] == "fired"]
    at_risk = [f for f in forecasts if f["status"] != "match"]
    return {
        "answer": (f"Day {day} ({job['status']}): {len(happened)} updates, "
                   f"{len(pending)} waiting for you, {len(at_risk)} vendors at risk, "
                   f"{len(fired)} deadlines fired"),
        "status": "needs_approval" if pending else "flag" if at_risk or fired else "match",
        "confidence": min([f["confidence"] for f in forecasts], default=0.0),
        "needs_human": bool(pending or at_risk or fired),
        "sources": sorted({s for f in forecasts for s in f["sources"]}),
        "next_actions": ([f"python -m overseer.approve approve {p['id']}  (or reject)"
                          for p in pending]
                         + [f"{f['vendor']}: {a}" for f in at_risk for a in f["next_actions"]]),
        "day": day, "happened": happened, "pending_approvals": pending,
        "at_risk": at_risk, "forecasts": forecasts, "clocks": clocks,
        "date": sim_date(max(day, 1)).isoformat(),
        "energization": current_energization(job_id, day).isoformat(),
    }


def render(result: dict) -> str:
    if "day" not in result:
        return result["answer"]
    lines = [result["answer"], "", "What happened today"]
    lines += [f"  - {h}" for h in result["happened"]] or ["  - nothing"]
    lines += ["", "Waiting for you"]
    for p in result["pending_approvals"]:
        lines.append(f"  - [{p['id']}] {p['description']}")
        lines += [f"      WARNING: {w}" for w in p["warnings"]]
    if not result["pending_approvals"]:
        lines.append("  - nothing")
    lines += ["", "At risk (measured against the original 1 June 2027 target)"]
    lines += [f"  - {f['answer']}" for f in result["at_risk"]] or ["  - nothing"]
    lines += ["", f"Deadlines (energization {result['energization']}, today {result['date']})"]
    lines += [f"  - {c['due_date']}  {c['vendor']} {c['name']}"
              f"{'  [FIRED]' if c['status'] == 'fired' else ''}"
              for c in result["clocks"]] or ["  - none"]
    lines += ["", "Questions by value (unforecastable vendors first)"]
    for f in result["forecasts"]:
        value = f["question_value_inr"]
        worth = "needs a date first" if value is None else f"INR {value:,}"
        lines.append(f"  - {f['vendor']}: {worth}")
    lines += ["", (f"ASSUMED: INR {DELAY_COST_PER_DAY_INR:,} per day late, "
                   f"INR {MITIGATION_COST_INR:,} to mitigate. Past deliveries are synthetic.")]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--day", type=int)
    args = parser.parse_args(argv)
    init_db()
    result = daily_status(args.job, args.day)
    print(render(result))
    return 0 if "day" in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
