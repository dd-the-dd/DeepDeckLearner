"""The move generator: one player's moves in the net, each with the mana that pays for it.

Owns `Mover` (the enabled moves of one side at a marking: mana made in the same move, one move
per distinct payment, batches, combat damage assignments, the triggers that go on the stack
first), the classes of interchangeable mana abilities it pays with (`mana_classes`), and
`unlockers` (a player's moves the relaxation never needs but the search keeps).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .landmarks import arcs_of, expr_places
from .petri import (
    BATTLEFIELD_ZONES,
    COLORS,
    ORDER,
    Lin,
    PetriNet,
    Transition,
    expr_reads,
    instant_window,
)
from .petri_zones import holds_priority
from .relaxed import CHOICES
from .search import MAX_BATCH, PLENTY, Step, marking_key

GENERIC_FIRST = "@gen:"
"""The id tag of a move paying its generic with one colour first (`generic_splits`): its base
move's id, then the tag and the colour."""

SETTLE_CACHE = 50000
"""Settled markings kept per move generator (a full cache is cleared)."""
PAYMENTS = 16
"""Distinct payments tried per move (the greedy one first)."""
PAYMENT_SLACK = 2
"""Taps a payment may have beyond the greedy one's (a filter, a source making more than one)."""
FLOAT_TAPS = 2
"""Taps a floating payment may add to a minimal one (`Mover.floats`)."""
FLOAT_BASES = 2
"""Minimal payments a floating payment is grown from (the greedy one first)."""

WAITING = ("trig:", "pending:", "kept:", "owed:", "drawReq:", "discardReq:", "equipReq:", "delveReq:", "prolif:")
"""The places of what waits to be put on the stack or done: a move that leaves more of them would
have them resolve before a trigger already waiting (CR 405.5), an order the net does not keep."""


TAP_TREES = 4
"""Markings whose tap tree (`_Taps`) is kept per move generator, the last one read first."""
TAP_NODES = 2000
"""Nodes one tap tree keeps (past it, a node is computed each time it is asked for)."""


class _Taps:
    """The marking some taps of mine lead to, with the mana abilities ready there: a node of the tap
    tree of one marking (`Mover._taps_at`). Which taps follow which depends on the marking alone, so
    every move paid from that marking reads the same tree instead of tapping again for itself."""

    def __init__(self, marking: dict[str, float]) -> None:
        self.marking = marking
        """Never changed once made (nor given to a caller that may change it)."""
        self.after: dict[str, _Taps] = {}
        """The node each mana ability leads to, by its id."""
        self.ready: list[Transition] | None = None
        """The mana abilities enabled here, in the order of `Mover.mana` (None: not asked yet)."""
        self.ready_ids: frozenset[str] = frozenset()


class _TapTree:
    """A marking's tap tree (its root is the marking), and the payments already found from it."""

    def __init__(self, marking: dict[str, float], rich: dict[str, float]) -> None:
        self.root = _Taps(marking)
        self.rich = rich
        """The marking with plenty of every mana (`Mover.with_mana`)."""
        self.size = 1
        self.greedy: dict[int, list[Transition] | None] = {}
        """The greedy payment by payment class (`Mover._payment_class`); None: no mana enables it."""
        self.minimal: dict[int, tuple[list[list[Transition]], int]] = {}
        """The minimal payments by payment class, and how often `PAYMENTS` cut them."""


def _held_resolution(t: Transition) -> bool:
    """The resolution of an activation I left waiting on the stack (`held_activations`): mine
    to choose, which one next, since nothing ends the step while it waits."""
    return t.kind == "resolve" and bool(t.provenance.get("pending"))


