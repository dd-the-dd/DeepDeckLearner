"""Windows job objects: the shared ctypes plumbing, and children bound to this process.

`popen_bound_to_this_process` starts a child that cannot outlive the caller. On Windows
the child joins a job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` whose only handle
this process keeps open until it ends: when this process dies, however it dies (normal
exit, Ctrl+C, a killed session, a crash), Windows closes the handle and kills every
process of the job, the child's own children included. The child starts suspended and
only runs once it is in the job, so nothing it starts escapes.

Elsewhere the child leads its own process group, which an `atexit` hook (and a SIGTERM
or SIGHUP that would otherwise end the process without running it) kills. A SIGKILL of
the caller cannot be caught there: that case remains for the startup sweep of the
caller, if it has one.
"""

from __future__ import annotations

import atexit
import contextlib
import logging
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Sequence
from typing import Any

import psutil

logger = logging.getLogger(__name__)

JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_EXTENDED_LIMIT_INFORMATION = 9
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_CREATE_SUSPENDED = 0x00000004


def _kernel32() -> Any:
    import ctypes

    # WinDLL exists only on Windows: mypy on Linux does not know it.
    return ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]


def _last_error() -> OSError:
    import ctypes

    code = ctypes.get_last_error()  # type: ignore[attr-defined,unused-ignore]
    return OSError(code, f"Windows error {code}")


def create_job(limit_flags: int, process_memory_limit: int = 0) -> int:
    """A new unnamed job object with these limits; the caller owns the handle."""
    import ctypes
    from ctypes import wintypes

    class IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_ulonglong)
            for name in (
                "ReadOperationCount",
                "WriteOperationCount",
                "OtherOperationCount",
                "ReadTransferCount",
                "WriteTransferCount",
                "OtherTransferCount",
            )
        ]

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = _kernel32()
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise _last_error()
    info = ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = limit_flags
    info.ProcessMemoryLimit = process_memory_limit
    if not kernel32.SetInformationJobObject(
        wintypes.HANDLE(job),
        _EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        error = _last_error()
        close_handle(job)
        raise error
    return int(job)


def assign_to_job(job: int, pid: int) -> None:
    from ctypes import wintypes

    kernel32 = _kernel32()
    kernel32.OpenProcess.restype = wintypes.HANDLE
    process = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
    if not process:
        raise _last_error()
    try:
        if not kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(process)):
            raise _last_error()
    finally:
        close_handle(process)


def close_handle(handle: int) -> None:
    from ctypes import wintypes

    _kernel32().CloseHandle(wintypes.HANDLE(handle))


# The kill-on-close job of this process. Its handle is never closed on purpose: Windows
# closes it when this process ends, which is what kills the bound children.
_bound_job: int | None = None
_bound_lock = threading.Lock()
_bound_children: list[subprocess.Popen[Any]] = []
_cleanup_installed = False


def _job_for_bound_children() -> int:
    global _bound_job
    with _bound_lock:
        if _bound_job is None:
            _bound_job = create_job(JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        return _bound_job


def popen_bound_to_this_process(args: Sequence[str], **kwargs: Any) -> subprocess.Popen[Any]:
    """`subprocess.Popen(args, **kwargs)` for a child (and its tree) that dies with us."""
    _install_cleanup()
    if sys.platform == "win32":
        job = _job_for_bound_children()
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | _CREATE_SUSPENDED
        process = subprocess.Popen(args, **kwargs)
        try:
            assign_to_job(job, process.pid)
        except OSError:
            process.kill()
            process.wait()
            raise
        finally:
            # A suspended child that failed to join was killed above; resume is harmless.
            with contextlib.suppress(psutil.Error):
                psutil.Process(process.pid).resume()
    else:
        kwargs.setdefault("start_new_session", True)
        process = subprocess.Popen(args, **kwargs)
    _bound_children.append(process)
    return process


def kill_process_tree(process: subprocess.Popen[Any]) -> None:
    """Kill the child and everything it started (a group of its own outside Windows)."""
    if sys.platform != "win32":
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    try:
        root = psutil.Process(process.pid)
        tree = [*root.children(recursive=True), root]
    except psutil.Error:
        tree = []
    for member in tree:
        with contextlib.suppress(psutil.Error):
            member.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


def _kill_bound_children() -> None:
    for process in _bound_children:
        if process.poll() is None:
            kill_process_tree(process)


def _exit_on_signal(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def _install_cleanup() -> None:
    """The fallback for every platform: a normal or signalled exit kills bound children."""
    global _cleanup_installed
    if _cleanup_installed:
        return
    _cleanup_installed = True
    atexit.register(_kill_bound_children)
    if sys.platform == "win32" or threading.current_thread() is not threading.main_thread():
        return
    for name in ("SIGTERM", "SIGHUP"):
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) is signal.SIG_DFL:
            # Turned into SystemExit so `finally` blocks and the atexit hook run.
            signal.signal(signum, _exit_on_signal)
