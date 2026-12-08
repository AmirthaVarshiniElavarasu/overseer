"""
Child process for the kill test. It queues the job's actions and dispatches them.
It is safe to run any number of times.

usage: python -m tests.kill_worker MAILBOX_PATH [--die-after-send]
"""
import ctypes
import os
import signal
import sys
import time

from overseer.db import init_db
from overseer.mailbox import Mailbox
from overseer.outbox import dispatch_pending, queue_action

JOB_ID = "job-kill"
N_ACTIONS = 20


class SlowMailbox(Mailbox):
    """Widens the crash windows on both sides of a send."""

    def __init__(self, path, die_after_send):
        super().__init__(path)
        self.die_after_send = die_after_send

    def send(self, key, recipient, payload):
        time.sleep(0.005)
        super().send(key, recipient, payload)
        if self.die_after_send:
            # Worst case: delivered, but not yet marked 'sent' in the outbox.
            if sys.platform == "win32":
                ctypes.windll.kernel32.TerminateProcess(-1, 1)
            else:
                os.kill(os.getpid(), signal.SIGKILL)
        time.sleep(0.005)


def main():
    init_db()
    mailbox = SlowMailbox(sys.argv[1], "--die-after-send" in sys.argv)
    print("ready", flush=True)
    for i in range(N_ACTIONS):
        queue_action(JOB_ID, "send_rfi", "vendor@test.invalid", {"n": i}, f"rfi-{i}")
        time.sleep(0.002)
    dispatch_pending(JOB_ID, mailbox)


if __name__ == "__main__":
    main()
