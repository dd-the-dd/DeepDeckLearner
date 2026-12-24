"""A whole line of my main phase at once, then the same line against every answer.

The subgoal search (`subgoal.py`) looks for a condition a few actions away. A turn won by thirty small
steps has no such condition: what it needs is to waste nothing on the way. Two parts, both used by
`SubgoalPlanner`:

**Find it** (`burn_lines`). The opponent passing, the positions are kept by the number of moves made, best first
by the resources left (`resource_bound.py`: the most life they may still take, less the life left); one whose
margin is below zero is dropped. Each sweep opens a few positions of every depth, from the first to the
last (cyclic best-first search), so a line is tried to its end early and what was passed over is still
there for the next sweep. The margin forgets the order of the moves, so many positions tie, and the best
ones alone are often one mistake made forty times: each set of cards still in hand has its turn
(`Depth`). A move never adds to the margin: a position waits with its parent's, and its own is computed only
when it comes up.

**Prove it** (`Replay`). The line was found against a passing opponent. In the proof search's own tree,
at each of their nodes every answer the net allows is made a child, and the same moves are played on after each of
them. An answer that changes nothing for the line (a shield nobody hits) costs one more position per
step instead of a new search, and nothing where all it did is spend what only the opponent uses, for an
effect nothing reads any more in this phase (`Spent`): the position is no better for them than after
their pass, where the line is proven already. An answer that breaks it leaves its node unproven, for the proof search to
go on from. Nothing is assumed: the tree is the search's, its verification has the last word.
"""

from __future__ import annotations

import heapq
import itertools
import math
import random
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence

from .landmarks import Landmarks
from .petri_net import Expr, Lin, PetriNet, Transition, expr_reads
from .proof_search import AndOrSearch
from .proof_tree import Node
from .resource_bound import ResourceBound
from .search import Step, marking_key

INF = math.inf
Move = tuple[Step, ...]
Position = tuple[dict[str, float], tuple[Move, ...]]
SWEEP = 10
"""The positions opened at each depth in one sweep."""
LAYERS = 60
"""The moves of a line at most."""
DEEP = 180
"""The positions one after the other in a replay at most: an opponent who can answer for ever is not followed."""


def _hand(marking: Mapping[str, float], player: str) -> tuple[tuple[str, float], ...]:
    return tuple(sorted((p, v) for p, v in marking.items() if v > 0 and p.startswith(f"hand:{player}:")))


class Depth:
    """The positions waiting after one number of moves. `take` gives a turn to each set of cards in hand,
    the one with the fewest turns first, then the one with the best position."""

    def __init__(self, bound: ResourceBound, counts: Counter[str]) -> None:
        self.bound = bound
        self.counts = counts
        self._groups: dict[tuple[tuple[str, float], ...], list[tuple[float, bool, float, Position]]] = defaultdict(list)
        self._turns: Counter[tuple[tuple[str, float], ...]] = Counter()

    def push(self, margin: float, tie: float, position: Position) -> None:
        """`margin`: at most this much (its parent's)."""
        heapq.heappush(self._groups[_hand(position[0], self.bound.player)], (-round(margin, 2), True, tie, position))

    def take(self) -> tuple[float, Position] | None:
        """The next position to open and its margin, None when none is left."""
        while self._groups:
            hand = min(self._groups, key=lambda h: (self._turns[h], self._groups[h][0][:3]))
            group = self._groups[hand]
            rank, guessed, tie, position = heapq.heappop(group)
            if guessed:
                margin = min(-rank, round(self.bound.margin(position[0]), 2))
                self.counts["line.valued"] += 1
                if margin >= 0:
                    heapq.heappush(group, (-margin, False, tie, position))
                else:
                    self.counts["line.dropped"] += 1
            else:
                self._turns[hand] += 1
            if not group:
                del self._groups[hand]
            if not guessed:
                return -rank, position
        return None


