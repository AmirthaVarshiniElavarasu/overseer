"""Child process for the daily-loop kill test. usage: python -m tests.loop_worker MAILBOX"""
import sys
import time

from overseer.daily_loop import create_job, run_job
from overseer.db import init_db
from overseer.mailbox import Mailbox
from tests.fakes import fake_embed, fake_planner, fake_specialist

JOB_ID = "helix-test"


def slow_planner(prompt):
    time.sleep(0.03)
    return fake_planner(prompt)


class SlowMailbox(Mailbox):
    def send(self, key, recipient, payload):
        super().send(key, recipient, payload)
        time.sleep(0.01)


def main():
    init_db()
    mailbox = SlowMailbox(sys.argv[1])
    print("ready", flush=True)
    create_job(JOB_ID, seed=42, load_scenario=True)
    run_job(JOB_ID, slow_planner, fake_specialist, fake_embed, mailbox)


if __name__ == "__main__":
    main()
