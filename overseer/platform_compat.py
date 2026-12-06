"""
overseer/platform_compat.py — the few places Windows and Linux differ.

Everything else in Overseer is plain Python and runs on both.
"""
import os
import signal
import sys

WINDOWS = sys.platform == "win32"

# What a killed child process reports. Popen.kill() is SIGKILL on Linux and
# TerminateProcess(handle, 1) on Windows.
KILLED_RETURNCODE = 1 if WINDOWS else -signal.SIGKILL


def lock_nonblocking(handle):
    """
    Take an exclusive lock on an open file, or raise BlockingIOError at once.
    The OS drops the lock if the process is killed, on both platforms.
    """
    if WINDOWS:
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError(str(exc)) from None
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def kill_self():
    """Die at once with no cleanup, as a SIGKILL would. Used to test crash safety."""
    if WINDOWS:
        os._exit(KILLED_RETURNCODE)
    os.kill(os.getpid(), signal.SIGKILL)
