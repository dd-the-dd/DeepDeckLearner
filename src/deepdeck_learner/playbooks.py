"""Matchup playbooks of a Studio agent: compiled files in `.deepdeck/agents/<id>/playbook/`.

Files, never the database: `<my deck>__generic.json` and `<my deck>__<opponent deck>.json`
(`deepdeck_examples.playbook.compiler`), plus `overlays.json`, the user's manual edits, which
recompiling never touches. The agent process reads the same folder (it is inside the agent's
checkpoint directory) when `strategyGraph.playbook.enabled`.

A playbook is keyed by both deck versions, their compiled rules (Engine build and rule fixes)
and the code versions of the effect graph and the compiler: `compile_agent_playbooks`
recompiles the stale or missing ones and keeps the others.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from deepdeck_examples.playbook.compiler import SCHEMA, compiler_version, effect_graph_version
from deepdeck_examples.playbook.runtime import (
    OVERLAY_FILE,
    OVERLAY_SCHEMA,
    read_overlays,
    validate_overlay,
)
from deepdeck_examples.playbook.sources import PlaybookCompiler, playbook_path

from .agent_studio import find_agent
from .deck_playbooks import check_deck_playbook, deck_playbook_directory
from .jobs import JobManager, JobValidationError, is_loopback_url
from .matchup_analysis import _compiled_deck

MAX_OPPONENTS = 8
"""Opponents compiled per request: each matchup takes up to a few minutes of analysis."""


def _deck_format(manager: JobManager, deck_id: str) -> str | None:
    """The format of a downloaded deck version (its snapshot), so "Check rules" compiles a
    Commander deck as Commander when the request names no format."""
    try:
        snapshot = json.loads((manager.root / ".deepdeck" / "decks" / f"{deck_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None
    value = snapshot.get("format") if isinstance(snapshot, dict) else None
    return str(value) if value else None


def playbook_directory(root: Path, agent_id: str) -> Path:
    directory, _ = find_agent(root, agent_id)
    return directory / "playbook"


def _summary(playbook: dict[str, Any], code: dict[str, str]) -> dict[str, Any]:
    key = playbook.get("key") or {}
    return {
        "myDeck": {k: (playbook.get("myDeck") or {}).get(k) for k in ("id", "name")},
        "opponent": None if not playbook.get("opponent") else
        {k: playbook["opponent"].get(k) for k in ("id", "name")},
        "key": key,
        "stale": playbook.get("schema") != SCHEMA or any(key.get(k) != v for k, v in code.items()),
        "weights": playbook.get("weights") or {},
        "cards": playbook.get("cards") or {},
        "targets": playbook.get("targets") or {},
        "cuts": playbook.get("cuts") or {},
        "choices": playbook.get("choices") or {},
        "roles": playbook.get("roles") or {},
        "stats": playbook.get("stats") or [],
        "verdict": playbook.get("verdict") or {},
        "sequencing": playbook.get("sequencing") or {},
        "mulligan": {seat: {"baseline": (table or {}).get("baseline"), "cutBaseline": (table or {}).get("cutBaseline")}
                     for seat, table in (playbook.get("mulligan") or {}).items() if seat in {"play", "draw"}},
        "locks": playbook.get("locks") or [], "outs": playbook.get("outs") or [],
    }


def agent_playbooks(root: Path, agent_id: str) -> dict[str, Any]:
    """Every compiled playbook of the agent (staleness by code version; a rules change is found
    when compiling), and its overlays."""
    directory, policy = find_agent(root, agent_id)
    folder = directory / "playbook"
    code = {"effectGraph": effect_graph_version(), "compiler": compiler_version()}
    items = []
    if folder.is_dir():
        for path in sorted(folder.glob("*__*.json")):
            try:
                items.append(_summary(json.loads(path.read_text("utf-8")), code))
            except (OSError, ValueError):
                continue
    config = (policy.get("strategyGraph") or {}).get("playbook") or {"enabled": False}
    return {"agentId": agent_id, "config": config, "items": items, "overlays": read_overlays(folder),
            "code": code}


def compile_agent_playbooks(manager: JobManager, agent_id: str, payload: dict[str, Any],
                            default_engine_url: str) -> dict[str, Any]:
    """`payload`: `opponents` (deck version ids; default: the opponents already compiled), optional
    `format` and `engineUrl`. Compiles the generic and matchup playbooks of each of the agent's decks."""
    directory, policy = find_agent(manager.root, agent_id)
    folder = directory / "playbook"
    opponents = payload.get("opponents")
    if opponents is None:
        opponents = sorted({path.stem.split("__", 1)[1] for path in folder.glob("*__*.json")} - {"generic"}) \
            if folder.is_dir() else []
    if not isinstance(opponents, list) or not all(isinstance(o, str) and o.strip() for o in opponents):
        raise JobValidationError("opponents must be a list of deck version ids.")
    opponents = list(dict.fromkeys(o.strip() for o in opponents))
    if len(opponents) > MAX_OPPONENTS:
        raise JobValidationError(f"Compile at most {MAX_OPPONENTS} opponents at a time.")
    engine_url = str(payload.get("engineUrl") or default_engine_url)
    if not is_loopback_url(engine_url):
        raise JobValidationError("Compiling a playbook requires a loopback Engine URL.")
    game_format = str(payload.get("format") or policy.get("format") or "legacy").casefold()
    if game_format == "commander":
        # Commander is four seats: the generic playbook alone, steered toward the most
        # threatening opponent in play (`playbook.threat`); no per-opponent matchup.
        opponents = []
    mine = [str(d) for d in policy.get("deckVersionIds") or []]
    if not mine:
        raise JobValidationError("The agent has no deck to compile a playbook for.")
    decks: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for deck_id in dict.fromkeys([*mine, *opponents]):
        names[deck_id], decks[deck_id] = _compiled_deck(manager, deck_id, game_format, engine_url)
    compiler = PlaybookCompiler(decks, names=names)
    for deck_id in mine:
        for opponent in [None, *[o for o in opponents if o != deck_id]]:
            compiler.compile(deck_id, opponent, playbook_path(folder, deck_id, opponent))
    return agent_playbooks(manager.root, agent_id)