def burn_lines(bound: ResourceBound, moves: Callable[[Mapping[str, float]], list[Position]],
               won: Callable[[Mapping[str, float]], bool], marking: Mapping[str, float], *,
               deadline: float = math.inf, sweep: int = SWEEP, counts: Counter[str] | None = None) -> Iterator[Position | None]:
    """The lines that win this main phase against a passing opponent, as they are found: (the position
    won, the moves). None after each position opened. `moves`: my moves from a position, each as (the
    position after it, the steps of it). Ends at once where the resources cannot take the life left."""
    counts = Counter() if counts is None else counts
    ties = random.Random(1)  # (the same lines on every run)
    start = bound.margin(marking)
    if start < 0:
        counts["line.short"] += 1
        return
    seen = {marking_key(marking)}
    depths = [Depth(bound, counts) for _ in range(LAYERS + 1)]
    depths[0].push(start, 0.0, (dict(marking), ()))
    opened = True
    while opened:
        opened = False
        counts["line.sweeps"] += 1
        for here, after in itertools.pairwise(depths):
            for _ in range(sweep):
                if time.perf_counter() >= deadline:
                    counts["line.late"] += 1
                    return
                taken = here.take()
                if taken is None:
                    break
                opened = True
                margin, (at, made) = taken
                counts["line.opened"] += 1
                for child, more in moves(at):
                    key = marking_key(child)
                    if key in seen:
                        continue
                    seen.add(key)
                    position = child, (*made, *more)
                    if won(child):
                        counts["line.found"] += 1
                        yield position
                    else:
                        after.push(margin, ties.random(), position)
                yield None


