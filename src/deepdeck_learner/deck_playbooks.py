"""Per-deck playbooks shared by every agent: `.deepdeck/playbooks/<deck version>/`.

The Play tab's "<pilot> · Playbook" variant plays any pilot with the generic playbook of its
deck. The playbooks are compiled once per deck version, through the same compiler and key
as an agent's own playbooks (`deepdeck_learner.playbooks`), and kept here for every agent:

- `<deck>__generic.json`: the generic playbook (later `<deck>__<opponent>.json` too);
- `status.json`: when the deck was last checked against the Engine and compiled, and the
  last rules change found (date and card names, from the per-card digests of the key).

A rules change is only seen by compiling the deck through the Engine: at match start
(`ensure_deck_playbook`, in the batch worker) or when the deck page asks
(`check_deck_playbook`). Reading the status (`deck_playbook_status`) never calls the Engine.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from deepdeck_examples.playbook.compiler import (
    SCHEMA,
    changed_cards,
    compiler_version,
    effect_graph_version,
    playbook_key,
    stale_reason,
)
from deepdeck_examples.playbook.sources import PlaybookCompiler, playbook_path, replace_atomically

STATUS_FILE = "status.json"
LOCK_FILE = ".compile.lock"
LOCK_TIMEOUT_SECONDS = 15 * 60
"""A compile lock older than this is abandoned (a worker that died while compiling)."""
_DECK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def deck_playbook_directory(root: Path, deck_id: str) -> Path:
    if not _DECK_ID.fullmatch(deck_id) or ".." in deck_id:
        raise ValueError("Unknown deck version.")
    return root / ".deepdeck" / "playbooks" / deck_id


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=1, ensure_ascii=False), "utf-8")
    replace_atomically(temporary, path)


@contextmanager
def _compile_lock(folder: Path, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """One compile per deck at a time across worker processes; the others wait, then find the
    playbook fresh."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / LOCK_FILE
    deadline = time.monotonic() + timeout
    while True:
        try:
            handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_TIMEOUT_SECONDS:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError("Another worker is still compiling this playbook.") from None
            time.sleep(0.5)
    try:
        os.write(handle, str(os.getpid()).encode())
        os.close(handle)
        yield
    finally:
        lock.unlink(missing_ok=True)


def _code() -> dict[str, str]:
    return {"effectGraph": effect_graph_version(), "compiler": compiler_version()}


def deck_playbook_status(root: Path, deck_id: str) -> dict[str, Any]:
    """The generic playbook of a deck as last checked, without calling the Engine: `state` is
    `missing`, `code` (compiled by older code), `rules` (the Engine's rules changed since it was
    compiled; it is recompiled at the next Playbook match) or `current` (as of `checkedAt`)."""
    folder = deck_playbook_directory(root, deck_id)
    status = _read(folder / STATUS_FILE) or {}
    playbook = _read(playbook_path(folder, deck_id, None))
    code = _code()
    if playbook is None:
        state = "missing"
    else:
        key = playbook.get("key") or {}
        if playbook.get("schema") != SCHEMA or any(key.get(k) != v for k, v in code.items()):
            state = "code"
        elif status.get("state") == "rules":
            state = "rules"
        else:
            state = "current"
    return {
        "deckId": deck_id,
        "state": state,
        "compiledAt": status.get("compiledAt"),
        "compileSeconds": status.get("compileSeconds"),
        "checkedAt": status.get("checkedAt"),
        "rulesChange": status.get("rulesChange"),
        "error": status.get("error"),
    }


def _record_check(folder: Path, deck_id: str, key: Mapping[str, Any]) -> str | None:
    """Compare the stored generic playbook with `key` and write what was found in `status.json`."""
    playbook = _read(playbook_path(folder, deck_id, None))
    reason = stale_reason(playbook, key)
    status = _read(folder / STATUS_FILE) or {}
    status.update(checkedAt=_now(), state=reason or "current")
    if reason == "rules" and playbook is not None:
        previous = status.get("rulesChange") or {}
        # The same change seen again keeps the date it was first seen.
        if previous.get("rules") != key.get("rules"):
            status["rulesChange"] = {"at": _now(), "rules": key.get("rules"),
                                     "cards": changed_cards(playbook.get("key") or {}, key)}
    _write(folder / STATUS_FILE, status)
    return reason


def check_deck_playbook(root: Path, deck_id: str, cards: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Check the deck's generic playbook against its freshly compiled cards (rules changes
    included) without recompiling it."""
    folder = deck_playbook_directory(root, deck_id)
    _record_check(folder, deck_id, playbook_key(deck_id, None, cards, None))
    return deck_playbook_status(root, deck_id)


DEFERRABLE = frozenset({"code", "missing"})
"""What a table may leave to a background compile (`ensure_deck_playbook(defer=True)`): a
playbook compiled by older code (still right about this deck and its rules) or none yet."""


def ensure_deck_playbook(root: Path, deck_id: str, name: str, cards: Sequence[Mapping[str, Any]], *,
                         log: Callable[[str], None] | None = None, defer: bool = False) -> dict[str, Any]:
    """The deck's generic playbook, compiled first if it is missing or stale (about a minute);
    a fresh one is used as it is. Returns the status with `folder` and `compiled` (bool).

    `defer` (a table someone waits at): a playbook stale only because the code changed is used as
    it is, and a missing one is left out (the plain pilot plays); nothing is compiled or locked,
    and `deferred` names the reason, so the caller has it recompiled in the background. Another
    deck version or a rules change is still compiled first: the old playbook would describe cards
    that no longer play that way."""
    folder = deck_playbook_directory(root, deck_id)
    key = playbook_key(deck_id, None, cards, None)
    if defer:
        playbook = _read(playbook_path(folder, deck_id, None))
        reason = stale_reason(playbook, key)
        if reason in DEFERRABLE:
            if log:
                log(f"Using the playbook of {name} compiled by older code; it is recompiled in the background."
                    if reason == "code" else
                    f"The playbook of {name} is not compiled yet: the plain pilot plays this game while it"
                    " compiles in the background.")
            return {**deck_playbook_status(root, deck_id), "folder": str(folder), "compiled": False,
                    "deferred": reason}
    with _compile_lock(folder):
        reason = _record_check(folder, deck_id, key)
        if reason is not None:
            if log:
                log(f"Compiling the playbook of {name} ({reason}).")
            started = time.perf_counter()
            try:
                PlaybookCompiler({deck_id: cards}, names={deck_id: name}).compile(
                    deck_id, None, playbook_path(folder, deck_id, None))
            except Exception as error:
                status = _read(folder / STATUS_FILE) or {}
                _write(folder / STATUS_FILE, {**status, "error": f"{type(error).__name__}: {error}"[:300]})
                raise
            status = _read(folder / STATUS_FILE) or {}
            status.update(state="current", compiledAt=_now(), error=None,
                          compileSeconds=round(time.perf_counter() - started, 1))
            _write(folder / STATUS_FILE, status)
    return {**deck_playbook_status(root, deck_id), "folder": str(folder), "compiled": reason is not None}


if __name__ == "__main__":  # The Learner's background compile, run apart (format_pilots).
    import sys

    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ensure_deck_playbook(Path(spec["root"]), spec["deckId"], spec["name"], spec["cards"])
