"""
Human approval console.

    python -m overseer.approve list
    python -m overseer.approve approve <id>
    python -m overseer.approve reject <id>
"""
import getpass
import json
import sys

from overseer.approvals import pending_approvals, resolve
from overseer.clocks import live_warnings
from overseer.daily_loop import AlreadyRunning, job_lock
from overseer.db import init_db
from overseer.mailbox import transport
from overseer.outbox import dispatch_pending


def _safe(text: str) -> str:
    """Show hidden or control characters instead of letting the terminal obey them."""
    return json.dumps(str(text), ensure_ascii=True)[1:-1]


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    init_db()
    pending = pending_approvals()

    if args == ["list"]:
        for item in pending:
            review = json.loads(item["payload"]).get("review") or {}
            flag = "  [WARNING]" if review.get("warnings") or live_warnings(item) else ""
            print(f"{item['id'][:8]}  {item['job_id']}  {item['description']}{flag}")
        print(f"{len(pending)} pending")
        return 0

    if len(args) != 2 or args[0] not in ("approve", "reject"):
        print(__doc__)
        return 1
    if not sys.stdin.isatty():
        print("Refused: decisions must be typed by a person at a terminal.")
        return 1

    matches = [p for p in pending if args[1] and p["id"].startswith(args[1])]
    if len(matches) != 1:
        print(f"{len(matches)} pending requests match '{args[1]}'.")
        return 1
    item = matches[0]
    print(item["description"])
    # ensure_ascii shows hidden or control characters instead of obeying them
    request = json.loads(item["payload"])
    review = request.pop("review", None) or {}
    for warning in review.get("warnings", []) + live_warnings(item):
        print(f"WARNING: {_safe(warning)}")
    if review.get("unverified_planner_reason"):
        print("Planner's reason (model text, not verified): "
              f"{_safe(review['unverified_planner_reason'])}")
    print("Will be sent:")
    print(json.dumps(request, indent=2, ensure_ascii=True))
    if input(f"Type yes to {args[0]}: ").strip() != "yes":
        print("Nothing changed.")
        return 1
    done = resolve(item["id"], args[0] == "approve", getpass.getuser())
    print(f"{args[0]}: done" if done else "Already resolved.")
    if done and args[0] == "approve":
        try:
            with job_lock():
                dispatch_pending(item["job_id"], transport())
            print("Sent.")
        except AlreadyRunning:
            print("The running job sends it before it stops.")
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