class Spent:
    """Whether a position of my main phase is another one where the opponent has only spent something: then
    whatever they can still do there they could do from the other, and a line proven there holds here too.

    Read off the net's arcs, of every move that can be made while the phase lasts. Three kinds of places may
    differ (four with a choice to come), any other place that does makes it another position:
    - a shield (`ward:`) nothing reads before the phase ends (one against combat damage);
    - an untapped permanent of theirs now tapped, read by their own moves as something to have, or by a
      count that takes it tapped or not;
    - a choice they still owe that can only make such shields, and can always be made (`picks`);
    - mana in their pool: less of it, or no more than the permanents they tapped for it give. The net taps a
      permanent for mana only to pay for something (`missing_replies`): with more in the pool they tap less,
      so it is left at that only where nothing asks which of these are tapped (`mana_only`)."""

    def __init__(self, net: PetriNet, player: str, marking: Mapping[str, float]) -> None:
        self.net = net
        self.them = next(q for q in net.players if q != player)
        self.pool = f"mana:{self.them}"
        live = [t for t in net.transitions.values() if t.kind != "pass" and not self._later(t, marking)]
        self.live = frozenset(t.id for t in live)
        self.usable = not any(p.startswith("phase:") for t in live for p, _ in [*t.outputs, *((b, a) for a, b in t.transfers)])
        self._having: set[str] = set()
        self._counted: set[str] = set()
        """Read other than as something to have, by anyone, or by a move that is not theirs."""
        self._taps: dict[str, list[Transition]] = defaultdict(list)
        for t in live:
            self._read(t)
        self.picks = self._harmless_picks(live)
        sources = [t for t in live if t.kind == "mana" and t.side == self.them]
        tapping = [t for ts in self._taps.values() for t in ts]
        self.mana_only = len(tapping) == len(sources) and not any(
            p in self._counted or (p.startswith("tapped:") and p in self._having)
            for t in tapping for p, _ in [*t.inputs, *t.outputs])
        """Do their permanents that give mana only tap for it, with nothing else reading that?"""

    def _harmless_picks(self, live: Sequence[Transition]) -> frozenset[str]:
        takers: dict[str, list[Transition]] = defaultdict(list)
        for t in live:
            if len(t.inputs) == 1 and t.inputs[0][1].constant() == 1:
                takers[t.inputs[0][0]].append(t)
            else:
                for p, _ in t.inputs:
                    takers[p].append(t)

        def shield(t: Transition) -> bool:
            return (t.side == self.them and len(t.inputs) == 1 and not t.reads and not t.resets and not t.transfers
                    and t.generic is None and all(p.startswith("ward:") and p not in self._counted
                                                  and p not in self._having for p, _ in t.outputs))

        reading = {p for t in live for p in [*(p for p, _ in t.reads), *(g.place for g in t.guards)]}
        return frozenset(p for p, ts in takers.items() if p not in self._counted and p not in reading
                         and p.startswith("wardPick:") and all(map(shield, ts)) and any(not t.guards for t in ts))

    @staticmethod
    def _later(t: Transition, marking: Mapping[str, float]) -> bool:
        """Does the move wait for another step?"""
        needs = [*t.inputs, *t.reads, *((g.place, g.rhs) for g in t.guards if g.op == ">=")]
        return any(p.startswith("phase:") and (w.constant() or 0.0) >= 1 and marking.get(p, 0.0) < 1 for p, w in needs)

    def _read(self, t: Transition) -> None:
        theirs = t.side == self.them
        having = [*t.inputs, *t.reads, *((g.place, g.rhs) for g in t.guards if g.op == ">=" and g.rhs.constant() is not None)]
        for place, weight in having:
            # (a trigger of theirs is not a choice: having what it asks for is not always better)
            (self._having if theirs and not t.urgent and weight.constant() is not None else self._counted).add(place)
            self._counted |= expr_reads(weight)
        for guard in t.guards:
            if guard.op == ">=" and guard.rhs.constant() is not None:
                continue
            self._counted |= self._unbalanced(guard.place, guard.rhs)
        for _, weight in t.outputs:
            self._counted |= expr_reads(weight)
        self._counted |= {a for a, _ in t.transfers} | set(t.resets)
        if t.generic is not None:
            side, weight = t.generic
            self._counted |= expr_reads(weight)
            if side != self.them or not theirs:
                self._counted.add(f"mana:{side}")
        if t.kind == "mana" and theirs and t.generic is None and not t.reads and len(t.inputs) == 1 and \
                t.inputs[0][1].constant() == 1 and all(w.constant() is not None for _, w in t.outputs) and \
                all(self._in_pool(p) or p.startswith(f"tapped:{self.them}:") for p, _ in t.outputs):
            self._taps[t.inputs[0][0]].append(t)

    def _in_pool(self, place: str) -> bool:
        return place == self.pool or place.startswith(self.pool + ":")

    def _unbalanced(self, place: str, rhs: Expr) -> set[str]:
        """The places of a guard that does not count a permanent of theirs the same tapped or not."""
        if not isinstance(rhs, Lin):
            return {place} | expr_reads(rhs)
        weights: Counter[str] = Counter({place: 1.0})
        for coef, p, _ in rhs.terms:
            weights[p] -= coef  # type: ignore[assignment]
        out = set()
        for p in weights:
            zone, _, rest = p.partition(":")
            twin = {"bf": "tapped", "tapped": "bf"}.get(zone)
            if twin is None or not rest.startswith(self.them + ":") or weights[f"{twin}:{rest}"] != weights[p]:
                out.add(p)
        return out

    def only(self, here: Mapping[str, float], proven: Mapping[str, float]) -> bool:
        """Is `here` the position `proven` with some of the opponent's resources spent?"""
        if not self.usable:
            return False
        differ = {p: here.get(p, 0.0) - proven.get(p, 0.0) for p in here.keys() | proven.keys()
                  if here.get(p, 0.0) != proven.get(p, 0.0)}
        gained: Counter[str] = Counter()
        for place, more in differ.items():
            zone, _, rest = place.partition(":")
            if self._in_pool(place):
                if not self.mana_only or any(self._in_pool(p) for p in self._counted):
                    return False
                if more > 0:
                    gained[place] = more  # type: ignore[assignment]
            elif zone == "ward":
                if place in self._counted or place in self._having:
                    return False
            elif place in self.picks:
                if more < 0:
                    return False
            elif zone in {"bf", "tapped"} and rest.startswith(self.them + ":"):
                if place in self._counted or differ.get(f"bf:{rest}", 0.0) != -differ.get(f"tapped:{rest}", 0.0) or \
                        differ.get(f"bf:{rest}", 0.0) > 0 or f"tapped:{rest}" in self._having:
                    return False
            else:
                return False
        if gained:
            for place, more in differ.items():
                way = next((t for t in self._taps.get(place, ()) if all(g.holds(proven) for g in t.guards)), None)
                if way is not None and more < 0:
                    for p, w in way.outputs:
                        gained[p] -= (w.constant() or 0.0) * -more  # type: ignore[assignment]
        return all(more <= 0 for more in gained.values())


