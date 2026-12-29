"""The move generator: one player's moves in the net, each with the mana that pays for it.

Owns `Mover` (the enabled moves of one side at a marking: mana made in the same move, one move
per distinct payment, batches, combat damage assignments, the triggers that go on the stack
first), the classes of interchangeable mana abilities it pays with (`mana_classes`), and
`unlockers` (a player's moves the relaxation never needs but the search keeps).
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from functools import cached_property
from heapq import heappop, heappush
from itertools import count, islice
from typing import Any

from .landmarks import expr_places
from .pace import breathe
from .petri import BATTLEFIELD_ZONES, Lin, PetriNet, Transition
from .petri_net import GENERIC_FIRST as GENERIC_FIRST
from .relaxed import CHOICES
from .search import MAX_BATCH, PLENTY, Step, marking_key

SETTLE_CACHE = 50000
"""Settled markings kept per move generator (a full cache is cleared)."""
PAYMENTS = 16
"""Distinct payments tried per move (the greedy one first)."""
PAYMENT_SLACK = 2
"""Taps a payment may have beyond the greedy one's (a filter, a source making more than one)."""


def _held_resolution(t: Transition) -> bool:
    """The resolution of an activation I left waiting on the stack (`held_activations`): mine
    to choose, which one next, since nothing ends the step while it waits."""
    return t.kind == "resolve" and bool(t.provenance.get("pending"))


ManaClasses = dict[tuple[str, int], tuple[dict[str, int], list[list[Transition]]]]
"""Each player's `mana_classes` in one net, by player and the net's number of transitions."""


def _most_left(owed: float, spare: tuple[float, ...], pips: tuple[int, ...],
               groups: tuple[tuple[tuple[int, ...], tuple[float, ...]], ...]) -> tuple[float, ...]:
    """The best of what is left of each colour, the scarcest first, once `owed` mana is made by tapping sources of
    `groups` (how much each takes from every colour, what each source makes, the most first), at least `pips` of them
    making each colour; below everything when they cannot make it."""
    rest = [0.0] * (len(groups) + 1)
    able = [(0,) * len(spare)] * (len(groups) + 1)
    for i in range(len(groups) - 1, -1, -1):
        rest[i] = rest[i + 1] + sum(groups[i][1])
        able[i] = tuple(n + len(groups[i][1]) * (each > 0) for n, each in zip(able[i + 1], groups[i][0], strict=True))
    best: tuple[float, ...] = (-PLENTY,)

    def tap(i: int, missing: float, left: tuple[float, ...], short: tuple[int, ...]) -> None:
        nonlocal best
        if missing > rest[i] or tuple(sorted(left)) <= best:  # (tapping more never leaves more)
            return
        if any(n > there for n, there in zip(short, able[i], strict=True)):
            return
        if missing <= 0 and max(short, default=0) <= 0:
            best = tuple(sorted(left))
            return
        own, made = groups[i]
        for one in (None, *made):
            if one is not None:
                missing -= one
                left = tuple(n - each for n, each in zip(left, own, strict=True))
                short = tuple(n - (each > 0) for n, each in zip(short, own, strict=True))
            tap(i + 1, missing, left, short)
            if missing <= 0 and max(short, default=0) <= 0:
                return

    tap(0, owed, spare, pips)
    return best


