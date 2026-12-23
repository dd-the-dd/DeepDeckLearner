"""A relaxed heuristic h over the v2 Petri net (`petri.py`): how far `Victory(me)` is.

The relaxation keeps everything that helps and drops the rest:

- tokens are never taken away: inputs, resets and transfers out are ignored (consumption ignored);
- an inhibitor of a hoser (a prohibition guard) is ignored; a tax term of a cost is ignored;
- the opponents' own actions (casts, land plays, abilities, attacks, blocks) are left out: they
  are their choices, and a relaxed opponent paying life into my win is no plan (the search's
  opponent nodes handle them). So every attacker is unblocked: the opponent's potential blockers
  never change h;
- a weight that reads the marking takes its optimistic value: every place lies between its initial
  tokens (`lo`) and all the tokens it ever got (`hi`); a cost reducer counts `hi`, a "player who has
  lost" test counts `lo`.

Two modes:

- `budgets=False`, the plain delete relaxation (Metric-FF's numeric relaxed planning graph): each
  layer fires every applicable transition once;
- `budgets=True` (default), the same plus a firing budget: a transition that spends a conserved
  place (a card in hand, a land drop, the phase token, mana) fires at most as often as that place
  ever got tokens. Still a relaxation (any real firing sequence stays within it), much tighter:
  turns are no longer free, a card in hand is cast once by each way to cast it.

  The budget is each transition's own, never shared between the consumers of a place: the
  relaxed graph fires every consumer it can, so a shared budget let a consumer the plan does not
  use (a discard for a cost, made possible a layer early by mana already in the pool) spend the
  token a later consumer needed, and cut a line that wins (`h = inf`) or delayed it a turn. The
  extracted plan does share them: its firings spend at most the tokens a place ever got.

With the count credit (`count_credit.py`, `DEEPDECK_COUNT_CREDIT`, off by default) a move that gives a
count gives the difference each time the count grows, and the ways to make one card give together no
more than its copies allow.

A batch transition (an attack, a hit: one firing per creature of a kind) costs one action per
combat it is used in, not one per creature: the plan counts `ceil(firings / most in one layer)`.
A swarm of 50 identical tokens is one attack and one hit a combat.

`hmax` is the first layer where `Victory(me)` holds. `h` is the length of a relaxed plan extracted
backwards FF-style (each sub-goal "place >= k" taken from its earliest achievers, repeated
`ceil(k / output)` times). `h = inf` when even the relaxed world cannot reach `Victory(me)`: a safe
cut. The relevant cards (the outs) are the cards of the transitions in the plan.

When nothing new fires for a whole round of the turn (every step of every player: a shorter window
misses growth that comes once a turn, such as creatures losing summoning sickness), the round's
growth is extrapolated linearly to the next transition that becomes applicable, so a clock of 2
damage a turn against 20 life costs a few rounds of work, not ten; if no transition that never
fired can become applicable at that growth, `h = inf`. That inf is a proof only when the round
grew nothing, or when nothing that can still fire leads to `Victory(me)` (`_goal_may_grow`: the
transitions that fire now, then every one a place they grow may unblock, at any growth). Otherwise
it is `capped` (`capped_by = "extrapolation"`): a producer held by its budget, which fires once
every few rounds, shows no growth in the last round and still grows. An inf is `capped` too
(`capped_by = "count"`) when a move that fired gives a count that has grown since, and what it would
give now may lead to the goal (`_outgrown`).

Pumps (`set_pumps`, loop acceleration's library in `adversarial.py`): a cycle of moves the search
has seen leave every place it changes higher can run any number of times. Once every move of its
body has fired in the graph (the body is reachable), the places it grows are unbounded (`hi = inf`,
Karp and Miller's omega), so a need on them costs the plan one action, the pump, however large it
is: a few hundred iterations no longer read as a few hundred actions. A place at `inf` spends no
budget (`_try`). `evaluate(marking, omega=False)` leaves the pumps out (the loop's own count is
chosen on that h).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from . import count_credit
from .petri import STEPS, Expr, Least, Lin, PetriNet, Transition, Unless

INF = math.inf
CHOICES = frozenset({"cast", "land", "mana", "activate", "trigger", "attack", "block", "assign"})
"""Transitions a player chooses to fire (or that need their choices first). The control net's
passes, draws, losses and the claim are not choices of the side they belong to."""
MAX_LAYERS = 20000
CAPPED_LAYERS = "layers"
"""`HResult.capped_by`: the layer limit (`MAX_LAYERS`) stopped the graph."""
CAPPED_EXTRAPOLATION = "extrapolation"
"""`HResult.capped_by`: the round's extrapolation found no transition to unblock, while a place
still grew and something that can still fire leads to the goal (`Relaxation._goal_may_grow`)."""

CAPPED_COUNT = "count"
"""`HResult.capped_by`: a move of the graph gave what a count allowed when it fired, its budget is
spent, and the count has grown since: made later, the move gives more (`Relaxation._outgrown`)."""


@dataclass
class HResult:
    h: float
    """Relaxed plan length (every action, passes included); `inf` if unreachable."""
    hmax: float
    """Layer where the goal first holds."""
    actions: float = INF
    """Plan length without the control net's passes."""
    passes: float = INF
    plan: dict[str, int] = field(default_factory=dict)
    relevant_cards: list[str] = field(default_factory=list)
    layers: int = 0
    """Layers actually computed (jumps excluded)."""
    jumps: int = 0
    seconds: float = 0.0
    capped: bool = False
    """`h` is inf because the graph stopped before it knew (`capped_by`), not because the goal is
    out of reach: it proves nothing (a search counts such a cut as no proof of the loss)."""
    capped_by: str = ""
    """Why `capped`: `CAPPED_LAYERS` (the layer limit) or `CAPPED_EXTRAPOLATION` (an unsure round's
    extrapolation); "" when not capped."""

    def to_dict(self) -> dict[str, Any]:
        return {"h": self.h, "hmax": self.hmax, "actions": self.actions, "passes": self.passes,
                "relevantCards": self.relevant_cards, "layers": self.layers, "jumps": self.jumps,
                "seconds": round(self.seconds, 6), "plan": self.plan, "capped": self.capped,
                "cappedBy": self.capped_by}


