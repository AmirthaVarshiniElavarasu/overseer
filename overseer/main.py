"""
Run or resume the 21-day simulation.

    python -m overseer.main [--demo] [--seed 42] [--job NAME] [--pace SECONDS]
"""
import argparse
import os
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="cache model replies")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--job")
    parser.add_argument("--pace", type=float, default=0.0,
                        help="pause this many seconds after each day, for presentations")
    args = parser.parse_args(argv)

    # llm reads these when imported
    os.environ["OVERSEER_SEED"] = str(args.seed)
    if args.demo:
        os.environ["OVERSEER_DEMO"] = "1"

    from overseer import llm
    from overseer.approvals import pending_approvals
    from overseer.daily_loop import create_job, run_job
    from overseer.db import get_conn, init_db
    from overseer.mailbox import Mailbox, SmtpMailbox

    job_id = args.job or f"helix-{args.seed}"
    init_db()
    create_job(job_id, args.seed, load_scenario=args.demo)
    clock = [time.time()]

    def report(day):
        conn = get_conn()
        lines = conn.execute("SELECT action, detail FROM action_log WHERE job_id=? AND day=?",
                             (job_id, day)).fetchall()
        conn.close()
        print(f"Day {day:2d}  {time.time() - clock[0]:6.1f}s", flush=True)
        for line in lines:
            print(f"        {line['action']}: {line['detail']}", flush=True)
        time.sleep(args.pace)
        clock[0] = time.time()

    mailbox_path = os.getenv("OVERSEER_MAILBOX", ROOT / "mailbox.db")
    Transport = SmtpMailbox if os.getenv("OVERSEER_SMTP_HOST") else Mailbox
    run_job(job_id, lambda p: llm.call_planner(p, json_mode=True),
            lambda p: llm.call_specialist(p, json_mode=True), llm.embed,
            Transport(mailbox_path), on_day=report)
    waiting = len(pending_approvals(job_id))
    print(f"Job {job_id} done. {waiting} actions await approval: python -m overseer.approve list")


if __name__ == "__main__":
    main()
