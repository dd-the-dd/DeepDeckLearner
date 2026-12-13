"""Stop an agent from repeating actions that only bring the game back to a state.

A free, repeatable activation (equip {0} between two creatures, an untap
loop, ...) stays legal, so the Engine keeps offering it, and a scorer that
likes it once likes it forever: the game never moves on. The Engine only
shortcuts loops whose iterations match and make progress
(``docs/loop-shortcut-protocol.md`` in the Engine); a ping-pong that returns
to the same state is neither.

``RepeatGuard`` remembers, per player and per window (turn, step, active
player), the public state at each of its priority decisions and the actions
taken from it. Meeting a state again means what was played from it came back
here: those actions are dropped, so the agent tries something else or
passes. A loop whose iterations change the state (a trigger draws a card,
gains life, makes a token or adds counters) is never dropped: it builds
resources, and whether that is worth it stays the scorer's call.
"""

from __future__ import annotations

import json
from typing import Any

from deepdeck_agent import Action, Decision

_PASS = "passPriority"
_ZONES = ("hand", "library", "graveyard", "exile", "commandZone")
_PERMANENT_FIELDS = (
    "instanceId",
    "controller",
    "tapped",
    "summoningSick",
    "damageMarked",
    "powerModifier",
    "toughnessModifier",
    "counters",
    "flags",
    "attachedTo",
)


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _ids(cards: Any) -> list[str]:
    if not isinstance(cards, list):
        return []
    return [str(card.get("instanceId", "")) for card in cards if isinstance(card, dict)]


def state_signature(decision: Decision) -> str:
    """The public game state, without history (events) or decision ids."""
    raw = decision.game.raw
    players = []
    for player in raw.get("players", []):
        if not isinstance(player, dict):
            continue
        battlefield = player.get("battlefield", [])
        players.append(
            {
                "id": player.get("id"),
                "life": player.get("life"),
                "hasLost": player.get("hasLost"),
                "counters": player.get("counters"),
                "manaPool": player.get("manaPool"),
                "landPlaysRemaining": player.get("landPlaysRemaining"),
                "zones": {zone: _ids(player.get(zone)) for zone in _ZONES},
                "battlefield": [
                    {field: card.get(field) for field in _PERMANENT_FIELDS}
                    for card in battlefield
                    if isinstance(card, dict)
                ]
                if isinstance(battlefield, list)
                else [],
            }
        )
    return _dump(
        {
            "turn": raw.get("turnNumber"),
            "step": raw.get("step"),
            "active": raw.get("activePlayer"),
            "stack": raw.get("stack"),
            "combat": raw.get("combat"),
            "players": players,
        }
    )


def action_key(action: Action) -> str:
    """What an action does, without its option id, label or chosen mana sources."""
    return _dump(
        {
            key: value
            for key, value in action.raw.items()
            if key not in {"id", "label", "paymentSources"}
        }
    )


class RepeatGuard:
    def __init__(self) -> None:
        self._windows: dict[str, tuple[str, dict[str, set[str]]]] = {}

    def _window(self, decision: Decision) -> dict[str, set[str]]:
        raw = decision.game.raw
        window = _dump([raw.get("turnNumber"), raw.get("step"), raw.get("activePlayer")])
        current = self._windows.get(decision.player_id)
        if current is None or current[0] != window:
            current = (window, {})
            self._windows[decision.player_id] = current
        return current[1]

    def allowed(self, decision: Decision, actions: list[Action]) -> list[Action]:
        """``actions`` without those that repeat a loop; never empty if ``actions`` is not."""
        taken = self._window(decision).get(state_signature(decision), set())
        kept = [
            action for action in actions if action.kind == _PASS or action_key(action) not in taken
        ]
        return kept or actions

    def record(self, decision: Decision, action: Action) -> None:
        """Remember that ``action`` was played from this decision's state."""
        if action.kind == _PASS:
            return
        self._window(decision).setdefault(state_signature(decision), set()).add(action_key(action))
