"""Entity labels and launch-time selection, separate from card strategy tags."""

from __future__ import annotations

import json
import random
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any


def labels(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 30:
        raise ValueError("Tags and collections must be lists of at most 30 labels.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not 1 <= len(item.strip()) <= 64:
            raise ValueError("Each tag or collection must contain 1 to 64 characters.")
        label = item.strip().casefold()
        if label not in result:
            result.append(label)
    return result


def matches(entity: dict[str, Any], seat: dict[str, Any], kind: str) -> bool:
    return all(
        set(labels(seat.get(f"{kind}_{field}"))).issubset(labels(entity.get(field)))
        for field in ("tags", "collections")
    )


_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
_AGENT_ID = re.compile(r"programmatic-[a-f0-9]{12}")


def deck_catalog(
    root: Path, game_format: str, only: Iterable[str] | None = None
) -> dict[str, dict[str, Any]]:
    """The format's deck snapshots by version id; `only`: just these ids (each file read alone)."""
    folder = root / ".deepdeck" / "decks"
    paths = (
        sorted(folder.glob("*.json"))
        if only is None
        else [folder / f"{deck_id}.json" for deck_id in sorted(set(only)) if _ID.fullmatch(deck_id)]
    )
    result = {}
    for path in paths:
        try:
            deck = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(deck, dict) and deck.get("format") == game_format:
                result[path.stem] = deck
        except (OSError, ValueError):
            continue
    return result


def _named(seats: list[Any]) -> tuple[set[str], set[str]] | None:
    """The deck and agent ids of seats that all name them (no random draw), else None."""
    decks: set[str] = set()
    agents: set[str] = set()
    for seat in seats:
        if not isinstance(seat, dict):
            return None
        deck_id = str(seat.get("deck_id", "random")) or "random"
        if deck_id == "random" or not _ID.fullmatch(deck_id):
            return None
        decks.add(deck_id)
        if seat.get("kind") != "human":
            agent_id = str(seat.get("agent_id", ""))
            if not _AGENT_ID.fullmatch(agent_id):
                return None
            agents.add(agent_id)
    return decks, agents


def _named_agents(root: Path, agent_ids: set[str]) -> list[dict[str, Any]] | None:
    """These agents' policies as the full scan reads them (`agent_studio._load_json`); None when
    one is not at its usual place, so the caller scans every agent as before."""
    from .agent_studio import _load_json

    agents = []
    for agent_id in sorted(agent_ids):
        path = root / ".deepdeck" / "agents" / agent_id / "agent.json"
        if not path.is_file():
            return None
        try:
            policy = _load_json(path)
        except ValueError:
            return None
        if policy.get("id") != agent_id:
            return None
        agents.append(policy)
    return agents


def resolve_seats(
    root: Path, seats: list[dict[str, Any]], game_format: str, seed: int
) -> list[dict[str, Any]]:
    """Freeze candidates before execution; never widen an empty filtered pool.

    A deck that cannot be made legal in the format is never drawn at random, and choosing it
    is refused with its reason (the deck pickers show it disabled)."""
    from .agent_studio import is_general_agent, list_agents
    from .deck_legality import check, describe

    rng = random.Random(seed)
    # Seats that name their agent and deck read only those files (a table opens in milliseconds
    # instead of reading every deck and agent); a random or filtered seat scans them all. The
    # checks below are the same either way: a named seat only ever looks at what it names.
    named = _named(seats)
    agents = _named_agents(root, named[1]) if named else None
    if named is not None and agents is not None:
        decks = deck_catalog(root, game_format, only=named[0])
    else:
        decks = deck_catalog(root, game_format)
        agents = list_agents(root)
    reports: dict[str, dict[str, Any]] = {}

    def illegal(key: str) -> bool:
        if not decks[key].get("cards"):  # No card list to judge: the launch reports it.
            return False
        if key not in reports:  # Cached card legalities, as in the pickers: no Scryfall wait.
            reports[key] = check(root, decks[key], fetch=False)
        return bool(reports[key]["status"] == "illegal")
    agents = sorted(agents, key=lambda agent: agent["id"])
    resolved = []
    for index, source in enumerate(seats, 1):
        if not isinstance(source, dict):
            raise ValueError(f"Seat {index} is invalid.")
        seat = dict(source)
        deck_id = str(seat.get("deck_id", "random")) or "random"
        if deck_id != "random" and deck_id in decks and illegal(deck_id):
            name = str(decks[deck_id].get("name") or deck_id)
            raise ValueError(
                f"Seat {index}: {name} is not legal in {game_format.title()}: "
                f"{describe(reports[deck_id]).rstrip('.')}. Fix it in Decks or choose another deck."
            )

        def eligible_decks(
            agent: dict[str, Any] | None,
            deck_id: str = deck_id,
            seat: dict[str, Any] = seat,
        ) -> list[str]:
            mastered = set(agent.get("deckVersionIds", [])) if agent else set(decks)
            return sorted(
                key
                for key, deck in decks.items()
                if key in mastered
                and (deck_id == "random" or key == deck_id)
                and matches(deck, seat, "deck")
                and not illegal(key)
            )

        if seat.get("kind") == "human":
            human_candidates = eligible_decks(None)
            if not human_candidates:
                raise ValueError(
                    f"Seat {index}: no legal local or imported deck matches the selected tags "
                    "or collection."
                )
            seat["deck_id"] = rng.choice(human_candidates) if deck_id == "random" else deck_id
            seat["_selection"] = {"deckCandidates": human_candidates, "requestedDeck": deck_id}
        else:
            agent_id = str(seat.get("agent_id", ""))
            candidates = [
                agent
                for agent in agents
                if agent.get("format") == game_format
                and (agent_id == "random" or agent["id"] == agent_id)
                and matches(agent, seat, "agent")
                and eligible_decks(agent)
            ]
            if agent_id == "random" and any(is_general_agent(item) for item in candidates):
                # A random agent is a general one: a deck's own pilot is not drawn.
                candidates = [item for item in candidates if is_general_agent(item)]
            if not candidates:
                raise ValueError(
                    f"Seat {index}: no agent with a legal mastered deck matches the selected "
                    "tags or collection."
                )
            agent = rng.choice(candidates) if agent_id == "random" else candidates[0]
            seat["agent_id"] = agent["id"]
            seat["_deck_candidates"] = eligible_decks(agent)
            seat["_selection"] = {
                "agentCandidates": [item["id"] for item in candidates],
                "deckCandidates": seat["_deck_candidates"],
                "requestedAgent": agent_id,
                "requestedDeck": deck_id,
            }
            if agent_id == "random":
                seat["_agent_candidates"] = [
                    {"agent_id": item["id"], "deck_ids": eligible_decks(item)}
                    for item in candidates
                ]
        resolved.append(seat)
    return resolved
