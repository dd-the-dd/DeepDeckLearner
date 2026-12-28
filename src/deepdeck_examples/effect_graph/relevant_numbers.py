"""The numbers worth trying first for a move that chooses one (an X), read backward from what it is for.

A move writes a few places, each by an amount that grows with the number. What waits on those places (a
creature dies at its toughness, a player at no life, a hand is empty) says from which number each of
them changes: those numbers matter, with the smallest, the largest its controller can pay, and the
largest that still pays for each other thing it could do (another card, an ability, the tax of a
counterspell). Between two of them nothing changes in kind. The others stay possible, tried last.
Nothing is paid for to find them: each condition is read on the position the number would leave, and
the mana left is counted. Only the numbers found are then paid for (`Doubt`).
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .numbers import OPEN, _template
from .petri_net import PetriNet, Transition, expr_reads
from .relevant import bills
from .search import PLENTY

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


@dataclass
class Doubt:
    """A number kept because all the mana there is, less what it takes, is enough for some `bills`. Its payment may
    leave less (a colour short): the number that does leave enough is then a smaller one, read once this one is paid."""

    moves: Mapping[int, Transition]
    number: int
    bills: list[Transition]

    def settle(self, mover: Mover, marking: Mapping[str, float]) -> list[Transition]:
        """The other moves to read: for each bill that `number` does not leave enough for, the last that does."""
        numbers = sorted(self.moves)
        mover._sources_now = None  # (other positions may have been read since)

        def pays(n: int, bill: Transition) -> bool:
            move = self.moves[numbers[n]]
            current: Mapping[str, float] = marking
            for step in mover.best_payment(marking, move)[0] or []:
                current = mover.net.fire(current, step.transition)
            return mover.can_pay_now(_done(mover, current, move), bill)

        out = {}
        for bill in self.bills:
            # one by one, from the most the mana there is allows: a payment that taps a land making a lot may leave
            # less for a number than for the next
            n = numbers.index(self.number)
            while n > 0 and not pays(n, bill):
                n -= 1
            if numbers[n] != self.number:
                out[numbers[n]] = self.moves[numbers[n]]
        return list(out.values())


@dataclass
class Order:
    """The moves of a position in the order to read them: those that matter, then the others."""

    first: list[Transition]
    later: list[Transition]
    doubts: dict[str, Doubt]
    """By move of `first`, what its payment may show missing (`Doubt.settle`)."""


def _done(mover: Mover, marking: Mapping[str, float], move: Transition) -> dict[str, float]:
    """The position once `move`, payable at `marking`, has done what it does, before anything follows."""
    current = mover.net.fire(marking, move)
    for place in mover.net.waiting(current)[:1]:
        resolved = next((t for t in mover.net.resolving(place) if mover.net.enabled(current, t)), None)
        current = current if resolved is None else mover.net.fire(current, resolved)
    return current


def relevant(mover: Mover, watch: Watch, marking: Mapping[str, float], moves: Mapping[int, Transition],
             taxes: Iterable[int] = ()) -> tuple[list[int], list[Doubt]]:
    """Of the `moves` of one choice of a number, all payable at `marking`, the numbers that matter there. None is paid
    for: what it changes does not depend on the sources tapped, and the mana left is the mana there is less its cost."""
    numbers = sorted(moves)
    if len(numbers) < 3:
        return numbers, []
    least, most = numbers[0], numbers[-1]
    kept = {least, most}
    rich = {**marking, **dict.fromkeys(mover.mana_places, PLENTY)}
    pool = f"mana:{mover.player}"
    done: dict[int, dict[str, float]] = {}

    def after(n: int) -> dict[str, float]:
        n = min(numbers, key=lambda x: (abs(x - n), x))
        if n not in done:
            done[n] = _done(mover, rich, moves[n])
        return done[n]

    low, high = after(least), after(most)
    mana = set(mover.mana_places)
    moved = [p for p in low.keys() | high.keys() if p not in mana and low.get(p, 0.0) != high.get(p, 0.0)]
    # a number that writes other places than the one before (a lock on one mana value), or the first that gives any
    places = {n: _written(moves[n], n) for n in numbers}
    kept |= {n for before, n in zip(numbers, numbers[1:], strict=False) if places[before] != places[n]}
    for place in moved:
        if low.get(place, 0.0) <= 0 or high.get(place, 0.0) <= 0:
            n = _changes(least, most, lambda x, p=place: after(x).get(p, 0.0) > 0)  # type: ignore[misc]
            if n is not None:
                kept.add(n)
    for condition in {c for p in moved for c in watch.by_place.get(p, ())}:
        n = _changes(least, most, lambda x, c=condition: met(c, after(x)))  # type: ignore[misc]
        if n is not None:
            kept.add(n)

    def left(n: int) -> float:
        """The mana there is once the move is paid for and done, whatever its colours."""
        then = after(n)
        return marking.get(pool, 0.0) + then.get(pool, 0.0) - PLENTY + mover.mana_there({**then, **here})

    here = {p: marking.get(p, 0.0) for p in mana}
    doubts: dict[int, Doubt] = {}
    for bill in bills(mover, low, taxes):
        due = sum(w.value(low) for p, w in bill.inputs if p == pool) + (bill.generic[1].value(low) if bill.generic else 0.0)
        n = _changes(least, most, lambda x, due=due: left(x) >= due)  # type: ignore[misc]
        n = (most if left(most) >= due else least) if n is None else n - 1
        n = max(x for x in numbers if x <= n)
        kept.add(n)
        if n > least:
            doubts.setdefault(n, Doubt(moves, n, [])).bills.append(bill)
    return sorted(kept & set(numbers) | {max(x for x in numbers if x <= n) for n in kept}), list(doubts.values())


def number_of(t: Transition) -> tuple[str, int] | None:
    """(the choice a move belongs to, the number it chose), for a choice with no maximum."""
    letter = t.provenance.get(OPEN)
    if not letter:
        return None
    n = int(t.provenance["chosen" if letter == "n" else "x"])
    return _template(t.id, str(letter), n), n


def order(mover: Mover, watch: Watch, marking: Mapping[str, float], pool: Sequence[Transition],
          taxes: Iterable[int] = ()) -> Order:
    """The moves of `pool` that matter at `marking`, each choice of a number by its relevant ones, and the others: the
    numbers in between. No move is paid for yet: `Order.doubts` says what paying for one may change."""
    families: dict[str, dict[int, Transition]] = defaultdict(dict)
    for t in pool:
        found = number_of(t)
        if found is not None:
            families[found[0]][found[1]] = t
    if not families:
        return Order(list(pool), [], {})
    later: set[str] = set()
    more: dict[str, list[Transition]] = {}
    doubts: dict[str, Doubt] = {}
    mover._sources_now = None
    for moves in families.values():
        # (more of a number costs more: those below one that is paid for are)
        written = sorted(moves)
        ends = bisect_left(written, True, key=lambda n: not mover.can_pay(marking, moves[n]))
        paid = {n: moves[n] for n in written[:ends]}
        most = written[-1]
        if most in paid:
            more[moves[most].id] = larger = mover.larger(marking, moves[most])
            paid |= {int(number_of(t)[1]): t for t in larger}  # type: ignore[index]
        kept, unsure = relevant(mover, watch, marking, paid, taxes)
        later |= {t.id for n, t in {**moves, **paid}.items() if n not in kept}
        doubts |= {paid[d.number].id: d for d in unsure}
    every = [each for t in pool for each in (t, *more.get(t.id, ()))]
    return Order([t for t in every if t.id not in later], [t for t in every if t.id in later], doubts)


def split(mover: Mover, watch: Watch, marking: Mapping[str, float], pool: Sequence[Transition],
          taxes: Iterable[int] = ()) -> tuple[list[Transition], list[Transition]]:
    """`order`, every doubt settled: the moves that matter, in the pool's order, and the others."""
    found = order(mover, watch, marking, pool, taxes)
    also = {t.id for d in found.doubts.values() for t in d.settle(mover, marking)} & {t.id for t in found.later}
    if not also:
        return found.first, found.later
    ranks = {}
    for t in (*found.first, *found.later):
        ranks[t.id] = number_of(t) or (t.id, 0)
    place: dict[str, int] = {}
    for i, t in enumerate(found.first):
        place.setdefault(ranks[t.id][0], i)
    first = sorted([*found.first, *(t for t in found.later if t.id in also)], key=lambda t: (place[ranks[t.id][0]], ranks[t.id][1]))
    return first, [t for t in found.later if t.id not in also]


__all__ = ["Doubt", "Order", "Watch", "number_of", "order", "relevant", "split"]
