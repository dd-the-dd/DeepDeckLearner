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
- positions are ordered by their distance to X, then by the mana still to be made.

**The distance** (`Distance`) estimates actions. A condition that fails has two ways out: move its
place, or move the expression it is compared with. Each costs the gap over the most one transition
of the net moves it, rounded up, so removing a creature is one action and so is a pump, whatever its
size. Conditions my own places appear in together (one attacker's power against each blocker) share
that lever: the cost is the best split between raising it for some and removing the others. One
step backward: the cheapest of my moves that would help, with its own failing conditions and the mana
it lacks. It is an estimate, not a bound (one action may do several things), and is used for order only.

There is no dead-end cut. "No helpful move can be paid for any more" is not a proof: a move may
untap a source, or a trigger may help for free. Such a position goes to the back of the queue.
"""

from __future__ import annotations

import heapq
import itertools
import math
import os
import time
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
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
from .petri import Expr, Guard, Least, Lin, PetriNet, Transition, Unless
from .subgoal_sources import Subgoal, propose

COMBAT_BOUND = "combat-bound"
"""The planner's name: its subgoals come from the combat bound (`subgoal_sources.py`)."""
NONE = "none"
"""No planner (the default)."""
OWED = frozenset({"attach", "trigger"})
"""The kinds of a choice a move of mine leaves owing before anything else."""
OWED_DEPTH = 6
"""Owed choices in a row taken as part of one move."""
MAX_GOALS = 24
"""Subgoals searched at one position, the closest first."""
SLICE = 8
"""Positions one subgoal's search expands before the next subgoal has its turn."""
JUDGE_NODES = 400
"""Expansions the proof search may spend on one position reached."""
JUDGE_SHARE = 0.25
"""The share of the planner's time left that one position reached may take."""
UNPAID = 100.0
"""Added to the distance through a move the mana left cannot pay for."""
NOT_BEFORE_COMBAT = frozenset({"pass", "attack", "block", "draw", "assign", "strike", "hit"})
"""The transitions that never fire while the planner searches."""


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


def changes(t: Transition) -> dict[str, float]:
    """What a transition adds to each place less what it takes (`inf` for an amount read from
    the marking), mana left out."""
    out: dict[str, float] = {}
    for sign, arcs in ((1.0, t.outputs), (-1.0, t.inputs)):
        for place, weight in arcs:
            if place.startswith("mana:"):
                continue
            amount = weight.constant()
            moved = sign * (INF if amount is None else amount)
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
        self.yields: dict[str, float] = {}
        self.makes: dict[str, set[str]] = {}
        for ability in mover.mana:
            if ability.provenance.get("convoke"):
                continue
            made = sum(w.constant() or 0.0 for p, w in ability.outputs if p == self.pool)
            for place, _ in ability.inputs:
                if not place.startswith("mana:"):
                    self.yields[place] = max(self.yields.get(place, 0.0), made)
                    self.makes.setdefault(place, set()).update(p for p, _ in ability.outputs if p in self.colours)

    def total(self, m: Mapping[str, float]) -> float:
        return m.get(self.pool, 0.0) + sum(m.get(p, 0.0) * y for p, y in self.yields.items())

    def short(self, t: Transition, m: Mapping[str, float]) -> float:
        """The mana `t` lacks, over what can still be made (the worst of its total and its colours)."""
        need = sum(w.value(m) for p, w in t.inputs if p == self.pool)
        if t.generic is not None:
            need += t.generic[1].value(m)
        lacking = max(0.0, need - self.total(m)) if need else 0.0
        for place, weight in t.inputs:
            if place in self.colours:
                can = m.get(place, 0.0) + sum(m.get(s, 0.0) for s, made in self.makes.items() if place in made)
                lacking = max(lacking, weight.value(m) - can)
        return lacking


class Distance:
    """The distance from a position to one subgoal (the module's docstring), 0 when it holds."""

    def __init__(self, net: PetriNet, player: str, goal: Subgoal, levers: Levers, mana: ManaLeft,
                 choices: frozenset[str]) -> None:
        self.net = net
        self.player = player
        self.goal = goal
        self.levers = levers
        self.mana = mana
        self.helpful = self._helpful(choices)
        """My moves that help a condition: (the move, its own conditions, whether it moves the
        condition's places itself rather than through what it sets off)."""

    def _helpful(self, choices: frozenset[str]) -> list[tuple[Transition, list[Guard], bool]]:
        movers = self.levers.movers
        wanted = {(place, sign) for g in self.goal.conditions for place, sign in _wanted(g).items()}
        # what nobody chooses (a death, a spell's resolution) is read through to the move behind it
        through = {(place, 1.0) for key in wanted for t in movers.get(key, ())
                   if t.urgent or t.kind == "resolve" for place, _ in t.inputs}
        out: dict[Any, tuple[Transition, list[Guard], bool]] = {}
        for places, direct in ((wanted, True), (through - wanted, False)):
            for key in sorted(places):
                for t in movers.get(key, ()):
                    if t.id in choices:
                        own, same = self.levers.facts(t)
                        out.setdefault(same, (t, own, direct))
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
        base = self._cost(self.goal.conditions, m)
        if base == 0 or base == INF:
            return base
        best = base + UNPAID
        for t, own, direct in self.helpful:
            before = self._cost(own, m)
            if before + 1.0 >= best:
                continue
            short = self.mana.short(t, m)
            before += short + UNPAID if short > 0 else 0.0
            if before + 1.0 >= best:
                continue
            if direct:
                after = dict(m)
                for arcs, sign in ((t.inputs, -1.0), (t.outputs, 1.0)):
                    for place, weight in arcs:
                        after[place] = after.get(place, 0.0) + sign * weight.value(m)
                left = self._cost(self.goal.conditions, after)
            else:
                left = max(0.0, base - 1.0)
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


class SubgoalSearch:
    """Best-first search over one player's own moves before combat, the opponent passing."""

    def __init__(self, net: PetriNet, player: str = "me", *, owed_places: Sequence[str] = ()) -> None:
        netkernel.attach(net)  # (nothing without its flag; the proof search's relaxation does the same)
        self.net = net
        self.player = player
        self.mover = Mover(net, player, relevant=None, own_turn_moves=False, likely_only=True)
        self.levers = Levers(net, player)
        self.mana = ManaLeft(self.mover, player)
        self.owed_places = tuple(owed_places)
        """Places that hold a choice the opponent owes: no move of mine leads on from there."""
        self._owing: dict[str | None, list[Transition]] = defaultdict(list)
        for t in self.mover.choices:
            if t.kind in OWED:
                needs = [p for p, w in (*t.inputs, *t.reads) if (w.constant() or 0.0) > 0 and not p.startswith("mana:")]
                self._owing[needs[0] if needs else None].append(t)
        self._choices = frozenset(t.id for t in self.mover.choices)
        self.expanded = 0
        self.generated = 0

    def distance(self, goal: Subgoal) -> Distance:
        return Distance(self.net, self.player, goal, self.levers, self.mana, self._choices)

    def owes(self, marking: Mapping[str, float]) -> bool:
        """Whether a choice of mine left by a move is there to make."""
        return any(self.net.enabled(marking, t) for place, ts in self._owing.items()
                   if place is None or marking.get(place, 0.0) > 0 for t in ts)

    def _moves(self, marking: Mapping[str, float]) -> list[tuple[Move, dict[str, float], str]]:
        out = []
        for steps, child in self.mover.moves(marking, forced=False):
            kind = self.net.transitions[steps[-1].transition].kind
            if kind in NOT_BEFORE_COMBAT:
                continue
            if self.net.waiting(child):
                child = self.net.resolve_held(child)
            if any(child.get(p, 0.0) > 0 for p in self.owed_places):
                continue
            out.append((steps, child, kind))
        return out

    def children(self, marking: Mapping[str, float], goal: Subgoal) -> list[tuple[tuple[Move, ...], dict[str, float]]]:
        """Each action with the choices it leaves owing, once per position reached."""
        out: list[tuple[tuple[Move, ...], dict[str, float]]] = []
        seen = {marking_key(marking)}
        todo: list[tuple[tuple[Move, ...], dict[str, float]]] = [((s,), c) for s, c, _ in self._moves(marking)]
        while todo:
            moves, child = todo.pop()
            if len(moves) <= OWED_DEPTH and not goal.reached(child) and self.owes(child):
                after = self._moves(child)
                if after and all(kind in OWED for _, _, kind in after):
                    todo += [((*moves, s), c) for s, c, _ in after]
                    continue
            key = marking_key(child)
            if key not in seen:
                seen.add(key)
                out.append((moves, child))
        out.sort(key=lambda item: [[(s.transition, s.times) for s in move] for move in item[0]])
        return out

    def reach(self, marking: Mapping[str, float], goal: Subgoal,
              deadline: float = math.inf) -> Iterator[Reached | None]:
        """The positions where `goal` holds, as they are found; None after every `SLICE`
        expansions, so another subgoal has its turn. Ends when no position is left, or at `deadline`. One where the
        goal holds is not searched further: what follows is the proof search's question."""
        distance = self.distance(goal)
        start = dict(marking)
        serial = itertools.count()
        heap: list[tuple[float, float, int, dict[str, float], tuple[Move, ...]]] = [(0.0, 0.0, next(serial), start, ())]
        seen = {marking_key(start)}
        for turn in itertools.count(1):
            if not heap or time.perf_counter() >= deadline:
                return
            _, _, _, here, moves = heapq.heappop(heap)
            self.expanded += 1
            for more, child in self.children(here, goal):
                key = marking_key(child)
                if key in seen:
                    continue
                seen.add(key)
                self.generated += 1
                if goal.reached(child):
                    yield Reached(child, (*moves, *more), goal)
                    continue
                heapq.heappush(heap, (distance(child), -self.mana.total(child), next(serial), child, (*moves, *more)))
            if turn % SLICE == 0:
                yield None


# -- having X, do I win -----------------------------------------------------------------------------


def graft(search: AndOrSearch, marking: Mapping[str, float], moves: Sequence[Move]) -> Node | None:
    """Join `marking` to the position `moves` lead to, just proven by `search.prove`, in that
    proof's own tree: each position on the way becomes a node with all its children (my moves, the
    opponent's answers), as the search makes them, and the numbers are passed up. The tree is then
    the root's: `prove(marking, resume=True)` goes on from it. None when the moves cannot be
    followed there (the opponent owes a choice, the game ends on the way)."""
    root = Node(search.net.settle(marking), mine=True)
    search.my_moves.held_out = set() if search.threatened(root.marking) else set(search.survival_only)
    search._dead()
    root = search._table.setdefault(search._key(root), root)
    their_plan = frozenset(search.h(root.marking, theirs=True).plan)
    node, path = root, [root]

    def expand(at: Node) -> bool:
        if not at.evaluated:
            search._init(at, True)
        if at.terminal is not None:
            return False
        if at.children is None:
            search._expand(at, their_plan, True, path)
        return True

    for steps in moves:
        if not expand(node):
            return None
        wanted = [(s.transition, s.times) for s in steps]
        child = next((c for s, c in node.children or [] if [(x.transition, x.times) for x in s] == wanted), None)
        if child is None:
            # a move the proof search leaves out (its relevance filter, another payment): one more child
            current = dict(node.marking)
            for step in steps:
                for _ in range(step.times):
                    if not search.net.enabled(current, search.net.transitions[step.transition]):
                        return None
                    current = search.net.fire(current, step.transition)
            land = search.net.transitions[steps[-1].transition].kind == "land"
            search._attach(node, steps, Node(search.my_moves.settle(current), mine=land), True)
            assert node.children is not None
            child = node.children[-1][1]
        path.append(child)
        if not child.mine:
            if not expand(child):
                return None
            child = next((c for s, c in child.children or [] if not s), None)  # they pass
            if child is None:
                return None
            path.append(child)
        node = child
    if not node.proven:
        return None
    search._propagate(node)
    search._tree = (frozenset(search.my_moves.banned | search.my_moves.held_out), True, search.holdings)
    return root


class SubgoalPlanner:
    """Subgoals from the combat bound, a search toward each, the proof search as the judge.

    `judge` is a proof search of the planner's own: its tables and learned loops are never the
    main search's, which therefore runs exactly as without the planner when no line is found."""

    def __init__(self, judge: AndOrSearch) -> None:
        self.judge = judge
        self.reacher = SubgoalSearch(judge.net, judge.player, owed_places=judge._owed_places)
        self.counts: Counter[str] = Counter()
        """The last `plan`'s counts: `proposed.<primitive>`, `abstained.<primitive>`,
        `unreachable`, `unranked`, `nodes`, `generated`, `reached`, `rejected`, `proven`, `judgeNodes`, `ms`,
        and why it did not start (`skipped.<reason>`)."""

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
             goals: Sequence[Subgoal] | None = None) -> AdversarialResult | None:
        """A verified proof from `marking` through a subgoal, None when none was found within
        `max_nodes` expansions of the search toward the subgoals and `max_seconds` in all.
        `goals`: these subgoals instead of the combat bound's."""
        started = time.perf_counter()
        self.counts = Counter()
        self.reacher.expanded = self.reacher.generated = 0
        deadline = started + max_seconds
        root = self.judge.net.settle(marking)
        try:
            reason = self.skips(root)
            if reason is not None:
                self.counts[f"skipped.{reason}"] += 1
                return None
            result = self._plan(root, goals, max_nodes, deadline)
        finally:
            self.counts["nodes"] += self.reacher.expanded
            self.counts["generated"] += self.reacher.generated
            self.counts["ms"] += round(1000 * (time.perf_counter() - started))
        if result is not None:
            result.nodes += self.reacher.expanded
            result.seconds = time.perf_counter() - started
        return result

    def _goals(self, root: Mapping[str, float], goals: Sequence[Subgoal] | None, deadline: float) -> list[Subgoal]:
        if goals is None:
            goals, abstained = propose(self.judge, root)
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
        return [goal for _, _, goal in ranked[:MAX_GOALS]]

    def _plan(self, root: dict[str, float], goals: Sequence[Subgoal] | None, max_nodes: int,
              deadline: float) -> AdversarialResult | None:
        searches = [self.reacher.reach(root, goal, deadline) for goal in self._goals(root, goals, deadline)]
        judged: set[Any] = set()
        while searches:
            for search in list(searches):
                # one turn: up to the next position reached, or `SLICE` expansions
                if self.reacher.expanded >= max_nodes or time.perf_counter() >= deadline:
                    return None
                try:
                    found = next(search)
                except StopIteration:
                    searches.remove(search)
                    continue
                if found is None or (key := marking_key(found.marking)) in judged:
                    continue
                judged.add(key)
                self.counts["reached"] += 1
                result = self._judge(root, found, deadline)
                if result is not None:
                    self.counts["proven"] += 1
                    self.counts[f"proven.{found.goal.primitive}"] += 1
                    return result
                self.counts["rejected"] += 1
        return None

    def _prove(self, marking: Mapping[str, float], deadline: float, *, resume: bool) -> AdversarialResult | None:
        left = deadline - time.perf_counter()
        if left <= 0:
            return None
        result = self.judge.prove(marking, max_nodes=JUDGE_NODES, max_seconds=left, resume=resume)
        self.counts["judgeNodes"] += result.nodes
        if result.status != PROVEN or result.verified is not True or result.root is None:
            return None
        return result if self.judge.sound(result.root) else None

    def _judge(self, root: dict[str, float], found: Reached, deadline: float) -> AdversarialResult | None:
        """The proof from `root` through the position reached, None when it does not win (or not
        within its share, or not against every reply on the way)."""
        now = time.perf_counter()
        if self._prove(found.marking, now + JUDGE_SHARE * (deadline - now), resume=False) is None:
            return None
        if graft(self.judge, root, found.moves) is None:
            self.counts["notGrafted"] += 1
            return None
        return self._prove(root, deadline, resume=True)


def combat_bound_planner(judge: AndOrSearch) -> SubgoalPlanner:
    """The planner whose subgoals come from the combat bound."""
    return SubgoalPlanner(judge)
