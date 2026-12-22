"""The opponent's library as a total to empty: what takes cards out of it this turn, and at what cost.

A player who has to draw from an empty library loses (CR 104.3c). So the library is a third total
beside life and poison: the cards left, plus one draw that has to happen once there are none. Cards
milled or exiled count toward it, but they do not win: the last card asked for must be a draw.

`LibrarySources` reads the sources from the net, once:

- a move takes what its arcs put into `libOut:{opponent}` (cards that left the library) and
  `drawReq:{opponent}` (draws asked of that player);
- a trigger or a spell that waits is worth what it does once it resolves. The value goes back from
  its effect to the place it waits on (`PENDING`), so to the move, the block or the hit that fed it.

A source is a move of mine with what it spends (`Source`): a card in hand, a permanent it taps, loyalty,
mana. Two moves that spend the same things (the targets or the modes of one spell) are one source.
An attacker's sources are its attack, each blocker declared on it and each hit it lands.

Two readings of a weight. `ceiling`: the most it can be, never too low, used to tell that the
sources cannot reach the total (`possible`). `counted`: the linear form that says how much it is now
("a card for each one exiled from their hand" is the number of those cards there).

Not read: a permanent untapped to be used again, a source that is not there yet, a creature
that dies of damage rather than by a move. They only cost a subgoal, never a proof."""

from __future__ import annotations

import math
from collections import Counter, defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from .petri import Expr, Least, Lin, PetriNet, Transition, Unless, const, phase_place

INF = math.inf
PENDING = ("trig:", "held:", "pending:", "owed:")
"""Places where a trigger, a spell or a choice waits for a move that resolves it."""
MOVES = frozenset({"cast", "activate", "land"})
ROUNDS = 8
"""Times the value of one place may grow before it is taken as unbounded (a trigger that feeds itself)."""
THIS_TURN = ("main1", "beginCombat", "declareAttackers", "declareBlockers", "firstStrikeDamage", "combatDamage",
             "endCombat", "main2")
"""The steps whose end may still set off a trigger of this turn."""


class Taken(NamedTuple):
    """Cards out of the library, and how many of them by a draw."""

    cards: float
    draws: float


NONE = Taken(0.0, 0.0)


def ceiling(e: Expr) -> float:
    """The most a weight can be, whatever the marking; `inf` when it grows with one."""
    if isinstance(e, Lin):
        return INF if any(c > 0 for c, _, _ in e.terms) else max(e.floor, e.const)
    if isinstance(e, Least):
        return min(ceiling(e.a), ceiling(e.b))
    if isinstance(e, Unless):
        return ceiling(e.inner)
    return INF


def times(amount: float, value: float) -> float:
    return amount * value if amount and value else 0.0


@dataclass(frozen=True)
class Source:
    """One way a move of mine takes cards out of the library."""

    move: Transition
    most: Taken
    form: Lin
    """The cards it takes, read from the marking."""
    spends: tuple[tuple[str, float], ...]
    """What it uses up of mine, mana apart."""

    def mana(self, marking: Mapping[str, float], pool: str) -> float:
        owed = sum(w.value(marking) for p, w in self.move.inputs if p == pool)
        return owed + (self.move.generic[1].value(marking) if self.move.generic is not None else 0.0)


