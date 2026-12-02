"""Process hardening for the API and the worker.

The subscription CLIs (Claude Code, Codex) run as child processes with the same Linux user as the app. They get a
minimal environment, but by default any same-user process can read the app's `/proc/<pid>/environ` (every `.env`
secret, because Docker passes them as environment variables) and its memory. Marking the app process non-dumpable
makes those files root-only, so a prompt-injected CLI session can't read the app's secrets. (OpenSSH does the same.)
Child processes are unaffected (execve resets the flag), and so is the app reading its own /proc/self.
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)
PR_SET_DUMPABLE = 4
PR_GET_DUMPABLE = 3


def make_non_dumpable() -> bool:
    """Linux only; returns True when the process is now non-dumpable."""
    if not sys.platform.startswith("linux"):
        return False
    import ctypes

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            log.warning("could not mark the process non-dumpable (errno %s)", ctypes.get_errno())
            return False
        return libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        log.warning("prctl unavailable; process secrets stay readable by same-user processes")
        return False