def _in_any_order(child: Node) -> None:
    """Forget the answer that led to `child`: every answer may follow, and the position is one node."""
    if child.after is not None:
        child.after = None
        child.hkey = -1  # (its hash held that answer)


class Replay:
    """One line played in the proof search's tree against every answer of the opponent.

    `opened(node, path)`: make the node's children, False where the game is over. `step(node, move, path)`:
    the nodes a move of the line leads to, none when it is not allowed there. Both are used where the
    search has more to say than the line: a draw, a price asked, the blocks. Everywhere else a position of
    mine gets one child, the line's move, and is left as it was found when that does not prove it."""

    def __init__(self, search: AndOrSearch, line: Sequence[Move], deadline: float,
                 opened: Callable[[Node, Sequence[Node]], bool],
                 step: Callable[[Node, Move, Sequence[Node]], list[Node]], counts: Counter[str] | None = None) -> None:
        self.search = search
        self.line = line
        self.deadline = deadline
        self.opened = opened
        self.step = step
        self.counts = Counter() if counts is None else counts
        self._tried: set[tuple[int, int]] = set()
        self._held: dict[int, list[Node]] = defaultdict(list)
        """My positions proven by the line's next moves, by the number of moves made before."""
        self._open: dict[int, list[Node]] = defaultdict(list)
        """Their positions where the line is proven after a pass, or after each choice they owe there, by the
        number of moves made before."""
        self._spent: Spent | None = None
        self.broken = False
        """A position of theirs others were set aside for (`_nothing_new`) was not proven in the end, or not
        against every answer: the tree holds numbers that mean nothing, and is not to be used."""
        self._partial = False
        """Some position's answers were not all listed."""

    def run(self, root: Node) -> bool:
        """Whether the line from `root`, a position of mine, is proven against every answer."""
        spent = self._spent = Spent(self.search.net, self.search.player, root.marking)
        # the whole proof must end in this phase: what is read later (a shield) would count otherwise
        spent.usable = spent.usable and all(s.transition in spent.live for move in self.line for s in move)
        held = self._from(root, 0, [root])
        self.broken = self.broken or (self._partial and self.counts["replay.covered"] > 0)
        return held and not self.broken

    def _from(self, node: Node, made: int, path: list[Node]) -> bool:
        """`node` with the moves from `made` on still to play: proven?"""
        if node.proven or (id(node), made) in self._tried:
            return node.proven
        self._tried.add((id(node), made))
        search = self.search
        if time.perf_counter() >= self.deadline or search.memory_stopped or len(path) > DEEP:
            self.counts["replay.late"] += 1
            return False
        self.counts["replay.nodes"] += 1
        if search.terminal(node.marking, horizon=True) is not None:
            search._init(node, True)
            return node.proven
        if not node.mine:
            good = self._against(node, made, path)
        elif search.asked(node.marking):
            good = self._reply(node, made, path)
        elif made >= len(self.line):
            return False  # the line is over and the game is not
        elif self._covered(node, made):
            return True
        else:
            good = self._play(node, made, path)
            if good and node.proven:
                self._held[made].append(node)
        if node.children is not None:
            search._propagate(node)
        return good and node.proven

    def _on(self, node: Node, made: int, path: list[Node]) -> bool:
        done = self._from(node, made, [*path, node])
        if done:
            self.search._propagate(node)  # (known before, its new parent learns it now)
        return done

    def _reply(self, node: Node, made: int, path: list[Node]) -> bool:
        """Their answer asks me something (a price that stops it): what costs the least first, then the line."""
        search = self.search
        mine = node.children is None
        if mine:
            node.children = []
            for steps, child in search.my_children(node):
                search._attach(node, steps, child, True)
        answers = sorted(node.children or [], key=lambda item: sum(s.times for s in item[0]))
        if any(self._on(child, made, path) for _, child in answers):
            return True
        if mine:
            node.children = None
        return False

    def _covered(self, node: Node, made: int) -> bool:
        """Whether the line's next moves are proven at `node` because they are where the opponent has all
        they have here and more (`Spent`). It keeps the next move, with nothing after it: the proof there is
        the other position's. If the game comes this way, the line is proven again from the real position."""
        assert self._spent is not None
        if node.children is not None or not any(self._spent.only(node.marking, held.marking) for held in self._held[made]):
            return False
        move = self.line[made]
        planned = self.search.planned_child(node, move)
        if planned is None:
            return False
        node.children = []
        self.search._attach(node, move, planned, True)
        child = node.children[0][1]
        if not child.proven:
            child.children, child.replies_checked, child.evaluated = [], True, True
            child.pn, child.dn = 0.0, INF
        self.search._propagate(node)
        self.counts["replay.covered"] += 1
        return node.proven

    def _nothing_new(self, node: Node, made: int) -> bool:
        """Whether this position of theirs is another one of the same step (`_open`) with some of what they
        have spent (`Spent`). A pass here, or a choice they owe, leads where it does there, or to less. Any
        other answer here is one they have there too, and it is looked at there. So nothing is played out
        here, as long as every answer there is met (`broken` otherwise)."""
        assert self._spent is not None
        if not any(self._spent.only(node.marking, other.marking) for other in self._open[made]):
            return False
        # what comes next is not played out: a position of mine that is proven, and says no move
        after = Node(dict(node.marking), mine=True)
        after.children, after.evaluated, after.pn, after.dn = [], True, 0.0, INF
        node.children, node.replies_checked, node.evaluated = [((), after)], True, True
        node.pn, node.dn = 0.0, INF
        self.counts["replay.covered"] += 1
        return True

    def _play(self, node: Node, made: int, path: list[Node]) -> bool:
        """My next move of the line at `node`."""
        search, move = self.search, self.line[made]
        planned = search.planned_child(node, move) if node.children is None else None
        if planned is None:  # (a draw, or a position the search has opened already)
            ends = self.step(node, move, path) if self.opened(node, path) else []
            self.counts["replay.refused"] += not ends
            return bool(ends) and all(self._on(end, made + 1, path) for end in ends)
        node.children = []
        search._attach(node, move, planned, True)
        if self._on(node.children[0][1], made + 1, path):
            return True
        node.children = None  # the search makes all my moves there
        return False

    def _against(self, node: Node, made: int, path: list[Node]) -> bool:
        """Every answer of theirs at `node`, those the search leaves out included. The search lists several
        answers in a row in one order only, and a position by the last one made (`Node.after`); here a
        position takes every answer whatever came before, so it is proven once. An answer that leads back to
        the same position (all it changes is places nothing reads any more, `_live_key`) asks nothing new."""
        search = self.search
        owed = any(node.marking.get(p, 0.0) >= 1 for p in search._owed_places)
        fresh = not node.blocks_ok and node.outcomes is None and node.children is None
        firsts = 0
        if fresh and self._nothing_new(node, made):
            return True
        if node.blocks_ok or node.outcomes is not None:
            if not self.opened(node, path):
                return node.proven
        else:
            if node.children is None:
                node.children = []
                if owed:
                    first = search.their_children(node, Landmarks(), frozenset())
                else:  # their pass; the others are listed below
                    passed = search.net.resolve_held(node.marking) if search.net.waiting(node.marking) else dict(node.marking)
                    first = [((), Node(search._answerable(node.marking, passed), mine=True))]
                for steps, child in first:
                    _in_any_order(child)
                    if search._table.get(search._key(child)) is not node:
                        search._attach(node, steps, child, True)
                firsts = len(node.children)
            if not node.replies_checked:
                replies, state = search.missing_replies(node)
                for _, child in replies:
                    _in_any_order(child)
                have = {id(node), *(id(child) for _, child in node.children)}
                search._add_replies(node, [(steps, child) for steps, child in replies
                                           if id(search._table.get(search._key(child))) not in have], True)
                self.counts["replay.answers"] += len(replies)
                node.replies_checked = state == "all"
                self._partial = self._partial or state != "all"
        children = [child for _, child in node.children or []]
        if fresh and firsts:  # (the first ones are their pass, or the choices they owe)
            if not all(self._on(child, made, path) for child in children[:firsts]):
                return False
            self._open[made].append(node)
            if not all(self._on(child, made, path) for child in children[firsts:]):
                self.broken = True
                return False
            return True
        return all(self._on(child, made, path) for child in children)
