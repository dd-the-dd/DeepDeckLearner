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

The stack is part of the state, so activating again while the first activation
still waits there never meets a state again: the pile grows, nothing resolves,
and each copy looks new. An activation that cost nothing (it changed nothing
but the stack) is therefore dropped while one from the same source waits with
no opponent's object above it: passing resolves it, and the source can be
activated again after that.

A spell cast again from the same card in one window is a loop too (the permanent comes back
to the hand each time). ``loop_shortcut.CastPile`` counts such loops; when it cannot
(``one_at_a_time``), no copy of that card is cast until what the last cast put on the stack
has resolved: a pile that always rises again would never bring what it holds.
"""

from __future__ import annotations

import json
from typing import Any

from deepdeck_agent import Action, Decision

from .loop_shortcut import card_of

_PASS = "passPriority"
_ACTIVATE = "activateAbility"
_CAST = "castSpell"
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


def state_signature(decision: Decision, *, with_stack: bool = True) -> str:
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
            "stack": raw.get("stack") if with_stack else None,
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


def _waiting_sources(decision: Decision) -> set[str]:
    """The permanents whose activated ability waits above the opponents' last object, if any."""
    waiting: set[str] = set()
    # The top of the stack is its last object.
    for item in reversed(decision.game.raw.get("stack") or []):
        if not isinstance(item, dict) or str(item.get("controller")) != decision.player_id:
            break
        card = item.get("card")
        if item.get("abilityKind") == "activatedAbility" and isinstance(card, dict):
            waiting.add(str(card.get("instanceId", "")))
    return waiting


def _source(action: Action) -> str:
    return str(action.raw.get("cardInstanceId") or "")


def _own_top(decision: Decision) -> set[str]:
    """The player's objects above the opponents' last one on the stack, if any."""
    top: set[str] = set()
    for item in reversed(decision.game.raw.get("stack") or []):
        if not isinstance(item, dict) or str(item.get("controller")) != decision.player_id:
            break
        top.add(str(item.get("id", "")))
    return top


class RepeatGuard:
    def __init__(self) -> None:
        self._windows: dict[str, tuple[str, dict[str, set[str]]]] = {}
        # The last activation of each player (source, state without the stack), and the
        # sources whose activation left that state as it was: they cost nothing.
        self._activated: dict[str, tuple[str, str]] = {}
        self._free: dict[str, set[str]] = {}
        # The cards each player cast in the window: the instances, and per card what the
        # player had on top of the stack when it was last cast.
        self._cast: dict[str, dict[str, tuple[set[str], set[str]]]] = {}

    def _window(self, decision: Decision) -> dict[str, set[str]]:
        raw = decision.game.raw
        window = _dump([raw.get("turnNumber"), raw.get("step"), raw.get("activePlayer")])
        current = self._windows.get(decision.player_id)
        if current is None or current[0] != window:
            current = (window, {})
            self._windows[decision.player_id] = current
            self._activated.pop(decision.player_id, None)
            self._free.pop(decision.player_id, None)
            self._cast.pop(decision.player_id, None)
        return current[1]

    def allowed(
        self, decision: Decision, actions: list[Action], *, one_at_a_time: bool = False
    ) -> list[Action]:
        """``actions`` without those that repeat a loop; never empty if ``actions`` is not."""
        taken = self._window(decision).get(state_signature(decision), set())
        waiting = self._waiting_free(decision)
        unresolved = self._unresolved_casts(decision, actions) if one_at_a_time else set()
        kept = [
            action
            for action in actions
            if action.kind == _PASS
            or action_key(action) not in taken
            and not (action.kind == _ACTIVATE and _source(action) in waiting)
            and not (action.kind == _CAST and card_of(action) in unresolved)
        ]
        return kept or actions

    def _waiting_free(self, decision: Decision) -> set[str]:
        """The sources of free activations that wait to resolve (see the module's text)."""
        waiting = _waiting_sources(decision)
        free = self._free.setdefault(decision.player_id, set())
        source, before = self._activated.get(decision.player_id, ("", ""))
        if source in waiting and before == state_signature(decision, with_stack=False):
            free.add(source)
        return free & waiting

    def _unresolved_casts(self, decision: Decision, actions: list[Action]) -> set[str]:
        """The cards cast in a loop whose last cast still has something of its own to resolve."""
        cast = self._cast.get(decision.player_id, {})
        top = _own_top(decision)
        out = set()
        for action in actions:
            source = _source(action)
            instances, below = cast.get(card_of(action), (set(), set()))
            if action.kind == _CAST and source in instances and top - below:
                out.add(card_of(action))
        return out

    def record(self, decision: Decision, action: Action) -> None:
        """Remember that ``action`` was played from this decision's state."""
        if action.kind == _PASS:
            return
        self._window(decision).setdefault(state_signature(decision), set()).add(action_key(action))
        if action.kind == _CAST and (source := _source(action)):
            cast = self._cast.setdefault(decision.player_id, {})
            instances = cast.get(card_of(action), (set(), set()))[0]
            cast[card_of(action)] = (instances | {source}, _own_top(decision))
        if action.kind == _ACTIVATE:
            state = state_signature(decision, with_stack=False)
            self._activated[decision.player_id] = (_source(action), state)
        else:
            self._activated.pop(decision.player_id, None)
