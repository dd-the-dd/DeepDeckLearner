"""Work done beside an agent's decisions: the net it will need next, then thinking on.

`Ahead` runs one thread at a time, and none when there is nothing to do. It takes two kinds of work:

- **jobs** (`ask`): something a decision will need, by key (Playbook v3.2: a net and its search
  tables). The newest job asked for and not begun replaces the one waiting; one that runs is
  finished, since a build cannot be cut. `Job.wait` is how a decision takes the result.
- **a thought** (`think`): work that only makes later decisions faster and may stop at any time. It
  runs when no job waits. `pause` ends it and returns once the thread has let go of what it used.

**Who owns what.** What a job makes belongs to the thread until the job is done, then to the caller:
nothing is shared while it is being written. A thought uses the caller's objects, so the caller calls
`pause` before it touches them again.

**What it costs.** At most one core per agent: Python runs one thread of a process at a time, so a job
that runs while the agent (or another agent of the process) computes slows it down, and one that runs
while the process waits for the Engine costs a core that was idle. So a decision is made under `held`:
the job that runs stops at its next `pace.breathe` and goes on when the decision waits for it (`wait`)
or is over.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Hashable, Iterator
from typing import Any

from .effect_graph.pace import paced


class _Cut(Exception):
    """A job gave its place to one asked for since (`Ahead.ask`, `now`)."""


class Job:
    """One result being made: `value`, or the `error` that stopped it, once `done`."""

    def __init__(self, key: Hashable, make: Callable[[], Any]) -> None:
        self.key: Any = key
        self.make = make
        self.value: Any = None
        self.error: Exception | None = None
        self.began: float | None = None
        self.ms = 0.0
        """How long it took, the time it was held left out."""
        self.held = 0.0
        """The seconds it stood still for a reading (`Ahead.held`)."""
        self.cut = False
        """Whether it is to stop at its next `pace.breathe`: another cannot wait for it."""
        self._done = threading.Event()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def wait(self, seconds: float) -> bool:
        """Whether it is done, after at most `seconds`."""
        return self._done.wait(max(0.0, min(seconds, threading.TIMEOUT_MAX)))

    def run(self, free: threading.Event) -> None:
        """Make the value, standing still while `free` is not set."""
        def wait() -> None:
            if self.cut:
                raise _Cut
            if not free.is_set():
                stopped = time.perf_counter()
                free.wait()
                self.held += time.perf_counter() - stopped

        self.began = time.perf_counter()
        try:
            with paced(wait):
                self.value = self.make()
        except Exception as error:  # noqa: BLE001 - the caller reads it
            self.error = error
        self.ms = 1000 * (time.perf_counter() - self.began - self.held)

    def over(self) -> None:
        self._done.set()


class Ahead:
    """One agent's work beside its decisions (the module's docstring)."""

    def __init__(self) -> None:
        self._turn = threading.Condition()
        self._next: Job | None = None
        self._running: Job | None = None
        self._done: dict[Hashable, Job] = {}
        """The jobs finished and not taken yet."""
        self._thought: Callable[[Callable[[], bool]], None] | None = None
        self._thinking = False
        self._halt = threading.Event()
        self._free = threading.Event()
        """Off while a decision reads (`held`)."""
        self._free.set()
        self._thread: threading.Thread | None = None
        self.job_ms: list[float] = []
        self.thought_ms = 0.0

    def ask(self, key: Hashable, make: Callable[[], Any], now: bool = False) -> Job:
        """The job `key`: the one waiting, running or finished, else a new one. `now`: the one that runs, if it
        is another, stops for it (its work is lost)."""
        with self._turn:
            for job in (self._running, self._next, self._done.get(key)):
                if job is not None and job.key == key and not job.cut:
                    return job
            if now and self._running is not None:
                self._running.cut = True
            job = self._next = Job(key, make)
            self._halt.set()  # (a thought gives way)
            self._start()
            return job

    def finished(self) -> list[Job]:
        """The jobs done since the last call, in order. Their results are the caller's now: asked again,
        one is made again."""
        with self._turn:
            jobs = list(self._done.values())
            self._done.clear()
            return jobs

    def busy(self, key: Hashable) -> bool:
        """Whether a job other than `key` is waiting or running: a new one would take its place."""
        with self._turn:
            return any(job is not None and job.key != key for job in (self._running, self._next))

    def remaining(self, job: Job) -> float:
        """The seconds `job` still needs, guessed from the last one (0 when none has run)."""
        with self._turn:
            if job.done or not self.job_ms:
                return 0.0
            each = self.job_ms[-1] / 1000
            running = self._running
            spent = time.perf_counter() - running.began - running.held if running is not None and running.began is not None else 0.0
            left = max(0.0, each - spent) if running is not None else 0.0
            return left if job is running else left + each

    def spent(self, job: Job) -> float:
        """The seconds given to `job` so far, 0 while it waits for its turn."""
        with self._turn:
            return time.perf_counter() - job.began - job.held if job is self._running and job.began is not None else 0.0

    def think(self, thought: Callable[[Callable[[], bool]], None]) -> None:
        """Run `thought` when no job waits; it is given what says that it must stop."""
        with self._turn:
            self._thought = thought
            self._halt.clear()
            self._start()

    def pause(self) -> None:
        """End the thought; on return the thread uses nothing of the caller's."""
        with self._turn:
            self._thought = None
            self._halt.set()
            self._turn.wait_for(lambda: not self._thinking)

    @contextlib.contextmanager
    def held(self) -> Iterator[None]:
        """The job that runs stands still during the block (from its next `pace.breathe`), but for the
        time a `wait` gives it."""
        self._free.clear()
        try:
            yield
        finally:
            self._free.set()

    def wait(self, job: Job, seconds: float) -> bool:
        """Whether `job` is done, after at most `seconds` in which it is not held."""
        free = self._free.is_set()
        self._free.set()
        try:
            return job.wait(seconds)
        finally:
            if not free:
                self._free.clear()

    def clear(self) -> None:
        """Forget every job that is not running, and the thought."""
        self.pause()
        with self._turn:
            self._next = None
            self._done.clear()

    def _start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="net-ahead", daemon=True)
            self._thread.start()

    def _work(self) -> None:
        while True:
            with self._turn:
                job, self._next = self._next, None
                thought = None
                if job is not None:
                    self._running = job
                elif self._thought is not None:
                    thought, self._thought = self._thought, None
                    self._thinking = True
                    self._halt.clear()
                else:
                    self._thread = None
                    return
            if job is not None:
                job.run(self._free)
                with self._turn:
                    self._running = None
                    if not isinstance(job.error, _Cut):
                        self._done[job.key] = job
                        self.job_ms.append(job.ms)
                job.over()
            elif thought is not None:
                began = time.perf_counter()
                with contextlib.suppress(Exception):  # (a thought changes no result)
                    thought(self._halt.is_set)
                with self._turn:
                    self.thought_ms += 1000 * (time.perf_counter() - began)
                    self._thinking = False
                    self._turn.notify_all()
