"""The runner lock and the kill used by the tests work on Windows as well as Linux."""
import subprocess
import sys
import time

import pytest

from overseer import platform_compat
from overseer.daily_loop import AlreadyRunning, job_lock


def test_second_runner_is_refused_while_the_first_holds_the_lock():
    with job_lock():
        with pytest.raises(AlreadyRunning):
            with job_lock():
                pass


def test_lock_is_free_again_after_release():
    with job_lock():
        pass
    with job_lock():
        pass


def test_lock_is_released_when_the_holder_is_killed(tmp_path):
    code = ("import time, sys\nfrom overseer.daily_loop import job_lock\n"
            "with job_lock():\n    print('locked', flush=True)\n    time.sleep(60)\n")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "locked"
    with pytest.raises(AlreadyRunning):
        with job_lock():
            pass
    proc.kill()
    assert proc.wait(timeout=30) == platform_compat.KILLED_RETURNCODE
    # Windows frees the dead process's lock a moment later, not at the same instant.
    deadline = time.time() + 5
    while True:
        try:
            with job_lock():
                break
        except AlreadyRunning:
            assert time.time() < deadline, "lock was never released"
            time.sleep(0.05)


def test_a_process_that_kills_itself_reports_the_killed_code():
    code = "from overseer import platform_compat\nplatform_compat.kill_self()\n"
    proc = subprocess.run([sys.executable, "-c", code], timeout=30)
    assert proc.returncode == platform_compat.KILLED_RETURNCODE
