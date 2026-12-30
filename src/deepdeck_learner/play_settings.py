"""The supported local-session controls, separate from League time controls."""

from __future__ import annotations

import re
import secrets
from typing import Any

from .formats import FORMATS

MAX_SEED = 2**31 - 1
PLAYBOOK_FORMATS = frozenset(FORMATS)
"""Formats whose pilots get the "<pilot> · Playbook" variant (the deck's shared generic playbook;
in Commander it leans toward the most threatening opponent, see `deepdeck_examples.playbook.threat`)."""
TREE_SECONDS = ("0.4", "1", "2", "5", "10", "20")
TREE_KNOWS = {"known": "known deck", "discover": "guessed deck"}
TREE_VARIANTS = {f"v5-{knows}-{seconds}s": f"Playbook v5 {said} {seconds}s"
                 for knows, said in TREE_KNOWS.items() for seconds in TREE_SECONDS}
"""Playbook v5 (`deepdeck_examples.net_tree`), an experiment: v3.2's moves played out over four turns with
a stack and answers. It knows the opponent's list (never its hand) or guesses it from the cards seen, and
thinks for so many seconds at most."""
PLAYBOOK_LABELS = {"v1": "Playbook", "v2": "Playbook v2", "v3": "Playbook v3", "v3.1": "Playbook v3.1",
                   "v3.2": "Playbook v3.2", "v4": "Playbook v4", **TREE_VARIANTS}
"""Playbook v2: the same shared playbook, plus the cast scorer (`deepdeck_examples.cast_scorer`).
Playbook v3: a search in the card effect net picks the action, Playbook v2 as its fallback
(`deepdeck_examples.net_planner`). Playbook v3.1: v3 against an opponent who answers (an AND-OR
search, `deepdeck_examples.net_adversary`). Playbook v3.2: the line with the best expected win
share, probability x value over the opponent's scenarios (`deepdeck_examples.net_value`); the
web app does not offer it yet (a seat's `playbook: "v3.2"` selects it). Playbook v4: v3.2's
search valued by who wins first (`effect_graph.first_to_win`), an experiment, not offered either."""


def playbook_variant(value: Any) -> str | None:
    """A seat's or entrant's `playbook` field: True is "v1" (as stored before v2 existed),
    "v2" is Playbook v2, "v3" Playbook v3, "v3.1" Playbook v3.1, "v3.2" Playbook v3.2, "v4" Playbook v4; anything else
    is the plain pilot."""
    if value is True:
        return "v1"
    return value if value in ("v2", "v3", "v3.1", "v3.2", "v4", *TREE_VARIANTS) else None


def playbook_field(variant: str | None) -> dict[str, Any]:
    """The stored `playbook` field of a variant: v1 keeps `True`, so older readers still see it."""
    if variant is None:
        return {}
    return {"playbook": True if variant == "v1" else variant}


def playbook_suffix(variant: str | None) -> str:
    return f" · {PLAYBOOK_LABELS[variant]}" if variant else ""


def with_playbook_suffix(name: str, variant: str | None) -> str:
    """Show the variant in a name, unless it already does (an entrant may sit next to its
    plain pilot and its other Playbook variant)."""
    if variant is None:
        return name
    folded = name.casefold()
    shown = bool(re.search(rf"playbook {re.escape(variant)}(?![\w.])", folded)) if variant != "v1" else (
        "playbook" in folded and not any(f"playbook {v}" in folded for v in PLAYBOOK_LABELS)
    )
    if variant in TREE_VARIANTS:
        shown = TREE_VARIANTS[variant].casefold() in folded
    suffix = playbook_suffix(variant)
    return name if shown else f"{name[: 100 - len(suffix)]}{suffix}"


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be a whole number between {minimum} and {maximum}.")
    return int(value)


DEFAULT_MATCH_TIMEOUT_SECONDS = 1_200
"""For a match between agents only: two that think 10 s per decision need about 10 minutes."""


TURNS_PER_PLAYER = 30
"""The Engine counts the turn of each player: 30 rounds of a table of four are 120 turns."""


def turn_limit(value: Any, seats: int) -> int:
    turns = _integer(value, "Turn limit", 20, 2_000)
    return max(turns, TURNS_PER_PLAYER * seats) if seats > 2 else turns


def match_timeout(value: Any) -> int:
    return _integer(value, "Match safety limit in seconds", 30, 43_200)


def local_play_settings(payload: dict[str, Any], *, seats: int, has_human: bool) -> dict[str, Any]:
    seed = payload.get("seed")
    if seed is None:
        seed = secrets.randbelow(MAX_SEED + 1)
    seed = _integer(seed, "Shuffle seed", 0, MAX_SEED)
    ai_speed = payload.get("ai_speed", "1ms")
    if ai_speed not in ("1ms", "10ms", "100ms", "1s", "10s"):
        raise ValueError("Choose an AI rhythm of 1ms, 10ms or 100ms.")
    starting = payload.get("starting_seat", "rotate")
    if starting not in ("rotate", "random"):
        starting = _integer(starting, "Opening seat", 1, seats)
    idle = payload.get("human_decision_timeout_seconds")
    if idle is not None:
        idle = _integer(idle, "Human inactivity limit in seconds", 5, 600)
        if not has_human:
            raise ValueError("A human inactivity limit needs a human seat.")
    limit = payload.get(
        "match_timeout_seconds", None if has_human else DEFAULT_MATCH_TIMEOUT_SECONDS
    )
    if limit is not None:
        limit = match_timeout(limit)
    elif not has_human:
        raise ValueError("AI-only matches need a match safety limit.")
    return {
        "version": "deepdeck-local-play/v1",
        "firstSeed": seed,
        "seedSource": "random" if payload.get("seed") is None else "explicit",
        "startingSeat": starting,
        "aiSpeed": ai_speed,
        "maxTurns": turn_limit(payload.get("max_turns", 60), seats),
        "humanDecisionTimeoutSeconds": idle,
        "matchTimeoutSeconds": limit,
    }


def game_seed(spec: dict[str, Any], game_index: int) -> int:
    # Existing v1 batch files used base+index. New specs make the first seed
    # explicit so a user-entered seed is the actual first game's shuffle seed.
    first = int(spec.get("firstSeed", int(spec["seed"]) + 1))
    return first + game_index - 1
