"""A process that may start over ("mill two cards; if two cards that share a color were milled this way, repeat this
process"): what one pass mills, and what must be true of the cards milled for another one. The moves are in
`petri_build_processes`; `turn_tree` asks `passes_again` of the cards its order mills, a chance node weighs `again_odds`."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from math import comb
from typing import Any

from .petri_net import Transition

CHOSEN = "chosen"
"""The colour a card in play adds to all the others: which one does not matter, they share it."""


@dataclass(frozen=True)
class Process:
    """One pass: the cards milled (`count`), and the least number of them that must share a trait (`common`): a value of
    `trait` ("colors", "cardTypes"; None: being accepted by `where` is the trait). `then`: what else a new pass does."""

    count: int
    common: int
    trait: str | None
    where: Any
    then: tuple[Mapping[str, Any], ...]


def processes(definition: Mapping[str, Any]) -> Iterator[tuple[int, Mapping[str, Any]]]:
    """The rules of a card whose effect is a process that may start over (`game_pieces` keeps the whole process of a rule
    it reads once)."""
    kept = definition.get("processes") or {}
    for index, rule in enumerate(definition.get("rules") or []):
        effects = (rule.get("effects") or []) if isinstance(rule, Mapping) else []
        own = [e for e in effects if isinstance(e, Mapping) and e.get("kind") == "repeatableProcess"]
        if index in kept:
            yield index, kept[index]
        elif len(effects) == len(own) == 1:
            yield index, own[0]


def read_process(process: Mapping[str, Any]) -> Process | None:
    """What a pass mills and what makes another one, or None when it depends on anything else than the cards milled."""
    effects = [e for e in process.get("effects") or [] if isinstance(e, Mapping)]
    mills = [e for e in effects if e.get("kind") == "mill" and e.get("bind")]
    asks = [e for e in effects if "'repeatProcess'" in repr(e)]
    if len(mills) != 1 or len(asks) != 1 or asks[0] is not effects[-1] or asks[0].get("kind") != "conditional" or asks[0].get("else"):
        return None
    count = mills[0].get("count") or {}
    test = asks[0].get("condition") or {}
    left, right = test.get("left") or {}, test.get("right") or {}
    objects, where = left.get("objects") or {}, None
    if objects.get("kind") == "filterObjects":
        objects, where = objects.get("objects") or {}, objects.get("where")
    if count.get("kind") != "integer" or test.get("kind") != "compare" or test.get("operator") != ">=" or \
            right.get("kind") != "integer" or int(right["value"]) < 1 or objects != {"kind": "boundObjects", "binding": mills[0]["bind"]}:
        return None
    if left.get("kind") == "countObjects":
        trait = None
    elif left.get("kind") == "aggregateObjects" and left.get("function") == "mostCommon" and left.get("property") in {"colors", "cardTypes"}:
        trait = str(left["property"])
    else:
        return None
    then = [e for e in asks[0].get("then") or [] if e.get("kind") != "repeatProcess"]
    return Process(int(count["value"]), int(right["value"]), trait, where, tuple(then))


def passes_again(milled: Sequence[str], again: Mapping[str, Any], painted: bool = False) -> bool:
    """Whether the cards just milled ask for another pass."""
    shared = Counter(trait for name in milled for trait in (*again["traits"].get(name, ()), *((CHOSEN,) if painted else ())))
    return max(shared.values(), default=0) >= int(again["common"])


def again_odds(marking: Mapping[str, float], t: Transition) -> float:
    """The chance that a pass is followed by another (`again:...:yes`) or not (`:no`), the cards milled being any of the
    library left: the chance that `count` cards taken from it pass the test."""
    again = t.provenance["again"]
    library = f"lib:{again['of']}:"
    groups: Counter[tuple[str, ...]] = Counter()
    for place, held in marking.items():
        if place.startswith(library) and held >= 1:
            groups[tuple(again["traits"].get(place[len(library):], ()))] += int(held)
    size, count = sum(groups.values()), again["count"]
    if size < count:
        return 0.5  # (nothing known of the library)
    held_by = sorted(groups.items())

    def failing(i: int, left: int, shared: Counter[str]) -> int:
        """The ways to take `left` cards of the groups from the i-th on without the test ever passing."""
        if left == 0:
            return 1
        if i == len(held_by):
            return 0
        traits, copies = held_by[i]
        total = 0
        for k in range(min(left, copies) + 1):
            after = shared + Counter(dict.fromkeys(traits, k))
            if max(after.values(), default=0) < again["common"]:
                total += comb(copies, k) * failing(i + 1, left - k, after)
        return total

    stops = failing(0, count, Counter()) / comb(size, count)
    return 1.0 - stops if t.provenance["passes"] else stops


def colours_every_card(rule: Mapping[str, Any]) -> bool:
    """Whether a static ability gives the cards outside the battlefield one more colour ("all cards that aren't on the
    battlefield, spells, and permanents are the chosen color in addition to their other colors")."""
    if rule.get("condition"):
        return False
    for modifier in rule.get("modifiers") or []:
        cards = modifier.get("cards") or {} if isinstance(modifier, Mapping) and modifier.get("kind") == "addCardColors" else {}
        if {"kind": "cardsOutsideBattlefield"} in (cards.get("sets") or [cards]):
            return True
    return False
