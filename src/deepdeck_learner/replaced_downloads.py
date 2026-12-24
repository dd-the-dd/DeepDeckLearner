"""One copy per League deck: a synchronized deck takes the place of its downloaded lists.

A League deck can reach this computer twice: as a read-only list (a published version, kept under
its version id) and, once synchronized, as an editable deck linked to the League. The linked deck
is the one to keep. Its older lists leave the library, and the agents that played them play it."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .agent_studio import list_agents, update_agent
from .deck_workshop import find_deck, list_decks

logger = logging.getLogger(__name__)


def replaced_folder(root: Path) -> Path:
    """Where replaced lists are kept: nothing is erased."""
    return root / ".deepdeck" / "replaced-decks"


def _downloads(root: Path) -> dict[tuple[str, str], list[Path]]:
    """The downloaded lists of each League deck, by deck and format."""
    result: dict[tuple[str, str], list[Path]] = {}
    for path in (root / ".deepdeck" / "decks").glob("*.json"):
        if path.stem.startswith("localdeck-"):
            continue
        try:
            deck = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(deck, dict) and deck.get("deckId"):
            key = (str(deck["deckId"]), str(deck.get("format")).lower())
            result.setdefault(key, []).append(path)
    return result


def replace_downloads(root: Path, in_use: set[str] | None = None) -> dict[str, str]:
    """Replace the lists of synchronized decks; return replaced id -> local deck id.

    `in_use` lists stay: an unfinished competition still draws them. So does a list of another
    format than the deck has now: its agents could not play the new one."""
    downloads = _downloads(root)
    if not downloads:
        return {}
    replaced: dict[str, str] = {}
    paths: dict[str, Path] = {}
    for summary in list_decks(root):
        deck = find_deck(root, str(summary["id"]))
        key = (str((deck.get("sync") or {}).get("deckId")), str(deck.get("format")).lower())
        for path in downloads.get(key, []):
            if path.stem not in (in_use or set()):
                replaced[path.stem], paths[path.stem] = str(summary["id"]), path
    if not replaced:
        return {}
    for agent in list_agents(root):
        ids = [str(value) for value in agent.get("deckVersionIds") or []]
        if replaced.keys().isdisjoint(ids):
            continue
        change: dict[str, Any] = {
            "deckVersionIds": list(dict.fromkeys(replaced.get(value, value) for value in ids)),
            "revisionReason": "Downloaded lists replaced by the synchronized decks.",
        }
        try:
            update_agent(root, str(agent["id"]), change)
        except (OSError, ValueError):
            # The agent keeps its lists rather than losing its decks.
            logger.exception("Could not move %s to its synchronized decks.", agent.get("name"))
            for value in ids:
                replaced.pop(value, None)
    folder = replaced_folder(root)
    folder.mkdir(parents=True, exist_ok=True)
    for value in replaced:
        paths[value].replace(folder / paths[value].name)
    return replaced