class Mover:
    """The moves of one player in the net: its choices (`relevant`, `likely_only`, `banned` and
    `held_out` filter them) and, for the side that runs the search, the transitions that are
    nobody's choice (passes, draws)."""

    def __init__(self, net: PetriNet, player: str, *, relevant: set[str] | None, own_turn_moves: bool,
                 likely_only: bool = False, classes: ManaClasses | None = None) -> None:
        self.net = net
        self.player = player
        self.choices = [t for t in net.transitions.values()
                        if not t.urgent and t.side == player and t.id not in net.needs_stack and (
                            (t.kind in CHOICES and t.kind != "mana"
                             and (relevant is None or t.id in relevant or t.kind == "block")
                             and not (likely_only and t.provenance.get("unlikely")))
                            or _held_resolution(t))]
        """`likely_only` leaves out the moves the net keeps only to follow the Engine (an Aura's
        bonus on the other side's creature): a search for a line does without them. A spell that must target a
        spell or an ability is no choice while the net has none on the stack (CR 601.2c), not even to be counted or
        to fill a graveyard."""
        self.forced = [t for t in net.transitions.values()
                       if not t.urgent and t.kind not in CHOICES and t.kind != "resolve"
                       and not t.provenance.get("edict") and not t.provenance.get("owes")] \
            if own_turn_moves else []
        """The moves no player chooses that a turn makes (passes, draws). Not a resolution of a move
        waiting on the stack (kind `resolve`): it resolves once the opponent passes (`resolve_held`)."""
        self.mana = sorted((t for t in net.transitions.values()
                            if not t.urgent and t.kind == "mana" and t.side == player), key=lambda t: t.id)
        self.pending: dict[str, list[Transition]] = defaultdict(list)
        """Each place of a trigger of this player's that waits to go on the stack (`trig:`), and
        the trigger moves that take it. CR 603.3: they go on the stack before the player gets
        priority, so while one can, the player's only moves are those (their order a choice)."""
        for t in net.transitions.values():
            if not t.urgent and t.kind == "trigger" and t.side == player:
                for place, _ in t.inputs:
                    if place.startswith(f"trig:{player}:"):
                        self.pending[place].append(t)
        self.flexibility = Counter(p for m in self.mana for p, _ in m.inputs if not p.startswith("mana:"))
        """How many mana abilities each permanent has (a land making one colour, or one of several)."""
        self.mana_places = [p for p in net.places if p == f"mana:{player}"
                            or p.startswith(f"mana:{player}:") and len(p.split(":")) == 3]
        size = (player, len(net.transitions))
        found = classes.get(size) if classes is not None else None
        if found is None:
            found = mana_classes(net, self.mana)
            if classes is not None:
                classes[size] = found
        self.mana_group, self.groups = found
        """Each mana ability's class of interchangeable abilities (`mana_classes`), and each class's
        abilities in order: a payment taps one ability per class and count, not per source. Movers of
        one net given the same `classes` find each player's once."""
        self.truncated = 0
        """Moves whose payments were cut at `PAYMENTS`."""
        self.all_payments = True
        """One move per distinct payment (`payments`); off: the greedy payment only."""
        self.held_back = False
        """Whether the last `moves(greedy_only=True)` left out a payment."""
        self.pips: dict[str, dict[str, float]] = {}
        """Each card's coloured mana per colour place (the most any of its casts needs)."""
        for t in net.transitions.values():
            if t.side == player and t.kind == "cast" and t.card:
                need = self.pips.setdefault(str(t.card), {})
                for p, w in t.inputs:
                    if p.startswith(f"mana:{player}:"):
                        need[p] = max(need.get(p, 0.0), w.constant() or 0.0)
        self.makes = {m.id: [p for p, _ in m.outputs if p.startswith(f"mana:{player}:")] for m in self.mana}
        """Each mana ability's colour places."""
        self.banned: set[str] = set()
        """Transitions the Engine refused (no legal action for them where the net had them
        enabled): left out of the search."""
        self.held_out: set[str] = set()
        """Moves left out of this search like banned ones (`AndOrSearch.survival` while nothing
        threatens me), set per `prove`."""
        self.needs = {t.id: frozenset(p for p, w in [*t.inputs, *t.reads]
                                      if (w.constant() or 0.0) > 0 and not p.startswith("mana:"))
                      for t in [*self.choices, *self.forced]}
        """Places (other than mana) each move needs a token from: a quick test before its arcs."""
        self._taps: dict[str, str] = {}
        """The untapped place of each permanent that makes mana, and its tapped one: a move that takes the tapped
        permanent (untaps it, returns or sacrifices it) can come after its mana, which floats (`_after_taps`)."""
        self._tapped_by: dict[str, dict[int, Transition]] = defaultdict(dict)
        """The mana abilities that leave a permanent in a tapped place, one per class (`mana_classes`)."""
        for m in self.mana:
            source = next((p for p, _ in m.inputs if p.startswith(f"bf:{player}:")), None)
            there = f"tapped:{source.split(':', 1)[1]}" if source is not None else ""
            if source is not None and any(p == there for p, _ in m.outputs) and not m.provenance.get("convoke"):
                self._taps[source] = there
                self._tapped_by[there].setdefault(self.mana_group[m.id], m)
        # each move under one place it needs (the one fewest moves need): a marking only looks at
        # the moves whose anchor holds tokens, in the pool's order (choices, then forced moves)
        pool = [*self.choices, *self.forced]
        sharing = Counter(p for t in pool for p in self.needs[t.id])
        self._anchors: dict[str, list[tuple[int, Transition]]] = defaultdict(list)
        self._free: list[tuple[int, Transition]] = []
        """Moves that need no token (other than mana): looked at in every marking."""
        self._numbers = net.transitions.numbers
        """The net's moves whose chosen number has no maximum (`numbers.Numbers`)."""
        self._orders = {t.id: order for order, t in enumerate(pool)
                        if self._numbers is not None and t.id in self._numbers.families}
        for order, t in enumerate(pool):
            needs = self.needs[t.id]
            if needs:
                self._anchors[min(needs, key=lambda p: (sharing[p], p))].append((order, t))
            else:
                self._free.append((order, t))
        self._first_forced = len(self.choices)
        self._ways: dict[tuple[Any, ...], tuple[list[Step] | None, bool]] = {}
        """`best_payment` by cost, by what is asked for of each colour and by all that the mana
        abilities and the cost read of the marking: two positions alike there are paid alike."""
        self._paid_for: dict[tuple[Any, ...], bool] = {}
        """`can_pay` by the same, whatever is asked for of each colour."""
        self._sources_now: tuple[float, ...] | None = None
        """What the mana abilities read of the marking `moves` is listing."""
        self._asked: dict[str | None, dict[str, float]] = {}
        """`_demand` of that marking, by the card cast."""
        self._shared_at: dict[str, float] | None = None
        """The marking `_asked` and `_tapped` were read at."""
        self._tapped: dict[Any, Any] = {}
        """The positions of that marking with some sources tapped, what they leave (`_left`) and the state they are,
        by those taps in any order: the costs of a marking share them."""
        self._costs: dict[str, tuple[Any, ...]] = {}
        """`_cost` by move."""
        self.tick: Callable[[], None] | None = None
        """Called for each move looked at and each payment tried: it may raise to stop (nothing is left
        half made). A position with many targets and mana sources takes long to go through."""
        self._settled: dict[Any, dict[str, float]] = {}
        """`net.settle` by marking: the same marking settles the same way, and moves in another
        order (or another move with the same effect) reach it again."""

    def settle(self, marking: Mapping[str, float]) -> dict[str, float]:
        """`net.settle(marking)`, cached (a copy: callers may change it)."""
        key = marking_key(marking)
        done = self._settled.get(key)
        if done is None:
            if len(self._settled) >= SETTLE_CACHE:
                self._settled.clear()
            done = self._settled[key] = self.net.settle(marking)
        return dict(done)

    def candidates(self, marking: Mapping[str, float], *, forced: bool = True) -> list[Transition]:
        """The pool's moves whose anchor holds tokens (every other move lacks a token it needs),
        in the pool's order."""
        found = [*self._free]
        for place, amount in marking.items():
            if amount > 0:
                here = self._anchors.get(place)
                tapped = self._taps.get(place)
                if tapped is not None and marking.get(tapped, 0.0) <= 0:
                    found += self._anchors.get(tapped, ())
                if here is not None:
                    found += here
                elif self._numbers is not None and ":n" in place:
                    # what waits there chose a number larger than those written
                    found += [(self._orders[f.last.id], t) for f, t in self._numbers.at(place) if f.last.id in self._orders]
        found.sort(key=lambda item: item[0])
        return [t for order, t in found if forced or order < self._first_forced]

    def larger(self, marking: Mapping[str, float], t: Transition) -> list[Transition]:
        """After the last move written of a choice of a number (an X), those of each larger number the player can
        pay at `marking`: a number has no maximum but what pays for it."""
        if t.id not in self._orders or self._numbers is None:
            return []
        make = self._numbers.larger(t)
        found: list[Transition] = []
        if (first := next(make, None)) is None or not self.can_pay(marking, first):
            return found
        found.append(first)
        # more of a number costs more: as far as the mana there is could go, then between what is paid and what is not
        pool = f"mana:{self.player}"

        def cost(m: Transition) -> float:
            return sum(w.value(marking) for p, w in m.inputs if p == pool) + (m.generic[1].value(marking) if m.generic else 0.0)

        step = cost(first) - cost(t)
        ahead = 1 if step <= 0 else max(1, int((marking.get(pool, 0.0) + self.mana_there(marking) - cost(first)) // step))
        paid = 0
        short: int | None = None  # (the ranks in `found` of the largest known to be paid, the least known not to be)
        while short is None or short - paid > 1:
            at = paid + ahead if short is None else (paid + short) // 2
            found += islice(make, max(0, at + 1 - len(found)))
            at = min(at, len(found) - 1)
            if at == paid:
                break
            if self.can_pay(marking, found[at]):
                paid, ahead = at, 1
            else:
                short = at
        return found[:paid + 1]

    def _all_paid(self, marking: Mapping[str, float], t: Transition) -> dict[str, float]:
        """`marking` with all the mana `t` could ask, and the creatures it needs tapped for convoke when no mana may pay
        for it (`manaless_casts`)."""
        return {**marking, **dict.fromkeys(self.mana_places, PLENTY), **{p: w.value(marking) for p, w in t.inputs if p.startswith("cvk:")}}

    def can_pay(self, marking: Mapping[str, float], t: Transition) -> bool:
        """Whether some mana makes `t` enabled (`with_mana`, once per cost and marking)."""
        if self._sources_now is None:
            self._read(marking)
        if self.net.enabled(marking, t):
            return True
        rich = self._all_paid(marking, t)
        if not self.net.enabled(rich, t):
            return False
        cost = self._cost(t)
        key = (cost, self._sources_now, tuple(marking.get(p, 0.0) for p in self._read_by[cost]))
        if key not in self._paid_for:
            if len(self._paid_for) >= SETTLE_CACHE:
                self._paid_for.clear()
            self._paid_for[key] = self.with_mana(marking, t) is not None
        return self._paid_for[key]

    def can_pay_now(self, marking: Mapping[str, float], t: Transition) -> bool:
        """`can_pay` at another position than the one being read."""
        cost = self._cost(t)
        key = (cost, tuple(marking.get(p, 0.0) for p in self._mana_reads), tuple(marking.get(p, 0.0) for p in self._read_by[cost]))
        if key not in self._paid_for:
            if len(self._paid_for) >= SETTLE_CACHE:
                self._paid_for.clear()
            self._paid_for[key] = self.with_mana(marking, t) is not None
        return self._paid_for[key]

    def mana_there(self, marking: Mapping[str, float]) -> float:
        """The most mana the sources in play can still make, each tapped once for the most it makes."""
        key = tuple(marking.get(p, 0.0) for p in self._mana_reads)
        known = self._there.get(key)
        if known is None:
            if len(self._there) >= SETTLE_CACHE:
                self._there.clear()
            known = self._there[key] = sum(self._most_made(marking, abilities) * copies
                                           for copies, abilities in self._left(marking, False, frozenset())[0].values())
        return known

    def _most_made(self, marking: Mapping[str, float], abilities: Sequence[Transition]) -> float:
        """The most mana one of these abilities adds, less what it costs."""
        pool = f"mana:{self.player}"
        return max(0.0, *(sum([w.value(marking) for p, w in m.outputs if p == pool]) -
                          sum([w.value(marking) for p, w in m.inputs if p == pool]) for m in abilities))

    @cached_property
    def _there(self) -> dict[tuple[float, ...], float]:
        return {}

    @cached_property
    def costly(self) -> dict[str, list[tuple[int, Transition, list[tuple[str, Any]]]]]:
        """The casts and abilities the player pays mana for, by where their card must be: (rank, the move, its mana)."""
        out: dict[str, list[tuple[int, Transition, list[tuple[str, Any]]]]] = defaultdict(list)
        for i, t in enumerate(self.choices):
            cost = [(place, w) for place, w in t.inputs if place.startswith("mana:")]
            if t.kind in {"cast", "activate"} and (cost or t.generic is not None):
                zones = ("hand",) if t.kind == "cast" else ("bf", "tapped")
                for zone in zones:
                    out[f"{zone}:{self.player}:{t.card}"].append((i, t, cost))
        return out

    def triggers_first(self, marking: Mapping[str, float], held: set[str]) -> list[Transition]:
        """The player's triggers waiting to go on the stack that can (CR 603.3), in id order;
        [] when none waits, or none of those waiting can (no legal target, say)."""
        if not self.pending:
            return []
        out = {t.id: t for place in held if place in self.pending for t in self.pending[place]
               if t.id not in self.banned and t.id not in self.held_out and self.with_mana(marking, t) is not None}
        return [out[k] for k in sorted(out)]

    def with_mana(self, marking: Mapping[str, float], t: Transition) -> list[Step] | None:
        """`t` with the mana it needs made first: [] when enabled as is, None when no mana makes
        it enabled. Mana abilities that make a colour `t` takes go first, then the others."""
        if self.net.enabled(marking, t):
            return []
        if not self.mana or t.generic is None and not any(p.startswith(("mana:", "cvk:")) for p, _ in t.inputs):
            return None  # any move with a mana cost: a spell, an ability, an attack paying a tax
        rich = self._all_paid(marking, t)
        if not self.net.enabled(rich, t):
            return None
        current = dict(marking)
        steps: list[Step] = []
        colours = [(p, w) for p, w in t.inputs if p.startswith(f"mana:{self.player}:")]
        sources = self.sources(t)
        # what `t` takes or reads besides mana: a payment that takes it (a land with an ability tapped for its own
        # cost) leaves `t` impossible
        own = [(p, w.value(marking)) for p, w in (*t.inputs, *t.reads) if not p.startswith("mana:")]
        while len(steps) < 40:
            # first the abilities making a colour `t` still lacks (not the mana count every
            # ability adds to; a creature tapped for convoke pays a colour too), those paid by no
            # mana before the filters; the other abilities of a permanent that could make it last
            # (a land making {C}, or any colour for {1}, is kept for the colour); a creature
            # tapped for convoke after the mana abilities, for {1} unless it pays a colour still
            # lacking; the sources with the fewest choices first; then by id
            missing = {p for p, w in colours if current.get(p, 0.0) < w.value(current)}
            makers = [m for m in sources if any(p in missing or p.replace("cvk:", "mana:", 1) in missing
                                                for p, _ in m.outputs)]
            kept = {p for m in makers for p, _ in m.inputs if not p.startswith("mana:")}
            ready = [m for m in sources if self.net.enabled(current, m) and
                     not any(p == q and current.get(p, 0.0) - taken.value(current) < n for q, taken in m.inputs for p, n in own)]
            if t.provenance.get("noMana"):  # each creature pays for a mana still asked, those of a colour first
                asked = sorted((p for p, w in t.inputs if p.startswith("cvk:") and current.get(p, 0.0) < w.value(current)),
                               key=lambda p: (-p.count(":"), p))
                ready = next((able for p in asked if (able := [m for m in ready if any(q == p for q, _ in m.outputs)])), [])
            if not ready:
                return None
            m = min(ready, key=lambda m: (m not in makers, bool(m.provenance.get("convoke")),
                                          m.provenance.get("pays") not in (None, "generic"),
                                          any(p.startswith("mana:") for p, _ in m.inputs),
                                          any(p in kept for p, _ in m.inputs),
                                          max((self.flexibility[p] for p, _ in m.inputs), default=0),
                                          len(m.inputs), m.id))
            current = self.net.fire(current, m)
            steps.append(Step(m.id))
            if self.net.enabled(current, t):
                return steps
        return None

    def sources(self, t: Transition) -> list[Transition]:
        """The mana abilities that may pay for `t`: a creature tapped for convoke
        (`convoke_taps`) pays for a convoke spell only."""
        if t.provenance.get("noMana"):
            return [m for m in self.mana if m.provenance.get("convoke")]
        if t.provenance.get("convoke"):
            return self.mana
        return [m for m in self.mana if not m.provenance.get("convoke")]

    def payments(self, marking: Mapping[str, float], t: Transition) -> list[list[Step]]:
        """Every distinct way to make the mana `t` needs, the greedy one (`with_mana`) first: []
        when none does, [[]] when `t` is enabled as is. A payment is a multiset of taps, one per
        class of interchangeable abilities (`mana_classes`) and count, and minimal (no tap can be
        left out). At most `PAYMENTS`."""
        greedy = self.with_mana(marking, t)
        if greedy is None:
            return []
        if not greedy:
            return [[]]
        out = [greedy]
        seen = {self._payment_key(greedy)}
        limit = len(greedy) + PAYMENT_SLACK

        may_pay = {m.id for m in self.sources(t)}

        def tap(current: Mapping[str, float], group: int) -> Transition | None:
            return next((m for m in self.groups[group] if m.id in may_pay and self.net.enabled(current, m)), None)

        def walk(current: dict[str, float], first: int, taps: list[Transition]) -> None:
            if self.tick is not None:
                self.tick()
            for group in range(first, len(self.groups)):
                if len(out) >= PAYMENTS:
                    self.truncated += 1
                    return
                m = tap(current, group)
                if m is None:
                    continue
                after = self.net.fire(current, m)
                chosen = [*taps, m]
                if self.net.enabled(after, t):
                    steps = [Step(x.id) for x in chosen]
                    key = self._payment_key(steps)
                    if key not in seen and self._minimal(marking, t, chosen):
                        seen.add(key)
                        out.append(steps)
                elif len(chosen) < limit:
                    walk(after, group, chosen)

        walk(dict(marking), 0, [])
        return out

    def _read(self, marking: Mapping[str, float]) -> None:
        """What the payments of the moves of `marking` share."""
        self._sources_now = tuple(marking.get(p, 0.0) for p in self._mana_reads)
        if marking != self._shared_at:
            self._shared_at = dict(marking)
            self._asked.clear()
            self._tapped.clear()

    def _cost(self, t: Transition) -> tuple[Any, ...]:
        """What of `t` a mana ability can change: its arcs and guards on the places they write (its
        mana, the permanents they tap). Two moves of one cost are paid in the same ways."""
        known = self._costs.get(t.id)
        if known is None:
            written = self._written
            known = self._costs[t.id] = (
                tuple(sorted(repr((k, p, w)) for k, arcs in (("in", t.inputs), ("read", t.reads)) for p, w in arcs
                             if p in written or not written.isdisjoint(expr_places(w)))),
                tuple(sorted(repr((g.place, g.op, g.rhs)) for g in t.guards
                             if g.place in written or not written.isdisjoint(expr_places(g.rhs)))),
                repr(t.generic), (bool(t.provenance.get("convoke")), bool(t.provenance.get("noMana"))), t.max_fires is not None and t.id)
            read = set() if t.generic is None else expr_places(t.generic[1])
            for p, w in (*t.inputs, *t.reads, *((g.place, g.rhs) for g in t.guards)):
                around = {p, *expr_places(w)}
                if not written.isdisjoint(around):
                    read |= around
            self._read_by[known] = tuple(sorted(read))
        return known

    @cached_property
    def _read_by(self) -> dict[tuple[Any, ...], tuple[str, ...]]:
        """The places each `_cost` reads."""
        return {}

    @cached_property
    def _mana_reads(self) -> tuple[str, ...]:
        """The places the mana abilities of this player read or write."""
        out = set(self._written) | set(self.mana_places)
        for m in self.mana:
            for p, w in (*m.inputs, *m.reads, *m.outputs, *((g.place, g.rhs) for g in m.guards)):
                out |= {p, *expr_places(w)}
            if m.generic is not None:
                out |= expr_places(m.generic[1])
            if m.max_fires is not None:
                out.add(f"fired:{m.id}")
        return tuple(sorted(out))

    @cached_property
    def _written(self) -> set[str]:
        """The places some mana ability of this player writes."""
        return {p for m in self.mana for p in (*(p for p, _ in (*m.inputs, *m.outputs)), *m.resets,
                                               *(p for pair in m.transfers for p in pair))}

    @cached_property
    def _sources(self) -> list[tuple[tuple[str, ...], list[Transition], bool]]:
        """The permanents that make mana: the places each is tapped from, its mana abilities, and
        whether they write something named after it other than its being tapped (a counter it spends).
        Those my other moves use least first: of two that make the same mana, that one is tapped."""
        permanents: dict[tuple[str, ...], list[Transition]] = defaultdict(list)
        for m in self.mana:
            permanents[tuple(sorted(p for p, _ in m.inputs if not p.startswith("mana:"))) or (m.id,)].append(m)
        uses = Counter(p for t in self.choices if t.kind != "mana" for p in self.needs[t.id])
        out = []
        for places, abilities in sorted(permanents.items(), key=lambda item: (sum(uses[p] for p in item[0]), item[0])):
            named = any(str(m.card) in p.split(":")[1:] and p.split(":", 1)[0] not in BATTLEFIELD_ZONES
                        for m in abilities for p, _ in (*m.inputs, *m.outputs))
            out.append((places, sorted(abilities, key=lambda m: m.id), named or len(places) != 1))
        return out

    @cached_property
    def _makes_now(self) -> dict[tuple[Any, ...], tuple[list[Transition], tuple[Any, ...], list[str]]]:
        """What each source makes (`_left`), by what its abilities read."""
        return {}

    @cached_property
    def _source_reads(self) -> list[tuple[str, ...]]:
        """The places the abilities of each source read, the mana an ability costs aside (taken as there)."""
        out = []
        for places, abilities, _ in self._sources:
            read = set()
            for m in abilities:
                for p, w in (*m.inputs, *m.reads, *((g.place, g.rhs) for g in m.guards)):
                    read |= {p, *expr_places(w)}
                for _, w in m.outputs:
                    read |= expr_places(w)
                if m.generic is not None:
                    read |= expr_places(m.generic[1])
                if m.max_fires is not None:
                    read.add(f"fired:{m.id}")
            counted = {q for m in abilities for _, w in (*m.inputs, *m.reads, *m.outputs) for q in expr_places(w)}
            counted |= {q for m in abilities for g in m.guards for q in (g.place, *expr_places(g.rhs))}
            # (its own copies: one is there, or it is not looked at)
            alone = {p for p in places if p not in counted and all((w.constant() or 0.0) == 1 for m in abilities
                                                                   for q, w in (*m.inputs, *m.reads) if q == p)}
            out.append(tuple(sorted(read - alone - set(self.mana_places))))
        return out

    def _left(self, current: Mapping[str, float], convoke: bool, last: frozenset[str]) -> \
            tuple[dict[tuple[Any, ...], tuple[int, list[Transition]]], dict[str, float]]:
        """The sources that can still be tapped, by what they make now, each kind with how many and
        the abilities of the one to tap (one of `last`, that the move itself needs, only when no other
        is left), and how many sources make each colour, the mana an ability costs taken as there."""
        rich: dict[str, float] | None = None
        kinds: dict[tuple[Any, ...], tuple[int, list[Transition]]] = {}
        supply: dict[str, float] = defaultdict(float)
        for needed in (False, True):
            for at, (places, abilities, named) in enumerate(self._sources):
                if (not last.isdisjoint(places)) != needed or any(current.get(p, 0.0) <= 0 for p in places
                                                                  if ":" in p and p not in self.makes):
                    continue
                # (what it makes now, by what its abilities read)
                read = (at, needed, convoke, *[current.get(p, 0.0) for p in self._source_reads[at]])
                made = self._makes_now.get(read)
                if made is None:
                    if rich is None:
                        rich = {**current, **dict.fromkeys(self.mana_places, PLENTY)}
                    ready = [m for m in abilities if (convoke or not m.provenance.get("convoke")) and self.net.enabled(rich, m)]
                    own = set(places)
                    kind = (places if named or needed else (), tuple(
                        (m.kind, m.batch, m.max_fires and m.id,
                         tuple(sorted((p, w.value(current)) for p, w in m.inputs if p not in own)),
                         tuple(sorted((p, w.value(current)) for p, w in m.outputs if p.split(":", 1)[0] not in BATTLEFIELD_ZONES
                                      or p.split(":")[1:] != places[0].split(":")[1:])),
                         tuple(sorted(m.resets)), tuple(sorted(m.transfers))) for m in ready))
                    if len(self._makes_now) >= SETTLE_CACHE:
                        self._makes_now.clear()
                    made = self._makes_now[read] = (ready, kind, [c for m in ready for c in self.makes[m.id]])
                ready, kind, colours = made
                if not ready:
                    continue
                copies = int(current.get(places[0], 1.0))
                for colour in colours:
                    supply[colour] += copies
                known = kinds.get(kind)
                kinds[kind] = (copies + (known[0] if known else 0), known[1] if known else ready)
        return kinds, supply

    def best_payment(self, marking: Mapping[str, float], t: Transition) -> tuple[list[Step] | None, bool]:
        """The payment searched first, and whether `t` may be paid otherwise: (None, False) when no
        mana pays for it. Of every payment, the one that leaves the most of the scarcest colour
        (`_slack`), the greedy one on a tie. Payments that leave the same mana and the same kinds of
        source are one (`_left`), and the moves of one cost are paid once per marking (`_ways`)."""
        if self.net.enabled(marking, t):
            return [], False
        if not self.mana or t.generic is None and not any(p.startswith(("mana:", "cvk:")) for p, _ in t.inputs):
            return None, False
        rich = self._all_paid(marking, t)
        if not self.net.enabled(rich, t):
            return None, False
        if self._sources_now is None:
            self._read(marking)
        card = t.card if t.kind == "cast" else None  # (its card counts in what is asked for)
        demand = self._asked.get(card)
        if demand is None:
            demand = self._asked[card] = self._demand(marking, t)
        cost = self._cost(t)
        key = (cost, self._sources_now, tuple(marking.get(p, 0.0) for p in self._read_by[cost]),
               tuple(sorted(demand.items())))
        if key not in self._ways:
            if len(self._ways) >= SETTLE_CACHE:
                self._ways.clear()
            self._ways[key] = self._best(marking, t, demand)
        return self._ways[key]

    def _best(self, marking: Mapping[str, float], t: Transition,
              demand: Mapping[str, float]) -> tuple[list[Step] | None, bool]:
        greedy = self.with_mana(marking, t)
        if greedy is None:
            return None, False
        convoke = bool(t.provenance.get("convoke"))
        last = frozenset(p for p, _ in (*t.inputs, *t.reads) if not p.startswith("mana:"))
        pool = f"mana:{self.player}"
        # the colour of the mana made counts only where something takes that colour: the move, a filter
        taken = {p for x in (t, *self.mana) for p, _ in (*x.inputs, *x.reads)} | {g.place for x in (t, *self.mana) for g in x.guards}
        spread = [p for p in self._written if p.split(":", 1)[0] not in BATTLEFIELD_ZONES
                  and (p in taken or p == pool or p not in self.mana_places)]
        kinds, supply = self._left(marking, convoke, last)
        # another payment: some source the greedy one leaves, or another ability of one it taps (said
        # too often rather than missed: a disproof must have tried every payment)
        ready = [m for m in self.sources(t) if self.net.enabled(marking, m) or any(
            p.startswith("mana:") for p, _ in m.inputs)]
        others = len({self.mana_group[m.id] for m in ready}) > 1 and (
            sum(copies for copies, _ in kinds.values()) > len(greedy)
            or any(len(abilities) > 1 for _, abilities in kinds.values())
            or not self._minimal(marking, t, [self.net.transitions[s.transition] for s in greedy]))
        if not demand:
            return greedy, others
        value = self._slack(marking, greedy, demand)
        # best first: a source tapped never leaves more of a colour, so what a part of a payment
        # leaves, less the sources it must still tap (`_at_best`), bounds what the whole one does, and the
        # first whole payment taken is the best
        seen: set[Any] = set()
        order = count()
        heap: list[Any] = [((), 0.0, 0, marking, (), kinds)]
        cost = None if convoke else (*(w for p, w in t.inputs if p == pool), *(() if t.generic is None else (t.generic[1],)))
        """What the move takes of the mana made, whatever its colour (a creature tapped for convoke makes none)."""
        pips = [] if convoke else [(p, w) for p, w in t.inputs if p.startswith(f"{pool}:")]
        while heap:
            bound, _, _, current, taps, kinds = heappop(heap)
            if kinds is None:
                return list(taps), others
            for _, abilities in kinds.values():
                for m in abilities:
                    if not self.net.enabled(current, m):
                        continue
                    if self.tick is not None:
                        self.tick()
                    steps = (*taps, Step(m.id))
                    asked = (convoke, last, tuple(sorted(s.transition for s in steps)))
                    known = self._tapped.get(asked)
                    if known is None:
                        after = self.net.fire(current, m)
                        kinds_after, supply = self._left(after, convoke, last)
                        known = self._tapped[asked] = (after, kinds_after, supply, frozenset(
                            (kind, n) for kind, (n, _) in kinds_after.items()))
                    after, kinds_after, supply, sources = known
                    key = (sources, *[after.get(p, 0.0) for p in spread])
                    if self.net.enabled(after, t):
                        left = self._slack(marking, steps, demand)
                        if left > value:
                            heappush(heap, (tuple(-x for x in left), 0.0, next(order), after, steps, None))
                        continue
                    if key in seen:
                        continue
                    seen.add(key)
                    owed = 0.0 if cost is None else sum(w.value(after) for w in cost) - after.get(pool, 0.0)
                    still = {p: n for p, w in pips if (n := w.value(after) - after.get(p, 0.0)) > 0}
                    left = self._at_best(after, owed, kinds_after, {c: supply[c] - n for c, n in demand.items()}, still)
                    if left > value:
                        heappush(heap, (tuple(-x for x in left), -after.get(f"mana:{self.player}", 0.0),
                                        next(order), after, steps, kinds_after))
        return greedy, others

    @cached_property
    def _bounds(self) -> dict[tuple[Any, ...], tuple[float, ...]]:
        """What a payment can leave at best (`_at_best`), by what the sources left make."""
        return {}

    def _at_best(self, current: Mapping[str, float], owed: float, kinds: Mapping[tuple[Any, ...], tuple[int, list[Transition]]],
                 spare: Mapping[str, float], pips: Mapping[str, float]) -> tuple[float, ...]:
        """The most a payment that must still make `owed` mana, `pips` of it of each colour, can leave of each colour
        asked for, the scarcest first, from the `spare` sources of each now: the best of every way to tap enough of
        them, by the colours they make (of those that make the same, the ones that make the most first)."""
        if owed <= 0 and not pips:
            return tuple(sorted(spare.values()))
        colours = tuple(spare)
        found: dict[tuple[int, ...], list[float]] = defaultdict(list)
        most = dict.fromkeys(pips, 1.0)  # (the most of a colour one source makes)
        for copies, abilities in kinds.values():
            made = self._most_made(current, abilities)
            for m in abilities if pips else ():
                for p, w in m.outputs:
                    if p in most:
                        most[p] = max(most[p], w.value(current))
            if made > 0 or pips:
                own = Counter(c for m in abilities for c in self.makes[m.id])  # (counted by ability, as `_slack` does)
                found[tuple(own[c] for c in colours)] += [made] * copies
        owed -= sum(found.pop((0,) * len(colours), ()))  # (those that make none of the colours asked for cost nothing)
        groups = tuple(sorted((own, tuple(sorted(made, reverse=True))) for own, made in found.items()))
        sources = tuple(math.ceil(pips[c] / most[c]) if c in pips else 0 for c in colours)
        key = (owed, tuple(spare.values()), sources, groups)
        known = self._bounds.get(key)
        if known is None:
            if len(self._bounds) >= SETTLE_CACHE:
                self._bounds.clear()
            known = self._bounds[key] = _most_left(owed, tuple(spare.values()), sources, groups)
        return known

    def _demand(self, marking: Mapping[str, float], t: Transition) -> dict[str, float]:
        """The pips the cards in my hand and those known in my library need of each colour, the
        card `t` casts left out."""
        p = self.player
        demand: dict[str, float] = defaultdict(float)
        for card, need in self.pips.items():
            copies = marking.get(f"hand:{p}:{card}", 0.0) + marking.get(f"lib:{p}:{card}", 0.0)
            if t.kind == "cast" and card == t.card:
                copies = max(0.0, copies - 1.0)
            for colour, n in need.items():
                demand[colour] += copies * n
        return demand

    def _slack(self, marking: Mapping[str, float], steps: Sequence[Step],
               demand: Mapping[str, float]) -> tuple[float, ...]:
        """What a payment leaves of each colour asked for, the scarcest first: the untapped sources
        making it less the pips that need it."""
        current: Mapping[str, float] = marking
        for step in steps:
            current = self.net.fire(current, step.transition)
        supply: dict[str, float] = defaultdict(float)
        for m in self.mana:
            if self.makes[m.id] and self.net.enabled(current, m):
                source = m.inputs[0][0] if m.inputs else None
                count = current.get(source, 1.0) if source else 1.0
                for colour in self.makes[m.id]:
                    supply[colour] += count
        return tuple(sorted(supply[c] - n for c, n in demand.items()))

    def _payment_key(self, steps: Sequence[Step]) -> tuple[int, ...]:
        return tuple(sorted(self.mana_group[s.transition] for s in steps))

    def _minimal(self, marking: Mapping[str, float], t: Transition, taps: Sequence[Transition]) -> bool:
        """No tap of `taps` can be left out: without any one of them, `t` is not enabled."""
        for skip in range(len(taps)):
            current: Mapping[str, float] = marking
            for i, m in enumerate(taps):
                if i != skip and self.net.enabled(current, m):
                    current = self.net.fire(current, m)
            if self.net.enabled(current, t):
                return False
        return True

    def _pool(self, marking: Mapping[str, float], choices: Sequence[Transition] | None,
              forced: bool) -> tuple[list[Transition], set[str]]:
        """The moves `moves` looks at (the triggers waiting first, when any can go on the stack),
        and the places holding tokens."""
        pool = self.candidates(marking, forced=forced) if choices is None \
            else list(choices) + (self.forced if forced else [])
        held = {p for p, v in marking.items() if v > 0}
        triggers = self.triggers_first(marking, held) if choices is None else []
        return (triggers or pool), held | {self._taps[p] for p in held if p in self._taps}

    def _open(self, t: Transition, after: str | None) -> bool:
        """Neither banned nor held out (a payment as its move), and after `after` (a choice)."""
        move = t.id.partition(GENERIC_FIRST)[0]
        if move in self.banned or move in self.held_out:
            return False
        return after is None or t.kind not in CHOICES or t.id > after

    def _first_taps(self, marking: Mapping[str, float], t: Transition) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The mana to make before `t`, which takes a permanent tapped that is still untapped: tapped for its mana
        first, it untaps with that mana floating, or leaves with it made (CR 605.3a: a mana ability at any priority).
        [((), marking)] when `t` lacks no such permanent, [] when one it lacks makes no mana."""
        ways: list[tuple[tuple[Step, ...], dict[str, float]]] = [((), dict(marking))]
        for place in sorted(p for p in self.needs.get(t.id, ()) if marking.get(p, 0.0) <= 0):
            ways = [((*steps, Step(m.id)), self.net.fire(current, m)) for steps, current in ways
                    for m in self._tapped_by.get(place, {}).values() if self.net.enabled(current, m)]
        return ways

    def _can(self, marking: Mapping[str, float], t: Transition) -> bool:
        """Whether some mana makes `t` enabled, the taps it needs first included."""
        return any(self.with_mana(current, t) is not None for _, current in self._first_taps(marking, t))

    def payable(self, marking: Mapping[str, float], *, forced: bool = True) -> list[Transition]:
        """The transitions `moves(marking, forced=forced)` makes at least one move of, in its
        order, each once: those some mana makes enabled (`with_mana`), whatever the payments.
        A move's payments are [] exactly when its greedy payment is None (`payments`)."""
        pool, held = self._pool(marking, None, forced)
        found = [t for t in pool if self.needs.get(t.id, frozenset()) <= held and self._open(t, None)
                 and self._can(marking, t)]
        self._sources_now = None
        return [each for t in found for each in (t, *self.larger(marking, t))]

    def lone_pass(self, marking: Mapping[str, float]) -> bool:
        """Whether a pass is the one transition `moves(marking)` makes moves of: False as soon as
        another one (or a move other than a pass) is payable, before any payment is listed."""
        pool, held = self._pool(marking, None, True)
        found = False
        for t in pool:
            if not self.needs.get(t.id, frozenset()) <= held or not self._open(t, None):
                continue
            if not self._can(marking, t):
                continue
            if found or t.kind != "pass":
                return False
            found = True
        return found

    def moves(self, marking: Mapping[str, float], *, choices: Sequence[Transition] | None = None,
              forced: bool = True, after: str | None = None,
              greedy_only: bool = False, larger: bool = True) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Each enabled move: its steps (mana first) and the settled marking after it. A batch
        transition gives one move per number of repeats. `after`: only choices whose id sorts
        after it (a canonical order for several responses in a row). `greedy_only`: each move's
        greedy payment alone (`held_back` says whether there were others). `larger`: the numbers larger than
        those written too (`larger`); off for `choices` that name each number."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        self.held_back = False
        self._sources_now = None
        pool, held = self._pool(marking, choices, forced)
        ids = {t.id for t in choices or ()}
        assigns: list[Transition] = []
        for t in pool:
            if t.provenance.get("genericFirst") and t.id.rpartition(GENERIC_FIRST)[0] in ids:
                continue  # a payment asked for next to its move, which makes it
            if not self.needs.get(t.id, frozenset()) <= held:
                continue
            if self.tick is not None:
                self.tick()
            if t.kind == "assign":
                if self._open(t, after):
                    assigns.append(t)  # all of a combat's assignments are one move (`assignments`)
                continue
            out += self._offered(marking, t, after, greedy_only)
            if larger and t.id in self._orders:
                for each in self.larger(marking, t):
                    out += self._offered(marking, each, after, greedy_only)
        if assigns:
            out += self.assignments(marking, assigns)
        return out

    def _offered(self, marking: Mapping[str, float], t: Transition, after: str | None,
                 greedy_only: bool) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """`moves` of one transition, its other payments included."""
        if any(marking.get(p, 0.0) <= 0 for p in self.needs.get(t.id, ())):
            floated: list[tuple[tuple[Step, ...], dict[str, float]]] = []
            for taps, current in self._first_taps(marking, t) if self._open(t, after) else ():
                self._sources_now = None  # (what its payments read is this position's)
                floated += [((*taps, *steps), child) for steps, child in self._offered(current, t, after, greedy_only)]
                self._sources_now = None
            return floated
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        offered = self._open(t, after)
        reached: set[Any] = set()
        made = self._made(marking, t, greedy_only, reached) if offered else []
        out += made
        if t.generic is None or (t.generic[1].constant() or 0.0) < 1:
            return out
        # a move that can be made may pay its generic with one colour first (`petri_net.paid_first`):
        # another payment, held back like the others
        if greedy_only:
            self.held_back = self.held_back or bool(made)
        elif self.all_payments and (made or not offered and self.with_mana(marking, t) is not None):
            for paid in self.net.transitions.payments(t):
                if self._open(paid, after):
                    out += self._made(marking, paid, greedy_only, reached)
        return out

    def _made(self, marking: Mapping[str, float], t: Transition, greedy_only: bool,
              reached: set[Any]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """`moves` of one transition: one per distinct payment, and per number of repeats of a batch.
        `reached`: the positions the move's payments left so far (two that leave the same one are one)."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        if self.all_payments and greedy_only:
            best, others = self.best_payment(marking, t)
            payments = [] if best is None else [best]
            self.held_back = self.held_back or others
        elif self.all_payments:
            payments = self.payments(marking, t)
        else:
            greedy = self.with_mana(marking, t)
            payments = [] if greedy is None else [greedy]
        for mana in payments:
            current = dict(marking)
            for s in mana:
                current = self.net.fire(current, s.transition)
            current = self.net.fire(current, t)
            child = self.settle(current)
            key = marking_key(child)
            if key not in reached:  # two payments that leave the same position: one move
                reached.add(key)
                out.append(((*mana, Step(t.id)), child))
        if payments == [[]] and t.batch:
            for times in range(2, MAX_BATCH + 1):
                if not self.net.enabled(current, t):
                    break
                current = self.net.fire(current, t)
                out.append(((Step(t.id, times),), self.settle(current)))
        return out

    def assignments(self, marking: Mapping[str, float],
                    assigns: Sequence[Transition]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The division of the attackers' damage among their blockers (CR 510.1c: one turn-based
        action of the damage step, no player gets priority within it) as moves: each move is a set
        of assignments, every attacker kind at once, fired in one canonical order (by transition
        id, a share given twice is the same transition fired twice), so a set is one move, never
        several orders of it with the opponent answering in between. Sets that leave the same
        position are one move. Only while no assignment of the attacker kind was made
        (`split:{p}:{a}`, which every assignment grows): its whole division is that one move."""
        order = sorted((t for t in assigns if not marking.get(str(t.provenance.get("split", "")), 0.0) > 0),
                       key=lambda t: t.id)
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()
        stack: list[tuple[dict[str, float], int, tuple[Step, ...]]] = [(dict(marking), 0, ())]
        while stack:
            current, first, steps = stack.pop()
            for j in range(first, len(order)):
                t = order[j]
                if not self.net.enabled(current, t):
                    continue
                fired = self.net.fire(current, t)
                chosen = (*steps, Step(t.id))
                child = self.settle(fired)
                key = marking_key(child)
                if key not in seen:
                    seen.add(key)
                    out.append((chosen, child))
                stack.append((fired, j, chosen))
        out.sort(key=lambda move: [s.transition for s in move[0]])
        return out


def _swap(place: str, a: str, b: str) -> str:
    parts = place.split(":")
    if a not in parts and b not in parts:
        return place
    return ":".join(b if x == a else a if x == b else x for x in parts)


def _form(t: Transition, a: str = "", b: str = "") -> tuple[Any, ...]:
    """`t` without its id, every place of card `a` renamed to card `b`'s and back."""
    breathe()

    def weight(w: Any) -> str:
        text = repr(w)
        if a == b or a not in text and b not in text:
            return text  # (it names neither card: most weights, some of them of a hundred places)
        moved = [(q, _swap(q, a, b)) for q in sorted(expr_places(w)) if _swap(q, a, b) != q]
        for i, (q, _) in enumerate(moved):
            text = text.replace(repr(q), f"<{i}>")
        for i, (_, r) in enumerate(moved):
            text = text.replace(f"<{i}>", repr(r))
        return text

    arcs = [*(("in", p, weight(w)) for p, w in t.inputs), *(("read", p, weight(w)) for p, w in t.reads),
            *(("out", p, weight(w)) for p, w in t.outputs),
            *(("guard", g.place, g.op, weight(g.rhs), g.family) for g in t.guards),
            *(("reset", p) for p in t.resets), *(("move", x, y) for x, y in t.transfers)]
    swapped = [tuple(_swap(x, a, b) if i == 1 or (arc[0] == "move" and i == 2) else x for i, x in enumerate(arc))
               for arc in arcs]
    generic = (t.generic[0], weight(t.generic[1])) if t.generic is not None else None
    return (t.kind, t.side, t.urgent, t.priority, t.batch, t.max_fires, generic, tuple(sorted(map(repr, swapped))))


def _names(place: str, a: str, b: str) -> bool:
    """Whether `_swap` changes `place`."""
    return (a in place or b in place) and _swap(place, a, b) != place


def _own_image(t: Transition, a: str, b: str) -> bool:
    """Whether renaming card `a` to `b` and back only trades arcs of `t` for one another (the untap step, that untaps
    both): `t` is its own image. Read from the arcs that name either: such a step has thousands that name neither."""
    if any(_names(p, a, b) for arcs in (t.inputs, t.reads, t.outputs) for p, _ in arcs) or \
            any(_names(q, a, b) for arcs in (t.inputs, t.reads, t.outputs) for _, w in arcs for q in expr_places(w)) or \
            any(_names(q, a, b) for g in t.guards for q in (g.place, *expr_places(g.rhs))) or \
            t.generic is not None and any(_names(q, a, b) for q in expr_places(t.generic[1])):
        return False  # (not known: its whole form tells)
    resets = [p for p in t.resets if _names(p, a, b)]
    moves = [m for m in t.transfers if _names(m[0], a, b) or _names(m[1], a, b)]
    return sorted(resets) == sorted(_swap(p, a, b) for p in resets) and \
        sorted(moves) == sorted((_swap(x, a, b), _swap(y, a, b)) for x, y in moves)


def _shape(t: Transition) -> tuple[Any, ...]:
    """What `_form` keeps of `t` whatever cards are renamed, cheap to read: equal forms, equal shapes."""
    return (t.kind, t.side, t.urgent, t.priority, t.batch, t.max_fires, t.generic is None, len(t.inputs),
            len(t.reads), len(t.outputs), len(t.guards), len(t.resets), len(t.transfers))


def mana_classes(net: PetriNet, mana: Sequence[Transition]) -> tuple[dict[str, int], list[list[Transition]]]:
    """Mana abilities that are interchangeable, read from the net. Two sources (cards whose
    permanents a mana ability taps) are interchangeable when swapping their names in every place
    leaves the net as it is: each transition that touches one maps to a transition the net has.
    So their abilities make the same colours for the same costs, and what else touches them
    touches both alike (the untap step, a land drop). A transition for one of them only (an untap
    effect, a sacrifice, a cost that taps an untapped permanent, another ability) keeps it a class
    of its own. Returns each ability's class index and each class's abilities (by id)."""
    abilities: dict[str, list[Transition]] = defaultdict(list)
    for m in mana:
        abilities[str(m.card or m.id)].append(m)
    touching: dict[str, set[str]] = defaultdict(set)
    for t in net.transitions.values():
        breathe()
        places = {p for p, _ in [*t.inputs, *t.reads, *t.outputs]} | {g.place for g in t.guards} | set(t.resets) \
            | {p for pair in t.transfers for p in pair}
        for _, w in [*t.inputs, *t.reads, *t.outputs]:
            places |= expr_places(w)
        for p in places:
            for part in p.split(":"):
                if part in abilities:
                    touching[part].add(t.id)
    # two transitions of one form have one shape: only the forms of the shapes asked for are written
    shapes: dict[tuple[Any, ...], list[Transition]] = defaultdict(list)
    for t in net.transitions.values():
        shapes[_shape(t)].append(t)
    known: dict[tuple[Any, ...], set[tuple[Any, ...]]] = {}

    def has_image(t: Transition, a: str, b: str) -> bool:
        if _own_image(t, a, b):
            return True
        shape = _shape(t)
        if shape not in known:
            known[shape] = {_form(x) for x in shapes[shape]}
        return _form(t, a, b) in known[shape]

    def same(a: str, b: str) -> bool:
        return all(has_image(net.transitions[i], a, b) for i in touching[a] | touching[b])

    group: dict[str, int] = {}
    groups: list[list[Transition]] = []
    representatives: list[str] = []
    for card in sorted(abilities, key=lambda c: min(m.id for m in abilities[c])):
        twin = next((r for r in representatives if same(r, card)), None)
        if twin is None:
            representatives.append(card)
            for m in sorted(abilities[card], key=lambda m: m.id):
                group[m.id] = len(groups)
                groups.append([m])
            continue
        for m in sorted(abilities[card], key=lambda m: m.id):
            # the twin's ability that this one maps to under the swap
            image = _form(m, card, twin)
            match = next((x for x in abilities[twin] if _form(x) == image), None)
            if match is None:  # no ability of the twin is its image: a class of its own
                group[m.id] = len(groups)
                groups.append([m])
                continue
            group[m.id] = group[match.id]
            groups[group[m.id]].append(m)
    return group, groups


def unlockers(net: PetriNet, player: str) -> set[str]:
    """`player`'s choices that open something by taking one of their own permanents away, or
    that end a prohibition. The relaxation never takes a token away, so its plan never needs
    them: a move that takes away my permanent that a `<=` guard reads (a source whose leaving
    returns what it exiled "until it leaves", a source-gone branch, a suppressor whose presence
    closes a move), or the source of a card it holds in exile (`held:`), or a move that resets a
    `prohibit:` place."""
    mine: set[str] = set()

    def own(place: str) -> None:
        parts = place.split(":", 2)
        if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES and parts[1] == player:
            mine.add(place)

    for t in net.transitions.values():
        if not t.outputs and not t.transfers:
            continue  # bookkeeping (marked damage cleared as a creature leaves) opens nothing
        for g in t.guards:
            # an absence test (`place <= 0`, or at most what the other zones lack): not a cap
            if g.op != "<=" or not isinstance(g.rhs, Lin) or g.rhs.const > 0:
                continue
            own(g.place)
            for _, place, _ in g.rhs.terms:
                own(place)
    for place in net.places:
        if place.startswith(f"held:{player}:"):
            card = place.split(":", 3)[2]
            for zone in BATTLEFIELD_ZONES:
                own(f"{zone}:{player}:{card}")

    def takes_away(t: Transition) -> bool:
        # a permanent it takes that stays on the battlefield in no zone (not an attack, a tap)
        kept = {place.split(":", 1)[1] for place, _ in t.outputs if place.split(":", 1)[0] in BATTLEFIELD_ZONES}
        return any(place in mine and place.split(":", 1)[1] not in kept for place, _ in t.inputs)

    return {t.id for t in net.transitions.values()
            if t.kind in CHOICES and t.side == player and not t.urgent
            and (takes_away(t) or any(q.startswith("prohibit:") for q in t.resets))}
