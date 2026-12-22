"""The Petri net's vocabulary: steps of the turn, zones of a permanent, place names.

Owns the names every rule family shares and that depend on nothing else: the control net's steps
and the Engine's names for them, the zones a kind's creatures move through, the place names of
the phase token and of the casting windows, and the mirror of a side.
"""

from __future__ import annotations

import os
from typing import Any

STEPS = (
    "untap", "upkeep", "draw", "main1", "beginCombat", "declareAttackers", "declareBlockers",
    "firstStrikeDamage", "combatDamage", "endCombat", "main2", "end", "cleanup",
)
PRIORITY_STEPS = frozenset(STEPS) - {"untap", "cleanup"}
SORCERY_STEPS = frozenset({"main1", "main2"})
COLORS = "WUBRGC"
ENGINE_STEPS = {
    "untap": "untap", "upkeep": "upkeep", "draw": "draw", "precombatMain": "main1", "main1": "main1",
    "beginCombat": "beginCombat", "beginningOfCombat": "beginCombat", "declareAttackers": "declareAttackers",
    "declareBlockers": "declareBlockers", "combatDamage": "combatDamage", "firstStrikeDamage": "firstStrikeDamage",
    "combatDamageFirstStrike": "firstStrikeDamage", "endCombat": "endCombat", "endOfCombat": "endCombat",
    "postcombatMain": "main2",
    "main2": "main2", "end": "end", "endStep": "end", "endOfTurn": "end", "cleanup": "cleanup",
}
"""The Engine's step names to the control net's."""
UNOFFERED_STEPS = frozenset({"endOfCombat"})
"""Steps an Engine window may name but where the Engine gives no priority: an ability limited to
them is never offered there."""
PRIORITY_MOVES = frozenset({"cast", "land", "activate", "mana", "attack", "block"})
"""The kinds of a player's own moves, made only with priority (or as attackers and blockers are
declared): none comes while an effect still resolves (`discard_requests`)."""


def phase_place(player: str, step: str) -> str:
    return f"phase:{player}:{step}"


def sorcery_window(player: str) -> str:
    return f"window:sorcery:{player}"


def holds_priority() -> bool:
    """`DEEPDECK_HOLD_PRIORITY`: whether I may act while a trigger of mine waits (`Mover.answers`)."""
    return os.environ.get("DEEPDECK_HOLD_PRIORITY", "").strip().lower() in {"1", "on", "true"}


def instant_window(player: str) -> str:
    return f"window:instant:{player}"


BATTLEFIELD_ZONES = ("bf", "tapped", "new", "atk", "blocking")
IN_PLAY_ZONES = (*BATTLEFIELD_ZONES, "struck", "done")
"""Every place of a kind a creature on the battlefield is in, but a blocked attacker's pair place
(`net.pairs`, `in_play_places`): between a double strike's hits (`struck`) and once it has dealt
its combat damage (`done`) an attacker is still on the battlefield, and still attacking."""
IDLE_ZONES = ("bf", "tapped", "new")
"""Where a creature out of combat is: ready, tapped, or arrived this turn."""
SACRIFICE_ZONES = (*IDLE_ZONES, "atk", "done")
"""Where a creature may be sacrificed from: ready, tapped, just arrived, or attacking unblocked
(before or after its combat damage; it then deals none). A blocked or blocking creature is held by
its block pair, which the net does not undo."""

BONUS_ZONES = ("boost", "tough", "boostEot", "toughEot")
"""A kind's power and toughness bonuses: lasting (`boost`, `tough`: an Aura, counters, the live
difference the Engine shows) and until end of turn (`boostEot`, `toughEot`: a pump on itself)."""


COMBAT_SCRATCH = ("owedA", "owedB", "owedH", "help", "helped", "helpTough", "firstB", "fallen", "gone",
                  "carried", "marked", "assigned", "takeLethal", "takeRest", "split", "pool", "blockedKind")
"""The combat bookkeeping places of an attacking player, dropped at the end of combat."""


def _other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def _mirrored_place(place: str) -> str:
    """A place seen from the other player's side (`res:me:...` <-> `res:opponent:...`)."""
    parts = place.split(":")
    return ":".join(_other(part) if part in {"me", "opponent"} else part for part in parts)


def _mirrored_arcs(entry: tuple[Any, Any, Any]) -> tuple[Any, Any, Any]:
    """An ability's arcs and target picks as its controller's opponent would have them: an
    ability of a card that changed sides (`picked_enters`)."""
    inputs, outputs, picks = entry
    return [(_mirrored_place(p), w) for p, w in inputs], [(_mirrored_place(p), w) for p, w in outputs], [({**edge, "from": _mirrored_place(str(edge.get("from"))),
                                           "to": _mirrored_place(str(edge.get("to")))}, how, what)
                                          for edge, how, what in picks]


KNOWN_DEPTH = 3
"""How many cards on top of a library the net keeps known in order (`known_library_order`), at
least: `known_library_depth` makes room for the cards a decision shows."""
KNOWN_DEPTH_CAP = 8
"""How many at most: each level is a place per card name of the library, and each move that puts
a card on top moves every level down."""
