"""The subgoal planner: how do I reach X, then does X win?

The proof search looks for a win through every move of both players at once. When the opponent has
no answer before combat, the question can be cut in two:

- **How do I reach X?** (`SubgoalSearch`) A best-first search over my own moves of the main phase,
  no opponent in it, toward a condition X that the combat check asks for (`subgoal_sources.py`).
- **Having X, do I win?** The proof search itself (`AndOrSearch.prove`) from each position reached.

X is not sufficient, so this is generate and test: a position the proof search refuses is dropped
and the next one is tried (`SubgoalPlanner.plan`). A position it proves is joined to the root by the
moves that reached it, as nodes of the same proof tree (`graft`), and that whole tree is verified
against every reply the net allows, so the line returned is a proof like any other. The planner
orders and proposes; it removes nothing from the proof search, which runs as before when no line
is found.

What makes the first half reach anything:

- the moves are the proof search's own (`Mover`: grouped payments, triggers first), what waits on
  the stack resolving at once (the opponent passes);
- one move is an action plus the choices it leaves owing (`OWED`: where an Equipment goes, a
  trigger's target): half an action is never valued;
- X is tested when a position is made, not when its turn comes;
- a position where X holds with choices of mine still open (a trigger waiting, a spell kept on the
  stack to be copied) is finished up first (`SubgoalSearch.finish_up`): a loop that can go on would
  otherwise take the judge's budget;
- positions are ordered by their distance to X, then by the mana still to be made;
- of several subgoals, the one whose search came nearest gets most of the work (`Effort`).

**The distance** (`Distance`) estimates actions. A condition that fails has two ways out: move its
place, or move the expression it is compared with. Each costs the gap over the most one transition
of the net moves it, rounded up, so removing a creature is one action and so is a pump, whatever its
size. Conditions my own places appear in together (one attacker's power against each blocker) share
that lever: the cost is the best split between raising it for some and removing the others. One
step backward: the cheapest of my moves that would help, with its own failing conditions and the mana
it lacks. It is an estimate, not a bound (one action may do several things), and is used for order only.

**Attack first, finish after** (`SubgoalSearch.after_combat`). The subgoals ask for a lethal attack. One
more search looks for the other kind of line: a position where, once the attack is over against its
best block, the cards I kept finish the turn (`subgoal_sources.after_combat`). It starts with the
root (attack at once, keep every card), and the judge starts at the beginning of combat, so nothing
is spent there on what could be cast before.

**One block at a time** (`SubgoalPlanner._by_cases`). A finish after combat has to beat every block, and an
AND node adds up what each still costs: with many blocks to answer, the attack looks dearer than any
move that puts it off, and the budget goes there. So the judge first settles on an attack (with
everything, then with a kind or two kept home) and proves its blocks one after the other, each with
a budget of its own, the next attack taking over at the first block that holds. The blocks are nodes
of the one proof tree, which is then finished and verified as any other.

**After the blocks** (`SubgoalPlanner._after_blocks`). Where the opponent's library can be emptied, some moves only count
once blocks are declared (each blocker of an attacker made its controller draw, and may then go back to
the hand a later spell empties). When a block is not proven at once, the subgoals on the library are read
there, searched for with my moves of that step, and the judge gets the positions reached.

**The order of the game is the judge's** (`Mover.legal`): a trigger of mine goes on the stack first, then the
draws that wait are made, then I move. The planner searches by that rule and plays the draws itself, one
way: a card nobody knows when it can be one. Its moves are then followed from every card the draw may
bring (`_follow`), each position they lead to proven, so a plan that needs one card to come is dropped.
The judge takes a planned move only where its own rules allow it (`ChildGenerator.planned_child`).

There is no dead-end cut. "No helpful move can be paid for any more" is not a proof: a move may
untap a source, or a trigger may help for free. Such a position goes to the back of the queue.
"""

from __future__ import annotations

import heapq
import itertools
import math
import os
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import netkernel
from .adversarial import (
    INF,
    PROVEN,
    AdversarialResult,
    AndOrSearch,
    Mover,
    Node,
    Step,
    marking_key,
    phase_place,
)
from .line_search import Replay, burn_lines
from .petri import Expr, Guard, Least, Lin, PetriNet, Transition, Unless, const
from .petri_net import expr_reads
from .petri_zones import BATTLEFIELD_ZONES
from .proof_search import MEMORY_EVERY
from .resource_bound import ResourceBound
from .search_state import default_memory_mb
from .subgoal_sources import (
    EMPTY_LIBRARY,
    NOT_BEFORE_COMBAT,
    NOTHING,
    Subgoal,
    after_combat,
    falls_short,
    finish,
    library_goals,
    mana_yields,
    propose,
)

COMBAT_BOUND = "combat-bound"
"""The planner's name: its subgoals come from the combat bound (`subgoal_sources.py`)."""
NONE = "none"
"""No planner (the default)."""
OWED = frozenset({"attach", "trigger"})
"""The kinds of a choice a move of mine leaves owing before anything else."""
FINISHING = 64
"""Positions `SubgoalSearch.finish_up` looks at."""
OWED_DEPTH = 6
"""Owed choices in a row taken as part of one move."""
MAX_GOALS = 24
"""Subgoals searched at one position, the closest first."""
NEARER = 4.0
"""How many times the work of another subgoal's search one gets that came one action nearer to its
own subgoal (each action still missing multiplies what is left to look at)."""
JUDGE_NODES = 400
"""Expansions the proof search may spend on one position reached."""
JUDGE_SHORT = 40
"""The same where the combat bound still finds a block that saves the opponent: a win there is
one the bound does not read, worth a look and no more."""
JUDGE_AT_ONCE = 4000
"""The same for attacking at once with every card kept: one position, and every block to answer."""
ATTACKS_TRIED = 3
"""The attacks the judge takes one block at a time (`SubgoalPlanner._by_cases`), the most promising first."""
KEPT_HOME = 2
"""The kinds of attackers at most kept home in one of those attacks."""
ATTACKS_VALUED = 16
"""The attacks valued to choose them."""
OUTCOMES = 128
"""The positions a plan may lead to at most, one for each way its draws may go."""
AFTER_BLOCKS = 64
"""Expansions of the search for the library's subgoals once one block is declared."""
AFTER_BLOCKS_JUDGED = 2
"""The positions it reaches that the judge looks at, with `JUDGE_AT_ONCE` expansions each."""
BARREN = 300
"""Positions `SubgoalSearch.after_combat` values before the first one it would have judged: past them
it gives up (these cards do not win after combat)."""
AFTER_COMBAT = Subgoal("after_combat", "attack, then finish", (Guard(NOTHING, ">=", const(1)),))
"""What `SubgoalSearch.after_combat` looks for: its condition never holds, the search reads positions."""
WHOLE_LINE = Subgoal("whole_line", "win this main phase", (Guard(NOTHING, ">=", const(1)),))
"""What `SubgoalSearch.burn` looks for: a line that ends the game before combat (`line_search.py`)."""
LINE_TIME = 0.5
"""The share of the planner's time that search takes until it ends (at once where the resources cannot
do it). By time and not by positions made, as the others: one of its positions costs a linear program."""
JUDGE_SHARE = 0.25
"""The share of the planner's time left that one position reached may take."""
LINE_SHARE = 0.9
"""The same for a line that wins the game: it is the whole answer, and every reply to it is played out."""
UNPAID = 100.0
"""Added to the distance through a move the mana left cannot pay for."""
REMEMBERED = 2000
"""Readings one list of conditions keeps the cost of."""


