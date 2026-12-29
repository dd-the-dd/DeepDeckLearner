"""What the objects on the stack do as they resolve, read from their Engine rules alone.

Passing priority is not doing nothing: the top object resolves. An object's own program (`abilityRule`,
the card's spell rules) says what it brings, whatever put it there: a trigger, a dungeon room, a copy.
Only what is sure is read here (an integer amount, a player who is known); the rest is said to be unread.
The net has the finer reading (`net_stack.py`); an agent without a net has this one.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from deepdeck_agent import Action, Decision

QUIET = frozenset({"scry", "surveil", "lookAtTopCards", "revealCards", "shuffleLibrary", "bind", "putCards", "moveBoundCards"})
"""Effects that change no life and put nothing in play: what they arrange is not counted."""
AMOUNTS = {"loseLife": "amount", "gainLife": "amount", "dealDamage": "amount", "drawCards": "count"}


@dataclass(frozen=True)
class Told:
    """What an object does: per (what, player), how much; `whole` when each of its effects was read."""

    does: Mapping[tuple[str, str], int] = field(default_factory=dict)
    whole: bool = True


def rules_of(item: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    """The rules a stack object follows as it resolves; None for a permanent spell, or when nothing says so."""
    rule = item.get("abilityRule")
    if isinstance(rule, Mapping):
        return [rule]
    card = item.get("card")
    definition = card.get("definition") if isinstance(card, Mapping) else None
    if item.get("abilityKind") or not isinstance(definition, Mapping) or \
            not any(kind in str(definition.get("typeLine")) for kind in ("Instant", "Sorcery")):
        return None
    return [r for r in definition.get("rules") or [] if isinstance(r, Mapping) and r.get("kind") == "spellAbility"]


def _players(effect: Mapping[str, Any], item: Mapping[str, Any], seats: Sequence[str],
             each: str | None = None) -> list[str] | None:
    """The players an effect is for; `each`: the one of "each player ..." it is done for now."""
    who = next((effect[key] for key in ("player", "players", "recipient") if isinstance(effect.get(key), Mapping)), None)
    if who is None:
        return None
    controller = str(item.get("controller"))
    kind = who.get("kind")
    if kind == "controllerOf" and (who.get("object") or {}).get("kind") == "self":
        return [controller]
    if kind == "opponentsOf":
        inner = who.get("player")
        if isinstance(inner, Mapping) and not (
                inner.get("kind") == "controllerOf" and (inner.get("object") or {}).get("kind") == "self"):
            return None
        return [seat for seat in seats if seat != controller]
    if kind == "boundValue" and who.get("id") == "quantifiedPlayer":
        return [each] if each is not None else None
    if kind == "chosenTarget":
        aimed = (item.get("targets") or {}).get(str(who.get("id")))
        if isinstance(aimed, Mapping) and aimed.get("kind") == "player" and str(aimed.get("playerId")) in seats:
            return [str(aimed["playerId"])]
    return None


def told(item: Mapping[str, Any], seats: Sequence[str]) -> Told:
    """What the object does to the players' lives and hands."""
    rules = rules_of(item)
    if rules is None or not all(isinstance(r.get("effects"), list) for r in rules):
        return Told(whole=False)
    does: Counter[tuple[str, str]] = Counter()
    whole = True
    left: list[tuple[Any, str | None]] = [(e, None) for r in rules for e in r["effects"]]
    while left:
        effect, each = left.pop(0)
        kind = effect.get("kind") if isinstance(effect, Mapping) else None
        if kind in QUIET:
            continue
        if kind == "forEachPlayer" and each is None and isinstance(effect.get("effects"), list) and \
                (among := _players(effect, item, seats)) is not None:
            left += [(e, player) for player in among for e in effect["effects"]]
            continue
        if kind not in AMOUNTS:
            whole = False
            continue
        amount = effect.get(AMOUNTS[kind])
        value = amount.get("value") if isinstance(amount, Mapping) and amount.get("kind") == "integer" else None
        players = _players(effect, item, seats, each)
        if not isinstance(value, int) or players is None:
            whole = False
            continue
        for player in players:
            does["loseLife" if kind == "dealDamage" else str(kind), player] += value
    return Told(dict(does), whole)


def wins_by_itself(raw: Mapping[str, Any], me: str) -> int | None:
    """How many objects of the stack must still resolve for my opponent to be dead, when nobody does anything more;
    None when it is not enough, when I would die first, or when something on the way is not read. An object of mine
    that does something else than what is read only does that much (what it brings besides is not counted)."""
    players = [p for p in raw.get("players") or [] if isinstance(p, Mapping)]
    life = {str(p.get("id")): p.get("life") for p in players}
    if len(life) != 2 or me not in life or not all(isinstance(v, int) for v in life.values()):
        return None
    left = {q: int(str(v)) for q, v in life.items()}
    cards = {str(p.get("id")): p.get("libraryCount") for p in players}
    for done, item in enumerate(_objects(raw.get("stack")), start=1):
        says = told(item, list(left))
        if not says.whole and str(item.get("controller")) != me:
            return None
        for (what, player), amount in says.does.items():
            if what == "loseLife":
                left[player] -= amount
            elif what == "gainLife":
                left[player] += amount
            elif isinstance(size := cards.get(player), int):
                cards[player] = size - amount
        if left[me] <= 0 or isinstance(mine := cards.get(me), int) and mine < 0:
            return None
        if any(v <= 0 for q, v in left.items() if q != me):
            return done
    return None


def until_resolved(decision: Decision) -> Action | None:
    """The pass that lets the whole stack resolve: the Engine's own option for it, which asks again as soon as
    something else happens, else the plain pass (an Engine without the option, a stack of one object)."""
    whole = next((a for a in decision.actions if a.kind == "passPriority"
                  and (a.raw.get("decisions") or {}).get("passUntilStackResolves")), None)
    return whole or decision.first("passPriority")


def _objects(stack: Any) -> Iterable[Mapping[str, Any]]:
    """The stack's objects, the next one to resolve first."""
    return [item for item in reversed(stack or []) if isinstance(item, Mapping)]
