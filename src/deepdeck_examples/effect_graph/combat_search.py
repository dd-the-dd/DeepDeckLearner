"""Which creatures attack, and which ones block, read at the declaration itself.

A declaration is a set of moves of the net (`attack:`, `block:`): two creatures of a kind are one place, so a set
says how many of each. The sets are grown one creature at a time from nobody, the most promising first, until the
time given is spent or every set was read; no number of them is written here. The first ones read are nobody,
everybody and the usual blocks, so whatever the clock leaves is at least a choice between those.

- **What a set is worth** is where it leads: the combat played out on the net (the damage at once, lifelink, what
  triggers when creatures attack, deal damage or die, a land that comes back), then the other player's swing back
  against the creatures left untapped, read as everywhere else (`WinShare`).
- **An attack** is read against the defender's best block. A block more can only lower it, so a value read against
  few blocks is a bound: the set with the highest one is read again against every block until the best stands.
  A trick in my hand, with the mana for it, counts once the blocks are there: the defender picks its block without
  knowing of it, which is also where a trick I only seem to hold would weigh. Any set may gain by one, so with a
  trick in hand every set is read whole, the best without it first.
- **A block** is grown by the value of the position right after combat; the sets that end there the best are then
  followed through my next attack. Two sets that end combat in the same position are one choice.
- **What the attacker may hold** weighs on each block: a trick or a removal it has the mana for, used where it is
  worth the most to it, by the probability that it holds it (`Holdings`).
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .holdings import Holdings
from .petri import Transition
from .scenarios import OWN, THEIRS, Choice, Line, Scenario, ScenarioSearch, _Group
from .search import Step, marking_key
from .win_share import BLOCKED, NATURAL, NO_LANDMARKS, Answer, Event, OutOfTime, Reading, WinShare

FOLLOWED = 0.5
"""The share of the time spent following the best blocks, against growing new ones."""


@dataclass
class _Set:
    """A declaration: its moves, the position it leaves, and what is known of its worth."""

    steps: tuple[Step, ...]
    position: dict[str, float]
    bound: float
    line: Line
    end: tuple[dict[str, float], Mapping[str, float]] | None = None


@dataclass(order=True)
class _Open:
    """A set still to be grown, the highest first."""

    rank: float
    order: int
    steps: tuple[Step, ...] = field(compare=False)
    raw: dict[str, float] = field(compare=False)


class CombatSearch:
    """The attack or the block to declare at a position, on a `ScenarioSearch`'s net and evaluator."""

    def __init__(self, scenarios: ScenarioSearch) -> None:
        self.s = scenarios
        self.e: WinShare = scenarios.e
        self.end: float | None = None

    def choose(self, marking: Mapping[str, float], holdings: Holdings | None = None, *, blocks: bool,
               max_seconds: float = 1.0) -> Choice:
        """The best declaration at `marking`: my blocks (`blocks`) or my attack."""
        e = self.e
        began, before, width = time.perf_counter(), e.readings, e.block_sets
        # (the clock starts to count once there is something to choose between: `_attack`, `_block`)
        e.deadline, self.end = None, began + max_seconds
        sets: list[_Set] = []
        finished = False
        root: dict[str, float] = dict(marking)
        standing = 0.0
        try:
            root = e.net.settle(marking)
            standing = e.standing(root)
            (self._block if blocks else self._attack)(root, holdings, sets)
            finished = True
        except OutOfTime:
            pass
        finally:
            e.deadline, e.block_sets = None, width
        lines = [x.line for x in sets]
        choice = Choice(e.player, lines, None, time.perf_counter() - began, e.readings - before, standing, root, width,
                        not finished, frozenset() if finished else frozenset({"clock"}), int(finished))
        # among equals, the fewest creatures: the others risk nothing for nothing
        read = [x for x in sets if x.line.weighed]
        if all(x.line.value <= -1.0 for x in read):  # (nothing read whole, or all of it lost: what is only begun may not be)
            read = sets
        best = max(read, key=lambda x: (Choice.rank(x.line), -sum(step.times for step in x.steps)), default=None)
        choice.best = best.line if best is not None else None
        return choice

    # -- growing the sets

    def _grown(self, start: dict[str, float], moves: Sequence[Transition], seeds: Sequence[tuple[Step, ...]],
               close: Callable[[dict[str, float]], dict[str, float] | None],
               worth: Callable[[tuple[Step, ...], dict[str, float]], float | None]) -> Iterator[None]:
        """Every set of `moves` the net allows from `start`, each once, a turn of the generator each: `seeds` first,
        then the ones that add a move to the best set known. `close` ends the declaration (None: not a legal one),
        `worth` reads it (None: it tells nothing, but a larger set may)."""
        net, count = self.e.net, itertools.count()
        seen: set[Any] = set()
        ahead: list[_Open] = []

        def offer(steps: tuple[Step, ...], raw: dict[str, float], above: float) -> bool:
            key = marking_key(raw)
            if key in seen:
                return False
            seen.add(key)
            self.e.check()
            declared = close(raw)
            value = None if declared is None else worth(steps, declared)
            heapq.heappush(ahead, _Open(-(above if value is None else value), next(count), steps, raw))
            return True

        if offer((), start, 0.0):
            yield
        for steps in seeds:
            raw = start
            for step in steps:
                for _ in range(step.times):
                    raw = net.fire(raw, step.transition)
            if offer(steps, raw, 0.0):
                yield
        while ahead:
            best = heapq.heappop(ahead)
            for t in moves:
                if net.enabled(best.raw, t) and offer((*best.steps, Step(t.id)), net.fire(best.raw, t), -best.rank):
                    yield

    # -- my attack

    def _attack(self, root: dict[str, float], holdings: Holdings | None, sets: list[_Set]) -> None:
        s, e, net = self.s, self.e, self.e.net
        passing = net.transitions.get(f"pass:{e.player}:declareAttackers")
        seat, full = e.seat(e.player), e.block_sets
        theirs = s._answers(e.opponent, root, holdings, THEIRS)
        mine = s._answers(e.player, root, None, OWN)

        def close(raw: dict[str, float]) -> dict[str, float] | None:
            # (an attack requirement unmet: the net does not let the declaration end)
            return net.settle(net.fire(raw, passing)) if passing is not None and net.enabled(raw, passing) else None

        def worth(steps: tuple[Step, ...], declared: dict[str, float]) -> float:
            assert passing is not None
            line = Line(whole := (*steps, Step(passing.id)), declared, e.label(whole) or "no attack")
            e.block_sets = min(full, NATURAL)
            try:
                s._read_alone(line, root, [])
            finally:
                e.block_sets = full
            sets.append(_Set(steps, declared, line.value, line))
            return line.value

        everybody = seat.all_out_attack(root)
        seeds = [] if everybody is None else [everybody[0][:-1]]
        for _ in self._grown(root, seat.attack_moves(), seeds, close, worth):
            if len(sets) > len(seeds):
                e.deadline = self.end
                self._stands(sets, root, theirs, mine)
        self._stands(sets, root, theirs, mine)
        for one in sorted((x for x in sets if mine and not x.line.weighed), key=lambda x: Choice.rank(x.line), reverse=True):
            self._whole(one, root, theirs, mine)

    def _whole(self, one: _Set, root: dict[str, float], theirs: list[_Group], mine: list[_Group]) -> None:
        fresh = Line(one.line.steps, one.position, one.line.label)
        self.s._read_alone(fresh, root, mine)
        self.s._weigh(fresh, root, theirs, mine)
        one.line = fresh

    def _stands(self, sets: list[_Set], root: dict[str, float], theirs: list[_Group], mine: list[_Group]) -> None:
        """Read whole the sets that may be the best, until the best one read whole is above every bound."""
        while True:
            top = max(sets, key=lambda x: (Choice.rank(x.line), x.line.weighed))
            if top.line.weighed:
                return
            self._whole(top, root, theirs, mine)

    # -- my blocks

    def _block(self, root: dict[str, float], holdings: Holdings | None, sets: list[_Set]) -> None:
        e = self.e
        seat = e.seat(e.opponent)
        moves = seat._able_blocks(seat._blocks, root)
        tricks = self.s._answers(e.opponent, root, holdings, (BLOCKED,))
        ends: dict[Any, _Set] = {}
        waiting: list[tuple[float, int, _Set]] = []
        count = itertools.count()

        def close(raw: dict[str, float]) -> dict[str, float] | None:
            declared: dict[str, float] = seat.their_moves.settle(raw)
            # a declaration that leaves a block requirement unmet is not legal (CR 509.1c)
            return declared if all(g.holds(declared) for g in seat._must_block) else None

        def worth(steps: tuple[Step, ...], declared: dict[str, float]) -> float:
            end, start = e.fight(e.opponent, declared, root)
            value = e.signed(start, end, e.player)
            known = ends.get(key := (marking_key(end), len(tricks) and marking_key(declared)))
            if known is None:
                line = Line((), root, e.label(steps) or "no block", value=value, taken=value)
                # (what is known until it is followed, should the clock stop here)
                line.scenarios = [Scenario(1, None, 1.0, value, Reading(
                    value, [Event(e.player, "block", line.label, steps)], True, value), probability=1.0)]
                ends[key] = one = _Set(steps, declared, value, line, (end, start))
                sets.append(one)
                heapq.heappush(waiting, (-value, next(count), one))
            elif len(steps) < len(known.steps):  # (the same end with fewer creatures)
                known.steps, known.position, known.line.label = steps, declared, e.label(steps) or "no block"
                made = Event(e.player, "block", known.line.label, steps)
                for scenario in known.line.scenarios:
                    scenario.reading.events[0] = made
            # (blocks that all lose are not worth the same to grow: the nearest to staying alive goes first)
            return value if value > -1.0 else -max([1.0, *(
                end.get(place, 0.0) / max(1.0, bound.value(end)) for place, bound in e.routes[e.player])])

        seeds = [steps for steps, _ in seat._natural_block_sets(root, NO_LANDMARKS, seat._blocks)]
        grown = self._grown(root, moves, seeds, close, worth)
        spent = followed = 0.0
        looked = 0
        more = True
        while more or waiting:
            began = time.perf_counter()
            if more and (not waiting or followed * (1 - FOLLOWED) > spent * FOLLOWED or len(ends) < 2):
                more = next(grown, self) is None
                looked += 1
                if looked > len(seeds):
                    e.deadline = self.end
                spent += time.perf_counter() - began
                continue
            e.deadline = self.end
            one = heapq.heappop(waiting)[2]
            self._follow(one, root, tricks)
            followed += time.perf_counter() - began

    def _follow(self, one: _Set, root: dict[str, float], tricks: list[_Group]) -> None:
        """What the block is worth once my next attack is read too, over what the attacker may hold."""
        e, line = self.e, one.line
        assert one.end is not None
        block = Event(e.player, "block", line.label, one.steps)

        def reading(end: Mapping[str, float], start: Mapping[str, float], events: tuple[Event, ...] = ()) -> Reading:
            value, after, bounded, taken = e._after(e.opponent, dict(end), start, 2, ())
            return Reading(-value + 0.0, [block, *events, *after], bounded, taken)

        base = reading(*one.end)
        scenarios = [Scenario(1, None, 1.0, base.value, base)]
        for group in tricks:
            worst: Reading | None = None
            for answer in group.answers:
                for steps, child in e.ways(answer, one.position):
                    end, start = e.fight(e.opponent, child, root)
                    found = reading(end, start, (_made(e, answer, steps),))
                    if worst is None or found.value < worst.value:
                        worst = found
            if worst is not None and worst.value < base.value:
                scenarios.append(Scenario(2, group.label, group.holds, worst.value, worst))
        self.s.expected(line, scenarios)


def _made(e: WinShare, answer: Answer, steps: tuple[Step, ...]) -> Event:
    return Event(answer.side, "answer", e.label(steps) or answer.label, steps, answer)