def default_subgoal_planner() -> str:
    """`DEEPDECK_SUBGOAL_PLANNER`: `combat-bound` (or 1, on, true) turns the planner on; else `NONE`."""
    told = os.environ.get("DEEPDECK_SUBGOAL_PLANNER", "").strip().lower()
    return COMBAT_BOUND if told in {"1", "on", "true", COMBAT_BOUND} else NONE


# -- how far a condition is, in actions -----------------------------------------------------------


def _owes(t: Transition) -> bool:
    return bool(t.provenance.get("edict") or t.provenance.get("owes"))


class Levers:
    """The most one transition of the net moves each place, up and down, before combat (`inf`: by
    an amount read from the marking). A place in neither never moves while the planner searches."""

    def __init__(self, net: PetriNet, player: str) -> None:
        self.up: dict[str, float] = defaultdict(float)
        self.down: dict[str, float] = defaultdict(float)
        self.movers: dict[tuple[str, float], list[Transition]] = defaultdict(list)
        """(place, +1 or -1) -> the transitions that move it that way, in the net's order."""
        self._facts: dict[str, tuple[list[Guard], Any]] = {}
        self.costs: dict[str, Remembered] = {}
        """What each list of own conditions costs (`Distance`): many moves share one."""
        for t in net.transitions.values():
            if t.kind in NOT_BEFORE_COMBAT and not t.urgent:
                continue
            if t.side not in (None, player) and not t.urgent and not _owes(t):
                continue
            for place, amount in changes(t).items():
                side = self.up if amount > 0 else self.down
                side[place] = max(side[place], abs(amount))
                self.movers[place, math.copysign(1.0, amount)].append(t)
            for place in (*t.resets, *(a for a, _ in t.transfers)):
                self.down[place] = INF
            for _, place in t.transfers:
                self.up[place] = INF

    def facts(self, t: Transition) -> tuple[list[Guard], Any]:
        """A move's own conditions (mana left out), and a key the payment variants of one move share."""
        done = self._facts.get(t.id)
        if done is None:
            own = [Guard(p, ">=", w) for p, w in (*t.inputs, *t.reads) if not p.startswith("mana:")]
            own += t.guards
            done = self._facts[t.id] = (own, (t.kind, t.card, repr(own), repr(sorted(changes(t).items()))))
        return done

    def steps(self, gap: float, most: float) -> float:
        """The transitions that move something by `gap`, at `most` each."""
        if gap <= 0:
            return 0.0
        return max(1.0, math.ceil(gap / most - 1e-9)) if most > 0 else INF

    def lower(self, e: Expr, target: float, m: Mapping[str, float]) -> float:
        """Actions until `e` <= `target`."""
        if e.value(m) <= target:
            return 0.0
        if isinstance(e, Lin):
            if e.floor > target:
                return INF
            most = max((abs(c) * (self.down if c > 0 else self.up).get(p, 0.0) for c, p, _ in e.terms), default=0.0)
            return self.steps(e.value(m) - target, most)
        if isinstance(e, Least):
            return min(self.lower(e.a, target, m), self.lower(e.b, target, m))
        if isinstance(e, Unless):
            return min(self.steps(1.0, self.up.get(e.place, 0.0)) if target >= 0 else INF, self.lower(e.inner, target, m))
        return INF

    def lift(self, e: Expr, target: float, m: Mapping[str, float]) -> float:
        """Actions until `e` >= `target`."""
        if e.value(m) >= target:
            return 0.0
        if isinstance(e, Lin):
            raw = e.const + sum(c * m.get(p, 0.0) for c, p, _ in e.terms)
            most = max((abs(c) * (self.up if c > 0 else self.down).get(p, 0.0) for c, p, _ in e.terms), default=0.0)
            return self.steps(target - raw, most)
        if isinstance(e, Least):
            return max(self.lift(e.a, target, m), self.lift(e.b, target, m))
        if isinstance(e, Unless):
            return self.steps(m.get(e.place, 0.0), self.down.get(e.place, 0.0)) + self.lift(e.inner, target, m)
        return INF

    def ways(self, g: Guard, m: Mapping[str, float]) -> tuple[float, float]:
        """The two ways to make a condition hold: move its place, move its right side."""
        left, right = m.get(g.place, 0.0), g.rhs.value(m)
        if g.op == ">=":
            if left >= right:
                return 0.0, 0.0
            return self.steps(right - left, self.up.get(g.place, 0.0)), self.lower(g.rhs, left, m)
        if left <= right:
            return 0.0, 0.0
        return self.steps(left - right, self.down.get(g.place, 0.0)), self.lift(g.rhs, left, m)


def _most(e: Expr) -> float:
    """The most a weight can be: its constant, the constant side of the smaller of two (one more
    counter where there is one), else `inf`."""
    if isinstance(e, Least):
        return min(_most(e.a), _most(e.b))
    amount = e.constant()
    return INF if amount is None else amount


def changes(t: Transition) -> dict[str, float]:
    """What a transition adds to each place less what it takes (the most it can be, `_most`),
    mana left out."""
    out: dict[str, float] = {}
    for sign, arcs in ((1.0, t.outputs), (-1.0, t.inputs)):
        for place, weight in arcs:
            if place.startswith("mana:"):
                continue
            moved = sign * _most(weight)
            total = out.get(place, 0.0) + moved
            out[place] = moved if math.isnan(total) else total
    return {p: v for p, v in out.items() if v}


def _wanted(g: Guard) -> dict[str, float]:
    """The places a condition reads, each with the direction (+1, -1) that helps it."""
    up = 1.0 if g.op == ">=" else -1.0
    out = {g.place: up}

    def walk(e: Expr, sign: float) -> None:
        if isinstance(e, Lin):
            for coef, place, _ in e.terms:
                out[place] = sign if coef > 0 else -sign
        elif isinstance(e, Least):
            walk(e.a, sign)
            walk(e.b, sign)
        elif isinstance(e, Unless):
            out[e.place] = -sign
            walk(e.inner, sign)

    walk(g.rhs, -up)
    return out


