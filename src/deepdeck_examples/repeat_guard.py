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

The window also ends with the step, and the same useless activation would come back
at every step. So an activation that resolved and left the players' side of the state
as it was is spent for the turn, for that same target. And a shield that only waits for
damage (Nomads en-Kor moves the next 1 damage dealt to it) is
not offered at all when no damage is coming to its creature, unless being targeted is
what counts (Cephalid Illusionist mills three cards each time).
"""

from __future__ import annotations

import json
from typing import Any

from deepdeck_agent import Action, Card, Decision

_PASS = "passPriority"
_ACTIVATE = "activateAbility"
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


def _players(decision: Decision) -> list[dict[str, Any]]:
    """What each player has: life, zones, permanents, mana."""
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
    return players


def state_signature(decision: Decision, *, with_stack: bool = True) -> str:
    """The public game state, without history (events) or decision ids."""
    raw = decision.game.raw
    return _dump(
        {
            "turn": raw.get("turnNumber"),
            "step": raw.get("step"),
            "active": raw.get("activePlayer"),
            "stack": raw.get("stack") if with_stack else None,
            "combat": raw.get("combat"),
            "players": _players(decision),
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


def _triggers_on_target(card: Card) -> list[dict[str, Any]]:
    """Its abilities that trigger when something becomes the target of a spell or ability."""
    events = (rule.get("event") for rule in card.rules if isinstance(rule, dict))
    return [e for e in events if isinstance(e, dict) and e.get("kind") == "becameTarget"]


def _idle_shield(decision: Decision, action: Action) -> bool:
    """Whether the action only shields its own creature, and no damage is coming to it."""
    if action.kind != _ACTIVATE:
        return False
    source = decision.game.permanent(_source(action))
    rules = [
        rule
        for rule in (source.rules if source is not None else ())
        if isinstance(rule, dict) and rule.get("kind") == "activatedAbility"
    ]
    # A card with another ability to activate is left to the scorer.
    effects = [effect for rule in rules for effect in rule.get("effects") or [{}]]
    if not effects or not all(
        effect.get("kind") == "preventDamage" and effect.get("recipient") == {"kind": "self"}
        for effect in effects
    ):
        return False
    aimed = _dump(action.raw.get("targets"))
    for player in decision.game.players:
        for card in player.battlefield:
            events = _triggers_on_target(card)
            if events and (
                card.id in aimed or any(e.get("object") != {"kind": "self"} for e in events)
            ):
                return False
    raw = decision.game.raw
    if any(
        isinstance(item, dict) and str(item.get("controller")) != decision.player_id
        for item in raw.get("stack") or []
    ):
        return False
    combat = raw.get("combat")
    blocks = combat.get("blockers") if isinstance(combat, dict) else None
    return _source(action) not in _dump(blocks)


class RepeatGuard:
    def __init__(self) -> None:
        self._windows: dict[str, tuple[str, dict[str, set[str]]]] = {}
        # The last activation of each player (source, state without the stack), and the
        # sources whose activation left that state as it was: they cost nothing.
        self._activated: dict[str, tuple[str, str]] = {}
        self._free: dict[str, set[str]] = {}
        # The turn, the activations not known to have resolved (action, then source and
        # players before it), and those that resolved and changed nothing.
        self._turns: dict[str, tuple[Any, dict[str, tuple[str, str]], set[str]]] = {}

    def _window(self, decision: Decision) -> dict[str, set[str]]:
        raw = decision.game.raw
        window = _dump([raw.get("turnNumber"), raw.get("step"), raw.get("activePlayer")])
        current = self._windows.get(decision.player_id)
        if current is None or current[0] != window:
            current = (window, {})
            self._windows[decision.player_id] = current
            self._activated.pop(decision.player_id, None)
            self._free.pop(decision.player_id, None)
        return current[1]

    def allowed(self, decision: Decision, actions: list[Action]) -> list[Action]:
        """``actions`` without those that repeat a loop; never empty if ``actions`` is not."""
        taken = self._window(decision).get(state_signature(decision), set())
        waiting = self._waiting_free(decision)
        spent = self._spent(decision)
        kept = [
            action
            for action in actions
            if action.kind == _PASS
            or action_key(action) not in taken
            and not (
                action.kind == _ACTIVATE
                and (
                    _source(action) in waiting
                    or action_key(action) in spent
                    or _idle_shield(decision, action)
                )
            )
        ]
        return kept or actions

    def _turn(self, decision: Decision) -> tuple[Any, dict[str, tuple[str, str]], set[str]]:
        turn = decision.game.raw.get("turnNumber")
        current = self._turns.get(decision.player_id)
        if current is None or current[0] != turn:
            current = (turn, {}, set())
            self._turns[decision.player_id] = current
        return current

    def _spent(self, decision: Decision) -> set[str]:
        """The activations of this turn that resolved and left every player as they were."""
        _, pending, spent = self._turn(decision)
        waiting = {
            str((item.get("card") or {}).get("instanceId", ""))
            for item in decision.game.raw.get("stack") or []
            if isinstance(item, dict)
        }
        now = _dump(_players(decision)) if pending else ""
        for key, (source, before) in list(pending.items()):
            if source not in waiting:
                del pending[key]
                if before == now:
                    spent.add(key)
        return spent

    def _waiting_free(self, decision: Decision) -> set[str]:
        """The sources of free activations that wait to resolve (see the module's text)."""
        waiting = _waiting_sources(decision)
        free = self._free.setdefault(decision.player_id, set())
        source, before = self._activated.get(decision.player_id, ("", ""))
        if source in waiting and before == state_signature(decision, with_stack=False):
            free.add(source)
        return free & waiting

    def record(self, decision: Decision, action: Action) -> None:
        """Remember that ``action`` was played from this decision's state."""
        if action.kind == _PASS:
            return
        self._window(decision).setdefault(state_signature(decision), set()).add(action_key(action))
        if action.kind == _ACTIVATE:
            state = state_signature(decision, with_stack=False)
            self._activated[decision.player_id] = (_source(action), state)
            before = _dump(_players(decision))
            self._turn(decision)[1][action_key(action)] = (_source(action), before)
        else:
            self._activated.pop(decision.player_id, None)
