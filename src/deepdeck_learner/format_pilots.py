"""Format pilots: one automatic "Legacy pilot", "Commander pilot" and "Open pilot".

Every deck the player imports (local deck, League download or sync, fork,
variant, assistant import) is added to the mastered decks of its format's pilot, created on demand,
so the Play, Competition and batch pickers offer "<format> pilot · Playbook" for it at once. A pilot
is an ordinary programmatic agent found by its `format-pilot` tag (never by name, so renaming it
does not create another one); it is not a benchmark opponent and has no playbook of its own, so it
gets the shared-playbook variant (`deck_playbooks`). Agents the player created are never touched.

A deck is offered to a pilot once (`.deepdeck/format-pilots.json`): removing it from the pilot in
the agent workshop sticks. A deck that has its own pilot joins the format pilot too (the pickers
offer only general agents), and that deck pilot is left as it is. Deleting a deck drops it from
the pilot.

Newly attached decks get their generic playbook compiled in the background (`PlaybookPrecompiler`,
one deck at a time, the same compile as the batch worker's `ensure_deck_playbook`). An Engine
failure leaves the playbook uncompiled; it is then compiled at the first Playbook match. At startup
(`start_backfill`), the existing decks not offered yet are attached the same way, and the pilots'
decks that have no playbook yet are compiled after a delay, with a pause between decks.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import psutil

from .agent_studio import (
    FORMAT_PILOT_TAG,
    _agent_paths,
    _load_json,
    create_agent,
    update_agent,
)
from .card_kinds import playable_card_count
from .formats import OPEN
from .play_settings import PLAYBOOK_FORMATS

logger = logging.getLogger(__name__)

PILOT_NAMES = {"legacy": "Legacy pilot", "commander": "Commander pilot", "open": "Open pilot"}
REGISTRY_FILE = "format-pilots.json"
BACKGROUND = True
# A background compile runs in its own process, under the per-match memory cap, and is
# stopped after this long: one runaway deck can no longer swell the Learner itself.
PLAYBOOK_COMPILE_TIMEOUT_SECONDS = 600.0
"""Background work (compiles, startup backfill). Tests switch it off (`tests/conftest.py`)."""
STOP_POLL_SECONDS = 1.0
"""How often a background compile checks whether a game started and it must stop."""
BACKFILL_DELAY_SECONDS = 30.0
"""Startup compiles wait for the Engine to come up, and never compete with the first requests."""
BACKFILL_PAUSE_SECONDS = 5.0
"""Pause between two startup compiles, so a large library never monopolizes the server."""

_DECK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
_lock = threading.RLock()


def is_format_pilot(policy: dict[str, Any]) -> bool:
    return FORMAT_PILOT_TAG in (policy.get("tags") or [])


def _policies(root: Path) -> list[dict[str, Any]]:
    policies = []
    for path in _agent_paths(root):
        try:
            policies.append(_load_json(path))
        except ValueError:
            continue
    return policies


def find_format_pilot(
    root: Path, game_format: str, policies: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    pilots = [
        policy
        for policy in (_policies(root) if policies is None else policies)
        if is_format_pilot(policy) and policy.get("format") == game_format
    ]
    return min(pilots, key=lambda policy: str(policy.get("createdAt", "")), default=None)


def _snapshot(root: Path, deck_id: str) -> dict[str, Any] | None:
    if not _DECK_ID.fullmatch(deck_id):
        return None
    try:
        value = json.loads((root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _deck_format(root: Path, deck_id: str) -> str | None:
    snapshot = _snapshot(root, deck_id)
    return None if snapshot is None else str(snapshot.get("format", "")).casefold()


def pilot_format(root: Path, deck_id: str) -> str | None:
    """The pilot format of a downloaded deck version (`PLAYBOOK_FORMATS`), with playable cards."""
    snapshot = _snapshot(root, deck_id)
    if snapshot is None:
        return None
    game_format = str(snapshot.get("format", "")).casefold()
    cards = snapshot.get("cards")
    if game_format not in PLAYBOOK_FORMATS or not isinstance(cards, list):
        return None
    return game_format if playable_card_count(cards) > 0 else None


def library_deck_ids(root: Path) -> list[str]:
    """Every downloaded or local deck version (the snapshots the pickers list)."""
    return sorted(path.stem for path in (root / ".deepdeck" / "decks").glob("*.json"))


def _registry_path(root: Path) -> Path:
    return root / ".deepdeck" / REGISTRY_FILE


def _offered(root: Path) -> set[str]:
    try:
        value = json.loads(_registry_path(root).read_text("utf-8"))
    except (OSError, ValueError):
        return set()
    offered = value.get("offered") if isinstance(value, dict) else None
    return {str(item) for item in offered} if isinstance(offered, list) else set()


def _offer_key(deck_id: str, game_format: str) -> str:
    """Open offers are kept apart: a deck changed from Legacy to Open still joins the Open pilot."""
    return f"{OPEN}:{deck_id}" if game_format == OPEN else deck_id


def _remember(root: Path, deck_ids: Iterable[str]) -> None:
    _write_offered(root, _offered(root) | set(deck_ids))


def _write_offered(root: Path, offered: set[str]) -> None:
    path = _registry_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps({"offered": sorted(offered)}, indent=1) + "\n", "utf-8")
    pending.replace(path)


def _kept(root: Path, policy: dict[str, Any], without: str | None = None) -> list[str]:
    """The pilot's decks still downloaded in its format: a deck deleted or converted elsewhere
    is dropped, so the pilot never fails to save."""
    return [
        str(deck)
        for deck in policy.get("deckVersionIds") or []
        if str(deck) != without and _deck_format(root, str(deck)) == policy.get("format")
    ]


def attach_decks(root: Path, deck_ids: Iterable[Any]) -> list[str]:
    """Add these decks to their format pilot (created if missing) and return the ones added.

    Skipped: decks already offered once (a removal sticks), decks the pilot already masters, and
    empty decks or decks of another format. A deck another agent masters is attached too."""
    with _lock:
        offered = _offered(root)
        candidates: dict[str, str] = {}
        for deck_id in dict.fromkeys(str(value) for value in deck_ids if value):
            game_format = pilot_format(root, deck_id)
            if game_format and _offer_key(deck_id, game_format) not in offered:
                candidates[deck_id] = game_format
        if not candidates:
            return []
        policies = _policies(root)
        attached: list[str] = []
        for game_format in sorted(set(candidates.values())):
            pilot = find_format_pilot(root, game_format, policies)
            # Every deck of the format, even one that has its own pilot: the general pilot is the
            # one the pickers offer, so it must be able to play them all.
            mastered = {str(deck) for deck in (pilot or {}).get("deckVersionIds") or []}
            new = [d for d, f in candidates.items() if f == game_format and d not in mastered]
            if not new:
                continue
            if pilot is None:
                create_agent(
                    root,
                    {
                        "name": PILOT_NAMES[game_format],
                        "format": game_format,
                        "profile": "balanced",
                        "deckVersionIds": new,
                        "tags": [FORMAT_PILOT_TAG],
                        "description": (
                            f"Created automatically: plays every {game_format.title()} deck you "
                            "import. Choose its Playbook variant to play a deck with its playbook."
                        ),
                        "revisionReason": "Format pilot created for imported decks.",
                    },
                )
            else:
                update_agent(
                    root,
                    str(pilot["id"]),
                    {
                        "deckVersionIds": [*_kept(root, pilot), *new],
                        "revisionReason": "Imported decks added to the format pilot.",
                    },
                )
            attached.extend(new)
        _remember(root, [_offer_key(deck_id, candidates[deck_id]) for deck_id in attached])
        return attached


def detach_deck(root: Path, deck_id: str) -> None:
    """Drop a deleted deck from the format pilots (user agents keep blocking its deletion)."""
    with _lock:
        for policy in _policies(root):
            if is_format_pilot(policy) and deck_id in (policy.get("deckVersionIds") or []):
                update_agent(
                    root,
                    str(policy["id"]),
                    {
                        "deckVersionIds": _kept(root, policy, without=deck_id),
                        "revisionReason": "Deleted deck removed from the format pilot.",
                    },
                )


def deck_downloaded(root: Path, deck_id: Any) -> list[str]:
    """After a deck came (back) to this computer. Its copy was gone, so an earlier offer no longer
    counts: the pilot dropped the deck with its copy, not because the player removed it."""
    if isinstance(deck_id, str):
        with _lock:
            offered = _offered(root)
            _write_offered(root, offered - {deck_id, _offer_key(deck_id, OPEN)})
    return deck_imported(root, [deck_id])


def deck_imported(root: Path, deck_ids: Iterable[Any]) -> list[str]:
    """After an import: attach the decks to their format pilot and queue their playbook compile.
    Never raises; an import never fails because of its pilot."""
    try:
        attached = attach_decks(root, [value for value in deck_ids if isinstance(value, str)])
    except Exception:  # The deck is imported either way; the next startup retries.
        logger.exception("Could not add imported decks to their format pilot.")
        return []
    if attached:
        queue_compiles(root, attached)
    return attached


def deck_deleted(root: Path, deck_id: str) -> None:
    try:
        detach_deck(root, deck_id)
    except Exception:  # The deck is deleted; the pilot drops it at its next save.
        logger.exception("Could not remove deck %s from its format pilot.", deck_id)


class CompilePreempted(Exception):
    """A background compile stopped because a game started: it is queued again for later."""


def compile_deck_playbook(
    manager: Any, deck_id: str, engine_url: str, *, stop: Callable[[], bool] | None = None
) -> dict[str, Any]:
    """Compile the deck's shared generic playbook exactly as the batch worker does before a
    Playbook match (same cards, so the same key): a later match finds it current. `stop`: the
    compile is stopped (`CompilePreempted`) as soon as it returns True."""
    from .deck_playbooks import ensure_deck_playbook
    from .jobs import is_loopback_url

    game_format = pilot_format(manager.root, deck_id)
    if game_format is None:
        raise ValueError("Only Legacy, Commander and Open decks with cards have a playbook.")
    if not is_loopback_url(engine_url):
        raise ValueError("Compiling a playbook requires a loopback Engine URL.")
    name, cards = manager._cached_playtest_deck(deck_id, game_format)
    cards = manager._refresh_playtest_deck_rules(engine_url, deck_id, cards)
    if not BACKGROUND:  # Tests compile in-process.
        return ensure_deck_playbook(
            manager.root, deck_id, name.rsplit(" · ", 2)[0], cards, log=logger.info
        )
    return compile_in_child(
        Path(manager.root), deck_id, name.rsplit(" · ", 2)[0], cards, stop=stop
    )


def compile_command(spec: Path) -> list[str]:
    """The child that compiles one playbook from its spec file. From source it is this Python
    with `-m deepdeck_learner.deck_playbooks`; in the packaged Player, `sys.executable` is the
    windowed DeepDeck.exe, which takes no `-m`, so the bundled console worker runs the module."""
    from .runtime import worker_argv

    return worker_argv([sys.executable, "-m", "deepdeck_learner.deck_playbooks", str(spec)])


def compile_in_child(
    root: Path,
    deck_id: str,
    name: str,
    cards: Any,
    *,
    timeout: float = PLAYBOOK_COMPILE_TIMEOUT_SECONDS,
    stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Compile one playbook in a child process capped like a match worker, then stop it if
    it runs past `timeout`, or as soon as `stop()` is true (`CompilePreempted`): a game that
    starts never waits behind a background compile. The compile's memory goes back to the
    system when it ends."""
    from .deck_playbooks import LOCK_FILE, deck_playbook_directory, deck_playbook_status
    from .memory_guard import cap_process_memory

    with tempfile.TemporaryDirectory(prefix="deepdeck-playbook-") as folder:
        spec = Path(folder) / "spec.json"
        spec.write_text(
            json.dumps({"root": str(root), "deckId": deck_id, "name": name, "cards": cards}),
            encoding="utf-8",
        )
        process = subprocess.Popen(
            compile_command(spec),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},  # Its stderr is read as UTF-8.
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        cap_process_memory(process.pid)
        deadline = time.monotonic() + timeout

        def kill() -> None:
            # The whole tree: a virtual environment's python.exe is a launcher whose own child
            # runs the compile.
            pids = {str(process.pid)}
            with contextlib.suppress(psutil.Error):
                children = psutil.Process(process.pid).children(recursive=True)
                pids |= {str(child.pid) for child in children}
                for child in children:
                    with contextlib.suppress(psutil.Error):
                        child.kill()
            process.kill()
            process.communicate()
            # The killed child cannot remove its compile lock: drop it, so the match that
            # needs this deck compiles it at once instead of waiting for the lock to go stale.
            with contextlib.suppress(OSError, ValueError):
                lock = deck_playbook_directory(root, deck_id) / LOCK_FILE
                if lock.read_text(encoding="utf-8").strip() in pids:
                    lock.unlink()

        while True:
            try:
                _, stderr = process.communicate(
                    timeout=max(0.0, min(STOP_POLL_SECONDS, deadline - time.monotonic()))
                )
                break
            except subprocess.TimeoutExpired:
                if stop is not None and stop():
                    kill()
                    raise CompilePreempted(deck_id) from None
                if time.monotonic() >= deadline:
                    kill()
                    raise TimeoutError(
                        f"The compile ran past {timeout:.0f} s and was stopped."
                    ) from None
    if process.returncode != 0:
        lines = stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"The compile exited with {process.returncode}.")
    return deck_playbook_status(root, deck_id)