class ManaLeft:
    """The mana a player can still make at a marking, read from the untapped sources and what each
    makes, never by firing mana abilities (they are closed while a choice waits)."""

    def __init__(self, mover: Mover, player: str) -> None:
        self.pool = f"mana:{player}"
        self.colours = [p for p in mover.mana_places if p != self.pool]
        self.yields = mana_yields(mover, player)
        self.makes: dict[str, set[str]] = {}
        for ability in mover.mana:
            if ability.provenance.get("convoke"):
                continue
            for place, _ in ability.inputs:
                if not place.startswith("mana:"):
                    self.makes.setdefault(place, set()).update(p for p, _ in ability.outputs if p in self.colours)

    def total(self, m: Mapping[str, float]) -> float:
        return m.get(self.pool, 0.0) + sum(m.get(p, 0.0) * y for p, y in self.yields.items())

    def short(self, t: Transition, m: Mapping[str, float], total: float | None = None) -> float:
        """The mana `t` lacks, over what can still be made (the worst of its total and its colours).
        `total`: what `total(m)` gives, when the caller has it."""
        need = sum(w.value(m) for p, w in t.inputs if p == self.pool)
        if t.generic is not None:
            need += t.generic[1].value(m)
        lacking = max(0.0, need - (self.total(m) if total is None else total)) if need else 0.0
        for place, weight in t.inputs:
            if place in self.colours:
                can = m.get(place, 0.0) + sum(m.get(s, 0.0) for s, made in self.makes.items() if place in made)
                lacking = max(lacking, weight.value(m) - can)
        return lacking


class Remembered:
    """The cost of a list of conditions, kept per reading of the places they read: most moves
    of a search leave most conditions as they were."""

    def __init__(self, cost: Callable[[Sequence[Guard], Mapping[str, float]], float], conditions: Sequence[Guard]) -> None:
        self.cost = cost
        self.conditions = conditions
        self.places = sorted({p for g in conditions for p in (g.place, *expr_reads(g.rhs))})
        self.at = {p: i for i, p in enumerate(self.places)}
        self._known: dict[tuple[float, ...], float] = {}

    def read(self, m: Mapping[str, float]) -> tuple[float, ...]:
        return tuple([m.get(p, 0.0) for p in self.places])

    def __call__(self, reading: tuple[float, ...]) -> float:
        found = self._known.get(reading)
        if found is None:
            if len(self._known) >= REMEMBERED:
                self._known.clear()
            found = self._known[reading] = self.cost(self.conditions, dict(zip(self.places, reading, strict=True)))
        return found


class Distance:
    """The distance from a position to one subgoal (the module's docstring), 0 when it holds."""

    def __init__(self, net: PetriNet, player: str, goal: Subgoal, levers: Levers, mana: ManaLeft,
                 choices: frozenset[str]) -> None:
        self.net = net
        self.player = player
        self.goal = goal
        self.levers = levers
        self.mana = mana
        self._goal = Remembered(self._cost, goal.conditions)
        self.helpful = self._helpful(choices)
        """My moves that help a condition: (the move, the cost of its own conditions, what it moves
        of the subgoal's places; None when it helps through what it sets off)."""

    def _helpful(self, choices: frozenset[str]) -> list[tuple[Transition, Remembered, list[tuple[str, float, Expr]] | None]]:
        movers = self.levers.movers
        wanted = {(place, sign) for g in self.goal.conditions for place, sign in _wanted(g).items()}
        # what nobody chooses (a death, a spell's resolution) is read through to the move behind it
        through = {(place, 1.0) for key in wanted for t in movers.get(key, ())
                   if t.urgent or t.kind == "resolve" for place, _ in t.inputs}
        out: dict[Any, tuple[Transition, Remembered, list[tuple[str, float, Expr]] | None]] = {}
        for places, direct in ((wanted, True), (through - wanted, False)):
            for key in sorted(places):
                for t in movers.get(key, ()):
                    if t.id in choices:
                        own, same = self.levers.facts(t)
                        if same not in out:
                            moved = [(p, sign, w) for arcs, sign in ((t.inputs, -1.0), (t.outputs, 1.0))
                                     for p, w in arcs if p in self._goal.at]
                            costs = self.levers.costs.setdefault(repr(own), Remembered(self._cost, own))
                            out[same] = (t, costs, moved if direct else None)
        return list(out.values())

    def _cost(self, conditions: Sequence[Guard], m: Mapping[str, float]) -> float:
        """Actions until every condition holds, a lever of mine they share counted once."""
        total = 0.0
        shared: dict[frozenset[str], list[tuple[float, float]]] = defaultdict(list)
        for g in conditions:
            if g.holds(m):
                continue
            place, side = self.levers.ways(g, m)
            mine = frozenset(p for p in g.rhs.places() if p.split(":")[1:2] == [self.player])
            if mine and side < INF:
                shared[mine].append((side, place))
            else:
                total += min(place, side)
        for ways in shared.values():
            ways.sort(reverse=True)
            removed, best = 0.0, INF
            for side, place in ways:  # raise the lever for this one and those below, remove those above
                best = min(best, removed + side)
                removed += place
            total += min(best, removed)
        return total

    def __call__(self, m: Mapping[str, float]) -> float:
        here = self._goal.read(m)
        base = self._goal(here)
        if base == 0 or base == INF:
            return base
        best = base + UNPAID
        total = self.mana.total(m)
        for t, own, moved in self.helpful:
            before = own(own.read(m))
            if before + 1.0 >= best:
                continue
            short = self.mana.short(t, m, total)
            before += short + UNPAID if short > 0 else 0.0
            if before + 1.0 >= best:
                continue
            if moved is None:
                left = max(0.0, base - 1.0)
            else:
                after = list(here)
                for place, sign, weight in moved:
                    after[self._goal.at[place]] += sign * weight.value(m)
                left = self._goal(tuple(after))
            best = min(best, before + 1.0 + left)
        return best


# -- how do I reach X -----------------------------------------------------------------------------


Move = tuple[Step, ...]
"""One move as the proof search makes it: the mana first, then the action or the owed choice."""


@dataclass
class Reached:
    """A position where a subgoal holds, with the moves that lead to it from the root."""

    marking: dict[str, float]
    moves: tuple[Move, ...]
    goal: Subgoal


@dataclass
class Effort:
    """How one subgoal's search is doing, for the share of the work it gets."""

    closest: float
    """The least distance to the subgoal of a position it made."""
    made: int = 1
    """The work done for it: the positions it made, and the proof search's nodes on those that
    reached the subgoal and lost."""

    def due(self) -> float:
        """The search with the least goes next: the work done, `NEARER` times lighter per action
        nearer. (Distances past `UNPAID` count as that far; every search gets its turns.)"""
        return float(self.made * NEARER ** min(self.closest, UNPAID))


