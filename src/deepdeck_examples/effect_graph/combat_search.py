"""Which creatures attack, and which ones block, read at the declaration itself.

A declaration is a set of moves of the net (`attack:`, `block:`): two creatures of a kind are one place, so a set
says how many of each. The sets are read a move away from the best one known (a creature less, more, or for
another), until the time given is spent or every set was read; no number of them is written here. The first ones
read, whatever the clock says, are nobody, everybody and the usual blocks, and when those all lose, blocks that aim
at staying alive (`_covers`): what is left to choose from is never less than those.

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
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .block_answers import block_parts
from .holdings import Holdings
from .petri import Transition
from .scenarios import OWN, THEIRS, Choice, Line, Scenario, ScenarioSearch, _Group
from .search import Step, marking_key
from .win_share import BLOCKED, NATURAL, NO_LANDMARKS, Answer, Event, OutOfTime, Reading, WinShare

FOLLOWED = 0.5
"""The share of the time kept, at its end, for following the best blocks grown before."""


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
    near: Iterator[tuple[tuple[Step, ...], dict[str, float]]] = field(compare=False)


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

    def _grown(self, start: dict[str, float], moves: Sequence[Transition], seeds: Iterable[tuple[Step, ...]],
               close: Callable[[dict[str, float]], dict[str, float] | None],
               worth: Callable[[tuple[Step, ...], dict[str, float]], float | None]) -> Iterator[None]:
        """Every set of `moves` the net allows from `start`, each once, a turn of the generator each: `seeds` first,
        then the ones a move away from the best set known (one less, one more, one for another), a better one as soon
        as it is met. A seed is asked for once the ones before it are read. `close` ends the declaration (None: not a
        legal one), `worth` reads it (None: it tells nothing, but a set near it may)."""
        net, count = self.e.net, itertools.count()
        seen: set[Any] = set()
        tried: set[tuple[str, ...]] = set()
        ahead: list[_Open] = []

        def made(steps: Sequence[Step]) -> dict[str, float] | None:
            """The position after `steps`, or None: read before, or the net does not allow it."""
            key = tuple(sorted(step.transition for step in steps))
            if key in tried:
                return None
            tried.add(key)
            raw = start
            for step in steps:
                if not net.enabled(raw, t := net.transitions[step.transition]):
                    return None
                raw = net.fire(raw, t)
            return raw

        def near(steps: tuple[Step, ...], raw: dict[str, float]) -> Iterator[tuple[tuple[Step, ...], dict[str, float]]]:
            fewer = [(*steps[:i], *steps[i + 1:]) for i in range(len(steps))]
            for some in fewer:
                if (left := made(some)) is not None:
                    yield some, left
            for t in moves:
                if net.enabled(raw, t):
                    yield (*steps, Step(t.id)), net.fire(raw, t)
            for some in fewer:
                for t in moves:
                    if (other := made(swapped := (*some, Step(t.id)))) is not None:
                        yield swapped, other

        def offer(steps: tuple[Step, ...], raw: dict[str, float], above: float) -> bool:
            key = marking_key(raw)
            if key in seen:
                return False
            seen.add(key)
            self.e.check()
            declared = close(raw)
            value = None if declared is None else worth(steps, declared)
            heapq.heappush(ahead, _Open(-(above if value is None else value), next(count), near(steps, raw)))
            return True

        if offer((), start, 0.0):
            yield
        for seed in seeds:
            steps = tuple(Step(step.transition) for step in seed for _ in range(step.times))
            raw = made(steps)
            if raw is not None and offer(steps, raw, 0.0):
                yield
        while ahead:
            best = ahead[0]
            following = next(best.near, None)
            if following is None:
                heapq.heappop(ahead)  # (still the first: nothing was offered since)
            elif offer(*following, -best.rank):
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
            worths[tuple(step.transition for step in steps)] = found = value if value > -1.0 else -max([1.0, *(
                end.get(place, 0.0) / max(1.0, bound.value(end)) for place, bound in e.routes[e.player])])
            return found

        worths: dict[tuple[str, ...], float] = {}
        ready = True  # (reading the sets to start from, which the clock does not cut)

        def seeds() -> Iterator[tuple[Step, ...]]:
            nonlocal ready
            yield from (steps for steps, _ in seat._natural_block_sets(root, NO_LANDMARKS, seat._blocks))
            if max(worths.values(), default=0.0) <= -1.0:
                yield from self._covers(root, moves, seat, worths)
            ready, e.deadline = False, self.end

        grown = self._grown(root, moves, seeds(), close, worth)
        began, more = time.perf_counter(), True
        turn = float("inf") if self.end is None else began + (self.end - began) * (1 - FOLLOWED)
        while more or waiting:
            if more and (not waiting or ready or time.perf_counter() < turn):
                more = next(grown, self) is None
                continue
            self._follow(heapq.heappop(waiting)[2], root, tricks)

    def _covers(self, root: dict[str, float], moves: Sequence[Transition], seat: Any,
                worth: Mapping[tuple[str, ...], float]) -> Iterator[tuple[Step, ...]]:
        """Blocks that aim at staying alive, when what was read so far loses: a blocker for each attacker, as many as
        can be, the strongest attacker first. If that loses too with some let through, what each kind of attacker
        weighs is read from the combat without it (the damage, and all that comes with it: a life total halved, a
        life link), and the attackers are covered again in that order."""
        net = self.e.net
        parts = {t.id: block_parts(t) for t in moves}
        first = [t for t in moves if "#help" not in t.id]

        def cover(weight: Callable[[dict[str, float], Transition], float]) -> tuple[Step, ...]:
            raw, steps = root, []
            while able := [t for t in first if net.enabled(raw, t)]:
                # (the creature that could stop the fewest of the others blocks: the rest stay free for them)
                stops = Counter(b for _, b in {(parts[t.id][1], b) for t in able for b in parts[t.id][3]})
                t = max(able, key=lambda t: (weight(raw, t), -len(parts[t.id][3]), -sum(stops[b] for b in parts[t.id][3]),
                                             seat._block_trade(t), t.id))
                raw = net.fire(raw, t)
                steps.append(Step(t.id))
            return tuple(steps)

        yield cover(seat._attacker_power)
        if max(worth.values()) > -1.0:
            return
        alone: dict[str, float] = {}
        for t in first:
            if (kind := parts[t.id][1]) not in alone and net.enabled(root, t):
                yield (Step(t.id),)
                alone[kind] = worth.get((t.id,), float("-inf"))
        yield cover(lambda raw, t: alone.get(parts[t.id][1], float("-inf")))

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
