"""Python's cyclic garbage collector, paused while a large net is built or copied.

A net is millions of small objects that all stay alive. As they are made, the collector walks all
of them again and again to look for unreachable cycles, and finds none: on a large net that is a good part
of the set-up. Objects are still freed when their last reference goes; only the search for cycles
waits for the end of the block."""

from __future__ import annotations

import gc
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def collector_paused() -> Iterator[None]:
    """No cyclic collection inside the block; as it was before, after it (an error too)."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()