class SubgoalSearch:
    """Best-first search over one player's own moves before combat, the opponent passing."""

    def __init__(self, net: PetriNet, player: str = "me", *, owed_places: Sequence[str] = ()) -> None:
        netkernel.attach(net)  # (nothing without its flag; the proof search's relaxation does the same)
        self.net = net
        self.player = player
        self.mover = Mover(net, player, relevant=None, own_turn_moves=True, likely_only=True)
        # (`own_turn_moves`: where an Equipment goes is among the moves of a turn, not the choices)
        self.levers = Levers(net, player)
        self.mana = ManaLeft(self.mover, player)
        self.owed_places = tuple(owed_places)
        """Places that hold a choice the opponent owes: no move of mine leads on from there."""
        self._owing: dict[str | None, list[Transition]] = defaultdict(list)
        moves = [*self.mover.choices, *(t for t in self.mover.forced if t.kind in OWED and t.side == player)]
        for t in moves:
            if t.kind in OWED:
                needs = [p for p, w in (*t.inputs, *t.reads) if (w.constant() or 0.0) > 0 and not p.startswith("mana:")]
                self._owing[needs[0] if needs else None].append(t)
        self._choices = frozenset(t.id for t in moves)
        self.expanded = 0
        self.generated = 0
        self.lost = 0
        """The moves left out because I lose by making them."""

    def distance(self, goal: Subgoal) -> Distance:
        return Distance(self.net, self.player, goal, self.levers, self.mana, self._choices)

    def owed(self, marking: Mapping[str, float]) -> list[Transition]:
        """The choices of mine a move left that are there to make."""
        return [t for place, ts in self._owing.items() if place is None or marking.get(place, 0.0) > 0
                for t in ts if self.net.enabled(marking, t)]

    def _held_to(self, marking: Mapping[str, float], owed: Sequence[Transition]) -> bool:
        """Whether nothing but the choices `owed` can be made: a trigger waits to go on the stack
        (`Mover.pending`), or even my pass is closed until the choice is made."""
        if any(p in self.mover.pending for t in owed for p, _ in t.inputs):
            return True
        passing = self.net.transitions.get(f"pass:{self.player}:main1")
        return passing is not None and not self.net.enabled(marking, passing)

    def _moves(self, marking: Mapping[str, float],
               choices: Sequence[Transition] | None = None, *,
               owing: bool = False) -> list[tuple[Move, dict[str, float], str]]:
        """My moves, each as (its steps, the position after it, its kind). `owing`: those that leave the
        opponent a choice too, with that choice still to make."""
        out = []
        # (`mover.moves` puts my triggers first by itself, unless it is given the choices)
        ordered = choices is not None or any(v > 0 and p.startswith("drawReq:") for p, v in marking.items())
        legal = {t.id for t in self.mover.legal(marking)} if ordered else None
        for steps, child in self.mover.moves(marking, choices=choices, forced=choices is None):
            last = self.net.transitions[steps[-1].transition]
            kind = last.kind
            if kind in NOT_BEFORE_COMBAT or last.side not in (None, self.player) or \
                    legal is not None and last.id not in legal:
                continue
            if self.net.waiting(child):
                child = self.net.resolve_held(child)
            if not owing and any(child.get(p, 0.0) > 0 for p in self.owed_places):
                continue
            if child.get(f"Lost:{self.player}", 0.0) >= 1:
                self.lost += 1  # the move cost me the game: a subgoal reached there is worth nothing
                continue
            out.append((steps, child, kind))
        return out

    def drawn(self, marking: Mapping[str, float]) -> tuple[tuple[Move, ...], dict[str, float]]:
        """The draws that wait, made one way: (the draws, the position after them). Of the ways one may
        go, a card I do not know, else the card with the most copies left. It stops where a draw ends
        the game or leaves the opponent a choice: what follows is the judge's."""
        moves: list[Move] = []
        here = dict(marking)

        def order(t: Transition) -> tuple[bool, bool, bool, float, str]:
            left = here.get(f"lib:{t.side}:{t.card}", 0.0)
            return t.side == self.player, t.kind != "draw", t.card is not None, -left, t.id

        while waiting := self.mover.draws_waiting(here):
            t = min(waiting, key=order)
            after = self.net.resolve_held(self.mover.settle(self.net.fire(here, t)))
            if any(after.get(f"Lost:{q}", 0.0) >= 1 for q in self.net.players) or \
                    any(after.get(p, 0.0) > 0 for p in self.owed_places):
                break
            moves.append((Step(t.id),))
            here = after
        return tuple(moves), here

    def children(self, marking: Mapping[str, float], goal: Subgoal) -> list[tuple[tuple[Move, ...], dict[str, float]]]:
        """Each action with the choices it leaves owing, once per position reached. The draws that wait
        are made first, and those an action asks for right after it, unless `goal` holds before."""
        out: list[tuple[tuple[Move, ...], dict[str, float]]] = []
        seen = {marking_key(marking)}
        opened: dict[Any, int] = {}
        """The positions with a choice still owed, by the fewest moves that made them: a loop of
        triggers makes the same ones again and again."""
        before, here = self.drawn(marking)
        if before and goal.reached(here):
            return [(before, here)]
        todo: list[tuple[tuple[Move, ...], dict[str, float]]] = [((*before, s), c) for s, c, _ in self._moves(here)]
        while todo:
            moves, child = todo.pop()
            if not goal.reached(child):
                more, child = self.drawn(child)
                moves = (*moves, *more)
            key = marking_key(child)
            actions = sum(self.net.transitions[move[-1].transition].kind not in {"draw", "dredge"} for move in moves)
            if actions <= OWED_DEPTH and not goal.reached(child) and (owed := self.owed(child)):
                if opened.get(key, INF) <= actions:
                    continue
                opened[key] = actions
                after = self._moves(child, owed if self._held_to(child, owed) else None)
                if after and all(kind in OWED for _, _, kind in after):
                    todo += [((*moves, s), c) for s, c, _ in after]
                    continue
            if key not in seen:
                seen.add(key)
                out.append((moves, child))
        out.sort(key=lambda item: [[(s.transition, s.times) for s in move] for move in item[0]])
        return out

    def unfinished(self, marking: Mapping[str, float]) -> set[str]:
        """The places that keep me from going on to combat until a move of mine empties them: a
        trigger of mine that waits, whatever closes my pass out of the main phase. Not a draw: once
        the subgoal holds, those that wait are the judge's to make."""
        passing = self.net.transitions.get(f"pass:{self.player}:main1")
        closed = {g.place for g in passing.guards if not g.holds(marking)} if passing is not None else set()
        return {p for p in {*closed, *self.mover.pending} if marking.get(p, 0.0) > 0 and not p.startswith("drawReq:")}

    def finish_up(self, marking: Mapping[str, float], goal: Subgoal) -> tuple[tuple[Move, ...], dict[str, float]] | None:
        """The fewest moves from a position where `goal` holds to one where it still does and nothing
        is `unfinished`: (the moves, that position). Only moves that take a token from an
        unfinished place. None within `FINISHING` positions."""
        todo: deque[tuple[tuple[Move, ...], dict[str, float]]] = deque([((), dict(marking))])
        seen = {marking_key(marking)}
        while todo:
            moves, here = todo.popleft()
            waiting = self.unfinished(here)
            if not waiting:
                return moves, here
            for steps, child, _ in self._moves(here):
                last = self.net.transitions[steps[-1].transition]
                key = marking_key(child)
                if key in seen or len(seen) >= FINISHING or not goal.reached(child) or \
                        not any(p in waiting for p in (*(p for p, _ in last.inputs), *last.resets)):
                    continue
                seen.add(key)
                todo.append(((*moves, steps), child))
        return None

    def reach(self, marking: Mapping[str, float], goal: Subgoal,
              deadline: float = math.inf, effort: Effort | None = None) -> Iterator[Reached | None]:
        """The positions where `goal` holds, as they are found; None after every expansion, so
        another subgoal may have its turn (`effort`, kept up to date, says whose it is). Ends when no position
        is left, or at `deadline`. One where the goal holds is not searched further: what follows is
        the proof search's question. One with choices of mine still open is given finished up first
        (`finish_up`), then as it is."""
        distance = self.distance(goal)
        start = dict(marking)
        serial = itertools.count()
        heap: list[tuple[float, float, int, dict[str, float], tuple[Move, ...]]] = [(0.0, 0.0, next(serial), start, ())]
        seen = {marking_key(start)}
        effort = effort or Effort(INF)
        while heap and time.perf_counter() < deadline:
            _, _, _, here, moves = heapq.heappop(heap)
            self.expanded += 1
            for more, child in self.children(here, goal):
                key = marking_key(child)
                if key in seen:
                    continue
                seen.add(key)
                self.generated += 1
                effort.made += 1
                if goal.reached(child):
                    if self.unfinished(child) and (done := self.finish_up(child, goal)) is not None:
                        yield Reached(done[1], (*moves, *more, *done[0]), goal)
                    yield Reached(child, (*moves, *more), goal)
                    continue
                far = distance(child)
                effort.closest = min(effort.closest, far)
                heapq.heappush(heap, (far, -self.mana.total(child), next(serial), child, (*moves, *more)))
            yield None


    def burn(self, judge: AndOrSearch, marking: Mapping[str, float], deadline: float, effort: Effort,
             counts: Counter[str]) -> Iterator[Reached | None]:
        """The lines that win before combat, the opponent passing (`line_search.burn_lines`)."""
        bound = ResourceBound(self.net, self.player)

        def chosen(here: dict[str, float]) -> dict[str, float] | None:
            """`here` once the opponent has made the choices they owe, each the one that leaves me the
            least. The judge then plays the line against every choice (`line_search.Replay`)."""
            while any(here.get(p, 0.0) > 0 for p in self.owed_places):
                after = [self.net.resolve_held(self.net.settle(self.net.fire(here, t)))
                         for t in judge._owed if self.net.enabled(here, t)]
                if not after or here in after:
                    return None
                here = min(after, key=bound.margin) if len(after) > 1 else after[0]
            return here

        def moves(here: Mapping[str, float]) -> list[tuple[dict[str, float], tuple[Move, ...]]]:
            out = []
            before, ready = self.drawn(here)
            for steps, child, _ in self._moves(ready, owing=True):
                settled = chosen(child)
                if settled is None:
                    continue
                self.generated += 1
                effort.made += 1
                out.append((settled, (*before, steps)))
            return out

        def won(here: Mapping[str, float]) -> bool:
            return judge.terminal(here, horizon=False) == "win"

        for found in burn_lines(bound, moves, won, marking, deadline=deadline, counts=counts):
            if found is None:
                self.expanded += 1
                yield None
            else:
                yield Reached(found[0], found[1], WHOLE_LINE)

    def _to_combat(self, marking: Mapping[str, float]) -> tuple[Move, dict[str, float]] | None:
        """My pass from the main phase into combat, the opponent passing: (the move, my position
        there). None when there is none to make, or a choice of theirs comes first."""
        passing = self.net.transitions.get(f"pass:{self.player}:main1")
        if passing is None or not self.net.enabled(marking, passing):
            return None
        after = self.net.resolve_held(self.net.fire(marking, passing))
        if any(after.get(p, 0.0) > 0 for p in self.owed_places):
            return None
        return (Step(passing.id),), after

    def after_combat(self, judge: AndOrSearch, marking: Mapping[str, float], deadline: float,
                     effort: Effort) -> Iterator[Reached | None]:
        """The positions from which attacking and then playing what I kept may win this turn
        (`subgoal_sources.after_combat`), `marking` itself first, each as my position at the
        beginning of combat; None after every expansion. Best first: the fewest moves left after
        combat, then the least life left, then the fewest moves made. `effort.closest` is that
        least number of moves (`UNPAID` while there is no such position)."""
        serial = itertools.count()
        start = dict(marking)
        heap: list[tuple[float, float, int, int, dict[str, float], tuple[Move, ...]]] = []

        def push(at: dict[str, float], moves: tuple[Move, ...]) -> None:
            found = after_combat(judge, at)
            left, life = (UNPAID, 0.0) if found is None else (float(found[0]), found[1])
            effort.closest = min(effort.closest, left)
            heapq.heappush(heap, (left, life, len(moves), next(serial), at, moves))

        push(start, ())
        yield None
        seen = {marking_key(start)}
        while heap and time.perf_counter() < deadline:
            if effort.closest >= UNPAID and len(seen) > BARREN:
                return
            left, _, _, _, here, moves = heapq.heappop(heap)
            if left < UNPAID and (combat := self._to_combat(here)) is not None:
                yield Reached(combat[1], (*moves, combat[0]), AFTER_COMBAT)
            self.expanded += 1
            for more, child in self.children(here, AFTER_COMBAT):
                if (key := marking_key(child)) in seen:
                    continue
                if time.perf_counter() >= deadline:
                    return
                seen.add(key)
                self.generated += 1
                effort.made += 1
                push(child, (*moves, *more))
            yield None