@dataclass
class _Compiled:
    t: Transition
    consumed: list[tuple[str, Expr, bool]]
    """(place, weight, conserved): inputs and the generic mana."""
    reads: list[tuple[str, Expr]]
    ge: list[tuple[str, Expr]]
    le: list[tuple[str, Expr]]
    outputs: list[tuple[str, Expr]]
    transfers: list[tuple[str, str]]
    watch: set[str]
    stuck: list[tuple[str, float]]
    """Needs on places nothing in the relaxation fills (only the opponent's choices, such as a
    block): met by the initial marking or never."""
    consumed_c: tuple[tuple[str, Expr, bool, float | None, tuple[str, ...]], ...] = ()
    reads_c: tuple[tuple[str, Expr, float | None, tuple[str, ...]], ...] = ()
    ge_c: tuple[tuple[str, Expr, float | None, tuple[str, ...]], ...] = ()
    outputs_c: tuple[tuple[str, Expr, float | None], ...] = ()
    counting: tuple[tuple[str, bool, tuple[tuple[Expr, float | None, float], ...]], ...] = ()
    """The outputs whose weight reads places (a count), per place they grow: (the place, whether a
    transfer of the same move fills it too, each arc there as (weight, its constant value or None, what
    one firing adds itself to the count its weight reads))."""
    """The same arcs with each weight's value when it reads no place (`Expr.constant`), so the
    planning graph skips `Expr.bound` for them (None when it reads the marking), and for a need
    the places whose growth can meet it once it is unmet: the place and the places that lower the
    weight (`_lowering`). Nothing else changes an unmet need: `hi` and the firings
    only grow during an evaluation, and `lo` is the marking."""


def _lowering(weight: Expr) -> set[str]:
    """Places whose growth can lower `weight.bound(hi, lo, False)`: the negative terms
    (`Expr.helpful(False)`) and an `Unless` place (its weight drops to 0 once the place holds a
    token)."""
    out = set(weight.helpful(False))
    if isinstance(weight, Unless):
        out |= {weight.place} | _lowering(weight.inner)
    elif isinstance(weight, Least):
        out |= _lowering(weight.a) | _lowering(weight.b)
    return out


def _counting(outputs: Iterable[tuple[str, Expr, float | None]], transfers: Iterable[tuple[str, str]],
              ) -> tuple[tuple[str, bool, tuple[tuple[Expr, float | None, float], ...]], ...]:
    """`_Compiled.counting`. What a firing adds to its own count is not there yet when it reads it (its
    fixed outputs, on a plain `Lin`; 0 for the other weights: the count is then read too high, never
    too low)."""
    arcs = list(outputs)
    fixed: dict[str, float] = defaultdict(float)
    for place, _, value in arcs:
        fixed[place] += value or 0.0
    filled = {place for _, place in transfers}
    out = []
    for place in dict.fromkeys(p for p, _, value in arcs if value is None):
        rows = tuple((w, value, sum(coef * fixed.get(q, 0.0) for coef, q, harmful in w.terms if coef > 0 and not harmful)
                      if value is None and type(w) is Lin else 0.0) for p, w, value in arcs if p == place)
        out.append((place, place in filled, rows))
    return tuple(out)