def save_playbook_overlay(root: Path, agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """`payload`: `entry` (`*` for every playbook, `generic`, or an opponent deck version id) and
    `overlay` (`runtime.validate_overlay`; an empty object removes the entry)."""
    folder = playbook_directory(root, agent_id)
    entry = str(payload.get("entry") or "").strip()
    if not entry or len(entry) > 80:
        raise ValueError("Choose the playbook the overlay applies to.")
    overlay = payload.get("overlay")
    entries = read_overlays(folder)
    if overlay:
        entries[entry] = validate_overlay(overlay)
    else:
        entries.pop(entry, None)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f"{OVERLAY_FILE}.tmp"
    temporary.write_text(json.dumps({"schema": OVERLAY_SCHEMA, "entries": entries}, indent=1), "utf-8")
    os.replace(temporary, folder / OVERLAY_FILE)
    return agent_playbooks(root, agent_id)


def check_shared_playbook(manager: JobManager, deck_id: str, payload: dict[str, Any],
                          default_engine_url: str) -> dict[str, Any]:
    """Compile the deck through the Engine (a few seconds) and compare its rules with its shared
    generic playbook (`deck_playbooks`), recording the cards whose rules changed. `payload`:
    optional `format` (default: the deck's own) and `engineUrl`."""
    deck_playbook_directory(manager.root, deck_id)  # Rejects an invalid id before any Engine call.
    engine_url = str(payload.get("engineUrl") or default_engine_url)
    if not is_loopback_url(engine_url):
        raise JobValidationError("Checking a playbook requires a loopback Engine URL.")
    game_format = str(payload.get("format") or _deck_format(manager, deck_id) or "legacy").casefold()
    _, cards = _compiled_deck(manager, deck_id, game_format, engine_url)
    return check_deck_playbook(manager.root, deck_id, cards)