# -- having X, do I win -----------------------------------------------------------------------------


def _opened(search: AndOrSearch, node: Node, their_plan: frozenset[str], path: Sequence[Node]) -> bool:
    """Make `node`'s children as the search does, if it has none yet; False where the game is over."""
    if not node.evaluated:
        search._init(node, True)
    if node.terminal is not None:
        return False
    if node.children is None:
        search._expand(node, their_plan, True, path)
    return True


def into_blocks(search: AndOrSearch, root: Node, home: frozenset[str], their_plan: frozenset[str]) -> Node | None:
    """The node where the opponent declares its blocks, in `root`'s tree, once I attack with everything
    but the attack transitions `home`. None when the way there is not only attacks and passes."""
    node, path = root, [root]
    follow: Node | None
    while _opened(search, node, their_plan, path):
        if node.blocks_ok:
            return node
        children = node.children or []
        if node.mine:
            kinds = [(search.net.transitions[steps[-1].transition], steps[-1].times, c) for steps, c in children if steps]
            attacks = [(t.id, times, c) for t, times, c in kinds if t.kind == "attack" and t.id not in home]
            if attacks:
                first = attacks[0][0]  # all there are of that kind
                follow = max((a for a in attacks if a[0] == first), key=lambda a: a[1])[2]
            else:
                follow = next((c for t, _, c in kinds if t.kind == "pass"), None)
        else:
            follow = next((c for steps, c in children if not steps), None)  # they pass
        if follow is None or any(follow is n for n in path):
            return None
        node = follow
        path.append(node)
    return None


