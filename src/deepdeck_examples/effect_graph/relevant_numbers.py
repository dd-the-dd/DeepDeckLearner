"""The numbers worth trying first for a move that chooses one (an X), read backward from what it is for.

A move writes a few places, each by an amount that grows with the number. What waits on those places (a
creature dies at its toughness, a player at no life, a hand is empty) says from which number each of
them changes: those numbers matter, with the smallest, the largest its controller can pay, and the
largest that still pays for each other thing it could do (another card, an ability, the tax of a
counterspell). Between two of them nothing changes in kind. The others stay possible, tried last.
Nothing is played to find them: each condition is read on the position the number would leave.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from .numbers import OPEN, _template
from .petri_net import PetriNet, Transition, expr_reads
from .relevant import bills

if TYPE_CHECKING:
    from .mover import Mover

Condition = tuple[Any, ...]
"""A guard: (place, ">=" or "<=", weight). Or as much asked for as there is (a discard of X cards, from a hand of
fewer): (place asking, "asks", tokens it gives for one, place asked, what one takes there)."""


def met(condition: Condition, marking: Mapping[str, float]) -> bool:
    place, op, amount, *asked = condition
    here = marking.get(place, 0.0)
    if op == "asks":
        source, taken = asked
        return bool(here * taken >= marking.get(source, 0.0) * amount)
    return bool(here >= amount.value(marking) if op == ">=" else here <= amount.value(marking))


class Watch:
    """What a net does by itself when a place changes: the conditions of its moves nobody chooses to make
    (a death, a loss), and of those that answer a request (cards to discard), by the places they read."""

    def __init__(self, net: PetriNet) -> None:
        self.by_place: dict[str, list[Condition]] = defaultdict(list)
        seen: set[tuple[Any, ...]] = set()

        def add(places: Iterable[str], condition: Condition) -> None:
            if condition not in seen:
                seen.add(condition)
                for place in places:
                    self.by_place[place].append(condition)

        for t in net.transitions.values():
            if t.urgent:
                for p, w in (*t.inputs, *t.reads):
                    add({p} | expr_reads(w), (p, ">=", w))
                for g in t.guards:
                    add({g.place} | expr_reads(g.rhs), (g.place, g.op, g.rhs))
            if t.urgent or t.provenance.get("request") or t.kind in ("discard", "draw", "trigger"):
                fixed = [(p, w.constant() or 0.0) for p, w in t.inputs if not p.startswith("mana:")]
                for asked, each in fixed:
                    for source, taken in fixed:
                        if asked != source and each > 0 and taken > 0:
                            add((asked,), (asked, "asks", each, source, taken))


def _changes(least: int, most: int, holds: Callable[[int], bool]) -> int | None:
    """The first number from `least` to `most` where `holds` is not what it is at `least`; None when it never changes
    (a condition on amounts that grow evenly changes once)."""
    first = holds(least)
    if holds(most) == first:
        return None
    low, high = least, most
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if holds(middle) == first else (low, middle)
    return high


def _written(t: Transition, n: int) -> frozenset[str]:
    """The places a move writes, whatever its number names them after."""
    return frozenset(_template(p, str(t.provenance.get(OPEN)), n) for p, _ in t.outputs)


def relevant(mover: Mover, watch: Watch, marking: Mapping[str, float], moves: Mapping[int, Transition],
             taxes: Iterable[int] = (), known: dict[tuple[Any, ...], bool] | None = None) -> list[int]:
    """Of the `moves` of one choice of a number, all payable at `marking`, the numbers that matter there. `known`:
    what the mana left pays for, shared by the choices read at `marking`."""
    paid = {} if known is None else known
    numbers = sorted(moves)
    if len(numbers) < 3:
        return numbers
    least, most = numbers[0], numbers[-1]
    kept = {least, most}
    left: dict[tuple[int, bool], dict[str, float]] = {}

    def after(n: int, best: bool = False) -> dict[str, float]:
        """The position once the move is paid for and its effects are written, before anything follows. `best`: paid
        as the move is (what is left matters), else in any way."""
        n = min(numbers, key=lambda x: (abs(x - n), x))
        if (n, best) not in left:
            steps = (mover.best_payment(marking, moves[n])[0] if best else mover.with_mana(marking, moves[n])) or []
            current: dict[str, float] = dict(marking)
            for step in steps:
                current = mover.net.fire(current, step.transition)
            current = mover.net.fire(current, moves[n])
            for place in mover.net.waiting(current)[:1]:  # what it does, once it resolves
                resolved = next((t for t in mover.net.resolving(place) if mover.net.enabled(current, t)), None)
                current = current if resolved is None else mover.net.fire(current, resolved)
            left[n, best] = current
        return left[n, best]

    low, high = after(least), after(most)
    moved = [p for p in low.keys() | high.keys() if low.get(p, 0.0) != high.get(p, 0.0)]
    # a number that writes other places than the one before (a lock on one mana value), or the first that gives any
    places = {n: _written(moves[n], n) for n in numbers}
    kept |= {n for before, n in zip(numbers, numbers[1:], strict=False) if places[before] != places[n]}
    for place in moved:
        if place not in mover._written and (low.get(place, 0.0) <= 0 or high.get(place, 0.0) <= 0):
            n = _changes(least, most, lambda x, p=place: after(x).get(p, 0.0) > 0)  # type: ignore[misc]
            if n is not None:
                kept.add(n)
    for condition in {c for p in moved for c in watch.by_place.get(p, ())}:
        n = _changes(least, most, lambda x, c=condition: met(c, after(x)))  # type: ignore[misc]
        if n is not None:
            kept.add(n)
    owed = bills(mover, low, taxes)
    reads = {b.id: sorted({p for w in (*(w for _, w in b.inputs), *((b.generic[1],) if b.generic else ())) for p in expr_reads(w)})
             for b in owed}

    def pays(n: int, bill: Transition, best: bool = True) -> bool:
        then = after(n, best)
        key = (bill.id, *[then.get(p, 0.0) for p in (*mover._mana_reads, *reads[bill.id])])
        if key not in paid:
            paid[key] = mover.with_mana(then, bill) is not None
        return paid[key]

    for bill in owed:
        # the last one that leaves enough: found with any payment, then moved to where the move's own puts it
        n = _changes(least, most, lambda x, b=bill: pays(x, b, False))  # type: ignore[misc]
        n = (most if pays(most, bill, False) else least) if n is None else n - 1
        enough, short = (most, most) if pays(most, bill) else (n, most) if pays(n, bill) else (least, n)
        while short - enough > 1:
            middle = (enough + short) // 2
            enough, short = (middle, short) if pays(middle, bill) else (enough, middle)
        n = enough
        kept.add(n)
    return sorted(kept & set(numbers) | {max(x for x in numbers if x <= n) for n in kept})


def number_of(t: Transition) -> tuple[str, int] | None:
    """(the choice a move belongs to, the number it chose), for a choice with no maximum."""
    letter = t.provenance.get(OPEN)
    if not letter:
        return None
    n = int(t.provenance["chosen" if letter == "n" else "x"])
    return _template(t.id, str(letter), n), n


def split(mover: Mover, watch: Watch, marking: Mapping[str, float], pool: Sequence[Transition],
          taxes: Iterable[int] = ()) -> tuple[list[Transition], list[Transition]]:
    """The moves of `pool` that matter at `marking`, in order, each choice of a number by its relevant ones, and the
    others: the numbers in between."""
    families: dict[str, dict[int, Transition]] = defaultdict(dict)
    for t in pool:
        found = number_of(t)
        if found is not None:
            families[found[0]][found[1]] = t
    if not families:
        return list(pool), []
    later: set[str] = set()
    more: dict[str, list[Transition]] = {}
    known: dict[tuple[Any, ...], bool] = {}
    mover._sources_now = None
    for moves in families.values():
        paid = {n: t for n, t in moves.items() if mover.can_pay(marking, t)}
        last = moves[max(moves)]
        if last.id in {t.id for t in paid.values()}:
            more[last.id] = larger = mover.larger(marking, last)
            paid |= {int(number_of(t)[1]): t for t in larger}  # type: ignore[index]
        kept = set(relevant(mover, watch, marking, paid, taxes, known))
        later |= {t.id for n, t in moves.items() if n not in kept}
        later |= {t.id for t in more.get(last.id, ()) if number_of(t)[1] not in kept}  # type: ignore[index]
    every = [each for t in pool for each in (t, *more.get(t.id, ()))]
    return [t for t in every if t.id not in later], [t for t in every if t.id in later]


__all__ = ["Watch", "number_of", "relevant", "split"]