class Relaxation:
    """Compiles once per net (relevance pruning, watch lists); `evaluate` runs per marking."""

    def __init__(self, net: PetriNet, player: str | None = None, *, budgets: bool = True,
                 credit_counts: bool | None = None) -> None:
        """`credit_counts`: the count credit (`count_credit.py`), by default its flag."""
        self.net = net
        self.player = player or net.players[0]
        self.goal = f"Victory:{self.player}"
        self.budgets = budgets
        self.period = len(STEPS) * len(net.players)
        self.compiled = self._compile()
        # aliveness: each distinct condition (a structural guard, a stuck need) is tested at most
        # once per marking, when a transition carrying it is first looked at (most transitions
        # share a few, such as "I have not lost")
        conditions: dict[tuple[Any, ...], int] = {}
        self._conditions: list[tuple[str, str, Any]] = []
        self._condition_ids: dict[str, tuple[int, ...]] = {}
        for c in self.compiled.values():
            ids = []
            for key in [("le", p, rhs) for p, rhs in c.le] + [("stuck", p, w) for p, w in c.stuck]:
                if key not in conditions:
                    conditions[key] = len(self._conditions)
                    self._conditions.append(key)
                ids.append(conditions[key])
            self._condition_ids[c.t.id] = tuple(ids)
        # the first layer looks only at transitions whose anchor (one place they need a constant
        # number of tokens from: the one fewest transitions need, most often empty) holds enough
        # now; the others need that place to grow first, and are released when it does
        self._anchored: dict[str, list[tuple[str, float]]] = defaultdict(list)
        self._unanchored: list[str] = []
        constant_needs: dict[str, list[tuple[str, float]]] = {}
        sharing: dict[str, int] = defaultdict(int)
        for c in self.compiled.values():
            needs = [(p, v) for p, _, v, _ in c.reads_c if v is not None and v > 0]
            needs += [(p, v) for p, _, v, _ in c.ge_c if v is not None and v > 0]
            needs += [(p, v) for p, _, _, v, _ in c.consumed_c if v is not None and v > 0]
            constant_needs[c.t.id] = needs
            for place in {p for p, _ in needs}:
                sharing[place] += 1
        for tid, needs in constant_needs.items():
            if needs:
                place, value = min(needs, key=lambda pv: (sharing[pv[0]], -pv[1], pv[0]))
                self._anchored[place].append((tid, value))
            else:
                self._unanchored.append(tid)
        for items in self._anchored.values():
            items.sort(key=lambda tv: tv[1])  # released in order of need as the place grows
        self._all = list(self.compiled.values())
        self._counters = [c for c in self._all if c.counting or c.transfers]
        """The transitions whose firing gives what a place holds then: an output that reads a count,
        a transfer (`_outgrown`)."""
        on = count_credit.ENABLED if credit_counts is None else credit_counts
        self.credit = count_credit.build(self._all) if on and budgets else None
        """The count credit's tables; None: off, or no output of the net reads a count."""
        self.pumps: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
        """(id, the body's transitions the graph must fire, the places it grows): `set_pumps`."""
        self.pump_bodies: dict[str, tuple[str, ...]] = {}
        """Each pump's transitions, all of them (the plan's landmarks read them)."""
        from .netkernel import attach_relaxation
        self.kernel: Any = attach_relaxation(self)
        """The compiled integer net's evaluation (`netkernel`, off by default); None: Python."""

    def _compile(self) -> dict[str, _Compiled]:
        net = self.net
        producers: dict[str, list[Transition]] = defaultdict(list)
        for t in net.transitions.values():
            if t.kind in CHOICES and t.side not in (None, self.player):
                continue  # the opponents' choices are theirs: never relaxed in my favour
            if t.provenance.get("unseen") and t.side not in (None, self.player):
                # an opponent's draw from a library I have not seen: the search answers every card
                # (the worst for me), never chosen in my favour here. Left out, the relaxed world
                # wins less (an h = inf cut only disproves, never makes a false proof), and an
                # unseen library is not a route for it to deck them turn after turn
                continue
            for place, _ in t.outputs:
                producers[place].append(t)
            for _, place in t.transfers:
                producers[place].append(t)
        wanted: set[str] = {self.goal}
        frontier = [self.goal]
        relevant: dict[str, Transition] = {}
        while frontier:
            place = frontier.pop()
            for t in producers.get(place, []):
                if t.id in relevant:
                    continue
                relevant[t.id] = t
                needs: set[str] = set()
                for p, w in [*t.inputs, *t.reads]:
                    needs.add(p)
                    needs |= w.helpful(False)
                for g in t.guards:
                    if g.op == ">=":
                        needs.add(g.place)
                        needs |= g.rhs.helpful(False)
                if t.generic is not None:
                    needs.add(f"mana:{t.generic[0]}")
                    needs |= t.generic[1].helpful(False)
                for _, w in t.outputs:
                    needs |= w.helpful(True)
                needs |= {src for src, _ in t.transfers}
                for p in needs - wanted:
                    wanted.add(p)
                    frontier.append(p)
        compiled: dict[str, _Compiled] = {}
        for t in relevant.values():
            # a card a request asks for (a discard, `discard_requests`; a delve exile, `delves`):
            # one move per card it may take, all applicable at once here, and each would spend its
            # card's budget; only the request's count is spent, or the cards it could take are
            # never used otherwise in the relaxed world (cast, or returned by their own trigger)
            request = t.provenance.get("request")
            consumed = [(p, w, (net.places[p].conserved if p in net.places else True) and (not request or p == request))
                        for p, w in t.inputs]
            if t.generic is not None:
                consumed.append((f"mana:{t.generic[0]}", t.generic[1], True))
            ge = [(g.place, g.rhs) for g in t.guards if g.op == ">="]
            le = [(g.place, g.rhs) for g in t.guards if g.op == "<=" and g.family == "structural"]
            watch: set[str] = set()
            for p, w, _ in consumed:
                watch |= {p} | w.places()
            for p, w in t.reads:
                watch |= {p} | w.places()
            for p, w in ge:
                watch |= {p} | w.places()
            outputs = [(p, w) for p, w in t.outputs if p in wanted]
            transfers = [(a, b) for a, b in t.transfers if b in wanted]
            watch |= {a for a, _ in transfers}
            stuck = [(p, w.constant() or 0.0) for p, w, _ in consumed if p not in producers]
            stuck += [(p, w.constant() or 0.0) for p, w in t.reads if p not in producers]
            compiled[t.id] = _Compiled(
                t, consumed, list(t.reads), ge, le, outputs, transfers, watch, [(p, w) for p, w in stuck if w > 0],
                consumed_c=tuple((p, w, conserved, w.constant(), (p, *sorted(_lowering(w))))
                                 for p, w, conserved in consumed),
                reads_c=tuple((p, w, w.constant(), (p, *sorted(_lowering(w)))) for p, w in t.reads),
                ge_c=tuple((p, w, w.constant(), (p, *sorted(_lowering(w)))) for p, w in ge),
                outputs_c=tuple((p, w, w.constant()) for p, w in outputs),
                counting=_counting(((p, w, w.constant()) for p, w in outputs), transfers))
        return compiled

    def set_pumps(self, pumps: Iterable[tuple[str, Iterable[str], Iterable[str]]]) -> None:
        """The pumps `evaluate` may run: (id, the body's transitions, the places one iteration
        grows). A pump none of whose transitions leads to the goal is left out."""
        kept: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
        bodies: dict[str, tuple[str, ...]] = {}
        for pid, body, places in pumps:
            moves = tuple(dict.fromkeys(t for t in body if t in self.net.transitions))
            needs = tuple(t for t in moves if t in self.compiled)
            grows = tuple(dict.fromkeys(places))
            if needs and grows and pid not in bodies:
                kept.append((pid, needs, grows))
                bodies[pid] = moves
        self.pumps = kept
        self.pump_bodies = bodies
        if self.kernel is not None:
            self.kernel.set_pumps(kept)

    # -- the relaxed planning graph

    def _fires_allowed(self, c: _Compiled, hi: Mapping[str, float], lo: Mapping[str, float],
                       fired: int) -> int:
        return self._try(c, hi, lo, fired)[0]

    def _try(self, c: _Compiled, hi: Mapping[str, float], lo: Mapping[str, float],
             fired: int) -> tuple[int, tuple[str, ...]]:
        """How often `c` fires in this layer, and when it cannot, the places whose growth may let
        it (none: never again in this evaluation).

        With budgets, `c` fires at most `hi / w` times in all for each conserved place it spends:
        `w` (the optimistic weight, never above a real firing's) times its firings is at most the
        tokens the place ever got. `fired` is its firings so far."""
        allowed: float = INF
        if c.t.max_fires is not None:
            allowed = float(c.t.max_fires - fired)
            if allowed <= 0:
                return 0, ()
        for place, weight, value, blockers in c.reads_c:
            if hi.get(place, 0.0) < (weight.bound(hi, lo, False) if value is None else value):
                return 0, blockers
        for place, rhs, value, blockers in c.ge_c:
            if hi.get(place, 0.0) < (rhs.bound(hi, lo, False) if value is None else value):
                return 0, blockers
        for place, weight, conserved, value, blockers in c.consumed_c:
            w = weight.bound(hi, lo, False) if value is None else value
            have = hi.get(place, 0.0)
            if have < w:
                return 0, blockers
            # a place grown without bound (a relaxed untap loop) spends no budget, as in the kernel
            if self.budgets and conserved and w > 0 and have != INF:
                allowed = min(allowed, math.floor(have / w + 1e-9) - fired)
                if allowed <= 0:
                    return 0, blockers
        if allowed == INF or not self.budgets:
            return 1, ()
        return int(allowed), ()

    def evaluate(self, marking: Mapping[str, float], omega: bool = True) -> HResult:
        """h at `marking`; `omega`: with the pumps (`set_pumps`)."""
        if self.kernel is not None:
            return self.kernel.evaluate(marking, omega)  # type: ignore[no-any-return]
        started = time.perf_counter()
        lo = dict(marking)
        hi = dict(marking)
        held: dict[int, bool] = {}
        verdicts: dict[str, bool] = {}

        def is_alive(tid: str) -> bool:
            verdict = verdicts.get(tid)
            if verdict is None:
                verdict = True
                for i in self._condition_ids[tid]:
                    ok = held.get(i)
                    if ok is None:
                        kind, place, rhs = self._conditions[i]
                        ok = held[i] = (lo.get(place, 0.0) <= rhs.bound(hi, lo, True) if kind == "le"
                                        else lo.get(place, 0.0) >= rhs)
                    if not ok:
                        verdict = False
                        break
                verdicts[tid] = verdict
            return verdict

        alive_list: list[_Compiled] | None = None

        def alive() -> list[_Compiled]:
            nonlocal alive_list
            if alive_list is None:
                alive_list = [c for c in self._all if is_alive(c.t.id)]
            return alive_list

        # a transition is tested again only when a place that blocked its last test grows (or
        # after firing): the test it failed cannot pass before, so the layers are those of testing
        # every watcher of every grown place, with the same transitions firing the same amounts
        blocked: dict[str, list[str]] = defaultdict(list)
        released: dict[str, int] = {}
        """How many of a place's anchored transitions (sorted by need) its tokens already reached."""
        anchored = self._anchored
        compiled = self.compiled
        attempt = self._try
        fires: dict[str, int] = defaultdict(int)
        peak: dict[str, int] = defaultdict(int)
        moved: dict[str, float] = defaultdict(float)
        first: dict[str, int] = {}
        produced: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        agenda: set[str] = set(self._unanchored)
        pumps = self.pumps if omega else []
        pending = list(range(len(pumps)))
        """The pumps whose body has not fired in full yet."""
        grown: dict[str, int] = {}
        """A place made unbounded by a pump: the first such pump."""

        def release(place: str, amount: float, into: set[str]) -> None:
            items = anchored.get(place)
            if not items:
                return
            i = start = released.get(place, 0)
            while i < len(items) and items[i][1] <= amount:
                i += 1
            if i > start:
                into.update(tid for tid, _ in items[start:i])
                released[place] = i

        for place, amount in marking.items():
            if amount > 0:
                release(place, amount, agenda)
        credit = self.credit
        given: dict[int, float] = {}
        """What each cell of the credit has given its place so far."""
        rates: dict[tuple[int, int], float] = {}
        """What one firing of a cell's member gives, by (cell, member)."""
        dirty: set[int] = set()
        """The cells to read again: a place they count, or their card's, has grown."""
        history: deque[Any] = deque(maxlen=self.period)
        quiet = 0
        layer = 0
        computed = 0
        jumps = 0
        while hi.get(self.goal, 0.0) < 1:
            if computed >= MAX_LAYERS:
                return self._result(INF, INF, {}, computed, jumps, started, capped_by=CAPPED_LAYERS)
            layer += 1
            computed += 1
            batch: list[tuple[_Compiled, int]] = []
            for tid in agenda:
                verdict = verdicts.get(tid)
                if not (is_alive(tid) if verdict is None else verdict):
                    continue
                c = compiled[tid]
                k, blockers = attempt(c, hi, lo, fires[tid])
                if k > 0:
                    batch.append((c, k))
                else:
                    for place in blockers:
                        blocked[place].append(tid)
            credited: dict[int, float] = {}
            if credit is not None:
                credited = self._credited(credit, batch, dirty, fires, hi, lo, rates, given)
                dirty = set()
            if not batch and not credited:
                more = self._outgrown(fires, produced, moved, hi, lo)
                unsure = bool(more) and self._goal_may_grow(alive(), fires, hi, lo, more)
                return self._result(INF, INF, {}, computed, jumps, started,
                                    capped_by=CAPPED_COUNT if unsure else "")
            delta: dict[str, float] = defaultdict(float)
            fired_now: dict[str, int] = {}
            out_now: dict[str, dict[str, float]] = {}
            new = False
            drained: set[str] = set()
            for c, k in batch:
                tid = c.t.id
                made = produced[tid]
                mine: dict[str, float] | None = None
                for place, weight, value in c.outputs_c if credit is None else credit.plain[tid]:
                    amount = (weight.bound(hi, lo, True) if value is None else value) * k
                    if amount > 0:
                        delta[place] += amount
                        made[place] += amount
                        if mine is None:
                            mine = out_now[tid] = {}
                        mine[place] = amount
                for source, place in c.transfers:
                    # a transfer moves what entered its source and was not moved yet: every
                    # transfer of the layer reads the source as it was before the layer (the order
                    # of the batch changes nothing); the source counts as moved after it
                    amount = hi.get(source, 0.0) - moved[source]
                    if amount > 0:
                        drained.add(source)
                        delta[place] += amount
                        made[place] += amount
                        if mine is None:
                            mine = out_now[tid] = {}
                        mine[place] = mine.get(place, 0.0) + amount
                fires[tid] += k
                fired_now[tid] = k
                if k > peak[tid]:
                    peak[tid] = k
                if tid not in first:
                    first[tid] = layer
                    new = True
            if credit is not None:
                for i, amount in credited.items():
                    delta[credit.cells[i].place] += amount
            for source in drained:
                moved[source] = hi.get(source, 0.0)
            next_agenda = {c.t.id for c, _ in batch}
            for place, amount in delta.items():
                hi[place] = hi.get(place, 0.0) + amount
                waiting = blocked.pop(place, None)
                if waiting:
                    next_agenda.update(waiting)
                release(place, hi[place], next_agenda)
                if credit is not None:
                    dirty.update(credit.wake.get(place, ()))
            if new and pending:
                for i in list(pending):
                    _, body, places = pumps[i]
                    if any(fires.get(tid, 0) <= 0 for tid in body):
                        continue
                    # every move of the pump has fired: it can run any number of times
                    pending.remove(i)
                    for place in places:
                        if place not in grown:
                            grown[place] = i
                        hi[place] = INF
                        waiting = blocked.pop(place, None)
                        if waiting:
                            next_agenda.update(waiting)
                        release(place, INF, next_agenda)
                        if credit is not None:
                            dirty.update(credit.wake.get(place, ()))
            agenda = next_agenda
            history.append((dict(delta), fired_now, out_now, credited))
            quiet = 0 if new else quiet + 1
            if quiet >= self.period and hi.get(self.goal, 0.0) < 1:
                periods = self._periods_to_next(alive(), fires, hi, lo, history)
                if periods == INF:
                    # a proof only when the round grew nothing or nothing leads to the goal now
                    grew = any(amount > 0 for d, *_ in history for amount in d.values())
                    # and no move would give more now than when it fired
                    more = self._outgrown(fires, produced, moved, hi, lo)
                    if credit is not None:  # the cells the last layer woke
                        more |= {tid for i in dirty for tid, _ in credit.cells[i].members if fires.get(tid, 0) > 0}
                    unsure = (grew or bool(more)) and self._goal_may_grow(alive(), fires, hi, lo, more)
                    return self._result(INF, INF, {}, computed, jumps, started, capped_by="" if not unsure
                                        else CAPPED_EXTRAPOLATION if grew else CAPPED_COUNT)
                if periods > 1:
                    skip = int(periods) - 1
                    for d, f, out, cells in history:
                        for place, amount in d.items():
                            hi[place] = hi.get(place, 0.0) + amount * skip
                        for tid, k in f.items():
                            fires[tid] += k * skip
                        for tid, amounts in out.items():
                            for place, amount in amounts.items():
                                produced[tid][place] += amount * skip
                        for i, amount in cells.items():
                            given[i] += amount * skip
                    if credit is not None:
                        dirty = set(range(len(credit.cells)))
                    layer += skip * self.period
                    jumps += 1
                    agenda = {c.t.id for c in alive()}
                    blocked.clear()
                history.clear()
                quiet = 0
        if credit is not None:
            for (i, j), rate in rates.items():
                if rate > 0:
                    tid = credit.cells[i].members[j][0]
                    produced[tid][credit.cells[i].place] += rate * fires[tid]
        plan = self._extract(marking, hi, lo, fires, first, produced, grown, pumps)
        transitions = self.net.transitions
        cost = sum(math.ceil(n / max(1, peak[tid])) if tid in transitions and transitions[tid].batch else n
                   for tid, n in plan.items())
        return self._result(cost, float(layer), plan, computed, jumps, started)

    # -- the count credit (`count_credit.py`)

    def _credited(self, credit: count_credit.Tables, batch: list[tuple[_Compiled, int]], dirty: set[int],
                  fires: Mapping[str, int], hi: Mapping[str, float], lo: Mapping[str, float],
                  rates: dict[tuple[int, int], float], given: dict[int, float]) -> dict[int, float]:
        """What each cell gives more in this layer, by its index: those of the moves that fire now
        (`batch`, not in `fires` yet) and the `dirty` ones. Updates `rates` and `given`."""
        now = {c.t.id: k for c, k in batch}
        out: dict[int, float] = {}
        for i in sorted(dirty.union(*(credit.cells_of.get(tid, ()) for tid in now))):
            cell = credit.cells[i]
            ways: list[tuple[float, int]] = []
            for j, (tid, arcs) in enumerate(cell.members):
                n = fires.get(tid, 0) + now.get(tid, 0)
                if n > 0:
                    rate = 0.0
                    for value, row in arcs:
                        rate += self._count(credit.rows[row], fires, hi, lo) if value is None else value
                    rates[i, j] = rate
                    ways.append((rate, n))
            amount = count_credit.best(ways, INF if cell.source is None else self._copies(cell.source, cell.spends, hi))
            more = amount - given.get(i, 0.0)
            if more > 1e-9:
                out[i] = more
                given[i] = amount
        return out

    @staticmethod
    def _copies(source: str, spends: float, hi: Mapping[str, float]) -> float:
        have = hi.get(source, 0.0)
        return have if have == INF else math.floor(have / spends + 1e-9)

    def _count(self, row: count_credit.Row, fires: Mapping[str, int], hi: Mapping[str, float],
               lo: Mapping[str, float]) -> float:
        """The most a count is read at by a firing of its owner, among all the firings so far: what
        the marking holds and what the others netted, never above `hi`'s reading."""
        most = row.weight.bound(hi, lo, True)
        if type(row.weight) is not Lin or most == INF:
            return most
        for tid, moved in row.loose:
            if fires.get(tid, 0) > 0 and (moved is None or hi.get(moved, 0.0) > 0):
                return most
        owner = row.owner
        gain = -row.own  # the firing that reads is one of those counted below: it is left out
        for tid, x in row.alone:
            gain += x * (max(fires.get(tid, 0), 1) if tid == owner else fires.get(tid, 0))
        for (source, spends), ways in row.shared.items():
            gain += count_credit.best([(x, max(fires.get(tid, 0), 1) if tid == owner else fires.get(tid, 0))
                                       for tid, x in ways], self._copies(source, spends, hi))
        return min(most, row.weight.bound(lo, lo, True) + max(0.0, gain))

    def _periods_to_next(self, alive: list[_Compiled], fires: Mapping[str, int], hi: Mapping[str, float],
                         lo: Mapping[str, float], history: deque[Any]) -> float:
        """Whole periods until some transition that never fired becomes applicable, at the growth
        of the last period; `inf` if none can."""
        rate: dict[str, float] = defaultdict(float)
        for d, *_ in history:
            for place, amount in d.items():
                rate[place] += amount
        best = INF
        for c in alive:
            if fires.get(c.t.id, 0) > 0:
                continue
            need: float = 1.0
            conditions = [(p, w.bound(hi, lo, False)) for p, w in c.reads]
            conditions += [(p, r.bound(hi, lo, False)) for p, r in c.ge]
            conditions += [(p, w.bound(hi, lo, False)) for p, w, _ in c.consumed]
            for place, weight in conditions:
                gap = weight - hi.get(place, 0.0)
                if gap <= 0:
                    continue
                if rate.get(place, 0.0) <= 0:
                    need = INF
                    break
                need = max(need, math.ceil(gap / rate[place] - 1e-9))
            best = min(best, need)
        return best

    def _outgrown(self, fires: Mapping[str, int], produced: Mapping[str, Mapping[str, float]],
                  moved: Mapping[str, float], hi: Mapping[str, float], lo: Mapping[str, float]) -> set[str]:
        """The transitions that fired and would give more now: an output reads a count that has grown
        since, or a transfer's source holds tokens that came after it was `moved`. A drain equal to a count fires in the first layer it can, once per card; the permanent
        that raises the count may come in that very layer. The graph then holds the small drain only,
        and an inf that follows proves nothing."""
        out: set[str] = set()
        for c in self._counters:
            n = fires.get(c.t.id, 0)
            if n <= 0:
                continue
            if any(hi.get(source, 0.0) > moved.get(source, 0.0) for source, _ in c.transfers):
                out.add(c.t.id)
                continue
            if self.credit is not None:
                continue  # its counts are kept up to date
            for place, filled, arcs in c.counting:
                now = given = 0.0
                for weight, value, own in arcs:
                    now += weight.bound(hi, lo, True) - own if value is None else value
                    given += weight.bound(lo, lo, True) if value is None else value
                # (a place a transfer fills too: what the count alone gave is not kept apart, so
                # what it gave at the start stands for it)
                made = given * n if filled else produced[c.t.id].get(place, 0.0) if c.t.id in produced else 0.0
                if now * n > made + 1e-9:
                    out.add(c.t.id)
                    break
        return out

    def _goal_may_grow(self, alive: list[_Compiled], fires: Mapping[str, int], hi: Mapping[str, float],
                       lo: Mapping[str, float], more: Iterable[str] = ()) -> bool:
        """Whether `Victory(me)` may still grow, at any growth: the places the transitions that
        fire now grow, then those of every transition one of these places may unblock (a need
        unmet, or a budget spent, that its growth may meet: `_try`'s blockers), and so on. A
        transition left out can never fire again (`hi` only grows, a need is only met through its
        blockers), so a goal left out is out of reach for good; the closure is an
        over-approximation (any output counts, whatever its weight), so a goal in it is only
        maybe reachable. `more`: transitions whose spent firings would give more now (`_outgrown`);
        one that fired gives more, too, once a place its weights count grows."""
        more = frozenset(more)
        grown: set[str] = set()
        opened: set[str] = set()
        waiting: dict[str, list[_Compiled]] = defaultdict(list)
        queue: list[str] = []
        for c in alive:
            k, blockers = self._try(c, hi, lo, fires.get(c.t.id, 0))
            if k > 0 or c.t.id in more:
                self._open_growth(c, opened, grown, queue)
            else:
                for place in blockers:
                    waiting[place].append(c)
                if fires.get(c.t.id, 0) > 0:
                    if self.credit is not None:  # more copies of its card: more of its firings count
                        for i in self.credit.cells_of.get(c.t.id, ()):
                            if (card := self.credit.cells[i].source) is not None:
                                waiting[card].append(c)
                    for source, _ in c.transfers:
                        waiting[source].append(c)
                    for _, _, arcs in c.counting:
                        for weight, value, _ in arcs:
                            for place in sorted(weight.helpful(True)) if value is None else ():
                                waiting[place].append(c)
        while queue:
            for c in waiting.pop(queue.pop(), []):
                if c.t.id not in opened:
                    self._open_growth(c, opened, grown, queue)
        return self.goal in grown

    @staticmethod
    def _open_growth(c: _Compiled, opened: set[str], grown: set[str], queue: list[str]) -> None:
        """`c` may fire: every place it grows may grow (a constant weight of 0 grows nothing)."""
        opened.add(c.t.id)
        for place, _, value in c.outputs_c:
            if (value is None or value > 0) and place not in grown:
                grown.add(place)
                queue.append(place)
        for _, place in c.transfers:
            if place not in grown:
                grown.add(place)
                queue.append(place)

    # -- FF-style plan extraction

    def _extract(self, marking: Mapping[str, float], hi: Mapping[str, float], lo: Mapping[str, float],
                 fires: Mapping[str, int], first: Mapping[str, int],
                 produced: Mapping[str, Mapping[str, float]], grown: Mapping[str, int] | None = None,
                 pumps: list[tuple[str, tuple[str, ...], tuple[str, ...]]] | None = None) -> dict[str, int]:
        """The plan: `grown`'s places (made unbounded by `pumps`) cost the pump once, one action
        for all its places, before any other achiever."""
        achievers: dict[str, list[tuple[int, float, str]]] = defaultdict(list)
        for tid, outputs in produced.items():
            n = fires.get(tid, 0)
            if n <= 0:
                continue
            for place, amount in outputs.items():
                if amount > 0:
                    achievers[place].append((first[tid], -amount / n, tid))
        for items in achievers.values():
            items.sort()
        soon = {place: items[0][0] for place, items in achievers.items()}
        plan: dict[str, int] = {}
        need: dict[str, float] = {}
        supply: dict[str, float] = defaultdict(float)
        spent: dict[str, float] = defaultdict(float)
        """Tokens of each conserved place the plan's firings spend: the plan, unlike the graph,
        shares them (a card in hand is cast once, by one of its ways to cast it)."""
        queue: list[tuple[str, float]] = [(self.goal, 1.0)]
        steps = 0
        while queue and steps < 200000:
            steps += 1
            place, k = queue.pop()
            base = marking.get(place, 0.0)
            if k <= max(base, need.get(place, base)) + 1e-9:
                continue
            need[place] = k
            deficit = k - base - supply[place]
            if deficit > 1e-9 and grown and pumps is not None and place in grown:
                pid, _, places = pumps[grown[place]]
                plan[pid] = 1
                for q in places:
                    supply[q] = INF
                continue
            for _, neg, tid in achievers.get(place, []):
                if deficit <= 1e-9:
                    break
                per = -neg
                room = fires[tid] - plan.get(tid, 0)
                if self.budgets and room > 0:
                    room = self._room(self.compiled[tid], room, hi, lo, spent)
                if room <= 0:
                    continue
                add = min(room, max(1, math.ceil(deficit / per - 1e-9)))
                plan[tid] = plan.get(tid, 0) + add
                if self.budgets:
                    self._spend(self.compiled[tid], add, hi, lo, spent)
                n = fires[tid]
                moves = {target for _, target in self.compiled[tid].transfers}
                for out_place, amount in produced[tid].items():
                    # a transfer supplies only the place it was chosen for (its source is then asked)
                    if out_place not in moves or out_place == place:
                        supply[out_place] += amount / n * add
                queue += self._preconditions(self.compiled[tid], plan[tid], hi, lo)
                queue += self._output_needs(self.compiled[tid], place, min(per, deficit / add), hi, lo, soon)
                deficit -= per * add
        return plan

    def _room(self, c: _Compiled, room: int, hi: Mapping[str, float], lo: Mapping[str, float],
              spent: Mapping[str, float]) -> int:
        """At most `room` more firings of `c` in the plan, fewer if a conserved place it spends
        has not that many tokens left (all it ever got, less what the plan spends already)."""
        for place, weight, conserved, value, _ in c.consumed_c:
            w = weight.bound(hi, lo, False) if value is None else value
            have = hi.get(place, 0.0)
            if conserved and w > 0 and have != INF:
                room = min(room, math.floor((have - spent.get(place, 0.0)) / w + 1e-9))
        return room

    def _spend(self, c: _Compiled, add: int, hi: Mapping[str, float], lo: Mapping[str, float],
               spent: dict[str, float]) -> None:
        for place, weight, conserved, value, _ in c.consumed_c:
            w = weight.bound(hi, lo, False) if value is None else value
            if conserved and w > 0 and hi.get(place, 0.0) != INF:
                spent[place] += w * add

    def _output_needs(self, c: _Compiled, place: str, amount: float, hi: Mapping[str, float],
                      lo: Mapping[str, float], soon: Mapping[str, int]) -> list[tuple[str, float]]:
        """An output that reads the marking (an attack deals the power on board): to give `amount`
        a fire, its places must hold their share of it. With the count credit: what they hold now
        first, then the places the graph filled first (`soon`)."""
        out: list[tuple[str, float]] = [(source, amount) for source, target in c.transfers if target == place]
        for target, weight in c.outputs:
            if target != place or weight.constant() is not None:
                continue
            inner = weight
            while not hasattr(inner, "terms") and hasattr(inner, "inner"):
                inner = inner.inner
            terms = [(coef, q) for coef, q, harmful in getattr(inner, "terms", ()) if coef > 0 and not harmful]
            total = sum(coef * hi.get(q, 0.0) for coef, q in terms)
            if total <= 0:
                continue
            need = max(0.0, amount - getattr(inner, "const", 0.0))
            if total == INF:
                # a place a pump grows without bound: the whole need on the first such term
                for coef, q in terms:
                    if hi.get(q, 0.0) == INF:
                        out.append((q, need / coef))
                        break
                continue
            if self.credit is not None:
                for coef, q in terms:
                    need -= coef * lo.get(q, 0.0)
                for coef, q in sorted(terms, key=lambda term: soon.get(term[1], INF)):
                    if need <= 1e-9:
                        break
                    room = coef * (hi.get(q, 0.0) - lo.get(q, 0.0))
                    if room > 0:
                        out.append((q, lo.get(q, 0.0) + min(need, room) / coef))
                        need -= room
                continue
            for coef, q in terms:
                share = coef * hi.get(q, 0.0) / total
                if share > 0:
                    out.append((q, need * share / coef))
        return out

    def _preconditions(self, c: _Compiled, reps: int, hi: Mapping[str, float],
                       lo: Mapping[str, float]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        for place, weight, conserved in c.consumed:
            w = weight.bound(hi, lo, False)
            if w > 0:
                out.append((place, w * reps if self.budgets and conserved else w))
        for place, weight in c.reads:
            w = weight.bound(hi, lo, False)
            if w > 0:
                out.append((place, w))
        for place, rhs in c.ge:
            out.append((place, rhs.bound(hi, lo, False)))
        return out

    def _result(self, h: float, hmax: float, plan: dict[str, int], computed: int, jumps: int,
                started: float, capped_by: str = "") -> HResult:
        transitions = self.net.transitions  # a pump (`set_pumps`) is no transition
        passes = sum(n for tid, n in plan.items() if tid in transitions and transitions[tid].kind == "pass")
        cards = sorted({card for tid in plan if tid in transitions and (card := transitions[tid].card)})
        return HResult(h=h, hmax=hmax, actions=(h - passes) if h != INF else INF,
                       passes=passes if h != INF else INF, plan=plan, relevant_cards=cards,
                       layers=computed, jumps=jumps, seconds=time.perf_counter() - started,
                       capped=bool(capped_by), capped_by=capped_by)


def heuristic(net: PetriNet, marking: Mapping[str, float], player: str | None = None, *,
              budgets: bool = True) -> HResult:
    """One-shot h (compiles the relaxation; reuse a `Relaxation` to evaluate many markings)."""
    return Relaxation(net, player, budgets=budgets).evaluate(marking)