class PlaybookPrecompiler:
    """One background thread compiles the queued decks' generic playbooks, one deck at a time:
    imported decks first, then the startup backlog (paused between decks)."""

    def __init__(
        self,
        manager: Any,
        engine_url: Callable[[], str],
        *,
        compile_playbook: Callable[..., Any] = compile_deck_playbook,
        delay: float | None = None,
        pause: float | None = None,
        busy: Callable[[], bool] | None = None,
    ) -> None:
        self.manager, self.root = manager, Path(manager.root).resolve()
        self.engine_url, self.compile_playbook = engine_url, compile_playbook
        self.delay = BACKFILL_DELAY_SECONDS if delay is None else delay
        self.pause = BACKFILL_PAUSE_SECONDS if pause is None else pause
        # The backlog waits while games play (from the moment a match is queued, so through
        # its preparation): each match compiles the playbooks it needs, and compiling beside
        # a large competition would only compete with it for memory. A backlog compile
        # already running when a game starts is stopped and queued again.
        self.busy = busy or getattr(manager, "games_running", None) or (lambda: False)
        self._lock = threading.Lock()
        self._urgent: deque[str] = deque()
        self._backlog: deque[str] = deque()
        self._queued: set[str] = set()
        self._thread: threading.Thread | None = None

    def submit(self, deck_ids: Iterable[str], *, backlog: bool = False) -> None:
        with self._lock:
            for deck_id in deck_ids:
                if deck_id in self._queued:
                    continue
                self._queued.add(deck_id)
                (self._backlog if backlog else self._urgent).append(deck_id)
            if self._thread is None and self._queued:
                self._thread = threading.Thread(
                    target=self._drain, name="playbook-precompile", daemon=True
                )
                self._thread.start()

    def _next(self) -> tuple[str, bool] | None:
        with self._lock:
            if self._urgent:
                return self._urgent.popleft(), False
            if self._backlog:
                return self._backlog.popleft(), True
            self._thread = None
            return None

    def _drain(self) -> None:
        while (item := self._next()) is not None:
            deck_id, backlog = item
            if backlog:
                if self.pause:
                    time.sleep(self.pause)
                while self.busy():
                    time.sleep(self.pause or 1)
            preempted = False
            try:
                preempted = self.compile_one(deck_id, stop=self.busy if backlog else None)
            finally:
                with self._lock:
                    if preempted:  # Next in the backlog, once the games are over.
                        self._backlog.appendleft(deck_id)
                    else:
                        self._queued.discard(deck_id)

    def compile_one(self, deck_id: str, *, stop: Callable[[], bool] | None = None) -> bool:
        """Compile the deck's playbook unless it is current; True when `stop` preempted it."""
        from .deck_playbooks import deck_playbook_status

        try:
            if deck_playbook_status(self.root, deck_id)["state"] == "current":
                return False
            if stop is None:
                self.compile_playbook(self.manager, deck_id, self.engine_url())
            else:
                self.compile_playbook(self.manager, deck_id, self.engine_url(), stop=stop)
            logger.info("Compiled the playbook of deck %s.", deck_id)
        except CompilePreempted:
            logger.info("Paused the playbook compile of deck %s: a game started.", deck_id)
            return True
        except Exception as error:  # Left uncompiled: the first Playbook match compiles it.
            logger.warning("The playbook of deck %s was not compiled: %s", deck_id, error)
        return False

    def backfill(self) -> list[str]:
        """Attach the decks not offered yet; return the pilot decks that have no playbook yet."""
        from .deck_playbooks import deck_playbook_status

        try:
            attach_decks(self.root, library_deck_ids(self.root))
        except Exception:
            logger.exception("Could not add the existing decks to their format pilots.")
        missing: list[str] = []
        for game_format in sorted(PLAYBOOK_FORMATS):
            pilot = find_format_pilot(self.root, game_format)
            for deck_id in (pilot or {}).get("deckVersionIds") or []:
                try:
                    if deck_playbook_status(self.root, str(deck_id))["state"] == "missing":
                        missing.append(str(deck_id))
                except ValueError:
                    continue
        return missing

    def _backfill_then_compile(self) -> None:
        missing = self.backfill()
        if missing:
            time.sleep(self.delay)
            self.submit(missing, backlog=True)

    def start_backfill(self) -> None:
        """At startup, in the background: never blocks the server nor waits on the Engine."""
        if BACKGROUND:
            threading.Thread(
                target=self._backfill_then_compile, name="format-pilot-backfill", daemon=True
            ).start()


_precompilers: dict[Path, PlaybookPrecompiler] = {}


def register_precompiler(precompiler: PlaybookPrecompiler) -> None:
    _precompilers[precompiler.root] = precompiler


def queue_compiles(root: Path, deck_ids: Iterable[str]) -> None:
    precompiler = _precompilers.get(root.resolve())
    if BACKGROUND and precompiler is not None:
        precompiler.submit(deck_ids)