def graft(search: AndOrSearch, marking: Mapping[str, float], moves: Sequence[Move],
          prove: Callable[[Node, frozenset[str]], bool] | None = None, deadline: float = math.inf) -> Node | None:
    """Join `marking` to the position `moves` lead to, just proven by `search.prove`, in that
    proof's own tree: each position on the way becomes a node with all its children (my moves, the
    opponent's answers), as the search makes them, and the numbers are passed up. The tree is then
    the root's: `prove(marking, resume=True)` goes on from it. Where a draw on the way may go several
    ways, `moves` lead to several positions: `prove` is asked to prove each one that is not yet
    (none: they must be). None when one is not proven, or when the moves cannot be followed there (the
    judge's rules refuse one, the opponent owes a choice, the game ends on the way)."""
    root = Node(search.net.settle(marking), mine=True)
    search.my_moves.held_out = set() if search.threatened(root.marking) else set(search.survival_only)
    search._dead()
    root = search._table.setdefault(search._key(root), root)
    their_plan = frozenset(search.h(root.marking, theirs=True).plan)
    ends = _follow(search, root, moves, their_plan, deadline)
    if ends is None or not all(end.proven or prove is not None and prove(end, their_plan) for end in ends):
        return None
    for end in ends:
        search._propagate(end)
    search._tree = (frozenset(search.my_moves.banned | search.my_moves.held_out), True, search.holdings)
    return root


def _follow(search: AndOrSearch, start: Node, moves: Sequence[Move], their_plan: frozenset[str],
            deadline: float = math.inf) -> list[Node] | None:
    """The nodes `moves` lead to from `start`, the opponent passing after each: every position on the way
    with all its children. One node, or one per way the draws among `moves` may go: the moves after
    a draw are followed from each card it may bring. None when they cannot be followed from one of
    them, or lead to more than `OUTCOMES`."""
    ends: dict[int, Node] = {}
    seen: set[tuple[int, int]] = set()
    todo: list[tuple[Node, int, list[Node]]] = [(start, 0, [start])]
    while todo:
        node, made, path = todo.pop()
        if (id(node), made) in seen:
            continue  # (two orders of the same cards)
        seen.add((id(node), made))
        if made == len(moves) or search.terminal(node.marking, horizon=False) == "win":
            ends[id(node)] = node  # (a win on the way: nobody answers any more)
            if len(ends) > OUTCOMES:
                return None
            continue
        if time.perf_counter() >= deadline or not _opened(search, node, their_plan, path):
            return None
        reached = _step(search, node, moves[made], their_plan, path)
        if not reached:
            return None
        for child in reached:
            way = [*path, child]
            if not child.mine and search.terminal(child.marking, horizon=False) != "win":
                if not _opened(search, child, their_plan, way):
                    return None
                passed = next((c for s, c in child.children or [] if not s), None)  # they pass
                if passed is None:
                    return None
                child = passed
                way.append(child)
            todo.append((child, made + 1, way))
    return list(ends.values())


def _step(search: AndOrSearch, node: Node, steps: Move, their_plan: frozenset[str], path: Sequence[Node]) -> list[Node]:
    """The nodes the planned move `steps` leads to from `node`, whose children are made: one, or for a
    draw one per card it may bring. [] when the judge does not allow it there."""
    children = node.children or []
    if search.my_moves.is_draw(search.net.transitions[steps[-1].transition]):
        chance = next((c for _, c in children if c.outcomes is not None), None)
        if chance is not None:
            return [c for _, c in chance.children or []] if _opened(search, chance, their_plan, [*path, chance]) else []
        draws = [(s, c) for s, c in children if s and search.my_moves.is_draw(search.net.transitions[s[-1].transition])]
        if len(draws) == 1:
            return [draws[0][1]]  # (from another card drawn before, this one may be another too)
        return [c for s, c in draws if s[-1].transition == steps[-1].transition]
    wanted = [(s.transition, s.times) for s in steps]
    child = next((c for s, c in children if [(x.transition, x.times) for x in s] == wanted), None)
    if child is None:
        # a move the proof search leaves out (its relevance filter, another payment): one more child,
        # if its rules allow it
        made = search.planned_child(node, tuple(steps))
        if made is None:
            return []
        search._attach(node, tuple(steps), made, True)
        assert node.children is not None
        child = node.children[-1][1]
    return [child]