class Mover:
    """The moves of one player in the net: its choices (`relevant`, `likely_only`, `banned` and
    `held_out` filter them) and, for the side that runs the search, the transitions that are
    nobody's choice (passes, draws)."""

    def __init__(self, net: PetriNet, player: str, *, relevant: set[str] | None, own_turn_moves: bool,
                 likely_only: bool = False) -> None:
        self.net = net
        self.player = player
        self.choices = [t for t in net.transitions.values()
                        if not t.urgent and t.side == player and (
                            (t.kind in CHOICES and t.kind != "mana"
                             and (relevant is None or t.id in relevant or t.kind == "block")
                             and not (likely_only and t.provenance.get("unlikely")))
                            or _held_resolution(t))]
        """`likely_only` leaves out the moves the net keeps only to follow the Engine (an Aura's
        bonus on the other side's creature): a search for a line does without them."""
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
        self.instants = [t for t in self.choices if t.kind in {"cast", "activate"}
                         and any(p == instant_window(player) for p, _ in t.reads)] \
            if own_turn_moves and holds_priority() else []
        """The moves I may make while a trigger of mine waits on the stack ([]: none, the switch off)."""
        self._answering: dict[str, list[Transition]] = {}
        self.hold_answers = {place: [t for t in self.instants if t.id in ids] for place, ids in net.hold_answers.items()}
        """The moves that can change what an activation held on the stack does (`holds_that_matter`),
        by the place it waits on."""
        self.flexibility = Counter(p for m in self.mana for p, _ in m.inputs if not p.startswith("mana:"))
        """How many mana abilities each permanent has (a land making one colour, or one of several)."""
        self.mana_places = [p for p in net.places if p == f"mana:{player}"
                            or p.startswith(f"mana:{player}:") and len(p.split(":")) == 3]
        self.mana_group, self.groups = mana_classes(net, self.mana)
        """Each mana ability's class of interchangeable abilities (`mana_classes`), and each class's
        abilities in order: a payment taps one ability per class and count, not per source."""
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
        self.tap_first: dict[str, list[Transition]] = {}
        """A land play that returns a tapped land of mine to my hand (a bounce land's `@tapped`
        variant): the mana abilities that tap that land, one of which goes first as the move's
        payment, its mana left in the pool (`tapped_first`). Its tapped land is no need of the move."""
        for t in self.choices:
            if t.kind != "land":
                continue
            for place, _ in t.inputs:
                if place.startswith(f"tapped:{player}:"):
                    ready = f"bf:{player}:{place.split(':', 2)[2]}"
                    taps = [m for m in self.mana if any(p == ready for p, _ in m.inputs)]
                    if taps:
                        self.tap_first[t.id] = taps
                        self.needs[t.id] = self.needs[t.id] - {place}
        # each move under one place it needs (the one fewest moves need): a marking only looks at
        # the moves whose anchor holds tokens, in the pool's order (choices, then forced moves)
        pool = [*self.choices, *self.forced]
        sharing = Counter(p for t in pool for p in self.needs[t.id])
        self._anchors: dict[str, list[tuple[int, Transition]]] = defaultdict(list)
        self._free: list[tuple[int, Transition]] = []
        """Moves that need no token (other than mana): looked at in every marking."""
        for order, t in enumerate(pool):
            needs = self.needs[t.id]
            if needs:
                self._anchors[min(needs, key=lambda p: (sharing[p], p))].append((order, t))
            else:
                self._free.append((order, t))
        self._first_forced = len(self.choices)
        self._tapped: set[str] = {*self.mana_places}
        """Every place that tapping for mana may change (`_payment_class`)."""
        for m in self.mana:
            self._tapped |= {p for p, _ in [*m.inputs, *m.outputs]} | set(m.resets) \
                | {p for pair in m.transfers for p in pair}
            if m.generic is not None:
                self._tapped |= {f"mana:{m.generic[0]}", *(f"mana:{m.generic[0]}:{c}" for c in COLORS)}
            if m.max_fires is not None:
                self._tapped.add(f"fired:{m.id}")
        self._payment_classes: dict[Any, int] = {}
        self._payment_class_of: dict[str, int] = {}
        self._trees: list[_TapTree] = []
        """The last markings' tap trees (`_taps_at`), the last one read first."""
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
                found += self._anchors.get(place, ())
        found.sort(key=lambda item: item[0])
        return [t for order, t in found if forced or order < self._first_forced]

    def triggers_first(self, marking: Mapping[str, float], held: set[str]) -> list[Transition]:
        """The player's triggers waiting to go on the stack that can (CR 603.3), in id order;
        [] when none waits, or none of those waiting can (no legal target, say)."""
        if not self.pending:
            return []
        out = {t.id: t for place in held if place in self.pending for t in self.pending[place]
               if t.id not in self.banned and t.id not in self.held_out and self.with_mana(marking, t) is not None}
        return [out[k] for k in sorted(out)]

    def answers(self, marking: Mapping[str, float], held: set[str]) -> list[Transition]:
        """My instant-speed moves worth making in response to my own waiting trigger (CR 117.3b: I
        get priority before it resolves), `DEEPDECK_HOLD_PRIORITY`: those that may change what it
        reads as it resolves (`_changes`). Only while every trigger of mine that waits reads it all
        then (`net.open_triggers`): one with a target has chosen it already. Not a move that leaves
        something else waiting (`WAITING`), which would resolve before the trigger."""
        waiting = sorted(p for p in held if p in self.pending)
        if not self.instants or not waiting or any(p not in self.net.open_triggers for p in waiting):
            return []
        found = {t.id: t for place in waiting for t in self._changes(place)}
        out: list[Transition] = []
        for _, t in sorted(found.items()):
            if t.id in self.banned or t.id in self.held_out:
                continue
            mana = self.with_mana(marking, t)
            if mana is None:
                continue
            after = dict(marking)
            for s in mana:
                after = self.net.fire(after, s.transition)
            after = self.net.resolve_held(self.net.fire(after, t))
            if not any(v > marking.get(p, 0.0) for p, v in after.items() if p.startswith(WAITING)):
                out.append(t)
        return out

    def _changes(self, place: str) -> list[Transition]:
        """The instant-speed moves that may enable a resolution of the trigger waiting on `place`, or
        change its amounts: they grow a place it needs or counts, or take from one it counts or needs
        empty, themselves or through the urgent moves that follow (a death)."""
        done = self._answering.get(place)
        if done is not None:
            return done
        grow: set[str] = set()
        drop: set[str] = set()

        def counts(e: Any) -> None:
            grow.update(expr_places(e))
            drop.update(expr_places(e))

        def wants(t: Transition) -> None:
            needed = [p for p, _ in [*t.inputs, *t.reads]]
            for p, w in [*t.inputs, *t.reads]:
                if not any(q.startswith(f"{p}:") for q in needed):  # a card's zone: its own place says it
                    grow.add(p)
                counts(w)
            for g in t.guards:
                if g.family == ORDER:
                    continue  # (it only puts moves in order)
                (grow if g.op == ">=" else drop).add(g.place)
                counts(g.rhs)

        def forget() -> None:
            for places in (grow, drop):
                places.difference_update([p for p in places if p == place or p.startswith(
                    ("mana:", "phase:", "window:", "Alive:", "Lost:"))])

        def serves(t: Transition) -> bool:
            taken, grown = arcs_of(t)
            return bool(grown & grow or taken & drop)

        for t in self.pending[place]:
            wants(t)
            for _, w in t.outputs:
                counts(w)
        forget()
        urgent = [t for t in self.net.transitions.values() if t.urgent]
        while True:
            useful = [t for t in urgent if serves(t)]
            if not useful:
                break
            urgent = [t for t in urgent if not serves(t)]
            for t in useful:
                wants(t)
            forget()
        out = [t for t in self.instants if serves(t) or any(
            serves(r) for p, _ in t.outputs for r in self.net.resolvers.get(p, ()))]
        self._answering[place] = out
        return out

    # -- payments: one tap tree per marking, one payment per class of moves

    def _taps_at(self, marking: Mapping[str, float]) -> _TapTree:
        """The tap tree of `marking` (compared by value: a caller may change its dict)."""
        for i, tree in enumerate(self._trees):
            if tree.root.marking == marking:
                if i:
                    del self._trees[i]
                    self._trees.insert(0, tree)
                return tree
        rich = dict(marking)
        for place in self.mana_places:
            rich[place] = PLENTY
        tree = _TapTree(dict(marking), rich)
        self._trees.insert(0, tree)
        del self._trees[TAP_TREES:]
        return tree

    def _ready(self, node: _Taps) -> list[Transition]:
        """The mana abilities enabled at `node`."""
        if node.ready is None:
            node.ready = [m for m in self.mana if self.net.enabled(node.marking, m)]
            node.ready_ids = frozenset(m.id for m in node.ready)
        return node.ready

    def _tap(self, tree: _TapTree, node: _Taps, m: Transition) -> _Taps:
        """The node `m`, ready at `node`, leads to."""
        done = node.after.get(m.id)
        if done is None:
            done = _Taps(self.net.fire(node.marking, m))
            if tree.size < TAP_NODES:
                tree.size += 1
                node.after[m.id] = done
        return done

    def _payment_class(self, t: Transition) -> int:
        """The class of the moves paid alike from every marking: those with the same needs on the
        places that tapping for mana may change (`_tapped`: the mana, the sources themselves and
        what else an ability spends), and the same abilities to pay with (convoke). Between two
        nodes of one tap tree nothing else changes, so once `t` is enabled with plenty of mana its
        other needs hold at every node: whether taps enable it, and so its payments, depend on
        its class alone. The needs are the arcs and guards themselves (their weights compared as
        expressions), all of the inputs when a place is taken twice (`_input_takes` reads them
        together)."""
        known = self._payment_class_of.get(t.id)
        if known is not None:
            return known
        tapped = self._tapped

        def touches(place: str, weight: Any) -> bool:
            return place in tapped or not tapped.isdisjoint(expr_reads(weight))

        places = [p for p, _ in t.inputs]
        twice = len(set(places)) < len(places)
        key = (tuple((p, w) for p, w in t.inputs if twice or touches(p, w)),
               tuple((p, w) for p, w in t.reads if touches(p, w)),
               tuple((g.place, g.op, g.rhs) for g in t.guards if touches(g.place, g.rhs)),
               t.generic, bool(t.provenance.get("convoke")))
        found = self._payment_class_of[t.id] = self._payment_classes.setdefault(key, len(self._payment_classes))
        return found

    def _paid(self, marking: Mapping[str, float], mana: Sequence[Step]) -> dict[str, float]:
        """The marking once `mana` (taps) is made, read from the tap tree (a copy)."""
        return dict(self._node(self._taps_at(marking), mana).marking)

    def _node(self, tree: _TapTree, mana: Sequence[Step]) -> _Taps:
        """The node the taps `mana` lead to, from the root."""
        node = tree.root
        for s in mana:
            node = self._tap(tree, node, self.net.transitions[s.transition])
        return node

    def with_mana(self, marking: Mapping[str, float], t: Transition) -> list[Step] | None:
        """`t` with the mana it needs made first: [] when enabled as is, None when no mana makes
        it enabled. Mana abilities that make a colour `t` takes go first, then the others. Found
        once per marking for all the moves of `t`'s payment class (`_payment_class`)."""
        if self.net.enabled(marking, t):
            return []
        if not self.mana or t.generic is None and not any(p.startswith("mana:") for p, _ in t.inputs):
            return None  # any move with a mana cost: a spell, an ability, an attack paying a tax
        tree = self._taps_at(marking)
        if not self.net.enabled(tree.rich, t):
            return None
        kind = self._payment_class(t)
        if kind not in tree.greedy:
            tree.greedy[kind] = self._greedy(tree, t)
        taps = tree.greedy[kind]
        return None if taps is None else [Step(m.id) for m in taps]

    def _greedy(self, tree: _TapTree, t: Transition) -> list[Transition] | None:
        """`with_mana`'s taps for `t`, enabled with plenty of mana but not as is."""
        node = tree.root
        taps: list[Transition] = []
        colours = [(p, w) for p, w in t.inputs if p.startswith(f"mana:{self.player}:")]
        convoke = bool(t.provenance.get("convoke"))
        sources = self.sources(t)
        while len(taps) < 40:
            # first the abilities making a colour `t` still lacks (not the mana count every
            # ability adds to; a creature tapped for convoke pays a colour too), those paid by no
            # mana before the filters; the other abilities of a permanent that could make it last
            # (a land making {C}, or any colour for {1}, is kept for the colour); a creature
            # tapped for convoke after the mana abilities, for {1} unless it pays a colour still
            # lacking; the sources with the fewest choices first; then by id
            current = node.marking
            missing = {p for p, w in colours if current.get(p, 0.0) < w.value(current)}
            makers = {m.id for m in sources if any(p in missing or p.replace("cvk:", "mana:", 1) in missing
                                                   for p, _ in m.outputs)}
            kept = {p for m in sources if m.id in makers for p, _ in m.inputs if not p.startswith("mana:")}
            ready = [m for m in self._ready(node) if convoke or not m.provenance.get("convoke")]
            if not ready:
                return None
            m = min(ready, key=lambda m: (m.id not in makers, bool(m.provenance.get("convoke")),
                                          m.provenance.get("pays") not in (None, "generic"),
                                          any(p.startswith("mana:") for p, _ in m.inputs),
                                          any(p in kept for p, _ in m.inputs),
                                          max((self.flexibility[p] for p, _ in m.inputs), default=0),
                                          len(m.inputs), m.id))
            node = self._tap(tree, node, m)
            taps.append(m)
            if self.net.enabled(node.marking, t):
                return taps
        return None

    def sources(self, t: Transition) -> list[Transition]:
        """The mana abilities that may pay for `t`: a creature tapped for convoke
        (`convoke_taps`) pays for a convoke spell only."""
        if t.provenance.get("convoke"):
            return self.mana
        return [m for m in self.mana if not m.provenance.get("convoke")]

    def payments(self, marking: Mapping[str, float], t: Transition) -> list[list[Step]]:
        """Every distinct way to make the mana `t` needs, the greedy one (`with_mana`) first: []
        when none does, [[]] when `t` is enabled as is. A payment is a multiset of taps, one per
        class of interchangeable abilities (`mana_classes`) and count, and minimal (no tap can be
        left out), then the few that tap more so that mana my hand or known library needs floats
        (`floats`). At most `PAYMENTS`."""
        greedy = self.with_mana(marking, t)
        if greedy is None:
            return []
        if not greedy:
            return [[]]
        tree = self._taps_at(marking)
        kind = self._payment_class(t)
        found = tree.minimal.get(kind)
        if found is None:
            found = tree.minimal[kind] = self._minimal_payments(tree, t, [self.net.transitions[s.transition] for s in greedy])
        self.truncated += found[1]
        out = [[Step(m.id) for m in taps] for taps in found[0]]
        seen = {self._payment_key(steps) for steps in out}
        for steps in self.floats(marking, t, out[:FLOAT_BASES], list(out)):
            key = self._payment_key(steps)
            if key in seen:
                continue
            if len(out) >= PAYMENTS:
                self.truncated += 1
                break
            seen.add(key)
            out.append(steps)
        return out

    def _minimal_payments(self, tree: _TapTree, t: Transition,
                          greedy: list[Transition]) -> tuple[list[list[Transition]], int]:
        """The minimal payments of `t` (`payments`), the greedy one first, and how often
        `PAYMENTS` cut the walk: the same for every move of its payment class."""
        out = [greedy]
        seen = {self._class_key(greedy)}
        limit = len(greedy) + PAYMENT_SLACK
        convoke = bool(t.provenance.get("convoke"))
        cut = 0

        def tap(node: _Taps, group: int) -> Transition | None:
            self._ready(node)
            ready = node.ready_ids
            return next((m for m in self.groups[group]
                         if m.id in ready and (convoke or not m.provenance.get("convoke"))), None)

        def walk(node: _Taps, first: int, taps: list[Transition]) -> None:
            nonlocal cut
            for group in range(first, len(self.groups)):
                if len(out) >= PAYMENTS:
                    cut += 1
                    return
                m = tap(node, group)
                if m is None:
                    continue
                after = self._tap(tree, node, m)
                chosen = [*taps, m]
                if self.net.enabled(after.marking, t):
                    key = self._class_key(chosen)
                    if key not in seen and self._minimal(tree, t, chosen):
                        seen.add(key)
                        out.append(chosen)
                elif len(chosen) < limit:
                    walk(after, group, chosen)

        walk(tree.root, 0, [])
        return out, cut

    def demand(self, marking: Mapping[str, float], t: Transition) -> dict[str, float]:
        """The coloured pips (per colour place) the cards in my hand and those known on top of my
        library need, one copy of the card `t` casts left out."""
        p = self.player
        copies: dict[str, float] = defaultdict(float)
        for place, value in marking.items():
            if value > 0 and place.startswith((f"hand:{p}:", f"top:{p}:")):
                copies[place.split(":", 3)[3] if place.startswith("top:") else place.split(":", 2)[2]] += value
        if t.kind == "cast" and t.card in copies:
            copies[str(t.card)] -= 1.0
        need: dict[str, float] = defaultdict(float)
        for card, n in copies.items():
            for colour, pips in self.pips.get(card, {}).items():
                need[colour] += n * pips
        return {c: n for c, n in need.items() if n > 0}

    def floats(self, marking: Mapping[str, float], t: Transition, bases: Sequence[Sequence[Step]],
               minimal: Sequence[Sequence[Step]] = ()) -> list[list[Step]]:
        """Payments that tap more than `t` needs so that mana a later card needs stays in the pool
        once `t` is paid (CR 106.4: it stays until the step ends): a land making two colours at
        once whose second colour the generic part would spend, a colour a card known on top of my
        library will need once drawn. Each is a minimal payment of `bases` and up to `FLOAT_TAPS`
        more taps, one at a time, each leaving more of the pips my hand and known library need
        (`demand`) in the pool than without it. Kept only when tapping before `t` beats paying `t`
        with its base, or another of the `minimal` payments its taps hold, and tapping the rest
        after it (`_beats_deferring`): else the float is a line the search already has. Not
        minimal: `payments` keeps these few only."""
        need = self.demand(marking, t)
        if not need:
            return []

        def pooled(after: Mapping[str, float]) -> float:
            return sum(min(after.get(c, 0.0), n) for c, n in need.items())

        def kept(current: Mapping[str, float]) -> float:
            return pooled(self.net.fire(current, t))

        convoke = bool(t.provenance.get("convoke"))
        tree = self._taps_at(marking)
        out: list[list[Step]] = []
        for base in bases:
            node = self._node(tree, base)
            best = kept(node.marking)
            extra: list[Step] = []
            while len(extra) < FLOAT_TAPS:
                pick: tuple[float, Transition, _Taps] | None = None
                self._ready(node)
                for group in self.groups:
                    m = next((x for x in group if x.id in node.ready_ids
                              and (convoke or not x.provenance.get("convoke"))), None)
                    if m is None:
                        continue
                    trial = self._tap(tree, node, m)
                    if not self.net.enabled(trial.marking, t):
                        continue
                    score = kept(trial.marking)
                    if score > best and (pick is None or score > pick[0]):
                        pick = (score, m, trial)
                if pick is None:
                    break
                best, node = pick[0], pick[2]
                extra.append(Step(pick[1].id))
            if extra and self._beats_deferring(marking, [*base, *extra], best, [base, *minimal], t, pooled):
                out.append([*base, *extra])
        return out

    def _beats_deferring(self, marking: Mapping[str, float], steps: Sequence[Step], floated: float,
                         minimal: Sequence[Sequence[Step]], t: Transition,
                         pooled: Callable[[Mapping[str, float]], float]) -> bool:
        """Whether the floating payment `steps` (`floated` of the needed pips left once `t` is
        paid) keeps more than every deferred line: a minimal payment of `minimal` made of some of
        its taps, then `t`, then its other taps. A line one of whose taps cannot fire after `t`
        (`t` taps or removes that source) is no such line."""
        have = Counter(self.mana_group[s.transition] for s in steps)
        for payment in minimal:
            used = Counter(self.mana_group[s.transition] for s in payment)
            if used - have:
                continue
            rest: list[Step] = []
            for s in steps:
                group = self.mana_group[s.transition]
                if used[group] > 0:
                    used[group] -= 1
                else:
                    rest.append(s)
            current: Mapping[str, float] | None = marking
            for m in [*(self.net.transitions[s.transition] for s in payment), t,
                      *(self.net.transitions[s.transition] for s in rest)]:
                if current is None or not self.net.enabled(current, m):
                    current = None
                    break
                current = self.net.fire(current, m)
            if current is not None and pooled(current) >= floated:
                return False
        return True

    def tapped_first(self, marking: Mapping[str, float], t: Transition) -> list[list[Step]]:
        """A land play that returns a tapped land of mine (`tap_first`), that land untapped: one
        payment per class of its mana abilities that taps it first (its mana stays in the pool);
        [] when none makes the play enabled."""
        out: list[list[Step]] = []
        groups: set[int] = set()
        for m in self.tap_first[t.id]:
            if self.mana_group[m.id] in groups or not self.net.enabled(marking, m):
                continue
            if self.net.enabled(self.net.fire(marking, m), t):
                groups.add(self.mana_group[m.id])
                out.append([Step(m.id)])
        return out

    def scarce_first(self, marking: Mapping[str, float], payments: list[list[Step]], t: Transition) -> list[Step]:
        """The payment searched first: the one that leaves the most of the scarcest colour, as
        untapped sources making it less the pips the cards in my hand and those known in my
        library need of it, the card `t` casts left out (the greedy one, first, on a tie)."""
        p = self.player
        demand: dict[str, float] = defaultdict(float)
        for card, need in self.pips.items():
            copies = marking.get(f"hand:{p}:{card}", 0.0) + marking.get(f"lib:{p}:{card}", 0.0)
            if t.kind == "cast" and card == t.card:
                copies = max(0.0, copies - 1.0)
            for colour, n in need.items():
                demand[colour] += copies * n
        if not demand:
            return payments[0]

        tree = self._taps_at(marking)

        def slack(steps: list[Step]) -> tuple[float, ...]:
            node = self._node(tree, steps)
            current = node.marking
            supply: dict[str, float] = defaultdict(float)
            for m in self._ready(node):
                if self.makes[m.id]:
                    source = m.inputs[0][0] if m.inputs else None
                    count = current.get(source, 1.0) if source else 1.0
                    for colour in self.makes[m.id]:
                        supply[colour] += count
            return tuple(sorted(supply[c] - n for c, n in demand.items()))

        return max(payments, key=slack)  # max keeps the first of equal ones

    def _payment_key(self, steps: Sequence[Step]) -> tuple[int, ...]:
        return tuple(sorted(self.mana_group[s.transition] for s in steps))

    def _class_key(self, taps: Sequence[Transition]) -> tuple[int, ...]:
        return tuple(sorted(self.mana_group[m.id] for m in taps))

    def _minimal(self, tree: _TapTree, t: Transition, taps: Sequence[Transition]) -> bool:
        """No tap of `taps` can be left out: without any one of them, `t` is not enabled."""
        for skip in range(len(taps)):
            node = tree.root
            for i, m in enumerate(taps):
                if i != skip:
                    self._ready(node)
                    if m.id in node.ready_ids:
                        node = self._tap(tree, node, m)
            if self.net.enabled(node.marking, t):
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
        if triggers:
            return [*triggers, *self.answers(marking, held)], held
        if choices is None and self.hold_answers:
            pool = [t for t in pool if not t.provenance.get("paid") or self._worth_holding(marking, t)]
        return pool, held

    def _worth_holding(self, marking: Mapping[str, float], t: Transition) -> bool:
        """Whether, once `t` waits on the stack (`~hold`), I can make a move that changes what it does."""
        mana = self.with_mana(marking, t)
        if mana is None:
            return False
        after = dict(marking)
        for s in mana:
            after = self.net.fire(after, s.transition)
        after = self.settle(self.net.fire(after, t))
        return any(r.id not in self.banned and r.id not in self.held_out and self.with_mana(after, r) is not None
                   for r in self.hold_answers.get(str(t.provenance["pending"]), ()))

    def _open(self, t: Transition, after: str | None) -> bool:
        """Neither banned nor held out, and after `after` (a choice)."""
        if t.id in self.banned or t.id in self.held_out:
            return False
        return after is None or t.kind not in CHOICES or t.id > after

    def payable(self, marking: Mapping[str, float], *, forced: bool = True) -> list[Transition]:
        """The transitions `moves(marking, forced=forced)` makes at least one move of, in its
        order, each once: those some mana makes enabled (`_has_payment`), whatever the payments."""
        pool, held = self._pool(marking, None, forced)
        return [t for t in pool if self.needs.get(t.id, frozenset()) <= held and self._open(t, None)
                and self._has_payment(marking, t)]

    def _has_payment(self, marking: Mapping[str, float], t: Transition) -> bool:
        """Whether `moves` makes at least one move of `t`: a land play that returns a tapped land
        of mine has one when that land tapped first enables it (`tapped_first`); any other move
        when its greedy payment is not None (a move's payments are [] exactly then, `payments`)."""
        if t.id in self.tap_first and not self.net.enabled(marking, t):
            return bool(self.tapped_first(marking, t))
        return self.with_mana(marking, t) is not None

    def lone_pass(self, marking: Mapping[str, float]) -> bool:
        """Whether a pass is the one transition `moves(marking)` makes moves of: False as soon as
        another one (or a move other than a pass) is payable, before any payment is listed."""
        pool, held = self._pool(marking, None, True)
        found = False
        for t in pool:
            if not self.needs.get(t.id, frozenset()) <= held or not self._open(t, None):
                continue
            if not self._has_payment(marking, t):
                continue
            if found or t.kind != "pass":
                return False
            found = True
        return found

    def moves(self, marking: Mapping[str, float], *, choices: Sequence[Transition] | None = None,
              forced: bool = True, after: str | None = None,
              greedy_only: bool = False) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Each enabled move: its steps (mana first) and the settled marking after it. A batch
        transition gives one move per number of repeats. `after`: only choices whose id sorts
        after it (a canonical order for several responses in a row). `greedy_only`: each move's
        greedy payment alone (`held_back` says whether there were others)."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        self.held_back = False
        pool, held = self._pool(marking, choices, forced)
        ids = {t.id for t in pool} if greedy_only else set()
        assigns: list[Transition] = []
        for t in pool:
            if not self.needs.get(t.id, frozenset()) <= held:
                continue
            if greedy_only and t.provenance.get("genericFirst") and \
                    str(t.id).rsplit(GENERIC_FIRST, 1)[0] in ids:
                # a move paying its generic with one colour first is another payment of its base
                # move (`generic_splits`): held back like the other payments, the base paying greedily
                self.held_back = True
                continue
            if not self._open(t, after):
                continue
            if t.kind == "assign":
                assigns.append(t)  # all of a combat's assignments are one move (`assignments`)
                continue
            if t.id in self.tap_first and not self.net.enabled(marking, t):
                payments = self.tapped_first(marking, t)
            elif self.all_payments:
                payments = self.payments(marking, t)
                if greedy_only and len(payments) > 1:
                    payments = [self.scarce_first(marking, payments, t)]
                    self.held_back = True
            else:
                greedy = self.with_mana(marking, t)
                payments = [] if greedy is None else [greedy]
            reached: set[Any] = set()
            for mana in payments:
                current = self.net.fire(self._paid(marking, mana), t)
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
        if assigns:
            out += self.assignments(marking, assigns)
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
    def weight(w: Any) -> str:
        text = repr(w)
        moved = [(q, _swap(q, a, b)) for q in sorted(w.places()) if _swap(q, a, b) != q]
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
        places = {p for p, _ in [*t.inputs, *t.reads, *t.outputs]} | {g.place for g in t.guards} | set(t.resets) \
            | {p for pair in t.transfers for p in pair}
        for _, w in [*t.inputs, *t.reads, *t.outputs]:
            places |= expr_places(w)
        for p in places:
            for part in p.split(":"):
                if part in abilities:
                    touching[part].add(t.id)
    known = {_form(t) for t in net.transitions.values()}

    def same(a: str, b: str) -> bool:
        return all(_form(net.transitions[i], a, b) in known for i in touching[a] | touching[b])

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