class LibrarySources:
    """What `player`'s moves, triggers and combat take out of the opponent's library."""

    def __init__(self, net: PetriNet, player: str) -> None:
        self.net = net
        self.player = player
        self.opponent = next(q for q in net.players if q != player)
        self.library = f"lib:{self.opponent}"
        self.out = f"libOut:{self.opponent}"
        self.asked = f"drawReq:{self.opponent}"
        self.value: dict[str, Taken] = {self.out: Taken(1.0, 0.0), self.asked: Taken(1.0, 1.0)}
        """What one token of a place takes in the end."""
        self._trace()
        self.groups: dict[tuple[str | None, tuple[tuple[str, float], ...]], list[Source]] = defaultdict(list)
        """My moves that take cards, by the card and what they spend: one of each group's at a time."""
        self.attacks: dict[str, Taken] = {}
        """Per attacker place (`atk:`), what declaring one takes."""
        self.hits: dict[str, Taken] = {}
        """Per attacker place, what one unblocked takes, every damage step together."""
        self.block = NONE
        """The most one creature declared as a blocker takes."""
        self.steps: dict[str, Taken] = {}
        """Per step still to end (its phase place), what its end sets off."""
        self._sources()
        self._attackers = sorted(p for p in net.places if p.startswith(f"atk:{player}:")) \
            if self.attacks or self.hits or self.block.cards else []
        self.any = bool(self.groups or self.steps or self.block.cards
                        or any(t.cards for t in (*self.attacks.values(), *self.hits.values())))
        """Whether the net has a source at all: without one, nothing here is ever computed."""

    def _forced(self, t: Transition) -> bool:
        """What waits resolves by `t`: by itself, or by a choice of mine."""
        return t.urgent or t.kind in {"trigger", "resolve"} and t.side in (None, self.player)

    def _trace(self) -> None:
        feeding: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            if self._forced(t):
                for place in dict.fromkeys(p for p, _ in t.outputs):
                    feeding[place].append(t)
        rounds: Counter[str] = Counter()
        todo = deque(self.value)
        while todo:
            for t in feeding[todo.popleft()]:
                found = self.takes(t)
                for place, _ in t.inputs:
                    if not place.startswith(PENDING) and place not in self.net.resolvers:
                        continue
                    known = self.value.get(place, NONE)
                    best = Taken(max(known.cards, found.cards), max(known.draws, found.draws))
                    if best == known:
                        continue
                    rounds[place] += 1
                    if rounds[place] > ROUNDS:
                        best = Taken(INF, INF if best.draws else 0.0)
                    self.value[place] = best
                    todo.append(place)

    def takes(self, t: Transition, *, pending: bool = False) -> Taken:
        """The most one firing of `t` takes in the end (`pending`: through what it sets off only)."""
        cards = draws = 0.0
        for place, weight in t.outputs:
            value = self.value.get(place)
            if value is not None and not (pending and place in (self.out, self.asked)):
                most = ceiling(weight)
                cards += times(most, value.cards)
                draws += times(most, value.draws)
        return Taken(cards, draws)

    def counted(self, e: Expr) -> Lin:
        """A weight as a linear form. The smaller of a number and a count of cards is the count
        (its cap left out), but the number for a mill, which counts the whole library."""
        if isinstance(e, Lin):
            return e
        if isinstance(e, Unless):
            return self.counted(e.inner)
        if isinstance(e, Least):
            sides = [s for s in (e.a, e.b) if isinstance(s, Lin)]
            for side in sides:
                if side.terms and all(c > 0 and p != self.library for c, p, _ in side.terms):
                    return side
            known = [n for s in sides if (n := s.constant()) is not None]
            if known:
                return const(min(known))
        return const(0.0)

    def _form(self, t: Transition) -> Lin:
        total, terms = 0.0, []
        for place, weight in t.outputs:
            value = self.value.get(place)
            if value is None or value.cards == INF:
                continue
            form = self.counted(weight)
            total += value.cards * form.const
            terms += [(value.cards * c, p, h) for c, p, h in form.terms]
        return Lin(total, tuple(terms), 0.0)

    def _sources(self) -> None:
        for t in self.net.transitions.values():
            if t.kind == "pass" and t.side == self.player:
                step = next((s for s in THIS_TURN if t.id == f"pass:{self.player}:{s}"), None)
                if step is not None and (after := self.takes(t, pending=True)).cards:
                    self.steps[phase_place(self.player, step)] = after
                continue
            found = self.takes(t)
            if not found.cards:
                continue
            if t.kind == "block":
                blockers = sum(w.constant() or 0.0 for p, w in t.inputs if p.startswith(f"bf:{self.opponent}:"))
                each = Taken(*(n / max(1.0, blockers) for n in found))
                self.block = Taken(max(self.block.cards, each.cards), max(self.block.draws, each.draws))
            elif t.side != self.player:
                continue
            elif t.kind == "attack":
                for place, _ in t.outputs:
                    if place.startswith("atk:"):
                        self.attacks[place] = found
            elif t.kind == "hit":
                for place, _ in t.inputs:
                    if place.startswith(("atk:", "struck:")):
                        at = "atk:" + place.split(":", 1)[1]
                        known = self.hits.get(at, NONE)
                        self.hits[at] = Taken(known.cards + found.cards, known.draws + found.draws)
            elif t.kind in MOVES and not t.urgent:
                back = {p: w.constant() or 0.0 for p, w in t.outputs}
                spends = tuple(sorted((p, n) for p, w in t.inputs if p.split(":")[1:2] == [self.player]
                                      and not p.startswith("mana:") and (n := (w.constant() or 1.0) - back.get(p, 0.0)) > 0))
                self.groups[t.card, spends].append(Source(t, found, self._form(t), spends))

    # -- at a marking

    def left(self, marking: Mapping[str, float]) -> float:
        """The cards still to take, the draw from the empty library among them (0 or less: the draws
        already asked are enough)."""
        return marking.get(self.library, 0.0) + 1.0 - marking.get(self.asked, 0.0)

    def uses(self, spends: tuple[tuple[str, float], ...], marking: Mapping[str, float]) -> float:
        """How many times what a group spends is there (`inf`: it spends nothing but mana)."""
        return min((marking.get(p, 0.0) // n for p, n in spends), default=INF)

    def unblocked(self, marking: Mapping[str, float]) -> Taken:
        """What the attackers that nothing blocks take as they hit."""
        found = [(marking.get(place, 0.0), hit) for place, hit in self.hits.items()]
        return Taken(sum(times(n, hit.cards) for n, hit in found), sum(times(n, hit.draws) for n, hit in found))

    def most(self, marking: Mapping[str, float]) -> Taken:
        """The most every source there takes this turn, mana left out: each group as often as what it
        spends allows, each creature of mine both unblocked and blocked, every blocker declared."""
        parts: list[tuple[float, Taken]] = [
            (self.uses(spends, marking), Taken(max(s.most.cards for s in group), max(s.most.draws for s in group)))
            for (_, spends), group in self.groups.items()]
        fighting = 0.0
        for place in self._attackers:
            home, there = marking.get("bf" + place[3:], 0.0), marking.get(place, 0.0)
            fighting += home + there
            parts += [(home, self.attacks.get(place, NONE)), (home + there, self.hits.get(place, NONE))]
        if fighting:
            blockers = sum(n for p, n in marking.items() if p.startswith(f"bf:{self.opponent}:") and p.count(":") == 2)
            parts.append((blockers, self.block))
        parts += [(1.0, found) for found in self.steps.values()]
        parts += [(n, self.value[p]) for p, n in marking.items() if p in self.value and p != self.out and p != self.asked]
        return Taken(sum(times(n, found.cards) for n, found in parts), sum(times(n, found.draws) for n, found in parts))

    def possible(self, marking: Mapping[str, float]) -> bool:
        """Whether the sources there could empty the library and then ask for one more card."""
        if not self.any:
            return False
        left = self.left(marking)
        if left <= 0:
            return True
        most = self.most(marking)
        return most.cards >= left and most.draws + marking.get(self.asked, 0.0) >= 1.0
