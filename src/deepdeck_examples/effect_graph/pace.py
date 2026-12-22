"""Letting another thread of the process go first while a net is being built.

Python runs one thread of a process at a time: a build beside an agent's reading takes half of the
time that reading has. The loops that make a net and its tables call `breathe` once per transition;
in a thread that was given something to wait for (`paced`), the build stops there until it may go on.
Everywhere else it does nothing. What is built is the same.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

_here = threading.local()


def breathe() -> None:
    """A point where this thread's work may stop for a while."""
    wait: Callable[[], None] | None = getattr(_here, "wait", None)
    if wait is not None:
        wait()


@contextmanager
def paced(wait: Callable[[], None]) -> Iterator[None]:
    """This thread calls `wait` at each `breathe` of the block."""
    before = getattr(_here, "wait", None)
    _here.wait = wait
    try:
        yield
    finally:
        _here.wait = before
