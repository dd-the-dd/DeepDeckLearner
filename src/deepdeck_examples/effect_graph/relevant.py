"""Which of the many numbers a move may choose (an X) are worth a playout first.

A spell with an X is one move per value, and most of them only sit between two that matter. The values
that matter are read from the net, from what the move leads to back to the move, never from a card:

- the least and the most that can be paid;
- the least value that changes what is there: a creature dies, a hand or a library is empty, a player has
  lost, another move's condition is met (a place that held tokens is empty, or an empty one holds some);
- for each level of mana left, the most that keeps it: another card of the hand or an ability can still be
  paid (this turn, or in the opponent's), or a soft counterspell of the opponent's (its tax);
- the best score so far, when the moves have one: the lands left are not all told by what they pay.

The others are postponed, never dropped: they keep their score, and come after every
other move when the playouts are shared out.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence

from .mover import Mover
from .petri import Transition
from .petri_net import const

NUMBER = re.compile(r":n(\d+)(?=$|[@#~:^+])")
"""The number a move chose, in its id (`CastsBuilder.chosen_variants`)."""


def family(names: Iterable[str]) -> tuple[tuple[str, ...], int]:
    """The moves without the numbers they chose, and the sum of those numbers (-1: none chosen)."""
    names = tuple(names)
    numbers = [int(n) for name in names for n in NUMBER.findall(name)]
    return tuple(NUMBER.sub(":n", name) for name in names), sum(numbers) if numbers else -1


def bills(mover: Mover, marking: Mapping[str, float], taxes: Iterable[int] = ()) -> list[Transition]:
    """What mana left may still pay: the cheapest way to cast each card of the hand, each ability with a
    mana cost of a permanent in play, each tax. Only their mana is kept."""
    p = mover.player
    cheapest: dict[Hashable, tuple[float, Transition]] = {}
    for t in mover.choices:
        cost = [(place, w) for place, w in t.inputs if place.startswith("mana:")]
        if t.kind not in {"cast", "activate"} or not cost and t.generic is None:
            continue
        if t.kind == "cast" and marking.get(f"hand:{p}:{t.card}", 0.0) <= 0:
            continue
        if t.kind == "activate" and not any(marking.get(f"{zone}:{p}:{t.card}", 0.0) > 0 for zone in ("bf", "tapped")):
            continue
        amount = sum(w.value(marking) for place, w in cost if place == f"mana:{p}") + \
            (t.generic[1].value(marking) if t.generic is not None else 0.0)
        key = (t.kind, t.card, None if t.kind == "cast" else t.id.split("@", 1)[0])
        if key not in cheapest or amount < cheapest[key][0]:
            cheapest[key] = (amount, Transition(f"bill:{t.id}", "cast", p, t.card, inputs=cost, generic=t.generic))
    out = [t for _, t in cheapest.values()]
    out += [Transition(f"bill:tax:{n}", "cast", p, inputs=[(f"mana:{p}", const(n))]) for n in sorted(set(taxes)) if n > 0]
    return out


def postponed(mover: Mover, moves: Sequence[tuple[tuple[str, ...], Mapping[str, float]]],
              taxes: Iterable[int] = (), values: Sequence[float] | None = None) -> set[int]:
    """The indices of the `moves` (the plays made, the position they lead to) that differ from others
    only by a number that changes nothing in kind."""
    groups: dict[tuple[str, ...], list[tuple[int, int]]] = defaultdict(list)
    for i, (names, _) in enumerate(moves):
        base, number = family(names)
        if number >= 0:
            groups[base].append((number, i))
    taxes = tuple(taxes)
    written = mover._written
    out: set[int] = set()
    for group in groups.values():
        group.sort()
        if len(group) < 3:
            continue
        kept = {group[0][1], group[-1][1]}
        owed = bills(mover, moves[group[0][1]][1], taxes)
        there: frozenset[str] | None = None
        level: dict[frozenset[str], int] = {}
        for _, i in group:
            position = moves[i][1]
            now = frozenset(p for p, v in position.items() if v > 0 and p not in written)
            if there is not None and now != there:
                kept.add(i)
            there = now
            level[frozenset(t.id for t in owed if mover.with_mana(position, t) is not None)] = i
        kept |= set(level.values())
        if values is not None:
            kept.add(max((i for _, i in group), key=values.__getitem__))
        out |= {i for _, i in group} - kept
    return out


__all__ = ["bills", "family", "postponed"]