class SubgoalPlanner:
    """Subgoals from the combat bound, a search toward each and one for the attacks I finish after
    combat, the proof search as the judge.

    `judge` is a proof search of the planner's own: its tables and learned loops are never the
    main search's, which therefore runs exactly as without the planner when no line is found."""

    def __init__(self, judge: AndOrSearch) -> None:
        self.judge = judge
        self.reacher = SubgoalSearch(judge.net, judge.player, owed_places=judge._owed_places)
        self.counts: Counter[str] = Counter()
        """The last `plan`'s counts: `proposed.<primitive>`, `abstained.<primitive>`,
        `estimated.<primitive>` (subgoals read where the bound abstains), `reached.after_combat`,
        `unreachable`, `unranked`, `nodes`, `generated`, `lost` (moves that cost me the game), `reached`,
        `rejected`, `hopeless` (rejected at once: not even the relaxed game wins there), `proven`, `judgeNodes`, `ms`,
        `stopped` (`plan`'s `stop` said so) and why it did not start (`skipped.<reason>`)."""
        self.line: Sequence[Move] = ()
        """The last whole line proven, tried first by the next `plan`: from its next move on if the game went
        as it said, from any later one if the position is another (`_again`)."""

    def ban(self, transitions: set[str]) -> None:
        """Leave out the moves the Engine refused."""
        self.judge.ban(transitions)
        self.reacher.mover.banned = set(transitions)

    def skips(self, marking: Mapping[str, float]) -> str | None:
        """Why the planner has nothing to do here: not my first main phase with an empty stack, a
        hidden hand, or an answer the opponent can make now. (An answer that only a move of mine
        opens is met by the verification of the line.)"""
        judge = self.judge
        if marking.get(phase_place(judge.player, "main1"), 0.0) < 1 or judge.net.waiting(marking):
            return "notMain"
        if judge.holdings is not None and judge.holdings.hand > 0:
            return "hiddenHand"
        mover = judge._reply_mover()
        choices = [t for t in mover.choices if t.kind not in {"block", "attack"}]
        return "answers" if mover.moves(marking, choices=choices, forced=False) else None

    def plan(self, marking: Mapping[str, float], *, max_nodes: int = 4000, max_seconds: float = 10.0,
             goals: Sequence[Subgoal] | None = None,
             stop: Callable[[], bool] | None = None) -> AdversarialResult | None:
        """A verified proof from `marking` through a subgoal, None when none was found within
        `max_nodes` expansions of the search toward the subgoals and `max_seconds` in all.
        `goals`: these subgoals instead of the combat bound's. `stop`: asked at each turn and by the
        judge as it searches; the planner gives up once it says so."""
        started = time.perf_counter()
        self.counts = Counter()
        self.reacher.expanded = self.reacher.generated = self.reacher.lost = 0
        deadline = started + max_seconds
        root = self.judge.net.settle(marking)
        self.judge.stop = stop
        try:
            reason = self.skips(root)
            if reason == "asked" and self.line:  # a price asked in the middle of the line proven
                again = self._again(root, deadline)
                if again is not None:
                    return again
            if reason is not None:
                self.counts[f"skipped.{reason}"] += 1
                return None
            result = self._plan(root, goals, max_nodes, deadline)
        finally:
            self.judge.stop = None
            self.counts["nodes"] += self.reacher.expanded
            self.counts["generated"] += self.reacher.generated
            self.counts["lost"] += self.reacher.lost
            self.counts["ms"] += round(1000 * (time.perf_counter() - started))
        if result is not None:
            result.nodes += self.reacher.expanded
            result.seconds = time.perf_counter() - started
        return result

    def _goals(self, root: Mapping[str, float], goals: Sequence[Subgoal] | None, deadline: float) -> list[tuple[Subgoal, float]]:
        """The subgoals to search for, each with its distance, the closest first."""
        if goals is None:
            estimated: Counter[str] = Counter()
            goals, abstained = propose(self.judge, root, estimated)
            for primitive, n in estimated.items():
                self.counts[f"estimated.{primitive}"] += n
            for primitive, n in abstained.items():
                self.counts[f"abstained.{primitive}"] += n
        ranked = []
        for i, goal in enumerate(goals):
            self.counts[f"proposed.{goal.primitive}"] += 1
            if time.perf_counter() >= deadline:
                self.counts["unranked"] += 1  # no time left to look at it
                continue
            far = self.reacher.distance(goal)(root)
            if far == INF:
                self.counts["unreachable"] += 1  # no transition of the net moves it that way
            else:
                ranked.append((far, i, goal))
        ranked.sort(key=lambda item: item[:2])
        return [(goal, far) for far, _, goal in ranked[:MAX_GOALS]]

    def _plan(self, root: dict[str, float], goals: Sequence[Subgoal] | None, max_nodes: int,
              deadline: float) -> AdversarialResult | None:
        searches: list[tuple[Effort, Iterator[Reached | None]]] = []
        whole: tuple[Effort, Iterator[Reached | None]] | None = None
        started, spent = time.perf_counter(), 0.0
        burning: list[tuple[Effort, Iterator[Reached | None]]] = []
        them = self.judge.opponent
        totals = {f"lifeLost:{them}", f"poison:{them}", f"libOut:{them}"}
        for goal, far in self._goals(root, goals, deadline):
            effort = Effort(far)
            burns = any(not totals.isdisjoint((g.place, *expr_reads(g.rhs))) for g in goal.conditions)
            (burning if burns else searches).append((effort, self.reacher.reach(root, goal, deadline, effort)))
        if goals is None:
            effort = Effort(UNPAID)
            finishing = self.reacher.after_combat(self.judge, root, deadline, effort)
            next(finishing)  # the root's own value: this search takes its turns by it, like the others
            searches.append((effort, finishing))
            whole = (Effort(UNPAID), self.reacher.burn(self.judge, root, deadline, Effort(UNPAID), self.counts))
            searches.append(whole)
            again = self._again(root, deadline)
            if again is not None:
                return again
        searches += burning  # equally near, the damage kept for after combat keeps more options
        judged: set[Any] = set()
        while searches:
            if self.reacher.expanded >= max_nodes or time.perf_counter() >= deadline:
                return None
            if self.judge.stop is not None and self.judge.stop():
                self.counts["stopped"] += 1
                return None
            # one turn: up to the next position reached, or one expansion
            now = time.perf_counter()
            if whole is not None and spent <= LINE_TIME * (now - started):
                turn = whole
            else:
                turn = min(searches, key=lambda item: item[0].due())
            try:
                found = next(turn[1])
            except StopIteration:
                searches.remove(turn)
                whole = None if turn is whole else whole
                continue
            if turn is whole:
                spent += time.perf_counter() - now
            if found is None or (key := marking_key(found.marking)) in judged:
                continue
            judged.add(key)
            self.counts["reached"] += 1
            if found.goal is AFTER_COMBAT:
                # (the bound calls every one of them short: the attack is not what kills)
                self.counts["reached.after_combat"] += 1
                nodes = JUDGE_AT_ONCE if len(found.moves) == 1 else JUDGE_NODES
            elif found.goal.primitive == EMPTY_LIBRARY:
                nodes = JUDGE_NODES  # (the bound reads damage only: it says nothing of this win)
            else:
                short = falls_short(self.judge, found.marking)
                self.counts["short"] += short
                nodes = JUDGE_SHORT if short else JUDGE_NODES
            before = self.counts["judgeNodes"]
            result = self._judge(root, found, deadline, nodes)
            turn[0].made += self.counts["judgeNodes"] - before
            if result is not None:
                if found.goal is WHOLE_LINE:
                    self.line = found.moves
                self.counts["proven"] += 1
                self.counts[f"proven.{found.goal.primitive}"] += 1
                return result
            self.counts["rejected"] += 1
        return None

    def _prove(self, marking: Mapping[str, float], deadline: float, nodes: int, *, resume: bool) -> AdversarialResult | None:
        left = deadline - time.perf_counter()
        if left <= 0:
            return None
        result = self.judge.prove(marking, max_nodes=nodes, max_seconds=left, resume=resume)
        self.counts["judgeNodes"] += result.nodes
        self.counts["hopeless"] += nodes > 0 and not resume and result.nodes == 0 and result.root is not None and result.root.disproven
        if result.status != PROVEN or result.verified is not True or result.root is None:
            return None
        return result if self.judge.sound(result.root) else None

    def _judge(self, root: dict[str, float], found: Reached, deadline: float,
               nodes: int = JUDGE_NODES) -> AdversarialResult | None:
        """The proof from `root` through the position reached, None when it does not win (or not
        within its share, or not against every reply on the way)."""
        now = time.perf_counter()
        until = now + JUDGE_SHARE * (deadline - now)
        if found.goal is WHOLE_LINE:
            return self._judge_line(root, found.moves, now + LINE_SHARE * (deadline - now), nodes)
        cases = found.goal is AFTER_COMBAT and self._by_cases(found.marking, until)
        if not cases and self._prove(found.marking, until, nodes, resume=False) is None:
            return None
        memory = {"budget": self.judge.memory_mb or default_memory_mb(), "cleared": False, "next": MEMORY_EVERY}

        def prove(node: Node, their_plan: frozenset[str]) -> bool:
            """Another way a draw of the plan may go."""
            self.counts["outcomes"] += 1
            self.counts["judgeNodes"] += self.judge._run(node, their_plan, True, 0, nodes, until, memory)
            return node.proven

        if graft(self.judge, root, found.moves, prove, until) is None:
            self.counts["notGrafted"] += 1
            return None
        return self._prove(root, deadline, JUDGE_NODES, resume=True)

    def _again(self, root: dict[str, float], deadline: float) -> AdversarialResult | None:
        """The proof from `root` by what is left of the last line proven (`line`), from any of its moves."""
        for made in range(len(self.line)):
            left = self.line[made:]
            if any(s.transition not in self.judge.net.transitions for move in left for s in move):
                continue
            result = self._judge_line(root, left, deadline, 0)
            if result is not None:
                self.line = left
                self.counts["proven"] += 1
                self.counts["proven.again"] += 1
                return result
        return None

    def _judge_line(self, root: dict[str, float], line: Sequence[Move], deadline: float,
                    nodes: int) -> AdversarialResult | None:
        """The proof of a line that wins against a passing opponent, None when an answer breaks it and
        the judge finds nothing else there."""
        judge = self.judge
        self._prove(root, deadline, 0, resume=False)  # a new tree, nothing expanded
        top = judge._root
        if top is None:
            return None
        their_plan = frozenset(judge.h(top.marking, theirs=True).plan)
        replay = Replay(judge, line, deadline, lambda node, path: _opened(judge, node, their_plan, path),
                        lambda node, move, path: _step(judge, node, move, their_plan, path), self.counts)
        held = replay.run(top)
        self.counts["line.held"] += held
        # (positions set aside for one that was not proven: the search starts from a new tree)
        return self._prove(root, deadline, nodes, resume=held or not replay.broken)

    def _attacks(self, root: Node, their_plan: frozenset[str]) -> list[Node]:
        """The attacks to take one block at a time, each as the node where the opponent declares its
        blocks: with everything, or with up to `KEPT_HOME` kinds kept home, by what the first block
        there (the best defence, when the search orders them) leaves me to do after combat."""
        judge = self.judge
        kinds = sorted(t.id for t in judge.net.transitions.values() if t.kind == "attack" and t.side == judge.player
                       and all(root.marking.get(p, 0.0) >= 1 for p, _ in t.inputs if p.split(":")[0] in BATTLEFIELD_ZONES))
        homes = [frozenset(kept) for n in range(min(KEPT_HOME, len(kinds) - 1) + 1) for kept in itertools.combinations(kinds, n)]
        ranked: list[tuple[float, float, int, Node]] = []
        for i, home in enumerate(homes[:ATTACKS_VALUED]):
            blocks = into_blocks(judge, root, home, their_plan)
            if blocks is None or not blocks.children or any(blocks is b for *_, b in ranked):
                continue
            declared = next((c for steps, c in blocks.children if steps), blocks.children[0][1])
            value = finish(judge, declared.marking) or (UNPAID, 0.0)
            ranked.append((*value, i, blocks))
        ranked.sort(key=lambda item: item[:3])
        return [item[-1] for item in ranked[:ATTACKS_TRIED]]

    def _by_cases(self, marking: Mapping[str, float], deadline: float) -> bool:
        """Whether one attack from `marking` (my position at the beginning of combat) is proven, its
        blocks taken one after the other, and the whole verified against every reply. The judge's
        tree is then `marking`'s, for `graft`."""
        judge = self.judge
        self._prove(marking, deadline, 0, resume=False)  # a new tree, nothing expanded
        root = judge._root
        if root is None or time.perf_counter() >= deadline:
            return False
        their_plan = frozenset(judge.h(root.marking, theirs=True).plan)
        memory = {"budget": judge.memory_mb or default_memory_mb(), "cleared": False, "next": MEMORY_EVERY}
        held: list[tuple[str, ...]] = []  # the blocks that held against an attack before: looked at first
        for attack in self._attacks(root, their_plan):
            named = [(tuple(s.transition for s in steps), child) for steps, child in attack.children or []]
            named.sort(key=lambda item: item[0] not in held)
            for name, child in named:
                if not child.proven:
                    self.counts["judgeNodes"] += judge._run(child, their_plan, True, 0, JUDGE_NODES, deadline, memory)
                if judge.memory_stopped or time.perf_counter() >= deadline:
                    return False
                if not child.proven:
                    self._after_blocks(child, their_plan, deadline, memory)
                if not child.proven:
                    held.append(name)
                    break
            if root.proven:
                self.counts["byCases"] += 1
                return self._prove(marking, deadline, JUDGE_AT_ONCE, resume=True) is not None
        return False

    def _after_blocks(self, declared: Node, their_plan: frozenset[str], deadline: float, memory: dict[str, Any]) -> None:
        """Prove `declared`, a position with its blocks just declared, through a subgoal on the opponent's
        library (`library_goals`): my moves of that step toward it, then the judge from where they lead,
        in the same tree. Nothing when my sources cannot empty that library, or it cannot be proven so."""
        judge = self.judge
        library = judge._combat_model().library
        if not library.possible(declared.marking):
            return
        node = declared
        if not node.mine:  # they pass first
            if not _opened(judge, node, their_plan, [node]):
                return
            after = next((c for steps, c in node.children or [] if not steps), None)
            if after is None or not after.mine:
                return
            node = after
        hits = library.unblocked(node.marking)
        searches = []
        for goal in library_goals(judge, node.marking, attack=hits.cards if hits.cards < INF else 0.0, draws=hits.draws > 0):
            far = self.reacher.distance(goal)(node.marking)
            if 0 < far < INF:  # (0: it holds here, and the judge has looked at this position)
                self.counts["proposed.after_blocks"] += 1
                effort = Effort(far)
                searches.append((effort, self.reacher.reach(node.marking, goal, deadline, effort)))
        judged: set[Any] = set()
        until = self.reacher.expanded + AFTER_BLOCKS
        while searches and len(judged) < AFTER_BLOCKS_JUDGED and self.reacher.expanded < until:
            if judge.memory_stopped or time.perf_counter() >= deadline or judge.stop is not None and judge.stop():
                return
            turn = min(searches, key=lambda item: item[0].due())
            try:
                found = next(turn[1])
            except StopIteration:
                searches.remove(turn)
                continue
            if found is None or (key := marking_key(found.marking)) in judged:
                continue
            judged.add(key)
            self.counts["reached.after_blocks"] += 1
            for reached in _follow(judge, node, found.moves, their_plan, deadline) or []:
                self.counts["judgeNodes"] += judge._run(reached, their_plan, True, 0, JUDGE_AT_ONCE, deadline, memory)
                if not reached.proven:
                    break
                judge._propagate(reached)  # (proven before, in another tree of moves: its parents learn it now)
            if declared.proven:
                self.counts["proven.after_blocks"] += 1
                return


def combat_bound_planner(judge: AndOrSearch) -> SubgoalPlanner:
    """The planner whose subgoals come from the combat bound."""
    return SubgoalPlanner(judge)
