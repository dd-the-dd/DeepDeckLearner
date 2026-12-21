"""Where a decision's time goes: milliseconds by phase, each phase counted once.

`PhaseClock` times named phases with `time.perf_counter`. A phase opened inside another pauses
it, so each phase holds only its own time (a `_matching` call inside the root check is
"matching", not "banRefused" too) and the phases of one decision add up to no more than its
total. A phase opened twice in a decision adds up. The overhead is two clock reads a phase.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager

OTHER = "other"
"""The decision's time no phase holds (its total less the phases)."""


class PhaseClock:
    """The phases of the decision being made (`start` begins a new one)."""

    def __init__(self) -> None:
        self.ms: dict[str, float] = {}
        self.notes: dict[str, str] = {}
        """What a phase did that its time alone does not say (a cache hit: "hit" or "built")."""
        self._open: list[list[object]] = []  # [name, start] of each open phase, innermost last
        self._started = time.perf_counter()

    def start(self) -> None:
        self.ms, self.notes, self._open = {}, {}, []
        self._started = time.perf_counter()

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        now = time.perf_counter()
        if self._open:
            self._charge(self._open[-1], now)
        entry: list[object] = [name, now]
        self._open.append(entry)
        try:
            yield
        finally:
            now = time.perf_counter()
            self._charge(entry, now)
            if self._open and self._open[-1] is entry:
                self._open.pop()
                if self._open:
                    self._open[-1][1] = now  # the outer phase resumes

    def _charge(self, entry: list[object], now: float) -> None:
        name, since = str(entry[0]), float(entry[1])  # type: ignore[arg-type]
        self.ms[name] = self.ms.get(name, 0.0) + 1000 * (now - since)
        entry[1] = now

    def move(self, source: str, target: str, ms: float) -> None:
        """Count `ms` of `source`'s time as `target`'s (a part a callee timed itself)."""
        ms = max(0.0, min(ms, self.ms.get(source, 0.0)))
        if ms > 0:
            self.ms[source] -= ms
            self.ms[target] = self.ms.get(target, 0.0) + ms

    def note(self, name: str, what: str) -> None:
        self.notes[name] = what

    def report(self) -> tuple[float, dict[str, float]]:
        """(the decision's total ms, ms by phase with `OTHER` the rest), rounded to 0.01 ms; the
        phases add up to no more than the total."""
        # in hundredths of a ms, each phase rounded down: their sum stays within the total
        total = math.floor(100_000 * (time.perf_counter() - self._started))
        hundredths = {name: max(0, math.floor(100 * ms)) for name, ms in self.ms.items()}
        hundredths[OTHER] = max(0, total - sum(hundredths.values()))
        return total / 100, {name: h / 100 for name, h in hundredths.items()}
