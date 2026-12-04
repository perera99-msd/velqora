"""Runtime memory hardening and constant-time comparison helpers."""

from __future__ import annotations

import hmac
import sys


def disable_core_dumps() -> bool:
    """Disable POSIX process core dumps (RLIMIT_CORE=0) to protect plaintext keys in memory.

    Returns True when POSIX RLIMIT_CORE=0 is applied, False on non-POSIX hosts (e.g. Windows).
    """
    if sys.platform == "win32":
        # The `resource` module does not exist on Windows; containers always run on Linux.
        return False

    import resource

    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError):
        return False
    return True


def constant_time_equal(left: str, right: str) -> bool:
    """Compare two strings in constant time using hmac.compare_digest."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
