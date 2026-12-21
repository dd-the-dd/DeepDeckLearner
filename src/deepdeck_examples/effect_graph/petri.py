"""deepdeck-effect-graph/v2: the card effect graph as an executable Petri net.

Places hold tokens: resources per side (cards by name and zone, mana by colour, life lost, poison,
cards removed from the library, ...), rule parameters (land drops left, hand-size limit, attacks
left, once-per-turn uses), permissions and prohibitions put there by static abilities, the phase
token of the control net, and the `Alive` / `Lost` / `Victory` places of the end of the game.

Transitions are casts, land plays, mana and activated abilities, triggers, draws, the control net's
passes and the state-based losses. An arc's weight is an expression of the marking (coloured-net
style): a cost reducer lowers the generic weight of a cast by the number of its tokens.

The net is read from the v1 graph (`graph.build_effect_graph`, which walks the Engine IR with
`walker.py`): its ability nodes and their consumes / produces / moves / targets edges become arcs.
A few IR fields the v1 graph does not keep are read from the rule itself: activation costs (tap,
sacrifice itself), mana colours and the statics' modifiers, which this module sorts into four
families (permission, prohibition, cost, timing). Nothing here names a card.

Rules of the end of the game (the user's design):

- each player starts with 1 `Alive` token; a loss resets the loser's `Alive` and gives +1 to every
  player still alive; a player trades n `Alive` tokens (n players) for the `Victory` token;
- "you win the game" makes every opponent lose, so the cascade gives the winner n tokens;
- if all remaining players lose at once nobody reaches n: a draw, with no special rule;
- losses are monotone thresholds on counters that only grow (life lost >= starting life + life
  gained, poison >= 10, cards removed from the library >= its size and then a draw), never zero
  tests, so a relaxation that never removes tokens can still reach them.

Losses are urgent transitions (state-based actions): while one is enabled, nothing else fires.
"""

from __future__ import annotations

import json
import re
from collections import ChainMap, Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations, product
from typing import Any

SCHEMA = "deepdeck-effect-graph/v2"

STEPS = (
    "untap", "upkeep", "draw", "main1", "beginCombat", "declareAttackers", "declareBlockers",
    "firstStrikeDamage", "combatDamage", "endCombat", "main2", "end", "cleanup",
)
PRIORITY_STEPS = frozenset(STEPS) - {"untap", "cleanup"}
SORCERY_STEPS = frozenset({"main1", "main2"})
COLORS = "WUBRGC"
BIG = 10 ** 6
"""A weight no hand reaches: "no maximum hand size" adds it to the limit."""
POISON = 10
ENGINE_STEPS = {
    "untap": "untap", "upkeep": "upkeep", "draw": "draw", "precombatMain": "main1", "main1": "main1",
    "beginCombat": "beginCombat", "beginningOfCombat": "beginCombat", "declareAttackers": "declareAttackers",
    "declareBlockers": "declareBlockers", "combatDamage": "combatDamage", "firstStrikeDamage": "firstStrikeDamage",
    "combatDamageFirstStrike": "firstStrikeDamage", "endCombat": "endCombat", "endOfCombat": "endCombat",
    "postcombatMain": "main2",
    "main2": "main2", "end": "end", "endStep": "end", "endOfTurn": "end", "cleanup": "cleanup",
}
"""The Engine's step names to the control net's."""
UNOFFERED_STEPS = frozenset({"endOfCombat"})
"""Steps an Engine window may name but where the Engine gives no priority: an ability limited to
them is never offered there."""


# -- arc expressions ------------------------------------------------------------------------------


class Expr:
    """A weight that may read the marking. `bound` is its optimistic value in a relaxed world
    where each place lies between `lo` (its initial tokens) and `hi` (all tokens it ever got)."""

    def value(self, marking: Mapping[str, float]) -> float:
        raise NotImplementedError

    def bound(self, hi: Mapping[str, float], lo: Mapping[str, float], upper: bool) -> float:
        raise NotImplementedError

    def helpful(self, upper: bool) -> set[str]:
        """Places whose growth moves the weight the optimistic way (up when `upper`)."""
        raise NotImplementedError

    def places(self) -> set[str]:
        return self.helpful(True) | self.helpful(False)

    def constant(self) -> float | None:
        return None


@dataclass(frozen=True)
class Lin(Expr):
    """max(floor, const + sum(coef * tokens)). A `harmful` term (a tax) is left out of the bound:
    the relaxation ignores taxes."""

    const: float = 0.0
    terms: tuple[tuple[float, str, bool], ...] = ()
    floor: float = 0.0

    def value(self, marking: Mapping[str, float]) -> float:
        total = self.const
        for coef, place, _ in self.terms:
            total += coef * marking.get(place, 0.0)
        return max(self.floor, total)

    def bound(self, hi: Mapping[str, float], lo: Mapping[str, float], upper: bool) -> float:
        total = self.const
        for coef, place, harmful in self.terms:
            if harmful:
                continue
            source = hi if (coef > 0) == upper else lo
            total += coef * source.get(place, 0.0)
        return max(self.floor, total)

    def helpful(self, upper: bool) -> set[str]:
        return {p for c, p, harmful in self.terms if not harmful and (c > 0) == upper}

    def constant(self) -> float | None:
        return max(self.floor, self.const) if not self.terms else None

    def to_dict(self) -> Any:
        if not self.terms:
            return self.const
        return {"const": self.const, "floor": self.floor,
                "terms": [{"coef": c, "place": p, **({"tax": True} if h else {})} for c, p, h in self.terms]}


@dataclass(frozen=True)
class Unless(Expr):
    """`inner`, or 0 while `place` holds a token (a player who has lost gets no `Alive` token)."""

    place: str
    inner: Expr

    def value(self, marking: Mapping[str, float]) -> float:
        return 0.0 if marking.get(self.place, 0.0) > 0 else self.inner.value(marking)

    def bound(self, hi: Mapping[str, float], lo: Mapping[str, float], upper: bool) -> float:
        blocked = (lo if upper else hi).get(self.place, 0.0) > 0
        return 0.0 if blocked else self.inner.bound(hi, lo, upper)

    def helpful(self, upper: bool) -> set[str]:
        return self.inner.helpful(upper)

    def to_dict(self) -> Any:
        return {"unless": self.place, "then": _expr_dict(self.inner)}


@dataclass(frozen=True)
class Least(Expr):
    """The smaller of two weights (mill 3 from a library of 2 removes 2)."""

    a: Expr
    b: Expr

    def value(self, marking: Mapping[str, float]) -> float:
        return min(self.a.value(marking), self.b.value(marking))

    def bound(self, hi: Mapping[str, float], lo: Mapping[str, float], upper: bool) -> float:
        return min(self.a.bound(hi, lo, upper), self.b.bound(hi, lo, upper))

    def helpful(self, upper: bool) -> set[str]:
        return self.a.helpful(upper) | self.b.helpful(upper)

    def to_dict(self) -> Any:
        return {"min": [_expr_dict(self.a), _expr_dict(self.b)]}


def const(value: float) -> Lin:
    return Lin(float(value))


def tokens(place: str, coef: float = 1.0) -> Lin:
    return Lin(0.0, ((coef, place, False),))


def _expr_dict(expr: Expr) -> Any:
    return expr.to_dict() if hasattr(expr, "to_dict") else repr(expr)


# -- the net --------------------------------------------------------------------------------------


@dataclass
class Place:
    id: str
    kind: str
    side: str | None = None
    label: str = ""
    conserved: bool = True
    """A conserved place's tokens are spent: the relaxation caps how often a transition consuming
    them fires by all the tokens the place ever got (its budget). Windows, permissions, counters
    that only grow and the end-of-game places are not conserved."""


ORDER = "order"
"""The family of a guard that only puts moves in order (`Guard`)."""
PRIORITY_MOVES = frozenset({"cast", "land", "activate", "mana", "attack", "block"})
"""The kinds of a player's own moves, made only with priority (or as attackers and blockers are
declared): none comes while an effect still resolves (`discard_requests`)."""


@dataclass
class Guard:
    """`place >= rhs` or `place <= rhs`. A `prohibition` guard (a hoser's inhibitor) is ignored by
    the relaxation; a structural one (a player who has lost) is kept. An `order` guard ("nothing
    waits": a draw asked for, a move on the stack, a known top card) only puts moves in order: the
    relaxation, which never takes a token away, would hold it closed for good, so it ignores it."""

    place: str
    op: str
    rhs: Expr
    family: str = "structural"

    def holds(self, marking: Mapping[str, float]) -> bool:
        left = marking.get(self.place, 0.0)
        right = self.rhs.value(marking)
        return left >= right if self.op == ">=" else left <= right


@dataclass
class Transition:
    id: str
    kind: str
    side: str | None = None
    card: str | None = None
    label: str = ""
    inputs: list[tuple[str, Expr]] = field(default_factory=list)
    reads: list[tuple[str, Expr]] = field(default_factory=list)
    guards: list[Guard] = field(default_factory=list)
    outputs: list[tuple[str, Expr]] = field(default_factory=list)
    resets: list[str] = field(default_factory=list)
    transfers: list[tuple[str, str]] = field(default_factory=list)
    generic: tuple[str, Expr] | None = None
    """(side, amount): the generic part of a mana cost, also taken from the colour places."""
    max_fires: int | None = None
    urgent: bool = False
    priority: int = 0
    """Among urgent transitions, the higher fire first: combat damage (1) is dealt in full before
    state-based actions (0) look at it, so the damage of one step is simultaneous."""
    batch: bool = False
    """Fired once per identical token of a kind (an attack, a block, a hit): the k firings of one
    step are one choice, "how many of this kind", so a relaxed plan counts them as one action."""
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {"id": self.id, "kind": self.kind, "side": self.side, "card": self.card,
                                "label": self.label}
        for key in ("inputs", "reads", "outputs"):
            arcs = getattr(self, key)
            if arcs:
                item[key] = [{"place": p, "weight": _expr_dict(w)} for p, w in arcs]
        if self.guards:
            item["guards"] = [{"place": g.place, "op": g.op, "rhs": _expr_dict(g.rhs), "family": g.family}
                              for g in self.guards]
        if self.resets:
            item["resets"] = list(self.resets)
        if self.transfers:
            item["transfers"] = [{"from": a, "to": b} for a, b in self.transfers]
        if self.max_fires is not None:
            item["maxFires"] = self.max_fires
        if self.urgent:
            item["urgent"] = True
            item["priority"] = self.priority
        if self.batch:
            item["batch"] = True
        if self.provenance:
            item["provenance"] = self.provenance
        return item


class PetriNet:
    def __init__(self, players: Sequence[str]) -> None:
        self.players = tuple(players)
        self.places: dict[str, Place] = {}
        self.transitions: dict[str, Transition] = {}
        self.unclassified: Counter[str] = Counter()
        """IR shapes this net could not turn into arcs (a static's modifier kind, a trigger event)."""
        self.families: Counter[str] = Counter()
        """Statics sorted into the four families, by `family:modifierKind`."""
        self.cards: dict[str, dict[str, Any]] = {}
        """Per side and card name: what being on the battlefield adds (`presence`), the power."""
        self.kinds: dict[tuple[str, str], dict[str, Any]] = {}
        self.builder_base_kinds: frozenset[tuple[str, str]] = frozenset()
        """The kinds of the cards themselves (`build_petri_net`: the others are derived)."""
        """Creature kinds per side: identical creatures are interchangeable tokens of one kind,
        with its power, toughness and combat keywords (`register_kind`)."""
        self.pairs: dict[str, tuple[str, str]] = {}
        """BlockedBy pair place -> (attacking side, attacker kind)."""
        self.counter_grants: dict[str, list[tuple[str, str]]] = defaultdict(list)
        """Per side, (keyword, source card): a keyword the source gives each creature of its
        controller's with a +1/+1 counter (`ctr:side:kind` counts a kind's counters)."""
        self.equipment: dict[tuple[str, str], dict[str, Any]] = {}
        self.poison_keywords: dict[tuple[str, str], tuple[float, tuple[str, ...]]] = {}
        """Per side and creature card: the keywords it has while an opponent has at least n
        poison counters (`poison_grants`), for the reader to place it in their kind."""
        self.shields: dict[tuple[str, str], list[tuple[str, bool]]] = defaultdict(list)
        """Per (protected player, source side): the places holding how much of each damage a
        source of that side deals to the player is prevented, and whether only combat damage
        (`replaceDamage` statics, while their source is there; `shielded`)."""
        """Per side and Equipment: the power and toughness it gives the creature it is attached to.
        Where it is: `loose:side:E` (attached to nothing) or `carry:side:E:kind`."""
        self.counted: dict[str, Expr] = {}
        """`counted:i` -> the number of permanents a count bonus reads ("+1/+1 for each Aura"):
        the count its bonuses were last brought to (`count_bonuses`); the reader sets it."""
        self.count_unborn: list[tuple[str, str, str, float]] = []
        """(counted place, creature kind zone prefix side:kind, bonus place, per-unit amount): the
        bonus a creature's count static gives its kind, for the reader to set while none is out."""
        self._urgent: tuple[int, list[Transition]] = (-1, [])
        self._anchors: dict[str | None, list[tuple[int, Transition]]] = {}
        self.kernel: Any = None
        """The compiled integer net (`netkernel.attach`); None: the Python code below runs."""
        self.full: PetriNet | None = None
        """The net this one was pruned from (`prune.pruned`): a position is read through it."""
        # each `held:` place's resolutions and fizzle, in order (`held_targets`, `resolve_held`)
        self.resolvers: dict[str, list[Transition]] = {}

    # building

    def place(self, place_id: str, kind: str, side: str | None = None, label: str = "",
              conserved: bool = True) -> str:
        if place_id not in self.places:
            self.places[place_id] = Place(place_id, kind, side, label or place_id, conserved)
        return place_id

    def add(self, transition: Transition) -> Transition:
        base, n = transition.id, 1
        while transition.id in self.transitions:
            n += 1
            transition.id = f"{base}#{n}"
        for place, _ in [*transition.inputs, *transition.reads, *transition.outputs]:
            if place not in self.places:
                self.place(place, "resource")
        self.transitions[transition.id] = transition
        return transition

    # semantics

    def enabled(self, marking: Mapping[str, float], transition: Transition) -> bool:
        if self.kernel is not None and (done := self.kernel.enabled(marking, transition)) is not None:
            return done  # type: ignore[no-any-return]
        if transition.max_fires is not None and marking.get(f"fired:{transition.id}", 0.0) >= transition.max_fires:
            return False
        seen: set[str] = set()
        twice: set[str] = set()
        for place, weight in transition.inputs:
            if place in seen:
                twice.add(place)
            seen.add(place)
            if marking.get(place, 0.0) < weight.value(marking):
                return False
        if twice and _input_takes(marking, transition.inputs, twice) is None:
            return False
        for place, weight in transition.reads:
            if marking.get(place, 0.0) < weight.value(marking):
                return False
        if transition.generic is not None:
            # the generic part is paid from the mana left once the coloured pips are taken
            side, amount = transition.generic
            pool = f"mana:{side}"
            pips = sum(weight.value(marking) for place, weight in transition.inputs if place == pool)
            if marking.get(pool, 0.0) - pips < amount.value(marking):
                return False
        return all(g.holds(marking) for g in transition.guards)

    def enabled_transitions(self, marking: Mapping[str, float]) -> list[Transition]:
        """Enabled transitions; only the urgent ones (state-based losses) while any is enabled."""
        if self.kernel is not None and (done := self.kernel.enabled_transitions(marking)) is not None:
            return done  # type: ignore[no-any-return]
        ready = [t for t in self.transitions.values() if self.enabled(marking, t)]
        urgent = [t for t in ready if t.urgent]
        if urgent:
            top = max(t.priority for t in urgent)
            return [t for t in urgent if t.priority == top]
        return ready

    def fire(self, marking: Mapping[str, float], transition: Transition | str) -> dict[str, float]:
        """The marking after `transition` fires. Output weights are read on the marking before it;
        inputs are taken, then transfers and resets apply, then outputs are added."""
        if self.kernel is not None and (done := self.kernel.fire(marking, transition)) is not None:
            return done  # type: ignore[no-any-return]
        t = self.transitions[transition] if isinstance(transition, str) else transition
        if not self.enabled(marking, t):
            raise ValueError(f"{t.id} is not enabled")
        before = dict(marking)
        after = dict(marking)
        produced = [(p, w.value(before)) for p, w in t.outputs]
        places = [p for p, _ in t.inputs]
        seen: set[str] = set()
        twice: set[str] = set()
        for place in places:
            (twice if place in seen else seen).add(place)
        takes = _input_takes(before, t.inputs, twice) if twice else [w.value(before) for _, w in t.inputs]
        assert takes is not None
        for place, take in zip(places, takes, strict=True):
            after[place] = after.get(place, 0.0) - take
        if t.generic is not None:
            side, amount = t.generic
            _pay_generic(after, side, amount.value(before))
        for source, target in t.transfers:
            moved = after.get(source, 0.0)
            after[source] = 0.0
            after[target] = after.get(target, 0.0) + moved
        for place in t.resets:
            after[place] = 0.0
        for place, gain in produced:
            after[place] = after.get(place, 0.0) + gain
        if t.max_fires is not None:
            after[f"fired:{t.id}"] = after.get(f"fired:{t.id}", 0.0) + 1
        return {k: v for k, v in after.items() if v != 0.0}

    def waiting(self, marking: Mapping[str, float]) -> list[str]:
        """The moves waiting on the stack (`held:` places that `resolvers` resolve), the last one
        first. Not a card a permanent holds in exile until it leaves (`held:side:card:owner:card`,
        `exile_returns`): that one waits on nothing, it has no resolution."""
        return sorted((p for p, v in marking.items() if v > 0 and p in self.resolvers), reverse=True)

    def resolve_held(self, marking: Mapping[str, float]) -> dict[str, float]:
        """The marking once every move waiting on the stack (`held:` places, `held_targets`) has
        resolved, the last one first: each resolves when its target is still there, else fizzles
        (CR 608.2b), then the urgent transitions settle. Deterministic: no choice is made here."""
        current = self.settle(marking)
        for _ in range(64):
            waiting = self.waiting(current)
            if not waiting:
                break
            step = next((t for t in self.resolvers.get(waiting[0], ()) if self.enabled(current, t)), None)
            if step is None:
                break
            current = self.settle(self.fire(current, step))
        return current

    def settle(self, marking: Mapping[str, float]) -> dict[str, float]:
        """Fire urgent transitions (combat damage, then deaths, losses and the cascade) until none
        is enabled."""
        if self.kernel is not None and (done := self.kernel.settle(marking)) is not None:
            return done  # type: ignore[no-any-return]
        if self._urgent[0] != len(self.transitions):
            urgent = [t for t in self.transitions.values() if t.urgent]
            self._urgent = (len(self.transitions), urgent)
            # each urgent transition under one place it needs a token from (the rarest kind
            # first), so a settle only reads the transitions whose anchor holds tokens
            index: dict[str | None, list[tuple[int, Transition]]] = defaultdict(list)
            for order, t in enumerate(urgent):
                needs = [p for p, w in [*t.inputs, *t.reads] if (w.constant() or 0.0) > 0]
                needs.sort(key=lambda p: p.startswith(("phase:", "Alive:", "window:")))
                index[needs[0] if needs else None].append((order, t))
            self._anchors = dict(index)
        anchors = self._anchors
        always = anchors.get(None, [])
        current = dict(marking)
        for _ in range(100000):
            found = [*always, *(item for p, v in current.items() if v > 0 and p in anchors for item in anchors[p])]
            found.sort(key=lambda item: item[0])
            ready = [t for _, t in found if self.enabled(current, t)]
            if not ready:
                break
            top = max(t.priority for t in ready)
            current = self.fire(current, next(t for t in ready if t.priority == top))
        return current

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": SCHEMA,
            "players": list(self.players),
            "places": [{"id": p.id, "kind": p.kind, "side": p.side, "label": p.label, "conserved": p.conserved}
                       for p in self.places.values()],
            "transitions": [t.to_dict() for t in self.transitions.values()],
            "staticFamilies": dict(sorted(self.families.items())),
            "unclassified": dict(self.unclassified.most_common()),
            "creatureKinds": [{"side": s, "kind": k, **{x: v for x, v in info.items() if x != "keywords"},
                               "keywords": sorted(info["keywords"])} for (s, k), info in self.kinds.items()],
        }


def _transition_key(t: Transition) -> tuple[Any, ...]:
    """What a transition does (its arcs, guards, resets, transfers, generic part, limits) and whose
    move it is: two with the same key are the same move under two ids. Arcs and guards in any order
    (`fire` reads weights on the marking before it); transfers in order (they apply one by one)."""
    return (t.kind, t.side, t.card, tuple(sorted(map(repr, t.inputs))), tuple(sorted(map(repr, t.reads))),
            tuple(sorted(map(repr, t.guards))), tuple(sorted(map(repr, t.outputs))), tuple(sorted(t.resets)),
            tuple(t.transfers), repr(t.generic), t.max_fires, t.urgent, t.priority, t.batch,
            bool(t.provenance.get("unlikely")), t.provenance.get("approximate"))


def merge_duplicates(net: PetriNet) -> None:
    """Moves built twice under two ids (two blockers of one kind striking alike, one target reached
    by two orders of variant tags) become one: the first id is kept and records the others in its
    provenance (`merged`); the moves waiting on the stack (`resolvers`) point to it. A limited move
    (`max_fires`, counted per id) is kept as it is."""
    kept: dict[tuple[Any, ...], Transition] = {}
    alias: dict[str, Transition] = {}
    for tid, t in list(net.transitions.items()):
        if t.max_fires is not None:
            continue
        first = kept.setdefault(_transition_key(t), t)
        if first is not t:
            first.provenance = {**first.provenance, "merged": [*first.provenance.get("merged", []), tid]}
            alias[tid] = first
            del net.transitions[tid]
    if alias:
        net.resolvers = {mark: list({id(x): x for x in (alias.get(s.id, s) for s in steps)}.values())
                         for mark, steps in net.resolvers.items()}


def expr_reads(expr: Expr) -> set[str]:
    """Every place a weight reads (taxes and `Unless` places included)."""
    if isinstance(expr, Lin):
        return {p for _, p, _ in expr.terms}
    if isinstance(expr, Unless):
        return {expr.place} | expr_reads(expr.inner)
    if isinstance(expr, Least):
        return expr_reads(expr.a) | expr_reads(expr.b)
    return expr.places()


def dead_places(net: PetriNet, seeds: tuple[str, ...] = ()) -> frozenset[str]:
    """The net's places that cannot change whether a player wins or loses (a cone of influence).

    From the `Victory:` and `Lost:` places (and those starting with one of `seeds`), to a fixpoint: a transition is kept when
    it writes a live place; a place is live when a kept transition reads it: an input (unless its
    weight is `min(k, place)`, a take capped by the place itself, which never blocks: a write), a
    read arc, a guard (place or right-hand side), the generic mana it pays from, its `fired:` count,
    a term of the weight of an output to a live place, or the source of a transfer to a live place.
    Every other place is dead: no kept transition reads it, so two markings that differ only there
    have the same futures on the live places (the dead transitions only write dead places)."""
    reads: dict[str, set[str]] = {}
    writes: dict[str, set[str]] = {}
    flows: dict[str, list[tuple[str, set[str]]]] = {}
    universe = set(net.places)
    for t in net.transitions.values():
        r: set[str] = set()
        for p, w in t.inputs:
            if not (isinstance(w, Least) and expr_reads(w) == {p}):
                r |= {p} | expr_reads(w)
        for p, w in t.reads:
            r |= {p} | expr_reads(w)
        for g in t.guards:
            r |= {g.place} | expr_reads(g.rhs)
        w_: set[str] = {p for p, _ in (*t.inputs, *t.outputs)} | set(t.resets) | {q for pair in t.transfers for q in pair}
        if t.generic is not None:
            side, amount = t.generic
            pool = {f"mana:{side}", *(f"mana:{side}:{c}" for c in COLORS)}
            r |= pool | expr_reads(amount)
            w_ |= pool
        if t.max_fires is not None:
            r.add(f"fired:{t.id}")
            w_.add(f"fired:{t.id}")
        flows[t.id] = [(p, expr_reads(w)) for p, w in t.outputs] + [(b, {a}) for a, b in t.transfers]
        reads[t.id], writes[t.id] = r, w_
        universe |= r | w_
    live = {p for p in universe if p.startswith(("Victory:", "Lost:", *seeds))}
    keep: set[str] = set()
    grew = True
    while grew:
        grew = False
        for i in net.transitions:
            if i not in keep and writes[i] & live:
                keep.add(i)
                live |= reads[i]
                grew = True
            if i in keep:
                for p, need in flows[i]:
                    if p in live and not need <= live:
                        live |= need
                        grew = True
    return frozenset(universe - live)


def _input_takes(marking: Mapping[str, float], inputs: Sequence[tuple[str, Expr]],
                 twice: set[str]) -> list[float] | None:
    """What each input arc takes, or None when a place lacks it. A transition may take one place in
    two arcs (the card cast from hand and a discard as its cost, a sacrificed creature and a dying
    one): those arcs are taken in order, each weight read with the place `twice` holds what the
    arcs before it left: the fixed amounts first (a cost), then, in order, the weights that read the
    marking, so fixed amounts add up and a clamp (`Least(1, creatures)`) takes only what is left.
    Every other weight is read on `marking`."""
    left: dict[str, float] = {}
    view: ChainMap[str, float] = ChainMap(left, marking)  # type: ignore[arg-type]  # read only
    takes = [0.0 if place in twice else weight.value(marking) for place, weight in inputs]
    for fixed in (True, False):
        for i, (place, weight) in enumerate(inputs):
            if place not in twice or (weight.constant() is not None) != fixed:
                continue
            take = weight.value(view)
            have = view.get(place, 0.0)
            if have < take:
                return None
            left[place] = have - take
            takes[i] = take
    return takes


def _pay_generic(marking: dict[str, float], side: str, amount: float) -> None:
    """The generic part of a cost, taken from the colour places (colourless first, then the most
    plentiful colour) once the coloured pips are paid."""
    left = amount
    for color in sorted(COLORS, key=lambda c: (c != "C", -marking.get(f"mana:{side}:{c}", 0.0))):
        if left <= 0:
            break
        place = f"mana:{side}:{color}"
        take = min(left, marking.get(place, 0.0))
        marking[place] = marking.get(place, 0.0) - take
        left -= take
    marking[f"mana:{side}"] = marking.get(f"mana:{side}", 0.0) - amount


# -- the rules of the game: control net, rule parameters, end of the game -------------------------


def phase_place(player: str, step: str) -> str:
    return f"phase:{player}:{step}"


def sorcery_window(player: str) -> str:
    return f"window:sorcery:{player}"


def instant_window(player: str) -> str:
    return f"window:instant:{player}"


def add_player_places(net: PetriNet, player: str) -> None:
    """Rule parameters and counters of one player."""
    places = {
        f"landDrops:{player}": ("rule", True),
        f"extraLand:{player}": ("permission", False),
        f"handLimit:{player}": ("rule", False),
        f"noMaxHand:{player}": ("permission", False),
        f"attacks:{player}": ("rule", True),
        f"drawReq:{player}": ("rule", True),
        f"hand:{player}": ("zone", True),
        f"lib:{player}": ("zone", True),
        f"gy:{player}": ("zone", True),
        f"exile:{player}": ("zone", True),
        f"lands:{player}": ("zone", True),
        f"creatures:{player}": ("zone", True),
        f"artifacts:{player}": ("zone", True),
        f"perms:{player}": ("zone", True),
        f"leftThisTurn:{player}": ("counter", False),
        f"creaturesDied:{player}": ("counter", False),
        f"powerEot:{player}": ("clock", True),
        f"anthem:{player}": ("clock", False),
        f"unblockedHits:{player}": ("combat", True),
        f"storm:{player}": ("counter", False),
        f"counters:{player}": ("counter", True),
        f"lifeLost:{player}": ("counter", False),
        f"lifeGained:{player}": ("counter", False),
        f"startLife:{player}": ("rule", False),
        f"poison:{player}": ("counter", False),
        f"libOut:{player}": ("counter", False),
        f"discarded:{player}": ("counter", False),
        f"libSeen:{player}": ("rule", False),
        f"libSize:{player}": ("rule", False),
        f"wins:{player}": ("counter", False),
        f"Alive:{player}": ("victory", True),
        f"Lost:{player}": ("victory", False),
        f"Victory:{player}": ("victory", False),
        f"mana:{player}": ("mana", True),
        sorcery_window(player): ("window", False),
        instant_window(player): ("window", False),
    }
    for color in COLORS:
        places[f"mana:{player}:{color}"] = ("mana", True)
    for place_id, (kind, conserved) in places.items():
        net.place(place_id, kind, player, conserved=conserved)
    for step in STEPS:
        net.place(phase_place(player, step), "phase", player)


def add_control_net(net: PetriNet) -> None:
    """One phase token runs through every player's steps. `pass` moves it; on its way it empties
    the mana pools (every step), untaps and ends summoning sickness (turn start), resets the land
    drops to 1 + the extra-land permissions and the attack, draws (draw step), and in cleanup
    discards down to the hand limit, ends "until end of turn" effects and the storm count.
    Combat (`add_combat`) is added first: the passes also carry its arcs.

    The first-strike combat damage step happens only when an attacking or blocking creature has
    first strike or double strike as the combat damage step begins (CR 510.4); else the Engine
    goes from declare blockers straight to the combat damage step, and nobody gets priority in
    between. So the pass out of declare blockers is two moves: `pass:{p}:declareBlockers` into the
    combat damage step while no first or double striker is in combat, and
    `pass:{p}:declareBlockers#firstStrike` into the first-strike step while one is (only in a net
    with such a kind: else the first is the only one, unguarded)."""
    add_combat(net)
    players = net.players
    cycle = [(p, s) for p in players for s in STEPS]
    early = first_strikers_in_combat(net)
    for index, (player, step) in enumerate(cycle):
        nxt_player, nxt_step = cycle[(index + 1) % len(cycle)]
        if step != "declareBlockers":
            net.add(_step_pass(net, player, step, nxt_player, nxt_step, f"pass:{player}:{step}"))
            continue
        direct = _step_pass(net, player, step, player, "combatDamage", f"pass:{player}:{step}")
        if early:
            # some first or double striker in combat (their count >= 1), or none (<= 0)
            rest = tuple((-1.0, place, False) for place in early[1:])
            first = _step_pass(net, player, step, nxt_player, nxt_step, f"pass:{player}:{step}{FIRST_STRIKE_PASS}")
            first.guards.append(Guard(early[0], ">=", Lin(1.0, rest, floor=-1e9), ORDER))
            direct.guards.append(Guard(early[0], "<=", Lin(0.0, rest, floor=-1e9), ORDER))
            net.add(direct)
            net.add(first)
        else:
            net.add(direct)
    lasting_counters(net)


FIRST_STRIKE_PASS = "#firstStrike"
"""The suffix of the pass out of declare blockers into the first-strike damage step (`add_control_net`)."""


def first_strikers_in_combat(net: PetriNet) -> list[str]:
    """The places that hold a creature with first strike or double strike in combat as the
    declare-blockers step ends: an unblocked or a blocked attacker (`atk`, its BlockedBy pair)
    and a blocker (`blocking`), for every kind with either keyword (CR 510.4)."""
    out: list[str] = []
    for (side, kind), info in net.kinds.items():
        if {"firstStrike", "doubleStrike"} & set(info["keywords"]):
            out += [place for place in (f"atk:{side}:{kind}", f"blocking:{side}:{kind}") if place in net.places]
    out += [place for place, (side, kind) in net.pairs.items()
            if {"firstStrike", "doubleStrike"} & set(net.kinds[(side, kind)]["keywords"])]
    return sorted(set(out))


def _step_pass(net: PetriNet, player: str, step: str, nxt_player: str, nxt_step: str, tid: str) -> Transition:
    """The pass of `player`'s `step` into `nxt_player`'s `nxt_step` with its arcs (`add_control_net`)."""
    players = net.players
    t = Transition(
        tid, "pass", player, label=f"pass {player} {step} -> {nxt_player} {nxt_step}",
        inputs=[(phase_place(player, step), const(1))],
        outputs=[(phase_place(nxt_player, nxt_step), const(1))],
    )
    # mana empties at the end of each step
    t.resets += [f"mana:{q}" for q in players] + [f"mana:{q}:{c}" for q in players for c in COLORS]
    # windows: sorcery speed in the active player's main phases, instant speed with priority
    if step in SORCERY_STEPS:
        t.inputs.append((sorcery_window(player), const(1)))
    if nxt_step in SORCERY_STEPS:
        t.outputs.append((sorcery_window(nxt_player), const(1)))
    if step in PRIORITY_STEPS and nxt_step not in PRIORITY_STEPS:
        t.inputs += [(instant_window(q), const(1)) for q in players]
    if step not in PRIORITY_STEPS and nxt_step in PRIORITY_STEPS:
        t.outputs += [(instant_window(q), const(1)) for q in players]
    if nxt_step == "untap":
        # turn start: land drops back to 1 + extra-land permissions, one attack
        p = nxt_player
        t.resets.append(f"landDrops:{p}")
        t.resets += [f"attacked:{q}" for q in players]  # "this turn" counts start again
        t.resets += [f"leftThisTurn:{q}" for q in players]
        t.resets += [f"creaturesDied:{q}" for q in players]
        # the life each player has lost so far: "life lost this turn" counts from here
        # (`lifeLost` less this snapshot; outputs read the marking before the resets)
        t.resets += [f"lostAtTurn:{q}" for q in players]
        t.outputs += [(f"lostAtTurn:{q}", tokens(f"lifeLost:{q}")) for q in players]
        t.outputs.append((f"landDrops:{p}", Lin(1.0, ((1.0, f"extraLand:{p}", False),))))
        for place in list(net.places):
            if place.startswith((f"tapped:{p}:", f"new:{p}:")):
                t.transfers.append((place, f"bf:{p}:{place.split(':', 2)[2]}"))
            elif place.startswith(f"once:{p}:"):
                t.resets.append(place)
                t.outputs.append((place, const(1)))
            elif place.startswith(f"fresh:{p}:"):
                t.resets.append(place)  # its lands entered before this turn (`animated_variants`)
    if nxt_step == "declareBlockers":
        # summoning sickness keeps a creature from attacking and from {T}, not from blocking
        # (CR 302.6): the defending player's creatures that entered this turn (an undying
        # return, a flash creature) block as the others do
        for q in players:
            if q != nxt_player:
                t.transfers += [(place, f"bf:{q}:{place.split(':', 2)[2]}") for place in list(net.places)
                                if place.startswith(f"new:{q}:")]
    if nxt_step == "draw":
        t.outputs.append((f"drawReq:{nxt_player}", const(1)))
    if step == "cleanup":
        # discard down to the hand limit (no limit with the permission), end of turn
        hand = f"hand:{player}"
        excess = Unless(f"noMaxHand:{player}",
                        Lin(0.0, ((1.0, hand, False), (-1.0, f"handLimit:{player}", False))))
        t.inputs.append((hand, excess))
        t.outputs.append((f"gy:{player}", excess))
        t.resets += [f"powerEot:{q}" for q in players] + [f"storm:{q}" for q in players]
        # damage wears off, like the mana pool
        t.resets += [f"{zone}:{side}:{kind}" for side, kind in net.kinds for zone in ("dmg", "dmgEach")]
        t.resets += [f"{zone}:{side}:{kind}" for side, kind in net.kinds for zone in ("boostEot", "toughEot")]
        t.resets += [place for place in net.places if place.startswith("shield:")]  # regeneration shields
        t.resets += [place for place in net.places
                     if place.startswith(("untapLands:", "granted:", "equipped:", "installed:"))]
        # a keyword granted until end of turn ends: the creature is its base kind again
        for (side, kind), info in net.kinds.items():
            if info.get("base"):
                # (a permanent that was a creature is no summoning-sick one: it is ready again)
                t.transfers += [(f"{zone}:{side}:{kind}",
                                 f"{'bf' if zone == 'new' and info.get('animated') else zone}:{side}:{info['base']}")
                                for zone in ("bf", "tapped", "new")]
            if info.get("animated"):
                # and it is no creature any more
                t.inputs.append((f"creatures:{side}", Lin(0.0, tuple((1.0, f"{zone}:{side}:{kind}", False)
                                                                    for zone in ("bf", "tapped", "new")))))
    if step == "declareBlockers":
        t.guards += block_requirements(net, player)
    combat_pass_arcs(net, t, player, step, nxt_step)
    for q in players:
        for event_place in list(net.places):
            if event_place.startswith(f"trig:{q}:") and net.places[event_place].label == f"step:{nxt_step}":
                owner = event_place.split(":")[1]
                if owner == nxt_player:
                    card = event_place.split(":")[2]
                    t.outputs.append((event_place, tokens(f"bf:{owner}:{card}")))
    return t


BLOCKS_ONLY_FLYERS = "blocksOnlyFlyers"
"""The kind's keyword for "can block only creatures with flying" (a `blockRestriction`)."""
DESTROYS_DAMAGED = "destroysDamaged"
"""The kind keyword for "whenever this deals combat damage to a creature, destroy that
creature" (a trigger of its own, `_destroys_damaged`): its strike leaves the creature it hits a
pending destruction (`doom:`, `dooms`)."""
LIFE_ON_DAMAGE = "lifeOnDamage"
"""The kind's keyword for an Aura's "whenever enchanted creature deals damage, you gain that much
life" (`_damage_lifegain`): its combat damage adds to its controller's life, as lifelink does; the
Engine does not show it as a keyword."""
RESTRICTIONS = frozenset({BLOCKS_ONLY_FLYERS, "cantBlock", "cantAttack"})
"""Keywords that keep a creature from blocking or attacking (a malus: an Aura with one goes on the
other side's creature first)."""
COUNTER_DAMAGE = frozenset({"infect", "wither"})
"""Keywords whose damage to a creature is dealt as -1/-1 counters (CR 702.80, 702.90): lasting,
not marked damage. Infect also deals its damage to a player as poison counters."""
ALL_MUST_BLOCK = "allMustBlockIfAble"
"""The kind's keyword for "all creatures able to block it do so" (CR 509.1c, `block_requirements`)."""
MUST_BE_BLOCKED = frozenset({"mustBeBlockedIfAble", ALL_MUST_BLOCK})
"""Block requirements on an attacker (CR 509.1c): it must be blocked if able; all creatures able
to block it do so (`block_requirements`)."""
COMBAT_KEYWORDS = frozenset({"flying", "reach", "menace", "trample", "deathtouch", "lifelink", "firstStrike",
                             "doubleStrike", "vigilance", "haste", "unblockable", "maxOneBlocker", LIFE_ON_DAMAGE,
                             DESTROYS_DAMAGED, *RESTRICTIONS, *COUNTER_DAMAGE, *MUST_BE_BLOCKED})
SHOWN_KEYWORDS = COMBAT_KEYWORDS - {"haste", "unblockable", "maxOneBlocker", LIFE_ON_DAMAGE, DESTROYS_DAMAGED,
                                    *RESTRICTIONS, *MUST_BE_BLOCKED}
"""The kind keywords the Engine lists on a creature (its live stats' `keywords`) and that make a kind
of their own: haste is read with summoning sickness; the others are not keywords the Engine shows."""
GRANTED = {"cantBeBlocked": "unblockable"}
"""IR keywords a grant gives, under the kind's keyword name."""
PROTECTION = "protection:"
"""The prefix of a kind keyword "protection from" colours (CR 702.16): `protection:G`, the colour
letters in WUBRG order. A creature of one of those colours can't block it (CR 702.16e)."""
COLOR_WORDS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}
"""The IR's colour names (a protection quality) and their mana letters."""


def is_combat_keyword(keyword: str) -> bool:
    """A keyword a creature kind keeps: a combat keyword, or protection from colours."""
    return keyword in COMBAT_KEYWORDS or keyword.startswith(PROTECTION)


def protection_keyword(colors: Iterable[str]) -> str:
    """The kind keyword for protection from these colour letters."""
    return PROTECTION + "".join(c for c in "WUBRG" if c in set(colors))


def protected_colors(keywords: Iterable[str]) -> set[str]:
    """The colour letters a kind's protection keywords cover."""
    return {c for k in keywords if k.startswith(PROTECTION) for c in k[len(PROTECTION):]}


def merged_keywords(keywords: Iterable[str]) -> frozenset[str]:
    """A kind's keywords with its protections from colours as one keyword (`protection:RG` for
    protection from red and from green, gained in either order): one set of qualities, one kind."""
    keywords = set(keywords)
    colors = protected_colors(keywords)
    return frozenset({k for k in keywords if not k.startswith(PROTECTION)} |
                     ({protection_keyword(colors)} if colors else set()))


def has_keyword(keywords: Iterable[str], keyword: str) -> bool:
    """Whether a kind's keywords hold `keyword` (protection from colours: from each of them)."""
    keywords = set(keywords)
    if keyword.startswith(PROTECTION):
        return protected_colors([keyword]) <= protected_colors(keywords)
    return keyword in keywords


STACKED_PROTECTIONS = 2
"""The most colours a creature's protections from its own "the colour of your choice" ability
may cover in the net (each activation a colour): a kind per set of colours, so the bound keeps
the kinds and moves few (16 kinds per creature)."""


def _protection_choices(ability: Mapping[str, Any], effects: Iterable[Any] = ()) -> list[str] | None:
    """The kind keywords an IR `protection` ability may give, one per outcome: protection from
    fixed colours is one keyword; "the color of your choice" (a `chosenColor` quality whose
    decision is a `chooseColor` step of the same `effects`) is one keyword per colour. None when a
    quality is not a colour the net reads (everything, a card type, a filter)."""
    if ability.get("kind") != "protection" or not isinstance(ability.get("from"), list) or not ability["from"]:
        return None
    chosen_ids = {str(e.get("id")) for e in effects if isinstance(e, Mapping) and e.get("kind") == "chooseColor"}
    fixed: set[str] = set()
    chosen = False
    for quality in ability["from"]:
        if isinstance(quality, str) and quality.lower() in COLOR_WORDS:
            fixed.add(COLOR_WORDS[quality.lower()])
        elif isinstance(quality, Mapping) and quality.get("kind") == "chosenColor" and \
                str(quality.get("decisionId")) in chosen_ids:
            chosen = True
        else:
            return None
    options = [fixed | {c} for c in "WUBRG"] if chosen else [fixed]
    return list(dict.fromkeys(protection_keyword(o) for o in options))


LEAVE_EVENTS = frozenset({"permanentDied", "permanentLeftBattlefield"})
"""Trigger events read from a permanent leaving the battlefield (`zone_change_signals`)."""
BATTLEFIELD_ZONES = ("bf", "tapped", "new", "atk", "blocking")
IN_PLAY_ZONES = (*BATTLEFIELD_ZONES, "struck", "done")
"""Every place of a kind a creature on the battlefield is in, but a blocked attacker's pair place
(`net.pairs`, `in_play_places`): between a double strike's hits (`struck`) and once it has dealt
its combat damage (`done`) an attacker is still on the battlefield, and still attacking."""
MADE_TOKEN: Mapping[str, Any] = {"name": "", "typeLine": "Token Creature", "types": ["Creature"], "rules": []}
"""What the net knows of a creature token a card makes with no kind of its own (`token:card:i`)."""
UNTARGETABLE = frozenset({"hexproof", "shroud"})
"""Keywords that keep another player's spells and abilities from targeting a permanent."""
TARGET_EFFECTS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "dealDamage",
                            "tapPermanent", "gainControlPermanent", "damageByPower", "installLoseAllAbilities"})
"""Effects on a targeted creature the net plays (`NetBuilder.expand_targets`)."""
UNKNOWN_KIND = "unlisted"
"""The kind of a creature on the battlefield that no list names (a card no deck shows): power 0,
its live power carried by the kind's boost."""
UNKNOWN_TOKEN = "unlistedToken"
"""The same for a token no card of the decks makes: dying, it goes nowhere (CR 111.7)."""
UNKNOWN_KINDS = (UNKNOWN_KIND, UNKNOWN_TOKEN)
SELF_PUMP_COPIES = 4
"""A creature's pump on itself is shared over its kind's creatures up to this many (and more)."""


def register_kind(net: PetriNet, side: str, kind: str, *, power: float, toughness: float,
                  keywords: Iterable[str] = (), card: str | None = None) -> str:
    """A creature kind: its tokens move through Untapped (`bf`), `tapped`, `new` (summoning
    sick), Attacking (`atk`, then `struck` between the two hits of double strike, `done` once it
    dealt damage), Blocking, and its DamageMarked place `dmg`."""
    net.kinds[(side, kind)] = {"power": float(power), "toughness": float(max(1.0, toughness)),
                               "keywords": merged_keywords(k for k in keywords if is_combat_keyword(k)),
                               "card": card or (None if kind in UNKNOWN_KINDS else kind),
                               "cardCopy": not kind.startswith("token:") and kind not in UNKNOWN_KINDS,
                               "token": kind.startswith("token:") or kind == UNKNOWN_TOKEN}
    for zone in ("bf", "tapped", "new", "atk", "struck", "done", "blocking", "dmg", *BONUS_ZONES):
        net.place(f"{zone}:{side}:{kind}", "combat" if zone not in {"bf", "tapped", "new"} else "card", side,
                  conserved=zone not in BONUS_ZONES)
    return kind


def in_play_places(net: PetriNet, side: str, kind: str) -> list[str]:
    """The places a creature of `kind` of `side`'s is in while it is on the battlefield: its
    kind's battlefield zones (`IN_PLAY_ZONES`) and the pair places it waits in once blocked
    (made with combat, `add_combat`)."""
    return [*(f"{zone}:{side}:{kind}" for zone in IN_PLAY_ZONES if zone == "bf" or f"{zone}:{side}:{kind}" in net.places),
            *sorted(pair for pair, held in net.pairs.items() if held == (side, kind))]


X_DECISION = "xValue"
"""The id of the decision that announces X as a spell is cast or an ability activated."""
IDLE_ZONES = ("bf", "tapped", "new")
BOUND_COUNTS = frozenset({"countPermanents", "countCards", "countPlayerCounters", "countOpponentCounters",
                          "integer", "add", "multiply", "subtract", "devotion"})
"""The kinds of a `bind` value read as a number (`_bindings`), not as objects."""
BIG_GUARD = 1e6
"""A bound no count reaches, for a guard's right side that may go below zero."""
MAX_CHOSEN = 10
"""The largest number a variant chooses when only its controller's counters bound it."""
MAX_X_PICKS = 6
"""The most cards a spell that moves X chosen cards is read moving (`_x_picks`)."""
MAX_X_VARIANTS = 128
"""The most casts read for a spell that moves X chosen cards (`_x_picks`)."""
MAX_MODE_SETS = 16
"""The most casts of several modes at once read for a spell of "choose one or more" (`modal_casts`)."""
SACRIFICE_ZONES = (*IDLE_ZONES, "atk", "done")
"""Where a creature may be sacrificed from: ready, tapped, just arrived, or attacking unblocked
(before or after its combat damage; it then deals none). A blocked or blocking creature is held by
its block pair, which the net does not undo."""
"""Where a creature out of combat is: ready, tapped, or arrived this turn."""

BONUS_ZONES = ("boost", "tough", "boostEot", "toughEot")
"""A kind's power and toughness bonuses: lasting (`boost`, `tough`: an Aura, counters, the live
difference the Engine shows) and until end of turn (`boostEot`, `toughEot`: a pump on itself)."""


def same_kind(net: PetriNet, side: str, card: Any, *, token: bool, stolen: bool, keywords: Iterable[str],
              power: float, toughness: float, pumped: bool = False) -> str | None:
    """A kind of `side` that is this node of the kind lattice: the same card, token or not,
    stolen or not, the same keywords, power and toughness (reached another way), pumped until end
    of turn or not (`pumped_kind`: a body that is its base kind's again in cleanup is no lasting
    one's, an Aura's)."""
    key = (card, token, stolen, frozenset(keywords), float(power), float(max(1.0, toughness)), pumped)
    for (q, other), info in net.kinds.items():
        if q == side and not info.get("blank") and \
                (info.get("card"), bool(info.get("token")), other.startswith("stolen:"),
                 info["keywords"], info["power"], info["toughness"], bool(info.get("pumped"))) == key:
            return other
    return None


def derive_kind(net: PetriNet, side: str, kind: str, added: Iterable[str], *, power: float, toughness: float) -> str:
    """The kind a creature of `kind` becomes with the keywords `added` (a grant, an Aura) and the
    body `power`/`toughness`: a node of the kind lattice, named `kind+added`. One body, one root
    card and one set of keywords make one kind, whatever order the keywords came in (an Aura on a
    creature that gained a keyword, a keyword gained by an enchanted one): an equal kind already
    made is that kind, its parents joined (`lineage`)."""
    info = net.kinds[(side, kind)]
    keywords = merged_keywords({*info["keywords"], *(k for k in added if is_combat_keyword(k))})
    parents = lineage(kind, info)
    root = parents[-1]
    other = same_kind(net, side, info.get("card"), token=bool(info.get("token")), stolen=kind.startswith("stolen:"),
                      keywords=keywords, power=power, toughness=toughness, pumped=bool(info.get("pumped")))
    if other is not None and other != kind:
        other_info = net.kinds[(side, other)]
        if other_info.get("parents"):
            # its parents, then this way's, the root last
            joined = (*other_info["parents"][:-1], *(k for k in parents if k not in other_info["parents"]))
            other_info["parents"] = (*joined, root) if joined[-1:] != (root,) else joined
        return other
    derived = register_kind(net, side, f"{kind}+{'+'.join(dict.fromkeys(added))}", power=power,
                            toughness=toughness, keywords=keywords, card=info.get("card"))
    net.kinds[(side, derived)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                      parents=parents)
    if info.get("pumped"):
        net.kinds[(side, derived)]["pumped"] = True  # still pumped until end of turn
    return derived


def pumped_kind(net: PetriNet, side: str, kind: str, pump: tuple[float, float]) -> str:
    """The kind one creature of `kind` is in while a +X/+Y until end of turn aimed at it alone
    lasts (CR 611.2c, 613.1: the effect is on that object, not on the other creatures of its
    kind): its body raised by the pump, the same keywords and card, its lasting bonuses read from
    the kinds it came from (`lineage`), and its base kind again in cleanup (`base`). Marked
    `pumped`: a further pump on it goes on this kind's bonus places, never on a kind of its own."""
    info = net.kinds[(side, kind)]
    name = f"{kind}+pump{pump[0]:+g}{pump[1]:+g}"
    if (side, name) not in net.kinds or not net.kinds[(side, name)].get("pumped"):
        register_kind(net, side, name, power=info["power"] + pump[0], toughness=info["toughness"] + pump[1],
                      keywords=info["keywords"], card=info.get("card"))
        net.kinds[(side, name)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                       parents=lineage(kind, info), base=info.get("base") or kind, pumped=True)
    return name


def counted_kind(net: PetriNet, side: str, kind: str, counters: int) -> str:
    """The kind of a creature of `kind` that entered with `counters` +1/+1 counters (as many as
    the colours spent to cast it), or with -`counters` -1/-1 counters when it is below 0 (persist):
    a kind of its own, its body the card's plus the counters. `uncounted` is `kind`."""
    name = f"{kind} [{counters}]"
    if (side, name) not in net.kinds:
        info = net.kinds[(side, kind)]
        register_kind(net, side, name, power=info["power"] + counters, toughness=info["toughness"] + counters,
                      keywords=info["keywords"], card=info.get("card"))
        net.kinds[(side, name)].update(cardCopy=info.get("cardCopy", False), token=info.get("token", False),
                                       counted=counters, uncounted=kind)
    return name


def _keyword_kind(net: PetriNet, side: str, kind: str, shown: Iterable[str]) -> str:
    """The kind a creature of `kind` is in when the Engine shows it with the keywords `shown`: the
    kind derived from it (a keyword grant, an Aura) whose keywords are the most of its own and the
    shown ones (`SHOWN_KEYWORDS`), without one it is not shown with; `kind` itself when none adds any."""
    info = net.kinds[(side, kind)]
    own, root = info["keywords"], lineage(kind, info)[-1]
    want = own | {k for k in shown if k in SHOWN_KEYWORDS}
    best, rank = kind, (True, len(own), -len(kind))
    for (q, other), other_info in net.kinds.items():
        # derived from the same card's kind, in either order (an Aura on a creature that gained a
        # keyword, a keyword gained by an enchanted one): the one derived from `kind` first
        if q != side or not own < other_info["keywords"] <= want or lineage(other, other_info)[-1] != root:
            continue
        candidate = (kind in lineage(other, other_info), len(other_info["keywords"]), -len(other))
        if candidate > rank or best == kind:
            best, rank = other, candidate
    return best


def lineage(kind: str, info: Mapping[str, Any]) -> tuple[str, ...]:
    """A kind and the kinds it was derived from (a keyword grant, an Aura with keywords): a
    derived creature keeps the bonuses of the kinds it came from, lasting and until end of turn,
    read in place."""
    return (kind, *info.get("parents", ()))


def _lasting(side: str, kind: str, info: Mapping[str, Any], zone: str) -> tuple[tuple[float, str, bool], ...]:
    """A kind's lasting bonus terms: its own place, then its parents' kept out of the relaxed
    bound (exact when fired; counting them in the bound made the proof search 6 times slower)."""
    return tuple((1.0, f"{zone}:{side}:{k}", k != kind) for k in lineage(kind, info))


def power_of(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """A kind's power: its body's, its side's anthem, its lasting bonuses and its end-of-turn
    bonuses, its own and its parents' (a pump before a keyword grant moved it to a derived kind
    stays on it: CR 611.2c, the effect follows the object)."""
    return Lin(float(info["power"]), ((1.0, f"anthem:{side}", False), *_lasting(side, kind, info, "boost"),
                                      *_lasting(side, kind, info, "boostEot")))


def toughness_of(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """A kind's toughness: its body's, plus its `tough` and `toughEot` places (the live bonus or
    malus the Engine shows, an Aura's toughness, a pump until end of turn)."""
    return Lin(float(info["toughness"]), (*_lasting(side, kind, info, "tough"), *_lasting(side, kind, info, "toughEot")),
               floor=0.0)


def toughness_left(side: str, kind: str, info: Mapping[str, Any]) -> Lin:
    """What damage a creature of a kind still needs to be lethal (CR 704.5g): its toughness less
    the damage marked on each creature of the kind (`dmgEach`: damage to each creature, CR 120.3,
    or what every creature of the kind had marked as the Engine showed it), its own kind's only:
    damage is on the object, and one that changes kind takes its share along as `dmg`
    (`marks_follow`), so a parent's `dmgEach` is the other creatures' left there. The kind's `dmg`
    is the damage on one creature only, on top of that."""
    toughness = toughness_of(side, kind, info)
    return Lin(toughness.const, (*toughness.terms, (-1.0, f"dmgEach:{side}:{kind}", False)), floor=0.0)


def carried_const(value: float) -> Lin:
    """A constant arc weight that may be negative (a malus added to a bonus place)."""
    return Lin(float(value), (), floor=-1e9)


def carried(place: str) -> Lin:
    """An arc weight that copies a bonus place's value, a malus included (no floor at 0)."""
    return Lin(0.0, ((1.0, place, False),), floor=-1e9)


def life_payable(side: str, amounts: Iterable[Expr]) -> list[Guard]:
    """A cost that pays life is paid only with that much life (CR 119.4: a player may pay life
    equal to their life total, not more; CR 601.2h): life, `startLife + lifeGained - lifeLost`,
    at least the total paid, as a guard on `lifeLost`. A payment that is no plain count (none here
    is) adds no guard."""
    paid = [a for a in amounts if isinstance(a, Lin)]
    if not paid:
        return []
    total = sum(a.const for a in paid)
    terms = tuple((-c, p, h) for a in paid for c, p, h in a.terms)
    return [Guard(f"lifeLost:{side}", "<=", Lin(-total, ((1.0, f"startLife:{side}", False),
                                                         (1.0, f"lifeGained:{side}", False), *terms),
                                                 floor=-BIG_GUARD))]


def defender_of(net: PetriNet, player: str) -> str:
    """Who a player's creatures attack: the next player (the opponent, with two)."""
    index = net.players.index(player)
    return net.players[(index + 1) % len(net.players)]


def _gains_life(keywords: Iterable[str]) -> bool:
    """Its damage adds to its controller's life: lifelink, or an Aura's lifegain on it."""
    return "lifelink" in keywords or LIFE_ON_DAMAGE in keywords


def _doom(net: PetriNet, q: str, kind: str, dealt: Expr, keywords: frozenset[str]) -> list[tuple[str, Expr]]:
    """The pending destruction a striker with `DESTROYS_DAMAGED` leaves the creature it deals
    damage to (none for no damage)."""
    if DESTROYS_DAMAGED not in keywords:
        return []
    return [(net.place(f"doom:{q}:{kind}", "rule", q), Least(const(1), dealt))]


def _strike_steps(keywords: frozenset[str]) -> tuple[str, ...]:
    if "doubleStrike" in keywords:
        return ("firstStrikeDamage", "combatDamage")
    if "firstStrike" in keywords:
        return ("firstStrikeDamage",)
    return ("combatDamage",)


def _can_block(attacker: Mapping[str, Any], blocker: Mapping[str, Any]) -> bool:
    if "unblockable" in attacker["keywords"] or "cantBlock" in blocker["keywords"]:
        return False
    if BLOCKS_ONLY_FLYERS in blocker["keywords"] and "flying" not in attacker["keywords"]:
        return False
    if protected_colors(attacker["keywords"]) & set(blocker.get("colors") or ()):
        return False  # protection from a colour of the blocker's (CR 702.16e)
    if "flying" in attacker["keywords"]:
        return bool({"flying", "reach"} & blocker["keywords"])
    return True


def block_requirements(net: PetriNet, p: str) -> list[Guard]:
    """The declare-blockers step of `p`'s combat ends only once each attacker that must be blocked
    if able is blocked, or no creature that could still block it is left (CR 509.1c): per such
    attacker kind, its unblocked attackers (`atk`) must be 0 while the defender's untapped
    creatures able to block it number one (two with menace) or more. For an attacker that all
    creatures able to block it must block (`ALL_MUST_BLOCK`), besides: once the kind is blocked
    (`blockedKind`), each untapped creature of the defender able to block it is 0 (it joins the
    block, `_add_helper`). `order` guards: they only put the blocks before the pass. A creature
    that blocks another attacker is no longer untapped there, so the defender may use its
    blockers elsewhere (a requirement the defender could still obey by blocking otherwise is not
    enforced: a sound subset)."""
    q = defender_of(net, p)
    big = 1e6
    out: list[Guard] = []
    for (side, a), info in net.kinds.items():
        if side != p or not MUST_BE_BLOCKED & info["keywords"] or "cantAttack" in info["keywords"]:
            continue
        menace = "menace" in info["keywords"]
        alone = "maxOneBlocker" in info["keywords"]
        if menace and alone:
            continue  # it can't be blocked
        able = [b for (side_b, b), binfo in net.kinds.items() if side_b == q and _can_block(info, binfo)]
        if not able:
            continue
        need = 2.0 if menace else 1.0
        out.append(Guard(f"atk:{p}:{a}", "<=", Lin(need * big, tuple((-big, f"bf:{q}:{b}", False) for b in able),
                                                   floor=0.0), ORDER))
        # every able creature joins the block: not when no more than one creature may block it
        # (`maxOneBlocker`, or given by a counter while its source is there, `one_if`)
        if ALL_MUST_BLOCK in info["keywords"] and not alone and \
                not any(keyword == "maxOneBlocker" for keyword, _ in net.counter_grants.get(p, [])):
            blocked = Lin(big, ((-big, f"blockedKind:{p}:{a}", False),), floor=0.0)
            out += [Guard(f"bf:{q}:{b}", "<=", blocked, ORDER) for b in able]
    return out


def shielded(net: PetriNet, amount: Expr, recipient: str, source: str, combat: bool) -> Expr:
    """Damage a source of `source`'s deals to player `recipient`, less what the recipient's
    prevention statics take off each damage (CR 615.7: "prevent N of that damage"), at least 0."""
    places = [place for place, combat_only in net.shields.get((recipient, source), []) if combat or not combat_only]
    if not places:
        return amount
    if not isinstance(amount, Lin):
        net.unclassified["replaceDamage:amountNotLinear"] += 1
        return amount
    return Lin(amount.const, (*amount.terms, *((-1.0, place, False) for place in places)), floor=max(0.0, amount.floor))


def add_combat(net: PetriNet) -> None:
    """Combat as tokens of creature kinds. For each kind: `attack` (Untapped -> Attacking,
    spending one of the attacks left, in the declare-attackers step); `hit` per damage step of the
    kind (an unblocked attacker adds its power to the defender's life lost; lifelink to its
    controller's life gained); per pair of an attacker kind and the blocker kinds that may block
    it, the defender's `block` (flying needs flying or reach, menace two blockers), the two
    strikes of a blocked pair (DamageMarked; trample sends the excess on, deathtouch makes any
    damage lethal) and `die` when DamageMarked reaches toughness (urgent, a state-based action).
    First strike and double strike hit in the first-strike damage step. Pumps until end of turn
    (`powerEot`) land with the first unblocked hit of the combat."""
    kinds = dict(net.kinds)
    for (p, a), info in kinds.items():
        if "cantAttack" in info["keywords"]:
            continue  # it can't attack (an Aura's "enchanted creature can't attack")
        if info.get("blank") and not info.get("mayAttack", True):
            # blanked by an attack trigger while its controller defends, until that turn ends: it
            # only blocks (its blocks and its death blocking are the attackers' kinds' moves)
            _add_blocking_deaths(net, p, a, info)
            continue
        q = defender_of(net, p)
        card = info["card"]
        power = power_of(p, a, info)
        net.add(Transition(
            f"attack:{p}:{a}", "attack", p, card, f"{p} attacks with {a}", batch=True,
            inputs=[(f"bf:{p}:{a}", const(1)), (f"attacks:{p}", const(1))],
            reads=[(phase_place(p, "declareAttackers"), const(1))],
            outputs=[(f"atk:{p}:{a}", const(1)), (f"attacked:{p}", const(1))],
        ))
        steps = _strike_steps(info["keywords"])
        lifelink = _gains_life(info["keywords"])
        for i, step in enumerate(steps):
            source = f"atk:{p}:{a}" if i == 0 else f"struck:{p}:{a}"
            target = f"struck:{p}:{a}" if i < len(steps) - 1 else f"done:{p}:{a}"
            net.add(Transition(
                f"hit:{p}:{a}:{step}", "hit", p, card, f"{a} hits {q} ({step})", batch=True,
                urgent=True, priority=1,
                inputs=[(source, const(1))], reads=[(phase_place(p, step), const(1))],
                outputs=[(target, const(1)), (_player_damage(info["keywords"], q), shielded(net, power, q, p, True)),
                         (f"unblockedHits:{p}", const(1)),
                         *([(f"lifeGained:{p}", power)] if lifelink else [])],
            ))
        blockers = [(b, binfo) for (side, b), binfo in kinds.items() if side == q and _can_block(info, binfo)]
        groups: list[tuple[tuple[str, ...], list[Mapping[str, Any]]]] = []
        alone = "maxOneBlocker" in info["keywords"]  # it can't be blocked by more than one creature
        # the same, given while the kind has a +1/+1 counter and the source is there: more than
        # one blocker only while the source is gone or the kind has no counter
        big = 1e6
        one_if = [Guard(net.place(f"ctr:{p}:{a}", "rule", p), "<=", Lin(big, tuple((-big, f"{z}:{p}:{source}", False)
                                                        for z in BATTLEFIELD_ZONES), floor=-1e9))
                  for keyword, source in net.counter_grants.get(p, []) if keyword == "maxOneBlocker"]
        if "menace" in info["keywords"] and alone:
            pass  # two blockers needed, one allowed: it can't be blocked
        elif "menace" in info["keywords"]:
            for x, (b1, i1) in enumerate(blockers):
                for b2, i2 in blockers[x:]:
                    groups.append(((b1, b2), [i1, i2]))
        else:
            groups = [((b,), [binfo]) for b, binfo in blockers]
        for names, infos in groups:
            _add_blocked_pair(net, p, a, info, q, names, infos, power, steps)
        for b, binfo in blockers if not alone else []:
            _add_helper(net, p, a, info, q, b, binfo, steps, one_if)
        if "trample" in info["keywords"] and blockers and not alone:
            _add_trample_over(net, p, a, info, q, [b for b, _ in blockers])
        _add_blocking_deaths(net, p, a, info)
    for p in net.players:
        q = defender_of(net, p)
        bonus = tokens(f"powerEot:{p}")
        net.add(Transition(
            f"hit:{p}:untilEndOfTurn", "hit", p, None, f"{p}'s pumps hit {q}", urgent=True, priority=1,
            inputs=[(f"powerEot:{p}", bonus)], reads=[(phase_place(p, "combatDamage"), const(1)),
                                                     (f"unblockedHits:{p}", const(1))],
            guards=[Guard(f"powerEot:{p}", ">=", const(1))], outputs=[(f"lifeLost:{q}", bonus)],
        ))
    for t in net.transitions.values():
        # a creature dying of its damage takes the -1/-1 counters it was dealt with it
        if t.kind == "die":
            for place, _ in list(t.inputs):
                if place.startswith("dmg:") and f"wilt:{place[4:]}" in net.places:
                    t.resets.append(f"wilt:{place[4:]}")


def _add_blocking_deaths(net: PetriNet, p: str, a: str, info: Mapping[str, Any]) -> None:
    """A blocker of kind `a` dying of the damage marked on it (`_deaths`)."""
    q = defender_of(net, p)
    for suffix, guards, damage in _deaths(p, a, info, f"blocking:{p}:{a}"):
        net.add(Transition(
            f"die:{p}:{a}:blocking{suffix}", "die", p, info["card"], f"{a} dies blocking", urgent=True, guards=guards,
            inputs=[(f"dmg:{p}:{a}", damage), (f"blocking:{p}:{a}", const(1)), *_dies(p)],
            # it absorbs no more damage from the attacker it blocked (a later damage step)
            outputs=[*_to_graveyard(p, info), (net.place(f"fallen:{q}:{p}:{a}", "combat", q), const(1))],
        ))


def _deaths(p: str, a: str, info: Mapping[str, Any], fellows: str) -> list[tuple[str, list[Guard], Expr]]:
    """The ways a creature of a kind dies of the damage marked on the kind: (id suffix, guards, the
    damage it takes away). Damage beyond lethal leaves with the creature (CR 704.5g, 120.6). The
    kind's damage is one place: the dying creature takes all of it, unless what is marked could
    kill a second creature of the kind in its situation (`fellows` counts them: two blockers of
    the kind, two blocked attackers), then it takes its toughness and leaves the rest."""
    toughness = toughness_left(p, a, info)
    marked = f"dmg:{p}:{a}"
    twice_less = Lin(2 * toughness.const - 1e-6, tuple((2 * c, place, h) for c, place, h in toughness.terms),
                     floor=-1e9)
    twice = Lin(2 * toughness.const, tuple((2 * c, place, h) for c, place, h in toughness.terms), floor=0.0)
    return [("", [Guard(marked, ">=", toughness), Guard(marked, "<=", twice_less)], tokens(marked)),
            ("#alone", [Guard(marked, ">=", twice), Guard(fellows, "<=", const(1))], tokens(marked)),
            ("#more", [Guard(marked, ">=", twice), Guard(fellows, ">=", const(2))], toughness)]


def _dies(side: str) -> list[tuple[str, Expr]]:
    return [(f"creatures:{side}", Least(const(1), tokens(f"creatures:{side}"))),
            (f"perms:{side}", Least(const(1), tokens(f"perms:{side}")))]


def _creatures_may_match(where: Any) -> bool:
    """Whether a filter may take a creature whose definition is not known: it names no card type
    other than Creature (a subtype, a color or a name can't be checked, so they may match)."""
    if not isinstance(where, Mapping):
        return True
    if where.get("kind") == "cardTypeContains":
        return where.get("value") == "Creature"
    if where.get("kind") == "and":
        return all(_creatures_may_match(o) for o in where.get("operands") or [])
    if where.get("kind") == "or":
        return any(_creatures_may_match(o) for o in where.get("operands") or [])
    return True


def _to_graveyard(side: str, info: Mapping[str, Any]) -> list[tuple[str, Expr]]:
    """A dying card adds to its owner's graveyard and to its card's copies there; an unlisted
    creature only to the count; a token to nothing (it ceases to exist, CR 111.7)."""
    if info.get("token"):
        return []
    out: list[tuple[str, Expr]] = [(f"gy:{side}", const(1))]
    if info["cardCopy"]:
        out.append((f"gy:{side}:{info['card']}", const(1)))
    return out


def _add_blocked_pair(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, names: tuple[str, ...],
                      infos: list[Mapping[str, Any]], power: Lin, steps: tuple[str, ...]) -> None:
    """A pair place `pair:p:a:q:b` (BlockedBy) holds the blocked attacker; `owedA` and `owedB`
    count the strikes still due in this combat."""
    label = "+".join(names)
    pair = net.place(f"pair:{p}:{a}:{q}:{label}", "combat", p)
    net.pairs[pair] = (p, a)
    owed_a = net.place(f"owedA:{p}:{a}:{q}:{label}", "combat", p)
    keywords = info["keywords"]
    first = infos[0]
    # lethal damage counts the damage already marked on the blocker (CR 702.2c, 702.19c)
    tough = toughness_left(q, names[0], first)
    lethal: Lin = const(1.0) if "deathtouch" in keywords else \
        Lin(tough.const, (*tough.terms, (-1.0, f"dmg:{q}:{names[0]}", False)), floor=0.0)
    inputs: list[tuple[str, Expr]] = [(f"atk:{p}:{a}", const(1))]
    outputs: list[tuple[str, Expr]] = [(pair, const(1)), (owed_a, const(len(steps))),
                                       (net.place(f"blockedKind:{p}:{a}", "combat", p), const(1))]
    for b, count in Counter(names).items():
        inputs.append((f"bf:{q}:{b}", const(count)))
        outputs.append((f"blocking:{q}:{b}", const(count)))
        outputs.append((net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p), const(count)))
    for b, binfo in zip(names, infos, strict=True):
        owed_b = net.place(f"owedB:{p}:{a}:{q}:{label}:{b}", "combat", q)
        outputs.append((owed_b, const(len(_strike_steps(binfo["keywords"])))))
    net.add(Transition(
        f"block:{p}:{a}:{q}:{label}", "block", q, net.kinds[(q, names[0])]["card"],
        f"{q} blocks {a} with {label}", batch=True,
        inputs=inputs, reads=[(phase_place(p, "declareBlockers"), const(1))], outputs=outputs,
    ))
    # the attacker's strikes: lethal damage to the first blocker, the excess to the player with trample
    if "deathtouch" in keywords:
        to_blocker: Expr = tough  # any damage is lethal: mark the toughness left
    else:
        to_blocker = Least(power, lethal) if "trample" in keywords else power
    strike_out: list[tuple[str, Expr]] = [(f"dmg:{q}:{names[0]}", to_blocker),
                                          *_doom(net, q, names[0], to_blocker, keywords),
                                          *_counter_damage(net, keywords, q, names[0], to_blocker)]
    if "trample" in keywords:
        # with trample, only what is left once every blocker has lethal damage goes to the player
        # (CR 702.19c): the blockers of the pair (two with menace) and the helpers that joined
        # (`helpTough`); unassigned, the lethal shares past the first blocker's are left out.
        # A blocker's share is its toughness less the damage marked on it, and nothing once it
        # died blocking (a blocker that died in the first-strike step, `fallen`), both as the
        # damage step began (`marked`, `gone`: taken by the passes into the damage steps, so a
        # strike never reads what its own step did). Per kind: a creature of the kind that died
        # blocking another attacker counts too
        shares: list[tuple[float, str, bool]] = []
        base = 0.0
        for b, count in Counter(names).items():
            binfo = infos[names.index(b)]
            unit = 1.0 if "deathtouch" in keywords else float(binfo["toughness"])
            base += count * unit
            shares.append((-unit, net.place(f"gone:{p}:{q}:{b}", "combat", p), False))
            if "deathtouch" not in keywords:
                shares += [(count * c, place, h) for c, place, h in toughness_left(q, b, binfo).terms]
                shares.append((-1.0, net.place(f"marked:{p}:{q}:{b}", "combat", p), False))
        excess = Lin(power.const - base, (*power.terms, *((-c, place, h) for c, place, h in shares),
                                   (-1.0, net.place(f"helpTough:{p}:{a}", "combat", p), False)),
                     floor=0.0)
        strike_out.append((_player_damage(keywords, q), shielded(net, excess, q, p, True)))
    if _gains_life(keywords):
        strike_out.append((f"lifeGained:{p}", power))
    # once its controller has assigned the damage among several blockers (CR 510.1c): all of
    # it to the pool the assigned blockers take from, ahead of the plain strike
    split_out: list[tuple[str, Expr]] = [(f"pool:{p}:{a}", power),
                                         *([(f"lifeGained:{p}", power)] if _gains_life(keywords) else [])]
    for i, step in enumerate(steps):
        # one strike per damage step (double strike: the first-strike step takes one of the two)
        due = [Guard(owed_a, ">=", const(len(steps) - i))]
        net.add(Transition(
            f"strike:{p}:{a}:{q}:{label}:{step}", "strike", p, info["card"], f"{a} strikes {label} ({step})",
            batch=True, urgent=True, priority=1, inputs=[(owed_a, const(1))], guards=list(due),
            reads=[(phase_place(p, step), const(1)), (pair, const(1))], outputs=list(strike_out),
        ))
        net.add(Transition(
            f"strike:{p}:{a}:{q}:{label}:{step}#split", "strike", p, info["card"],
            f"{a} strikes {label} and its helpers ({step})", batch=True, urgent=True, priority=2,
            inputs=[(owed_a, const(1)), (f"split:{p}:{a}", const(1))], guards=list(due),
            reads=[(phase_place(p, step), const(1)), (pair, const(1))], outputs=split_out,
        ))
    # the blockers' strikes on the attacker
    for b, binfo in zip(names, infos, strict=True):
        owed_b = f"owedB:{p}:{a}:{q}:{label}:{b}"
        dealt: Expr = toughness_of(p, a, info) if "deathtouch" in binfo["keywords"] else \
            power_of(q, b, binfo)
        b_steps = _strike_steps(binfo["keywords"])
        for i, step in enumerate(b_steps):
            net.add(Transition(
                f"strike:{q}:{b}:{p}:{a}:{label}:{step}", "strike", q, binfo["card"],
                f"{b} strikes {a} ({step})", batch=True, urgent=True, priority=1, inputs=[(owed_b, const(1))],
                guards=[Guard(owed_b, ">=", const(len(b_steps) - i))],
                reads=[(phase_place(p, step), const(1)), (f"blocking:{q}:{b}", const(1))],
                outputs=[(f"dmg:{p}:{a}", dealt), *_counter_damage(net, binfo["keywords"], p, a, dealt),
                         *([(f"lifeGained:{q}", dealt)] if _gains_life(binfo["keywords"]) else []),
                         *_doom(net, p, a, dealt, binfo["keywords"])],
            ))
    for suffix, guards, damage in _deaths(p, a, info, f"blockedKind:{p}:{a}"):
        net.add(Transition(
            f"die:{p}:{a}:{q}:{label}{suffix}", "die", p, info["card"], f"{a} dies blocked by {label}",
            urgent=True, guards=guards,
            # it leaves the kind's blocked attackers: the last one takes all the damage left
            inputs=[(f"dmg:{p}:{a}", damage), (pair, const(1)), *_dies(p),
                    (f"blockedKind:{p}:{a}", Least(const(1), tokens(f"blockedKind:{p}:{a}")))],
            outputs=_to_graveyard(p, info),
        ))


COMBAT_SCRATCH = ("owedA", "owedB", "owedH", "help", "helped", "helpTough", "firstB", "fallen", "gone",
                  "carried", "marked", "assigned", "takeLethal", "takeRest", "split", "pool", "blockedKind")
"""The combat bookkeeping places of an attacking player, dropped at the end of combat."""


def _add_helper(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, b: str,
                binfo: Mapping[str, Any], steps: tuple[str, ...], guards: Sequence[Guard] = ()) -> None:
    """A creature joining a block already made (CR 509.1a: any number of creatures may block one
    attacker), and the division of the attacker's damage among its blockers (CR 510.1c).

    One helper block per (attacker kind, blocker kind), not per group of blockers: it reads that
    the attacker kind is blocked, and the helper strikes the attacker like a first blocker. The
    attacker's controller divides the damage: once a helper joined, it may assign a blocker of
    the attacker kind lethal damage or the rest (`assign`, once per blocker of the kind blocking
    that attacker kind: in a pair, `firstB`, or helping, `help`). The search makes all of one
    combat's assignments in one move (`Mover.assignments`, CR 510.1c). An assignment makes the attacker's
    strike put all its damage in a pool, which the assigned blockers take, lethal first; damage
    left in the pool is lost, as if assigned beyond lethal to a blocker, or goes to the player
    with trample.
    Bounded approximation: blocks, assignments and the pool are per kind, so with two attackers of
    one kind blocked, an assignment may land on the other one; a blocker kind takes as many shares
    as creatures of the kind block the attacker kind (any attacker of the kind)."""
    share = const(1.0) if "deathtouch" in info["keywords"] else toughness_left(q, b, binfo)
    help_place = net.place(f"help:{p}:{a}:{q}:{b}", "combat", q)
    owed = net.place(f"owedH:{p}:{a}:{q}:{b}", "combat", q)
    pool = net.place(f"pool:{p}:{a}", "combat", p)
    split = net.place(f"split:{p}:{a}", "combat", p)
    assigned = net.place(f"assigned:{p}:{a}:{q}:{b}", "combat", p)
    first = net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p)
    net.add(Transition(
        f"block:{p}:{a}:{q}:{b}#help", "block", q, binfo["card"], f"{q} also blocks {a} with {b}",
        inputs=[(f"bf:{q}:{b}", const(1))], guards=list(guards),
        reads=[(phase_place(p, "declareBlockers"), const(1)), (f"blockedKind:{p}:{a}", const(1))],
        outputs=[(f"blocking:{q}:{b}", const(1)), (help_place, const(1)),
                 (net.place(f"helped:{p}:{a}", "combat", p), const(1)),
                 # the lethal damage the helper needs before any tramples over (CR 702.19c)
                 *([(net.place(f"helpTough:{p}:{a}", "combat", p), share)]
                   if "trample" in info["keywords"] else []),
                 (owed, const(len(_strike_steps(binfo["keywords"]))))],
    ))
    dealt: Expr = toughness_of(p, a, info) if "deathtouch" in binfo["keywords"] else power_of(q, b, binfo)
    h_steps = _strike_steps(binfo["keywords"])
    for i, step in enumerate(h_steps):
        net.add(Transition(
            f"strike:{q}:{b}:{p}:{a}:help:{step}", "strike", q, binfo["card"], f"{b} strikes {a} ({step})",
            batch=True, urgent=True, priority=1, inputs=[(owed, const(1))],
            # one strike per helper and damage step: the strikes of the later steps stay owed
            guards=[Guard(owed, ">=", Lin(1.0, ((len(h_steps) - i - 1.0, help_place, False),)))],
            reads=[(phase_place(p, step), const(1)), (help_place, const(1)), (f"blocking:{q}:{b}", const(1))],
            outputs=[(f"dmg:{p}:{a}", dealt), *([(f"lifeGained:{q}", dealt)] if _gains_life(binfo["keywords"]) else []),
                     *_doom(net, p, a, dealt, binfo["keywords"]), *_counter_damage(net, binfo["keywords"], p, a, dealt)],
        ))
    deathtouch = "deathtouch" in info["keywords"]
    # lethal damage counts the damage already marked (CR 702.19c, 510.1c), at least 1: the
    # toughness left (less the damage on each creature of the kind), and on one share of the
    # kind per damage step, less the kind's damage on one creature as the step began (`carried`,
    # a snapshot the passes into the damage steps take, spent by that share)
    left = toughness_left(q, b, binfo)
    carried = net.place(f"carried:{p}:{q}:{b}", "combat", p)
    lethal: Expr = const(1.0) if deathtouch else Lin(left.const, (*left.terms, (-1.0, carried, False)), floor=1.0)
    pooled = tokens(pool)
    for mode, priority, taken in (("lethal", 2, Least(pooled, lethal)), ("rest", 1, pooled)):
        spent = [(carried, tokens(carried))] if mode == "lethal" and not deathtouch else []
        # a share per damage step (`take...:step`): a double striker's second strike takes again
        # from the blockers still there, and goes over the ones its first strike killed
        takes = {step: net.place(f"take{mode.title()}:{p}:{a}:{q}:{b}:{step}", "combat", p) for step in steps}
        net.add(Transition(
            f"assign:{p}:{a}:{q}:{b}:{mode}", "assign", p, info["card"],
            f"{a} assigns {mode} damage to {b}",
            reads=[(phase_place(p, "declareBlockers"), const(1)), (f"helped:{p}:{a}", const(1)),
                   (f"blocking:{q}:{b}", const(1))],
            # one share per blocker of the kind blocking this attacker kind (two of a kind
            # blocking take two lethal shares); none for a kind that blocks another attacker
            guards=[Guard(assigned, "<=", Lin(-1.0, ((1.0, first, False), (1.0, help_place, False)),
                                              floor=-1.0))],
            outputs=[(assigned, const(1)), *((take, const(1)) for take in takes.values()),
                     (split, const(len(steps)))],
            provenance={"split": split},
        ))
        for step, take in takes.items():
            net.add(Transition(
                f"take:{p}:{a}:{q}:{b}:{mode}:{step}", "strike", p, info["card"],
                f"{b} takes {mode} damage from {a} ({step})",
                urgent=True, priority=priority, inputs=[(pool, taken), (take, const(1)), *spent],
                reads=[(phase_place(p, step), const(1)), (f"blocking:{q}:{b}", const(1))],
                guards=[Guard(pool, ">=", const(1))],
                outputs=[(f"dmg:{q}:{b}", left if deathtouch else taken),
                         *_counter_damage(net, info["keywords"], q, b,
                                          left if deathtouch else taken)],
            ))


def _add_trample_over(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, kinds: Sequence[str]) -> None:
    """With trample, the damage left in the pool once the assigned blockers took theirs goes to
    the player, after every take, lethal and rest alike; only once every blocker of the attacker
    was assigned a share (CR 702.19c: lethal damage to all its blockers first): per blocker kind,
    as many assignments as blockers of the kind in the pair (`firstB`) and helping (`help`)."""
    pool = f"pool:{p}:{a}"
    guards = [Guard(pool, ">=", const(1))]
    for b in dict.fromkeys(kinds):
        due = Lin(0.0, ((1.0, net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p), False),
                        (1.0, f"help:{p}:{a}:{q}:{b}", False)))
        guards.append(Guard(f"assigned:{p}:{a}:{q}:{b}", ">=", due))
    net.add(Transition(
        f"trample:{p}:{a}:{q}", "strike", p, info["card"], f"{a} tramples over its blockers", urgent=True,
        priority=0, inputs=[(pool, tokens(pool))], guards=guards,
        outputs=[(_player_damage(info["keywords"], q), shielded(net, tokens(pool), q, p, True))],
    ))


def _player_damage(keywords: Iterable[str], player: str) -> str:
    """Where a source's damage to a player goes: poison counters with infect (CR 702.90b), else
    life lost."""
    return f"poison:{player}" if "infect" in keywords else f"lifeLost:{player}"


def _counter_damage(net: PetriNet, keywords: Iterable[str], side: str, kind: str,
                    amount: Expr) -> list[tuple[str, Expr]]:
    """Damage dealt to a creature by a source with infect or wither: as -1/-1 counters (CR
    702.80, 702.90). It is marked (`dmg`) for the deaths of this combat, and counted in `wilt`,
    which turns into the kind's lasting counters when combat ends (`combat_pass_arcs`)."""
    if not COUNTER_DAMAGE & set(keywords):
        return []
    return [(net.place(f"wilt:{side}:{kind}", "combat", side), amount)]


APPROX_PREFIX = "approx"
"""The places a move that approximates the rules fills (`approxCounters`, `approxTargets`,
`mark_approximate`): a proof whose positions hold one rests on an approximation, and the
agent counts it (`net_adversary.proof_approximations`)."""


def mark_approximate(net: PetriNet, t: Transition, reason: str, note: str) -> Transition:
    """`t`, a move that approximates the rules: it fills `approx<reason>` (a count no rule reads,
    for a proof through it to be flagged) and says why in its provenance (`approximate`)."""
    place = net.place(f"{APPROX_PREFIX}{reason}", "rule", None, conserved=False)
    return replace(t, inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
                   outputs=[*t.outputs, (place, const(1))], provenance={**t.provenance, "approximate": note})


def lasting_counters(net: PetriNet) -> None:
    """At the end of combat, the -1/-1 counters dealt to another player's kind (`wilt`) last
    only while that kind has a single creature: the counters are per kind, so with more of them
    they would weaken creatures that were never dealt damage, in my favour, and a proof could
    rest on it. Then none last (the damage stays marked, to heal at cleanup), which leaves them
    stronger than they are, and `approxCounters` counts it for the bench to see. My own kinds
    take them in `combat_pass_arcs`: weakening mine too much only costs me proofs."""
    for (side, kind) in sorted(net.kinds):
        wilt = f"wilt:{side}:{kind}"
        if wilt not in net.places or side == "me":
            continue
        ending = [Guard(phase_place(p, "endCombat"), ">=", const(1)) for p in net.players
                  if phase_place(p, "endCombat") in net.places]
        if not ending:
            continue
        zones = [f"{z}:{side}:{kind}" for z in BATTLEFIELD_ZONES if f"{z}:{side}:{kind}" in net.places]
        if not zones:
            continue
        # how many of the kind are out: the first zone against the others
        rest = tuple((-1.0, z, False) for z in zones[1:])
        single = Guard(zones[0], "<=", Lin(1.0, rest, floor=-1e9))
        several = Guard(zones[0], ">=", Lin(2.0, rest, floor=-1e9))
        plus, minus = net.place(f"ctr:{side}:{kind}", "rule", side), net.place(f"mctr:{side}:{kind}", "rule", side)
        down = Lin(0.0, ((-1.0, wilt, False),), floor=-1e9)
        approx = net.place("approxCounters", "rule", None, conserved=False)
        for guard in ending:
            net.add(Transition(
                f"wilt:{side}:{kind}:lasts@{guard.place}", "combat", side, kind, f"{kind} keeps its -1/-1 counters",
                urgent=True, guards=[guard, Guard(wilt, ">=", const(1)), single],
                inputs=[(wilt, tokens(wilt)), (plus, Least(tokens(wilt), tokens(plus))),
                        (f"dmg:{side}:{kind}", Least(tokens(wilt), tokens(f"dmg:{side}:{kind}")))],
                outputs=[(f"boost:{side}:{kind}", down), (f"tough:{side}:{kind}", down),
                         (minus, Lin(0.0, ((1.0, wilt, False), (-1.0, plus, False)), floor=0.0))],
                provenance={"path": "counterDamage"}))
            net.add(Transition(
                f"wilt:{side}:{kind}:dropped@{guard.place}", "combat", side, kind,
                f"{kind}'s -1/-1 counters are not kept (several of its kind)",
                urgent=True, guards=[guard, Guard(wilt, ">=", const(1)), several],
                inputs=[(wilt, tokens(wilt))], outputs=[(approx, const(1))],
                provenance={"path": "counterDamage", "approx": "counters"}))


def combat_pass_arcs(net: PetriNet, t: Transition, player: str, step: str, nxt_step: str) -> None:
    """The control net's combat arcs: attacks left = creatures when attackers are declared (none
    after); at the end of combat attackers end tapped (untapped with vigilance), blockers untap,
    the strikes still owed are dropped."""
    if nxt_step == "declareAttackers":
        t.resets.append(f"attacks:{player}")
        t.outputs.append((f"attacks:{player}", tokens(f"creatures:{player}")))
    if step == "declareAttackers":
        t.resets.append(f"attacks:{player}")
    if step in ("declareBlockers", "firstStrikeDamage"):
        # as a damage step begins: the damage marked on each blocker kind a trampler's pair
        # reads, and how many of the kind died blocking (`_add_blocked_pair`); the damage one
        # lethal share of the kind does not need again (`_add_helper`)
        for (side, kind) in list(net.kinds):
            for snapshot, source in (("marked", f"dmg:{side}:{kind}"), ("carried", f"dmg:{side}:{kind}"),
                                     ("gone", f"fallen:{player}:{side}:{kind}")):
                place = f"{snapshot}:{player}:{side}:{kind}"
                if place in net.places:
                    t.resets.append(place)
                    t.outputs.append((place, tokens(source)))
    if step == "endCombat":
        for (side, kind) in list(net.kinds):
            wilt = f"wilt:{side}:{kind}"
            if wilt not in net.places or side != "me":
                continue  # the other players' kinds: `lasting_counters`
            # damage dealt as -1/-1 counters lasts: the kind's toughness and power go down by it
            # (no longer marked damage), and as many of its +1/+1 counters as there are new -1/-1
            # counters cancel out (CR 704.5q): the -1/-1 counters left are the rest
            plus, minus = net.place(f"ctr:{side}:{kind}", "rule", side), net.place(f"mctr:{side}:{kind}", "rule", side)
            down = Lin(0.0, ((-1.0, wilt, False),), floor=-1e9)
            t.inputs += [(plus, Least(tokens(wilt), tokens(plus))),
                         (f"dmg:{side}:{kind}", Least(tokens(wilt), tokens(f"dmg:{side}:{kind}")))]
            t.outputs += [(f"boost:{side}:{kind}", down), (f"tough:{side}:{kind}", down),
                          (minus, Lin(0.0, ((1.0, wilt, False), (-1.0, plus, False)), floor=0.0))]
            t.resets.append(wilt)
        for (side, kind), info in net.kinds.items():
            if side == player:
                rest = f"{'bf' if 'vigilance' in info['keywords'] else 'tapped'}:{side}:{kind}"
                for zone in ("atk", "struck", "done"):
                    t.transfers.append((f"{zone}:{side}:{kind}", rest))
            else:
                t.transfers.append((f"blocking:{side}:{kind}", f"bf:{side}:{kind}"))
        for place, (p, a) in net.pairs.items():
            if p == player:
                vigilant = "vigilance" in net.kinds[(p, a)]["keywords"]
                t.transfers.append((place, f"{'bf' if vigilant else 'tapped'}:{p}:{a}"))
        for place in list(net.places):
            if place.startswith(tuple(f"{prefix}:{player}:" for prefix in COMBAT_SCRATCH)):
                t.resets.append(place)
        t.resets.append(f"unblockedHits:{player}")


def add_draws(net: PetriNet, libraries: Mapping[str, Mapping[str, int]] | None = None) -> None:
    """A draw spends a draw request and a card of the library (by name when the library is known,
    all outcomes kept) and counts a card removed from it; with no card left, the request is a loss."""
    for player in net.players:
        common_in: list[tuple[str, Expr]] = [(f"drawReq:{player}", const(1)), (f"lib:{player}", const(1))]
        common_out: list[tuple[str, Expr]] = [(f"hand:{player}", const(1)), (f"libOut:{player}", const(1))]
        names = sorted((libraries or {}).get(player, {}))
        if names:
            for name in names:
                net.add(Transition(
                    f"draw:{player}:{name}", "draw", player, card=name, label=f"{player} draws {name}",
                    inputs=[*common_in, (f"lib:{player}:{name}", const(1))],
                    outputs=[*common_out, (f"hand:{player}:{name}", const(1))],
                ))
        else:
            net.add(Transition(f"draw:{player}", "draw", player, label=f"{player} draws",
                               inputs=common_in, outputs=common_out))


def add_end_of_game(net: PetriNet, *, zero_test_library: bool = False) -> None:
    """Loss thresholds (urgent, once), the `Alive` cascade and the `Victory` claim."""
    players = net.players
    n = len(players)
    for player in players:
        alive = [(f"Alive:{q}", Unless(f"Lost:{q}", const(1))) for q in players if q != player]
        not_lost = Guard(f"Lost:{player}", "<=", const(0))
        losses = {
            "life": [Guard(f"lifeLost:{player}", ">=",
                           Lin(0.0, ((1.0, f"startLife:{player}", False), (1.0, f"lifeGained:{player}", False)),
                               floor=1.0))],
            "poison": [Guard(f"poison:{player}", ">=", const(POISON))],
            "opponentWon": [Guard(f"wins:{q}", ">=", const(1)) for q in players if q != player][:1],
        }
        for reason, guards in losses.items():
            for i, guard in enumerate(guards):
                net.add(Transition(
                    f"lose:{player}:{reason}{'' if i == 0 else i}", "lose", player, label=f"{player} loses ({reason})",
                    guards=[guard, not_lost], resets=[f"Alive:{player}"],
                    outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
                ))
        for q in players:
            if q != player and len(players) > 2:
                net.add(Transition(
                    f"lose:{player}:wonBy:{q}", "lose", player, label=f"{player} loses ({q} won)",
                    guards=[Guard(f"wins:{q}", ">=", const(1)), not_lost], resets=[f"Alive:{player}"],
                    outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
                ))
        # an empty library: the growing counter, then a draw (or the zero test, to compare)
        deck_guard = (Guard(f"lib:{player}", "<=", const(0)) if zero_test_library
                      else Guard(f"libOut:{player}", ">=", tokens(f"libSize:{player}")))
        net.add(Transition(
            f"lose:{player}:library", "lose", player, label=f"{player} loses (draws from an empty library)",
            inputs=[(f"drawReq:{player}", const(1))], guards=[deck_guard, not_lost],
            resets=[f"Alive:{player}"], outputs=[(f"Lost:{player}", const(1)), *alive], max_fires=1, urgent=True,
        ))
        net.add(Transition(
            f"claim:{player}", "claim", player, label=f"{player} claims victory",
            inputs=[(f"Alive:{player}", const(n))], outputs=[(f"Victory:{player}", const(1))], max_fires=1,
        ))


def rules_net(players: Sequence[str], *, libraries: Mapping[str, Mapping[str, int]] | None = None,
              zero_test_library: bool = False) -> PetriNet:
    """The net of the rules alone: players' places, draws, combat, the end of the game. Card
    transitions are added next; the control net is added last (it reads the card places)."""
    net = PetriNet(players)
    for player in players:
        add_player_places(net, player)
    add_draws(net, libraries)
    add_end_of_game(net, zero_test_library=zero_test_library)
    return net


def initial_marking(net: PetriNet, *, active: str | None = None, step: str = "main1", life: int = 20,
                    library: int = 53, hand_limit: int = 7) -> dict[str, float]:
    """A plain marking for hand-built nets: every player alive at `life`, the phase token at
    `active`'s `step`, its land drop and attack unused."""
    active = active or net.players[0]
    marking: dict[str, float] = {}
    for player in net.players:
        marking.update({f"Alive:{player}": 1, f"startLife:{player}": life, f"libSize:{player}": library,
                        f"lib:{player}": library, f"handLimit:{player}": hand_limit})
        if f"startTotal:{player}" in net.places:
            marking[f"startTotal:{player}"] = life
    _set_phase(marking, net.players, active, step)
    marking[f"landDrops:{active}"] = 1
    return marking


def _set_phase(marking: dict[str, float], players: Sequence[str], active: str, step: str) -> None:
    marking[phase_place(active, step)] = 1
    if step in SORCERY_STEPS:
        marking[sorcery_window(active)] = 1
    if step in PRIORITY_STEPS:
        for q in players:
            marking[instant_window(q)] = 1


# -- from the Engine IR ----------------------------------------------------------------------------


PERMISSIONS = {"additionalLandPlay", "noMaximumHandSize", "playLandsFromGraveyard", "castingPermission",
               "modifyMaximumHandSize", "playCardsFromTopLibrary"}
PROHIBITIONS = {
    "prohibitCast": "cast", "castLimitPerTurn": "cast", "prohibitCastFromZones": "cast",
    "prohibitEnterBattlefieldFromZones": "enter", "prohibitUncastBattlefieldEntry": "enter",
    "prohibitActivation": "activate", "prohibitPlayerAction": "action", "prohibitDraw": "draw",
    "drawLimitPerTurn": "draw", "cantAttackSourceController": "attack", "doesNotUntap": "untap",
    "suppressTriggerCreation": "trigger", "replaceDraw": "draw",
}
COSTS = {"reduceCastingCost": "reducer", "reduceOwnGenericCastingCost": "reducer",
         "increaseOwnCastingCost": "tax", "minimumCastingMana": "tax", "additionalCastingCost": "tax",
         "attackTax": "tax", "modifyActivationCost": "tax"}
TIMING = {"grantFlashCasting", "castAsThoughFlash", "activateAsThoughInstant", "castOnlyAtSorceryTiming"}
def _object_sources(modifier: Mapping[str, Any]) -> str | None:
    """The kind of object whose activated abilities a `prohibitActivation` names
    (`abilities.sources`: "attachedPermanent" for an Aura's enchanted creature), or None when it
    names none (a player's activations)."""
    abilities = modifier.get("abilities")
    sources = abilities.get("sources") if isinstance(abilities, Mapping) else None
    return str(sources.get("kind")) if isinstance(sources, Mapping) and sources.get("kind") else None


CONTINUOUS = {"modifyPowerToughness"}
"""Not one of the four families, but read as a product: an anthem adds power while it stays."""


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition", card)
    return definition if isinstance(definition, Mapping) else card


def _main(deck: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    out = []
    for card in deck:
        if card.get("isSideboard") or str(card.get("section", "main")) in {"sideboard", "considering"}:
            continue
        definition = _definition(card)
        out += [definition] * max(1, int(card.get("quantity") or 1)) if "quantity" in card else [definition]
    return out


def _power(definition: Mapping[str, Any]) -> float:
    power = str(definition.get("power") or "")
    return float(power) if power.lstrip("-").isdigit() else 0.0


COLOR_LETTERS = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}


def _pips(cost: str, colors: Sequence[str]) -> int:
    """The mana symbols of `cost` ("{1}{B}{B}", "{B/G}") that are of one of `colors` (letters)."""
    return sum(1 for symbol in re.findall(r"\{([^}]*)\}", cost) if any(c in symbol.split("/") for c in colors))


def _chosen_color_amount(rule: Mapping[str, Any]) -> Any:
    """The amount of an "add X mana of any one colour" (`chooseColor` with an amount), or None."""
    from .cast_profile import _walk

    for node in _walk(rule.get("effects")):
        mana = node.get("mana") if node.get("kind") == "addMana" else None
        if isinstance(mana, Mapping) and mana.get("kind") == "chooseColor" and isinstance(mana.get("amount"), Mapping):
            return mana["amount"]
    return None


def _mana_added(rule: Mapping[str, Any]) -> list[tuple[str | None, Counter[str]]]:
    """The mana an ability's effects add, one entry per colour choice of a single "any colour"
    unit (with that colour), fixed units added up; none when it adds no mana."""
    from .cast_profile import _mana_units, _walk

    units: list[str] = []
    for node in _walk(rule.get("effects")):
        if node.get("kind") == "addMana":
            mana = node.get("mana")
            picks = [_mana_units(o) for o in mana.get("options") or []] \
                if isinstance(mana, Mapping) and mana.get("kind") == "chooseOne" else []
            if picks and all(len(p) == 1 and len(p[0]) == 1 for p in picks):
                units.append("".join(dict.fromkeys(p[0] for p in picks)))  # one of these colours
            else:
                units += _mana_units(mana) or ["C"]
    if not units:
        return []
    options = ["WUBRG" if u == "*" else u for u in units]
    choices: list[str | None] = list(options[0]) if len(options) == 1 and len(options[0]) > 1 else [None]
    out = []
    for choice in choices:
        added: Counter[str] = Counter()
        for unit in options:
            added[choice if choice else (unit if len(unit) == 1 else unit[0])] += 1
        out.append((choice, added))
    return out


def _split_faces(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The faces of a split card or a modal double-faced card, as the IR gives them (each with
    its name, type line, cost and rules); none for any other card."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "rulesMarker":
            faces = rule.get("splitFaces")
            if isinstance(faces, list):
                return [f for f in faces if isinstance(f, Mapping) and f.get("name")]
    return []


FUSED = " (fused)"
"""The suffix of a split card's fused spell: `<card> (fused)` (`_fused_definition`)."""


def _namespaced(node: Any, ids: Mapping[str, str]) -> Any:
    """`node` with every string equal to a decision id of `ids` renamed."""
    if isinstance(node, str):
        return ids.get(node, node)
    if isinstance(node, Mapping):
        return {key: _namespaced(value, ids) for key, value in node.items()}
    if isinstance(node, list):
        return [_namespaced(value, ids) for value in node]
    return node


def _fused_definition(definition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A split card whose halves all have fuse (CR 702.102), as the one spell its fused cast is:
    both halves' mana costs, and their rules in order, each half's decisions renamed
    `fuse<i>:<id>` so its targets stay its own (as the Engine does). A sorcery half makes it a
    sorcery (CR 702.102d). None for any other card."""
    faces = _split_faces(definition)
    if len(faces) < 2 or not all(any(
            isinstance(r, Mapping) and r.get("kind") == "keywordAbility"
            and (r.get("ability") or {}).get("kind") == "fuse" for r in face.get("rules") or []) for face in faces):
        return None
    rules: list[Any] = []
    for index, face in enumerate(faces):
        for rule in face.get("rules") or []:
            if not isinstance(rule, Mapping):
                continue
            ids = {str(d["id"]): f"fuse{index}:{d['id']}"
                   for d in (rule.get("declaration") or {}).get("decisions") or []
                   if isinstance(d, Mapping) and isinstance(d.get("id"), str)}
            rules.append(_namespaced(rule, ids))
    sorcery = any("Sorcery" in str(face.get("typeLine") or "") for face in faces)
    return {"name": f"{definition.get('name')}{FUSED}",
            "typeLine": "Sorcery" if sorcery else str(faces[0].get("typeLine") or "Instant"),
            "manaCost": "".join(str(face.get("manaCost") or "") for face in faces), "rules": rules,
            "fusedFrom": str(definition.get("name"))}


def _granted_abilities(definition: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], set[str]]]:
    """The activated abilities a card's spell grants a chosen target creature until end of turn,
    each with whose creature the target may be ("own", "foe": its candidates' controller; its
    controller activates the ability, CR 113.6)."""
    from .cast_profile import _walk

    found: list[tuple[Mapping[str, Any], set[str]]] = []
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        for position, effect in enumerate(rule.get("effects") or []):
            for node in _walk(effect):
                ability = node.get("ability") if node.get("kind") == "grantAbility" else None
                if isinstance(ability, Mapping) and ability.get("kind") == "activatedAbility" and \
                        (node.get("object") or {}).get("kind") == "chosenTarget" and node.get("duration"):
                    holders = _target_controllers(definition, f"rules[{index}].effects[{position}]") \
                        if node is effect else {"own"}
                    found.append((ability, holders))
    return found


def _granted_returns(definition: Mapping[str, Any]) -> list[tuple[str, str, bool]]:
    """The "when this creature dies, return it to the battlefield" triggers a card's spell grants
    a chosen target creature until end of turn (a `grantAbility` of a `permanentDied` trigger of
    its own whose one effect puts it onto the battlefield): (the effect's path, the target's
    decision id, whether it returns tapped)."""
    from .cast_profile import _walk

    found: list[tuple[str, str, bool]] = []
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        for position, effect in enumerate(rule.get("effects") or []):
            for node in _walk(effect):
                ability = node.get("ability") if node.get("kind") == "grantAbility" else None
                target = node.get("object") or {}
                if not isinstance(ability, Mapping) or ability.get("kind") != "triggeredAbility" or \
                        target.get("kind") != "chosenTarget" or not node.get("duration"):
                    continue
                event = ability.get("event") or {}
                effects = [e for e in ability.get("effects") or [] if isinstance(e, Mapping)]
                to = (effects[0].get("to") or {}) if len(effects) == 1 else {}
                if event.get("kind") == "permanentDied" and (event.get("object") or {}).get("kind") == "self" and \
                        isinstance(to, Mapping) and to.get("kind") == "battlefield":
                    found.append((f"rules[{index}].effects[{position}]", str(target.get("id")), bool(to.get("tapped"))))
    return found


def _back_face(definition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The back face of a transforming card, as a definition: its name, type line and body from
    the `transformFaces` marker, its rules those the IR marks active on face 1."""
    for rule in definition.get("rules") or []:
        faces = rule.get("transformFaces") if isinstance(rule, Mapping) and rule.get("kind") == "rulesMarker" else None
        if not isinstance(faces, list) or len(faces) < 2 or not isinstance(faces[1], Mapping) or not faces[1].get("name"):
            continue
        rules = [{key: value for key, value in r.items() if key != "activeFaceIndex"}
                 for r in definition.get("rules") or [] if isinstance(r, Mapping) and r.get("activeFaceIndex") == 1]
        return {**{key: faces[1].get(key) for key in ("name", "typeLine", "power", "toughness")},
                "manaCost": "", "rules": rules, "transformedFrom": definition.get("name")}
    return None


def _aura_granted_abilities(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The activated abilities an Aura's statics grant the permanent it enchants
    (`grantActivatedAbility` on `attachedPermanent`)."""
    out: list[Mapping[str, Any]] = []
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
            continue
        for modifier in rule.get("modifiers") or []:
            if isinstance(modifier, Mapping) and modifier.get("kind") == "grantActivatedAbility" and \
                    (modifier.get("objects") or {}).get("kind") == "attachedPermanent" and \
                    isinstance(modifier.get("ability"), Mapping):
                out.append(modifier["ability"])
    return out


def _is_type(definition: Mapping[str, Any], card_type: str) -> bool:
    return card_type in str(definition.get("typeLine", ""))


ANIMATED = "+creature"
"""The suffix of the kind a noncreature permanent is while it is a creature (`_animation`)."""


def _animation(definition: Mapping[str, Any]) -> tuple[int, float, float, frozenset[str]] | None:
    """A noncreature permanent's activated ability that makes it a creature until end of turn (an
    `addCardType` Creature on itself, its body from `setBasePowerToughness` on itself, the keywords
    it grants itself until end of turn): (the ability's rule index, power, toughness, keywords).
    None for a creature card, or a permanent with no such ability."""
    if _is_type(definition, "Creature"):
        return None
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "activatedAbility":
            continue
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)
                   and (e.get("object") or {}).get("kind") == "self"
                   and (e.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn"]
        if not any(e.get("kind") == "addCardType" and e.get("cardType") == "Creature" for e in effects):
            continue
        body = next((e for e in effects if e.get("kind") == "setBasePowerToughness"), None)
        values = [(body or {}).get(key) or {} for key in ("power", "toughness")]
        if any(v.get("kind") != "integer" for v in values):
            continue
        keywords = frozenset(str(e["keyword"]) for e in effects if e.get("kind") == "grantKeyword" and e.get("keyword"))
        return index, _number(values[0].get("value")), _number(values[1].get("value")), keywords
    return None


PERMANENT_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Land", "Planeswalker")
LAND_FILTER = {"kind": "cardTypeContains", "value": "Land"}


def _permanent_types(definition: Mapping[str, Any]) -> frozenset[str]:
    """The permanent card types its type line names (CR 110.4)."""
    return frozenset(t for t in PERMANENT_TYPES if _is_type(definition, t))


def _types_accept(types: frozenset[str], where: Any) -> bool | None:
    """Whether a permanent of card types `types` passes a filter's type tests: True or False
    when they settle it, None when other tests (a colour, a power, a name) decide."""
    from .walker import BASIC_TYPES

    if not isinstance(where, Mapping):
        return None
    kind = where.get("kind")
    if kind == "cardTypeContains":
        return str(where.get("value")) in types
    if kind == "subtypeContains" and where.get("value") in BASIC_TYPES:
        return None if "Land" in types else False  # a basic land type is a land's
    if kind == "not":
        inner = _types_accept(types, where.get("operand"))
        return None if inner is None else not inner
    if kind in {"and", "or"}:
        found = [_types_accept(types, w) for w in where.get("operands") or []]
        settled, unsettled = (False, True) if kind == "and" else (True, False)
        if settled in found:
            return settled
        return unsettled if found and all(r is unsettled for r in found) else None
    return None


def _keyword_abilities(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Keyword abilities of the front face (a single ability or a group)."""
    found: list[Mapping[str, Any]] = []
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("activeFaceIndex", 0) not in (0, None):
            continue
        if rule.get("kind") == "keywordAbility" and isinstance(rule.get("ability"), Mapping):
            found.append(rule["ability"])
        elif rule.get("kind") == "keywordAbilityGroup":
            found += [a for a in rule.get("abilities") or [] if isinstance(a, Mapping)]
    return found


def _destroys_damaged(rule: Any) -> bool:
    """"Whenever this deals combat damage to a creature, destroy that creature": a trigger on
    its own combat damage to a creature whose only effect destroys the creature it hit."""
    if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
        return False
    event, effects = rule.get("event") or {}, rule.get("effects") or []
    return event.get("kind") == "damageDealtBySource" and (event.get("source") or {}).get("kind") == "self" \
        and bool(event.get("combatOnly")) and "Creature" in json.dumps((event.get("recipient") or {}).get("where")) \
        and bool(effects) and all(isinstance(e, Mapping) and e.get("kind") == "destroyPermanent"
                                  and (e.get("permanent") or {}).get("kind") == "triggeringPermanent" for e in effects)


def _block_event(item: Any) -> tuple[str, Any, bool] | None:
    """A block event of this permanent's own (an `eventPattern` of the lemma "block" whose subject
    is the permanent itself): ("blockedBy", filter, once) for "whenever this becomes blocked by a
    creature" (one event per blocker, CR 509.3d; `once` for "by one or more"), ("blocks",
    filter, once) for "whenever this blocks (a creature)"; the filter is on the other creature.
    "Whenever this becomes blocked" (`permanentBecameBlocked` of itself, CR 509.3c: once, however
    many creatures block it) is ("blockedBy", None, True). None for another event."""
    if isinstance(item, Mapping) and item.get("kind") == "permanentBecameBlocked" and \
            (item.get("object") or {}).get("kind") == "self" and not item.get("where"):
        return "blockedBy", None, True
    if not isinstance(item, Mapping) or item.get("kind") != "eventPattern" or item.get("lemma") != "block":
        return None
    subject, counterpart = item.get("subject") or {}, item.get("counterpart") or {}
    if (subject.get("object") or {}).get("kind") != "self":
        return None
    if subject.get("role") == "attacker" and counterpart.get("role") == "blocker":
        return "blockedBy", counterpart.get("where"), bool(counterpart.get("oneOrMore"))
    if subject.get("role") == "blocker" and counterpart.get("role") in {None, "attacker"}:
        return "blocks", counterpart.get("where"), True
    return None


def _counterpart_as_player(node: Any, parent: Any = None) -> bool:
    """Whether every `combatCounterpart` in the effects is read for its player only ("that
    creature's controller"): the net does not name the creature."""
    if isinstance(node, Mapping):
        if node.get("kind") == "combatCounterpart":
            return isinstance(parent, Mapping) and parent.get("kind") in {"controllerOf", "ownerOf"}
        return all(_counterpart_as_player(v, node) for v in node.values())
    if isinstance(node, list):
        return all(_counterpart_as_player(v, parent) for v in node)
    return True


CARD_TYPES = frozenset({"Artifact", "Battle", "Creature", "Enchantment", "Instant", "Kindred", "Land",
                        "Planeswalker", "Sorcery", "Tribal"})
"""The card types (CR 300.1, Tribal the old name of Kindred)."""


def _card_types(definition: Mapping[str, Any]) -> set[str]:
    """The card types its type line names (before the dash: supertypes and subtypes left out)."""
    line = re.split(r"\s[\u2014-]\s", str(definition.get("typeLine") or ""), maxsplit=1)[0]
    return {"Kindred" if word == "Tribal" else word for word in line.split() if word in CARD_TYPES}


def _own_grant(modifier: Any) -> bool:
    """A static's grant of a combat keyword to its own permanent ("this creature has flying")."""
    return isinstance(modifier, Mapping) and modifier.get("kind") == "grantKeyword" and \
        (modifier.get("objects") or {}).get("kind") == "self" and \
        GRANTED.get(str(modifier.get("keyword")), str(modifier.get("keyword"))) in COMBAT_KEYWORDS


def _keywords(definition: Mapping[str, Any]) -> set[str]:
    """Its keyword abilities, and the combat keywords a static of its own gives itself."""
    found = {str(a.get("kind")) for a in _keyword_abilities(definition)}
    # printed protection from fixed colours (CR 702.16)
    found |= {k for a in _keyword_abilities(definition) for k in _protection_choices(a) or []}
    if any(_destroys_damaged(rule) for rule in definition.get("rules") or []):
        found.add(DESTROYS_DAMAGED)
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility" and not rule.get("condition") and \
                rule.get("activeFaceIndex", 0) in (0, None) and \
                (rule.get("activeWhile") or {}).get("kind", "inZone") == "inZone" and \
                ((rule.get("activeWhile") or {}).get("zone") or {}).get("kind", "battlefield") == "battlefield":
            found |= {GRANTED.get(str(m.get("keyword")), str(m.get("keyword"))) for m in rule.get("modifiers") or []
                      if isinstance(m, Mapping) and m.get("kind") == "grantKeyword"
                      and (m.get("objects") or {}).get("kind") == "self"
                      and GRANTED.get(str(m.get("keyword")), str(m.get("keyword"))) in COMBAT_KEYWORDS}
        if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility" and \
                rule.get("activeFaceIndex", 0) in (0, None) and not rule.get("condition") and \
                any(_blocks_only_flyers(m) and (m.get("blockers") or {}).get("kind") == "self"
                    for m in rule.get("modifiers") or [] if isinstance(m, Mapping)):
            found.add(BLOCKS_ONLY_FLYERS)
    return found


def _smaller_cant_block(modifier: Mapping[str, Any]) -> bool:
    """A `blockRestriction` on its own creature whose blockers are the creatures with power less
    than its power ("creatures with power less than this creature's power can't block it")."""
    from .cast_profile import _walk

    if modifier.get("kind") != "blockRestriction" or (modifier.get("attackers") or {}).get("kind") != "self":
        return False
    return any(node.get("kind") == "compare" and node.get("operator") == "<"
               and (node.get("left") or {}).get("kind") == "powerOf"
               and ((node.get("left") or {}).get("object") or {}).get("kind") == "candidate"
               and (node.get("right") or {}).get("kind") == "powerOf"
               and ((node.get("right") or {}).get("object") or {}).get("kind") == "self"
               for node in _walk((modifier.get("blockers") or {}).get("where")))


def _blocks_only_flyers(modifier: Mapping[str, Any]) -> bool:
    """A `blockRestriction` that forbids blocking creatures without flying."""
    from .cast_profile import _walk

    attackers = (modifier.get("attackers") or {}).get("where")
    return modifier.get("kind") == "blockRestriction" and any(
        node.get("kind") == "not" and (node.get("operand") or {}).get("kind") == "hasKeyword"
        and (node.get("operand") or {}).get("value") == "flying" for node in _walk(attackers))


def _counter_grant(modifier: Mapping[str, Any]) -> bool:
    """A grant to its controller's creatures with a +1/+1 counter on them."""
    from .cast_profile import _walk

    objects = modifier.get("objects") or {}
    return objects.get("kind") == "permanents" and (objects.get("controller") or {}).get("kind") == "controllerOf" and \
        any(node.get("kind") == "hasCounter" and node.get("counter") == "+1/+1" for node in _walk(objects.get("where")))


def _toughness(definition: Mapping[str, Any]) -> float:
    toughness = str(definition.get("toughness") or "")
    return float(toughness) if toughness.lstrip("-").isdigit() else max(1.0, _power(definition))


GRAVEYARD_CASTS = {"flashback": "exile", "escape": "exile", "jumpStart": "exile", "retrace": "graveyard",
                   "graveyardCastWithDiscard": "graveyard"}
"""Keywords that cast a card from its owner's graveyard, and where the spell goes after."""


def _arc_difference(arcs: Sequence[tuple[str, Expr]], base: Sequence[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
    """The arcs of a variant that its base move does not have (one for one, by place)."""
    left = [p for p, _ in base]
    out = []
    for place, weight in arcs:
        if place in left:
            left.remove(place)
        else:
            out.append((place, weight))
    return out


def _copies_for_each_target(rule: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    """The `forEachOtherTarget` alternatives of a trigger's one `copyStackItem` (one copy per other
    object the spell could target), or None."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if len(effects) != 1 or effects[0].get("kind") != "copyStackItem":
        return None
    each = effects[0].get("forEachOtherTarget")
    alternatives = [a for a in (each or {}).get("anyOf") or [] if isinstance(a, Mapping)] \
        if isinstance(each, Mapping) else []
    return alternatives if alternatives and all(a.get("kind") == "permanents" for a in alternatives) else None


def _spell_target_sides(definition: Mapping[str, Any], caster: str) -> set[str]:
    """Whose creatures a spell's target may be (its `chooseTargets` candidates' controller)."""
    for rule in definition.get("rules") or []:
        for decision in ((rule.get("declaration") or {}).get("decisions") or []) if isinstance(rule, Mapping) else []:
            if isinstance(decision, Mapping) and decision.get("kind") == "chooseTargets":
                controller = (decision.get("candidates") or {}).get("controller")
                if not isinstance(controller, Mapping):
                    return {caster, _other(caster)}
                if controller.get("kind") in {"opponent", "opponentsOf"}:
                    return {_other(caster)}
                return {caster} if _controller_of_self(controller) else {caster, _other(caster)}
    return {caster, _other(caster)}


def _no_op(t: Transition) -> bool:
    """Whether firing `t` leaves every marking as it was: constant inputs and outputs that add up
    to the same tokens per place, nothing else moved."""
    if t.transfers or t.resets or t.max_fires is not None:
        return False
    taken, given = _summed(t.inputs), _summed(t.outputs)
    if any(w.constant() is None for _, w in (*taken, *given)):
        return False
    return {p: w.constant() for p, w in taken if w.constant()} == {p: w.constant() for p, w in given if w.constant()}


def _target_zones(variants: Sequence[Transition], base: Transition, q: str, kind: str,
                  pairs: Mapping[str, tuple[str, str]] | None = None) -> list[str]:
    """The battlefield places of the target `q:kind` that the variants of a move take or read, a
    blocked attacker's pair places (`pairs`, `PetriNet.pairs`) included."""
    present = {f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES} | \
        {pair for pair, attacker in (pairs or {}).items() if attacker == (q, kind)}
    return sorted({p for t in variants for p, _ in (*_arc_difference(t.inputs, base.inputs),
                                                     *_arc_difference(t.reads, base.reads)) if p in present})


def _zone_suffix(place: str, pairs: Mapping[str, tuple[str, str]]) -> str:
    """The id suffix of a move on a target found at `place`: none on the battlefield, else its
    zone, or the blockers of a blocked attacker's pair."""
    if place.startswith("bf:"):
        return ""
    return f"@blocked:{place.split(':', 3)[3]}" if place in pairs else f"@{place.split(':', 1)[0]}"


def _card_move_place(place: str, side: str, card: str) -> bool:
    """A place an instant's or sorcery's cast moves its own card through, not an effect of it: the
    spell count (storm), the zone it goes to and its card's place there."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name == card or name.startswith(card + "+") or not name and zone in {"gy", "exile", "adventure"}


def _guard_difference(guards: Sequence[Guard], base: Sequence[Guard]) -> list[Guard]:
    left = list(base)
    out = []
    for g in guards:
        if g in left:
            left.remove(g)
        else:
            out.append(g)
    return out


def _own_place(place: str, side: str, card: str) -> bool:
    """A place of the move's own card (its zone, its counts, storm): what still happens when the
    move fizzles (CR 608.2b): a permanent enters, an instant goes to the graveyard."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name in {"", card} or bool(card) and name.startswith(card + "+")


class NetBuilder:
    """Compiles two decklists (with their Engine `rules`) into a `PetriNet`, through the v1 graph."""

    def __init__(self, deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = (),
                 *, zero_test_library: bool = False,
                 seed_kinds: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
                 known_depth: int = 0) -> None:
        self.seed_kinds = dict(seed_kinds or {})
        self.known_depth = min(KNOWN_DEPTH_CAP, max(KNOWN_DEPTH, known_depth))
        """How many cards on top of a library the net keeps known in order (`known_library_order`)."""
        self.target_bases: dict[str, Transition] = {}
        self.holdable: set[tuple[str, str, int]] = set()
        """Activated abilities paid with mana alone whose effects take nothing and pick nothing:
        the ones `held_activations` may leave waiting on the stack."""
        self.enter_targets: set[str] = set()
        """Creature kinds a previous build derived (`build_petri_net`): registered before any move
        is expanded, so a move that enumerates kinds sees every one, whatever order made them."""
        from .cast_profile import _walk
        from .game_pieces import game_piece, inline_tokens, named_tokens
        from .graph import build_effect_graph

        given = {"me": _main(deck_a), "opponent": _main(deck_b)}
        # a token given with the lists (one in play): a kind of its own, in no library
        tokens = {side: [d for d in deck if d.get("isToken")] for side, deck in given.items()}
        self.decks = {side: [d for d in deck if not d.get("isToken")] for side, deck in given.items()}
        self.definitions: dict[str, dict[str, Mapping[str, Any]]] = {
            side: {str(d.get("name", "")): d for d in deck} for side, deck in self.decks.items()
        }
        # the predefined tokens the cards make (a Clue, a Treasure): their abilities are walked
        # like a card's; they are in no list, cast from no hand, and go to no graveyard
        self.pieces: dict[str, set[str]] = {side: set() for side in self.decks}
        for side, deck in self.decks.items():
            for definition in deck:
                for token, controller in named_tokens(definition.get("rules")):
                    mine = isinstance(controller, Mapping) and controller.get("kind") == "controllerOf" \
                        and (controller.get("object") or {}).get("kind") == "self"
                    for owner in [side] if mine else list(self.decks):
                        piece = game_piece(token)
                        if piece is not None and token not in self.definitions[owner]:
                            self.definitions[owner][token] = piece
                            self.pieces[owner].add(token)
        # the tokens a card describes inline (a 1/1 Saproling): a kind named as the Engine names
        # it, the same for every card that makes that token; a token of the same name and other
        # stats keeps a kind of its own maker's (`token:card:index`)
        self.token_kinds: dict[tuple[str, str], str] = {}
        """(owner, the IR token as JSON) to the name of its kind."""
        for side, deck in self.decks.items():
            for definition in deck:
                for token_definition, controller, spec in inline_tokens(definition.get("rules")):
                    mine = not isinstance(controller, Mapping) or controller.get("kind") == "controllerOf" \
                        and (controller.get("object") or {}).get("kind") == "self"
                    name = str(token_definition["name"])
                    for owner in [side] if mine else [s for s in self.decks if s != side]:
                        known = self.definitions[owner].get(name)
                        if known is None:
                            self.definitions[owner][name] = token_definition
                            self.pieces[owner].add(name)
                        elif known != token_definition:
                            continue
                        self.token_kinds[(owner, _token_key(spec))] = name
        # tokens given in play: a kind of their own, unless a card makes a token of that name (its
        # kind, which the reader reads them in)
        for side in self.decks:
            for in_play in tokens[side]:
                name = str(in_play.get("name", ""))
                if name and name not in self.definitions[side]:
                    self.definitions[side][name] = in_play
                    self.pieces[side].add(name)
        # an adventurer's Adventure (CR 715): a spell of its own, walked like a card, cast from
        # the hand with the card, which goes to exile "on an adventure" and may then be cast from there
        self.adventures: dict[str, dict[str, str]] = {side: {} for side in self.decks}
        """Per side, the Adventure's name to its card's name."""
        # a split card or a modal double-faced card (CR 709, 712): each face its own spell or land,
        # with its own rules, cast or played from the hand as the card
        self.faces: dict[str, dict[str, str]] = {side: {} for side in self.decks}
        """Per side, every face's name (an Adventure's included) to its card's name."""
        for side, deck in self.decks.items():
            for definition in deck:
                for face in _split_faces(definition):
                    face_name = str(face["name"])
                    if face_name not in self.definitions[side]:
                        self.definitions[side][face_name] = {
                            **{key: face.get(key) for key in ("name", "typeLine", "manaCost", "power", "toughness")},
                            "rules": list(face.get("rules") or [])}
                        self.faces[side][face_name] = str(definition.get("name"))
                fused = _fused_definition(definition)
                if fused is not None and str(fused["name"]) not in self.definitions[side]:
                    # fuse (CR 702.102): both halves cast from the hand as one spell, a face of
                    # its own cast as the card (`face_play`)
                    self.definitions[side][str(fused["name"])] = fused
                    self.faces[side][str(fused["name"])] = str(definition.get("name"))
                for rule in definition.get("rules") or []:
                    spell = rule.get("spell") if isinstance(rule, Mapping) and rule.get("kind") == "adventureSpell" else None
                    if not isinstance(spell, Mapping) or not spell.get("name"):
                        continue
                    adventure = str(spell["name"])
                    if adventure in self.definitions[side]:
                        continue
                    self.definitions[side][adventure] = {
                        "name": adventure, "typeLine": spell.get("typeLine") or "Sorcery — Adventure",
                        "manaCost": spell.get("manaCost") or "", "rules": list(spell.get("rules") or [])}
                    self.adventures[side][adventure] = self.faces[side][adventure] = str(definition.get("name"))
                    # the card itself is its front face (the creature): its type line and cost
                    self.definitions[side][str(definition.get("name"))] = {
                        **definition, "typeLine": str(definition.get("typeLine") or "").split(" // ")[0],
                        "manaCost": str(definition.get("manaCost") or "").split(" // ")[0]}
        # an activated ability a spell grants a creature until end of turn: walked as a piece of its
        # own (`Card:granted:n`), whose activation `granted_abilities` moves onto the creature
        self.sweep_filters: dict[str, Any] = {}
        self.swept_kinds: list[tuple[str, str]] = []  # the kinds a sweep reaches (`sweeps`, `sweep_fates`)
        self.smaller_cant_block: set[tuple[str, str]] = set()
        """(side, card): a creature that creatures with less power can't block."""
        self.shrunk: set[tuple[str, str]] = set()
        """Kinds an end-of-turn shrink on each creature of a filter reaches (`_team_pump`)."""
        self.zero_dies_done: set[tuple[str, str]] = set()
        self._only_mode: tuple[str, frozenset[str]] | None = None
        """While a spell of several modes is cast for some of its modes: its decision and the modes."""
        self._kicked = False
        """While the cast with its kicker paid is built: its effects are the kicked branch's."""
        self.cast_filters: dict[str, Any] = {}
        """Per spell-cast trigger place: the filter of the spells it watches (`cast_signal`)."""
        self.target_cast_triggers: list[tuple[str, str, list[str], Mapping[str, Any], Mapping[str, Any]]] = []
        """Spell-cast triggers on a spell that targets only their creature: (side, card, the casters'
        sides, the event, the rule) (`copies_for_each_target`)."""
        self.stack_copies: dict[str, tuple[str, str, Any, bool]] = {}
        """Per copy trigger place (`trig:{side}:{card}:copy{i}`): its side, its card, the filter of
        the spells it may copy, and whether the copy may choose new targets (`copy_stack_items`)."""
        self.dies_returns: dict[tuple[str, str], list[tuple[str, bool]]] = defaultdict(list)
        """Per creature kind: the flags of a dies-return trigger granted to it, and whether it
        returns tapped (`granted_returns`)."""
        self.each_destroys: dict[str, tuple[tuple[str, ...], Any, str | None]] = {}
        self.owed_picks: dict[str, tuple[Mapping[str, Any], str, str, str]] = {}
        """Each pick a move of mine leaves the other player to make among their own cards (its
        `owed:` place): (the `moves` edge, its source zone, its target, the card whose move it is)."""
        """Per pending `eachDestroy:` place: the sides, the filter, and the mode it belongs to."""
        self.untargetable: list[tuple[str, str, Any, str | None]] = []
        """(side, presence place, filter, source left out) of each "...you control have hexproof"."""
        """A pending damage to each creature place -> the IR filter of the creatures it hits."""
        self.lent: dict[str, dict[str, list[str]]] = {side: defaultdict(list) for side in self.decks}
        """Per side holding the creature, a card's name to its granted abilities' pieces."""
        self.lent_by: dict[tuple[str, str], str] = {}
        """(holding side, card) -> the side that casts the card."""
        for side, deck in self.decks.items():
            for definition in deck:
                for ability, holders in _granted_abilities(definition):
                    for holder in sorted(side if h == "own" else _other(side) for h in holders):
                        name = str(definition.get("name"))
                        lent = f"{name}:granted:{len(self.lent[holder][name])}"
                        self.lent[holder][name].append(lent)
                        self.lent_by[(holder, name)] = side
                        self.definitions[holder][lent] = {"name": lent, "typeLine": "Ability", "manaCost": "",
                                                          "rules": [ability]}
                        self.pieces[holder].add(lent)
        # an activated ability an Aura grants the creature it enchants (CR 613.1f): walked as a
        # piece of each side, whose creature it may enchant (its controller activates it)
        self.aura_lent: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        self.enchanted_lands: dict[tuple[str, str], str] = {}
        """(side, `land+Aura`) -> the land's name: a land an Aura is on (`land_attach_variants`)."""
        """Per Aura (side, name), the pieces of the abilities it grants: (creature's side, piece)."""
        for side, deck in self.decks.items():
            for definition in deck:
                name = str(definition.get("name", ""))
                if (side, name) in self.aura_lent or "Aura" not in str(definition.get("typeLine") or ""):
                    continue
                for ability in _aura_granted_abilities(definition):
                    index = len(self.aura_lent[(side, name)]) // len(self.decks)
                    for q in self.decks:
                        lent_piece = f"{name}:aura:{index}"
                        self.definitions[q].setdefault(lent_piece, {"name": lent_piece, "typeLine": "Ability",
                                                                    "manaCost": "", "rules": [ability]})
                        self.pieces[q].add(lent_piece)
                        self.aura_lent[(side, name)].append((q, lent_piece))
        # the other side's creatures a side's cards can take control of: walked as that side's too
        # (pieces, with no kind of their own), so a stolen creature's triggers are its new
        # controller's (the stolen kind keeps the card's name)
        self.borrowed: dict[str, set[str]] = {side: set() for side in self.decks}
        for side, deck in self.decks.items():
            if not any(node.get("kind") == "gainControlPermanent" for d in deck for node in _walk(d.get("rules"))):
                continue
            for theirs in self.decks["opponent" if side == "me" else "me"]:
                name = str(theirs.get("name", ""))
                if _is_type(theirs, "Creature") and name and name not in self.definitions[side]:
                    self.definitions[side][name] = theirs
                    self.pieces[side].add(name)
                    self.borrowed[side].add(name)
        # a transforming card's back face (CR 712): a kind of its own with that face's rules, which a
        # transformed permanent is read in; in no list, cast from no hand
        for side, deck in self.decks.items():
            for definition in deck:
                back = _back_face(definition)
                if back is not None and str(back["name"]) not in self.definitions[side]:
                    self.definitions[side][str(back["name"])] = back
                    self.pieces[side].add(str(back["name"]))
        self.graph = build_effect_graph(
            [*deck_a, *(self.definitions["me"][t] for t in sorted({*self.pieces["me"], *self.faces["me"]}))],
            [*deck_b, *(self.definitions["opponent"][t]
                        for t in sorted({*self.pieces["opponent"], *self.faces["opponent"]}))])
        self.counts = {side: Counter(str(d.get("name", "")) for d in deck) for side, deck in self.decks.items()}
        self._face: dict[tuple[str, str], tuple[str, Expr]] = {}
        self._fuse_choices: set[str] = set()
        """The places of the waiting target choices of fused spells' later halves (`_fused_half`)."""
        """Damage to a player per (ability, target path): the arc a creature-target variant drops."""
        self.net = rules_net(("me", "opponent"), libraries={s: c for s, c in self.counts.items()},
                             zero_test_library=zero_test_library)
        self.edges: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for edge in self.graph["edges"]:
            for end in (edge.get("from"), edge.get("to"), edge.get("via")):
                if isinstance(end, str) and end.startswith("ability:"):
                    self.edges[end].append(edge)
                    break
        self.listeners: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        self.enter_suppressions: list[tuple[str, str, str, str, Any]] = []
        self._quiet = False
        """A cast read while a suppression stops its enter triggers (`cast`): none folded in."""
        """(place, player whose triggers it stops, source side, source card, filter of the entering
        object) of each "permanents entering don't cause abilities to trigger" static
        (`suppressTriggerCreation` caused by `enterBattlefield`, `_quiet_places`)."""
        self.until_links: set[str] = set()
        """`held:` places of a card exiled "until the source leaves the battlefield" (an exile's
        `until`): it returns as soon as no copy of its source is left (`until_returns`)."""
        self._presence_guards: list[tuple[Guard, str, str, bool]] = []
        """(guard, side, card, present): a guard on a card being on the battlefield, its terms
        read once every kind of the card is registered (`until_returns`)."""
        self._count_guards: list[tuple[Guard, str, str, float]] = []
        """(guard, side, kind, n): a guard on how many creatures of a kind are in play (at most 1,
        or at least `n`), its terms read once combat has made the pair places (`_pump_variants`)."""
        self._departed_arcs: dict[str, list[tuple[str, Any, list[tuple[str, Expr]]]]] = defaultdict(list)
        """Per ability: (target id, filter, arcs) of an effect done only if the target it moved
        matched a filter as it last existed (`departedObjectMatches`): on the variants whose
        target kind's card matches (`expand_targets`)."""
        self._event_arcs: dict[str, list[tuple[str, tuple[str, Expr]]]] = defaultdict(list)
        """Per ability: (player side, arc) of an effect on "that creature's controller", the
        player who controls the permanent the event names (`trigger` splits it per side)."""
        self.damage_triggers: list[tuple[str, str, str, Mapping[str, Any]]] = []
        """"Whenever this creature is dealt damage": (trigger place, side, card, event) for
        `damage_signals`."""
        self.enter_listeners: dict[str, list[tuple[str, str, str, Any]]] = defaultdict(list)
        """Side whose permanents are watched to the "whenever a <filter> enters" triggers that
        listen: (trigger place, side, card, the event's filter), fed by `enters_signal`."""
        self.per_kind: set[str] = set()
        self.from_graveyard: set[str] = set()
        """Trigger places of a card's trigger that works from its owner's graveyard (`triggerZone`):
        an event fills them once per copy there, not on the battlefield (`signal`)."""
        self.filtered: set[str] = set()
        """Trigger places split per creature kind for a filter on the entering creature: a kind
        the filter refuses feeds none of them (`signal`)."""
        self.graveyard_entries: list[tuple[str, str, int, str, Any, bool]] = []
        """(side, card, ability, trigger place, filter, optional) of each "whenever a creature
        enters, return this from your graveyard" (`graveyard_enter_returns`)."""
        self.event_amounts: dict[str, str] = {}
        """Trigger place -> the place its event fills with its value (`_event_amount`)."""
        """Trigger places split per creature kind that enters (`trig:...@kind`): an Equipment's
        "whenever a creature enters, you may attach this to it" knows which creature."""
        self.watchers: list[dict[str, Any]] = []
        self.attached_deaths: list[tuple[str, str, str]] = []
        self.attached_zones: dict[str, set[str]] = {}
        """Attached-creature trigger place -> the zones its creature's leaving fires it for (`gy`:
        it dies; `exile`: it is put into exile), `attached_death_signals`."""
        self.card_triggers: dict[str, dict[str, Any]] = {}
        """Trigger place -> a trigger that acts on the card its event names (`_event_card_plan`):
        split per card that leaves (`card_trigger`), its side, card, ability and plan."""
        self.installed: dict[str, dict[str, Any]] = {}
        """Listener place -> a trigger an effect creates until end of turn
        (`installCreatedTrigger`, CR 603.7): its pending place, event and effect path."""
        self._only_path: str | None = None
        """While the arcs of a created trigger's effects are read: their path (`installed_triggers`)."""
        self.saga_chapters: defaultdict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        """(side, Saga) to its chapters and the trigger place each one fills."""
        self.delayed_exiles: set[tuple[str, str, str]] = set()
        self.delayed_returns: set[tuple[str, str, str]] = set()
        """(side, card, step): a card that died returns to its owner's hand at the beginning of the
        next such step (`delayed_return_moves`)."""
        self.graveyard_type_counts: set[str] = set()
        """The players whose graveyard's card types a static counts (`graveyard_types`)."""
        self._entering: tuple[str, str] | None = None
        """(side, card) whose enter trigger's arcs are being built (`trigger`)."""
        self._dying: tuple[str, str] | None = None
        self.leaving_triggers: list[tuple[str, str, str]] = []
        """(place, side, card) of the cards' own dies / leaves triggers (`leaving_kinds`)."""
        """(side, card) whose own dies / leaves trigger is being built (`trigger`): its power or
        toughness is the leaving creature's kind's (`_per_leaving_kind`)."""
        self.edict_filters: dict[str, Any] = {}
        """Side to the filter of the creature it may owe (`edicts`)."""
        self.discard_unless: dict[str, tuple[str, Expr, Any]] = {}
        """A discard request with a way out ("discard two unless you discard a land"): its place
        to the discarding player, the count and the filter of the one card discarded instead."""
        self.combat_triggers: list[tuple[str, str, str, str]] = []
        self.block_triggers: list[tuple[str, str, str, tuple[str, Any, bool]]] = []
        """(trigger place, side, card, `_block_event`): the block triggers `block_signals` fills."""
        """A creature's own combat triggers: (trigger place, side, card, event)."""
        """Dies / leaves-the-battlefield triggers: the source's own, or a watcher of other
        permanents (its controller's, the opponents', anyone's; a filter; "another")."""
        """Event (`spellCast:me`, `landEnters:opponent`, ...) to (trigger place, side, card)."""
        self.statics: list[tuple[str, str, Mapping[str, Any]]] = []
        self._scope: tuple[str, str] | None = None
        self._chosen: dict[str, float] = {}
        self._grant_pump = False
        """The picks being expanded grant a keyword that carries a pump (`expand_picks`)."""
        self._bare_pumps: set[str] = set()
        """Untargeted bases of a mandatory pump, kept for the grant and dropped after it."""
        self.convoke_colors: dict[str, set[str]] = defaultdict(set)
        """Per side with a convoke spell: the colours of its convoke spells' pips (`convoke_taps`)."""
        self.spent_counters: set[str] = set()
        """The `pctr:` places (`_own_counter`) a cost of their permanent's controller removes
        counters from: the counters a proliferate adds to (`proliferates`)."""
        """The number each `chooseNumber` binding takes in the variant being built (`chosen_variants`)."""
        self._player_arcs: dict[str, dict[str, dict[str, list[tuple[str, Expr]]]]] = defaultdict(dict)
        """Per ability, per effect path: the life arc to each player an effect on a target player
        gives (one of them is chosen: `player_variants`)."""
        """The card whose ability `effect_arcs` reads: its bound values (`_bindings`)."""

    # -- helpers

    def card_places(self, side: str, name: str) -> None:
        for zone in ("hand", "lib", "bf", "tapped", "new", "gy"):
            self.net.place(f"{zone}:{side}:{name}", "card", side)

    def quantity(self, quantity: Any, side: str) -> Expr:
        """An IR quantity as an arc weight: counts of what the net tracks read its places;
        otherwise the v1 expected value against the side's library; otherwise 1."""
        from .quantities import evaluate_quantity
        from .walker import battlefield_resource

        if isinstance(quantity, Mapping):
            kind = quantity.get("kind")
            if kind == "boundValue" and str(quantity.get("id")) in self._chosen:
                return const(self._chosen[str(quantity.get("id"))])
            if kind == "decisionResult" and str(quantity.get("decisionId")) in self._chosen:
                return const(self._chosen[str(quantity.get("decisionId"))])
            bound = self._bound_quantity(quantity, side)
            if bound is not None:
                return bound
            if kind == "integer":
                value = quantity.get("value")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return const(float(value))
                self.net.unclassified["quantity:integerNotANumber"] += 1  # read as 1, like any unknown
                return const(1)
            if kind in {"countPermanents", "countObjects", "countCards"}:
                objects = quantity.get("objects") or quantity
                zone = (objects.get("zone") or quantity.get("zone") or {}).get("kind") \
                    if isinstance(objects.get("zone") or quantity.get("zone"), Mapping) else None
                where = objects.get("where") or quantity.get("where")
                if kind == "countPermanents" or zone == "battlefield":
                    attached = self._attached_count(where)
                    if attached is not None:
                        return attached
                    named = self._named_count(where, quantity.get("player") or objects.get("controller"), side)
                    if named is not None:
                        return named
                    name = {"lands": "lands", "creatures": "creatures", "artifacts": "artifacts"}.get(
                        battlefield_resource(where), "perms")
                    return tokens(f"{name}:{side}")
                if zone in {"hand", "graveyard", "library", "exile"}:
                    short = {"hand": "hand", "graveyard": "gy", "library": "lib", "exile": "exile"}[zone]
                    return tokens(f"{short}:{side}")
            if kind in {"spellsCastThisTurn"}:
                return tokens(f"storm:{side}")
            if kind == "devotion":
                colors = [COLOR_LETTERS.get(str(c), str(c)) for c in quantity.get("colors") or []]
                return self.devotion(self._player_side(quantity.get("player"), side), colors)
            if kind in {"countOpponentCounters", "countPlayerCounters"} and quantity.get("counter") == "poison":
                # poison counters on a player (an opponent of `player`, or `player`)
                from .graph import other

                player = (quantity.get("player") or {}).get("kind")
                whose = side if player in {"controllerOf", "you"} else other(side)
                return tokens(f"poison:{other(whose) if kind == 'countOpponentCounters' else whose}")
            if kind == "countEventsThisTurn" and quantity.get("event") == "lifeLost" and \
                    quantity.get("measure") == "amount" and not quantity.get("where"):
                # the life a player lost this turn: what the net counts lost, less what it had lost
                # when the turn started (the reader sets that to minus the loss before the read)
                from .graph import other

                who = (quantity.get("player") or {}).get("kind")
                q = side if who in {"controllerOf", "you"} else other(side) if who in {"opponentsOf", "opponent"} \
                    else None
                if q is not None:
                    return Lin(0.0, ((1.0, f"lifeLost:{q}", False), (-1.0, f"lostAtTurn:{q}", False)), floor=0.0)
            value = evaluate_quantity(quantity, self.decks.get(side, ()))
            if value is not None:
                return const(round(value, 3))
            self.net.unclassified[f"quantity:{kind}"] += 1
        return const(1)

    def _attached_count(self, where: Any) -> Expr | None:
        """The Auras and Equipment attached to the ability's own creature ("for each Aura and
        Equipment attached to it"): the links of each Aura (`enchants:`) and Equipment (`carry:`)
        to the creature's kinds. None for a filter without "attached to it"."""
        from .cast_profile import _walk

        if self._scope is None or not isinstance(where, Mapping) or not any(
                node.get("kind") == "attachedTo" and (node.get("object") or {}).get("kind") == "self"
                for node in _walk(where)):
            return None
        side, name = self._scope
        kinds = sorted(kind for (q, kind), info in self.net.kinds.items()
                       if q == side and (info.get("card") or kind) == name)
        text = json.dumps(where)
        terms = []
        for owner, definitions in sorted(self.definitions.items()):
            for card, definition in sorted(definitions.items()):
                aura = '"Aura"' in text and "Aura" in str(definition.get("typeLine") or "")
                equipment = '"Equipment"' in text and _is_type(definition, "Equipment") and owner == side
                for kind in kinds if aura or equipment else []:
                    place = f"enchants:{owner}:{card}:{side}:{kind}" if aura else f"carry:{owner}:{card}:{kind}"
                    terms.append((1.0, place, False))
        return Lin(0.0, tuple(terms), floor=0.0)

    def _player_side(self, player: Any, side: str) -> str:
        """The side a quantity's `player` names: the source's controller ("you", "controllerOf"
        the source) is the ability's own side, whoever the effect reaches; an opponent the other."""
        from .graph import other

        who = (player or {}).get("kind") if isinstance(player, Mapping) else None
        own = self._scope[0] if self._scope is not None else side
        if who in {"controllerOf", "you"}:
            return own
        if who in {"opponentsOf", "opponent"}:
            return other(own)
        return side

    def devotion(self, side: str, colors: Sequence[str]) -> Expr:
        """Devotion to colours (CR 700.5): the mana symbols of those colours among the mana
        costs of the side's permanents, each kind on the battlefield counted by its card's
        symbols (a hybrid symbol of two of them counts once)."""
        terms = []
        for card, definition in sorted(self.definitions.get(side, {}).items()):
            pips = _pips(str(definition.get("manaCost") or ""), colors)
            if not pips:
                continue
            kinds = {kind for (q, kind), info in self.net.kinds.items() if q == side and (info.get("card") or kind) == card}
            for kind in sorted(kinds | {card}):
                terms += [(float(pips), f"{zone}:{side}:{kind}", False) for zone in BATTLEFIELD_ZONES]
        entering = self._entering
        own = _pips(str((self.definitions.get(side, {}).get(entering[1]) or {}).get("manaCost") or ""), colors) \
            if entering is not None and entering[0] == side else 0
        return Lin(float(own), tuple(terms), floor=0.0)

    def _named_count(self, where: Any, player: Any, side: str) -> Expr | None:
        """The permanents a filter finer than a card type accepts ("the number of Swamps you
        control"), counted on the battlefield places of the cards and creature kinds it accepts,
        of the player it names (its controller's unless an opponent's). None for a bare card type
        or no filter, which the side's counts read; a filter no card meets counts 0."""
        from .graph import other

        if not isinstance(where, Mapping) or where.get("kind") in {None, "cardTypeContains"}:
            return None
        who = (player or {}).get("kind") if isinstance(player, Mapping) else None
        q = other(side) if who in {"opponentsOf", "opponent"} else side
        terms = []
        for place in sorted(self.net.places):
            zone, _, rest = place.partition(":")
            owner, _, name = rest.partition(":")
            if zone not in BATTLEFIELD_ZONES or owner != q or not name:
                continue
            card = str((self.net.kinds.get((q, name)) or {}).get("card") or name)
            definition = self.definitions.get(q, {}).get(card)
            if definition is not None and self._matches(definition, where):
                terms.append((1.0, place, False))
        return Lin(0.0, tuple(terms), floor=0.0)

    def _bound_quantity(self, quantity: Mapping[str, Any], side: str) -> Expr | None:
        """A quantity read on the creature the ability sacrifices (its power or toughness: an
        additional cost's bound value, the power of an effect's sacrificed object) is a
        placeholder, `bound:power` or `bound:toughness`, that the sacrifice variants replace
        with the power or toughness of the kind they sacrifice; the damage an effect dealt
        (`boundValue` of its `bindDealtAs`) is that effect's amount; the source's own power or
        toughness is its kind's."""
        if self._scope is None:
            return None
        bindings = _bindings(self.definitions.get(self._scope[0], {}).get(self._scope[1]) or {})
        kind = quantity.get("kind")
        named = quantity.get("object")
        obj: Mapping[str, Any] = named if isinstance(named, Mapping) else {}
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "sacrificed":
            stat = str(quantity.get("stat") or ("power" if kind == "powerOf" else "toughness"))
            return tokens(f"bound:{stat}")
        scoped = self.definitions.get(self._scope[0], {}).get(self._scope[1]) or {}
        if kind == "decisionResult" and str(quantity.get("decisionId")) == X_DECISION and \
                (_paid_x(scoped) or _spell_x(scoped)):
            return tokens(f"bound:chosen:{X_DECISION}")  # one value per variant (`chosen_variants`)
        if kind == "decisionResult" and str(quantity.get("decisionId")) in EVENT_AMOUNTS.values():
            return tokens(f"bound:event:{quantity.get('decisionId')}")  # the trigger's event (`trigger`)
        if kind == "decisionResult" and str(quantity.get("decisionId")) in bindings["stats"]:
            return tokens(f"bound:{bindings['stats'][str(quantity.get('decisionId'))]}")
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "singleBoundObject" \
                and str(obj.get("binding")) in bindings["sacrificed"]:
            return tokens(f"bound:{'power' if kind == 'powerOf' else 'toughness'}")
        if kind == "boundValue" and str(quantity.get("id")) in bindings["chosen"]:
            return tokens(f"bound:chosen:{quantity.get('id')}")  # one value per variant (`chosen_variants`)
        if kind == "boundValue" and str(quantity.get("id")) in bindings["dealt"]:
            return self.quantity(bindings["dealt"][str(quantity.get("id"))], side)
        if kind == "boundValue" and str(quantity.get("id")) in bindings["values"]:
            # "where X is ...": X counted as the effect resolves (CR 107.3, 608.2h)
            return self.quantity(bindings["values"][str(quantity.get("id"))], side)
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "self":
            # the source's own power or toughness: its creature kind's when the net tracks one,
            # else the printed value
            owner, name = self._scope
            stat = "power" if kind == "powerOf" else "toughness"
            own = [(k, info) for (q, k), info in self.net.kinds.items() if q == owner and info.get("card") == name]
            if own and self._dying == self._scope:
                # its own leave trigger: the kind that left, one variant each once every kind is
                # known (`leaving_kinds`: a pump or a keyword makes more kinds later)
                return tokens(f"bound:self:{stat}")
            if len(own) == 1:
                return (power_of if stat == "power" else toughness_of)(owner, *own[0])
            printed = (self.definitions.get(owner, {}).get(name) or {}).get(stat)
            try:
                return const(float(str(printed)))
            except ValueError:  # none printed, or a star
                return None
        return None

    def mana_cost_arcs(self, side: str, mana_cost: Any, reducers: Iterable[tuple[float, str, bool]] = (), *,
                       convoke: bool = False) -> tuple[list[tuple[str, Expr]], tuple[str, Expr] | None]:
        """The arcs of a mana cost: each colour's pips, the pool they come out of, and the generic
        part (less the `reducers`). With `convoke` (CR 702.51a), the creatures tapped for the spell
        (`convoke_taps`) pay first: each colour's pips less the creatures of that colour tapped
        for it (`cvk:side:C`), the generic part less the ones tapped for {1} (`cvk:side`). The
        cast spends them all (`convoke_resets`): a creature tapped for more than the cost needs
        pays nothing."""
        from .cast_profile import parse_cost

        cost = parse_cost(mana_cost)
        reducers = tuple(reducers)
        if convoke:
            arcs: list[tuple[str, Expr]] = []
            for c, n in cost["pips"].items():
                credit = self.net.place(f"cvk:{side}:{c}", "mana", side)
                left = Lin(float(n), ((-1.0, credit, False),), floor=0.0)
                arcs += [(f"mana:{side}:{c}", left), (f"mana:{side}", left)]
            self.convoke_colors[side] |= set(cost["pips"])
            reducers = (*reducers, (-1.0, self.net.place(f"cvk:{side}", "mana", side), False))
            return arcs, (side, Lin(float(cost["generic"]), reducers, floor=0.0))
        arcs = [(f"mana:{side}:{c}", const(n)) for c, n in cost["pips"].items()]
        pips = float(sum(cost["pips"].values()))
        if pips:
            arcs.append((f"mana:{side}", const(pips)))
        generic = None
        if cost["generic"] or reducers:
            generic = (side, Lin(float(cost["generic"]), reducers, floor=0.0))
        return arcs, generic

    def convoke_guards(self, side: str, mana_cost: Any,
                       reducers: Iterable[tuple[float, str, bool]] = ()) -> list[Guard]:
        """What the creatures tapped for a convoke cast may pay, as the Engine counts them (CR
        702.51a): each creature one mana of the cost, {1} or a pip of its colour. So no more
        credit for {1} (`cvk:side`) than the generic part the `reducers` leave, and no more for a
        colour (`cvk:side:C`) than the spell's pips of it: a creature tapped for a mana the cost
        no longer asks is no payment the Engine offers (its `convokeCount` is at most the cost's
        symbols, each creature it taps paying one), and the follower would ask it for a cast
        with more creatures than the plan's mana leaves to pay. `order` guards: the relaxation,
        where credits only grow, ignores them."""
        from .cast_profile import parse_cost

        cost = parse_cost(mana_cost)
        guards = [Guard(f"cvk:{side}", "<=", Lin(float(cost["generic"]), tuple(reducers), floor=0.0), ORDER)]
        guards += [Guard(f"cvk:{side}:{c}", "<=", const(float(cost["pips"].get(c, 0))), ORDER) for c in "WUBRG"]
        return guards

    def convoke_resets(self, side: str) -> list[str]:
        """The convoke places of a side (`mana_cost_arcs`): what a convoke cast spends, and what
        a step's end empties like the mana pool."""
        return [f"cvk:{side}", *(f"cvk:{side}:{c}" for c in sorted(self.convoke_colors[side]))]

    def convoke_taps(self) -> None:
        """Convoke (CR 702.51a): tapping an untapped creature while casting a convoke spell pays
        {1} or one mana of the creature's colour. Each creature kind of a side with a convoke
        spell gets a tap (kind `mana`, `convoke` in its provenance: a payment of the convoke cast
        only, `Mover.with_mana`) per way it pays: for {1} (`cvk:side`), and for each of its
        colours a convoke spell of the side has pips of (`cvk:side:C`). A summoning-sick
        creature may be tapped (convoke is not a {T} ability, CR 302.6). The credit empties
        with the mana pool, at each step's end."""
        from .cast_profile import card_colors

        for side in sorted(self.convoke_colors):
            places = self.convoke_resets(side)
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.resets += places
            for (q, kind), info in sorted(self.net.kinds.items()):
                if q != side or kind in UNKNOWN_KINDS:
                    continue
                definition = self.definitions.get(side, {}).get(str(info.get("card") or kind)) or {}
                shown = definition.get("colors")
                colors = {COLOR_LETTERS.get(str(c), str(c)) for c in shown} if isinstance(shown, list) \
                    else card_colors(definition)
                ways = [(None, f"cvk:{side}"),
                        *((c, f"cvk:{side}:{c}") for c in sorted(colors & self.convoke_colors[side]))]
                for zone in ("bf", "new"):
                    for color, credit in ways:
                        self.net.add(Transition(
                            f"convoke:{side}:{kind}{'' if color is None else ':' + color}@{zone}", "mana", side,
                            info.get("card") or kind, f"{kind} is tapped for convoke ({color or '1'})",
                            inputs=[(f"{zone}:{side}:{kind}", const(1))],
                            outputs=[(f"tapped:{side}:{kind}", const(1)), (credit, const(1))],
                            provenance={"convoke": kind, "pays": color or "generic", "path": "rules.keywordAbility"}))

    def effect_arcs(self, side: str, name: str, index: int) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[Mapping[str, Any], str, str]]]:
        """Inputs and outputs from the v1 edges of one ability; the moves that pick a card by name
        (a tutor, a fetch, a reanimation) are returned apart, to expand by card."""
        self._scope = (side, name)
        try:
            return self._effect_arcs(side, name, index)
        finally:
            self._scope = None

    def _unless_controls(self, amount: Expr, owner: str, where: Any) -> Expr:
        """A player's loss for "each opponent who controls no <permanent>" (a `filterPlayers`
        whose filter counts that player's matching permanents below 1): nothing while a creature
        of a matching kind of that player is on the battlefield. Constant amounts only; another
        filter is not read (the loss stays)."""
        if not where:
            return amount
        value = amount.constant()
        operand = where.get("operand") or {} if isinstance(where, Mapping) and where.get("kind") == "not" else {}
        left, right = operand.get("left") or {}, operand.get("right") or {}
        if value is None or operand.get("kind") != "compare" or operand.get("operator") != ">=" or \
                left.get("kind") != "countPermanents" or right.get("kind") != "integer" or _number(right.get("value")) != 1:
            self.net.unclassified["playerFilter:unread"] += 1
            return amount
        terms = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("base") or kind)) or \
                self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q == owner and definition is not None and (not left.get("where") or self._matches(definition, left["where"])):
                terms += [(-value, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES]
        return Lin(value, tuple(terms), 0.0) if terms else amount

    def _team_pump(self, side: str, name: str, path: str) -> list[tuple[str, Expr]]:
        """+X/+Y until end of turn on each creature of a side (each permanent the filter accepts):
        each creature kind of that side gets it on its own `boostEot` and `toughEot`, weighted by
        its presence, as the creatures there now are the ones affected (CR 611.2c). Constants
        only; else nothing (the side-wide pump stays). A negative toughness (-1/-1 on each
        nonwhite creature) may leave a kind with none: it dies then (`zero_toughness_dies`)."""
        from .graph import other

        effect = _node_at((self.definitions.get(side, {}).get(name) or {}).get("rules"), path)
        if not isinstance(effect, Mapping) or not effect.get("duration") or \
                (effect.get("object") or {}).get("kind") != "eachPermanent":
            return []
        values = [effect.get(key) or {} for key in ("power", "toughness")]
        if any(v.get("kind") != "integer" for v in values):
            return []
        power, toughness = (_number(v.get("value")) for v in values)
        target = effect["object"]
        player = (target.get("player") or {}).get("kind")
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        arcs: list[tuple[str, Expr]] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q not in sides or (target.get("where") and definition is not None
                                  and not self._matches(definition, target["where"])):
                continue
            if target.get("excludeSource") and q == side and info.get("card") == name and not info.get("token"):
                # "each other creature": the source's kind keeps its toughness (another creature of
                # the same card shares the kind's places, so it keeps it too)
                continue
            for place, amount in ((f"boostEot:{q}:{kind}", power), (f"toughEot:{q}:{kind}", toughness)):
                if amount:
                    # the amount once, if any creature of the kind is there (at most it, at least it
                    # when it is negative)
                    there = Lin(0.0, tuple((amount, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES),
                                floor=min(amount, 0.0))
                    arcs.append((place, Least(const(amount), there) if amount > 0 else there))
            if toughness < 0:
                self.shrunk.add((q, kind))
        return arcs

    def _effect_arcs(self, side: str, name: str, index: int) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[Mapping[str, Any], str, str]]]:
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        ability = f"ability:{side}:{name}:{index}"
        edges = self.edges.get(ability, [])
        other_side = "opponent" if side == "me" else "me"
        draw_paths = {(e["from"], e["provenance"].get("path")) for e in edges
                      if e["type"] == "consumes" and str(e["from"]).endswith(":library")}
        ability_card = self.definitions.get(side, {}).get(name) or {}
        self._departed_arcs[ability] = []  # this reading's, not an earlier one's
        self._event_arcs[ability] = []

        def gated_edges() -> Iterator[Mapping[str, Any]]:
            # an effect under "if X is N or more" (a conditional comparing the X paid with a
            # number): its arcs count only for the X that meet it, once X is bound (`chosen_variants`)
            for edge in edges:
                at = str(edge.get("provenance", {}).get("path", ""))
                gate = _x_gate(ability_card, at)
                n_in, n_out = len(inputs), len(outputs)
                yield edge
                if gate is not None:
                    inputs[n_in:] = [(p, Least(w, gate)) for p, w in inputs[n_in:]]
                    outputs[n_out:] = [(p, Least(w, gate)) for p, w in outputs[n_out:]]
                departed = _departed_condition(ability_card, at)
                if departed is not None and outputs[n_out:]:
                    # "if it was a <filter>": done on the target variants whose card matches
                    self._departed_arcs[ability].append((departed[0], departed[1], outputs[n_out:]))
                    del outputs[n_out:]
                if edge.get("eventController"):
                    # on "that creature's controller": the player whose permanent the event names
                    owner = str(edge["to"] if edge["type"] == "targets" else edge["from"]).split(":")[1]
                    self._event_arcs[ability] += [(owner, arc) for arc in outputs[n_out:]]

        for edge in gated_edges():
            kind = edge["type"]
            q = edge.get("quantity")
            if self._other_mode(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                continue  # an effect of a mode this move does not choose
            branch = _kicker_branch(ability_card, str(edge.get("provenance", {}).get("path", "")))
            if branch is not None and (branch == "then") != self._kicked:
                # "if this spell was kicked": the cast with its kicker paid (`@kicked`, `casts`)
                # does the `then` branch, the other cast the `else` branch
                if branch == "then" and _kicker(ability_card) is None:
                    self.net.unclassified[f"kicked:{edge.get('effect')}"] += 1  # a kicker no cast pays
                continue
            if self._only_path is not None:
                if not str(edge.get("provenance", {}).get("path", "")).startswith(self._only_path):
                    continue  # another effect of the ability than the created trigger's
            elif _delayed(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                # a delayed trigger's effect ("at the beginning of the next end step, sacrifice
                # it"): not done as the ability resolves, so the next main phase and combat do not see it
                self.net.unclassified[f"delayed:{edge.get('effect')}"] += 1
                continue
            if kind == "produces" and edge["from"] == ability:
                _, owner, resource = str(edge["to"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource == "hand":
                    arc = (f"drawReq:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness" and \
                        _shrink(self.definitions.get(side, {}).get(name) or {},
                                str(edge.get("provenance", {}).get("path", ""))) is not None:
                    picks.append((edge, "target", resource))  # -X/-X on a target creature
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness" and \
                        (team := self._team_pump(side, name, str(edge.get("provenance", {}).get("path", "")))):
                    outputs += team  # each creature of a side: on each kind there
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness":
                    # a pump: its power lands with my first unblocked hit (`self_pumps` puts a pump
                    # on the ability's own creature on that creature)
                    outputs.append((f"powerEot:{owner}", amount))
                    at = str(edge.get("provenance", {}).get("path", ""))
                    card = self.definitions.get(side, {}).get(name) or {}
                    if _target_pump(card, at) is not None and "foe" in _target_controllers(card, at):
                        picks.append((edge, "target", resource))  # or on an opponent's creature
                elif resource == "creatures" and edge.get("effect") == "setBasePowerToughness" and \
                        ((_node_at((self.definitions.get(side, {}).get(name) or {}).get("rules"),
                                   str(edge.get("provenance", {}).get("path", ""))) or {}).get("object")
                         or {}).get("kind") == "chosenTarget":
                    continue  # a target's new body: the kind it becomes (`_becomes`, `expand_targets`)
                elif resource == "creatures":
                    power = edge.get("power")
                    power_expr = self.quantity(power, owner) if power is not None else const(0)
                    animation = _animation(self.definitions.get(side, {}).get(name) or {})
                    if edge.get("untilEndOfTurn") and animation is not None and animation[0] == index and \
                            (side, name + ANIMATED) in self.net.kinds:
                        # it becomes a creature: the untapped permanent moves to its creature kind
                        inputs.append((f"bf:{side}:{name}", const(1)))
                        outputs += [(f"bf:{side}:{name}{ANIMATED}", const(1)), (f"creatures:{side}", const(1))]
                    elif edge.get("untilEndOfTurn"):
                        outputs.append((f"powerEot:{owner}", power_expr))
                    elif str(edge.get("provenance", {}).get("path", "")).startswith("typeLine"):
                        continue  # the creature's own body: its cast adds it
                    else:
                        made = _node_at(self.definitions.get(side, {}).get(name, {}).get("rules"),
                                        str(edge.get("provenance", {}).get("path", "")))
                        token = self.token_kinds.get((owner, _token_key((made or {}).get("token")))) \
                            if isinstance(made, Mapping) else None
                        if token is None or (owner, token) not in self.net.kinds:
                            token = f"token:{name}:{index}"
                            value = power_expr.constant() or 0.0
                            register_kind(self.net, owner, token, power=value, toughness=max(1.0, value), card=name)
                        # a token with haste may attack at once: it enters ready
                        ready = "haste" in self.net.kinds[(owner, token)]["keywords"]
                        outputs += [(f"creatures:{owner}", amount), (f"perms:{owner}", amount),
                                    (f"{'bf' if ready else 'new'}:{owner}:{token}", amount)]
                        spec = (made or {}).get("token") if isinstance(made, Mapping) else None
                        types = {"Creature", *_permanent_types(self.definitions.get(owner, {}).get(token) or {}),
                                 *((spec.get("types") or []) if isinstance(spec, Mapping) else [])}
                        if "Artifact" in types:
                            outputs.append((f"artifacts:{owner}", amount))  # an artifact creature token
                        outputs += self._tokens_enter(owner, token, amount, types)
                        step = _delayed_exile_step(ability_card, str(edge.get("provenance", {}).get("path", "")))
                        if step is not None:
                            # "exile them at the beginning of the next end step": the tokens owed (`delayed_exiles`)
                            place = self.net.place(f"delayed:{owner}:{token}:{step}", "rule", owner)
                            self.delayed_exiles.add((owner, token, step))
                            outputs.append((place, amount))
                elif resource == "counters" and (own := _own_counter(
                        _node_at(ability_card.get("rules"), str(edge.get("provenance", {}).get("path", ""))))):
                    # counters put on the ability's own permanent: its counters, not its controller's
                    outputs.append((self.net.place(f"pctr:{side}:{name}:{own}", "counter", side), amount))
                elif resource == "counters":
                    counter = str(edge.get("counter") or "")
                    outputs.append((f"poison:{owner}" if counter == "poison" else f"counters:{owner}", amount))
                elif resource == "life":
                    outputs.append((f"lifeGained:{owner}", amount))
                elif resource == "win":
                    outputs.append((f"wins:{owner}", const(1)))
                elif resource == "landDrops":
                    outputs.append((f"landDrops:{owner}", amount))
                elif resource in {"artifacts", "permanents", "lands"}:
                    short = {"artifacts": "artifacts", "permanents": "perms", "lands": "lands"}[resource]
                    piece = str(edge.get("tokenName") or "")
                    count = amount if piece in self.pieces[owner] else const(1)
                    outputs += [(f"{short}:{owner}", count), (f"perms:{owner}", count)] \
                        if short != "perms" else [(f"perms:{owner}", count)]
                    if piece in self.pieces[owner]:
                        outputs.append((f"bf:{owner}:{piece}", amount))  # its abilities can be used
                    # it enters (a Treasure fires "whenever an artifact enters"): its types, the
                    # predefined token's or the inline one's, else the resource's
                    made = _node_at(self.definitions.get(side, {}).get(name, {}).get("rules"),
                                    str(edge.get("provenance", {}).get("path", "")))
                    spec = made.get("token") if isinstance(made, Mapping) else None
                    types = set(_permanent_types(self.definitions[owner].get(piece) or {})) if piece in self.pieces[owner] \
                        else {str(t) for t in spec.get("types") or []} if isinstance(spec, Mapping) and spec.get("types") \
                        else {"Artifact"} if short == "artifacts" else {"Land"} if short == "lands" else set()
                    outputs += self._tokens_enter(owner, piece or f"token:{name}:{index}", count, types)
                elif resource == "mana":
                    continue  # mana abilities are read with their colours; reducers are statics
                elif resource == "stack" and (copied := self._copied_spells(ability_card, edge)) is not None:
                    # "copy target spell you control": a trigger place its copies take (`copy_stack_items`)
                    place = self.net.place(f"trig:{side}:{name}:copy{index}", "event", side, "copies a spell")
                    self.stack_copies[place] = (side, name, *copied)
                    outputs.append((place, const(1)))
                else:
                    self.net.unclassified[f"edge:produces:{resource}"] += 1
            elif kind == "targets" and edge["from"] == ability:
                _, owner, resource = str(edge["to"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource == "life" and edge.get("effect") in (None, "dealDamage"):
                    # damage to a player is life lost; "any target" also has a creature edge,
                    # whose variants drop this arc (`expand_targets`)
                    if edge.get("effect") == "dealDamage":
                        amount = shielded(self.net, amount, owner, side, False)
                    arc = (f"lifeLost:{owner}", self._unless_controls(amount, owner, edge.get("playerWhere")))
                    outputs.append(arc)
                    self._face[(ability, str(edge.get("provenance", {}).get("path")))] = arc
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "creatures" and edge.get("effect") == "dealDamageEach":
                    # damage to each creature of a filter: an amount pending on the side, which
                    # `sweeps` spreads over the kinds the filter accepts once all are registered
                    place = self.net.place(f"swept:{owner}:{name}:{index}", "rule", owner)
                    self.sweep_filters[place] = edge.get("filter")
                    outputs.append((place, amount))
                elif resource in {"creatures", "permanents"} and edge.get("effect") == "destroyPermanent" and \
                        (each := self._each_destroyed(side, name, str(edge.get("provenance", {}).get("path", ""))))\
                        is not None:
                    # "destroy each permanent a filter accepts": no target; `destroy_each` moves them
                    # once every kind is registered (one placeholder per effect, whatever its edges)
                    place = self.net.place(f"eachDestroy:{side}:{name}:{index}:{len(self.each_destroys)}", "rule", side)
                    if not any(self.each_destroys.get(p) == each for p, _ in outputs):
                        self.each_destroys[place] = each
                        outputs.append((place, const(1)))
                elif resource in {"creatures", "permanents", "artifacts"} and owner != side and \
                        edge.get("effect") in TARGET_EFFECTS and not self.own_choice(side, name, index):
                    picks.append((edge, "target", resource))
                elif resource in {"creatures", "permanents", "artifacts"} and edge.get("effect") in OWN_REMOVALS:
                    # a removal of its controller's own creature: the opponent's edge of the same
                    # effect has its variants on my creatures too (`expand_targets`); alone, it is
                    # "target creature you control"
                    path = edge.get("provenance", {}).get("path")
                    if not any(e["type"] == "targets" and e.get("provenance", {}).get("path") == path
                               and str(e["to"]).startswith(f"res:{other_side}:") for e in edges):
                        picks.append((edge, "target", resource))
                elif resource == "hand" and (f"res:{owner}:library", edge["provenance"].get("path")) in draw_paths:
                    arc = (f"drawReq:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "hand" and edge.get("effect") == "discardCards":
                    # a target player discards as the effect resolves, after its draws ("draw
                    # three, then discard two"): a request on that player, which `discard_requests`
                    # resolves card by card; "unless they discard a land" has a request of its own
                    path = str(edge.get("provenance", {}).get("path", ""))
                    unless = _unless_discard(self.definitions.get(side, {}).get(name) or {}, path)
                    # each player's place: the variant aimed at the other player mirrors the arc
                    # (`player_variants`)
                    for q in self.net.players:
                        if unless is None:
                            self.net.place(f"discardReq:{q}", "rule", q)
                        else:
                            here = self.net.place(f"discardUnless:{name}@{path}:{q}", "rule", q)
                            self.discard_unless[here] = (q, amount, unless[0])
                    arc = (f"discardReq:{owner}" if unless is None else f"discardUnless:{name}@{path}:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "lands" and edge.get("effect") == "returnToOwnersHand" and owner == side:
                    picks.append((edge, "ownLand", resource))  # a land of mine back to my hand
                elif resource == "counters":
                    outputs.append((f"poison:{owner}" if str(edge.get("counter")) == "poison"
                                    else f"counters:{owner}", amount))
                else:
                    self.net.unclassified[f"edge:targets:{resource}"] += 1
            elif kind == "consumes" and edge["to"] == ability:
                _, owner, resource = str(edge["from"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource in {"life", "counters"} and ".costs[" in str(edge.get("provenance", {}).get("path", "")):
                    continue  # a life or counter cost: the rule's costs pay it, with its amount
                if resource == "life":
                    arc = (f"lifeLost:{owner}", self._unless_controls(amount, owner, edge.get("playerWhere")))
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource in {"library", "mana"}:
                    continue  # draws are the draw transitions; mana costs come from the rule
                elif resource == "counters" and ".costs[" in str(edge.get("provenance", {}).get("path", "")):
                    continue  # a counter cost (loyalty, "remove three counters"): the rule's costs pay it
                elif resource == "counters":
                    inputs.append((f"counters:{owner}", amount))
                elif resource in {"creatures", "permanents"} and not edge.get("selfLoss"):
                    inputs.append((f"{'creatures' if resource == 'creatures' else 'perms'}:{owner}", const(1)))
                else:
                    self.net.unclassified[f"edge:consumes:{resource}"] += 1
            elif kind == "moves" and edge.get("via") == ability and edge.get("eventCard"):
                # the card a trigger's event names: moved by its trigger split per card
                # (`card_trigger`), never by a pick among the cards of the zone
                continue
            elif kind == "moves" and edge.get("via") == ability:
                _, owner, source = str(edge["from"]).split(":", 2)
                _, owner_to, target = str(edge["to"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if edge.get("chooser") not in {None, side} and owner == owner_to == edge.get("chooser") and \
                        source == "graveyard" and target in {"creatures", "permanents"}:
                    # the other player's own pick ("each player returns a creature card from their
                    # graveyard"): theirs to make as the move resolves (`owed_pick_moves`)
                    owed = self.net.place(f"owed:{owner}:pick:{name}:{index}", "rule", owner)
                    outputs.append((owed, const(1)))
                    self.owed_picks[owed] = (edge, source, target, name)
                    continue
                if source == "library" and target == "graveyard":
                    # mill: cards removed from the library, a counter that only grows
                    taken = Least(amount, tokens(f"lib:{owner}"))
                    inputs.append((f"lib:{owner}", taken))
                    outputs += [(f"libOut:{owner}", taken), (f"gy:{owner}", taken)]
                elif source in {"library", "graveyard", "hand"} and \
                        target in {"hand", "lands", "creatures", "permanents", "artifacts"} and owner == owner_to:
                    picks.append((edge, source, target))
                elif source == "graveyard" and target in {"creatures", "permanents"} and owner != owner_to:
                    picks.append((edge, source, target))  # another player's card, onto my battlefield
                elif source == "graveyard" and target == "library" and owner == owner_to:
                    picks.append((edge, source, target))  # a card of the graveyard put into the library
                elif source == "hand" and target == "graveyard" and edge.get("keyword") == "cycling":
                    continue  # the card cycled: discarding it is the ability's cost (`costs`)
                elif source == "hand" and target == "graveyard" and \
                        ".costs[" in str(edge.get("provenance", {}).get("path", "")) and \
                        ((_node_at(ability_card.get("rules"), str(edge["provenance"]["path"])) or {})
                         .get("card") or {}).get("kind") == "self":
                    continue  # the card discards itself (channel): the ability's cost (`costs`)
                elif source == "hand" and target == "graveyard" and any(
                        e["type"] == "targets" and e.get("effect") == "discardCards"
                        and e.get("provenance", {}).get("path") == edge.get("provenance", {}).get("path")
                        for e in edges):
                    continue  # a target player's discard: their request (`discard_requests`)
                elif source == "hand" and target == "graveyard":
                    # a discard: as many as the hand holds, up to the count (none from an empty hand);
                    # as a cost (an ability's `costs`, an optional payment's `cost`, a spell's
                    # additional cost), the whole count, or it cannot be paid (CR 601.2h)
                    at = str(edge.get("provenance", {}).get("path", ""))
                    paid = ".costs[" in at or at.endswith(".cost") or ".cost." in at or ".additionalCosts[" in at
                    discard: Expr = amount if paid else Least(amount, tokens(f"hand:{owner}"))
                    inputs.append((f"hand:{owner}", discard))
                    outputs += [(f"gy:{owner}", discard), (f"discarded:{owner}", discard)]
                    if not paid and amount == const(1):
                        picks.append((edge, "discard", owner))  # which card: `_named_discards`
                elif target == "exile":
                    zone = {"graveyard": "gy", "hand": "hand", "library": "lib"}.get(source)
                    if zone:
                        inputs.append((f"{zone}:{owner}", Least(amount, tokens(f"{zone}:{owner}"))))
                        outputs.append((f"exile:{owner}", amount))
                        if zone == "lib":
                            outputs.append((f"libOut:{owner}", amount))
                else:
                    self.net.unclassified[f"edge:moves:{source}->{target}"] += 1
        if self._only_path is not None:
            return inputs, outputs, picks
        picks += self.grants(side, name, index)
        outputs += self._library_seen(side, name, index)
        outputs += self._proliferate(side, name, index)
        outputs += self._installs(side, name, index)
        return inputs, outputs, picks

    def _copied_spells(self, definition: Mapping[str, Any], edge: Mapping[str, Any]) -> tuple[Any, bool] | None:
        """A `copyStackItem` of a chosen target spell its controller controls: (the spell filter,
        whether the copy may choose new targets), or None (a copy of something else: a resolving
        ability, the opponent's spell, one copy per other target, `forEachOtherTarget`)."""
        effect = _node_at(definition.get("rules"), str(edge.get("provenance", {}).get("path", "")))
        if edge.get("effect") != "copyStackItem" or not isinstance(effect, Mapping) or \
                effect.get("forEachOtherTarget") or effect.get("times"):
            return None
        decision = _target_decision(definition, str(edge.get("provenance", {}).get("path", "")), "object")
        candidates = (decision or {}).get("candidates") or {}
        if candidates.get("kind") != "spells":
            return None
        controller = candidates.get("controller")
        if isinstance(controller, Mapping) and not (
                controller.get("kind") in {"you", "controllerOf"} and
                (controller.get("object") or {"kind": "self"}).get("kind") == "self"):
            return None
        return candidates.get("where"), bool(effect.get("mayChooseNewTargets"))

    def _chosen_effects(self, rule: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """A rule's effects as the move being built does them: those of each mode it chooses
        (`self._only_mode`) in place of their conditional, none of the modes it does not choose.
        Built for no mode in particular, a modal conditional stays whole."""
        out: list[Mapping[str, Any]] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping):
                continue
            selection = _selection_mode([{"effects": [effect]}], "rules[0].effects[0]")
            if selection is None or self._only_mode is None or selection[0] != self._only_mode[0]:
                out.append(effect)
            elif selection[1] in self._only_mode[1]:
                out += [e for e in effect.get("then") or [] if isinstance(e, Mapping)]
        return out

    def _proliferate(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """Proliferate (CR 701.27): a request `prolif:side`, which `proliferates` turns into one
        more of each kind of counter its controller chooses."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
        count = sum(1 for effect in self._chosen_effects(rule) for e in _walk_effects(effect)
                    if e.get("kind") == "proliferate")
        return [(self.net.place(f"prolif:{side}", "event", side), const(float(count)))] if count else []

    def _library_seen(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """An ability that looks at the top cards of its controller's library and puts them back
        in the order its controller chooses (`lookAtTopCards` then a `chooseOrder` over the cards
        it looked at): that many cards on top are seen and ordered (`libSeen`), no more than the
        library holds. The proof search then chooses the next draws (CR 401.2: the order is known)."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
        effects = self._chosen_effects(rule)
        out: list[tuple[str, Expr]] = []
        for look in effects:
            count, zone = look.get("count") or {}, look.get("zone") or {}
            player = (zone.get("player") or {}).get("kind")
            ordered = any(e.get("kind") == "chooseOrder" and
                          ((e.get("objects") or {}).get("binding") == look.get("bind")) for e in effects)
            if look.get("kind") != "lookAtTopCards" or count.get("kind") != "integer" or not ordered or \
                    zone.get("kind") != "library" or player not in {"controllerOf", "you"}:
                continue
            seen = f"libSeen:{side}"
            room = Lin(0.0, ((1.0, f"lib:{side}", False), (-1.0, seen, False)))
            out.append((seen, Least(const(_number(count.get("value"))), room)))
        return out

    def _note_player_arc(self, ability: str, side: str, name: str, edge: Mapping[str, Any], owner: str,
                         arc: tuple[str, Expr]) -> None:
        path = str(edge.get("provenance", {}).get("path", ""))
        definition = self.definitions.get(side, {}).get(name) or {}
        if _targets_a_player(definition, path):
            # the effects aimed at one chosen player (its life loss, its draws) move together
            decision = _target_decision(definition, path, "player", "recipient") or {}
            key = f"{path.split('.', 1)[0]}#{decision.get('id', path)}"
            self._player_arcs[ability].setdefault(key, {}).setdefault(owner, []).append(arc)

    def player_variants(self, t: Transition, side: str, name: str) -> list[Transition]:
        """An effect on a target player (damage to any target, "target player loses life",
        "target player draws") reaches the one player chosen (CR 115.1): the move hits the
        opponent, and a variant hits its controller instead. The walker gives the opponent's arc,
        and both players' when it reads the target as either: the variant keeps one of them. The
        effects aimed at one chosen player move together (one variant, not one per effect)."""
        out = [t]
        prefix = f"ability:{side}:{name}"
        groups = [group for ability, paths in self._player_arcs.items() if ability.rsplit(":", 1)[0] == prefix
                  for group in paths.values()]
        for group in groups:
            foes = group.get("opponent" if side == "me" else "me") or []
            if not foes:
                continue
            owns = group.get(side) or []
            variants = []
            for base in out:
                there = [f for f in foes if any(arc is f for arc in base.outputs)]
                if not there:
                    variants.append(base)  # a variant aimed at a creature dropped the player's arc
                    continue
                kept = [arc for arc in base.outputs if not any(arc is o for o in owns)]
                aimed = [arc for arc in base.outputs if not any(arc is f for f in foes)]
                for foe in there:
                    # the same effect on its controller: the walker's own arc, else the foe's mirrored
                    place = f"{foe[0].rsplit(':', 1)[0]}:{side}"
                    if not any(arc[0] == place and any(arc is o for o in owns) for arc in base.outputs):
                        aimed.append((place, foe[1]))
                # a keyword granted to a team (its transfers) and the resets go with each variant
                variants.append(Transition(
                    base.id, base.kind, base.side, base.card, base.label, inputs=list(base.inputs),
                    reads=list(base.reads), guards=list(base.guards), outputs=kept, generic=base.generic,
                    resets=list(base.resets), transfers=list(base.transfers),
                    max_fires=base.max_fires, provenance={**base.provenance, "targetPlayer": "opponent"}))
                variants.append(Transition(
                    f"{base.id}^self", base.kind, base.side, base.card, f"{base.label}, aimed at its controller",
                    inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards), outputs=aimed,
                    resets=list(base.resets), transfers=list(base.transfers),
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**base.provenance, "targetPlayer": "me"}))
            out = variants
        return out

    def own_choice(self, side: str, name: str, index: int) -> bool:
        """The ability's objects are chosen among its controller's own permanents (an IR
        `choosePermanents` whose candidates the source's controller controls): no removal."""
        rules = [r for r in self.definitions.get(side, {}).get(name, {}).get("rules") or [] if isinstance(r, Mapping)]
        if index >= len(rules):
            return False
        for effect in rules[index].get("effects") or []:
            if isinstance(effect, Mapping) and str(effect.get("kind", "")).startswith("choose"):
                controller = (effect.get("candidates") or {}).get("controller") or {}
                if controller.get("kind") in {"you", "controllerOf"} and \
                        (controller.get("object") or {"kind": "self"}).get("kind") == "self":
                    return True
        return False

    def grants(self, side: str, name: str, index: int) -> list[tuple[Mapping[str, Any], str, str]]:
        """Keywords an ability grants until end of turn, read from the rule's effects (the v1
        graph keeps no edge for them): to a chosen creature or to the source itself. A grant in the
        branch of a chosen mode counts when the move being built chooses that mode
        (`self._only_mode`), with the pumps of its branch."""
        rules = [r for r in self.definitions.get(side, {}).get(name, {}).get("rules") or [] if isinstance(r, Mapping)]
        if index >= len(rules):
            return []
        out: list[tuple[Mapping[str, Any], str, str]] = []
        animation = _animation(self.definitions.get(side, {}).get(name) or {})
        if animation is not None and animation[0] == index and (side, name + ANIMATED) in self.net.kinds:
            return out  # the keywords it gives itself as it becomes a creature are its kind's
        effects = list(_modal_effects(rules[index].get("effects")))
        for effect, selection in effects:
            if effect.get("kind") not in {"grantKeyword", "grantAbility"}:
                continue
            if selection is not None and (self._only_mode is None or selection[0] != self._only_mode[0] or
                                          selection[1] not in self._only_mode[1]):
                continue  # a mode this move does not choose (or a modal ability the net does not split)
            target = str((effect.get("object") or {}).get("kind"))
            choices: list[str] | None = None
            if effect.get("kind") == "grantAbility":
                ability = effect["ability"] if isinstance(effect.get("ability"), Mapping) else {}
                if ability.get("kind") != "keywordAbility":
                    continue  # an activated or mana ability: `granted_abilities`, `sagas`
                inner = ability["ability"] if isinstance(ability.get("ability"), Mapping) else {}
                # protection from a colour, or from the colour chosen as it resolves: one
                # keyword per colour that may be chosen (`expand_picks` makes one variant each)
                choices = _protection_choices(inner, [e for e, _ in effects])
                if not choices or (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn" or \
                        target not in {"chosenTarget", "self", "eachPermanent"}:
                    self.net.unclassified[f"grant:{inner.get('kind')}:{target}"] += 1
                    continue
                keyword = choices[0]
            else:
                keyword = GRANTED.get(str(effect.get("keyword")), str(effect.get("keyword")))
            if (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn" or \
                    target not in {"chosenTarget", "self", "eachPermanent"} or \
                    (not is_combat_keyword(keyword) and keyword != "cantBlock") or \
                    (target == "eachPermanent" and keyword == "cantBlock"):
                self.net.unclassified[f"grant:{keyword}:{target}"] += 1
                continue
            same = [e for e, mode in effects if mode in {None, selection} and
                    e.get("kind") == "modifyPowerToughness" and target == "chosenTarget" and
                    (e.get("object") or {}).get("id") == (effect.get("object") or {}).get("id") and
                    (e.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn"]
            values = [(same[0].get(key) or {}) for key in ("power", "toughness")] if len(same) == 1 else []
            pump = tuple(_number(v.get("value")) for v in values) \
                if values and all(v.get("kind") == "integer" for v in values) and _number(values[1].get("value")) >= 0 \
                else None  # +X/+Y on the same chosen creature
            out.append(({**effect, "from": f"ability:{side}:{name}:{index}", "source": name,
                         **({"pump": pump} if pump else {}),
                         **({"choices": choices} if choices and len(choices) > 1 else {})}, "grant", keyword))
        return out

    def expand_picks(self, base: Transition, picks: list[tuple[Mapping[str, Any], str, str]]) -> list[Transition]:
        """A move that takes a card by name: one transition per card of the side's list that
        matches its filter (all outcomes kept), the other arcs shared. Then a move that targets
        an opponent's creature: `expand_targets`."""
        targets = [p for p in picks if p[1] == "target"]
        grants = [p for p in picks if p[1] == "grant"]
        out = self._expand_picked(base, [p for p in picks if p[1] not in {"target", "grant", "ownLand", "discard"}])
        if any(p[1] == "ownLand" for p in picks):
            out = [variant for t in out for variant in self._own_land_returns(t)]
        for owner in sorted({p[2] for p in picks if p[1] == "discard"}):
            out = [variant for t in out for variant in self._named_discards(t, owner)]
        # a pump that comes with a keyword lands on my creature through the grant (`expand_grant`),
        # from the untargeted base: the target variants leave both to it
        self._grant_pump = any(effect.get("pump") for effect, _, _ in grants[:2])
        self._bare_pumps = set()
        if targets and base.provenance.get("fused"):
            # a fused split spell: each half's target chosen as its own (CR 702.102c); the first
            # target edge of each half's rule. The cast takes the first half's target; each later
            # half's is a choice of its own right after (`_fused_half`): the variants add up,
            # one per target of each half, where a variant per pair would multiply them
            halves: dict[str, Mapping[str, Any]] = {}
            for edge, _, _ in targets:
                head = re.match(r"rules\[\d+\]", str(edge.get("provenance", {}).get("path", "")))
                halves.setdefault(head.group(0) if head else "", edge)
            first, *later = halves.values()
            out = [variant for t in out for variant in self.expand_targets(t, first)]
            for index, edge in enumerate(later, 1):
                out = self._fused_half(base, out, edge, index)
        elif targets:
            edges = self._modal_target_edges(base, [p[0] for p in targets])
            # each mode's variants; the base once. A creature two modes may target (destroy it or
            # return it) gets a variant per mode: the later mode's carries its name. Two targeted
            # effects of one mode ("3 damage to target player, 3 to up to one target creature")
            # each keep theirs: the later effect's carries its place among them
            by_id: dict[str, Transition] = {}
            for e, edge in enumerate(edges):
                mode = self._edge_mode(base, edge)
                for variant in (v for t in out for v in self.expand_targets(t, edge)):
                    if variant.id in by_id and by_id[variant.id] is not variant and \
                            any(arc not in by_id[variant.id].outputs for arc in variant.outputs):
                        renamed = replace(variant, id=f"{variant.id}#{mode if mode is not None else f'e{e}'}")
                        if variant.id in self.target_bases:
                            self.target_bases[renamed.id] = self.target_bases[variant.id]
                        variant = renamed
                    by_id.setdefault(variant.id, variant)
            out = list(by_id.values())
        for effect, _, keyword in grants[:2]:
            if effect.get("choices"):
                # one keyword chosen as it resolves (a colour): a variant per choice, the moves
                # every choice shares (the base kept) once. On its own source, again on each kind
                # the choices made, until no new kind: one creature may gain a second colour
                chosen: dict[str, Transition] = {}
                while True:
                    known = len(self.net.kinds)
                    for t in out:
                        for choice in effect["choices"]:
                            for variant in self.expand_grant(t, effect, choice):
                                chosen.setdefault(variant.id, variant)
                    if len(self.net.kinds) == known or (effect.get("object") or {}).get("kind") != "self":
                        break
                out = list(chosen.values())
                continue
            out = [variant for t in out for variant in self.expand_grant(t, effect, keyword)]
        kept = [t for t in out if t.id not in self._bare_pumps]
        self._grant_pump, self._bare_pumps = False, set()
        return kept or out

    def _exile_link(self, base: Transition, edge: Mapping[str, Any], effect: str, q: str,
                    card: str) -> list[tuple[str, Lin]]:
        """An exile linked to its source: a `held:` token for the card. With `linkToSource`, the
        source's own leave trigger returns it (`exile_returns`); with `until` the source leaves
        the battlefield (CR 610.3), it returns as soon as the source has left (`until_returns`)."""
        if effect != "exilePermanent":
            return []
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        node = _node_at(source.get("rules"), str((edge.get("provenance") or {}).get("path", "")))
        if not isinstance(node, Mapping):
            return []
        until = (node.get("until") or {}).get("kind") == "sourceLeavesBattlefield"
        if not node.get("linkToSource") and not until:
            return []
        place = self.net.place(f"held:{base.side}:{base.card}:{q}:{card}", "rule", str(base.side))
        if until:
            self.until_links.add(place)
        return [(place, const(1))]

    def exile_returns(self) -> None:
        """A card exiled until its source leaves (CR 610.3): the source's leave trigger (a
        `moveCards` of `cardsExiledWithSource` to the battlefield) returns one card it holds, as a
        permanent entering under its owner's control. An Aura is put onto a creature, not cast and
        not targeting (CR 303.4f): onto any kind its cast may enchant, hexproof or not; with no
        creature it stays in exile. With nothing held the trigger does nothing."""
        held: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place in sorted(p for p in self.net.places if p.startswith("held:")):
            _, side, card, _ = place.split(":", 3)
            held[(side, card)].append(place)
        for t in list(self.net.transitions.values()):
            if t.kind != "trigger" or t.side is None or (str(t.side), str(t.card)) not in held:
                continue
            side, card = str(t.side), str(t.card)
            rule = _node_at((self.definitions.get(side, {}).get(card) or {}).get("rules"),
                            str(t.provenance.get("path", "")).split(".", 1)[0])
            effects = rule.get("effects") if isinstance(rule, Mapping) else None
            if not any(isinstance(e, Mapping) and e.get("kind") == "moveCards" and
                       (e.get("cards") or {}).get("kind") == "cardsExiledWithSource" for e in effects or []):
                continue
            places = held[(side, card)]
            for place in places:
                q, name = place.split(":", 4)[3:]
                definition = self.definitions.get(q, {}).get(name)
                if definition is None:
                    continue
                back = [(place, const(1)), (f"exile:{q}", const(1))]
                entering = self.enter_arcs(q, name, definition)
                if _is_type(definition, "Aura") or "Aura" in str(definition.get("typeLine") or ""):
                    attachments = self.attach_arcs.get((q, name)) or []
                    if not attachments:
                        attachments = [(kind, [], [(f"bf:{s}:{kind}", const(1))],
                                        [(f"enchants:{q}:{name}:{s}:{kind}", const(1))]
                                        if f"enchants:{q}:{name}:{s}:{kind}" in self.net.places else [])
                                       for (s, kind), info in sorted(self.net.kinds.items())
                                       if f"bf:{s}:{kind}" in self.net.places and not info.get("token")]
                    if q == "opponent" and side != q:
                        # it enters under its owner's control: they choose what it enchants (CR
                        # 303.4f), an owed choice of theirs (`owes`) once my trigger returns it
                        owed = self.net.place(f"owed:{q}:attach:{name}", "rule", q)
                        self.net.add(replace(t, id=f"{t.id}^{name}", guards=list(t.guards),
                                             inputs=[*t.inputs, *back], outputs=[*t.outputs, (owed, const(1))],
                                             provenance={**t.provenance, "returns": name}))
                        for kind, inputs, reads, outputs in attachments:
                            on = next((p.split(":")[1] for p, _ in [*inputs, *reads] if p.startswith("bf:")), q)
                            self.net.add(Transition(
                                f"attach:{q}:{name}@{on}:{kind}", "trigger", q, name, f"{name} enchants {on}'s {kind}",
                                inputs=[(owed, const(1)), *inputs], reads=list(reads), outputs=[*entering, *outputs],
                                provenance={"card": name, "owes": owed, "enchants": kind}))
                        continue
                    for kind, inputs, reads, outputs in attachments:
                        self.net.add(replace(t, id=f"{t.id}^{name}@{kind}", guards=list(t.guards),
                                             inputs=[*t.inputs, *back, *inputs],
                                             reads=[*t.reads, *reads], outputs=[*t.outputs, *entering, *outputs],
                                             provenance={**t.provenance, "returns": name, "enchants": kind}))
                    continue
                self.net.add(replace(t, id=f"{t.id}^{name}", guards=list(t.guards), inputs=[*t.inputs, *back],
                                     outputs=[*t.outputs, *entering], provenance={**t.provenance, "returns": name}))
            # holding a card, the trigger returns one: its plain resolution only with none held
            first, rest = places[0], tuple((-1.0, p, False) for p in places[1:])
            t.guards.append(Guard(first, "<=", Lin(0.0, rest, floor=-1e9)))

    def _named_discards(self, base: Transition, owner: str) -> list[Transition]:
        """A discard of one card (an effect's, not a cost's): which card the discarding player
        chooses. One variant per card of the owner's list, from `hand:{owner}:{card}` to its
        graveyard by name; the unnamed move stays for an empty hand, or one holding a card the
        net does not name (a hidden one), so the named hand never outlives the count."""
        names = sorted(self.definitions.get(owner, {}))
        if not names:
            return [base]
        named = tuple((1.0, f"hand:{owner}:{card}", False) for card in names)
        # every variant is marked (`discardNamed`): `own_discards_named` leaves them as they are
        marked = {**base.provenance, "discardNamed": owner}
        out = [
            replace(base, guards=[*base.guards, Guard(f"hand:{owner}", ">=", Lin(1.0, named))],
                    provenance=marked),  # an unnamed one
            replace(base, id=f"{base.id}~discard:none", guards=[*base.guards, Guard(f"hand:{owner}", "<=", const(0))],
                    provenance=marked),
        ]
        for card in names:
            out.append(replace(base, id=f"{base.id}~discard:{card}", inputs=[*base.inputs, (f"hand:{owner}:{card}", const(1))],
                               outputs=[*base.outputs, (f"gy:{owner}:{card}", const(1))],
                               provenance={**marked, "discards": card}))
        return out

    def _own_land_returns(self, base: Transition) -> list[Transition]:
        """A land its controller returns to hand ("return a land you control to its owner's
        hand", a bounce land's enter trigger): one variant per land card of the side, ready or
        tapped; the move's own land as it enters is one of them (it goes back at once)."""
        side, card = str(base.side), str(base.card)
        out: list[Transition] = []
        for name, definition in sorted(self.definitions.get(side, {}).items()):
            if not _is_type(definition, "Land"):
                continue
            back = [(f"hand:{side}:{name}", const(1)), (f"hand:{side}", const(1))]
            if name == card:
                # itself, as it enters: its entering arcs give way to the hand
                entering = next((p for p, _ in base.outputs if p.split(":", 2)[2:] == [name]
                                 and p.split(":", 1)[0] in BATTLEFIELD_ZONES), None)
                if entering is not None:
                    gone = {entering, f"lands:{side}", f"perms:{side}"}
                    out.append(replace(base, id=f"{base.id}^itself", outputs=[
                        *[(p, w) for p, w in base.outputs if p not in gone], *back],
                        provenance={**base.provenance, "returns": name}))
            for zone in ("bf", "tapped"):
                out.append(replace(base, id=f"{base.id}^{name}{'' if zone == 'bf' else '@' + zone}", inputs=[
                    *base.inputs, (f"{zone}:{side}:{name}", const(1)), (f"lands:{side}", const(1)),
                    (f"perms:{side}", const(1))], outputs=[*base.outputs, *back],
                    provenance={**base.provenance, "returns": name}))
        return out or [base]

    def _other_mode(self, definition: Mapping[str, Any], path: str) -> bool:
        """The effect at `path` belongs to a mode other than those the move being built chooses
        (`self._only_mode`: the decision and the modes), under its `selectionContains` condition."""
        if self._only_mode is None:
            return False
        head = re.match(r"(rules\[\d+\]\.effects\[\d+\])", path)
        node = _node_at(definition.get("rules"), head.group(1)) if head else None
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        selection = condition.get("selection") or {}
        return condition.get("kind") == "selectionContains" and \
            selection.get("decisionId") == self._only_mode[0] and str(condition.get("value")) not in self._only_mode[1]

    def _edge_mode(self, base: Transition, edge: Mapping[str, Any]) -> str | None:
        """The mode (a `selectionContains` value) whose conditional holds the effect of `edge`."""
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        head = re.match(r"rules\[\d+\]\.effects\[\d+\]", str(edge.get("provenance", {}).get("path", "")))
        effect = _node_at(source.get("rules"), head.group(0)) if head else None
        condition = effect.get("condition") or {} if isinstance(effect, Mapping) else {}
        return str(condition["value"]) if condition.get("kind") == "selectionContains" and "value" in condition else None

    def _modal_target_edges(self, base: Transition, edges: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        """The target edges whose variants are expanded: the first one; or, for a spell whose
        caster chooses one mode (a `chooseModes` of at most 1) with a target in each mode's
        effect, the first edge of each mode, as one mode or the other happens (CR 700.2)."""
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        modes: dict[str, Mapping[str, Any]] = {}
        for edge in edges:
            path = str(edge.get("provenance", {}).get("path", ""))
            head = re.match(r"(rules\[\d+\])\.effects\[\d+\]", path)
            effect = _node_at(source.get("rules"), head.group(0)) if head else None
            condition = (effect or {}).get("condition") or {} if isinstance(effect, Mapping) else {}
            rule = _node_at(source.get("rules"), head.group(1)) if head else None
            chosen = (condition.get("selection") or {}).get("decisionId")
            decisions = ((rule or {}).get("declaration") or {}).get("decisions") or [] if isinstance(rule, Mapping) else []
            choose = next((d for d in decisions if isinstance(d, Mapping) and d.get("id") == chosen
                           and d.get("kind") == "chooseModes"), None)
            if (effect or {}).get("kind") != "conditional" or condition.get("kind") != "selectionContains" or \
                    choose is None or _number((choose.get("maximum") or {}).get("value")) != 1:
                return edges[:1]
            modes.setdefault(str(condition.get("value")), edge)
        return list(modes.values())

    def expand_grant(self, base: Transition, effect: Mapping[str, Any], keyword: str) -> list[Transition]:
        """A keyword until end of turn: one variant per creature kind that may get it (the
        source's own kind, or any creature of mine; "can't block" any creature of the
        opponent's). Haste readies a summoning-sick creature; "can't block" puts the creature
        out of the blocks, as tapped; any other keyword moves one creature to a derived kind
        `kind+keyword` (the same body with the keyword), which is its base kind again in the
        cleanup step. A chosen target keeps the base move too (no target, or another use)."""
        target = effect.get("object") or {}
        if target.get("kind") == "chosenTarget" and target.get("id") and \
                base.provenance.get("targetId") == str(target.get("id")):
            return self._grant_on_target(base, keyword)
        side = base.side or str(effect["from"]).split(":")[1]
        if effect.get("object", {}).get("kind") == "eachPermanent":
            return [self._grant_each(base, side, effect, keyword)]
        own = effect.get("object", {}).get("kind") == "self"
        granted = base.provenance.get("granted")
        if own and isinstance(granted, str) and granted in {p for p, _ in base.outputs}:
            return [self._grant_again(base, granted, keyword)]
        other = defender_of(self.net, side)
        out = [] if own else [base]
        pump = effect.get("pump")
        for (q, kind), info in sorted(self.net.kinds.items()):
            if kind in UNKNOWN_KINDS:
                continue
            if has_keyword(info["keywords"], keyword):
                continue  # it has it already (a protection merged with others included)
            if q == side and own and keyword != "cantBlock" and (info.get("base") or kind) == effect.get("source"):
                # the source itself, ready, tapped or just arrived: it keeps its place (a kind of
                # it that has the keyword already: below; one that lost its abilities has none)
                if not info.get("blank") and not has_keyword(info["keywords"], keyword):
                    out += self._grant_self(base, q, kind, info, keyword, pump)
                continue
            moved = list(base.outputs)
            if keyword == "cantBlock":
                if q != other:
                    continue
                inputs, outputs = [(f"bf:{q}:{kind}", const(1))], [(f"tapped:{q}:{kind}", const(1))]
            elif q != side or own:
                continue
            elif keyword == "haste":
                inputs, outputs = [(f"new:{q}:{kind}", const(1))], [(f"bf:{q}:{kind}", const(1))]
            elif info.get("blank"):
                continue  # one that lost its abilities this turn gains no kind of its own (`_blank_kind`)
            elif keyword.startswith(PROTECTION) and \
                    len(protected_colors([*info["keywords"], keyword])) > STACKED_PROTECTIONS:
                continue  # past the colours the net stacks (`STACKED_PROTECTIONS`), as on the source
            else:
                derived = self._keyword_derived(q, kind, info, keyword)
                inputs, outputs = [(f"bf:{q}:{kind}", const(1))], [(f"bf:{q}:{derived}", const(1))]
                # the same ability's pump on it follows it; its lasting bonuses are read from its
                # parent kinds (`lineage`), not copied: a copy adds up on each move, and the relaxed
                # h then overrates every grant
                pumped = {f"{zone}:{q}:{kind}": f"{zone}:{q}:{derived}" for zone in ("boostEot", "toughEot")}
                moved = [(pumped.get(place, place), weight) for place, weight in moved] if own else moved
                if pump and keyword != "cantBlock":
                    # the same chosen creature gets the pump: on its kind, in place of the side-wide
                    # power the base gives my creatures, toughness included
                    wide = next((arc for arc in moved if arc[0] == f"powerEot:{side}"
                                 and arc[1].constant() == pump[0]), None)
                    moved = [arc for arc in moved if arc is not wide]
                    derived_info = self.net.kinds[(q, derived)]
                    if self._several(q, derived, derived_info) and not derived_info.get("pumped") and \
                            tuple(pump) != (0.0, 0.0):
                        # on that creature alone (CR 613.1), not on the others of its derived kind:
                        # its pumped kind, the body raised until cleanup (`pumped_kind`)
                        derived = pumped_kind(self.net, q, derived, (float(pump[0]), float(pump[1])))
                        outputs = [(f"bf:{q}:{derived}", const(1))]
                    else:
                        moved += [(f"boostEot:{q}:{derived}", carried_const(pump[0])),
                                  (f"toughEot:{q}:{derived}", carried_const(pump[1]))]
            out.append(Transition(
                f"{base.id}+{keyword}@{kind}", base.kind, base.side, base.card, f"{base.label}: {kind} gets {keyword}",
                inputs=[*base.inputs, *inputs], reads=list(base.reads), guards=list(base.guards),
                outputs=[*moved, *outputs], generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "grant": keyword, "kind": kind},
            ))
            if keyword not in {"cantBlock", "haste"} and not own and q == side:
                # the creature of mine it goes on may be tapped, just arrived, or attacking and not
                # blocked yet: it keeps its place, as its derived kind (a blocked attacker and a
                # blocker are paired by kind, `pair:`, and keep theirs)
                for zone in ("tapped", "new", "atk"):
                    out.append(Transition(
                        f"{base.id}+{keyword}@{kind}@{zone}", base.kind, base.side, base.card,
                        f"{base.label}: {kind} gets {keyword}",
                        inputs=[*base.inputs, (f"{zone}:{q}:{kind}", const(1))], reads=list(base.reads),
                        guards=list(base.guards), outputs=[*moved, (f"{zone}:{q}:{derived}", const(1))],
                        generic=base.generic, max_fires=base.max_fires,
                        provenance={**base.provenance, "grant": keyword, "kind": kind}))
        if own:
            # a kind of the source that has the keyword already (an earlier activation made it,
            # or it has it printed): the ability may still be activated, its costs paid, with
            # nothing to move; its pump lands on that kind
            for (q, kind), info in sorted(self.net.kinds.items()):
                if q != side or kind in UNKNOWN_KINDS or not has_keyword(info["keywords"], keyword) or \
                        info.get("blank") or (info.get("base") or kind) != effect.get("source"):
                    continue
                source_kind = str(info.get("base") or kind)
                # the source is this kind now: its presence, its tap and its pump read this kind
                here = {f"{zone}:{q}:{source_kind}": f"{zone}:{q}:{kind}"
                        for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")}
                reads = [(here.get(p, p), w) for p, w in base.reads]
                if not any(p == f"bf:{q}:{kind}" for p, _ in reads):
                    reads.append((f"bf:{q}:{kind}", const(1)))
                out.append(Transition(
                    f"{base.id}+{keyword}@{kind}", base.kind, base.side, base.card,
                    f"{base.label}: {kind} has {keyword} already",
                    inputs=[(here.get(p, p), w) for p, w in base.inputs], reads=reads,
                    guards=list(base.guards), outputs=[(here.get(p, p), w) for p, w in base.outputs],
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**base.provenance, "grant": keyword, "kind": kind, "again": True},
                ))
        return out or [base]

    def _grant_self(self, base: Transition, q: str, kind: str, info: Mapping[str, Any], keyword: str,
                    pump: Any = None) -> list[Transition]:
        """A keyword the source gives itself until end of turn, from wherever it is out of combat
        (ready, tapped, or just arrived, as a trigger may find it): haste readies it when it just
        arrived and leaves it where it is otherwise; another keyword moves it to its derived kind
        in the same zone, the ability's pump on it following. The place it ends in is recorded
        (`granted`), so a second keyword from the same ability acts on it (`_grant_again`). A kind
        derived from the source (a keyword it gained before) is the source now: the move's reads
        of the source (its presence, its tap, its pump) read that kind, as a kind that has the
        keyword already does in `expand_grant`."""
        source_kind = str(info.get("base") or kind)
        if keyword.startswith(PROTECTION) and \
                len(protected_colors([*info["keywords"], keyword])) > STACKED_PROTECTIONS:
            return []  # past the colours the net stacks (`STACKED_PROTECTIONS`)
        here = {f"{zone}:{q}:{source_kind}": f"{zone}:{q}:{kind}"
                for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")} if source_kind != kind else {}
        unmoved = base
        out = []
        for zone in IDLE_ZONES:
            place = f"{zone}:{q}:{kind}"
            if here:
                # its presence is read where it is (the base kind's, `untapped_source`)
                present = {**here, f"bf:{q}:{source_kind}": place}
                base = replace(unmoved, inputs=[(here.get(p, p), w) for p, w in unmoved.inputs],
                               reads=[(present.get(p, p), w) for p, w in unmoved.reads],
                               outputs=[(here.get(p, p), w) for p, w in unmoved.outputs])
            moved = list(base.outputs)
            if keyword == "haste":
                ending = f"bf:{q}:{kind}" if zone == "new" else place
            else:
                derived = self._keyword_derived(q, kind, info, keyword)
                ending = f"{zone}:{q}:{derived}"
                pumped = {f"{eot}:{q}:{kind}": f"{eot}:{q}:{derived}" for eot in ("boostEot", "toughEot")}
                moved = [(pumped.get(p, p), w) for p, w in moved]
                if pump:
                    # the ability's pump lands on it, toughness included, in place of the side-wide power
                    wide = next((arc for arc in moved if arc[0] == f"powerEot:{q}" and arc[1].constant() == pump[0]),
                                None)
                    moved = [arc for arc in moved if arc is not wide] + \
                        [(f"boostEot:{q}:{derived}", carried_const(pump[0])),
                         (f"toughEot:{q}:{derived}", carried_const(pump[1]))]
            out.append(Transition(
                f"{base.id}+{keyword}@{kind}{'' if zone == 'bf' else '@' + zone}", base.kind, base.side, base.card,
                f"{base.label}: {kind} gets {keyword}",
                inputs=[*base.inputs, (place, const(1))], reads=list(base.reads), guards=list(base.guards),
                outputs=[*moved, (ending, const(1))], generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "grant": keyword, "kind": kind, "granted": ending}))
        return out

    def _grant_again(self, base: Transition, granted: str, keyword: str) -> Transition:
        """A second keyword the same ability gives its source: it acts on the creature the first
        one moved (`granted`), in place of another creature of the kind."""
        zone, q, kind = granted.split(":", 2)
        info = self.net.kinds.get((q, kind)) or {"power": 0.0, "toughness": 0.0, "keywords": set()}
        ending = granted
        moved = list(base.outputs)
        if keyword == "haste":
            ending = f"bf:{q}:{kind}" if zone == "new" else granted
        elif not has_keyword(info.get("keywords", ()), keyword):
            derived = self._keyword_derived(q, kind, info, keyword)
            ending = f"{zone}:{q}:{derived}"
            pumped = {f"{eot}:{q}:{kind}": f"{eot}:{q}:{derived}" for eot in ("boostEot", "toughEot")}
            moved = [(pumped.get(p, p), w) for p, w in moved]
        moved = [(ending if p == granted else p, w) for p, w in moved]
        return Transition(
            f"{base.id}+{keyword}", base.kind, base.side, base.card, f"{base.label}: it gets {keyword}",
            inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards), outputs=moved,
            generic=base.generic, max_fires=base.max_fires,
            provenance={**base.provenance, "grant": keyword, "kind": ending.split(":", 2)[2], "granted": ending})

    def _blank_kind(self, q: str, kind: str, info: Mapping[str, Any], colors: str | None, power: float | None,
                    toughness: float | None) -> str:
        """The kind a creature of `kind` is in once it lost all abilities until end of turn (CR
        613.1f) and became `colors` (mana letters; None: its own) with base `power`/`toughness`
        (None: its own): no keywords, its colours set (`colorsSet`, read by `kind_colors` for
        protection in blocks), its body the new one; its bonuses read on the kinds it came from
        (`lineage`, CR 613.4c), its base kind again in the cleanup step. Its abilities are not
        the source's own any more (`blank`).

        One such kind per kind the creature goes back to in cleanup (`base`), whatever it was
        before: a keyword it gained this turn is lost with the rest, so the same creature blanked
        from `kind+deathtouch` or blanked twice is in the same kind, the parents joined (as
        `derive_kind` joins them). `kind` itself when it is that kind already (nothing changes).
        A blank kind derives no other: a keyword granted to it later in the turn (which would
        apply, CR 613.7) is not read, so blanks stay one kind per creature and body. Bounded
        approximation: it narrows the lines of the player granting that keyword (the opponent's
        too: an answer the net may miss, which the Engine's check of a proof finds)."""
        root = str(info.get("base") or kind)
        p = float(info["power"] if power is None else power)
        t = float(info["toughness"] if toughness is None else toughness)
        if colors is None and info.get("colorsSet") is not None:
            colors = "".join(c for c in "WUBRG" if c in info["colorsSet"])
        name = f"{root}+blank:{'' if colors is None else colors or 'C'}:{p:g}/{t:g}"
        parents = lineage(kind, info)
        made = self.net.kinds.get((q, name))
        if made is None:
            register_kind(self.net, q, name, power=p, toughness=t, keywords=(), card=info.get("card"))
            self.net.kinds[(q, name)].update(
                cardCopy=info.get("cardCopy", False), token=info.get("token", False), parents=parents,
                base=root, blank=True, **({"colorsSet": frozenset(colors)} if colors is not None else {}))
        elif name != kind:
            known = tuple(made.get("parents") or ())
            joined = (*known[:-1], *(k for k in parents if k not in known and k != name))
            made["parents"] = (*joined, root) if joined[-1:] != (root,) else joined
        return name

    def _keyword_derived(self, q: str, kind: str, info: Mapping[str, Any], keyword: str) -> str:
        """The kind `kind+keyword`: the same body with the keyword (a node of the kind lattice,
        `derive_kind`), its base kind again in cleanup."""
        derived = derive_kind(self.net, q, kind, [keyword], power=info["power"], toughness=info["toughness"])
        self.net.kinds[(q, derived)].setdefault("base", info.get("base") or kind)
        return derived

    def _grant_each(self, base: Transition, side: str, effect: Mapping[str, Any], keyword: str) -> Transition:
        """A keyword until end of turn for each creature a filter accepts (CR 611.2c: the creatures
        there now): every creature of each such kind out of combat moves to its derived kind
        `kind+keyword` (haste readies the summoning-sick ones), with its damage and its bonuses
        until end of turn, the same ability's pump included. A creature in combat keeps its kind."""
        from .graph import other

        target = effect.get("object") or {}
        player = (target.get("player") or {}).get("kind")
        if player == "chosenTarget":
            # "creatures target player controls": the player the keyword serves, the caster for a
            # combat keyword, the other player for a restriction ("can't attack")
            player = "opponent" if keyword in RESTRICTIONS else "you"
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        transfers = list(base.transfers)
        moves: dict[str, str] = {}
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q not in sides or kind in UNKNOWN_KINDS or has_keyword(info["keywords"], keyword) or \
                    (target.get("where") and definition is not None and not self.kind_accepts(definition, info, target["where"])):
                continue
            if keyword == "haste":
                transfers.append((f"new:{q}:{kind}", f"bf:{q}:{kind}"))
                continue
            if info.get("blank"):
                continue  # it keeps its blank kind (`_blank_kind`)
            derived = self._keyword_derived(q, kind, info, keyword)
            moves.update({f"{zone}:{q}:{kind}": f"{zone}:{q}:{derived}"
                          for zone in (*IDLE_ZONES, "dmg", "dmgEach", "boostEot", "toughEot")})
        transfers += list(moves.items())
        # outputs are added after the transfers: the pump lands where its creatures went (the other
        # arcs kept as they are: `player_variants` knows the arcs aimed at a player by identity)
        outputs = [(moves[arc[0]], arc[1]) if arc[0].startswith(("boostEot:", "toughEot:")) and arc[0] in moves
                   else arc for arc in base.outputs]
        return replace(base, inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                       outputs=outputs, transfers=transfers, provenance={**base.provenance, "grant": keyword})

    def _grant_on_target(self, base: Transition, keyword: str) -> list[Transition]:
        """A keyword granted to the creature the move already targets (`_follow_target`): it goes
        to the kind that creature is in after the move, and to no other. A creature the move
        brings in (a stolen one, ready) gets it on arrival; one that stays gets it where it is.
        Haste on a creature that arrives ready changes nothing; on one that left, nothing."""
        where = base.provenance.get("targetKind")
        if not where:
            return [base]
        q, kind = str(where[0]), str(where[1])
        info = self.net.kinds.get((q, kind))
        if info is None or has_keyword(info["keywords"], keyword) or info.get("blank") and keyword not in {"haste", "cantBlock"}:
            return [base]  # it has it already; one that lost its abilities keeps its kind (`_blank_kind`)

        def mine(place: str) -> bool:
            # where the creature is (not its pump or bookkeeping places)
            return place.split(":", 2)[1:] == [q, kind] and place.split(":", 1)[0] in BATTLEFIELD_ZONES

        made = next((p for p, _ in base.outputs if mine(p)), None)
        held = next((p for p, _ in (*base.reads, *base.inputs) if mine(p)), None)
        zone = (made or held or f"bf:{q}:{kind}").split(":", 1)[0]
        if keyword == "haste":
            if zone != "new":
                return [base]  # ready already: haste lifts summoning sickness only
            destination = f"bf:{q}:{kind}"
        elif keyword == "cantBlock":
            if zone not in IDLE_ZONES:
                return [base]
            destination = f"tapped:{q}:{kind}"  # out of the blocks, as tapped
        else:
            # a creature the same move pumped alone (`_pump_variants`) is in its pumped kind: the
            # keyword kind of the kind it came from, pumped alike
            origin = str(base.provenance.get("target")) if base.provenance.get("pumpedKind") == kind and \
                info.get("pumped") and (q, str(base.provenance.get("target"))) in self.net.kinds else kind
            first = self.net.kinds[(q, origin)]
            derived = derive_kind(self.net, q, origin, [keyword], power=first["power"], toughness=first["toughness"])
            self.net.kinds[(q, derived)].setdefault("base", first.get("base") or origin)
            if origin != kind:
                derived = pumped_kind(self.net, q, derived, (info["power"] - first["power"],
                                                             info["toughness"] - first["toughness"]))
            destination = f"{zone}:{q}:{derived}"
        source = f"{zone}:{q}:{kind}"
        if made is not None:
            outputs = [(destination if p == made else p, w) for p, w in base.outputs]
            inputs = list(base.inputs)
        else:
            inputs, outputs = [*base.inputs, (source, const(1))], [*base.outputs, (destination, const(1))]
        return [Transition(
            f"{base.id}+{keyword}", base.kind, base.side, base.card, f"{base.label}: it gets {keyword}",
            inputs=inputs, reads=list(base.reads), guards=list(base.guards), outputs=outputs,
            generic=base.generic, max_fires=base.max_fires,
            provenance={**base.provenance, "grant": keyword,
                        "kind": str(base.provenance.get("target")) if base.provenance.get("pumpedKind") == kind
                        else kind},
        )]

    def _count_guard(self, side: str, kind: str, op: str, n: float) -> Guard:
        """A guard that `side` has at most one (`<=`, n 1) or at least `n` (`>=`) creatures of
        `kind` in play; its terms are read again once the pair places exist (`build`). An upper
        bound is one the relaxed h ignores (`prohibition`): a creature of the kind may leave later,
        and h stays a bound."""
        others = tuple((-1.0, f"{zone}:{side}:{kind}", False) for zone in IN_PLAY_ZONES if zone != "bf")
        guard = Guard(f"bf:{side}:{kind}", op, Lin(n, others, floor=-BIG_GUARD),
                      "prohibition" if op == "<=" else "structural")
        self._count_guards.append((guard, side, kind, n))
        return guard

    def _pump_variants(self, base: Transition, q: str, kind: str, info: Mapping[str, Any],
                       pump: tuple[float, float], kept: list[tuple[str, Expr]], ident: tuple[str, str],
                       provenance: Mapping[str, Any]) -> list[Transition]:
        """+X/+Y until end of turn on one target creature of `q`'s `kind` (CR 611.2c, 613.1: on that
        object alone), one variant per place it may be in (`ident`: its id before and after the place), `kept` the
        base move's other outputs:

        - a kind its side holds once: the kind's end-of-turn bonus (`boostEot`, `toughEot`) is
          that creature's;
        - a kind that may have several: the creature moves to its pumped kind (`pumped_kind`), its
          body raised until cleanup, the others of the kind as they were. A blocker stays in its
          block (paired by kind), and a creature pumped already is in a pumped kind: for those the
          kind's bonus, only while the kind has no other creature in play; for a move of the
          opponent's on their own creature, also with more of the kind (every one of them pumped:
          more than the real effect, on the opponent's side only).
        """
        bonus = [(f"boostEot:{q}:{kind}", carried_const(pump[0])), (f"toughEot:{q}:{kind}", carried_const(pump[1]))]
        several = self._several(q, kind, info)
        movable = several and pump != (0.0, 0.0) and not info.get("pumped") and not info.get("animated")
        out: list[Transition] = []
        for zone in (*IDLE_ZONES, "atk", "blocking"):
            place = f"{zone}:{q}:{kind}"
            if place not in self.net.places:
                continue
            label = f"{base.label} -> {kind}"
            name = f"{ident[0]}{'' if zone == 'bf' else '@' + zone}{ident[1]}"
            if movable and zone != "blocking":
                into = pumped_kind(self.net, q, kind, pump)
                out.append(Transition(
                    name, base.kind, base.side, base.card, f"{label} (that one pumped)",
                    inputs=[*base.inputs, (place, const(1))], reads=list(base.reads), guards=list(base.guards),
                    outputs=[*kept, (f"{zone}:{q}:{into}", const(1))], generic=base.generic,
                    max_fires=base.max_fires, provenance={**provenance, "pumpedKind": into}))
                continue
            alone = [self._count_guard(q, kind, "<=", 1.0)] if several else []
            out.append(Transition(
                name, base.kind, base.side, base.card, label,
                inputs=list(base.inputs), reads=[*base.reads, (place, const(1))], guards=[*base.guards, *alone],
                outputs=[*kept, *bonus], generic=base.generic, max_fires=base.max_fires, provenance=dict(provenance)))
            if several and base.side != "me" and q == base.side:
                out.append(Transition(
                    f"{name}:kind", base.kind, base.side, base.card, f"{label} (each of the kind)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, self._count_guard(q, kind, ">=", 2.0)],
                    outputs=[*kept, *bonus], generic=base.generic, max_fires=base.max_fires,
                    provenance=dict(provenance)))
        return out

    def _fused_half(self, base: Transition, casts: list[Transition], edge: Mapping[str, Any],
                    index: int) -> list[Transition]:
        """A later half of a fused split spell (`_fused_definition`) whose target is chosen as its
        own: the cast leaves a waiting choice (`trig:side:card:fuse<index>`, its controller's to
        make before anything else, as a trigger waiting to go on the stack), and one move per
        target of that half (`expand_targets`) takes it and does that half's part on the target.
        The half's damage to a player (its face arc) moves from the cast to that choice, where a
        creature variant drops it. The variants grow with the sum of the halves' targets, not
        their product. Bounded approximation: the second target is chosen once the first half's
        target moved (its new kind, as it would be once the first half resolved), not as the
        spell is cast (CR 601.2c); with no legal target left for it, the choice is to do
        nothing. The planner maps the cast to the Engine's fused cast, which asks for both."""
        side = str(base.side)
        ability, path = str(edge["from"]), str(edge.get("provenance", {}).get("path", ""))
        face = self._face.get((ability, path))
        place = self.net.place(f"trig:{side}:{base.card}:fuse{index}", "event", side,
                               f"{base.card}: half {index + 1}'s target")
        self._fuse_choices.add(place)
        out = [replace(t, inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
                       outputs=[*(arc for arc in t.outputs if face is None or arc is not face), (place, const(1))])
               for t in casts]
        choice = Transition(
            f"trigger:{side}:{base.card}:fuse{index}", "trigger", side, base.card,
            f"{base.card}: half {index + 1}'s target", inputs=[(place, const(1))],
            outputs=[face] if face is not None else [],
            provenance={"card": base.card, "path": path, "fused": base.provenance.get("fused"), "fuseHalf": index})
        variants = self.expand_targets(choice, edge)
        aimed = {p for t in variants if t is not choice
                 for p, _ in (*_arc_difference(t.inputs, choice.inputs), *t.reads)
                 if p.split(":", 1)[0] in BATTLEFIELD_ZONES}
        if choice not in variants:
            # a target it must have: none left, the half does nothing (no stuck choice)
            variants.append(replace(choice, id=f"{choice.id}~none", outputs=[],
                                    guards=[Guard(p, "<=", const(0)) for p in sorted(aimed)]))
        for t in variants:
            # a choice the cast made: not held on the stack apart (`held_targets`)
            self.target_bases.pop(t.id, None)
            if t.id not in self.net.transitions:
                self.net.add(t)
        return out

    def expand_targets(self, base: Transition, edge: Mapping[str, Any]) -> list[Transition]:
        """The base move (no creature targeted: its other effects, or its damage to the player),
        plus one variant per creature kind of the target side that the IR's target filter
        accepts. Destroy, exile, bounce, sacrifice and lethal damage take an untapped creature of
        that kind off the battlefield (it no longer blocks); tap taps it; a temporary gain of
        control moves it to my side as a creature of mine (ready, as a threaten effect's haste
        makes it). The variant drops the move's damage to the player from the same target."""
        _, owner, resource = str(edge["to"]).split(":", 2)
        effect = str(edge.get("effect"))
        ability = str(edge["from"])
        side = base.side or ability.split(":")[1]
        face = self._face.get((ability, str(edge.get("provenance", {}).get("path"))))
        damage: float | None = None
        variable: Lin | None = None
        if effect == "dealDamage":
            self._scope = (side, str(base.card))
            try:
                amount = self.quantity(edge.get("quantity"), side) if edge.get("quantity") is not None else const(1)
            finally:
                self._scope = None
            damage = amount.constant()
            if damage is None and isinstance(amount, Lin):
                variable = amount  # counted as it resolves: lethal or marked, by guards
            elif damage is None:
                self.net.unclassified["target:damageNotConstant"] += 1
                return [base]
        out = [base]
        # whose creatures the target may be (CR 115.1: any the candidates accept); a removal
        # aimed at its controller's own creature is a variant too
        source = self.definitions.get(side, {}).get(str(base.card)) or {}
        path = str(edge.get("provenance", {}).get("path", ""))
        controllers = _target_controllers(source, path)
        decision = _target_decision(source, path, "permanent", "object", "recipient") or {}
        another = bool((decision.get("candidates") or {}).get("excludeSource"))
        # a target it must have (a creature or other permanent, chosen as it is cast, in no mode of
        # its own), and an effect on it that always happens: no move without one, its damage on its
        # own controller's creatures too
        mandatory = decision.get("kind") == "chooseTargets" and _number(decision.get("minimum", 1)) >= 1 and \
            (decision.get("candidates") or {}).get("kind") == "permanents" and not decision.get("condition") and \
            not _conditional_at(source, path)
        # damage to "any target" (CR 115.4): a creature of its controller's is one too
        any_target = (decision.get("candidates") or {}).get("kind") == "anyTarget"
        foe = "opponent" if side == "me" else "me"
        sides = {s for s, allowed in ((foe, "foe" in controllers),
                                      (side, "own" in controllers and (effect in OWN_REMOVALS
                                                                       or (mandatory or any_target)
                                                                       and effect == "dealDamage")))
                 if allowed}
        # "target attacking or blocking creature": only a creature in combat, in that place
        combat = _combat_zones(edge.get("filter"))
        accepted = _without_combat(edge.get("filter")) if combat is not None else edge.get("filter")
        pump: tuple[float, float] | None = None
        if effect == "modifyPowerToughness":
            # -X/-X until end of turn: the creature dies when X reaches its toughness (CR 704.5f)
            damage = _shrink(source, path)
            pump = _target_pump(source, path) if damage is None else None
            if damage is None and pump is None:
                return [base]
            if pump is not None:
                # on either side's creature the filter accepts: its kind's end-of-turn bonus (mine
                # through the grant when a keyword comes with it)
                grant = self._grant_pump
                sides = {s for s, allowed in ((foe, "foe" in controllers),
                                              (side, "own" in controllers and not grant)) if allowed}
                if mandatory and grant:
                    self._bare_pumps.add(base.id)  # the grant's base: gone once the grant is made
        becomes: tuple[str | None, float | None, float | None] | None = None
        attack_trigger = False
        if effect == "installLoseAllAbilities":
            becomes = _becomes(source, path)
            if becomes is None:
                self.net.unclassified["target:loseAllAbilities"] += 1
                return [base]
            rule = _node_at(source.get("rules"), path.split(".", 1)[0])
            attack_trigger = isinstance(rule, Mapping) and rule.get("kind") == "triggeredAbility" and \
                (rule.get("event") or {}).get("kind") == "declaredAttacker"
        if not sides:
            return [base]
        # an "any target" ping on a creature of its controller's own: one variant per kind, on
        # any creature of the kind there (its place is not read), to keep the branching bounded
        own_ping = any_target and not mandatory and effect == "dealDamage"

        def marked_zones(q: str) -> tuple[str, ...]:
            return ("bf",) if own_ping and q == side else (*IDLE_ZONES, "atk", "blocking")

        def marked_read(zone: str, q: str, kind: str) -> list[tuple[str, Expr]]:
            return [] if own_ping and q == side else [(f"{zone}:{q}:{kind}", const(1))]

        def marked_guard(q: str, kind: str) -> list[Guard]:
            return [_present(q, kind)] if own_ping and q == side else []

        # the opponent's creatures a variant takes, untapped or tapped, for "up to N targets" pairs
        # (and any creature a flicker exiles and returns, with the card it returns)
        singles: list[tuple[str, str, list[tuple[str, Expr]], list[tuple[str, Expr]], str | None]] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            returned: str | None = None
            if q not in sides or kind in UNKNOWN_KINDS or another and q == side and info.get("card") == base.card:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if accepted and not self.kind_accepts(definition, info, accepted):
                continue
            if becomes is not None:
                # it loses all abilities and becomes the colour and body given until end of turn:
                # it moves to a kind of its own (`_blank_kind`), where it is, its base kind again
                # in the cleanup step. Only a creature it may target (not one that has hexproof
                # from its foe, or shroud), and not one blanked alike already (nothing changes)
                if "shroud" in info["keywords"] or q != side and "hexproof" in info["keywords"]:
                    continue
                blank = self._blank_kind(q, kind, info, *becomes)
                if blank == kind:
                    continue
                # on an attack trigger, the defending player's creature is not attacking, and it
                # stays blank only in this turn, past its attackers: it may block, never attack
                # (its kind gets no attack in `add_combat`); otherwise it may do both
                defending = q != side and attack_trigger
                blank_info = self.net.kinds[(q, blank)]
                blank_info["mayAttack"] = bool(blank_info.get("mayAttack")) or not defending
                # whose turn it is blank in: the attacking player's, or any (`blank_moves`)
                blank_info["turnOf"] = side if attack_trigger and blank_info.get("turnOf", side) == side else None
                for zone in IDLE_ZONES if defending else (*IDLE_ZONES, "atk"):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind}",
                        inputs=[*base.inputs, (f"{zone}:{q}:{kind}", const(1))], reads=list(base.reads),
                        guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"{zone}:{q}:{blank}", const(1))],
                        provenance={**base.provenance, "target": kind, "effect": effect,
                                    **({"targetId": str(decision["id"]), "targetKind": (q, blank)}
                                       if decision.get("id") else {})}))
                continue
            if effect == "damageByPower":
                # the creature stays; its controller loses life equal to its power
                for zone in BATTLEFIELD_ZONES:
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}", base.kind, base.side, base.card,
                        f"{base.label} -> {kind} (its power to its controller)",
                        inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
                        guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"lifeLost:{q}", power_of(q, kind, info))],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                continue
            if pump is not None:
                # +X/+Y on a creature until end of turn: on that creature (`_pump_variants`), in
                # place of the side-wide power the walker gives its controller's creatures
                own = next((arc for arc in base.outputs if arc[0] == f"powerEot:{side}"), None)
                out += self._pump_variants(
                    base, q, kind, info, pump, [arc for arc in base.outputs if arc is not own],
                    (f"{base.id}@{kind}", ":mine" if q == side else ""),
                    {**base.provenance, "target": kind, "effect": effect})
                continue
            finish: list[Guard] = []
            # -X/-X on one of the opponent's creatures of a kind that may have several: that
            # creature's own toughness, not the kind's (CR 613.1: the effect is on one object). Read
            # as damage marked on one creature of the kind is (`dmg`), lethal from the same point
            # (CR 704.5f, 704.5g); its power is left as it was (a smaller effect than the real one
            # on the opponent's creature, never a larger one on the other creatures of the kind)
            apart = damage is not None and effect == "modifyPowerToughness" and q != "me" and \
                self._several(q, kind, info)
            if damage is not None and effect == "modifyPowerToughness" and not apart:
                # -X/-X kills it when X reaches its toughness, its bonuses included (counters, an
                # Aura, a pump: CR 704.5f); below, it survives smaller until end of turn: the
                # kind's end-of-turn bonus, like a pump
                bonus = toughness_of(q, kind, info).terms
                kept_alive = [] if damage < info["toughness"] else \
                    [Guard(bonus[0][1], ">=", Lin(damage - info["toughness"] + 1.0, tuple((-c, p, h) for c, p, h in bonus[1:]),
                                                  floor=-BIG_GUARD))]
                for zone in (*IDLE_ZONES, "atk", "blocking"):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}{':mine' if q == side else ''}"
                        f"{':survives' if kept_alive else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind}",
                        inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
                        guards=[*base.guards, *kept_alive], generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"boostEot:{q}:{kind}", carried_const(-damage)),
                                 (f"toughEot:{q}:{kind}", carried_const(-damage))],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                if not kept_alive:
                    continue
                finish = [Guard(bonus[0][1], "<=", Lin(damage - info["toughness"], tuple((-c, p, h) for c, p, h in bonus[1:]),
                                                       floor=-BIG_GUARD))]
            hit = variable if variable is not None else \
                const(damage) if damage is not None and (effect == "dealDamage" or apart) else None
            if variable is not None and effect != "dealDamage":
                continue
            if hit is not None:
                # damage it survives is marked on its kind until the cleanup step (CR 120.3e,
                # 514.2): marked while it stays below what its toughness has left (its body's and
                # its bonuses: +1/+1 counters, an Aura, a pump; less the damage marked on each
                # creature of the kind, `dmgEach`), lethal from there (CR 704.5g). An amount
                # counted as it resolves (CR 608.2h) is read then
                toughness = toughness_left(q, kind, info)
                left = Lin(toughness.const - hit.const, (*toughness.terms, *((-c, p, h) for c, p, h in hit.terms)),
                           floor=-BIG_GUARD)
                kept = [arc for arc in base.outputs if face is None or arc is not face]
                below = Lin(left.const - 1.0, left.terms, floor=-BIG_GUARD)
                for zone in marked_zones(q):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}:marked{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind} (damage marked)",
                        inputs=list(base.inputs), reads=[*base.reads, *marked_read(zone, q, kind)],
                        guards=[*base.guards, Guard(f"dmg:{q}:{kind}", "<=", below), *marked_guard(q, kind)],
                        generic=base.generic,
                        max_fires=base.max_fires, outputs=[*kept, (f"dmg:{q}:{kind}", hit)],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                finish = [Guard(f"dmg:{q}:{kind}", ">=", left)]
                if apart:
                    out += self._shrink_another(base, kept, q, kind, info, hit, effect)
            ready = f"bf:{q}:{kind}"
            leave = [(ready, const(1)), (f"creatures:{q}", const(1)), (f"perms:{q}", const(1))]
            outputs: list[tuple[str, Expr]]
            if effect == "tapPermanent":
                inputs, outputs = [(ready, const(1))], [(f"tapped:{q}:{kind}", const(1))]
            elif effect == "gainControlPermanent":
                stolen = self.stolen_kind(side, q, kind)
                inputs = leave
                # the creature comes over with what modifies it (counters, Auras, effects): the
                # kind's live bonus or malus goes with it
                outputs = [(f"bf:{side}:{stolen}", const(1)), (f"creatures:{side}", const(1)), (f"perms:{side}", const(1)),
                           (f"boost:{side}:{stolen}", carried(f"boost:{q}:{kind}")),
                           (f"tough:{side}:{stolen}", carried(f"tough:{q}:{kind}"))]
            else:
                inputs = leave
                zone = {"exilePermanent": "exile", "returnToOwnersHand": "hand"}.get(effect, "gy")
                outputs = [] if info.get("token") else [(f"{zone}:{q}", const(1))]
                if info.get("cardCopy") and zone != "exile":
                    outputs.append((f"{zone}:{q}:{info['card']}", const(1)))
                back = self._returned_from_exile(source, path, effect, q, kind, info)
                if back is not None:
                    outputs, returned = back
                if not info.get("token"):
                    outputs += self._exile_link(base, edge, effect, q, str(info.get("card") or kind))
            arcs = [arc for arc in base.outputs if face is None or arc is not face]
            # its damage leaves with it, from whichever place it is taken
            marked = [(f"dmg:{q}:{kind}", tokens(f"dmg:{q}:{kind}"))] if finish else []
            variants = [("", inputs)]
            if inputs is leave and q != side:
                # an attacking creature removed deals no combat damage: the instant-speed answer
                variants.append((":attacking", [(f"atk:{q}:{kind}", const(1)), *leave[1:]]))
                if effect != "gainControlPermanent":
                    # removed while tapped (it attacked on its controller's turn) or just arrived
                    variants += [(f":{zone}", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                                 for zone in IDLE_ZONES if zone != "bf"]
            elif inputs is leave:
                # one of my own, ready, tapped or just arrived
                variants = [(f"{'' if zone == 'bf' else '@' + zone}:mine", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                            for zone in IDLE_ZONES]
            if combat is not None and inputs is leave:
                # an attacking or blocking creature only, taken from that place (CR 506.4)
                variants = [(f"{':attacking' if zone == 'atk' else ':' + zone}{':mine' if q == side else ''}",
                             [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]]) for zone in sorted(combat)]
            elif inputs is leave and effect == "modifyPowerToughness":
                # -X/-X kills a creature in combat as it kills one at rest (CR 704.5f): a blocker
                # stops blocking as one that dies of its damage does (`fallen`), an attacker of
                # mine stops attacking (a blocked attacker: `blocked_attacker_shrinks`)
                variants += [(f"@{zone}:mine" if q == side else f":{zone}", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                             for zone in (("atk", "blocking") if q == side else ("blocking",))]
            for suffix, taken in variants:
                if q != side and suffix in {"", ":tapped"} and not finish and effect in PAIRED_EFFECTS \
                        and returned is None or returned is not None and not finish:
                    singles.append((kind, suffix, list[tuple[str, Expr]](taken), outputs, returned))
                made = Transition(
                    f"{base.id}@{kind}{suffix}", base.kind, base.side, base.card,
                    f"{base.label} -> {kind}{' (' + suffix.lstrip(':@') + ')' if suffix else ''}",
                    inputs=[*base.inputs, *taken, *marked], reads=list(base.reads), guards=[*base.guards, *finish],
                    outputs=[*arcs, *outputs, *self._fell(taken[0][0], q, kind)], generic=base.generic,
                    max_fires=base.max_fires,
                    provenance={**base.provenance, "target": kind, "effect": effect,
                                **({"picks": returned} if returned else {})},
                )
                out += self._new_controller_statics(made, side, q, kind, info) \
                    if effect == "gainControlPermanent" and q != side else [made]
        if combat is not None:
            out = [base, *(t for t in out[1:] if (self._target_place(base, t) or ("", "", ""))[0] in combat)]
        self._follow_target(out[1:], decision, effect, sides, side)
        out += self._target_pairs(base, decision, effect, side, singles, face)
        if resource in {"permanents", "artifacts"} and effect in {"destroyPermanent", "exilePermanent", "returnToOwnersHand"}:
            out += self._noncreature_targets(base, edge, effect, sides, side, another)
        out = [base, *self._departed_variants(base, ability, decision, out[1:])]
        out = [base, *(v for t in out[1:] for v in self._until_source_there(base, t))]
        rule = _node_at(source.get("rules"), path.split(".", 1)[0])
        if base.kind == "cast" and isinstance(rule, Mapping) and rule.get("kind") == "triggeredAbility" and \
                (rule.get("event") or {}).get("kind") == "enterBattlefield":
            # a permanent spell whose target is its enter trigger's: chosen once it is on the
            # battlefield (CR 603.3d), another one when the first is gone
            self.enter_targets.add(base.id)
        for t in out[1:]:
            # the untargeted move it was made from: its costs, and what happens if it fizzles
            self.target_bases[t.id] = base
        # a target it must have: no move without one (a pump's side-wide base included, whose
        # bonus would land on no creature the Engine lets it choose)
        return out[1:] if mandatory and len(out) > 1 and not (pump is not None and self._grant_pump) \
            else out

    def _several(self, side: str, kind: str, info: Mapping[str, Any]) -> bool:
        """Whether `side` may have more than one creature of a kind: a token, or a card its list
        does not hold exactly once."""
        counts = self.counts.get(side)
        return bool(info.get("token")) or counts is None or counts[str(info.get("card") or kind)] != 1

    def _shrink_another(self, base: Transition, kept: list[tuple[str, Expr]], q: str, kind: str,
                        info: Mapping[str, Any], hit: Lin, effect: str) -> list[Transition]:
        """-X/-X on a creature of the opponent's kind other than the one already shrunk or damaged
        (`dmg` is on one creature only, CR 613.1): it needs a second creature of the kind and
        survives when X is below the kind's toughness. The kind's places track one creature, so
        this one's loss is not kept: it reads as bigger than it is, never smaller (a proof over
        it holds)."""
        zones = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES]
        toughness = toughness_left(q, kind, info)
        first, rest = toughness.terms[0], toughness.terms[1:]
        # the kind's toughness above X: first bonus place >= X + 1 - body - the other terms
        lives = Guard(first[1], ">=", Lin((hit.const + 1.0 - toughness.const) / first[0],
                                          tuple((-c / first[0], p, h) for c, p, h in rest), floor=-BIG_GUARD))
        out: list[Transition] = []
        for zone in (*IDLE_ZONES, "atk", "blocking"):
            place = f"{zone}:{q}:{kind}"
            two = Guard(place, ">=", Lin(2.0, tuple((-1.0, z, False) for z in zones if z != place), floor=-BIG_GUARD))
            out.append(Transition(
                f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}:another", base.kind, base.side, base.card,
                f"{base.label} -> another {kind}", inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                guards=[*base.guards, Guard(f"dmg:{q}:{kind}", ">=", const(1)), two, lives], generic=base.generic,
                max_fires=base.max_fires, outputs=list(kept),
                provenance={**base.provenance, "target": kind, "effect": effect}))
        return out

    def _fell(self, taken: str, q: str, kind: str) -> list[tuple[str, Expr]]:
        """A blocker taken off the battlefield (`taken`, the place it is taken from) has fallen
        for the attacking player's combat, as one that dies of its damage (`add_combat`): it takes
        no more of a trampler's damage."""
        from .graph import other

        if not taken.startswith("blocking:"):
            return []
        return [(self.net.place(f"fallen:{other(q)}:{q}:{kind}", "combat", other(q)), const(1))]

    def blocked_attacker_shrinks(self) -> None:
        """-X/-X that kills an attacking creature kills a blocked one too (CR 704.5f): a blocked
        attacker waits in its pair place (`pair:`, `add_combat`), not with the unblocked ones
        (`atk`). Per such lethal variant, one per pair place of its kind: it takes the pair (no
        more strikes from it) and one of the kind's blocked attackers, as its death of damage
        does. Run once combat is made."""
        for t in list(self.net.transitions.values()):
            if t.provenance.get("effect") != "modifyPowerToughness" or t.id not in self.target_bases:
                continue
            at = next((i for i, (p, _) in enumerate(t.inputs) if p.startswith("atk:")), None)
            if at is None:
                continue
            _, q, kind = t.inputs[at][0].split(":", 2)
            blocked = f"blockedKind:{q}:{kind}"
            for pair in sorted(p for p, attacker in self.net.pairs.items() if attacker == (q, kind)):
                variant = replace(
                    t, id=f"{t.id}#blocked:{pair.split(':', 3)[3]}", label=f"{t.label} (blocked)",
                    inputs=[*t.inputs[:at], (pair, const(1)), *t.inputs[at + 1:],
                            (blocked, Least(const(1), tokens(blocked)))],
                    reads=list(t.reads), guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets),
                    transfers=list(t.transfers), provenance={**t.provenance, "blocked": pair})
                self.net.add(variant)
                self.target_bases[variant.id] = self.target_bases[t.id]

    def _target_pairs(self, base: Transition, decision: Mapping[str, Any], effect: str, side: str,
                      singles: list[tuple[str, str, list[tuple[str, Expr]], list[tuple[str, Expr]], str | None]],
                      face: Any) -> list[Transition]:
        """"Up to N target creatures" (a `chooseTargets` of a maximum of 2 or more): beside the
        single targets, one move per pair of the opponent's creatures it takes, untapped or tapped
        (two of one kind while the kind has two), their arcs added up; a flicker's pair may be any
        two creatures it exiles, both returned with their enter triggers (`picks`: both cards,
        `picked_enters`). Two at most: a cap that only
        narrows the caster's options. For my own spells that loses proofs and never makes a false
        one. On the opponent's, with more than two, it narrows their answers, so the moves count
        `approxTargets`, for a proof to say it rests on that (CR 115.1, 601.2c)."""
        most = decision.get("maximum")
        most = most.get("value") if isinstance(most, Mapping) else most
        if decision.get("kind") != "chooseTargets" or not isinstance(most, int | float) or most < 2 or len(singles) < 1:
            return []
        capped = most > 2 and side != "me"
        arcs = [arc for arc in base.outputs if face is None or arc is not face]
        out: list[Transition] = []
        for i, (k1, s1, taken1, outs1, back1) in enumerate(singles):
            for k2, s2, taken2, outs2, back2 in singles[i:]:
                if (back1 is None) != (back2 is None):
                    continue  # a flicker's pair returns both
                picks = {"picks": f"{back1}+{back2}"} if back1 is not None and back2 is not None else {}
                out.append(Transition(
                    f"{base.id}@{k1}{s1}+{k2}{s2}", base.kind, base.side, base.card,
                    f"{base.label} -> {k1}{s1} and {k2}{s2}",
                    inputs=[*base.inputs, *_summed([*taken1, *taken2])], reads=list(base.reads),
                    guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                    outputs=[*arcs, *_summed([*outs1, *outs2]),
                             *([(self.net.place("approxTargets", "rule", None, conserved=False), const(1))]
                               if capped else [])],
                    provenance={**base.provenance, "target": k1, "targets": [k1, k2], "effect": effect, **picks}))
        if capped:
            for t in out:
                t.provenance["approx"] = "targets"
        return out

    def _target_place(self, base: Transition, t: Transition) -> tuple[str, str, str] | None:
        """(zone, side, kind or card) of the battlefield place the variant `t` takes or reads its
        target from (an arc its base move does not have)."""
        target = t.provenance.get("target")
        if target is None:
            return None
        for place, _ in (*_arc_difference(t.inputs, base.inputs), *_arc_difference(t.reads, base.reads)):
            zone, _, rest = place.partition(":")
            q, _, held = rest.partition(":")
            if zone in BATTLEFIELD_ZONES and q in self.net.players and held == str(target):
                return zone, q, held
        return None

    def _departed_variants(self, base: Transition, ability: str, decision: Mapping[str, Any],
                           variants: list[Transition]) -> list[Transition]:
        """"If it was a <filter>" after the target left (`departedObjectMatches`, read on the
        object as it last existed, CR 608.2h): its effects on each variant whose target's card the
        filter accepts, none on the others (nor on a move with no target)."""
        entries = [(where, arcs) for tid, where, arcs in self._departed_arcs.get(ability, [])
                   if tid == str(decision.get("id"))]
        if not entries:
            return variants
        out = []
        for t in variants:
            where = self._target_place(base, t)
            info = self.net.kinds.get((where[1], where[2])) or {} if where else {}
            card = str(info.get("card") or (where[2] if where else ""))
            definition = self.definitions.get(where[1], {}).get(card) if where else None
            if definition is None and where is not None:
                definition = self.definitions.get(_other(where[1]), {}).get(card)  # a stolen card
            extra = [arc for filt, arcs in entries if definition is not None and self._matches(definition, filt)
                     for arc in arcs]
            out.append(replace(t, outputs=[*t.outputs, *extra]) if extra else t)
        return out

    def _presence_guard(self, side: str, card: str, present: bool) -> Guard:
        """A guard that a copy of `card` of `side`'s is on the battlefield (`present`), or that
        none is: on any of its kinds, in any place, under either player's control. Its terms are
        read again once every kind is registered (`until_returns`)."""
        guard = Guard(f"bf:{side}:{card}", ">=" if present else "<=", self._presence_rhs(side, card, present))
        self._presence_guards.append((guard, side, card, present))
        return guard

    def _presence_rhs(self, side: str, card: str, present: bool) -> Lin:
        anchor = f"bf:{side}:{card}"
        # a copy attacking, blocked (its pair place) or done striking is still there
        places = in_play_places(self.net, side, card)
        for (s, kind), info in sorted(self.net.kinds.items()):
            if kind != card and str(info.get("card") or kind) == card and \
                    (s == side and not kind.startswith("stolen:") or s != side and kind.startswith("stolen:")):
                places += in_play_places(self.net, s, kind)
        terms = tuple((-1.0, p, False) for p in dict.fromkeys(places) if p != anchor and p in self.net.places)
        return Lin(1.0 if present else 0.0, terms, floor=-BIG_GUARD)

    def _until_source_there(self, base: Transition, t: Transition) -> list[Transition]:
        """An exile until its source leaves, by a move that resolves after its source may have
        left (a trigger, an ability): it exiles only while the source is there; once it has left,
        the move resolves exiling nothing (CR 610.3c), its other effects done. A spell's own enter
        trigger, folded in its cast, finds it there."""
        if base.kind == "cast" or not any(p in self.until_links for p, _ in t.outputs):
            return [t]
        side, card = str(base.side), str(base.card)
        there = replace(t, guards=[*t.guards, self._presence_guard(side, card, True)])
        where = self._target_place(base, t)
        if where is None:
            return [there]
        zone, q, kind = where
        kept = [arc for arc in base.outputs if not any(arc is o for o in self._face.values())]
        gone = Transition(
            f"{t.id}:sourceGone", t.kind, t.side, t.card, f"{t.label} (its source has left: nothing exiled)",
            inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
            guards=[*base.guards, self._presence_guard(side, card, False)], outputs=kept, generic=base.generic,
            max_fires=base.max_fires,
            provenance={**t.provenance, "sourceGone": True,
                        **({"targetKind": (q, kind)} if "targetId" in t.provenance else {})})
        return [there, gone]

    def _returned_from_exile(self, source: Mapping[str, Any], path: str, effect: str, q: str, kind: str,
                             info: Mapping[str, Any]) -> tuple[list[tuple[str, Expr]], str] | None:
        """A creature exiled, then returned to the battlefield by the same effect (`moveCards` of
        the exiled object): it comes back under its owner's control as a new object (CR 400.7),
        untapped and just arrived, as its card's own kind (what modified it is gone), and its
        enter triggers fire (`picked_enters`, through the `picks` it is given). A token does not
        come back (CR 111.7)."""
        from .graph import other

        if effect != "exilePermanent" or info.get("token") or \
                not _exile_returns(_node_at(source.get("rules"), path.split(".", 1)[0])):
            return None
        card = str(info.get("card") or kind)
        owner = other(q) if kind.startswith("stolen:") else q
        if (owner, card) not in self.net.kinds:
            return None
        types = {"Creature", *_permanent_types(self.definitions.get(owner, {}).get(card) or {})}
        return [(self.net.place(f"new:{owner}:{card}", "zone", owner), const(1)),
                (f"creatures:{owner}", const(1)), (f"perms:{owner}", const(1)),
                *self.enters_signal(owner, types, card)], card

    def _new_controller_statics(self, t: Transition, side: str, owner: str, kind: str,
                                info: Mapping[str, Any]) -> list[Transition]:
        """`t`, a move that gains `side` control of a creature of `owner`'s `kind`, with what the
        creature's own conditional statics give it read for its new controller (CR 611.3a, 613:
        "you" in a static is its source's controller, whoever that is now). The kind's lasting
        bonus carried over (`boost`, `tough`: the live value, read for its old controller) loses
        a static's bonus where its condition held for the old controller and gains it where it
        holds for the new one: one variant per outcome of each condition for each of them. A
        condition the net does not read leaves the carried bonus as it is."""
        definition = self.definitions.get(owner, {}).get(str(info.get("card") or kind)) or {}
        statics: list[tuple[tuple[list[Guard], list[Guard]], tuple[list[Guard], list[Guard]], float, float]] = []
        for rule in definition.get("rules") or []:
            if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility" or not rule.get("condition"):
                continue
            power = toughness = 0.0
            for modifier in rule.get("modifiers") or []:
                if isinstance(modifier, Mapping) and modifier.get("kind") in CONTINUOUS and \
                        (modifier.get("objects") or {}).get("kind") == "self":
                    for key, value in (("power", modifier.get("power")), ("toughness", modifier.get("toughness"))):
                        if isinstance(value, Mapping) and value.get("kind") == "integer":
                            if key == "power":
                                power += _number(value.get("value"))
                            else:
                                toughness += _number(value.get("value"))
            if not power and not toughness:
                continue
            before, after = (self._controller_condition(rule["condition"], p) for p in (owner, side))
            if before is None or after is None:
                self.net.unclassified["stolen:conditionNotRead"] += 1
                continue
            statics.append((before, after, power, toughness))
        if not statics or len(statics) > 2:
            return [t]
        stolen = next((p.split(":", 2)[2] for p, _ in t.outputs if p.startswith(f"bf:{side}:")), None)
        if stolen is None:
            return [t]
        out: list[Transition] = []
        for outcomes in product(*([(True, True), (True, False), (False, True), (False, False)] for _ in statics)):
            guards: list[Guard] = []
            power = toughness = 0.0
            for (before, after, p, tough), (held, holds) in zip(statics, outcomes, strict=True):
                guards += before[0 if held else 1] + after[0 if holds else 1]
                power += p * (holds - held)
                toughness += tough * (holds - held)
            shifted = {f"boost:{side}:{stolen}": power, f"tough:{side}:{stolen}": toughness}
            outputs = [(p, Lin(w.const + shifted[p], w.terms, floor=-1e9) if p in shifted and isinstance(w, Lin) else w)
                       for p, w in t.outputs]
            tag = "".join(f"{int(held)}{int(holds)}" for held, holds in outcomes)
            out.append(replace(t, id=f"{t.id}#rule{tag}", inputs=list(t.inputs), reads=list(t.reads),
                               guards=[*t.guards, *guards], outputs=outputs,
                               provenance={**t.provenance, "newController": tag,
                                           "readAfter": sorted({g.place for g in guards})}))
        return out

    def conditions_read_after_costs(self) -> None:
        """A gain of control's conditions read for the creature's controllers (`_new_controller_statics`)
        hold as the move resolves (CR 608.2h), once its costs are paid: a guard on a count the
        move itself changes (the spell's card leaving its caster's hand) reads that count after
        the change. A move held on the stack (`held_targets`) is cast first: its resolution's own
        arcs change nothing of it. Run once the held moves are split."""
        for t in self.net.transitions.values():
            places = set(t.provenance.get("readAfter") or ())
            if not places:
                continue
            change: dict[str, float] = defaultdict(float)
            for sign, arcs in ((-1.0, t.inputs), (1.0, t.outputs)):
                for place, weight in arcs:
                    if place in places and (value := weight.constant()) is not None:
                        change[place] += sign * value
            t.guards = [Guard(g.place, g.op, Lin(g.rhs.const - change[g.place], g.rhs.terms, floor=-BIG_GUARD), g.family)
                        if change[g.place] and isinstance(g.rhs, Lin) else g for g in t.guards]

    def _controller_condition(self, condition: Any, player: str) -> tuple[list[Guard], list[Guard]] | None:
        """A static's condition read for `player` as its source's controller: the guards that hold
        while it does and while it does not (its controller's life, cards in a zone, the
        creatures its opponents control); None for a condition the net does not read."""
        life = self._life_gate(player, condition)
        if life is not None:
            return [life[0]], [life[1]]
        return _creature_count_guards(condition, player) or _own_card_count_guards(condition, player)

    def stolen_kind(self, side: str, owner: str, kind: str) -> str:
        """The kind on `side` of a creature of `owner`'s `kind` that `side` gains control of: an
        equal stolen kind already made (the same card, keywords and body), else `stolen:{kind}`."""
        info = self.net.kinds[(owner, kind)]
        equal = same_kind(self.net, side, info.get("card"), token=bool(info.get("token")), stolen=True,
                          keywords=info["keywords"], power=info["power"], toughness=info["toughness"])
        if equal is not None:
            return equal
        # its lineage is its kind's, stolen: a stolen derived creature is read as derived from the
        # stolen card (`_keyword_kind`), its parents' lasting bonuses come along
        parents = tuple(self.stolen_kind(side, owner, parent) for parent in info.get("parents", ()))
        name = register_kind(self.net, side, f"stolen:{kind}", power=info["power"], toughness=info["toughness"],
                             keywords=info["keywords"], card=info.get("card"))
        self.net.kinds[(side, name)].update(token=bool(info.get("token")), cardCopy=info.get("cardCopy", False))
        if parents:
            self.net.kinds[(side, name)]["parents"] = parents
        if info.get("blank"):
            # a creature that lost its abilities until end of turn stays so under my control: a
            # blank kind, its base the stolen base (`_blank_kind` names a blanked stolen one alike)
            self.net.kinds[(side, name)].update(
                blank=True, base=self.stolen_kind(side, owner, str(info.get("base") or kind)),
                **{key: info[key] for key in ("colorsSet", "mayAttack", "turnOf") if key in info})
        return name

    def _follow_target(self, variants: list[Transition], decision: Mapping[str, Any], effect: str,
                       sides: set[str], side: str) -> None:
        """Lineage of a target: each variant aimed at a creature kind records the target's id (its
        decision) and the kind that creature is in once the move is made (`targetKind`: a stolen
        kind on my side, its kind where it stays; none when it left the battlefield). The move's
        other effects on that same target follow it there (`expand_grant`), not every kind."""
        target_id = decision.get("id")
        if not target_id:
            return
        for t in variants:
            kind = t.provenance.get("target")
            if kind is None or "targetId" in t.provenance:
                continue
            q = next((s for s in sorted(sides) for p, _ in (*t.inputs, *t.reads)
                      if p.split(":", 2)[1:] == [s, kind]), None)
            if q is None:
                continue
            if effect == "gainControlPermanent":
                where: tuple[str, str] | None = next(
                    ((side, p.split(":", 2)[2]) for p, _ in t.outputs if p.startswith(f"bf:{side}:stolen:")), None)
            elif t.provenance.get("pumpedKind"):
                where = (q, str(t.provenance["pumpedKind"]))  # pumped alone: in its pumped kind
            elif any(p.split(":", 2)[1:] == [q, kind] for p, _ in t.outputs) or \
                    not any(p.split(":", 2)[1:] == [q, kind] for p, _ in t.inputs):
                where = (q, kind)  # tapped, damaged, pumped: it stays
            else:
                where = None  # destroyed, exiled, bounced
            t.provenance = {**t.provenance, "targetId": str(target_id), "targetKind": where}

    def _noncreature_targets(self, base: Transition, edge: Mapping[str, Any], effect: str, sides: set[str],
                             side: str, another: bool) -> list[Transition]:
        """A permanent that is no creature (a land, an artifact, an enchantment) as the target of
        a destroy, exile or bounce: one variant per card the filter accepts and place it may be in
        (ready or tapped), off its counts, to its owner's graveyard, exile or hand."""
        out: list[Transition] = []
        for q in sorted(sides):
            for name, definition in sorted(self.definitions.get(q, {}).items()):
                if _is_type(definition, "Creature") or name in self.pieces.get(q, set()) or \
                        not any(_is_type(definition, t) for t in ("Land", "Artifact", "Enchantment", "Planeswalker")):
                    continue
                if another and q == side and name == base.card or \
                        edge.get("filter") and not self._matches(definition, edge["filter"]):
                    continue
                counts = [(f"{place}:{q}", const(1)) for card_type, place in (("Land", "lands"), ("Artifact", "artifacts"))
                          if _is_type(definition, card_type)]
                zone = {"exilePermanent": "exile", "returnToOwnersHand": "hand"}.get(effect, "gy")
                gone = [(f"{zone}:{q}", const(1)), *([] if zone == "exile" else [(f"{zone}:{q}:{name}", const(1))]),
                        *self._exile_link(base, edge, effect, q, name)]
                for where in ("bf", "tapped"):
                    if f"{where}:{q}:{name}" not in self.net.places:
                        continue
                    out.append(Transition(
                        f"{base.id}@{name}{'' if where == 'bf' else '@' + where}{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {name}",
                        inputs=[*base.inputs, (f"{where}:{q}:{name}", const(1)), (f"perms:{q}", const(1)), *counts],
                        reads=list(base.reads), guards=list(base.guards), generic=base.generic,
                        max_fires=base.max_fires, outputs=[*base.outputs, *gone],
                        provenance={**base.provenance, "target": name, "effect": effect}))
        return out

    def _expand_picked(self, base: Transition, picks: list[tuple[Mapping[str, Any], str, str]]) -> list[Transition]:
        from .cast_profile import matches

        if not picks:
            return [base]
        edge, source, target = picks[0]
        owner = str(edge["from"]).split(":")[1]
        zone = {"library": "lib", "graveyard": "gy", "hand": "hand"}[source]
        wanted = {"lands": "Land", "creatures": "Creature", "artifacts": "Artifact"}.get(target)
        hasty = self._moved_with_haste(base, edge)
        out: list[Transition] = []
        for name, definition in sorted(self.definitions.get(owner, {}).items()):
            if wanted and not _is_type(definition, wanted):
                continue
            if target == "permanents" and (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")):
                continue
            if edge.get("filter") and not matches(definition, edge["filter"]):
                continue
            t = Transition(
                f"{base.id}:{name}", base.kind, base.side, base.card, f"{base.label} -> {name}",
                inputs=[*base.inputs, (f"{zone}:{owner}:{name}", const(1)), (f"{zone}:{owner}", const(1))],
                reads=list(base.reads), guards=list(base.guards), outputs=list(base.outputs),
                generic=base.generic, max_fires=base.max_fires, provenance=dict(base.provenance),
            )
            if zone == "lib":
                t.outputs.append((f"libOut:{owner}", const(1)))
            controller = str(edge["to"]).split(":")[1]
            if target == "hand":
                t.outputs += [(f"hand:{owner}:{name}", const(1)), (f"hand:{owner}", const(1))]
            elif target == "library":
                t.outputs += [(f"lib:{owner}:{name}", const(1)), (f"lib:{owner}", const(1))]
                moved = _node_at((self.definitions.get(str(base.side), {}).get(str(base.card)) or {}).get("rules"),
                                 str(edge.get("provenance", {}).get("path", "")))
                if isinstance(moved, Mapping) and (moved.get("to") or {}).get("position") == "top":
                    t.provenance["toTop"] = name  # on top: the known order (`known_library_order`)
            elif controller != owner:
                # another player's card under my control: a creature of mine of a stolen kind, as
                # the reader reads a creature whose owner does not control it
                if not _is_type(definition, "Creature"):
                    continue
                info = self.net.kinds.get((owner, name)) or {}
                stolen = register_kind(self.net, controller, f"stolen:{name}",
                                       power=info.get("power", _number(definition.get("power"))),
                                       toughness=info.get("toughness", _number(definition.get("toughness"))),
                                       keywords=info.get("keywords", _keywords(definition)), card=name)
                t.outputs += [(f"{'bf' if hasty else 'new'}:{controller}:{stolen}", const(1)),
                              (f"creatures:{controller}", const(1)), (f"perms:{controller}", const(1)),
                              *self.enters_signal(controller, _permanent_types(definition), stolen)]
            else:
                t.outputs += self.enter_arcs(owner, name, definition)
                if hasty:
                    t.outputs = [(f"bf:{owner}:{name}", w) if p == f"new:{owner}:{name}" else (p, w)
                                 for p, w in t.outputs]
            t.provenance["picks"] = name
            out.append(t)
        if not out:
            self.net.unclassified[f"pick:{source}->{target}:noMatch"] += 1
            return [base]
        if zone == "gy" and base.kind == "trigger":
            self._no_card_picked(base, out, zone, owner)
        if zone != "lib" and _mentions_x(edge.get("quantity")):
            return self._x_picks(base, out, owner)
        if zone == "lib":
            # a library whose cards are not all known (the opponent's): a search may find one of the
            # unknown ones (to the hand: a card, no name); an empty library: it finds nothing, and
            # the costs are still paid
            named = tuple((1.0, f"lib:{owner}:{name}", False) for name in sorted(self.definitions.get(owner, {}))
                          if f"lib:{owner}:{name}" in self.net.places)
            if target == "hand":
                out.append(Transition(
                    f"{base.id}:unknown", base.kind, base.side, base.card, f"{base.label} -> an unknown card",
                    inputs=[*base.inputs, (f"lib:{owner}", const(1))], reads=list(base.reads),
                    guards=[*base.guards, Guard(f"lib:{owner}", ">=", Lin(1.0, named))], generic=base.generic,
                    outputs=[*base.outputs, (f"libOut:{owner}", const(1)), (f"hand:{owner}", const(1))],
                    max_fires=base.max_fires, provenance={**base.provenance, "picks": None}))
            out.append(Transition(
                f"{base.id}:nothing", base.kind, base.side, base.card, f"{base.label} -> nothing (an empty library)",
                inputs=list(base.inputs), reads=list(base.reads), guards=[*base.guards, Guard(f"lib:{owner}", "<=", const(0))],
                outputs=list(base.outputs), generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "picks": None}))
        return out

    def _no_card_picked(self, base: Transition, picked: list[Transition], zone: str, owner: str) -> None:
        """A trigger that picks a card from a graveyard, with no card there its filter accepts: it
        has no legal target, so it is removed as it would be put on the stack (CR 603.3d). An
        urgent move that takes only its `trig:` token while none of those cards is there; left
        pending, the token would let it fire on a card that reached the graveyard later."""
        trig = next((arc for arc in base.inputs if arc[0].startswith("trig:")), None)
        if trig is None or f"{base.id}:nothing" in self.net.transitions:
            return
        names = sorted({str(t.provenance["picks"]) for t in picked})
        self.net.add(Transition(
            f"{base.id}:nothing", base.kind, base.side, base.card, f"{base.label}: no card to pick, removed",
            inputs=[trig], guards=[Guard(f"{zone}:{owner}:{name}", "<=", const(0)) for name in names],
            urgent=True, provenance={**base.provenance, "picks": None, "noTarget": True}))

    def _x_picks(self, base: Transition, singles: list[Transition], owner: str) -> list[Transition]:
        """A spell that moves X chosen cards, X paid in its cost (CR 107.3, 601.2b): one cast
        per value of X and per multiset of X cards of the names its filter accepts (no more of a
        name than the deck has), each paying X for every {X} of its cost, its cards moved
        together. Bounded by `MAX_X_PICKS` cards and `MAX_X_VARIANTS` casts, the smaller X first."""
        from itertools import combinations_with_replacement

        side = str(base.side)
        definition = self.definitions.get(side, {}).get(str(base.card)) or {}
        per_x = str(definition.get("manaCost") or "").count("{X}")
        if not per_x:
            return singles
        owner_deck = Counter(str(card.get("name")) for card in self.decks.get(owner, []))
        out: list[Transition] = []
        for x in range(1, MAX_X_PICKS + 1):
            for chosen in combinations_with_replacement(singles, x):
                names = Counter(str(t.provenance["picks"]) for t in chosen)
                if any(count > max(1, owner_deck.get(name, 1)) for name, count in names.items()):
                    continue
                if len(out) >= MAX_X_VARIANTS:
                    return out
                taken: dict[str, float] = defaultdict(float)
                outputs = list(base.outputs)
                for t in chosen:
                    for place, weight in t.inputs[len(base.inputs):]:
                        taken[place] += weight.constant() or 1.0  # one card of a name, one of the zone's count
                    outputs += t.outputs[len(base.outputs):]
                generic = base.generic
                paid = float(per_x * x)
                if generic is None:
                    generic = (side, const(paid))
                elif isinstance(generic[1], Lin):
                    generic = (generic[0], Lin(generic[1].const + paid, generic[1].terms, generic[1].floor))
                label = "+".join(f"{name}" if count == 1 else f"{count}x{name}" for name, count in sorted(names.items()))
                out.append(Transition(
                    f"{base.id}:x{x}:{label}", base.kind, base.side, base.card, f"{base.label} (X={x}) -> {label}",
                    inputs=[*base.inputs, *((place, const(amount)) for place, amount in taken.items())],
                    reads=list(base.reads), guards=list(base.guards), outputs=outputs, generic=generic,
                    max_fires=base.max_fires, provenance={**base.provenance, "x": x, "picks": label}))
        return out

    def _moved_with_haste(self, base: Transition, edge: Mapping[str, Any]) -> bool:
        """The card the move at `edge` puts onto the battlefield gains haste from the same
        ability (`grantKeyword` haste on the move's binding): it may attack at once."""
        from .cast_profile import _walk

        path = str(edge.get("provenance", {}).get("path", ""))
        side = base.side or str(edge["from"]).split(":")[1]
        definition = self.definitions.get(side, {}).get(str(base.card)) or {}
        move = _node_at(definition.get("rules"), path)
        rule = _node_at(definition.get("rules"), path.split(".", 1)[0])
        bind = move.get("bind") if isinstance(move, Mapping) else None
        if not bind or not isinstance(rule, Mapping):
            return False
        return any(e.get("kind") == "grantKeyword" and e.get("keyword") == "haste"
                   and (e.get("object") or {}).get("binding") == bind for e in _walk(rule.get("effects")))

    def enter_arcs(self, side: str, name: str, definition: Mapping[str, Any], *, cast: bool = False) -> list[
            tuple[str, Expr]]:
        """A permanent enters: its card place (tapped, new or ready), its counts, its power, what
        its statics add while it stays (`presence`), the enter triggers it signals."""
        from .cast_profile import cast_profile

        arcs: list[tuple[str, Expr]] = [(f"perms:{side}", const(1))]
        creature = _is_type(definition, "Creature")
        haste = "haste" in _keywords(definition)
        tapped = bool((cast_profile(definition).get("mana") or {}).get("tapped")) if _is_type(definition, "Land") \
            else False
        if creature and not haste:
            arcs.append((f"new:{side}:{name}", const(1)))
        elif tapped:
            arcs.append((f"tapped:{side}:{name}", const(1)))
        else:
            arcs.append((f"bf:{side}:{name}", const(1)))
        for card_type, place in (("Land", "lands"), ("Creature", "creatures"), ("Artifact", "artifacts")):
            if _is_type(definition, card_type):
                arcs.append((f"{place}:{side}", const(1)))
        arcs += self.net.cards.get(f"{side}:{name}", {}).get("presence", [])
        printed = _starting_loyalty(definition)
        if _is_type(definition, "Planeswalker") and printed is not None:
            arcs += [(self.net.place(f"loyalty:{side}:{name}", "counter", side), const(float(printed))),
                     (self.net.place(f"loyaltyKnown:{side}:{name}", "rule", side), const(1))]
        if (side, name) in self.net.equipment:
            arcs.append((self.net.place(f"loose:{side}:{name}", "rule", side, conserved=False), const(1)))
        arcs += self.enters_signal(side, _permanent_types(definition), name)
        return arcs

    def _tokens_enter(self, side: str, token: str, amount: Expr, types: Iterable[str]) -> list[tuple[str, Expr]]:
        """Tokens made by an effect enter the battlefield (CR 111.1): "whenever a <type> enters"
        triggers their types match fire once per token. A constant number of them is exact; a
        number read as the move fires (X) fires them that many times while a listener is there."""
        out: list[tuple[str, Expr]] = []
        count = amount.constant()
        for place, weight in self.enters_signal(side, types, token):
            if not isinstance(weight, Lin):
                continue
            if count is not None:
                if count > 0:
                    out.append((place, Lin(weight.const * count, tuple((c * count, p, h) for c, p, h in weight.terms))))
            else:
                out.append((place, Least(amount, Lin(weight.const * 1e6, tuple((c * 1e6, p, h) for c, p, h in weight.terms)))))
        return out

    def signal(self, event: str, entering: str | None = None) -> list[tuple[str, Expr]]:
        """The trigger places an event feeds, one token per source on the battlefield (in the
        graveyard for a trigger that works from there, `from_graveyard`); a trigger split per kind
        (`per_kind`) is fed on the place of the kind that `entering` is, and not at all when its
        filter refuses that kind (`filtered`)."""
        return [arc for place, s, card in self.listeners.get(event, [])
                if (arc := self._fed(place, s, card, entering)) is not None]

    def enters_signal(self, side: str, types: Iterable[str], entering: str | None = None) -> list[tuple[str, Expr]]:
        """A permanent of card types `types` enters under `side`'s control (CR 603.6a): the
        "whenever a <filter> enters" triggers watching that side whose filter's type tests it
        passes (an artifact fires "whenever an artifact enters", not "whenever a creature enters";
        a test the types do not settle, a colour or a power, lets it through). While a static says
        that such permanents entering cause no abilities to trigger, it feeds no trigger of the
        players it names (`_quiet_places`)."""
        kinds = frozenset(types)
        out: list[tuple[str, Expr]] = []
        for place, s, card, where in self.enter_listeners.get(side, []):
            if _types_accept(kinds, where) is False or (arc := self._fed(place, s, card, entering)) is None:
                continue
            if entering is not None:
                quiet, always = self._quiet_places(side, entering, s, land="Land" in kinds and "Creature" not in kinds)
                if always:
                    continue
                weight = arc[1]
                if quiet and isinstance(weight, Lin):
                    arc = (arc[0], Lin(weight.const, (*weight.terms, *((-BIG_GUARD, q, False) for q in quiet))))
            out.append(arc)
        return out

    def _fed(self, place: str, side: str, card: str, entering: str | None) -> tuple[str, Expr] | None:
        """The arc a signal puts on trigger `place` of `side`'s `card` (`signal`): its per-kind
        split for `entering`, else the place itself unless it is `filtered`; None for none."""
        weight = Lin(0.0, ((1.0, f"gy:{side}:{card}", False),)) if place in self.from_graveyard \
            else self.on_battlefield(side, card)
        if place in self.per_kind and f"{place}@{entering}" in self.net.places:
            return f"{place}@{entering}", weight
        return None if place in self.filtered else (place, weight)

    def cast_signal(self, side: str, definition: Mapping[str, Any]) -> list[tuple[str, Expr]]:
        """The spell-cast triggers a cast of `definition` by `side` feeds: those whose spell filter
        ("an instant or sorcery spell", `cast_filters`) accepts it."""
        return [(place, weight) for place, weight in self.signal(f"spellCast:{side}")
                if place.split("@", 1)[0] not in self.cast_filters
                or self._matches(definition, self.cast_filters[place.split("@", 1)[0]])]

    def _quiet_places(self, side: str, entering: str, listener: str, *, land: bool = False) -> tuple[list[str], bool]:
        """The places of the statics that keep `entering` (a card, kind or token of `side`'s)
        from making `listener`'s abilities trigger as it enters ("creatures entering the
        battlefield don't cause abilities to trigger"), and whether one of them is its own: a
        static of the permanent entering applies to its own entry, read just after the event
        (CR 603.2, 603.6d), so with it nothing triggers."""
        if not self.enter_suppressions:
            return [], False
        info = self.net.kinds.get((side, entering)) or {}
        card = str(info.get("card") or entering).removeprefix("stolen:")
        definition = self.definitions.get(side, {}).get(card) or self.definitions.get(_other(side), {}).get(card) or \
            ({"name": entering, "typeLine": "Land", "types": ["Land"], "rules": []} if land else MADE_TOKEN)
        quiet, always = [], False
        for place, stopped, source_side, source, where in self.enter_suppressions:
            if stopped != listener or not self._matches(definition, where):
                continue
            quiet.append(place)
            always = always or (source_side, source) == (side, card)
        return quiet, always

    def _quiet_guards(self, quiet: list[str]) -> tuple[Guard, Guard]:
        """(none of the `quiet` places holds a token, one does): the enter triggers fire or not."""
        rest = tuple((-1.0, q, False) for q in quiet[1:])
        return (Guard(quiet[0], "<=", Lin(0.0, rest, floor=-BIG_GUARD), "prohibition"),
                Guard(quiet[0], ">=", Lin(1.0, rest, floor=-BIG_GUARD), "prohibition"))

    def on_battlefield(self, side: str, card: str) -> Lin:
        """The copies of `card` its side has on the battlefield, ready, tapped, just arrived or
        in combat: a permanent's triggers fire whatever its state (CR 603.2)."""
        zones = [z for z in IN_PLAY_ZONES if z == "bf" or f"{z}:{side}:{card}" in self.net.places]
        return Lin(0.0, tuple((1.0, f"{z}:{side}:{card}", False) for z in zones))

    # -- casts and land plays (after the statics, which change their weights)

    def casts(self) -> None:
        from .cast_profile import cast_profile

        for side in ("me", "opponent"):
            for name, definition in sorted(self.definitions[side].items()):
                if name in self.pieces[side] or name in self.faces[side]:
                    continue  # a predefined token is made, never cast; a face is cast as its card
                if _split_faces(definition):
                    continue  # played by its faces
                if _is_type(definition, "Land"):
                    self.land_play(side, name, definition)
                    continue
                if not definition.get("manaCost") and not definition.get("rules"):
                    continue
                profile = cast_profile(definition)
                variants: list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]], Any]] = []
                window = instant_window(side) if profile["timing"] == "instant" else sorcery_window(side)
                variants.append(("", [(window, const(1))], [], definition.get("manaCost")))
                if profile["timing"] != "instant":
                    for source, place in self.flash.get(side, []):
                        if self._matches(definition, source):
                            variants.append(("@flash", [(instant_window(side), const(1)), (place, const(1))], [],
                                             definition.get("manaCost")))
                            break
                for alt_index, alt in enumerate(profile.get("alternativeCosts") or []):
                    extra: list[tuple[str, Expr]] = []
                    if alt.get("exileFromHand"):
                        extra += [(f"hand:{side}", const(1))]
                    mana = alt.get("mana") or {}
                    cost = "".join(f"{{{c}}}" * n for c, n in (mana.get("pips") or {}).items())
                    cost += f"{{{mana.get('generic')}}}" if mana.get("generic") else ""
                    variants.append((f"@alt{alt_index}", [(window, const(1))], extra, cost or "{0}"))
                    if alt.get("life"):
                        variants[-1] = (variants[-1][0], variants[-1][1], variants[-1][2] +
                                        [("life", const(alt["life"]))], variants[-1][3])
                kicker = _kicker(definition)
                for suffix, reads, extra, mana_cost in variants:
                    self.cast(side, name, definition, suffix, reads, extra, mana_cost)
                    if kicker is not None and suffix in {"", "@flash"}:
                        # its kicker paid too: its mana with the spell's, the permanent it
                        # sacrifices (`cast`), the kicked branch of its effects (CR 702.33d)
                        self.cast(side, name, definition, f"{suffix}@kicked", reads, extra,
                                  f"{mana_cost or ''}{kicker[0]}", kicker=kicker)
                for ability in _keyword_abilities(definition):
                    kind = str(ability.get("kind"))
                    if kind in GRAVEYARD_CASTS:
                        self.graveyard_cast(side, name, definition, kind, ability, window)
            for adventure, card in sorted(self.adventures[side].items()):
                self.adventure_casts(side, adventure, card)
            for face, card in sorted(self.faces[side].items()):
                if face not in self.adventures[side]:
                    self.face_play(side, face, card)

    def face_play(self, side: str, face: str, card: str) -> None:
        """One face of a split or modal double-faced card in the hand: a land face is played as a
        land, any other face cast for its own cost and timing, with its own rules (CR 709.3, 712.12)."""
        from .cast_profile import cast_profile

        definition = self.definitions[side][face]
        if _is_type(definition, "Land"):
            self.land_play(side, face, definition, card=card)
            return
        window = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, face, definition, "", [(window, const(1))], [], definition.get("manaCost"), card=card)

    def adventure_casts(self, side: str, adventure: str, card: str) -> None:
        """An Adventure is cast from the hand with its card, for its own cost and timing; the card
        then goes to exile on an adventure (`adventure:side:card`), from where its creature or
        permanent may be cast for the card's own cost (CR 715.3, 715.4)."""
        from .cast_profile import cast_profile

        spell = self.definitions[side][adventure]
        definition = self.definitions[side].get(card) or {}
        window = instant_window(side) if cast_profile(spell)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, adventure, spell, "", [(window, const(1))], [], spell.get("manaCost"), card=card,
                  after="adventure")
        own = str(definition.get("manaCost") or "").split(" // ")[0]
        timing = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, card, definition, "@adventure", [(timing, const(1))], [(f"exile:{side}", const(1))], own,
                  zone="adventure")

    def graveyard_cast(self, side: str, name: str, definition: Mapping[str, Any], kind: str,
                       ability: Mapping[str, Any], window: str) -> None:
        """Flashback and kin: cast from the graveyard for the keyword's cost; the spell is exiled
        after (back to the graveyard with retrace). Escape's "exile N other cards" and a discard
        are extra inputs on the graveyard or hand counts."""
        single = ability.get("cost")
        costs: list[Mapping[str, Any]] = [single] if isinstance(single, Mapping) else []
        costs += [c for c in ability.get("costs") or [] if isinstance(c, Mapping)]
        mana_cost: Any = definition.get("manaCost")
        extra: list[tuple[str, Expr]] = []
        for cost in costs:
            if cost.get("kind") == "payMana":
                mana_cost = cost.get("manaCost")
            elif cost.get("kind") in {"exileCard", "exileCards"}:
                count = self.quantity(cost.get("count"), side) if cost.get("count") is not None else const(1)
                extra.append((f"gy:{side}", count))
                self.net.place(f"exile:{side}", "zone", side)
            elif cost.get("kind") in {"discardCard", "discardCards"}:
                extra.append((f"hand:{side}", const(1)))
            elif cost.get("kind") == "payLife":
                extra.append(("life", self.quantity(cost.get("amount"), side)))
        if kind in {"jumpStart", "graveyardCastWithDiscard"} and not any(p == f"hand:{side}" for p, _ in extra):
            extra.append((f"hand:{side}", const(1)))
        self.cast(side, name, definition, f"@{kind}", [(window, const(1))], extra, mana_cost, zone="gy",
                  after=GRAVEYARD_CASTS[kind])

    def modal_casts(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
                    reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any,
                    choice: tuple[str, list[str], int, int], *, zone: str, after: str, card: str | None,
                    kicker: tuple[str, bool, Any] | None = None) -> None:
        """"Choose one or more" (CR 700.2): one cast per mode, with that mode's effects only, and
        one per set of several modes, up to the most the spell lets its caster choose, with the
        effects of each mode chosen. Escalate makes each mode beyond the first cost its cost once
        more (CR 702.120a), read from the IR. Branching stays bounded: a set joins only modes that
        change something the net reads (an effect the walker gives, a keyword granted), at most
        `MAX_MODE_SETS` sets. An escalate cost the net cannot pay leaves the one-mode casts only."""
        decision, options, least, most = choice
        sets: list[tuple[str, ...]] = [(mode,) for mode in options] if least <= 1 else []
        escalate = self._escalate_cost(side, definition)
        if escalate is not None:
            useful = [mode for mode in options if self._mode_reads(side, name, definition, decision, mode)]
            sets += [chosen for k in range(max(2, least), min(most, len(useful)) + 1)
                     for chosen in combinations(useful, k)][:MAX_MODE_SETS]
        for chosen in sets:
            more = float(len(chosen) - 1)
            mana, paid, discarded = escalate if escalate is not None and more else ("", [], [])
            self._only_mode = (decision, frozenset(chosen))
            try:
                self.cast(side, name, definition, f"{suffix}#{'+'.join(chosen)}", reads,
                          [*extra, *((place, const(n * more)) for place, n in paid)],
                          f"{mana_cost or ''}{mana * int(more)}" if mana else mana_cost,
                          zone=zone, after=after, card=card, kicker=kicker,
                          paid_out=[(place, const(n * more)) for place, n in discarded])
            finally:
                self._only_mode = None

    def _escalate_cost(self, side: str, definition: Mapping[str, Any]) -> tuple[
            str, list[tuple[str, float]], list[tuple[str, float]]] | None:
        """What each mode beyond the first costs: nothing without escalate; with it, the cost of
        its `keywordAbility` (CR 702.120a): mana (`payMana`), life (`payLife`, a constant), a card
        discarded from the hand (`discardCard`), or several of them (`compositeCost`). As (mana
        symbols, input arcs, output arcs); None for a cost the net does not read."""
        costs = [(r.get("ability") or {}).get("cost") for r in definition.get("rules") or []
                 if isinstance(r, Mapping) and r.get("kind") == "keywordAbility"
                 and (r.get("ability") or {}).get("kind") == "escalate"]
        if not costs:
            return "", [], []
        mana, ins, outs = "", [], []
        parts: list[Any] = [costs[0]]
        while parts:
            cost = parts.pop(0)
            if not isinstance(cost, Mapping):
                self.net.unclassified["escalate:unread"] += 1
                return None
            kind = cost.get("kind")
            if kind == "compositeCost":
                parts += list(cost.get("costs") or [])
            elif kind == "payMana" and isinstance(cost.get("manaCost"), str):
                mana += cost["manaCost"]
            elif kind == "payLife" and (cost.get("amount") or {}).get("kind") == "integer":
                ins.append(("life", _number(cost["amount"].get("value"))))
            elif kind == "discardCard":
                ins.append((f"hand:{side}", 1.0))
                outs += [(f"gy:{side}", 1.0), (f"discarded:{side}", 1.0)]
            else:
                self.net.unclassified[f"escalate:{kind}"] += 1
                return None
        return mana, ins, outs

    def _mode_reads(self, side: str, name: str, definition: Mapping[str, Any], decision: str, mode: str) -> bool:
        """A mode changes something the net reads: an effect under its `selectionContains`
        condition gives an edge of the walker, or grants a keyword `grants` reads."""
        rules = definition.get("rules") or []
        for index, rule in enumerate(rules):
            if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
                continue
            for edge in self.edges.get(f"ability:{side}:{name}:{index}", []):
                if _selection_mode(rules, str(edge.get("provenance", {}).get("path", ""))) == (decision, mode):
                    return True
            if any(selection == (decision, mode) and effect.get("kind") == "grantKeyword"
                   for effect, selection in _modal_effects(rule.get("effects"))):
                return True
        return False

    def cast(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
             reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any, *,
             zone: str = "hand", after: str = "graveyard", card: str | None = None,
             paid_out: Sequence[tuple[str, Expr]] = (), kicker: tuple[str, bool, Any] | None = None) -> None:
        """One way to cast a card: from `zone` (hand or graveyard), then to `after` if it is no
        permanent; `paid_out` are what paying its additional costs makes (a discarded card's
        graveyard). With storm, each effect of the spell repeats once per spell cast before it this
        turn (the copies), read on the storm count before this cast adds to it. With `kicker`
        (`_kicker`), the cast pays it: its effects are the kicked branch's, and a kicker that
        sacrifices a permanent has a variant per permanent it may take."""
        if kicker is not None and not self._kicked:
            self._kicked = True
            try:
                self.cast(side, name, definition, suffix, reads, extra, mana_cost, zone=zone, after=after,
                          card=card, paid_out=paid_out, kicker=kicker)
            finally:
                self._kicked = False
            return
        rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
        choice = _mode_choice(rules) if self._only_mode is None else None
        if choice is not None:
            self.modal_casts(side, name, definition, suffix, reads, extra, mana_cost, choice,
                             zone=zone, after=after, card=card, kicker=kicker)
            return
        permanent = not (_is_type(definition, "Instant") or _is_type(definition, "Sorcery"))
        quiet, always = self._quiet_places(side, name, side) if permanent and (
            self.etb.get(f"{side}:{name}") or self.etb_if.get(f"{side}:{name}")) else ([], False)
        if quiet and not always and not self._quiet:
            # its enter triggers stopped while a suppression is there (`_quiet_places`): a cast of
            # its own, where they do nothing
            self._quiet = True
            try:
                self.cast(side, name, definition, f"{suffix}~quiet", reads, extra, mana_cost,
                          zone=zone, after=after, card=card, kicker=kicker)
            finally:
                self._quiet = False
        reducers = tuple(r for card_filter, r in self.reducers.get(side, []) if self._matches(definition, card_filter))
        convoke = any(a.get("kind") == "convoke" for a in _keyword_abilities(definition))
        mana_arcs, generic = self.mana_cost_arcs(side, mana_cost, reducers, convoke=convoke)
        life = [a for a in extra if a[0] == "life"]
        extra = [a for a in extra if a[0] != "life"]
        # the player each chosen mode is aimed at, when it chooses one (`_mode_player`)
        players = {m: p for m in sorted(self._only_mode[1]) if (p := _mode_player(rules, m)) is not None} \
            if self._only_mode else {}
        t = Transition(
            f"cast:{side}:{name}{suffix}", "cast", side, name, f"{side} casts {name}{suffix}",
            inputs=[(f"{zone}:{side}:{card or name}", const(1)), (f"{zone}:{side}", const(1)), *mana_arcs, *extra],
            reads=reads, generic=generic,
            outputs=[(f"storm:{side}", const(1)), *[(f"lifeLost:{side}", w) for _, w in life], *paid_out],
            provenance={"card": name, "path": "manaCost",
                        **({"mode": "+".join(sorted(self._only_mode[1]))} if self._only_mode else {}),
                        **({"modes": sorted(self._only_mode[1])} if self._only_mode and len(self._only_mode[1]) > 1
                           else {}),
                        **({"faceOf": card} if card and card != name else {}),  # a face of the card `card`
                        **({"modePlayers": players} if players else {}),
                        **({"kicked": True} if self._kicked else {}),
                        **({"convoke": True} if convoke else {}),
                        **({"fused": definition["fusedFrom"]} if definition.get("fusedFrom") else {})},
            resets=self.convoke_resets(side) if convoke else [],
        )
        t.guards += [Guard(place, "<=", const(0), "prohibition") for place in self.prohibited.get(f"cast:{side}", [])]
        t.guards += life_payable(side, [w for _, w in life])
        if convoke:
            t.guards += self.convoke_guards(side, mana_cost, reducers)
        if quiet and not always:
            t.guards.append(self._quiet_guards(quiet)[1 if self._quiet else 0])
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        storm = "storm" in _keywords(definition)
        for index, rule in enumerate(rules):
            if rule.get("kind") == "spellAbility":
                ins, outs, more = self.effect_arcs(side, name, index)
                outs = [*outs, *self.land_untaps(side, rule)]
                t.inputs += ins
                if storm:
                    outs = [(place, _with_copies(weight, side)) for place, weight in outs]
                t.outputs += outs
                picks += more
        if permanent:
            t.outputs += self.enter_arcs(side, name, definition, cast=True)
            for place in [] if self._quiet or always else self.etb.get(f"{side}:{name}", []):
                ins, outs, more = place
                t.inputs += ins
                t.outputs += outs
                picks += more
        elif after == "exile":
            t.outputs.append((f"exile:{side}", const(1)))
        elif after == "adventure":
            t.outputs += [(f"exile:{side}", const(1)), (f"adventure:{side}:{card or name}", const(1)),
                          (f"adventure:{side}", const(1))]
        else:
            t.outputs += [(f"gy:{side}:{card or name}", const(1)), (f"gy:{side}", const(1))]
        t.outputs += self.cast_signal(side, definition)
        sacrificed = _sacrificed_creature(definition)
        spell_rules = [r for r in rules if r.get("kind") == "spellAbility"]
        # a spell's X: one cast per X, unless it picks X cards (`_x_picks` has a cast per X then)
        x_in_cost = str(definition.get("manaCost") or "").count("{X}") \
            if _spell_x(definition) and not any(_mentions_x(edge.get("quantity")) for edge, _, _ in picks) else 0
        for chosen, numbers in self.chosen_variants(t, side, spell_rules, x_in_cost=x_in_cost):
            self._chosen = numbers  # the targets' damage reads the chosen number too
            cases = [c for x_case in self.x_variants(chosen, side, name, definition)
                     for copy_case in self.copy_variants(x_case, side, name, definition)
                     for c in self.conditioned(copy_case, side, name, picks if copy_case is x_case else [], permanent)]
            for case, case_picks in cases:
                for transition in self.expand_picks(case, case_picks):
                    for variant in self.attach_variants(transition, side, name):
                        for aimed in (edict for player in self.player_variants(variant, side, name)
                                      for edict in self.target_player_edict(player, side, name, spell_rules)):
                            for paid in (self.own_sacrifices(aimed, side, name, *sacrificed) if sacrificed else [aimed]):
                                for kicked in self.kicker_sacrifices(paid, side, name, kicker):
                                    for countered in self._spell_counters(kicked, side, definition):
                                        self.net.add(countered)
            self._chosen = {}

    def kicker_sacrifices(self, t: Transition, side: str, name: str,
                          kicker: tuple[str, bool, Any] | None) -> list[Transition]:
        """A cast whose kicker sacrifices a permanent (CR 702.33a, 601.2h): one variant per
        permanent of its caster's the kicker's filter accepts (a creature dies, its death triggers
        fire, `zone_change_signals`); none there, no kicked cast. Any other cast as it is."""
        if kicker is None or not kicker[1]:
            return [t]
        where = kicker[2]
        out = self.own_sacrifices(t, side, name, where, False, counted=False) \
            if _creatures_may_match(where) else []
        out += self.own_card_sacrifices(t, side, name, where, False)
        for variant in out:
            variant.provenance = {**variant.provenance, "kicked": True}
        return out

    def chosen_variants(self, base: Transition, side: str, rules: Sequence[Mapping[str, Any]],
                        paid_x: bool = False, x_in_cost: int = 0) -> list[tuple[Transition, dict[str, float]]]:
        """A number its controller chooses as the ability resolves (`chooseNumber`, "pay any
        amount of energy, deal that much"): one variant per number from the minimum to the maximum,
        each with the number in place of `bound:chosen:<binding>` (and in the damage its targets
        take: the builder reads the number while their variants are made). A maximum that counts
        its controller's counters is reached by what it holds then: the counters the ability gave
        before the choice, then those it already had; paying for the number takes the counters
        given first (CR 107.14: energy is paid as the effect says). An unread maximum keeps the
        number at 1."""
        choices: list[tuple[str, int, int, tuple[str, float] | None]] = []
        x_cost: tuple[int, str | None] | None = None
        for rule in rules:
            effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
            per_x = _x_in_costs(rule) if paid_x else 0
            declared = [d for d in (rule.get("declaration") or {}).get("decisions") or [] if isinstance(d, Mapping)
                        and d.get("kind") == "chooseNumber" and d.get("id") == X_DECISION]
            if per_x and declared:
                # an X announced as the ability is activated and paid in its cost (CR 107.3, 602.2b),
                # with mana of one colour only when the ability says so
                low = declared[0].get("minimum")
                least = int(_number(low.get("value") if isinstance(low, Mapping) else low))
                choices.append((X_DECISION, least, MAX_CHOSEN, None))
                x_cost = (per_x, (rule.get("xManaRestriction") or {}).get("mana"))
            for at, effect in enumerate(effects):
                if effect.get("kind") != "chooseNumber" or not effect.get("bind"):
                    continue
                low = effect.get("minimum") or {}
                high = effect.get("maximum") or {}
                least = int(_number(low.get("value"))) if low.get("kind") == "integer" else 0
                if high.get("kind") == "integer":
                    choices.append((str(effect["bind"]), least, int(_number(high.get("value"))), None))
                elif high.get("kind") == "countPlayerCounters" and _controller_of_self(high.get("player")):
                    # counters the ability gave its controller before the choice offset the payment
                    given = sum(_number((e.get("count") or {}).get("value"))
                                for e in effects[:at] if e.get("kind") == "addPlayerCounters"
                                and e.get("counter") == high.get("counter") and _controller_of_self(e.get("player"))
                                and (e.get("count") or {}).get("kind") == "integer")
                    choices.append((str(effect["bind"]), least, MAX_CHOSEN, (f"counters:{side}", given)))
                else:
                    self.net.unclassified[f"chooseNumber:maximum:{high.get('kind')}"] += 1
                    choices.append((str(effect["bind"]), 1, 1, None))
        if x_in_cost and not choices:
            # a spell's X, announced as it is cast and paid with its mana cost (CR 107.3, 601.2b):
            # one cast per X
            choices.append((X_DECISION, 0, MAX_CHOSEN, None))
            x_cost = (x_in_cost, None)
        if not choices:
            return [(base, {})]
        if len(choices) > 1:
            self.net.unclassified["chooseNumber:several"] += 1
            choices = choices[:1]
        binding, least, most, offset = choices[0]
        placeholder = f"bound:chosen:{binding}"
        out: list[tuple[Transition, dict[str, float]]] = []
        idle: list[tuple[Transition, dict[str, float]]] = []
        """Choices that take and make nothing (X = 0 of an ability with no other cost): a free move
        back to the same position, a cycle the proof numbers grow on without end, and never better
        than not acting. Left out, unless every choice is one."""
        for n in range(least, most + 1):
            stats = {placeholder: const(float(n))}
            inputs = _bind_arcs(base.inputs, stats)
            outputs = _bind_arcs(base.outputs, stats)
            if offset is not None:
                place, given = offset
                paid = [i for i, (p, w) in enumerate(base.inputs) if p == place and placeholder in w.places()]
                gained = [i for i, (p, w) in enumerate(base.outputs) if p == place and w.constant() == given]
                if given and len(paid) == 1 and len(gained) == 1:
                    left = given - n
                    inputs = [arc for i, arc in enumerate(inputs) if i != paid[0]] + \
                        ([(place, const(-left))] if left < 0 else [])
                    outputs = [arc for i, arc in enumerate(outputs) if i != gained[0]] + \
                        ([(place, const(left))] if left > 0 else [])
            generic = base.generic
            if binding == X_DECISION and x_cost is not None and n:
                x_paid = float(x_cost[0] * n)
                if x_cost[1]:
                    inputs = [*inputs, (f"mana:{side}:{x_cost[1]}", const(x_paid)), (f"mana:{side}", const(x_paid))]
                elif generic is None:
                    generic = (side, const(x_paid))
                elif isinstance(generic[1], Lin):
                    generic = (generic[0], Lin(generic[1].const + x_paid, generic[1].terms, generic[1].floor))
            # a "destroy each" under an X condition the X does not meet is not done
            outputs = [(p, w) for p, w in outputs
                       if not (p in self.each_destroys and not w.places() and w.value({}) <= 0)]
            approximate: dict[str, str] = {}
            if binding == X_DECISION and n == most == MAX_CHOSEN and side != "me":
                # the opponent's X stops at MAX_CHOSEN: a larger X it could pay is a reply the
                # net does not have, so a proof through its largest X is flagged (`approx` places)
                outputs = [*outputs, (self.net.place("approxXCap", "rule", None, conserved=False), const(1))]
                approximate = {"approximate": f"X stops at {MAX_CHOSEN}"}
            noop = generic is None and not base.resets and not base.transfers and \
                all(w.constant() == 0 for _, w in [*inputs, *outputs])
            (idle if noop else out).append((Transition(
                f"{base.id}:n{n}", base.kind, base.side, base.card, f"{base.label} (chooses {n})",
                inputs=inputs, reads=_bind_arcs(base.reads, stats),
                guards=[Guard(g.place, g.op, _bind_expr(g.rhs, stats), g.family) for g in base.guards],
                outputs=outputs, generic=generic, max_fires=base.max_fires,
                # an X paid in the cost is the `xValue` the Engine shows on each activation option
                provenance={**base.provenance, "chosen": n, **approximate,
                            **({"x": n} if binding == X_DECISION and x_cost is not None else {})},
            ), {binding: float(n)}))
        return out or idle

    def x_variants(self, base: Transition, side: str, name: str, definition: Mapping[str, Any]) -> list[Transition]:
        """A creature that enters with counters for the X paid (CR 107.3): one cast per useful X
        (`entering_options`), each paying X for every {X} of its cost, its counters added to its
        kind's lasting bonus. With no toughness left (CR 704.5f) it is put into its owner's
        graveyard as it enters: no creature of it stays, its enter signals still go. Its counters
        are counters too: its side's count (a cost that removes one) and its kind's (`ctr`, `mctr`).
        Its toughness is read over its kind's (at least 1), as the Engine's live toughness is
        (`zero_toughness_dies`)."""
        options = _x_entering(definition)
        if not options:
            return [base]
        info = self.net.kinds.get((side, name))
        if info is None:
            return [base]
        per_x = str(definition.get("manaCost") or "").count("{X}")
        printed = _toughness_printed(definition)
        stays = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES} | \
            {f"{count}:{side}" for count in ("perms", "creatures", "artifacts", "lands")} | \
            {place for place, _ in self.net.cards.get(f"{side}:{name}", {}).get("presence", [])}
        out = []
        for option in options:
            x = int(option["x"])
            counters = option.get("counters") or {}
            plus, minus = float(counters.get("+1/+1", 0)), float(counters.get("-1/-1", 0))
            grow = plus - minus
            paid = float(per_x * x)
            generic = base.generic
            if paid and generic is None:
                generic = (side, const(paid))
            elif paid and generic is not None and isinstance(generic[1], Lin):
                generic = (generic[0], Lin(generic[1].const + paid, generic[1].terms, generic[1].floor))
            if printed + grow <= 0:
                outputs = [arc for arc in base.outputs if arc[0] not in stays] + \
                    [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
            else:
                outputs = [*base.outputs,
                           *([(f"boost:{side}:{name}", const(grow))] if grow else []),
                           *([(f"tough:{side}:{name}", const(printed + grow - info["toughness"]))]
                             if printed + grow != info["toughness"] else []),
                           *([(f"counters:{side}", const(plus + minus))] if plus + minus else []),
                           *([(self.net.place(f"ctr:{side}:{name}", "rule", side), const(plus))] if plus else []),
                           *([(self.net.place(f"mctr:{side}:{name}", "rule", side), const(minus))] if minus else [])]
            out.append(Transition(
                f"{base.id}:x{x}", base.kind, base.side, base.card, f"{base.label} (X={x})",
                inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                outputs=outputs, generic=generic, max_fires=base.max_fires,
                provenance={**base.provenance, "x": x},
            ))
        return out

    def copy_variants(self, base: Transition, side: str, name: str, definition: Mapping[str, Any]) -> list[
            Transition]:
        """A creature that may enter as a copy of a creature its controller has (a replacement
        `copyEnteringPermanent` on its entering, with an optional choice of the creature): one
        cast per creature kind of mine its filter accepts, which enters as one more creature of
        that kind (its body, its enter triggers' arcs; the triggers' choices are left out); and
        the cast that copies nothing, which enters as itself. A copy that dies goes to the
        graveyard as the card it copied: not told apart."""
        choice = _entry_copy(definition)
        if choice is None or (side, name) not in self.net.kinds:
            return [base]
        stays = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES} | \
            {f"{count}:{side}" for count in ("perms", "creatures", "artifacts", "lands")} | \
            {place for place, _ in self.net.cards.get(f"{side}:{name}", {}).get("presence", [])}
        own = [arc for arc in base.outputs if arc[0] not in stays]
        out = [base]  # it copies nothing: it enters as itself (with no toughness, it dies: `zero_toughness_dies`)
        for (q, kind), info in sorted(self.net.kinds.items()):
            copied = self.definitions.get(side, {}).get(str(info.get("card") or kind))
            if q != side or kind in (*UNKNOWN_KINDS, name) or info.get("parents") or copied is None or \
                    not self._matches(copied, choice):
                continue
            enters, taken = self.enter_arcs(side, kind, copied), list[tuple[str, Expr]]()
            for ins, outs, _ in [] if self._quiet else self.etb.get(f"{side}:{kind}", []):
                enters, taken = [*enters, *outs], [*taken, *ins]
            out.append(Transition(
                f"{base.id}~copy:{kind}", base.kind, base.side, base.card, f"{base.label}, as a copy of {kind}",
                inputs=[*base.inputs, *taken], reads=list(base.reads),
                guards=[*base.guards, _present(side, kind)], outputs=[*own, *enters],
                generic=base.generic, max_fires=base.max_fires, provenance={**base.provenance, "copies": kind}))
        return out

    def zero_toughness_dies(self) -> None:
        """A creature with toughness 0 or less is put into its owner's graveyard (CR 704.5f), as a
        state-based check: an urgent move from each place of a kind whose printed toughness is 0
        or less, while its bonuses leave it there (a card whose toughness is not a number, `*`,
        is left out: its toughness is not read). It dies: its dies triggers fire. A kind an
        end-of-turn shrink or -1/-1 counters reach (`shrunk`) dies once that leaves it no toughness.

        The copies of a kind share their toughness, so they all die in the same check, in one
        event (CR 704.3): the net takes them one at a time, and each one that died counts in
        `dying:` until none of the kind is left, so a watcher of "another creature dies" still
        sees the copies that died with it (CR 603.10a, `zone_change_signals`)."""
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind)) or {}
            printed = str(definition.get("toughness", ""))
            if (q, kind) in self.shrunk and kind not in UNKNOWN_KINDS and (q, kind) not in self.zero_dies_done:
                # toughEot <= -(its body's toughness + its lasting bonuses)
                rhs = Lin(-float(info["toughness"]), tuple((-c, place, h) for c, place, h in _lasting(q, kind, info, "tough")),
                          floor=-1e9)
                self._zero_dies(q, kind, info, Guard(f"toughEot:{q}:{kind}", "<=", rhs))
                self.zero_dies_done.add((q, kind))
                continue
            if kind in UNKNOWN_KINDS or info.get("parents") or not printed.lstrip("-").isdigit() or float(printed) > 0:
                continue
            # tough + toughEot <= -printed; a creature entering with X counters has its toughness
            # read over its kind's (`x_variants`, as a live one's is): tough + toughEot <= -kind's
            base = float(info["toughness"]) if _x_entering(definition) else float(printed)
            left = Lin(-base, ((-1.0, f"toughEot:{q}:{kind}", False),), floor=-1e9)
            self._zero_dies(q, kind, info, Guard(f"tough:{q}:{kind}", "<=", left))

    def _zero_dies(self, q: str, kind: str, info: Mapping[str, Any], zero: Guard) -> None:
        """The urgent deaths of the copies of `kind` with no toughness (`zero`), one per zone they
        may be in, each counted in `dying:` while copies of the kind are left; once none is,
        the count is cleared (the event is over)."""
        dying = self.net.place(f"dying:{q}:{kind}", "counter", q, f"{kind} dying in this check")
        for zone in BATTLEFIELD_ZONES:
            self.net.add(Transition(
                f"zero:{q}:{kind}:dies{'' if zone == 'bf' else '@' + zone}", "die", q, info.get("card"),
                f"{kind} dies with no toughness", urgent=True, guards=[zero],
                inputs=[(f"{zone}:{q}:{kind}", const(1)), *_dies(q)],
                outputs=[*_to_graveyard(q, info), (dying, const(1))]))
        others = tuple((-1.0, f"{z}:{q}:{kind}", False) for z in BATTLEFIELD_ZONES if z != "bf")
        self.net.add(Transition(
            f"zero:{q}:{kind}:died", "clear", q, info.get("card"), f"every {kind} with no toughness died",
            urgent=True, guards=[Guard(dying, ">=", const(1)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others, floor=-1e9))],
            inputs=[(dying, tokens(dying))]))

    def _spell_counters(self, t: Transition, side: str, definition: Mapping[str, Any]) -> list[Transition]:
        out = [t]
        for rule in definition.get("rules") or []:
            if isinstance(rule, Mapping) and rule.get("kind") == "spellAbility":
                out = [variant for one in out for variant in self.counter_variants(one, side, rule)]
        return out

    def conditioned(self, t: Transition, side: str, name: str,
                    picks: list[tuple[Mapping[str, Any], str, str]], permanent: bool = True) -> list[
            tuple[Transition, list[tuple[Mapping[str, Any], str, str]]]]:
        """A permanent's enter triggers that check a condition (`etb_if`): one entering where the
        condition holds (guarded, with the trigger's arcs) and one where it does not (without)."""
        if not permanent or self._quiet:
            return [(t, picks)]
        cases = [(t, list(picks))]
        for (ins, outs, more), (place, least) in self.etb_if.get(f"{side}:{name}", []):
            split = []
            for case, case_picks in cases:
                met = Transition(
                    f"{case.id}+if", case.kind, case.side, case.card, f"{case.label} (condition met)",
                    inputs=[*case.inputs, *ins], reads=list(case.reads),
                    guards=[*case.guards, Guard(place, ">=", const(least))],
                    outputs=[*case.outputs, *outs], generic=case.generic, max_fires=case.max_fires,
                    provenance={**case.provenance, "condition": place},
                )
                case.guards.append(Guard(place, "<=", const(least - 1)))
                split += [(case, case_picks), (met, [*case_picks, *more])]
            cases = split
        return cases

    def attach_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that gives the creature it enchants power, toughness or keywords: one cast per
        creature kind it may enchant (mine for a bonus, the opponent's for a malus). Power and
        toughness alone add to the kind's `boost` and `tough`; keywords move one creature to a
        derived kind `kind+keywords` (its body with the bonus), for as long as the Aura stays.
        A creature that grows with each Aura or Equipment attached to it (a static on itself
        counting the permanents attached to it) grows by that much more. The creature may have
        entered this turn (`new`). An Aura that gives nothing the net reads: `_link_variants`."""
        if _enchants_land(self.definitions.get(side, {}).get(name) or {}):
            return self.land_attach_variants(base, side, name)
        attached = getattr(self, "attached", {}).get(f"{side}:{name}")
        if (side, name) in self.net.equipment or _is_type(self.definitions.get(side, {}).get(name) or {}, "Equipment"):
            return [base]  # an Equipment enters attached to nothing (`equipment_moves`)
        if not attached or (not attached["power"] and not attached["toughness"] and not attached["keywords"]
                            and not attached.get("counted")):
            return self._link_variants(base, side, name)
        from .graph import other

        malus = attached["power"] < 0 or attached["toughness"] < 0 or bool(RESTRICTIONS & attached["keywords"])
        # the side it is meant for first; an Aura whose enchant filter names no controller may also
        # go on the other side's creature (a bonus on a creature that cannot block anyway)
        owners = [other(side) if malus else side]
        definition_of_aura = self.definitions.get(side, {}).get(name, {})
        if "controller" not in str(_enchant_filter(definition_of_aura)):
            owners.append(side if malus else other(side))
        # "whenever enchanted creature deals damage, you gain that much life": its controller gains
        # what the creature deals on whichever side it is (`_foreign_lifegain`), a line of its own
        foreign_gain = LIFE_ON_DAMAGE in attached["keywords"]
        out: list[Transition] = []
        for (q, kind), info in sorted(self.net.kinds.items(), key=lambda item: (owners.index(item[0][0])
                                                                               if item[0][0] in owners else 9, item[0][1])):
            if q not in owners or kind in UNKNOWN_KINDS:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")), {})
            more_power, more_toughness = _per_attachment(definition)
            power, toughness = attached["power"] + more_power, attached["toughness"] + more_toughness
            # on the other side's creature (kept only to follow the Engine) the keywords are left
            # out: a derived kind there would add its whole combat to the net; unless the Aura
            # restricts its blocks, which is why it goes there
            # haste is left out too: it only lifts summoning sickness, which the Aura's move onto
            # a creature that entered this turn does (`new` to `bf`), and a derived kind per Aura
            # with haste doubled the combat of the kinds it may enchant
            extra = sorted(attached["keywords"] - set(info["keywords"]) - {"haste"}) \
                if q == owners[0] or RESTRICTIONS & attached["keywords"] else []
            self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)  # the reader fills it
            # on a creature that entered this turn (`new`) too: with haste from the Aura, it may attack
            hasty = "haste" in attached["keywords"]
            if extra:
                derived = derive_kind(self.net, q, kind, extra, power=info["power"] + power,
                                      toughness=info["toughness"] + toughness)
                inputs = [(f"bf:{q}:{kind}", const(1))]
                outputs = [(f"bf:{q}:{derived}", const(1))]
                arrived = [([(f"new:{q}:{kind}", const(1))], [(f"{'bf' if hasty else 'new'}:{q}:{derived}", const(1))])]
            else:
                inputs, outputs = [], [(f"boost:{q}:{kind}", carried_const(power)),
                                       (f"tough:{q}:{kind}", carried_const(toughness))]
                arrived = [([(f"new:{q}:{kind}", const(1))], [(f"bf:{q}:{kind}", const(1))])] if hasty else []
            holder = derived if extra else kind
            outputs.append((self.net.place(f"enchants:{side}:{name}:{q}:{holder}", "rule", side), const(1)))
            for counted, target, s, n, per_power, per_toughness in self.count_bonuses_of:
                if (target, s, n) == ("attached", side, name):  # its count bonus as it is now
                    outputs += [(f"boost:{q}:{holder}", Lin(0.0, ((per_power, counted, False),), floor=-1e9)),
                                (f"tough:{q}:{holder}", Lin(0.0, ((per_toughness, counted, False),), floor=-1e9))]
            self.attach_arcs[(side, name)].append(
                (kind, list(inputs), [] if inputs else [(f"bf:{q}:{kind}", const(1))], list(outputs)))
            provenance = {**base.provenance, "enchants": kind,
                          **({"unlikely": True} if q != owners[0] and not foreign_gain else {})}
            out.append(Transition(
                f"{base.id}@{kind}", base.kind, base.side, base.card, f"{base.label} on {kind}",
                inputs=[*base.inputs, *inputs],
                reads=list(base.reads),
                # a creature to enchant: untapped, or (with nothing to move) anywhere on the battlefield
                guards=[*base.guards, *([] if inputs else [_present(q, kind)])],
                outputs=[*base.outputs, *outputs], generic=base.generic, max_fires=base.max_fires,
                provenance=provenance,
            ))
            for moved, put in arrived:
                out.append(Transition(
                    f"{base.id}@{kind}~new", base.kind, base.side, base.card, f"{base.label} on {kind} (entered this turn)",
                    inputs=[*base.inputs, *moved], reads=list(base.reads), guards=list(base.guards),
                    outputs=[*base.outputs, *put, *[arc for arc in outputs if not arc[0].startswith("bf:")]],
                    generic=base.generic, max_fires=base.max_fires, provenance=provenance,
                ))
        return out or [base]

    def _link_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that gives its creature nothing the net reads but watches it ("when enchanted
        creature dies, return that card to the battlefield", `attached_deaths`): one cast per
        creature kind its enchant filter accepts, on one of them anywhere on the battlefield
        (entered this turn included), which links the Aura to that kind (`enchants:`) so its
        trigger fires as one leaves (`attached_death_signals`). Any other such Aura: its cast
        alone (it falls with no creature, `auras_fall`)."""
        from .graph import other

        definition = self.definitions.get(side, {}).get(name) or {}
        where = _enchant_filter(definition)
        if not any((s, n) == (side, name) for _, s, n in self.attached_deaths) or "Creature" not in str(where):
            return [base]
        owners = [side, *([other(side)] if "controller" not in str(where) else [])]
        out = []
        for (q, kind), info in sorted(self.net.kinds.items(), key=lambda item: (owners.index(item[0][0])
                                                                               if item[0][0] in owners else 9, item[0][1])):
            creature = self.definitions.get(q, {}).get(str(info.get("card")))
            if q not in owners or kind in UNKNOWN_KINDS or not self.kind_accepts(creature, info, where):
                continue
            link = self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)
            out.append(replace(
                base, id=f"{base.id}@{kind}", label=f"{base.label} on {kind}", inputs=list(base.inputs),
                reads=list(base.reads), resets=list(base.resets), transfers=list(base.transfers),
                guards=[*base.guards, _present(q, kind)], outputs=[*base.outputs, (link, const(1))],
                provenance={**base.provenance, "enchants": kind, **({"unlikely": True} if q != side else {})}))
        return out or [base]

    def land_attach_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that enchants a land (`_enchants_land`): one cast per land of its controller's,
        by name, and per state, untapped or tapped. The land it goes on becomes a land of its own,
        `land+Aura` (`_land_aura_kind`, its own `bf:` and `tapped:` places, which the untap step
        untaps), linked to the Aura (`enchants:side:Aura:side:land+Aura`, which the reader also
        fills): the abilities the Aura grants are that land's alone (`aura_abilities`), so one
        Aura lends them to one land, and only while it is untapped. Its own mana abilities are the
        land's. Elsewhere (a land counted, tapped for a cost or destroyed by name) it is no land of
        that name."""
        out = []
        for land, definition in sorted(self.definitions.get(side, {}).items()):
            ready = f"bf:{side}:{land}"
            if land in self.pieces[side] or not _is_type(definition, "Land") or ready not in self.net.places:
                continue
            enchanted = _land_aura_kind(land, name)
            self.enchanted_lands[(side, enchanted)] = land
            link = self.net.place(f"enchants:{side}:{name}:{side}:{enchanted}", "rule", side)
            for zone in ("bf", "tapped"):
                taken = self.net.place(f"{zone}:{side}:{land}", "card", side)
                put = self.net.place(f"{zone}:{side}:{enchanted}", "card", side)
                out.append(replace(
                    base, id=f"{base.id}@{land}" + ("" if zone == "bf" else ":tapped"),
                    label=f"{base.label} on {land}" + ("" if zone == "bf" else " (tapped)"),
                    inputs=[*base.inputs, (taken, const(1))], reads=list(base.reads), guards=list(base.guards),
                    resets=list(base.resets), transfers=list(base.transfers),
                    outputs=[*base.outputs, (put, const(1)), (link, const(1))],
                    provenance={**base.provenance, "enchants": land, "enchantsTapped": zone == "tapped"}))
        return out or [base]

    def animated_variants(self) -> None:
        """A permanent that becomes a creature (`_animation`, its kind `card+creature`):
        - its activation from a tapped permanent too (it stays tapped), unless its cost taps it:
          then the tapped permanent is the one that becomes a creature, and an untapped one pays;
        - a land played this turn (`fresh:`, until the next turn) becomes a summoning-sick
          creature (`new:`, CR 302.6), the others a ready one;
        - its mana abilities while it is a creature (`card+creature` taps for the same mana).
        Run once the activations, the land plays and the mana abilities are built."""
        animated = {(str(info.get("base")), q): kind for (q, kind), info in self.net.kinds.items() if info.get("animated")}
        if not animated:
            return
        for card, q in animated:
            self.net.place(f"fresh:{q}:{card}", "zone", q)
        for t in list(self.net.transitions.values()):
            kind = animated.get((str(t.card), str(t.side)))
            if kind is None:
                continue
            q, card = str(t.side), str(t.card)
            ready, tapped, fresh = f"bf:{q}:{card}", f"tapped:{q}:{card}", f"fresh:{q}:{card}"
            made = f"bf:{q}:{kind}"
            if t.kind == "land":
                t.outputs.append((self.net.place(fresh, "zone", q), const(1)))
            elif t.kind == "mana" and any(p == ready for p, _ in t.inputs):
                swap = {ready: made, tapped: f"tapped:{q}:{kind}"}
                self.net.add(replace(t, id=f"{t.id}@{kind}", inputs=[(swap.get(p, p), w) for p, w in t.inputs],
                                     outputs=[(swap.get(p, p), w) for p, w in t.outputs],
                                     provenance={**t.provenance, "animated": kind}))
            elif t.kind == "activate" and any(p == made for p, _ in t.outputs) and any(p == ready for p, _ in t.inputs):
                if any(p == tapped for p, _ in t.outputs):
                    # its cost taps it: the permanent it tapped becomes the creature, tapped
                    outputs = [(f"tapped:{q}:{kind}" if p == made else p, w) for p, w in t.outputs if p != tapped]
                    inputs = list(t.inputs)
                    inputs.remove(next(arc for arc in inputs if arc[0] == ready))
                    t.outputs, t.inputs = outputs, inputs
                    continue
                self.net.add(replace(
                    t, id=f"{t.id}@tapped", inputs=[(tapped if p == ready else p, w) for p, w in t.inputs],
                    reads=[(tapped if p == ready else p, w) for p, w in t.reads],
                    outputs=[(f"tapped:{q}:{kind}" if p == made else p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "animatedFrom": "tapped"}))
                self.net.add(replace(
                    t, id=f"{t.id}@fresh", inputs=[*t.inputs, (self.net.place(fresh, "zone", q), const(1))],
                    outputs=[(f"new:{q}:{kind}" if p == made else p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "animatedFrom": "fresh"}))
                # a ready one: one of the untapped ones that did not enter this turn
                t.guards = [*t.guards, Guard(ready, ">=", Lin(1.0, ((1.0, fresh, False),)))]

    def land_play(self, side: str, name: str, definition: Mapping[str, Any], *, card: str | None = None) -> None:
        sources: list[tuple[str, list[tuple[str, Expr]]]] = [("hand", [])]
        if self.permissions.get(f"landsFromGraveyard:{side}"):
            sources.append(("gy", [(self.permissions[f"landsFromGraveyard:{side}"], const(1))]))
        quiet, always = self._quiet_places(side, name, side, land=True) if \
            self.etb.get(f"{side}:{name}") or self.etb_if.get(f"{side}:{name}") else ([], False)
        for zone, extra_reads in sources:
            for silent in (False, True) if quiet and not always else (always,):
                t = Transition(
                    f"play:{side}:{name}{'' if zone == 'hand' else '@gy'}{'~quiet' if silent and not always else ''}",
                    "land", side, name, f"{side} plays {name}",
                    inputs=[(f"{zone}:{side}:{card or name}", const(1)), (f"{zone}:{side}", const(1)),
                            (f"landDrops:{side}", const(1))],
                    reads=[(sorcery_window(side), const(1)), *extra_reads],
                    outputs=self.enter_arcs(side, name, definition),
                    provenance={"card": name, "path": "typeLine",
                                **({"faceOf": card} if card and card != name else {})},
                )
                if quiet and not always:
                    # its enter triggers fire only while no suppression is there (`_quiet_places`)
                    t.guards.append(self._quiet_guards(quiet)[1 if silent else 0])
                picks: list[tuple[Mapping[str, Any], str, str]] = []
                for ins, outs, more in [] if silent else self.etb.get(f"{side}:{name}", []):
                    t.inputs += ins
                    t.outputs += outs
                    picks += more
                self._quiet = silent
                try:
                    cases = self.conditioned(t, side, name, picks)
                finally:
                    self._quiet = False
                for case, case_picks in cases:
                    for transition in self.expand_picks(case, case_picks):
                        self.net.add(transition)

    # -- abilities

    def costs(self, side: str, name: str, rule: Mapping[str, Any]) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]], tuple[str, Expr] | None, str]:
        """Inputs, outputs, reads and the generic mana of an ability's costs; and where the card is."""
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        reads: list[tuple[str, Expr]] = []
        generic = None
        zone = str(rule.get("activationZone") or "battlefield")
        here = {"hand": "hand", "graveyard": "gy"}.get(zone, "bf")
        tapped = sacrificed = discarded = False
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping):
                continue
            kind = cost.get("kind")
            own = (cost.get("permanent") or cost.get("object") or {}).get("kind") == "self"
            if kind == "tap" and own:
                tapped = True
            elif kind in {"sacrificePermanent", "exileSource"} and own:
                sacrificed = True
            elif kind == "payMana":
                arcs, generic = self.mana_cost_arcs(side, cost.get("manaCost"))
                inputs += arcs
            elif kind == "payLife":
                outputs.append((f"lifeLost:{side}", self.quantity(cost.get("amount"), side)))
            elif kind == "discardCard":
                if here == "hand":
                    sacrificed = discarded = True
                # else: the walker's hand -> graveyard move of the cost counts the card (`effect_arcs`)
            elif kind == "millCards":
                # a cost is paid in full (CR 118.3): the library must hold the cards to mill; the
                # walker's library -> graveyard move mills them (`effect_arcs`)
                count = self.quantity(cost.get("count"), side) if cost.get("count") is not None else const(1)
                reads.append((f"lib:{side}", count))
            elif kind == "payLoyalty":
                once = self.net.place(f"once:{side}:{name}", "rule", side)
                inputs.append((once, const(1)))
                amount = float((cost.get("amount") or {}).get("value", 0) or 0)
                loyalty = self.net.place(f"loyalty:{side}:{name}", "counter", side)  # the walker's own
                if amount < 0:
                    inputs.append((loyalty, const(-amount)))
                else:
                    outputs.append((loyalty, const(amount)))
            elif kind == "removeCounters" and (own := _own_counter(cost)):
                # "remove N counters from this permanent": from its own counters (`pctr:`)
                place = self.net.place(f"pctr:{side}:{name}:{own}", "counter", side)
                self.spent_counters.add(place)
                inputs.append((place, self.quantity(cost.get("count"), side)))
            elif kind in {"removeCounters", "payPlayerCounters"}:
                inputs.append((f"counters:{side}", self.quantity(cost.get("count"), side)))
        if rule.get("activationLimit"):
            once = self.net.place(f"once:{side}:{name}", "rule", side)
            if not any(place == once for place, _ in inputs):  # a loyalty cost is once per turn already
                inputs.append((once, const(1)))
        if here == "bf":
            if tapped:
                inputs.append((f"bf:{side}:{name}", const(1)))
                outputs.append((f"tapped:{side}:{name}", const(1)))
            if sacrificed:
                if not tapped:
                    inputs.append((f"bf:{side}:{name}", const(1)))
                else:
                    outputs.remove((f"tapped:{side}:{name}", const(1)))
                if name not in self.pieces[side]:  # a token ceases to exist (CR 111.7)
                    outputs += [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
                inputs.append((f"perms:{side}", const(1)))
                if name in self.pieces[side] and _is_type(self.definitions[side][name], "Artifact"):
                    inputs.append((f"artifacts:{side}", const(1)))
            if not tapped and not sacrificed:
                reads.append((f"bf:{side}:{name}", const(1)))
        else:
            if sacrificed:
                inputs += [(f"{here}:{side}:{name}", const(1)), (f"{here}:{side}", const(1))]
                outputs += [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))] if here == "hand" else \
                    [(f"exile:{side}", const(1))]
                if discarded:
                    outputs.append((f"discarded:{side}", const(1)))  # cycling discards the card itself
            else:
                reads.append((f"{here}:{side}:{name}", const(1)))
        return inputs, outputs, reads, generic, here

    def life_costs(self, side: str, rule: Mapping[str, Any]) -> list[Guard]:
        """The guard that its controller has the life its rule's life costs pay (`life_payable`)."""
        return life_payable(side, [self.quantity(cost.get("amount"), side) for cost in rule.get("costs") or []
                                   if isinstance(cost, Mapping) and cost.get("kind") == "payLife"])

    def mana_ability(self, side: str, name: str, index: int, rule: Mapping[str, Any],
                     definition: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        added_by_choice = _mana_added(rule)
        if not added_by_choice:
            self.net.unclassified["manaAbility:noAddMana"] += 1
            return
        # its other effects (a painland's damage to its controller): the ability's own arcs
        ins, outs, _ = self.effect_arcs(side, name, index)
        amount = _chosen_color_amount(rule)
        for choice, added in added_by_choice:
            weights: dict[str, Expr] = {c: const(n) for c, n in added.items()}
            if amount is not None and choice is not None:
                # "add X mana of any one colour": X of the colour chosen (devotion to it, for one)
                weights = {choice: self.devotion(self._player_side(amount.get("player"), side), [choice])
                           if amount.get("kind") == "devotionToChosenColor"
                           else self.quantity(amount, side)}
            t = Transition(
                f"mana:{side}:{name}:{index}{'' if choice is None else ':' + choice}", "mana", side, name,
                f"{name} adds {''.join(c * n for c, n in added.items()) if amount is None else 'X ' + str(choice)}",
                inputs=[*inputs, *ins], reads=list(reads), generic=generic, guards=self.life_costs(side, rule),
                outputs=[*outputs, *outs, *[(f"mana:{side}:{c}", w) for c, w in weights.items()],
                         (f"mana:{side}", weights[choice] if amount is not None and choice is not None
                          else const(sum(added.values())))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}]"},
            )
            for anywhere in self.sacrificed_itself(t, side, name, rule):
                for source in self.untapped_source(anywhere, side, name):
                    for paid in self.tap_chosen_variants(source, side, name, rule):
                        self.net.add(paid)

    def basic_mana(self, side: str, name: str, definition: Mapping[str, Any], rules: list[Mapping[str, Any]]) -> None:
        from .cast_profile import LAND_COLORS, subtypes

        if any(r.get("kind") == "manaAbility" for r in rules):
            return
        for color in [LAND_COLORS[t] for t in subtypes(str(definition.get("typeLine", ""))) if t in LAND_COLORS]:
            self.net.add(Transition(
                f"mana:{side}:{name}:type:{color}", "mana", side, name, f"{name} adds {color}",
                inputs=[(f"bf:{side}:{name}", const(1))],
                outputs=[(f"tapped:{side}:{name}", const(1)), (f"mana:{side}:{color}", const(1)),
                         (f"mana:{side}", const(1))],
                provenance={"card": name, "path": "typeLine (basic land type)"},
            ))

    def activated(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        ins, outs, picks = self.effect_arcs(side, name, index)
        sorcery = any(c.get("kind") == "payLoyalty" for c in rule.get("costs") or [] if isinstance(c, Mapping))
        if not ins and not picks and all(isinstance(c, Mapping) and c.get("kind") == "payMana"
                                         for c in rule.get("costs") or []):
            self.holdable.add((side, name, index))
        t = Transition(
            f"act:{side}:{name}:{index}", "activate", side, name, f"{side} activates {name} ({index})",
            inputs=[*inputs, *ins], outputs=[*outputs, *outs],
            reads=[*reads, ((sorcery_window if sorcery else instant_window)(side), const(1))],
            generic=generic, provenance={"card": name, "ability": index, "path": f"rules[{index}]"},
        )
        t.guards += [Guard(p, "<=", const(0), "prohibition") for p in self.prohibited.get(f"activate:{side}", [])]
        t.guards += self.life_costs(side, rule)
        condition = rule.get("activationCondition")
        if isinstance(condition, Mapping):
            self.activation_conditions.append((side, name, index, condition))
        self.self_pumps(t, side, name, rule)
        added = _mana_added(rule)
        if len(added) == 1 and added[0][0] is None and not any(p.startswith(f"mana:{side}") for p, _ in t.outputs):
            # an ability that adds mana among other effects (it targets: not a mana ability, CR 605.1a)
            t.outputs += [*[(f"mana:{side}:{c}", const(n)) for c, n in added[0][1].items()],
                          (f"mana:{side}", const(sum(added[0][1].values())))]
        untaps = any(isinstance(e, Mapping) and e.get("kind") == "untapPermanent" for e in rule.get("effects") or [])
        if not t.outputs and not untaps:
            self.net.unclassified["activated:noProduct"] += 1
        seen: set[tuple[Any, ...]] = set()
        for chosen, numbers in self.chosen_variants(t, side, [rule], paid_x=True):
            self._chosen = numbers  # the targets' damage reads the chosen number too
            for transition in (each for picked in self.expand_picks(chosen, picks)
                               for aimed in self.player_variants(picked, side, name)
                               for each in self.each_target_player(aimed, side, name, rule)):
                for paid in self.sacrifice_variants(transition, side, name, rule):
                    for discarded in self.discard_variants(paid, side, rule):
                        for countered in self.counter_variants(discarded, side, rule):
                            for variant in (self.untap_variants(countered, side, rule) if untaps else [countered]):
                                for anywhere in self.sacrificed_itself(variant, side, name, rule):
                                    for source in self.untapped_source(anywhere, side, name):
                                        for tapped in self.tap_chosen_variants(source, side, name, rule):
                                            key = _move_key(tapped)
                                            if key in seen:
                                                continue  # the same move by other choices (sacrifices in another order)
                                            seen.add(key)
                                            self.net.add(tapped)
                                            self._derive_target_base(tapped, transition)
            self._chosen = {}

    def derived_abilities(self) -> None:
        """A creature moved to a derived kind (`kind+keyword`: a keyword it gained) keeps its
        activated and mana abilities: each one whose source is the card's own kind gets a copy
        whose source is the derived kind, on the derived kind's places (`^<derived>`). Run once
        every activation is built. Not a kind that lost all its abilities (`_blank_kind`)."""
        derived: dict[tuple[str, str], list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            if info.get("parents") and info.get("card") and kind != info.get("card") and not info.get("blank"):
                derived[(q, str(info["card"]))].append(kind)
        if not derived:
            return
        for t in list(self.net.transitions.values()):
            if t.kind not in {"activate", "mana"} or t.side is None or t.card is None or \
                    t.provenance.get("target") == t.card:
                continue
            side, card = str(t.side), str(t.card)
            own = {f"{zone}:{side}:{card}"
                   for zone in (*BATTLEFIELD_ZONES, "done", "struck", "blockedKind", "boostEot", "toughEot")}
            kinds = derived.get((side, card), [])
            if not any(p in own for p, _ in (*t.inputs, *t.reads)) or \
                    any(p.split(":", 2)[2:] == [k] for p, _ in (*t.inputs, *t.reads, *t.outputs) for k in kinds):
                continue  # not from its own kind, or a move that already reaches a derived kind (its grant)
            for kind in kinds:
                to = {p: f"{p.rsplit(':', 1)[0]}:{kind}" for p in own}

                def moved(arcs: list[tuple[str, Expr]], to: dict[str, str] = to) -> list[tuple[str, Expr]]:
                    return [(to.get(p, p), w) for p, w in arcs]

                self.net.add(Transition(
                    f"{t.id}^{kind}", t.kind, t.side, t.card, f"{t.label} ({kind})",
                    inputs=moved(t.inputs), reads=moved(t.reads), guards=list(t.guards), outputs=moved(t.outputs),
                    resets=list(t.resets), generic=t.generic, max_fires=t.max_fires, urgent=t.urgent,
                    provenance={**t.provenance, "sourceKind": kind}))

    def _derive_target_base(self, variant: Transition, targeted: Transition) -> None:
        """A targeted move's variant made after its targets (its source in another zone, a cost
        paid another way) has as its untargeted move the same variant of the move the target was
        added to: that move with the target's arcs taken out (`held_targets`, `target_bases`)."""
        base = self.target_bases.get(targeted.id)
        if base is None or variant.id == targeted.id or variant.id in self.target_bases or \
                not variant.id.startswith(targeted.id):
            return
        self.target_bases[variant.id] = replace(
            variant, id=f"{base.id}{variant.id[len(targeted.id):]}",
            inputs=_arc_difference(variant.inputs, _arc_difference(targeted.inputs, base.inputs)),
            reads=_arc_difference(variant.reads, _arc_difference(targeted.reads, base.reads)),
            outputs=_arc_difference(variant.outputs, _arc_difference(targeted.outputs, base.outputs)),
            guards=_guard_difference(variant.guards, _guard_difference(targeted.guards, base.guards)),
            provenance={k: v for k, v in variant.provenance.items() if k not in {"target", "effect", "targetId"}})

    def aura_abilities(self) -> None:
        """An activated ability an Aura grants the creature it enchants (`aura_lent`): its moves,
        walked as a piece of the creature's controller, are made by each creature kind the Aura
        may enchant (`enchants:` read), the piece's places its; sacrificing "this creature" takes
        the creature. An Aura on a land (`land_attach_variants`) grants it to the enchanted land,
        `land+Aura` (tapping the piece taps it), which also has the land's own mana abilities. The
        piece itself makes none."""
        for (q, enchanted), land in sorted(self.enchanted_lands.items()):
            own = [t for t in self.net.transitions.values() if t.kind == "mana" and t.side == q and t.card == land
                   and not t.provenance.get("grantedTo")]
            to = {f"{zone}:{q}:{land}": f"{zone}:{q}:{enchanted}" for zone in ("bf", "tapped")}
            for t in own:
                self.net.add(replace(
                    t, id=f"{t.id}@{enchanted}", inputs=[(to.get(p, p), w) for p, w in t.inputs],
                    outputs=[(to.get(p, p), w) for p, w in t.outputs], reads=[(to.get(p, p), w) for p, w in t.reads],
                    guards=list(t.guards), resets=list(t.resets), transfers=list(t.transfers),
                    provenance={**t.provenance, "enchantedLand": enchanted}))
        for (side, aura), lent in sorted(self.aura_lent.items()):
            for q, piece in lent:
                moves = [t for t in self.net.transitions.values() if t.card == piece and t.side == q]
                for t in moves:
                    del self.net.transitions[t.id]
                kinds = [kind for (s, kind) in sorted(self.net.kinds) if s == q
                         and f"enchants:{side}:{aura}:{q}:{kind}" in self.net.places]
                lands = {enchanted for (s, enchanted) in self.enchanted_lands
                         if s == q and f"enchants:{side}:{aura}:{q}:{enchanted}" in self.net.places}
                kinds += sorted(lands)
                for t in moves:
                    for kind in kinds:
                        mine = {f"{zone}:{q}:{piece}": f"{zone}:{q}:{kind}"
                                for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")}

                        def moved(arcs: list[tuple[str, Expr]], to: dict[str, str] = mine) -> list[tuple[str, Expr]]:
                            return [(to.get(p, p), w) for p, w in arcs]

                        inputs = moved(t.inputs)
                        if kind not in lands and any(p in mine for p, _ in t.inputs) and \
                                f"creatures:{q}" not in {p for p, _ in inputs}:
                            inputs.append((f"creatures:{q}", const(1)))  # the creature itself is sacrificed
                        made = replace(
                            t, id=f"{t.id}@by:{kind}", inputs=inputs, outputs=moved(t.outputs),
                            reads=[*moved(t.reads), (f"enchants:{side}:{aura}:{q}:{kind}", const(1))],
                            guards=list(t.guards), resets=list(t.resets),
                            provenance={**t.provenance, "grantedTo": kind, "grantedBy": aura})
                        for variant in [made] if kind in lands else self._self_keywords(made, q, kind, piece):
                            self.net.add(variant)

    def _self_keywords(self, t: Transition, q: str, kind: str, piece: str) -> list[Transition]:
        """A granted ability's "this creature gains <keyword> until end of turn": the creature of
        `kind` the move reads as its source moves to its derived kind, in the zone it is in."""
        info = self.net.kinds.get((q, kind))
        rules = (self.definitions.get(q, {}).get(piece) or {}).get("rules") or []
        keywords = [str(e.get("keyword")) for rule in rules if isinstance(rule, Mapping)
                    for e in rule.get("effects") or [] if isinstance(e, Mapping) and e.get("kind") == "grantKeyword"
                    and (e.get("object") or {}).get("kind") == "self" and e.get("keyword")]
        out = [t]
        for keyword in keywords:
            if info is None or keyword in info["keywords"]:
                continue
            nxt = []
            for made in out:
                read = {p for p, _ in made.reads}
                for variant in self._grant_self(made, q, kind, info, keyword):
                    here = next((p for p, _ in variant.inputs[len(made.inputs):]), None)
                    if here in read:  # the source as the move found it
                        variant.reads = [(p, w) for p, w in variant.reads if p != here]
                        nxt.append(variant)
            out = nxt or out
        return out

    def granted_abilities(self) -> None:
        """An activated ability a spell grants a target creature until end of turn (CR 613.1f):
        the cast has a variant per creature kind the target may be (its caster's, and the other
        player's when the candidates allow it), which leaves a `granted` token on the kind; the
        ability, walked as a piece of the creature's controller (who activates it, CR 113.6), is
        activated by a creature of that kind (its {T} taps it) and uses the token up. The tokens go
        at the cleanup step."""
        held: dict[tuple[str, str], list[tuple[str, list[str]]]] = defaultdict(list)
        for holder, granted in self.lent.items():
            for card, pieces in granted.items():
                held[(self.lent_by.get((holder, card), holder), card)].append((holder, pieces))
        for (caster, card), holders in sorted(held.items()):
            for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == caster
                      and t.card == card]:
                variants = []
                for holder, pieces in holders:
                    theirs = "" if holder == caster else ":theirs"
                    for kind in [k for (q, k) in sorted(self.net.kinds) if q == holder and k not in UNKNOWN_KINDS]:
                        for piece in pieces:
                            self.net.place(f"granted:{holder}:{piece}:{kind}", "rule", holder)
                        variants += [Transition(
                            f"{t.id}@granted:{kind}{'' if zone == 'bf' else '@' + zone}{theirs}", t.kind, t.side,
                            t.card, f"{t.label} -> {kind}", inputs=list(t.inputs),
                            reads=[*t.reads, (f"{zone}:{holder}:{kind}", const(1))], guards=list(t.guards),
                            outputs=[*t.outputs, *((f"granted:{holder}:{piece}:{kind}", const(1)) for piece in pieces)],
                            resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                            provenance={**t.provenance, "granted": kind}) for zone in BATTLEFIELD_ZONES]
                if variants:
                    del self.net.transitions[t.id]
                    for variant in variants:
                        self.net.add(variant)
        for side, granted in self.lent.items():
            kinds = [kind for (q, kind) in sorted(self.net.kinds) if q == side and kind not in UNKNOWN_KINDS]
            for pieces in granted.values():
                for piece in pieces:
                    for t in [t for t in self.net.transitions.values() if t.card == piece and t.side == side]:
                        del self.net.transitions[t.id]
                        for kind in kinds:
                            mine = {f"{zone}:{side}:{piece}": f"{zone}:{side}:{kind}" for zone in BATTLEFIELD_ZONES}

                            def moved(arcs: list[tuple[str, Expr]], to: dict[str, str] = mine) -> list[tuple[str, Expr]]:
                                return [(to.get(p, p), w) for p, w in arcs]

                            self.net.place(f"granted:{side}:{piece}:{kind}", "rule", side)
                            self.net.add(Transition(
                                f"{t.id}@by:{kind}", t.kind, t.side, t.card, f"{t.label} by {kind}",
                                inputs=[*moved(t.inputs), (f"granted:{side}:{piece}:{kind}", const(1))],
                                reads=moved(t.reads), guards=list(t.guards), outputs=moved(t.outputs),
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "grantedTo": kind}))

    def granted_returns(self) -> None:
        """A spell that gives a target creature "when this creature dies, return it to the
        battlefield" until end of turn (`_granted_returns`): each cast has a variant per creature
        kind the target may be (non-token: a token does not return, CR 111.7), read where it is,
        which adds a token to the kind's flag `granted:{side}:diesReturn[Tapped]:{kind}` (one per
        creature of the kind that has the trigger; gone at cleanup with the other `granted:`
        places). Its deaths read the flag (`granted_return_deaths`)."""
        for side in ("me", "opponent"):
            for name, definition in sorted(self.definitions[side].items()):
                grants = _granted_returns(definition)
                for path, target_id, tapped in grants:
                    decision = _target_decision(definition, path, "object") or {}
                    where = (decision.get("candidates") or {}).get("where")
                    mandatory = _number(decision.get("minimum", 1)) >= 1
                    holders = _target_controllers(definition, path)
                    sides = {q for q, allowed in ((side, "own" in holders), (_other(side), "foe" in holders)) if allowed}
                    branch = _kicker_branch(definition, path)
                    flag = f"diesReturn{'Tapped' if tapped else ''}"
                    for t in [t for t in self.net.transitions.values()
                              if t.kind == "cast" and t.side == side and t.card == name]:
                        if branch is not None and (branch == "then") != bool(t.provenance.get("kicked")):
                            continue
                        mode = t.provenance.get("mode")
                        node = _node_at(definition.get("rules"), path) or {}
                        condition = node.get("condition") or {} if isinstance(node, Mapping) else {}
                        if mode is not None and condition.get("kind") == "selectionContains" and \
                                str(condition.get("value")) != str(mode):
                            continue
                        aimed = t.provenance.get("targetKind") if t.provenance.get("targetId") == target_id else None
                        if aimed is not None:
                            q, kind = aimed
                            if not (self.net.kinds.get((q, kind)) or {}).get("token"):
                                t.outputs.append((self.net.place(f"granted:{q}:{flag}:{kind}", "rule", q), const(1)))
                                self.dies_returns[(q, kind)].append((f"granted:{q}:{flag}:{kind}", tapped))
                            continue
                        variants = []
                        for (q, kind), info in sorted(self.net.kinds.items()):
                            definition_q = self.definitions.get(q, {}).get(str(info.get("card")))
                            if q not in sides or kind in UNKNOWN_KINDS or info.get("token") or \
                                    where and not self.kind_accepts(definition_q, info, where):
                                continue
                            place = self.net.place(f"granted:{q}:{flag}:{kind}", "rule", q)
                            if (place, tapped) not in self.dies_returns[(q, kind)]:
                                self.dies_returns[(q, kind)].append((place, tapped))
                            for zone in BATTLEFIELD_ZONES:
                                if f"{zone}:{q}:{kind}" not in self.net.places:
                                    continue
                                variants.append(replace(
                                    t, id=f"{t.id}@{flag}:{kind}{'' if zone == 'bf' else '@' + zone}"
                                                 f"{'' if q == side else ':theirs'}",
                                    label=f"{t.label} -> {kind} (returns when it dies)",
                                    inputs=list(t.inputs), reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))],
                                    guards=list(t.guards), outputs=[*t.outputs, (place, const(1))],
                                    provenance={**t.provenance, "target": kind, "grantsReturn": kind}))
                        if variants and mandatory:
                            del self.net.transitions[t.id]
                        for variant in variants:
                            self.net.add(variant)

    def granted_return_deaths(self) -> None:
        """A creature whose kind holds a dies-return flag (`granted_returns`) that dies: one variant
        of each move that kills it (one creature, to the graveyard) where it has the trigger: the
        flag spent, its death and its death triggers as they were (`zone_change_signals`), and the
        card back onto the battlefield, tapped or just arrived as the trigger says, a new object
        with its enter triggers (`picked_enters`) (CR 400.7, 603.6a). The move as it was is left
        only while a creature of the kind without the trigger is there; one that leaves for
        another zone takes the flag along once every creature of the kind has it. The trigger
        resolves with the move, as the net's triggers do."""
        from .graph import other

        if not self.dies_returns:
            return
        added: list[Transition] = []
        for t in list(self.net.transitions.values()):
            leaving = [(side, kind, zone) for side, kind, zone in self._leaving(t) if self.dies_returns.get((side, kind))]
            if not leaving:
                continue
            for side, kind, zone in leaving:
                zones = [z for z in (*BATTLEFIELD_ZONES, "struck", "done") if f"{z}:{side}:{kind}" in self.net.places]
                for place, tapped in self.dies_returns[(side, kind)]:
                    # all of the kind have the trigger (as many flags as creatures): this one has it
                    every = Lin(1.0, ((1.0, place, False), *((-1.0, f"{z}:{side}:{kind}", False) for z in zones)),
                                floor=0.0)
                    if zone != "gy" or len(self._leaving(t)) != 1:
                        t.inputs.append((place, Least(const(1), every)))
                        continue
                    info = self.net.kinds[(side, kind)]
                    card = str(info.get("card") or kind)
                    owner = other(side) if kind.startswith("stolen:") else side
                    definition = self.definitions.get(owner, {}).get(card)
                    if definition is None or (owner, card) not in self.net.kinds:
                        continue
                    # it goes to its owner's graveyard and leaves it: the count and the card's place
                    outputs = list(t.outputs)
                    for gone in (f"gy:{owner}", f"gy:{owner}:{card}"):
                        arc = next((a for a in outputs if a[0] == gone and a[1].constant() == 1), None)
                        if arc is not None:
                            outputs.remove(arc)
                    entered = self.enter_arcs(owner, card, definition)
                    if tapped:
                        entered = [(f"tapped:{owner}:{card}" if p in {f"new:{owner}:{card}", f"bf:{owner}:{card}"}
                                    else p, w) for p, w in entered]
                    added.append(replace(
                        t, id=f"{t.id}~returns{'' if len(self.dies_returns[(side, kind)]) == 1 else ':' + place}",
                        label=f"{t.label} ({kind} returns to the battlefield)",
                        inputs=[*t.inputs, (place, const(1))], reads=list(t.reads),
                        guards=[*t.guards, Guard(place, ">=", const(1))], outputs=[*outputs, *entered],
                        transfers=list(t.transfers), resets=list(t.resets),
                        provenance={**t.provenance, "picks": card, "returns": kind}))
                    # as it was: only while one of the kind has no trigger
                    t.guards.append(Guard(place, "<=", Lin(-1.0, tuple((1.0, f"{z}:{side}:{kind}", False) for z in zones),
                                                           floor=-BIG_GUARD)))
        for variant in added:
            self.net.add(variant)
        self.picked_enters(added)

    def named_searches(self) -> None:
        """"Choose a card name; search target opponent's graveyard, hand and library for up to N
        cards with that name and exile them; they shuffle and draw a card for each one exiled from
        their hand" (`_named_search`). Finding none is always a choice (CR 701.19b): the cast
        itself, exiling and drawing nothing. Then, per card name of that player's list, one move
        per zone searched that holds a copy the net knows (`hand:foe:name`, `lib:foe:name` that
        the reader fills from a hand or library shown to me, `gy:foe:name`): it exiles up to N
        copies, from that zone first, then from the zones after it in the order hand, library,
        graveyard. Each copy exiled from the hand is a draw request of theirs when the spell says
        so; each one exiled from the library is a card removed from it (`libOut`). The exiled
        copies are counted by name (`exile:foe:name`) and their library is shuffled (its known top
        and seen cards are forgotten, `known_library_order`). Approximation, flagged on the moves
        (`approximate`): copies in the part of their hand or library the net does not know are
        not searched (no card is assumed there)."""
        from .graph import other

        for t in [t for t in self.net.transitions.values() if t.kind == "cast"]:
            side = str(t.side)
            found = _named_search(self.definitions.get(side, {}).get(str(t.card)) or {})
            if found is None:
                continue
            most, searched, draws = found
            foe = other(side)
            # the walker's reading of the search: a fixed exile and draw, dropped
            t.outputs = [(p, w) for p, w in t.outputs
                         if p not in {f"exile:{foe}", f"libOut:{foe}", f"drawReq:{side}", f"drawReq:{foe}"}]
            t.inputs = [(p, w) for p, w in t.inputs
                        if p not in {f"gy:{foe}", f"hand:{foe}", f"lib:{foe}", f"libSeen:{foe}"}]
            t.provenance = {**t.provenance, "named": None, "shuffles": foe}
            for name in sorted(self.counts.get(foe, {})):
                exiled = self.net.place(f"exile:{foe}:{name}", "card", foe)
                zones = [(zone, f"{zone}:{foe}:{name}") for zone in ("hand", "lib", "gy")
                         if zone in searched and f"{zone}:{foe}:{name}" in self.net.places]
                for first in range(len(zones)):
                    arcs: list[tuple[str, Expr]] = []
                    out: list[tuple[str, Expr]] = []
                    before: list[str] = []  # the zones emptied first, greedily: N less theirs is left
                    for zone, place in zones[first:]:
                        rest = Lin(float(most), tuple((-1.0, p, False) for p in before), floor=0.0)
                        taken: Expr = Least(rest, tokens(place))
                        arcs += [(place, taken), (f"{zone}:{foe}", taken)]
                        out += [(f"exile:{foe}", taken), (exiled, taken)]
                        if zone == "hand" and draws:
                            out.append((f"drawReq:{foe}", taken))
                        if zone == "lib":
                            # a card out of the library, its own weight object: no mill from the top
                            # (`known_library_order` tells one by its weight), the library is shuffled
                            out.append((f"libOut:{foe}", Least(rest, tokens(place))))
                        before.append(place)
                    zone, place = zones[first]
                    suffix = "" if zone == "gy" else f"@{zone}"
                    self.net.add(mark_approximate(self.net, replace(
                        t, id=f"{t.id}#named:{name}{suffix}",
                        label=f"{t.label}, naming {name}{'' if zone == 'gy' else ' (' + zone + ')'}",
                        inputs=[*t.inputs, *arcs], guards=[*t.guards, Guard(place, ">=", const(1))],
                        outputs=[*t.outputs, *out], provenance={**t.provenance, "named": name}),
                        "NamedSearch", "copies in the unknown hand and library are not searched"))

    def fights(self) -> None:
        """A spell that has a creature of its caster's fight a creature of another player's
        (`fightPermanents` of two chosen targets, CR 701.12): one variant per pair of kinds, both
        there. Each deals damage equal to its power to the other (a pump on the first target in
        the same spell counts, on its kind's end-of-turn bonus); the damage is marked on both
        kinds with a `fought` token, and `fought_deaths` then kills a creature whose marked damage
        reaches its toughness. A fighter whose damage gains life (lifelink, or an Aura's lifegain
        on it) gains its controller that much; one enchanted by another player's such Aura gains
        the Aura's controller that much, in a variant on a creature that Aura enchants (and the
        plain variant on one it doesn't). A deathtouch fighter's damage is lethal (CR 702.2b): it marks
        the other's toughness besides its power. Run once every kind is registered."""
        fought: set[tuple[str, str]] = set()
        foreign = self._foreign_lifegain()
        for side in ("me", "opponent"):
            foe = "opponent" if side == "me" else "me"
            for name, definition in sorted(self.definitions[side].items()):
                fight = _fight(definition)
                if fight is None:
                    continue
                pump = fight["pump"]
                mine = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == side and k not in UNKNOWN_KINDS]
                theirs = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == foe and k not in UNKNOWN_KINDS]
                for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == side
                          and t.card == name]:
                    if not mine or not theirs:
                        break
                    del self.net.transitions[t.id]
                    outputs = list(t.outputs)
                    if pump[0] and (f"powerEot:{side}", const(pump[0])) in outputs:
                        outputs.remove((f"powerEot:{side}", const(pump[0])))  # on the fighter's kind instead
                    # counters the spell puts on the fighter's target go on the fighter (the same
                    # decision): that kind fights, with them; a variant without them (a fighter
                    # that does not meet their condition) is for the kinds that would not get them
                    bound = t.provenance.get("countersTarget") == fight["first"]
                    on = (t.provenance.get("countersSide"), t.provenance.get("counters")) \
                        if bound and t.provenance.get("counters") else None
                    unmet = set(t.provenance.get("uncountered") or ()) if bound else set()
                    placed = float(t.provenance.get("countersPlaced") or 0.0) if on is not None else 0.0
                    for (a, a_info), (b, b_info) in ((x, y) for x in mine for y in theirs):
                        if on is not None and on != (side, a) or f"{side}:{a}" in unmet:
                            continue
                        # with its pump and its counters (the counters are put before the fight)
                        hit_b = Lin(a_info["power"] + pump[0] + placed, power_of(side, a, a_info).terms)
                        hit_a = power_of(foe, b, b_info)
                        marked_b = _deathtouch_mark(hit_b, a_info, toughness_of(foe, b, b_info))
                        marked_a = _deathtouch_mark(hit_a, b_info, toughness_of(side, a, a_info))
                        gains = [*([(f"lifeGained:{side}", hit_b)] if _gains_life(a_info["keywords"]) else []),
                                 *([(f"lifeGained:{foe}", hit_a)] if _gains_life(b_info["keywords"]) else [])]
                        for (a_aura, a_guards), (b_aura, b_guards) in (
                                (x, y) for x in self._enchanted_options(foreign, side, a)
                                for y in self._enchanted_options(foreign, foe, b)):
                            more = [*([(f"lifeGained:{a_aura[0]}", hit_b)] if a_aura else []),
                                    *([(f"lifeGained:{b_aura[0]}", hit_a)] if b_aura else [])]
                            suffix = "".join(f"@{aura[1]}" for aura in (a_aura, b_aura) if aura)
                            self.net.add(Transition(
                                f"{t.id}@fight:{a}:{b}{suffix}", t.kind, t.side, t.card,
                                f"{t.label}: {a} fights {b}",
                                inputs=list(t.inputs), reads=list(t.reads),
                                guards=[*t.guards, _present(side, a), _present(foe, b), *a_guards, *b_guards],
                                outputs=[*outputs, (f"boostEot:{side}:{a}", carried_const(pump[0])),
                                         (f"toughEot:{side}:{a}", carried_const(pump[1])),
                                         (f"dmg:{side}:{a}", marked_a), (f"dmg:{foe}:{b}", marked_b), *gains, *more,
                                         (self.net.place(f"fought:{side}:{a}", "rule", side), const(1)),
                                         (self.net.place(f"fought:{foe}:{b}", "rule", foe), const(1))],
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "fight": [a, b]}))
                        fought |= {(side, a), (foe, b)}
        for q, kind in sorted(fought):
            # the fight's damage is marked: lethal, the creature dies from the place it is in
            info = self.net.kinds[(q, kind)]
            mark, marked, toughness = f"fought:{q}:{kind}", f"dmg:{q}:{kind}", toughness_left(q, kind, info)
            for zone in BATTLEFIELD_ZONES:
                self.net.add(Transition(
                    f"fought:{q}:{kind}:dies{'' if zone == 'bf' else '@' + zone}", "die", q, info.get("card"),
                    f"{kind} dies of the fight", urgent=True,
                    guards=[Guard(mark, ">=", const(1)), Guard(marked, ">=", toughness)],
                    inputs=[(f"{zone}:{q}:{kind}", const(1)), *_dies(q), (marked, tokens(marked)), (mark, tokens(mark))],
                    outputs=_to_graveyard(q, info)))
            self.net.add(Transition(
                f"fought:{q}:{kind}:lives", "sweep", q, info.get("card"), f"{kind} survives the fight", urgent=True,
                guards=[Guard(mark, ">=", const(1)), Guard(marked, "<=", Lin(toughness.const - 1, toughness.terms,
                                                                              floor=-1e9))],
                inputs=[(mark, tokens(mark))]))

    def _foreign_lifegain(self) -> dict[tuple[str, str], list[tuple[str, str, str]]]:
        """The Auras whose controller gains the damage the creature they enchant deals
        (`LIFE_ON_DAMAGE`), on another player's creature kinds: (Aura side, Aura, link place) per
        kind. On their own side's creature the keyword is the kind's own."""
        out: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        for key, attached in sorted(getattr(self, "attached", {}).items()):
            if LIFE_ON_DAMAGE not in attached["keywords"]:
                continue
            side, name = key.split(":", 1)
            prefix = f"enchants:{side}:{name}:"
            for place in sorted(self.net.places):
                if place.startswith(prefix):
                    q, _, kind = place[len(prefix):].partition(":")
                    if q != side and kind:
                        out[(q, kind)].append((side, name, place))
        return out

    @staticmethod
    def _enchanted_options(foreign: Mapping[tuple[str, str], list[tuple[str, str, str]]], q: str,
                           kind: str) -> list[tuple[tuple[str, str] | None, list[Guard]]]:
        """The creature of a kind a fight takes: one another player's lifegain Aura enchants (that
        player gains its damage), or, when one of the kind is not enchanted by any, a plain one."""
        auras = foreign.get((q, kind)) or []
        if not auras:
            return [(None, [])]
        here = tuple((1.0, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES)
        plain = [Guard(place, "<=", Lin(-1.0, here, floor=-1e9)) for _, _, place in auras]
        return [(None, plain), *(((side, name), [Guard(place, ">=", const(1))]) for side, name, place in auras)]

    def damage_leaves(self) -> None:
        """Damage marked on a creature leaves with it (CR 120.6: a permanent that leaves the
        battlefield is a new object): once no creature of a kind is left on the battlefield, the
        kind's marked damage is spent, whatever took the last one away (a return to hand, an
        exile, a change of kind). Run after the combat net."""
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place, owner in self.net.pairs.items():
            pairs[owner].append(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            others = tuple((-1.0, p, False) for p in (*(f"{zone}:{q}:{kind}" for zone in (*BATTLEFIELD_ZONES, "struck", "done")
                                                         if zone != "bf"), *pairs.get((q, kind), [])))
            minus = f"mctr:{q}:{kind}"
            if kind not in UNKNOWN_KINDS and minus in self.net.places:
                # its -1/-1 counters leave with the last creature of the kind (a new object, CR 400.7)
                self.net.add(Transition(
                    f"mctr:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the counters on {kind} leave with it",
                    urgent=True, guards=[Guard(minus, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                          floor=-1e9))],
                    inputs=[(minus, tokens(minus))]))
            if kind not in UNKNOWN_KINDS:
                # so does the damage on each creature of the kind, with the last one
                each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
                self.net.add(Transition(
                    f"dmgEach:{q}:{kind}:leaves", "clear", q, info.get("card"),
                    f"the damage on each {kind} leaves with them", urgent=True,
                    guards=[Guard(each, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others, floor=-1e9))],
                    inputs=[(each, tokens(each))]))
            marked = f"dmg:{q}:{kind}"
            if kind in UNKNOWN_KINDS or marked not in self.net.places:
                continue
            self.net.add(Transition(
                f"dmg:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the damage on {kind} leaves with it",
                urgent=True, guards=[Guard(marked, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                         floor=-1e9))],
                inputs=[(marked, tokens(marked))]))

    def aura_links(self) -> None:
        """Every Aura that may enchant a creature can be read on one (`enchants:side:Aura:q:kind`),
        whatever it does to it: an Aura the net gives no bonus or keyword (a creature that can't
        attack or block) still goes to the graveyard when its creature leaves (`auras_fall`)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                where = _enchant_filter(definition)
                if "Aura" not in str(definition.get("typeLine") or "") or where is None or \
                        "Creature" not in str(where):
                    continue
                for (q, kind), info in self.net.kinds.items():
                    if kind in UNKNOWN_KINDS or info.get("card") is None:
                        continue
                    creature = self.definitions.get(q, {}).get(str(info.get("card")))
                    if self.kind_accepts(creature, info, where):
                        self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)

    def auras_fall(self) -> None:
        """An Aura attached to a creature that leaves the battlefield goes to its owner's graveyard
        (CR 704.5m), as a state-based check. `enchants:side:Aura:q:kind` counts the Auras of that
        name on creatures of the kind (its casts, the reader). A move that turns a creature of the
        kind into one of another kind (a derived kind, a change of control) takes one of its Auras
        along. While more Auras of a name are on a kind than creatures of the kind are left, one
        goes to the graveyard. Which creature of a kind leaves is not told apart: an Aura falls only
        once no creature of the kind is left to wear it. A kind with protection from the Aura's
        colour sheds it at once (`falls:...:protection`), its bonus taken off. Run after the
        combat net."""
        from .cast_profile import card_colors

        links: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for place in [p for p in self.net.places if p.startswith("enchants:")]:
            _, side, aura, q, kind = place.split(":", 4)
            links[(q, kind)].append((side, aura))
        if not links:
            return
        held = (*BATTLEFIELD_ZONES, "struck", "done")
        for t in list(self.net.transitions.values()):
            # a blocked attacker sits in its pair place (`pairs`): a move between pairs moves it too
            taken = [(p.split(":", 2)[1], p.split(":", 2)[2]) for p, _ in t.inputs
                     if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.count(":") >= 2] + \
                [self.net.pairs[p] for p, _ in t.inputs if p in self.net.pairs]
            put = [(p.split(":", 2)[1], p.split(":", 2)[2]) for p, _ in t.outputs
                   if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.count(":") >= 2] + \
                [self.net.pairs[p] for p, _ in t.outputs if p in self.net.pairs]
            # one creature of a kind changes kind per move: a second of it taken (sacrificed, say)
            # takes no Aura along
            for source in dict.fromkeys(k for k in taken if k in links):
                card = (self.net.kinds.get(source) or {}).get("card")
                target = next((k for k in put if k not in taken and (self.net.kinds.get(k) or {}).get("card") == card),
                              None)  # the same card as another kind: not a creature entering alongside
                if target is None:
                    continue
                for side, aura in links[source]:
                    old = f"enchants:{side}:{aura}:{source[0]}:{source[1]}"
                    new = self.net.place(f"enchants:{side}:{aura}:{target[0]}:{target[1]}", "rule", side)
                    t.inputs.append((old, Least(const(1), tokens(old))))
                    t.outputs.append((new, Least(const(1), tokens(old))))
            # a move that turns every creature of a kind into another kind (a keyword granted to
            # each creature) takes all their Auras along
            moved: dict[tuple[str, str], tuple[str, str]] = {}
            for source_place, target_place in t.transfers:
                zone, _, rest = source_place.partition(":")
                to_zone, _, to_rest = target_place.partition(":")
                if zone not in BATTLEFIELD_ZONES or to_zone != zone or ":" not in rest or ":" not in to_rest:
                    continue
                q, kind = rest.split(":", 1)
                to_q, to_kind = to_rest.split(":", 1)
                if kind != to_kind and (q, kind) in links and q == to_q and \
                        (self.net.kinds.get((q, kind)) or {}).get("card") == \
                        (self.net.kinds.get((q, to_kind)) or {}).get("card"):
                    moved.setdefault((q, kind), (q, to_kind))
            for (q, kind), (_, to_kind) in moved.items():
                for side, aura in links[(q, kind)]:
                    new = self.net.place(f"enchants:{side}:{aura}:{q}:{to_kind}", "rule", side)
                    t.transfers.append((f"enchants:{side}:{aura}:{q}:{kind}", new))
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place, owner in self.net.pairs.items():
            pairs[owner].append(place)
        for place in sorted(p for p in self.net.places if p.startswith("enchants:")):
            _, side, aura, q, kind = place.split(":", 4)
            left = Lin(1.0, tuple((1.0, p, False) for p in (*(f"{zone}:{q}:{kind}" for zone in held),
                                                          *pairs.get((q, kind), []))), floor=-1e9)
            there = Least(const(1), tokens(f"bf:{side}:{aura}"))
            buried = [(f"gy:{side}", there),
                      *([(f"gy:{side}:{aura}", there)] if f"gy:{side}:{aura}" in self.net.places else [])]
            self.net.add(Transition(
                f"falls:{side}:{aura}:{q}:{kind}", "fall", side, aura, f"{aura} falls off {kind}", urgent=True,
                guards=[Guard(place, ">=", left)],
                inputs=[(place, const(1)), (f"bf:{side}:{aura}", there), (f"perms:{side}", there)],
                outputs=list(buried)))
            info = self.net.kinds.get((q, kind))
            if info is None or not protected_colors(info["keywords"]) & card_colors(self.definitions.get(side, {})
                                                                                    .get(aura) or {}):
                continue
            # the creature it enchants has protection from its colour: it can't be enchanted by it
            # (CR 702.16c), so it goes to the graveyard (CR 704.5m) and its bonus with it
            power, toughness = self._aura_bonus(side, aura, q, kind)
            self.net.add(Transition(
                f"falls:{side}:{aura}:{q}:{kind}:protection", "fall", side, aura,
                f"{aura} falls off {kind} (protection from its colour)", urgent=True,
                inputs=[(place, const(1)), (f"bf:{side}:{aura}", there), (f"perms:{side}", there)],
                outputs=[*buried, *([(f"boost:{q}:{kind}", carried_const(-power))] if power else []),
                         *([(f"tough:{q}:{kind}", carried_const(-toughness))] if toughness else [])]))

    def _aura_bonus(self, side: str, aura: str, q: str, kind: str) -> tuple[float, float]:
        """The power and toughness an Aura gives the creature of a kind it enchants: its own
        bonus, and what the creature gains per permanent attached to it."""
        attached = getattr(self, "attached", {}).get(f"{side}:{aura}")
        if not attached:
            return 0.0, 0.0
        definition = self.definitions.get(q, {}).get(str((self.net.kinds.get((q, kind)) or {}).get("card")), {})
        more_power, more_toughness = _per_attachment(definition)
        return attached["power"] + more_power, attached["toughness"] + more_toughness

    def _each_destroyed(self, side: str, name: str, path: str) -> tuple[tuple[str, ...], Any, str | None] | None:
        """A `destroyPermanent` of each permanent a filter accepts (`eachPermanent`): the sides it
        reaches (both, unless a player or controller is named), its filter, and the mode of a
        one-mode spell it belongs to (its `selectionContains` condition), else None."""
        from .graph import other

        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules")
        effect = _node_at(rules, path)
        target = (effect or {}).get("permanent") if isinstance(effect, Mapping) else None
        if not isinstance(target, Mapping) or target.get("kind") != "eachPermanent":
            return None
        player = ((target.get("player") or target.get("controller")) or {}).get("kind")
        sides = (side,) if player in {"controllerOf", "you"} else (other(side),) if player in {"opponentsOf", "opponent"} \
            else (side, other(side))
        head = re.match(r"(rules\[\d+\]\.effects\[\d+\])\.then\[\d+\]$", path)
        parent = _node_at(rules, head.group(1)) if head else None
        condition = (parent or {}).get("condition") or {} if isinstance(parent, Mapping) else {}
        mode = str(condition.get("value")) if condition.get("kind") == "selectionContains" else None
        return sides, target.get("where"), mode

    def destroy_each(self) -> None:
        """"Destroy each permanent a filter accepts" (CR 701.7): every creature of each kind the
        filter accepts (keywords as granted) and every copy of each other permanent card it accepts,
        on each side it reaches, goes to its owner's graveyard at once (a token ceases to exist),
        the counts falling with them; a destroyed Aura keeps its links (`auras_leave`). A one-mode spell (at most
        one mode chosen) with such a destroy in more than one mode: one move per mode."""
        for t in list(self.net.transitions.values()):
            pending = [p for p, _ in t.outputs if p in self.each_destroys]
            if not pending:
                continue
            modes: list[str | None] = [] if t.provenance.get("mode") else \
                [*sorted({str(self.each_destroys[p][2]) for p in pending if self.each_destroys[p][2] is not None})]
            del self.net.transitions[t.id]
            for mode in modes or [None]:
                chosen = [p for p in pending if mode is None or self.each_destroys[p][2] in {None, mode}]
                variant = replace(t, id=t.id if mode is None else f"{t.id}#{mode}",
                                  inputs=list(t.inputs), outputs=[arc for arc in t.outputs if arc[0] not in pending],
                                  transfers=list(t.transfers), resets=list(t.resets),
                                  provenance={**t.provenance, **({"mode": mode} if mode else {})})
                for place in chosen:
                    self._destroy_each_arcs(variant, *self.each_destroys[place][:2])
                self.net.add(variant)

    def _destroy_each_arcs(self, t: Transition, sides: tuple[str, ...], where: Any) -> None:
        for q in sides:
            gone: dict[str, list[str]] = defaultdict(list)  # count place -> the places that leave
            cards: set[str] = set()
            for (k_side, kind), info in sorted(self.net.kinds.items()):
                # a token a card makes with no kind of its own (`token:card:i`) is a creature token,
                # not its maker
                made = kind.startswith("token:")
                definition = MADE_TOKEN if made else self.definitions.get(q, {}).get(str(info.get("card") or kind))
                if k_side != q or kind in UNKNOWN_KINDS or definition is None or \
                        not self.kind_accepts(definition, info, where):
                    continue
                for zone in BATTLEFIELD_ZONES:
                    place = f"{zone}:{q}:{kind}"
                    if place not in self.net.places:
                        continue
                    gone["creatures"].append(place)
                    if made or info.get("token") or not info.get("cardCopy"):
                        t.resets.append(place)
                    else:
                        gone["gy"].append(place)
                        t.transfers.append((place, f"gy:{q}:{info['card']}"))
                t.resets.append(f"dmg:{q}:{kind}")
                if not made:
                    cards.add(str(info.get("card")))
            for card, definition in sorted(self.definitions.get(q, {}).items()):
                if card in cards or _is_type(definition, "Creature") or _is_type(definition, "Instant") or \
                        _is_type(definition, "Sorcery") or not self._matches(definition, where):
                    continue
                for zone in ("bf", "tapped"):
                    place = f"{zone}:{q}:{card}"
                    if place not in self.net.places:
                        continue
                    gone["gy"].append(place)
                    t.transfers.append((place, f"gy:{q}:{card}"))
                    for card_type, count in (("Land", "lands"), ("Artifact", "artifacts")):
                        if _is_type(definition, card_type):
                            gone[count].append(place)
                # a destroyed Aura's links stay: `auras_leave` sees it gone and undoes its bonus
                gone["noncreature"] += [p for p in (f"bf:{q}:{card}", f"tapped:{q}:{card}") if p in self.net.places]
            counts = {key: Lin(0.0, tuple((1.0, p, False) for p in places)) for key, places in gone.items()}
            every = Lin(0.0, (*counts.get("creatures", Lin(0.0)).terms, *counts.get("noncreature", Lin(0.0)).terms))
            t.inputs += [(f"perms:{q}", every)] + [(f"{key}:{q}", w) for key, w in counts.items()
                                                   if key in {"creatures", "lands", "artifacts"}]
            if "gy" in counts:
                t.outputs.append((f"gy:{q}", counts["gy"]))

    def auras_leave(self) -> None:
        """An Aura that leaves the battlefield takes its bonus with it (CR 613): while an Aura of a
        name has more links (`enchants:side:Aura:q:kind`) than copies on the battlefield, one link
        goes, as a state-based check. A creature the Aura moved to a derived kind (its keywords,
        its body with the bonus) goes back to the kind it came from, in the zone it is in; a
        bonus the Aura put on the kind's `boost` and `tough` is taken off. Run after
        `auras_fall`."""
        links: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place in sorted(p for p in self.net.places if p.startswith("enchants:")):
            _, side, aura, _, _ = place.split(":", 4)
            links[(side, aura)].append(place)
        for (side, aura), places in sorted(links.items()):
            attached = getattr(self, "attached", {}).get(f"{side}:{aura}")
            if not attached:
                continue
            # more links than copies of the Aura on the battlefield: one of them has left
            gone = Guard(f"bf:{side}:{aura}", "<=", Lin(-1.0, tuple((1.0, p, False) for p in places), floor=-1e9))
            for place in places:
                q, holder = place.split(":", 4)[3:]
                info = self.net.kinds.get((q, holder))
                if info is None:
                    continue
                parents: tuple[str, ...] = tuple(info.get("parents") or ())
                parent = self.net.kinds.get((q, parents[0])) if parents else None
                gained = set(info["keywords"]) - set(parent["keywords"]) if parent is not None else set()
                label = f"{aura} has left {holder}"
                if parent is not None and gained and gained <= set(attached["keywords"]):
                    for zone in BATTLEFIELD_ZONES:
                        self.net.add(Transition(
                            f"unattach:{side}:{aura}:{q}:{holder}{'' if zone == 'bf' else '@' + zone}", "fall", side,
                            aura, label, urgent=True, guards=[gone],
                            inputs=[(place, const(1)), (f"{zone}:{q}:{holder}", const(1))],
                            outputs=[(f"{zone}:{q}:{parents[0]}", const(1))]))
                    continue
                power, toughness = self._aura_bonus(side, aura, q, holder)
                self.net.add(Transition(
                    f"unattach:{side}:{aura}:{q}:{holder}", "fall", side, aura, label, urgent=True, guards=[gone],
                    inputs=[(place, const(1))],
                    outputs=[(f"boost:{q}:{holder}", carried_const(-power)),
                             (f"tough:{q}:{holder}", carried_const(-toughness))]))

    def blank_moves(self) -> None:
        """Moves on a creature that lost its abilities by an attack trigger (`_blank_kind`) the
        game never offers: it is blank only in the attacking player's turn, past the declaration
        of attackers. Not attacking, when its controller defends (`mayAttack`); and a move made
        only as a sorcery (`window:sorcery:<side>`) by the other player (CR 307.1) does not take
        or read it. Run once the targets and fights are expanded."""
        timed = {(q, kind): info for (q, kind), info in self.net.kinds.items() if info.get("blank")}
        if not timed:
            return
        for t in list(self.net.transitions.values()):
            sorcery = f"window:sorcery:{t.side}"
            slow = any(p == sorcery for p, _ in t.reads) or any(g.place == sorcery and g.op == ">=" for g in t.guards)
            for place, _ in (*t.inputs, *t.reads, *t.outputs):
                parts = place.split(":", 2)
                info = timed.get((parts[1], parts[2])) if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES else None
                if info is None:
                    continue
                if parts[0] == "atk" and not info.get("mayAttack", True) or \
                        slow and info.get("turnOf") not in (None, t.side):
                    del self.net.transitions[t.id]
                    break

    def _same_object_moved(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """Whether a creature leaving kind `a` for kind `b` is the same object changing kind: a
        keyword or an Aura, an Equipment or a static moving it along its lineage (either way), or
        a change of control moving it to or from a stolen kind. A new object (a card entering as
        another kind) is none of these."""
        first, second = self.net.kinds.get(a), self.net.kinds.get(b)
        if a == b or first is None or second is None or first.get("card") is None or \
                first.get("card") != second.get("card") or a[1] in UNKNOWN_KINDS or b[1] in UNKNOWN_KINDS:
            return False
        if a[0] == b[0]:
            return a[1] in lineage(b[1], second) or b[1] in lineage(a[1], first)
        return a[1].startswith("stolen:") != b[1].startswith("stolen:")

    def marks_follow(self) -> None:
        """A creature that changes kind stays the same object (CR 613: a grant, an Aura, an
        Equipment or a change of control does not make a new one): what is marked on it per kind
        goes with it. Its damage (`dmg`, and `wilt`, the part dealt as -1/-1 counters this combat)
        and its counters (`ctr`, `mctr`) leave its old kind for its new one. A move of one
        creature (arcs) takes the damage one creature of the old kind can hold alive, at most its
        toughness less 1 (CR 704.5g): all of it with one creature of the kind, never more than
        the moved one can carry with more; its share of the damage on each creature of the kind
        (`dmgEach`) goes with it as its own `dmg`, within the same bound, and stays on the old
        kind for the others. A move of every creature of a kind (transfers) takes all of it,
        `dmgEach` too. Its tapped or attacking state is its zone, which every kind move keeps; its
        lasting bonuses are read from the kinds it came from (`lineage`). Run once every move is
        made."""
        zones = (*BATTLEFIELD_ZONES, "struck", "done")

        def kind_of(place: str) -> tuple[str, str] | None:
            parts = place.split(":", 2)
            return (parts[1], parts[2]) if len(parts) == 3 and parts[0] in zones else None

        for t in list(self.net.transitions.values()):
            if t.kind == "die":
                continue
            touched = {p for p, _ in (*t.inputs, *t.outputs)} | set(t.resets) | \
                {p for pair in t.transfers for p in pair}
            taken = list(dict.fromkeys(k for p, _ in t.inputs if (k := kind_of(p)) is not None))
            put = list(dict.fromkeys(k for p, _ in t.outputs if (k := kind_of(p)) is not None))
            paired: set[tuple[str, str]] = set()
            for a in taken:
                b = next((k for k in put if k not in taken and k not in paired and self._same_object_moved(a, k)), None)
                if b is None:
                    continue
                paired.add(b)
                (q, kind), (to_q, to_kind) = a, b
                marked, carried_to = f"dmg:{q}:{kind}", f"dmg:{to_q}:{to_kind}"
                if marked in touched or carried_to in touched:
                    continue
                toughness = toughness_of(q, kind, self.net.kinds[a])
                alive = Lin(toughness.const - 1.0, toughness.terms, floor=0.0)
                for place, to_place in ((marked, carried_to), (f"wilt:{q}:{kind}", f"wilt:{to_q}:{to_kind}")):
                    if place not in self.net.places:
                        continue
                    weight = Least(tokens(place), alive)
                    self.net.place(to_place, self.net.places[place].kind, to_q)
                    t.inputs.append((place, weight))
                    t.outputs.append((to_place, weight))
                each = f"dmgEach:{q}:{kind}"
                if each in self.net.places and each not in touched:
                    # its share of the damage on each creature of the kind goes with it as damage
                    # on it alone; the others of the kind keep theirs (`dmgEach` stays). Bounded
                    # with what `dmg` carries: at most its toughness less 1 in all
                    share = Least(tokens(each), Lin(alive.const, (*alive.terms, (-1.0, marked, False)), floor=0.0))
                    self.net.place(carried_to, self.net.places[marked].kind if marked in self.net.places else "rule",
                                   to_q)
                    t.outputs.append((carried_to, share))
                for counter in ("ctr", "mctr"):
                    place, to_place = f"{counter}:{q}:{kind}", f"{counter}:{to_q}:{to_kind}"
                    if place in self.net.places and place not in touched and to_place not in touched:
                        self.net.place(to_place, "rule", to_q)
                        t.inputs.append((place, tokens(place)))
                        t.outputs.append((to_place, tokens(place)))
            moved: dict[tuple[str, str], tuple[str, str]] = {}
            for source, target in t.transfers:
                left, entered = kind_of(source), kind_of(target)
                if left is not None and entered is not None and self._same_object_moved(left, entered):
                    moved.setdefault(left, entered)
            sources = {p for p, _ in t.transfers}
            for (q, kind), (to_q, to_kind) in moved.items():
                for mark in ("dmg", "dmgEach", "wilt", "ctr", "mctr"):
                    place, to_place = f"{mark}:{q}:{kind}", f"{mark}:{to_q}:{to_kind}"
                    if place in self.net.places and place not in sources and place not in t.resets:
                        self.net.place(to_place, self.net.places[place].kind, to_q)
                        t.transfers.append((place, to_place))

    def untargetable_targets(self) -> None:
        """Hexproof and shroud (CR 702.11b, 702.18a): a move that targets another player's creature
        (a removal or a fight's target, the target its counters go on, or an Aura cast's: the
        creature it enchants) of a kind with either keyword (printed or granted to the kind) is
        not made; one on a
        creature a static grants it to ("other creatures you control have hexproof") waits until
        the static's source leaves (`untargetable:` empty). Run once the targets and fights are
        expanded."""
        from .graph import other

        for t in list(self.net.transitions.values()):
            side = str(t.side)
            aimed: list[tuple[str, str]] = []
            target, fight = t.provenance.get("target"), t.provenance.get("fight")
            # the places that hold the target: read or taken, or (an Aura cast on a creature in
            # any zone, `_present`) guarded present
            holding = [p for p, _ in (*t.inputs, *t.reads)]
            if target is None and t.kind == "cast" and not t.provenance.get("returns"):
                # an Aura spell targets the creature it will enchant (CR 303.4a, 115.1b)
                target = t.provenance.get("enchants")
                holding += [g.place for g in t.guards if g.op == ">="]
            if isinstance(fight, list) and len(fight) == 2:
                aimed.append((other(side), str(fight[1])))
            elif isinstance(target, str):
                aimed += [(parts[1], target) for parts in (p.split(":", 2) for p in holding)
                          if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES and parts[2] == target
                          and parts[1] != side][:1]
            held = t.provenance.get("countersSide")
            if t.provenance.get("countersTarget") is not None and held not in (None, side):
                aimed.append((str(held), str(t.provenance.get("counters"))))  # counters on a target of theirs
            for q, kind in aimed:
                info = self.net.kinds.get((q, kind))
                if info is None:
                    continue
                definition = self.definitions.get(q, {}).get(str(info.get("card"))) or \
                    self.definitions.get(other(q), {}).get(str(info.get("card")))
                printed = {str(a.get("kind")) for a in _keyword_abilities(definition or {})}
                if UNTARGETABLE & ({*info["keywords"]} | printed):
                    del self.net.transitions[t.id]
                    break
                for owner, place, where, left_out in self.untargetable:
                    if owner == q and info.get("card") != left_out and \
                            (not where or self.kind_accepts(definition, info, where)):
                        t.guards.append(Guard(place, "<=", const(0), "prohibition"))

    def sweeps(self) -> None:
        """Damage to each creature a filter accepts (CR 120.3): the pending amount of a move
        (`swept:side:card:n`) goes to each creature kind of that side that the filter accepts
        (its keywords, as granted, read for `hasKeyword`), as `swept:side:kind`. Then, at once:
        - the amount reaches the toughness each creature of the kind has left
          (`toughness_left`): each creature of the kind dies, one firing per creature, from the
          place it is in;
        - else, the creature that carries the kind's damage (`dmg`, on one creature) dies if the
          amount makes that lethal, and the amount is marked on each creature of the kind
          (`dmgEach`): two creatures of a kind each take it;
        - no creature of the kind is left: the amount is spent.
        The fates are added once combat exists (`sweep_fates`)."""
        from .graph import other

        spread: set[tuple[str, str]] = set()
        for t in list(self.net.transitions.values()):
            pending = [(p, w) for p, w in t.outputs if p in self.sweep_filters]
            if not pending:
                continue
            kept = [arc for arc in t.outputs if arc[0] not in self.sweep_filters]
            for place, weight in pending:
                q, where = place.split(":")[1], self.sweep_filters[place]
                for (side, kind), info in sorted(self.net.kinds.items()):
                    card = str(info.get("card") or kind)
                    definition = self.definitions[q].get(card) or self.definitions[other(q)].get(card)
                    if side != q or kind in UNKNOWN_KINDS or definition is None or \
                            not _kind_matches(definition, info["keywords"], where, self._matches):
                        continue
                    kept.append((self.net.place(f"swept:{q}:{kind}", "rule", q), weight))
                    spread.add((q, kind))
            t.outputs = kept
        self.swept_kinds = sorted(spread)

    def sweep_fates(self) -> None:
        """The fates of the damage a sweep marks on each kind (`sweeps`), as `swept:side:kind`
        holds it. A creature of the kind takes it wherever it is on the battlefield: a battlefield
        zone, an unblocked attacker between or after its strikes (`struck`, `done`), or a blocked
        attacker in its pair place (`pair:`, CR 506.4: it is still on the battlefield). Dying from
        its pair, it leaves the kind's blocked attackers (`blockedKind`), as its death of combat
        damage does (`add_combat`). Run once combat exists."""
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for pair, owner in sorted(self.net.pairs.items()):
            pairs[owner].append(pair)
        for q, kind in self.swept_kinds:
            info = self.net.kinds[(q, kind)]
            swept, marked = f"swept:{q}:{kind}", f"dmg:{q}:{kind}"
            each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
            toughness = toughness_left(q, kind, info)
            under = Lin(toughness.const - 1, toughness.terms, floor=-1e9)  # the amount, not lethal alone
            rest = Lin(toughness.const, (*toughness.terms, (-1.0, swept, False)), floor=-1e9)
            blocked = f"blockedKind:{q}:{kind}"
            wheres: list[tuple[str, str, list[tuple[str, Expr]]]] = [
                (f"{zone}:{q}:{kind}", "" if zone == "bf" else f"@{zone}", []) for zone in BATTLEFIELD_ZONES]
            wheres += [(f"{zone}:{q}:{kind}", f"@{zone}", []) for zone in ("struck", "done")
                       if f"{zone}:{q}:{kind}" in self.net.places]
            wheres += [(pair, f"@blocked:{pair.split(':', 3)[3]}", [(blocked, Least(const(1), tokens(blocked)))])
                       for pair in pairs.get((q, kind), [])]
            for place, suffix, leaves in wheres:
                # the amount stays for the others once the creature with the kind's damage died
                for fate, guards in (
                        ("dies", [Guard(swept, ">=", toughness), Guard(swept, ">=", const(1e-9))]),
                        ("finished", [Guard(swept, "<=", under), Guard(swept, ">=", const(1e-9)),
                                      Guard(marked, ">=", rest)])):
                    self.net.add(Transition(
                        f"swept:{q}:{kind}:{fate}{suffix}", "die", q, info.get("card"),
                        f"{kind} dies of the damage to each creature", urgent=True, guards=guards,
                        inputs=[(place, const(1)), *_dies(q), (marked, tokens(marked)), *leaves],
                        outputs=_to_graveyard(q, info)))
            gone = Lin(0.0, tuple((-1.0, place, False) for place, suffix, _ in wheres if suffix), floor=-1e9)
            self.net.add(Transition(
                f"swept:{q}:{kind}:marked", "sweep", q, info.get("card"), f"{kind} survives the damage", urgent=True,
                guards=[Guard(swept, "<=", under), Guard(swept, ">=", const(1e-9)),
                        Guard(marked, "<=", Lin(rest.const - 1, rest.terms, floor=-1e9)),
                        Guard(f"bf:{q}:{kind}", ">=", Lin(1.0, gone.terms, floor=-1e9))],
                inputs=[(swept, tokens(swept))], outputs=[(each, tokens(swept))]))
            self.net.add(Transition(
                f"swept:{q}:{kind}:spent", "sweep", q, info.get("card"), f"no {kind} left to take the damage",
                urgent=True, guards=[Guard(swept, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", gone)],
                inputs=[(swept, tokens(swept))]))

    def owed_pick_moves(self) -> None:
        """A card the other player picks among their own as a move of mine resolves ("each player
        returns a creature card from their graveyard to the battlefield", `owed_picks`): one move
        of theirs per card of their list it may take, an owed choice (`owes`: the search branches
        on each at their AND node), its card entering with its enter triggers (`picked_enters`);
        none when they have no such card (urgent). No step ends before they pick (CR 608.2)."""
        for owed, (edge, source, target, card) in sorted(self.owed_picks.items()):
            owner = owed.split(":")[1]
            base = Transition(f"pick:{owner}:{card}:{owed.rsplit(':', 1)[1]}", "trigger", owner, card,
                              f"{owner} picks for {card}", inputs=[(owed, const(1))],
                              provenance={"card": card, "owes": owed})
            picked = [t for t in self._expand_picked(base, [(edge, source, target)]) if t is not base]
            for t in picked:
                self.net.add(t)
            named = sorted({p for t in picked for p, _ in t.inputs if p.startswith(f"gy:{owner}:")})
            none = [Guard(named[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in named[1:]), floor=-BIG_GUARD))] \
                if named else []
            self.net.add(Transition(
                f"{base.id}:none", "clear", owner, card, f"{owner} has no card to pick for {card}", urgent=True,
                inputs=[(owed, tokens(owed))], guards=[Guard(owed, ">=", const(1)), *none]))
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(owed, "<=", const(0), ORDER))

    def picked_enters(self, only: Iterable[Transition] | None = None) -> None:
        """A card a pick puts onto the battlefield (returned from a graveyard, put from a hand or
        a library) has its enter triggers there, as when it is cast (`self.etb`): its arcs, and a
        variant per target they choose. Run once every card's triggers are read (`only`: on
        these moves alone)."""
        for t in list(self.net.transitions.values() if only is None else only):
            self._picked_enter(t)

    def _picked_enter(self, t: Transition) -> None:
        """The enter triggers of the cards the move `t` picks onto the battlefield (`picked_enters`):
        `t` is replaced by its variants."""
        name = t.provenance.get("picks")
        if not name or t.provenance.get("entered"):
            return
        # the cards it puts there: one, or each of the X it picks (`name+name`)
        entering: list[tuple[str, list[Any], bool]] = []
        conditioned: list[str] = []
        quiet: list[str] = []
        for card in self._picked_cards(str(t.side), str(name)):
            owner = next((p.split(":")[1] for p, _ in t.outputs
                          if p.split(":")[0] in IDLE_ZONES and p.split(":", 2)[2:] == [card]), None)
            entries = self.etb.get(f"{owner}:{card}") if owner else None
            stolen = next((p.split(":")[1] for p, _ in t.outputs
                           if p.split(":")[0] in IDLE_ZONES and p.split(":", 2)[2:] == [f"stolen:{card}"]), None)
            controller = owner or stolen
            stops, always = self._quiet_places(controller, card if owner else f"stolen:{card}", controller) \
                if controller else ([], False)
            if always:
                continue  # its own static stops its enter triggers (`_quiet_places`)
            quiet += [q for q in stops if q not in quiet]
            if stolen and not entries:
                # another player's card entering under my control: its enter triggers are mine,
                # so what they do to "you" and "an opponent" is seen from my side (CR 603.3a)
                entries = [_mirrored_arcs(entry) for entry in self.etb.get(f"{_other(stolen)}:{card}") or []]
            if entries:
                entering.append((card, entries, stolen is not None))
            for k, ((ins, outs, more), (place, least)) in enumerate(
                    (self.etb_if.get(f"{owner}:{card}") or []) if owner else []):
                # an enter trigger with a condition ("if ..., "): it waits on the stack and
                # does its effect if the condition holds as it resolves, else nothing (CR 603.4)
                conditioned.append(self._pending_enter(str(t.side), card, f"if{k}", ins, outs, more,
                                                       condition=(place, least)))
        if not entering and not conditioned:
            return
        del self.net.transitions[t.id]
        t.provenance = {**t.provenance, "entered": name}
        if quiet:
            # while a suppression is there, the cards enter triggering nothing (`_quiet_places`)
            off, on = self._quiet_guards(quiet)
            self.net.add(replace(t, id=f"{t.id}~quiet", inputs=list(t.inputs), reads=list(t.reads),
                                 outputs=list(t.outputs), guards=[*t.guards, on], resets=list(t.resets),
                                 transfers=list(t.transfers), provenance=dict(t.provenance)))
            t.guards = [*t.guards, off]
        t.outputs += [(place, const(1)) for place in conditioned]
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        for card, entries, theirs in entering:
            for k, (ins, outs, more) in enumerate(entries):
                if more and not theirs:
                    # a trigger with a target: it waits on the stack as its own move (`trig:`),
                    # its targets read on its card's rules once the move has resolved, so it
                    # may take a card entering with it (CR 603.3d), and the move itself has no
                    # target of the trigger's; nor are several cards' targets multiplied in it
                    t.outputs.append((self._pending_enter(str(t.side), card, k, ins, outs, more), const(1)))
                    continue
                t.inputs += list(ins)
                t.outputs += list(outs)
                picks += [(pick, card) for pick in more]  # type: ignore[misc]
        variants = [t]
        for card in dict.fromkeys(card for _, card in picks):  # type: ignore[misc]
            # a target its trigger chooses is read on that card's own rules, not the spell's
            reader = card if card in self.definitions.get(str(t.side), {}) else t.card
            mine = [pick for pick, c in picks if c == card]  # type: ignore[misc]
            variants = [replace(variant, card=t.card) for v in variants
                        for variant in self.expand_picks(replace(v, card=reader), mine)]
        for variant in variants:
            self.net.add(variant)

    def _picked_cards(self, side: str, label: str) -> list[str]:
        """The cards a pick names, one per copy: `a`, or the X a move picks (`a+2xb`, `x_variants`)."""
        from .graph import other

        cards: list[str] = []
        for part in label.split("+"):
            many = re.match(r"(\d+)x(.+)$", part)
            known = self.definitions.get(side, {}) | self.definitions.get(other(side), {})
            if many and part not in known and many.group(2) in known:
                cards += [many.group(2)] * int(many.group(1))
            else:
                cards.append(part)
        return cards

    def _pending_enter(self, side: str, card: str, k: int | str, inputs: list[tuple[str, Expr]],
                       outputs: list[tuple[str, Expr]], picks: list[tuple[Mapping[str, Any], str, str]],
                       condition: tuple[str, float] | None = None) -> str:
        """An enter trigger of `card` put on the stack by a move (`picked_enters`): its place
        `trig:side:card:enter<k>` and, once, its resolution with a variant per target. With a
        `condition` (a place and its least count), it resolves so only where the condition holds,
        and otherwise does nothing (`:unmet`)."""
        place = f"trig:{side}:{card}:enter{k}"
        if place not in self.net.places:
            self.net.place(place, "event", side, "enters")
            base = Transition(
                f"trigger:{side}:{card}:enter{k}", "trigger", side, card, f"{card} trigger (enters)",
                inputs=[(place, const(1)), *inputs], outputs=list(outputs),
                guards=[Guard(condition[0], ">=", const(condition[1]))] if condition else [],
                provenance={"card": card, "path": "enters"})
            for variant in self.expand_picks(base, picks):
                self.net.add(variant)
            if condition:
                self.net.add(Transition(
                    f"trigger:{side}:{card}:enter{k}:unmet", "trigger", side, card, f"{card} trigger (enters, no effect)",
                    inputs=[(place, const(1))], guards=[Guard(condition[0], "<=", const(condition[1] - 1))],
                    provenance={"card": card, "path": "enters", "declined": True}))
        return place

    def prowess(self) -> None:
        """Prowess (CR 702.108): each noncreature spell its controller casts gives each creature
        with it +1/+1 until end of turn, on its kind's `boostEot` and `toughEot` while one is on the
        battlefield. Run once every kind is registered (the derived ones included)."""
        kinds: dict[str, list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("base") or kind)) or \
                self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if definition is not None and any(a.get("kind") == "prowess" for a in _keyword_abilities(definition)):
                kinds[q].append(kind)
        for t in self.net.transitions.values():
            side = str(t.side)
            definition = self.definitions.get(side, {}).get(str(t.card)) if t.kind == "cast" else None
            if definition is None or _is_type(definition, "Creature"):
                continue
            for kind in kinds.get(side, []):
                there = Lin(0.0, tuple((1.0, f"{zone}:{side}:{kind}", False) for zone in BATTLEFIELD_ZONES))
                t.outputs += [(f"boostEot:{side}:{kind}", Least(const(1.0), there)),
                              (f"toughEot:{side}:{kind}", Least(const(1.0), there))]

    def attach_to_entered(self, t: Transition, place: str, side: str, name: str, index: int, where: Any,
                          optional: bool) -> None:
        """An Equipment's "whenever a creature you control enters, (you may) attach this to it": a
        trigger per creature kind that may enter, which asks to attach the Equipment to that kind
        only (`equipReq:side:E>kind`), or does nothing when declined. The trigger shared by every
        kind asks for any creature (`equipReq`), a choice the Engine does not offer."""
        self.per_kind.add(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if q != side or kind in UNKNOWN_KINDS or info.get("parents") or kind.startswith("stolen:") or \
                    definition is None or (where and not self._matches(definition, where)):
                continue
            here = self.net.place(f"{place}@{kind}", "event", side, f"{kind} enters")
            request = self.net.place(f"equipReq:{side}:{name}>{kind}", "rule", side, conserved=False)
            self.net.add(Transition(
                f"{t.id}@{kind}", t.kind, side, name, f"{t.label}: attach to {kind}",
                inputs=[(here, const(1)), *t.inputs[1:]], reads=list(t.reads), guards=list(t.guards),
                outputs=[*(arc for arc in t.outputs if not arc[0].startswith("equipReq:")), (request, const(1))],
                provenance={**t.provenance, "attachTo": kind}))
            if optional:
                self.net.add(Transition(f"{t.id}@{kind}:declined", t.kind, side, name, f"{t.label} declined",
                                        inputs=[(here, const(1))], provenance={**t.provenance, "declined": True}))

    def _not_moved_this_turn(self, side: str, name: str) -> list[Guard]:
        """My Equipment moves to a creature once a turn (`equipped:side:E`, cleared at cleanup): a
        second move this turn only puts its bonus on another of my creatures, which the first move
        could have done, unless my cards reward the move itself (`_attach_payoff`). A pruning of
        my own moves only: every proof found still holds."""
        if side != "me" or (side, name) not in self.net.equipment or self._attach_payoff(side):
            return []
        return [Guard(self.net.place(f"equipped:{side}:{name}", "rule", side, conserved=False), "<=", const(0))]

    def _attach_payoff(self, side: str) -> bool:
        """Do the side's cards reward attaching or targeting (a trigger on becoming the target of a
        spell or ability, own or granted; an event of attaching or equipping)?"""
        cache: dict[str, bool] = self.__dict__.setdefault("_payoff", {})
        if side not in cache:
            def rewards(node: Any) -> bool:
                if isinstance(node, Mapping):
                    kind = str(node.get("kind") or "")
                    if kind == "becameTarget" or re.search(r"(?i)(attached|equipped)$", kind) \
                            or isinstance(node.get("event"), str) and re.search(r"(?i)attach|equip", node["event"]):
                        return True
                    return any(rewards(v) for v in node.values())
                return isinstance(node, list) and any(rewards(v) for v in node)
            cache[side] = any(rewards(definition.get("rules")) for definition in self.definitions.get(side, {}).values())
        return cache[side]

    def graveyard_entry(self, place: str, side: str, name: str, index: int, where: Any, sides: list[str],
                        optional: bool) -> None:
        """"Whenever a creature <filter> enters, (you may) return this from your graveyard to the
        battlefield attached to it": the trigger is split per creature kind of the watched sides
        that the filter accepts (`trig:...@kind`, `per_kind`); a kind it refuses fills nothing
        (`filtered`). `graveyard_enter_returns` builds the resolutions."""
        self.per_kind.add(place)
        self.filtered.add(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if q not in sides or kind in UNKNOWN_KINDS or info.get("parents") or kind.startswith("stolen:") or \
                    definition is None or (where and not self.kind_accepts(definition, info, where)):
                continue
            self.net.place(f"{place}@{kind}", "event", side, f"{kind} enters")
        self.graveyard_entries.append((side, name, index, place, where, optional))

    def graveyard_enter_returns(self) -> None:
        """Resolve each `graveyard_entry` trigger: the card leaves its owner's graveyard (still
        there: a delve or another return may have taken it) and enters attached to the creature
        that entered, in whichever kind that creature now is (the same card, a kind derived from
        it by another Aura), ready or just arrived. An Aura that grants haste readies a creature
        that just arrived. Declined ("you may"), or with the card gone, it does nothing."""
        for side, name, index, place, _where, optional in self.graveyard_entries:
            definition = self.definitions.get(side, {}).get(name) or {}
            haste = "haste" in (self.attached.get(f"{side}:{name}") or {}).get("keywords", set())
            provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects", "zone": "graveyard"}
            gone = Guard(f"gy:{side}:{name}", "<=", const(0))
            for split in sorted(p for p in self.net.places if p.startswith(f"{place}@")):
                entered = split[len(place) + 1:]
                q = next((s for (s, k) in self.net.kinds if k == entered and f"{place}@{k}" == split
                          and f"bf:{s}:{k}" in self.net.places), None)
                card = (self.net.kinds.get((q, entered)) or {}).get("card") if q else None
                label = f"{name} trigger ({entered} enters)"
                self.net.add(Transition(
                    f"trigger:{side}:{name}:{index}@{entered}:{'declined' if optional else 'gone'}", "trigger",
                    side, name, f"{label}: {'declined' if optional else 'not in the graveyard'}",
                    inputs=[(split, const(1))], guards=[] if optional else [gone],
                    provenance={**provenance, "declined": True}))
                if q is None or card is None:
                    continue
                back = [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
                entering = self.enter_arcs(side, name, definition)
                for kind, inputs, reads, outputs in self.attach_arcs.get((side, name)) or []:
                    if (self.net.kinds.get((q, kind)) or {}).get("card") != card or \
                            f"bf:{q}:{kind}" not in {p for p, _ in [*inputs, *reads]}:
                        continue
                    for zone in ("bf", "new"):
                        ins, rds, outs = self._attached_in_zone(q, kind, zone, haste, inputs, reads, outputs)
                        self.net.add(Transition(
                            f"trigger:{side}:{name}:{index}@{entered}^{kind}{'' if zone == 'bf' else '@' + zone}",
                            "trigger", side, name, f"{label}: returns attached to {kind}",
                            inputs=[(split, const(1)), *back, *ins], reads=rds, outputs=[*entering, *outs],
                            provenance={**provenance, "returns": name, "enchants": kind}))

    @staticmethod
    def _attached_in_zone(q: str, kind: str, zone: str, haste: bool, inputs: list[tuple[str, Expr]],
                          reads: list[tuple[str, Expr]], outputs: list[tuple[str, Expr]]) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]]:
        """The arcs of an Aura's attachment (`attach_arcs`, made on a ready creature) on a
        creature of `kind` in `zone`: one that just arrived stays so (a derived kind arrives in
        `new` too), unless the Aura grants haste, which readies it."""
        if zone == "bf":
            return list(inputs), list(reads), list(outputs)
        ready, new = f"bf:{q}:{kind}", f"new:{q}:{kind}"
        ins = [(new if p == ready else p, w) for p, w in inputs]
        rds = [(p, w) for p, w in reads if p != ready]
        outs = list(outputs)
        if any(p == ready for p, _ in reads):
            if haste:
                ins.append((new, const(1)))
                outs.append((ready, const(1)))
            else:
                rds.append((new, const(1)))
        elif not haste:
            outs = [(f"new:{p[3:]}" if p.startswith(f"bf:{q}:") else p, w) for p, w in outs]
        return ins, rds, outs

    def _attach_request(self, side: str, name: str) -> list[tuple[str, Expr]]:
        if (side, name) not in self.net.equipment:
            return []
        return [(self.net.place(f"equipReq:{side}:{name}", "rule", side, conserved=False), const(1))]

    def equipment_moves(self) -> None:
        """An Equipment asked to attach (`equipReq`, by equip or by its own trigger) moves from
        where it is (attached to nothing, or to a creature kind) to a creature kind of its
        controller's: its power and toughness leave the old kind's `boost` and `tough` for the new
        one's. Or it stays where it is: attaching it to the creature it is on does nothing
        (CR 701.3b). Base kinds only (a derived kind reads its parent's bonus). The keywords it
        gives move with it: the creature it is on is of its kind with those keywords (`worn`),
        and back to its own kind when it moves on. A move that takes the creature it leaves
        (sacrificed, or losing the keywords it gave) is made too from each kind derived from the
        carrier's (a keyword granted this turn, `lineage`) that wears what it gives: the Equipment
        is still carried by the base kind (`carry`)."""
        for (side, name), bonus in sorted(self.net.equipment.items()):
            extra: tuple[str, ...] = tuple(bonus.get("keywords") or ())

            def worn(kind: str, side: str = side, extra: tuple[str, ...] = extra) -> str:
                info = self.net.kinds[(side, kind)]
                if not set(extra) - set(info["keywords"]):
                    return kind  # it has them already
                return derive_kind(self.net, side, kind, extra, power=info["power"], toughness=info["toughness"])

            request = f"equipReq:{side}:{name}"
            if request not in self.net.places:
                continue
            self.net.add(Transition(f"attach:{side}:{name}:stays", "attach", side, name, f"{name} stays",
                                    inputs=[(request, const(1))], provenance={"card": name, "attach": "stays"}))
            kinds = [k for (q, k), info in sorted(self.net.kinds.items())
                     if q == side and k not in UNKNOWN_KINDS and not info.get("parents") and not k.startswith("stolen:")]
            requests = [(request, None), *((f"{request}>{k}", k) for k in kinds if f"{request}>{k}" in self.net.places)]
            once = self._not_moved_this_turn(side, name)
            moved = [(guard.place, const(1)) for guard in once]  # it has moved this turn
            sacrifices = _sacrifices_when_unattached(self.definitions.get(side, {}).get(name) or {})

            def wearers(source: str, side: str = side, extra: tuple[str, ...] = extra,
                        sacrifices: bool = sacrifices) -> list[str]:
                """The kinds the creature carrying it may be in: `source` (worn), and, when leaving
                it takes the creature, each kind derived from `source` that has its keywords."""
                out = [source]
                if sacrifices or worn(source) != source:
                    out += [k for (q, k), info in sorted(self.net.kinds.items())
                            if q == side and k not in {source, worn(source)} and info.get("parents")
                            and lineage(k, info)[-1] == source and set(extra) <= set(info["keywords"])]
                return out

            for targeted, only in requests[1:]:
                # asked to attach to one kind: it moves there, or stays on the creature it is on
                self.net.add(Transition(f"attach:{side}:{name}:stays>{only}", "attach", side, name, f"{name} stays",
                                        inputs=[(targeted, const(1))], provenance={"card": name, "attach": "stays"}))
            carriers: list[tuple[str | None, str | None]] = \
                [(None, None), *((k, wearer) for k in kinds for wearer in wearers(k))]
            for source, wearer in carriers:
                held = f"loose:{side}:{name}" if source is None else \
                    self.net.place(f"carry:{side}:{name}:{source}", "rule", side, conserved=False)
                off = [] if source is None else [(f"boost:{side}:{source}", carried_const(-bonus["power"])),
                                                 (f"tough:{side}:{source}", carried_const(-bonus["toughness"]))]
                # its own trigger on becoming unattached sacrifices the creature it leaves (CR 603.2)
                left: list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]]]] = [("", [], [])]
                # the kind of the creature it is on: its carrier's, wearing it, or one derived from it
                dressed_in = None if source is None else worn(source) if wearer == source else str(wearer)
                if source is not None and dressed_in is not None and sacrifices:
                    info = self.net.kinds[(side, source)]
                    card = str(info.get("card") or source)
                    gone: list[tuple[str, Expr]] = \
                        [] if info.get("token") else [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1))]
                    left = [(f"{'' if where == 'bf' else '@' + where}:sacrificed",
                             [(f"{where}:{side}:{dressed_in}", const(1)), (f"creatures:{side}", const(1)),
                              (f"perms:{side}", const(1))], gone) for where in IDLE_ZONES]
                elif source is not None and dressed_in is not None and worn(source) != source:
                    # the creature it leaves loses the keywords it gave, wherever it is: the kind
                    # of the same body without them
                    info = self.net.kinds[(side, dressed_in)]
                    bare = source if wearer == source else same_kind(
                        self.net, side, info.get("card"), token=bool(info.get("token")), stolen=False,
                        keywords=set(info["keywords"]) - set(extra), power=info["power"],
                        toughness=info["toughness"])
                    left = [] if bare is None else [
                        (f"{'' if where == 'bf' else '@' + where}:off",
                         [(f"{where}:{side}:{dressed_in}", const(1))], [(f"{where}:{side}:{bare}", const(1))])
                        for where in IDLE_ZONES]
                for (ask, only), kind in ((r, k) for r in requests for k in kinds):
                    if kind == source or only not in {None, kind}:
                        continue
                    carry = self.net.place(f"carry:{side}:{name}:{kind}", "rule", side, conserved=False)
                    dressed = worn(kind)
                    for zone in IDLE_ZONES:
                        # the creature it goes to takes the keywords it gives
                        on: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]] = \
                            ([], [(f"{zone}:{side}:{kind}", const(1))], []) if dressed == kind else \
                            ([(f"{zone}:{side}:{kind}", const(1))], [], [(f"{zone}:{side}:{dressed}", const(1))])
                        for suffix, taken, dead in left:
                            self.net.add(Transition(
                                f"attach:{side}:{name}:{wearer or 'loose'}{suffix}>{kind}{'' if zone == 'bf' else '@' + zone}"
                                f"{'' if only is None else ':entered'}",
                                "attach", side, name, f"{name} moves to {kind}",
                                inputs=[(ask, const(1)), (held, const(1)), *taken, *on[0]],
                                reads=on[1], guards=list(once),
                                outputs=[(carry, const(1)), *off, *moved, *dead, *on[2],
                                         (f"boost:{side}:{kind}", carried_const(bonus["power"])),
                                         (f"tough:{side}:{kind}", carried_const(bonus["toughness"]))],
                                provenance={"card": name, "attach": kind}))

    def poison_grants(self) -> None:
        """A creature that has a combat keyword while an opponent has at least n poison counters
        (`_poison_condition`), or while another condition of its static holds (`_static_gate`,
        `gated_grants`): its kind with the keyword, moved to and back as the condition changes
        (urgent, as a static applies, CR 611.3a): on the battlefield, and as an unblocked
        attacker (`atk`, `struck`, `done`: a poison counter from a first strike gives it the keyword
        for the regular damage step). A blocked attacker or a blocker keeps its kind (its pair)."""
        from .graph import other

        grants: list[tuple[str, str, tuple[str, ...], tuple[Guard, Guard]]] = []
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                for rule in definition.get("rules") or []:
                    if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
                        continue
                    least = _poison_condition(rule.get("condition"))
                    keywords = [str(m.get("keyword")) for m in rule.get("modifiers") or []
                                if isinstance(m, Mapping) and m.get("kind") == "grantKeyword" and
                                (m.get("objects") or {}).get("kind") == "self" and m.get("keyword") in COMBAT_KEYWORDS]
                    if least is None or not keywords:
                        continue
                    self.net.poison_keywords[(side, name)] = (least, tuple(keywords))
                    poison = f"poison:{other(side)}"
                    grants.append((side, name, tuple(keywords), (Guard(poison, ">=", const(least)),
                                                                 Guard(poison, "<=", const(least - 1)))))
        gated = len(grants)
        for at, (side, name, granted, (holds, fails)) in enumerate([*grants, *self.gated_grants]):
            for (q, kind), info in sorted(self.net.kinds.items()):
                # a gated grant reaches the kinds derived from the card too (an Aura's keyword:
                # the lattice joins both ways, `derive_kind`)
                if q != side or info.get("card") != name or info.get("parents") and at < gated or \
                        not set(granted) - set(info["keywords"]):
                    continue
                derived = derive_kind(self.net, q, kind, granted, power=info["power"], toughness=info["toughness"])
                if derived == kind:
                    continue
                for zone in (*IDLE_ZONES, "atk", "struck", "done"):
                    for place in (f"{zone}:{q}:{kind}", f"{zone}:{q}:{derived}"):
                        self.net.place(place, "combat" if zone not in IDLE_ZONES else "card", q)
                    for tid, src, dst, guard in ((f"gains:{q}:{kind}@{zone}", kind, derived, holds),
                                                 (f"loses:{q}:{derived}@{zone}", derived, kind, fails)):
                        self.net.add(Transition(tid, "static", q, name, f"{src} becomes {dst}", urgent=True,
                                                inputs=[(f"{zone}:{q}:{src}", const(1))], guards=[guard],
                                                outputs=[(f"{zone}:{q}:{dst}", const(1))],
                                                provenance={"card": name, "path": "condition"}))

    def graveyard_types(self) -> None:
        """The card types among the cards in a player's graveyard ("four or more card types among
        cards in your graveyard", `_static_gate`): per card type, `gyHas:player:type` is 1 while a
        card of that type is in the graveyard by name (`gy:player:card`), and `gyTypes:player`
        counts those types; urgent moves keep both as the graveyard changes. Cards the net does not
        name there (an unlisted card) add no type: the count may be short, never long."""
        for q in sorted(self.graveyard_type_counts):
            by_type: dict[str, list[str]] = defaultdict(list)
            for name, definition in sorted(self.definitions.get(q, {}).items()):
                kind = self.net.kinds.get((q, name)) or {}
                if kind.get("token") or definition.get("isToken") or name in self.pieces[q]:
                    continue  # a token never stays in a graveyard (CR 111.7)
                for card_type in _card_types(definition):
                    by_type[card_type].append(self.net.place(f"gy:{q}:{name}", "card", q))
            count = self.net.place(f"gyTypes:{q}", "rule", q, conserved=False)
            for card_type, places in sorted(by_type.items()):
                has = self.net.place(f"gyHas:{q}:{card_type}", "rule", q, conserved=False)
                first, rest = places[0], tuple((-1.0, p, False) for p in places[1:])
                self.net.add(Transition(
                    f"gyType:{q}:{card_type}:gains", "static", q, None, f"a {card_type} card is in the graveyard",
                    urgent=True, guards=[Guard(has, "<=", const(0)), Guard(first, ">=", Lin(1.0, rest, floor=-BIG_GUARD))],
                    outputs=[(has, const(1)), (count, const(1))], provenance={"cardType": card_type}))
                self.net.add(Transition(
                    f"gyType:{q}:{card_type}:loses", "static", q, None, f"no {card_type} card is in the graveyard",
                    urgent=True, inputs=[(has, const(1)), (count, const(1))],
                    guards=[Guard(first, "<=", Lin(0.0, rest, floor=-BIG_GUARD))], provenance={"cardType": card_type}))

    def proliferates(self) -> None:
        """A proliferate request resolves at once: one more poison counter on each opponent who
        has one, one more +1/+1 counter on each of its controller's creature kinds that have one,
        one more -1/-1 counter on each of the opponent's that have one, and one more counter of
        each kind a cost of its controller's removes (`spent_counters`) on each of their
        permanents' counter places that have one. A deliberate under-approximation: the player
        chooses any subset (CR 701.27a); this is the subset that helps them, never a counter that
        hurts them, so a proof that uses it holds."""
        from .graph import other

        for side in self.net.players:
            request = f"prolif:{side}"
            if request not in self.net.places:
                continue
            foe = other(side)

            def one(place: str) -> Expr:
                return Least(const(1), tokens(place))

            outputs: list[tuple[str, Expr]] = [(f"poison:{foe}", one(f"poison:{foe}"))]
            for (q, kind) in sorted(self.net.kinds):
                plus, minus = f"ctr:{q}:{kind}", f"mctr:{q}:{kind}"
                if q == side and plus in self.net.places:
                    outputs += [(plus, one(plus)), (f"boost:{q}:{kind}", one(plus)), (f"tough:{q}:{kind}", one(plus))]
                if q == foe and minus in self.net.places:
                    down = Lin(0.0, ((-1.0, minus, False),), floor=-1.0)  # -1 while it has one
                    outputs += [(minus, one(minus)), (f"boost:{q}:{kind}", down), (f"tough:{q}:{kind}", down)]
            outputs += [(place, one(place)) for place in sorted(self.spent_counters)
                        if place.startswith(f"pctr:{side}:")]
            self.net.add(Transition(f"proliferate:{side}", "trigger", side, None, f"{side} proliferates",
                                    inputs=[(request, const(1))], outputs=outputs, urgent=True,
                                    provenance={"path": "proliferate"}))

    def exile_instead(self) -> None:
        """A card that reaches a graveyard while that graveyard is replaced by exile (`gyExile`)
        goes on to exile at once, before anything else fires."""
        for q in sorted(self.gy_exile):
            for card in sorted(self.definitions[q]):
                if f"gy:{q}:{card}" not in self.net.places:
                    continue
                self.net.add(Transition(
                    f"exileInstead:{q}:{card}", "replacement", q, card, f"{card} is exiled instead",
                    inputs=[(f"gy:{q}:{card}", const(1)), (f"gy:{q}", const(1))],
                    guards=[Guard(f"gyExile:{q}", ">=", const(1))], outputs=[(f"exile:{q}", const(1))],
                    urgent=True, provenance={"card": card, "path": "replaceGraveyardDestination"}))

    def equip(self, side: str, name: str, index: int, ability: Mapping[str, Any]) -> None:
        """Equip (CR 702.6a): at sorcery speed, pay its costs to attach the Equipment to a creature
        of its controller's: the costs here, the move after (`equipment_moves`), so a choice of
        cost and a choice of creature add up rather than multiply."""
        costs = [c for c in [ability.get("cost"), *(ability.get("costs") or [])] if isinstance(c, Mapping)]
        inputs, outputs, reads, generic, _ = self.costs(side, name, {"costs": costs})
        t = Transition(
            f"equip:{side}:{name}", "activate", side, name, f"{side} equips {name}",
            inputs=inputs, outputs=[*outputs, *self._attach_request(side, name)],
            reads=[*reads, (sorcery_window(side), const(1)), (f"creatures:{side}", const(1))],
            guards=[*self._not_moved_this_turn(side, name), *self.life_costs(side, {"costs": costs})],
            generic=generic, provenance={"card": name, "ability": index, "path": f"rules[{index}].ability"},
        )
        out = [t]
        for cost in costs:
            if cost.get("kind") == "sacrificePermanent" and "where" in cost:
                out = [v for one in out for v in self.own_sacrifices(one, side, name, cost.get("where"), False)]
        for variant in out:
            self.net.add(variant)

    def tap_chosen_variants(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that taps untapped permanents its controller chooses ("tap two untapped
        artifacts you control"): `tap` costs on the chosen objects of a `chooseObjects`. One
        variant per choice of that many ready permanents (the same card may be chosen more than
        once) that the choice's filter accepts, each tapped. No permanent to choose: no activation."""
        from itertools import combinations_with_replacement

        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping) and d.get("kind") == "chooseObjects"}
        counts: Counter[str] = Counter()
        for cost in rule.get("costs") or []:
            obj = (cost.get("object") or {}) if isinstance(cost, Mapping) and cost.get("kind") == "tap" else {}
            chosen = str(obj.get("id", "")).rsplit(":", 1)[0] if obj.get("kind") == "chosenTarget" else ""
            if chosen in decisions:
                counts[chosen] += 1
        if not counts:
            return [t]
        out = [t]
        for chosen, count in counts.items():
            candidates = decisions[chosen].get("candidates") or {}
            names = [n for n, d in sorted(self.definitions.get(side, {}).items())
                     if not (n in self.pieces[side] and _is_type(d, "Ability"))
                     and (not candidates.get("where") or self._matches(d, candidates["where"]))
                     and not (candidates.get("excludeSource") and n == name)]
            if _creatures_may_match(candidates.get("where")):
                # a creature no list names (a card or a token) may be one the filter takes (its
                # subtypes are not known)
                names += [k for k in UNKNOWN_KINDS if (side, k) in self.net.kinds]
            variants: list[Transition] = []
            for base in out:
                for pick in combinations_with_replacement(names, count):
                    taken = Counter(pick)
                    variants.append(Transition(
                        f"{base.id}@tap:{'+'.join(pick)}", base.kind, base.side, base.card,
                        f"{base.label} tapping {', '.join(pick)}",
                        inputs=[*base.inputs, *((f"bf:{side}:{n}", const(k)) for n, k in taken.items())],
                        outputs=[*base.outputs, *((f"tapped:{side}:{n}", const(k)) for n, k in taken.items())],
                        reads=list(base.reads), guards=list(base.guards), resets=list(base.resets),
                        generic=base.generic, max_fires=base.max_fires,
                        provenance={**base.provenance, "tapped": list(pick)}))
            out = variants
        return out

    def blocked_grants(self) -> None:
        """A keyword until end of turn on my attacker once it is blocked (it stays blocked, CR
        509.1h): each grant made on an attacker (`expand_grant`'s `@atk` move) gets a variant per
        block pair of the kind (`pair:`), which moves the pair to the derived kind's pair with
        the same blockers, and the attacker's combat bookkeeping with it: the strikes still owed
        (`owedA`, `owedB`), the count of blocked attackers of the kind (`blockedKind`), and any
        other combat place keyed by the attacker kind (its helpers, assignments, pool). Bounded
        approximation: that bookkeeping is shared by the kind's blocked attackers, so with two of
        one kind blocked it moves with the first; a pair the derived kind has no place for (the
        keyword would have kept that block from being made: flying, protection from a blocker's
        colour) gets no variant. Run right after the combat net."""
        scratch = {*COMBAT_SCRATCH, "pair", "firstB", "helpTough"}
        per_pair = {"pair", "owedA", "owedB"}
        places = sorted(self.net.places)
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("kind")
            if not t.provenance.get("grant") or not isinstance(kind, str) or not t.id.endswith("@atk"):
                continue
            attacking = next((p for p, _ in t.inputs if p.startswith("atk:") and p.split(":", 2)[2] == kind), None)
            ending = next((p for p, _ in t.outputs if p.startswith("atk:") and p != attacking), None)
            if attacking is None or ending is None:
                continue
            q, derived = ending.split(":", 2)[1:]
            base = f"{q}:{kind}"
            for pair in [p for p in places if p.startswith(f"pair:{base}:")]:
                rest = pair[len(f"pair:{base}:"):]
                moved = f"pair:{q}:{derived}:{rest}"
                if moved not in self.net.places:
                    continue
                transfers: list[tuple[str, str]] = []
                for place in places:
                    prefix, _, tail = place.partition(":")
                    if prefix not in scratch or prefix in {"pair", "blockedKind"} or \
                            not (tail == base or tail.startswith(f"{base}:")):
                        continue
                    after = tail[len(base) + 1:]
                    if prefix in per_pair and not (after == rest or after.startswith(f"{rest}:")):
                        continue  # another pair's strikes
                    target = f"{prefix}:{q}:{derived}{tail[len(base):]}"
                    if target in self.net.places:
                        transfers.append((place, target))
                self.net.add(Transition(
                    f"{t.id[:-len('@atk')]}@blocked@{rest.replace(':', '@')}", t.kind, t.side, t.card,
                    f"{t.label} (blocked)",
                    inputs=[*(arc for arc in t.inputs if arc[0] != attacking), (pair, const(1)),
                            (f"blockedKind:{base}", const(1))],
                    reads=list(t.reads), guards=list(t.guards),
                    outputs=[*(arc for arc in t.outputs if arc[0] != ending), (moved, const(1)),
                             (f"blockedKind:{q}:{derived}", const(1))],
                    resets=list(t.resets), transfers=[*t.transfers, *transfers], generic=t.generic,
                    max_fires=t.max_fires, provenance={**t.provenance, "blocked": rest}))

    def untapped_source(self, t: Transition, side: str, name: str) -> list[Transition]:
        """An ability with no {T} in its cost, whose source only has to be on the battlefield:
        the source may as well be tapped, have just arrived (CR 302.6 binds {T} only), attack or
        block, one variant per place it may be in. An attacker blocked is held by its block pair:
        the variant reads that its kind has one (`blockedKind`); a pump on it then reaches the
        power its strike deals (`power_of` reads the kind's bonuses as it strikes). An attacker
        between the two hits of double strike is `struck`."""
        ready = next((arc for arc in t.reads if arc[0] == f"bf:{side}:{name}"), None)
        if ready is None:
            return [t]
        zones = [z for z in (*SACRIFICE_ZONES, "struck", "blocking", "blockedKind") if z != "bf"] \
            if (side, name) in self.net.kinds else ["tapped"]
        if "blockedKind" in zones:
            self.net.place(f"blockedKind:{side}:{name}", "combat", side)
        return [t, *(Transition(
            f"{t.id}@source:{zone}", t.kind, t.side, t.card, f"{t.label} ({zone})",
            inputs=list(t.inputs), reads=[(f"{zone}:{side}:{name}", const(1)) if arc is ready else arc for arc in t.reads],
            guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets), generic=t.generic,
            max_fires=t.max_fires, provenance={**t.provenance, "source": zone}) for zone in zones)]

    def sacrificed_itself(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that sacrifices the source itself without tapping it: the source may be tapped
        or have just arrived (only a {T} cost needs it ready, CR 302.6), one variant per zone; a
        creature leaves the creature count too."""
        costs = [c for c in rule.get("costs") or [] if isinstance(c, Mapping)]
        if not any(c.get("kind") == "sacrificePermanent" and (c.get("permanent") or {}).get("kind") == "self"
                   for c in costs) or any(c.get("kind") == "tap" for c in costs):
            return [t]
        ready = next((arc for arc in t.inputs if arc[0] == f"bf:{side}:{name}"), None)
        if ready is None:
            return [t]
        creature = (side, name) in self.net.kinds
        if creature and not any(arc[0] == f"creatures:{side}" for arc in t.inputs):
            t.inputs.append((f"creatures:{side}", const(1)))
        out = [t]
        for zone in [z for z in SACRIFICE_ZONES if z != "bf"] if creature else ("tapped",):
            out.append(Transition(
                f"{t.id}@{zone}", t.kind, t.side, t.card, f"{t.label} ({zone})",
                inputs=[(f"{zone}:{side}:{name}", const(1)) if arc is ready else arc for arc in t.inputs],
                reads=list(t.reads), guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets),
                generic=t.generic, max_fires=t.max_fires, provenance={**t.provenance, "from": zone}))
        return out

    def counter_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """Counters put by the effects (`_counter_variants_of`); counters put in the branches of a
        `conditional` ("put a +1/+1 counter; if a creature died this turn, three instead") come
        from the branch that applies, not both: a case where its condition holds (guarded) with
        the `then` counters, and one where it does not with the `else` counters. A condition the
        net cannot read leaves both cases open, one of them to be chosen."""
        from .cast_profile import _walk

        # counters in both branches: one or the other ("... instead"); counters in one branch only
        # (an empty `else`) keep the move as it was
        conditionals = [e for e in _walk(rule.get("effects")) if e.get("kind") == "conditional" and
                        all(any(isinstance(x, Mapping) and x.get("kind") == "putCounters" for x in _walk(e.get(branch)))
                            for branch in ("then", "else"))]
        if not conditionals:
            return self._counter_variants_of(base, side, rule, set())
        out: list[Transition] = []
        for choice in product(("then", "else"), repeat=len(conditionals)):
            guards: list[Guard] = []
            skip: set[int] = set()
            outputs = list(base.outputs)
            for branch, conditional in zip(choice, conditionals, strict=True):
                read = _condition_guards(conditional.get("condition"), side)
                if read is None:
                    self.net.unclassified[f"conditionalCounters:{(conditional.get('condition') or {}).get('kind')}"] += 1
                else:
                    guards += read[0] if branch == "then" else read[1]
                dropped = [x for x in _walk(conditional.get("else" if branch == "then" else "then"))
                           if x.get("kind") == "putCounters"]
                skip |= {id(x) for x in dropped}
                for x in dropped:  # the side's counter count the walker gave the branch left out
                    k = _number((x.get("count") or {}).get("value"))
                    arc = next((a for a in outputs if a[0].startswith("counters:") and a[1].constant() == k), None)
                    if arc is not None:
                        outputs.remove(arc)
            case = replace(base, id=f"{base.id}:{'.'.join(choice)}", guards=[*base.guards, *guards], outputs=outputs)
            out += self._counter_variants_of(case, side, rule, skip)
        return out

    def _counter_variants_of(self, base: Transition, side: str, rule: Mapping[str, Any],
                             skip: set[int]) -> list[Transition]:
        """+1/+1 or -1/-1 counters put on a target creature, or on a creature chosen as the
        effect resolves (`choosePermanents`, at any depth of the effects): one variant per creature
        kind the filter accepts (either side unless the filter names a controller), whose lasting
        `boost` and `tough` change by the count, in place of the side's counter count. A choice
        of the creature with the least (or most) toughness or power (bolster) is guarded: no
        creature of another kind beats the chosen one on the battlefield.

        Counters on a target keep its decision (`countersTarget`, with the side and the count):
        another effect on the same target (a fight) takes the same creature. Counters under a
        condition on that target ("if it is legendary", `_target_conditions`) go only on the
        kinds that meet it; a variant without them (`uncountered`: the kinds that got them) is
        the target that does not."""
        from .cast_profile import _walk
        from .graph import other

        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        chosen = {str(e.get("id")): e for e in _walk(rule.get("effects")) if e.get("kind") == "choosePermanents"}
        conditions = _target_conditions(rule.get("effects"))
        out = [base]
        for effect in _walk(rule.get("effects")):
            if effect.get("kind") != "putCounters" or effect.get("counter") not in {"+1/+1", "-1/-1"} or \
                    id(effect) in skip:
                continue
            target = effect.get("permanent") or {}
            count = (effect.get("count") or {})
            sign = 1 if effect.get("counter") == "+1/+1" else -1
            if target.get("kind") == "eachPermanent" and count.get("kind") == "integer":
                n = _number(count.get("value"))
                out = [replace(each, id=f"{each.id}{suffix}", guards=[*each.guards, *guards])
                       for t in out for suffix, extra, guards in self._plus_cases([side, other(side)])
                       for each in [self._each_counters(t, side, target, sign * n, {q: sign * k for q, k in extra.items()})]]
                continue
            decision = decisions.get(str(target.get("id"))) if target.get("kind") == "chosenTarget" else \
                chosen.get(str(target.get("decisionId"))) if target.get("kind") == "decisionResult" else None
            if decision is None or count.get("kind") != "integer":
                continue
            amount = _number(count.get("value")) * sign
            candidates = decision.get("candidates") or {}
            sides = [side] if candidates.get("controller") else [side, other(side)]
            aimed = str(target.get("id")) if target.get("kind") == "chosenTarget" else None
            condition = conditions.get(id(effect)) if aimed is not None else None
            variants = []
            for t in out:
                counted = [arc for arc in t.outputs if arc[0].startswith("counters:")]
                kept = [arc for arc in t.outputs if arc not in counted[:1]]
                countered: set[str] = set()
                for suffix, extra, plus in self._plus_cases(sides):
                    variants += self._counters_on_kinds(t, kept, sides, suffix, extra, plus, candidates, amount,
                                                        aimed, condition, countered)
                if condition is not None and condition[2]:
                    # the target does not meet the condition: no counters, on any other kind
                    variants.append(replace(t, id=f"{t.id}#unmet", outputs=kept, provenance={
                        **t.provenance, "countersTarget": aimed, "uncountered": sorted(countered)}))
            out = variants or out
        # a regeneration shield on the same move's target (they share the target's variants)
        return [variant for t in out for variant in self.shield_variants(t, side, rule)]

    def _counters_on_kinds(self, t: Transition, kept: list[tuple[str, Expr]], sides: list[str], suffix: str,
                           extra: Mapping[str, float], plus: list[Guard], candidates: Mapping[str, Any],
                           amount: float, aimed: str | None, condition: tuple[Any, bool, bool] | None,
                           countered: set[str]) -> list[Transition]:
        """`_counter_variants_of`'s variants of `t` for one bonus case: one per kind and zone of
        the creatures that may take the counters (`countered` gets each kind, `side:kind`)."""
        where = candidates.get("where")
        variants = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            if q not in sides or kind in UNKNOWN_KINDS:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if where and definition is not None and not self.kind_accepts(definition, info, where):
                continue
            if condition is not None and self.kind_accepts(definition, info, condition[0]) != condition[1]:
                continue  # the condition on the target ("if it is legendary") does not hold for it
            if candidates.get("excludeSource") and info.get("card") == t.card:
                continue
            extreme = self._extremum_guards(q, kind, candidates)
            if any(extra.get(s) for s in extra if s != q):
                continue  # a bonus case of the other side: the same as its own case 0
            placed = amount + (1 if amount > 0 else -1) * extra.get(q, 0.0)
            if placed < 0:
                self.shrunk.add((q, kind))  # -1/-1 counters may leave it no toughness
            countered.add(f"{q}:{kind}")
            bound = {} if aimed is None else {"countersTarget": aimed, "countersSide": q, "countersPlaced": placed}
            for zone in IDLE_ZONES:
                variants.append(Transition(
                    f"{t.id}#{q}:{kind}{'' if zone == 'bf' else '@' + zone}{suffix}", t.kind, t.side, t.card,
                    f"{t.label}, counters on {kind}",
                    inputs=list(t.inputs), reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))],
                    guards=[*t.guards, *extreme, *[g for g in plus if g.place == f"ctrPlus:{q}"]],
                    generic=t.generic, max_fires=t.max_fires,
                    outputs=[*kept, (f"boost:{q}:{kind}", carried_const(placed)),
                             (f"tough:{q}:{kind}", carried_const(placed)),
                             *([(self.net.place(f"ctr:{q}:{kind}", "rule", q), const(placed))]
                               if placed > 0 else
                               [(self.net.place(f"mctr:{q}:{kind}", "rule", q), const(-placed))])],
                    provenance={**t.provenance, "counters": kind, **bound},
                ))
        return variants

    def shield_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A regeneration shield on a target creature (`installRegenerationShield`, CR 701.15):
        one variant per creature kind the filter accepts, in any battlefield zone, that adds a
        shield to the kind (`shield:{side}:{kind}`, gone at cleanup). The next destruction of a
        creature of that kind uses it up instead (`regenerations`)."""
        from .cast_profile import _walk
        from .graph import other

        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for effect in _walk(rule.get("effects")):
            if effect.get("kind") != "installRegenerationShield":
                continue
            target = effect.get("object") or {}
            decision = decisions.get(str(target.get("id"))) if target.get("kind") == "chosenTarget" else None
            if decision is None:
                self.net.unclassified[f"regeneration:{target.get('kind')}"] += 1
                continue
            candidates = decision.get("candidates") or {}
            where = candidates.get("where")
            sides = [side] if candidates.get("controller") else [side, other(side)]
            variants = []
            for t in out:
                for (q, kind), info in sorted(self.net.kinds.items()):
                    definition = self.definitions.get(q, {}).get(str(info.get("card")))
                    if q not in sides or kind in UNKNOWN_KINDS or \
                            (where and definition is not None and not self.kind_accepts(definition, info, where)):
                        continue
                    shield = self.net.place(f"shield:{q}:{kind}", "rule", q, conserved=False)
                    for zone in BATTLEFIELD_ZONES:
                        variants.append(replace(
                            t, id=f"{t.id}#shield:{q}:{kind}{'' if zone == 'bf' else '@' + zone}",
                            label=f"{t.label}, regenerating {kind}", inputs=list(t.inputs),
                            reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))], guards=list(t.guards),
                            outputs=[*t.outputs, (shield, const(1))],
                            provenance={**t.provenance, "shield": kind}))
            out = variants or out
        return out

    def regenerations(self) -> None:
        """Destruction of a creature whose kind has a regeneration shield (CR 701.15b): the
        shield is used up and the creature stays, tapped, its damage removed and out of combat
        (its block pairs and the strikes owed to or by it are dropped); from any battlefield
        zone, my own attacking or blocking creature included. A plain destruction of that kind
        waits for no shield. Read on targeted destroy moves; run once combat exists."""
        shielded = {tuple(place.split(":", 2)[1:]) for place in self.net.places if place.startswith("shield:")}
        if not shielded:
            return
        scratch = (*COMBAT_SCRATCH, "pair")

        def involved(place: str, q: str, kind: str) -> bool:
            parts = place.split(":")
            return parts[0] in scratch and any(parts[i:i + 2] == [q, kind] for i in range(1, len(parts) - 1))

        # a blocked attacker sits in its pair place: a shield may go on it there too
        for t in list(self.net.transitions.values()):
            shielded_kind = t.provenance.get("shield")
            attacking = [p for p, _ in t.reads if p.startswith("atk:") and p.split(":", 2)[2] == shielded_kind]
            if shielded_kind is None or not attacking or not t.id.endswith("@atk"):
                continue
            owner = attacking[0].split(":")[1]
            for place in [p for p in self.net.places if p.startswith(f"pair:{owner}:{shielded_kind}:")]:
                self.net.add(replace(
                    t, id=f"{t.id[:-len('@atk')]}@{place.split(':', 3)[3].replace(':', '@')}",
                    inputs=list(t.inputs), outputs=list(t.outputs), guards=list(t.guards),
                    reads=[(place if p == attacking[0] else p, w) for p, w in t.reads]))
        done: set[tuple[str, str, str]] = set()
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("target")
            base = self.target_bases.get(t.id)
            if t.provenance.get("effect") != "destroyPermanent" or kind is None or base is None:
                continue
            q = next((p.split(":")[1] for p, _ in t.inputs
                      if p.split(":")[0] in BATTLEFIELD_ZONES and p.split(":", 2)[2:] == [kind]), None)
            if q is None or (q, kind) not in shielded:
                continue
            shield = f"shield:{q}:{kind}"
            t.guards.append(Guard(shield, "<=", const(0)))
            if (base.id, q, kind) in done:
                continue
            done.add((base.id, q, kind))
            out = [place for place in self.net.places if involved(place, q, kind)]
            # where the creature is: a battlefield zone, or a blocked attacker's pair place
            pairs = [place for place in out if place.startswith(f"pair:{q}:{kind}:")]
            wheres = [(zone, f"{zone}:{q}:{kind}") for zone in BATTLEFIELD_ZONES] + \
                [(place.split(":", 3)[3].replace(":", "@"), place) for place in pairs]
            for zone, place in wheres:
                # the attacker leaves combat: its blocker no longer blocks and returns to the
                # battlefield, untapped (the Engine's reading)
                blocker = place.split(":")[3:5] if place.startswith("pair:") else []
                back = [(f"blocking:{blocker[0]}:{blocker[1]}", f"bf:{blocker[0]}:{blocker[1]}")] if blocker else []
                regenerated = Transition(
                    f"{base.id}@{kind}:regenerated{'' if zone == 'bf' else '@' + zone}", base.kind, base.side,
                    base.card, f"{base.label} -> {kind} (regenerates)",
                    inputs=[*base.inputs, (shield, const(1)), (place, const(1))],
                    reads=list(base.reads), guards=list(base.guards),
                    outputs=[*base.outputs, (f"tapped:{q}:{kind}", const(1))],
                    resets=[*base.resets, f"dmg:{q}:{kind}", *(out if zone not in IDLE_ZONES else [])],
                    transfers=[*base.transfers, *back],
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**t.provenance, "regenerated": True})
                self.net.add(regenerated)
                self.target_bases[regenerated.id] = base

    def _regenerate(self, t: Transition, q: str, kind: str, where: str, suffix: str = "#regenerated") -> Transition:
        """`t` where a regeneration shield replaces the creature's destruction (CR 701.15b): the
        shield is used, the creature (taken from `where`) stays, tapped, its damage removed and
        out of combat, instead of dying."""
        scratch = (*COMBAT_SCRATCH, "pair")
        out = [place for place in self.net.places if place.split(":")[0] in scratch and any(
            place.split(":")[i:i + 2] == [q, kind] for i in range(1, len(place.split(":")) - 1))]
        kept = [(p, w) for p, w in t.inputs if p in {where, f"doom:{q}:{kind}"} or p.startswith("blockedKind:")]
        return replace(t, id=f"{t.id}{suffix}", label=f"{t.label} (regenerates)",
                       inputs=[*kept, (f"shield:{q}:{kind}", const(1))],
                       outputs=[(f"tapped:{q}:{kind}", const(1))],
                       guards=[g for g in t.guards if not g.place.startswith("shield:")],
                       resets=[*t.resets, f"dmg:{q}:{kind}", *(out if where.split(":")[0] not in IDLE_ZONES else [])],
                       provenance={**t.provenance, "regenerated": kind})

    def damage_regenerations(self) -> None:
        """A creature that dies of lethal damage (CR 704.5g) is destroyed: a regeneration shield
        on its kind replaces that (`_regenerate`), the damage removed."""
        for t in list(self.net.transitions.values()):
            if t.kind != "die" or not t.urgent:
                continue
            marked = next((p for p, _ in t.inputs if p.startswith("dmg:")), None)
            if marked is None:
                continue
            _, q, kind = marked.split(":", 2)
            shield = f"shield:{q}:{kind}"
            where = next((p for p, _ in t.inputs if p.split(":")[0] in (*BATTLEFIELD_ZONES, "pair")
                          and p.split(":")[1:3] == [q, kind]), None)
            if shield not in self.net.places or where is None:
                continue
            t.guards.append(Guard(shield, "<=", const(0)))
            self.net.add(self._regenerate(t, q, kind, where))

    def dooms(self) -> None:
        """A pending destruction (`doom:side:kind`, a `DESTROYS_DAMAGED` strike): once the combat
        damage and its deaths are done, the creature hit is destroyed (a shield regenerates it,
        `_regenerate`); one already gone owes nothing."""
        for place in sorted(p for p in self.net.places if p.startswith("doom:")):
            _, q, kind = place.split(":", 2)
            info = self.net.kinds.get((q, kind))
            if info is None:
                continue
            shield = f"shield:{q}:{kind}"
            wheres = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES] + \
                [p for p in self.net.places if p.startswith(f"pair:{q}:{kind}:")]
            for where in wheres:
                blocked = [(f"blockedKind:{q}:{kind}", Least(const(1), tokens(f"blockedKind:{q}:{kind}")))] \
                    if where.startswith("pair:") else []
                at = f"pair:{where.split(':', 3)[3]}" if where.startswith("pair:") else where.split(":")[0]
                destroyed = Transition(
                    f"{place}@{at}",
                    "die", q, info["card"], f"{kind} is destroyed (the damage it was dealt)", urgent=True, priority=-1,
                    inputs=[(place, const(1)), (where, const(1)), *blocked, *_dies(q)],
                    guards=[Guard(shield, "<=", const(0))] if shield in self.net.places else [],
                    outputs=list(_to_graveyard(q, info)), provenance={"card": kind, "doom": True})
                self.net.add(destroyed)
                if shield in self.net.places:
                    self.net.add(self._regenerate(destroyed, q, kind, where))
            others = tuple((-1.0, p, False) for p in wheres[1:])
            self.net.add(Transition(
                f"{place}:gone", "clear", q, info["card"], f"no {kind} left to destroy", urgent=True, priority=-1,
                guards=[Guard(place, ">=", const(1)), Guard(wheres[0], "<=", Lin(0.0, others, floor=-BIG_GUARD))],
                inputs=[(place, tokens(place))]))

    def _each_counters(self, t: Transition, side: str, target: Mapping[str, Any], amount: float,
                       extra: Mapping[str, float] | None = None) -> Transition:
        """Counters put on each creature a filter accepts (CR 122.1): each creature kind of the
        players named gets them on its lasting `boost` and `tough`, as the creatures there now
        are the ones affected (none for a kind with no creature on the battlefield), in place of
        the side's counter count."""
        from .graph import other

        player = (target.get("player") or {}).get("kind")
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        counted = [arc for arc in t.outputs if arc[0].startswith("counters:")]
        outputs = [arc for arc in t.outputs if arc not in counted[:1]]
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q not in sides or kind in UNKNOWN_KINDS or (target.get("where") and definition is not None
                                                           and not self._matches(definition, target["where"])):
                continue
            # amount while the kind is on the battlefield, else 0: max(amount, amount * creatures)
            # for a malus, min(amount, amount * creatures) for a bonus
            placed = amount + (extra or {}).get(q, 0.0)  # a replacement's "plus N" (`_plus_cases`)
            if placed < 0:
                self.shrunk.add((q, kind))  # a malus that lasts: it may leave the kind no toughness
            terms = tuple((placed, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES)
            there: Expr = Lin(0.0, terms, placed) if placed < 0 else Least(const(placed), Lin(0.0, terms))
            outputs += [(f"boost:{q}:{kind}", there), (f"tough:{q}:{kind}", there)]
        return replace(t, inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards), outputs=outputs)

    def _extremum_guards(self, side: str, kind: str, candidates: Mapping[str, Any]) -> list[Guard]:
        """For a choice of the creature with the least (or most) toughness or power: no creature
        of another kind on the battlefield beats `kind` (a tie leaves the choice open). Each guard
        bounds a place of the other kind by BIG when it does not beat `kind`, by 0 when it does."""
        extremum = candidates.get("extremum") or {}
        measure = {"toughness": toughness_of, "power": power_of}.get(str(extremum.get("property")))
        if not extremum:
            return []
        if measure is None or extremum.get("direction") not in {"least", "most"}:
            self.net.unclassified[f"extremum:{extremum.get('property')}"] += 1
            return []
        big = 1e6
        mine = measure(side, kind, self.net.kinds[(side, kind)])
        guards = []
        for (q, other_kind), info in sorted(self.net.kinds.items()):
            if q != side or other_kind == kind:
                continue
            theirs = measure(side, other_kind, info)
            # least: theirs - mine + 1 > 0 when it does not beat mine; most: mine - theirs + 1
            high, low = (theirs, mine) if extremum["direction"] == "least" else (mine, theirs)
            margin = Lin(big * (high.const - low.const + 1),
                         (*((big * c, p, h) for c, p, h in high.terms), *((-big * c, p, h) for c, p, h in low.terms)),
                         floor=0.0)
            guards += [Guard(f"{zone}:{side}:{other_kind}", "<=", Least(const(big), margin))
                       for zone in BATTLEFIELD_ZONES]
        return guards

    def self_pumps(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> None:
        """A pump on the ability's own creature until end of turn (`+N/+M`, a minus included):
        its kind's `boostEot` and `toughEot`, in place of the side-wide `powerEot` the edge gave;
        counters it puts on itself: its kind's lasting `boost` and `tough`."""
        if (side, name) not in self.net.kinds:
            return
        for effect in rule.get("effects") or []:
            count = (effect.get("count") or {}) if isinstance(effect, Mapping) else {}
            if isinstance(effect, Mapping) and effect.get("kind") == "putCounters" and \
                    (effect.get("permanent") or {}).get("kind") == "self" and \
                    effect.get("counter") in {"+1/+1", "-1/-1"} and count.get("kind") == "integer":
                # +1/+1 (or -1/-1) counters on itself: its kind's lasting bonus, in place of the
                # side's counter count (a derived kind reads it through its lineage)
                amount = _number(count.get("value")) * (1 if effect.get("counter") == "+1/+1" else -1)
                counted = next((arc for arc in t.outputs if arc[0] == f"counters:{side}"), None)
                if counted is not None:
                    t.outputs.remove(counted)
                t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}
                if amount < 0:
                    self.shrunk.add((side, name))  # -1/-1 counters on itself may leave it no toughness
                t.outputs += [(f"boost:{side}:{name}", carried_const(amount)),
                              (f"tough:{side}:{name}", carried_const(amount)),
                              *([(self.net.place(f"ctr:{side}:{name}", "rule", side), const(amount))] if amount > 0 else
                                [(self.net.place(f"mctr:{side}:{name}", "rule", side), const(-amount))])]
                continue
            if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
                    (effect.get("object") or {}).get("kind") != "self" or not effect.get("duration"):
                continue
            values = [effect.get(key) or {} for key in ("power", "toughness")]
            if any(value.get("kind") != "integer" for value in values):
                self.net.unclassified["selfPump:notConstant"] += 1
                continue
            amounts = [_number(value.get("value")) for value in values]
            side_wide = next((arc for arc in t.outputs if arc[0] == f"powerEot:{side}"), None)
            if side_wide is not None:
                t.outputs.remove(side_wide)
            t.outputs += [(f"boostEot:{side}:{name}", carried_const(amounts[0])),
                          (f"toughEot:{side}:{name}", carried_const(amounts[1]))]
            t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}

    def discard_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that discards a card the controller chooses from their hand: one activation per
        card of mine the choice's filter accepts, which goes from my hand to my graveyard by name
        (the count arcs come from `costs`)."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping) or cost.get("kind") != "discardCard":
                continue
            chosen = cost.get("card") or {}
            decision = decisions.get(str(chosen.get("id"))) if chosen.get("kind") == "chosenObject" else None
            if decision is None or str(rule.get("activationZone") or "battlefield") == "hand":
                continue
            where = (decision.get("candidates") or {}).get("where")
            variants = []
            for t in out:
                for card, definition in sorted(self.definitions.get(side, {}).items()):
                    if where and not self._matches(definition, where):
                        continue
                    outputs = [*t.outputs, (f"gy:{side}:{card}", const(1))]
                    variants.append(Transition(
                        f"{t.id}-{card}", t.kind, t.side, t.card, f"{t.label}, discarding {card}",
                        inputs=[*t.inputs, (f"hand:{side}:{card}", const(1))], reads=list(t.reads),
                        guards=list(t.guards), outputs=outputs, generic=t.generic, max_fires=t.max_fires,
                        provenance={**t.provenance, "discards": card},
                    ))
            out = variants or out
        return out

    def sacrifice_variants(self, base: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that sacrifices another permanent the controller chooses: one activation per
        creature kind of mine the choice's filter accepts (it leaves the battlefield and dies)."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping) or cost.get("kind") != "sacrificePermanent":
                continue
            chosen = cost.get("permanent") or {}
            # one of the objects a choice of several picks ("sacrifice two other creatures":
            # `decision:0`, `decision:1`)
            decision = decisions.get(str(chosen.get("id"))) or decisions.get(str(chosen.get("id")).rsplit(":", 1)[0]) \
                if chosen.get("kind") == "chosenObject" else None
            if decision is None:
                continue
            candidates = decision.get("candidates") or {}
            where = candidates.get("where")
            from .walker import _types_in

            if "Creature" not in _types_in(where) and not any(
                    q == side and self._matches(self.definitions.get(q, {}).get(str(info.get("card"))) or {}, where)
                    for (q, _), info in self.net.kinds.items() if info.get("card")):
                # no creature of mine fits: a noncreature permanent of mine ("sacrifice an artifact")
                variants = [v for t in out for v in self.own_card_sacrifices(
                    t, side, name, where, bool(candidates.get("excludeSource")))]
                if not variants:
                    self.net.unclassified["cost:sacrificeAnother:notCreature"] += 1
                    continue
                out = variants
                continue
            out = [v for t in out for v in self.own_sacrifices(t, side, name, where, bool(candidates.get("excludeSource")))]
        # two sacrifices of the same choice: A then B is B then A
        seen: set[tuple[Any, ...]] = set()
        unique = []
        for t in out:
            if (key := _move_key(t)) not in seen:
                seen.add(key)
                unique.append(t)
        return unique

    def each_target_player(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """"Target players each lose N life and sacrifice a creature" (`forEachPlayer` over the
        chosen target players, its effects performed by each): one move aimed at the opponent and
        one at both players (aiming at its controller alone is left out). Each player aimed at
        loses the life and sacrifices a creature: the controller one of its choice (a variant per
        kind; none when it has none); the opponent one of theirs, a pending `edict:` the
        opponent's urgent moves settle (`edicts`). The walker reads those effects as the
        controller's: their arcs are replaced."""
        from .cast_profile import _walk
        from .graph import other

        loss, sacrifices, where = 0.0, 0, None
        for each in rule.get("effects") or []:
            if not isinstance(each, Mapping) or each.get("kind") != "forEachPlayer" or \
                    (each.get("players") or {}).get("kind") != "chosenTargets":
                continue
            for node in _walk(each.get("effects")):
                performer = node.get("performer") or {}
                if performer.get("kind") != "boundValue" or performer.get("id") != each.get("bind"):
                    continue
                if node.get("kind") == "loseLife" and (amount := self.quantity(node.get("amount"), side).constant()):
                    loss += amount
                elif node.get("kind") == "sacrificePermanents":
                    sacrifices += int(_number((node.get("count") or {}).get("value")) or 1)
                    where = node.get("where")
        if not loss and not sacrifices:
            return [t]
        base = list(t.outputs)
        if loss:
            arc = next((a for a in base if a[0] == f"lifeLost:{side}" and a[1].constant() == loss), None)
            if arc is not None:
                base.remove(arc)
        # the walker's count of the controller's sacrifice: the controller's own sacrifice takes
        # it in its place (`own_sacrifices`), a move that does not aim at the controller drops it
        unaimed = list(t.inputs)
        for _ in range(sacrifices):
            arc = next((a for a in unaimed if a[0] in {f"creatures:{side}", f"perms:{side}"}), None)
            if arc is not None:
                unaimed.remove(arc)
        out: list[Transition] = []
        foe = other(side)
        for aimed in ((foe,), (side, foe)):
            tag = "each" if len(aimed) == 2 else "opponent"
            inputs = list(t.inputs) if side in aimed else unaimed
            owed = [(f"edict:{foe}", const(sacrifices))] if sacrifices else []
            case = replace(t, id=f"{t.id}@{tag}", label=f"{t.label}, aimed at {tag}", inputs=list(inputs),
                           outputs=[*base, *[(f"lifeLost:{q}", const(loss)) for q in aimed if loss], *owed],
                           provenance={**t.provenance, "targetPlayers": list(aimed)})
            if sacrifices:
                self.edict_filters[foe] = where
            if side not in aimed or not sacrifices:
                out.append(case)
                continue
            kinds = self.own_sacrifices(case, side, name, where, False)
            out += [replace(k, id=f"{case.id}~{side}:{k.id[len(case.id) + 1:]}") for k in kinds]
            # the controller has no creature: it sacrifices none
            out.append(replace(case, id=f"{case.id}~{side}:none",
                               guards=[*case.guards, Guard(f"creatures:{side}", "<=", const(0))]))
        return out

    def target_player_edict(self, t: Transition, side: str, name: str,
                            rules: Sequence[Mapping[str, Any]]) -> list[Transition]:
        """"Target player sacrifices a creature" (CR 701.21a: the player chosen picks one of
        theirs, `_target_player_edict`): aimed at the opponent, a pending `edict:` their urgent
        moves settle (`edicts`); aimed at its controller, when the target may be either player,
        a variant per creature kind of theirs it may sacrifice, and one when it has none."""
        from .graph import other

        found = next((e for e in (_target_player_edict(rule) for rule in rules) if e is not None), None)
        if found is None:
            return [t]
        where, count, either = found
        foe = other(side)
        self.edict_filters[foe] = where
        out = [replace(t, id=f"{t.id}>opponent", label=f"{t.label}, aimed at the opponent",
                       inputs=list(t.inputs), outputs=[*t.outputs, (f"edict:{foe}", const(count))],
                       provenance={**t.provenance, "targetPlayer": "opponent"})]
        if not either:
            return out
        mine = replace(t, id=f"{t.id}>me", label=f"{t.label}, aimed at its controller", inputs=list(t.inputs),
                       outputs=list(t.outputs), provenance={**t.provenance, "targetPlayer": "me"})
        out += self.own_sacrifices(mine, side, name, where, False)
        out.append(replace(mine, id=f"{mine.id}:none", guards=[*mine.guards, Guard(f"creatures:{side}", "<=", const(0))]))
        return out

    def edicts(self) -> None:
        """A creature a player owes to an opponent's "each target player sacrifices a creature"
        (`edict:side`): the player sacrifices it at once, their choice. Mine is read as my weakest
        kind first (the order of the urgent moves). The opponent's is theirs to make: their
        sacrifices are not urgent, each one an answer the search must cover (`AndOrSearch`
        branches over them before anything else). One with no creature owes nothing."""
        for side, where in sorted(self.edict_filters.items()):
            owed = f"edict:{side}"
            self.net.place(owed, "rule", side)
            kinds = sorted(((info.get("power") or 0.0, kind, info) for (q, kind), info in self.net.kinds.items()
                            if q == side), key=lambda item: (item[0], item[1]))
            for _, kind, info in kinds:
                definition = self.definitions.get(side, {}).get(str(info.get("card")))
                if where and definition is not None and not self.kind_accepts(definition, info, where):
                    continue
                for zone in (*IDLE_ZONES, "atk"):
                    self.net.add(Transition(
                        f"{owed}:{kind}{'' if zone == 'bf' else '@' + zone}", "sacrifice", side, kind,
                        f"{side} sacrifices {kind}", urgent=side != "opponent",
                        inputs=[(owed, const(1)), (f"{zone}:{side}:{kind}", const(1)), *_dies(side)],
                        outputs=list(_to_graveyard(side, info)), provenance={"card": kind, "edict": True}))
            self.net.add(Transition(
                f"{owed}:none", "clear", side, None, f"{side} has no creature to sacrifice", urgent=True,
                guards=[Guard(owed, ">=", const(1)), Guard(f"creatures:{side}", "<=", const(0))],
                inputs=[(owed, tokens(owed))]))

    def own_card_sacrifices(self, t: Transition, side: str, name: str, where: Any,
                            exclude_source: bool) -> list[Transition]:
        """`t` sacrificing one noncreature permanent of its controller's ("sacrifice an artifact"):
        one variant per such card of theirs the filter accepts, untapped or tapped. It leaves the
        battlefield, with the counts of its types, for its owner's graveyard (a token: nowhere,
        CR 111.7); none there, no activation."""
        variants = []
        for card, definition in sorted(self.definitions.get(side, {}).items()):
            if _is_type(definition, "Creature") or _is_type(definition, "Instant") or \
                    _is_type(definition, "Sorcery") or exclude_source and card == name or \
                    where and not self._matches(definition, where):
                continue
            counts = [(f"{count}:{side}", const(1)) for card_type, count in (("Artifact", "artifacts"), ("Land", "lands"))
                      if _is_type(definition, card_type)]
            token = card in self.pieces.get(side, set()) or "Token" in str(definition.get("typeLine") or "")
            for zone in ("bf", "tapped"):
                place = f"{zone}:{side}:{card}"
                if place not in self.net.places:
                    continue
                variants.append(Transition(
                    f"{t.id}~{card}{'' if zone == 'bf' else '@' + zone}", t.kind, t.side, t.card,
                    f"{t.label}, sacrificing {card}",
                    inputs=[*t.inputs, (place, const(1)), *counts], reads=list(t.reads), guards=list(t.guards),
                    outputs=[*t.outputs, *([] if token else [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1))])],
                    generic=t.generic, max_fires=t.max_fires, provenance={**t.provenance, "sacrifices": card}))
        return variants

    def own_sacrifices(self, t: Transition, side: str, name: str, where: Any, exclude_source: bool, *,
                       counted: bool = True) -> list[Transition]:
        """`t` sacrificing one creature of its controller's: one variant per creature kind of
        theirs the filter accepts, in any zone it may be sacrificed from (it leaves the battlefield
        and dies). A
        quantity read on the sacrificed creature (`bound:power`, `bound:toughness`) becomes the
        power or toughness of the kind."""
        # the sacrifice's own count arc (the walker's `consumes`) is the sacrificed creature's
        # (`counted`: a cost the walker reads; a kicker's is not)
        own = next((arc for arc in t.inputs if arc[0] in {f"creatures:{side}", f"perms:{side}"}), None) \
            if counted else None
        base_inputs = [arc for arc in t.inputs if arc is not own]
        variants = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            if q != side or kind in UNKNOWN_KINDS:
                continue
            if exclude_source and info.get("card") == name:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if where and definition is not None and not self.kind_accepts(definition, info, where):
                continue
            stats = {"bound:power": power_of(q, kind, info), "bound:toughness": toughness_of(q, kind, info)}
            for zone in SACRIFICE_ZONES:
                variants.append(Transition(
                    f"{t.id}~{kind}{'' if zone == 'bf' else '@' + zone}", t.kind, t.side, t.card,
                    f"{t.label}, sacrificing {kind}",
                    inputs=[*_bind_arcs(base_inputs, stats), (f"{zone}:{q}:{kind}", const(1)), *_dies(q)],
                    reads=list(t.reads), guards=list(t.guards),
                    outputs=[*_bind_arcs(t.outputs, stats), *_to_graveyard(q, info)],
                    generic=t.generic, max_fires=t.max_fires,
                    provenance={**t.provenance, "sacrifices": kind},
                ))
        return variants

    def land_untaps(self, side: str, rule: Mapping[str, Any]) -> list[tuple[str, Expr]]:
        """A spell that untaps up to N lands its controller chooses: N tokens of `untapLands`, each
        spent by `untapLand:side:L` on one tapped land L (no choice made at the cast)."""
        chosen: dict[str, float] = {}
        out: list[tuple[str, Expr]] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping):
                continue
            if effect.get("kind") == "choosePermanents":
                from .walker import _types_in

                where = (effect.get("candidates") or {}).get("where")
                most = effect.get("maximum") or {}
                if "Land" in _types_in(where) and most.get("kind") == "integer":
                    chosen[str(effect.get("id"))] = _number(most.get("value"))
            elif effect.get("kind") == "untapPermanents":
                decision = str((effect.get("objects") or {}).get("decisionId"))
                if decision in chosen:
                    out.append((f"untapLands:{side}", const(chosen[decision])))
                    self.untapped_lands.add(side)
                else:
                    self.net.unclassified["untap:notChosenLands"] += 1
        return out

    def add_land_untaps(self) -> None:
        """Each chosen land untaps (`untapLand:side:L`, one `untapLands` token); `untapLands:side:done`
        drops the tokens left, the choice made. All are chosen as the spell resolves
        (`untaps_at_once`): no token waits for a land tapped later."""
        for side in sorted(self.untapped_lands):
            self.net.add(Transition(
                f"untapLands:{side}:done", "untap", side, None, f"{side} untaps no more lands",
                guards=[Guard(f"untapLands:{side}", ">=", const(1))], resets=[f"untapLands:{side}"],
                provenance={"path": "untapPermanents"}))
            for card, definition in sorted(self.definitions.get(side, {}).items()):
                if _is_type(definition, "Land"):
                    self.net.add(Transition(
                        f"untapLand:{side}:{card}", "untap", side, card, f"{side} untaps {card}",
                        inputs=[(f"untapLands:{side}", const(1)), (f"tapped:{side}:{card}", const(1))],
                        outputs=[(f"bf:{side}:{card}", const(1))],
                        provenance={"card": card, "path": "untapPermanents"},
                    ))

    def untap_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """An ability that untaps a target permanent: one activation per tapped land or creature
        kind of its controller the target's filter accepts, which is ready again."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out: list[Transition] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping) or effect.get("kind") != "untapPermanent":
                continue
            target = effect.get("permanent") or {}
            where = ((decisions.get(str(target.get("id"))) or {}).get("candidates") or {}).get("where")
            names = {str(info.get("card")): kind for (q, kind), info in self.net.kinds.items() if q == side}
            for card, definition in sorted(self.definitions.get(side, {}).items()):
                if not (_is_type(definition, "Land") or card in names) or (where and not self._matches(definition, where)):
                    continue
                kind = names.get(card, card)
                out.append(Transition(
                    f"{base.id}^{kind}", base.kind, base.side, base.card, f"{base.label}, untapping {kind}",
                    inputs=[*base.inputs, (f"tapped:{side}:{kind}", const(1))], reads=list(base.reads),
                    guards=list(base.guards), outputs=[*base.outputs, (f"bf:{side}:{kind}", const(1))],
                    generic=base.generic, max_fires=base.max_fires, provenance={**base.provenance, "untaps": kind},
                ))
            if not out:
                self.net.unclassified["untap:noTarget"] += 1
        return out or [base]

    def _enter_mana(self, side: str, name: str, index: int, added: list[tuple[str | None, Counter[str]]]) -> str:
        """The place of an enter trigger that adds mana of a colour its controller chooses
        (`trig:side:name:enterMana<index>`) and its resolutions, one per colour (CR 106.4: the
        mana stays in the pool until the step ends)."""
        place = f"trig:{side}:{name}:enterMana{index}"
        if place not in self.net.places:
            self.net.place(place, "event", side, "enters (mana)")
            for choice, units in added:
                self.net.add(Transition(
                    f"trigger:{side}:{name}:enterMana{index}:{choice}", "trigger", side, name,
                    f"{name} trigger (enters, adds {choice})", inputs=[(place, const(1))],
                    outputs=[*[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                             (f"mana:{side}", const(sum(units.values())))],
                    provenance={"card": name, "ability": index, "path": f"rules[{index}].effects",
                                "color": choice}))
        return place

    def watch_enters(self) -> None:
        """Every "whenever a <filter> enters" trigger listens (`enter_listeners`) before any move
        is built, so a token a trigger makes fires the triggers read after it too; what enters is
        matched by its card types (`enters_signal`). "Whenever you play a land" listens to lands."""
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") != "triggeredAbility" or _damage_lifegain(rule):
                        continue
                    event = rule.get("event") or {}
                    for item in (event.get("events") if event.get("kind") == "oneOf" else [event]) or []:
                        kind = item.get("kind") if isinstance(item, Mapping) else None
                        if kind not in {"landPlayed", "permanentEntered"}:
                            continue
                        places = self._enter_places(side, name, index, item, rule)
                        if rule.get("triggerZone") == "graveyard":
                            # it works while the card is in its owner's graveyard (CR 113.6k): one token per
                            # copy there
                            self.from_graveyard.update(places.values())
                        where = LAND_FILTER if kind == "landPlayed" else item.get("where")
                        for s, there in places.items():
                            self.enter_listeners[s].append((there, side, name, where))

    def trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        """Enter triggers fold into the card's entering; step and event triggers get a token place
        the control net or the signalling transitions fill, and a transition that resolves it."""
        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        dying = any(isinstance(e, Mapping) and e.get("kind") in LEAVE_EVENTS and
                    (e.get("object") or {}).get("kind") == "self" for e in events or [])
        self._dying = (side, name) if dying else None
        try:
            self._trigger(side, name, index, rule)
        finally:
            self._dying = None
        if dying:
            self.leaving_triggers.append((f"trig:{side}:{name}:{index}", side, name))

    def leaving_kinds(self) -> None:
        """A leave trigger of a card with several creature kinds that reads its own power or
        toughness (`bound:self:...`, "deals damage equal to its power"): its last-known value
        (CR 608.2h) is that of the kind that left. The trigger's place is split per kind
        (`trig:...@kind`, filled by `zone_change_signals`), and each move that resolves it gets a
        variant per kind reading that kind's power and toughness (its body, boosts and counters).
        Run once every kind exists, before `zone_change_signals`."""
        for place, side, name in self.leaving_triggers:
            self._per_leaving_kind(place, side, name)

    def _per_leaving_kind(self, place: str, side: str, name: str) -> None:
        if place not in self.net.places:
            return
        made = [t for t in self.net.transitions.values() if any(p == place for p, _ in t.inputs)]
        stats_places = {"bound:self:power", "bound:self:toughness"}

        def reads(t: Transition) -> bool:
            return any(stats_places & w.places() for _, w in [*t.inputs, *t.outputs]) or \
                any(stats_places & g.rhs.places() for g in t.guards)

        if not any(reads(t) for t in made):
            return
        own = [kind for (q, kind), info in sorted(self.net.kinds.items())
               if q == side and kind not in UNKNOWN_KINDS and info.get("card") == name]
        if len(own) == 1:
            # one kind: the trigger reads it, no split
            info = self.net.kinds[(side, own[0])]
            stats = {"bound:self:power": power_of(side, own[0], info),
                     "bound:self:toughness": toughness_of(side, own[0], info)}
            for t in made:
                t.inputs, t.outputs = _bind_arcs(t.inputs, stats), _bind_arcs(t.outputs, stats)
                t.guards = [replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards]
            return
        kinds = {kind: self.net.place(f"{place}@{kind}", "event", side, self.net.places[place].label) for kind in own}
        for watcher in self.watchers:
            if watcher["place"] == place and watcher["self"]:
                watcher["kinds"] = kinds
        for t in made:
            del self.net.transitions[t.id]
            for kind, split in kinds.items():
                info = self.net.kinds[(side, kind)]
                stats = {"bound:self:power": power_of(side, kind, info),
                         "bound:self:toughness": toughness_of(side, kind, info)}
                self.net.add(replace(
                    t, id=f"{t.id}@{kind}", label=f"{t.label} ({kind})",
                    inputs=[(split if p == place else p, w) for p, w in _bind_arcs(t.inputs, stats)],
                    outputs=_bind_arcs(t.outputs, stats), reads=list(t.reads),
                    guards=[replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards],
                    resets=list(t.resets), transfers=list(t.transfers),
                    provenance={**t.provenance, "left": kind}))

    def _trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        from .graph import other

        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        # an enter trigger's arcs fold into the move that brings the permanent in, which reads
        # them before it is there: what counts the permanent counts it too (`devotion`)
        self._entering = (side, name) if any(
            isinstance(e, Mapping) and e.get("kind") == "enterBattlefield" and (e.get("object") or {}).get("kind") == "self"
            for e in events or []) else None
        arcs = self.effect_arcs(side, name, index)
        self._entering = None
        plan = _event_card_plan(rule)
        if plan is None and any(node.get("kind") == "triggeringCard" for node in _walk_effects(rule.get("effects"))):
            # the card its event names, with effects the per-card resolution does not read
            self.net.unclassified["trigger:eventCard:effects"] += 1
        for item in events or []:
            kind = item.get("kind")
            obj = (item.get("object") or {}).get("kind")
            departure = _attached_departure(item)
            block: tuple[str, Any, bool] | None = None
            if kind == "enterBattlefield" and obj == "self":
                added = _mana_added(rule)
                if len(added) == 1:
                    # mana it adds as it enters (CR 106.4: it stays in the pool until the step ends)
                    units = added[0][1]
                    arcs = (arcs[0], [*arcs[1], *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                                      (f"mana:{side}", const(sum(units.values())))], arcs[2])
                elif added:
                    # one mana of a colour chosen as it resolves: the entering leaves the trigger
                    # waiting (`trig:`, put on the stack before its controller acts, CR 603.3),
                    # and one resolution per colour adds that mana (as an "any colour" mana
                    # ability has one move per colour)
                    arcs = (arcs[0], [*arcs[1], (self._enter_mana(side, name, index, added), const(1))], arcs[2])
                condition = rule.get("condition")
                if condition is None:
                    self.etb[f"{side}:{name}"].append(arcs)
                elif (check := _events_this_turn(condition, side)) is not None:
                    self.etb_if[f"{side}:{name}"].append((arcs, check))
                else:
                    # a condition the net does not read: the trigger may do nothing
                    self.net.unclassified[f"condition:{condition.get('kind')}"] += 1
                    self.etb_if[f"{side}:{name}"].append((arcs, (f"unread:{side}:{name}:{index}", 1.0)))
                continue
            # "whenever a player ...": the Engine says it with the event's own flag (`anyPlayer`)
            player = "anyPlayer" if item.get("anyPlayer") else (item.get("player") or {}).get("kind")
            sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) else [side]
            if kind == "spellCast" and isinstance(item.get("targets"), Mapping):
                # "whenever a player casts a spell that targets only this creature": read on the
                # casts aimed at its kind (`copies_for_each_target`), not as a place
                if _copies_for_each_target(rule) is None:
                    self.net.unclassified["trigger:spellCast:targets"] += 1
                else:
                    self.target_cast_triggers.append((side, name, sides, item, rule))
                continue
            if kind == "stepBegan":
                step = ENGINE_STEPS.get(str(item.get("step")), str(item.get("step")))
                label = f"step:{step}"
            elif kind in {"spellCast", "landPlayed"} or (kind == "permanentEntered"):
                label = None
            elif kind in LEAVE_EVENTS and not item.get("damagedBySourceThisTurn"):
                label = "dies" if kind == "permanentDied" else "leaves the battlefield"
            elif kind in PLAYER_EVENTS:
                label = PLAYER_EVENTS[kind]
                if item.get("opponentOfSourceController"):
                    sides = [other(side)]
            elif kind == "declaredAttacker" and obj == "self":
                label = "attacks"
            elif kind == "combatDamageToPlayer" and (item.get("source") or {}).get("kind") == "self":
                label = "deals combat damage to a player"
            elif kind == "attachedPermanentDied":
                label = "the creature it is attached to dies"
            elif departure is not None:
                label = "the creature it is attached to leaves"
            elif (block := _block_event(item)) is not None and _counterpart_as_player(rule.get("effects")):
                label = "becomes blocked" if block[0] == "blockedBy" else "blocks"
            elif kind == "permanentDealtDamage" and obj == "self" and not item.get("firstTimeEachTurn"):
                label = "is dealt damage"
            elif _destroys_damaged(rule):
                continue  # read as its kind's keyword in combat (`DESTROYS_DAMAGED`)
            elif kind == "sagaChapterReached" and obj == "self":
                chapters = {int(_number(c.get("value"))) for c in item.get("chapters") or [] if isinstance(c, Mapping)}
                label = "chapter " + ", ".join(str(c) for c in sorted(chapters))
            else:
                self.net.unclassified[f"trigger:{kind}"] += 1
                continue
            place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, label or str(kind))
            attached = kind == "attachedPermanentDied" or departure is not None
            per_card = plan is not None and obj != "self" and (attached or kind in LEAVE_EVENTS)
            if per_card:
                # it acts on the card that left: one trigger place per card (`card_trigger`)
                self.card_triggers[place] = {"side": side, "card": name, "index": index, "plan": plan}
            if attached:
                zones = self.attached_zones.setdefault(place, set())
                first = not zones
                if first:
                    self.attached_deaths.append((place, side, name))  # `attached_death_signals`
                zones.update(departure or ("gy",))
                if per_card or not first:
                    continue  # its resolution is per card, or made with the first event read
            places = {s: place for s in sides}
            if kind in {"declaredAttacker", "combatDamageToPlayer"}:
                self.combat_triggers.append((place, side, name, str(kind)))
            elif block is not None:
                self.block_triggers.append((place, side, name, block))
            elif kind in PLAYER_EVENTS:
                for s in sides:
                    self.listeners[f"{kind}:{s}"].append((place, side, name))
            elif kind == "spellCast":
                for s in sides:
                    self.listeners[f"spellCast:{s}"].append((place, side, name))
                if item.get("where"):
                    self.cast_filters[place] = item["where"]  # the spells it watches (`cast_signal`)
            elif kind in {"landPlayed", "permanentEntered"}:
                # listening since `watch_enters` (a graveyard trigger zone, `from_graveyard`, too)
                from .walker import _types_in

                places = self._enter_places(side, name, index, item, rule)
                creature_event = kind != "landPlayed" and "Land" not in _types_in(item.get("where"))
                if place in self.from_graveyard and creature_event and _returns_self_attached(rule):
                    if item.get("anyController"):
                        sides = [side, other(side)]
                    optional = _optional(rule) or any(isinstance(e, Mapping) and e.get("kind") == "optionalEffects"
                                                      for e in rule.get("effects") or [])
                    self.graveyard_entry(place, side, name, index, item.get("where"), sides, optional)
                    continue  # resolved by `graveyard_enter_returns`, once the casts made the attachments
            elif attached:
                pass  # registered above
            elif kind == "permanentDealtDamage":
                self.damage_triggers.append((place, side, name, item))  # `damage_signals`
            elif kind == "sagaChapterReached":
                self.saga_chapters[(side, name)] += [(chapter, place) for chapter in sorted(chapters)]  # `sagas`
            elif kind in LEAVE_EVENTS:
                watched = None if obj == "self" else \
                    ([other(side)] if player in {"opponent", "opponentsOf"} else [side] if player in {"controllerOf", "you"}
                     else [side, other(side)])
                self.watchers.append({"place": place, "side": side, "card": name, "self": obj == "self",
                                      "sides": watched, "where": item.get("where"), "another": bool(item.get("excludeSource")),
                                      "died": kind == "permanentDied"})
                if per_card:
                    continue
            inputs, outputs, picks = arcs
            # an effect on "that creature's controller": the trigger of each player's creature
            # entering (its own place) does it to that player only
            aimed = (self._event_arcs.get(f"ability:{side}:{name}:{index}") or []) if len(set(places.values())) > 1 else []
            whose: dict[str, str] = {}
            for s, there in places.items():
                whose.setdefault(there, s)
            for there, s in whose.items():
                kept = [arc for arc in outputs if not any(arc is a for _, a in aimed)
                        or any(arc is a for o, a in aimed if o == s)]
                self._trigger_moves(side, name, index, rule, item, there, label, (inputs, kept, picks),
                                    "" if there == place else f":{s}")

    def _trigger_moves(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                       place: str, label: str | None, arcs: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                                    list[tuple[Mapping[str, Any], str, str]]],
                       suffix: str = "") -> None:
        """The moves that resolve a trigger waiting on `place`: its effects (a variant per target,
        player and payment), declining it, its condition failing."""
        kind = item.get("kind")
        inputs, outputs, picks = arcs
        t = Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name, f"{name} trigger ({label or kind})",
            inputs=[(place, const(1)), *inputs], outputs=list(outputs),
            provenance={"card": name, "ability": index, "path": f"rules[{index}].event"},
        )
        self.self_pumps(t, side, name, rule)  # "this creature gets +N/+N": on its own kind
        returns = _delayed_return_step(rule)
        if returns is not None:
            # "return it to its owner's hand at the beginning of the next end step": owed
            # until that step comes (`delayed_return_moves`)
            self.delayed_returns.add((side, name, returns))
            t.outputs.append((self.net.place(f"returns:{side}:{name}:{returns}", "rule", side), const(1)))
        counted = _creature_count_guards(rule.get("condition"), side)
        if counted is not None:
            # "if <a player> controls no creatures" (an intervening if, CR 603.4): the trigger
            # resolves only while it holds, and otherwise does nothing
            t.guards += counted[0]
            self.net.add(Transition(
                f"{t.id}:unmet", "trigger", side, name, f"{name} trigger (its condition fails)",
                inputs=[(place, const(1))], guards=counted[1],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].condition"}))
        from .cast_profile import _walk

        attach = [node for node in _walk(rule.get("effects")) if node.get("kind") == "attachPermanent"
                  and (node.get("attachment") or {}).get("kind") == "self"]
        if attach:
            t.outputs += self._attach_request(side, name)  # an Equipment's "attach this to it"
        if attach and kind == "permanentEntered" and (side, name) in self.net.equipment and \
                all((node.get("to") or {}).get("kind") == "observedEventObject" for node in attach):
            self.attach_to_entered(t, place, side, name, index, item.get("where"), _optional(rule))
        if _optional(rule):
            # "you may (pay to) ...": the trigger resolves doing nothing when its controller declines
            self.net.add(Transition(
                f"trigger:{side}:{name}:{index}{suffix}:declined", "trigger", side, name,
                f"{name} trigger declined", inputs=[(place, const(1))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].effects", "declined": True},
            ))
        # mana a trigger adds (CR 106.4: it stays in the pool until the step ends), one
        # transition per colour of an "any colour" choice
        colored = [t] if not (added := _mana_added(rule)) else [Transition(
            f"{t.id}{'' if choice is None else ':' + choice}", t.kind, t.side, t.card, t.label,
            inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
            outputs=[*t.outputs, *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                     (f"mana:{side}", const(sum(units.values())))],
            provenance=dict(t.provenance)) for choice, units in added]
        amount = EVENT_AMOUNTS.get(str(kind))
        for one in colored:
            for transition in self.expand_picks(one, picks):
                for aimed in self.player_variants(transition, side, name):
                    for countered in self.counter_variants(aimed, side, rule):
                        self.net.add(self._event_amount(countered, place, amount))

    def _enter_places(self, side: str, name: str, index: int, item: Mapping[str, Any],
                      rule: Mapping[str, Any]) -> dict[str, str]:
        """"Whenever a creature (a land, a <filter>) enters": the players whose permanents entering
        it watches, each with the trigger place it feeds. Under anyone's control (`anyController`,
        or a graveyard trigger's) both players; a trigger whose effect is on "that creature's
        controller" has a place per player (`{place}:{player}` for the other one), so each does
        its effect to the right player."""
        from .graph import other

        player = (item.get("player") or {}).get("kind")
        graveyard = rule.get("triggerZone") == "graveyard"
        sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
            [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) or \
            graveyard and item.get("anyController") else [side]
        place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, str(item.get("kind")))
        split = len(sides) > 1 and _on_event_controller(rule.get("effects"))
        return {s: place if s == side or not split else
                self.net.place(f"{place}:{s}", "event", side, f"{item.get('kind')} ({s})") for s in sides}

    # -- statics: four families

    def classify_statics(self) -> None:
        """Sort every static modifier; permissions and prohibitions become places the source's
        entering fills; reducers and taxes become arc terms; timing adds a flash cast."""
        from .graph import other

        self.reducers: dict[str, list[tuple[Any, tuple[float, str, bool]]]] = defaultdict(list)
        self.flash: dict[str, list[tuple[Any, str]]] = defaultdict(list)
        self.prohibited: dict[str, list[str]] = defaultdict(list)
        self.attached_prohibitions: list[tuple[str, str]] = []
        """(side, Aura) of each "enchanted creature's activated abilities can't be activated"."""
        self.attack_filters: dict[str, Any] = {}
        """Per `prohibit:attack:` place: the creatures it keeps from attacking (None: every one)."""
        self.attack_taxes: dict[str, list[tuple[float, str]]] = defaultdict(list)
        """Per attacking player: (mana per attacker, source card's `side:name`) of each attack tax."""
        self.permissions: dict[str, str] = {}
        self.attached: dict[str, dict[str, Any]] = {}
        self.life_gain_plus: list[tuple[str, str, str, float]] = []
        self.anthem_others: list[tuple[str, str, float, float, tuple[str, ...]]] = []
        """(side, card, +X, +Y, its battlefield places): "other <filter> you control get +X/+Y"
        reaching the card's own copies."""
        """(player whose gains grow, side, card, amount): "you gain that much plus N instead"."""
        self.attach_arcs: dict[tuple[str, str], list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                          list[tuple[str, Expr]]]]] = defaultdict(list)
        """Per Aura, the arcs of each attachment its cast makes: (kind, inputs, reads, outputs)."""
        self.activation_conditions: list[tuple[str, str, int, Mapping[str, Any]]] = []
        """Per side and Aura: the power and keywords it gives the creature it enchants."""
        self.count_filters: dict[str, tuple[tuple[str, ...], Any]] = {}
        """`counted:i` -> the sides and filter of the permanents a count bonus counts."""
        self.count_bonuses_of: list[tuple[str, str, str, str, float, float]] = []
        """(counted place, "self" or "attached", side, card, power, toughness per permanent)."""
        self.gy_exile: set[str] = set()
        self.gated_grants: list[tuple[str, str, tuple[str, ...], tuple[Guard, Guard]]] = []
        """(side, card, keywords, gate): combat keywords a static gives its own creature while its
        condition holds (`conditional_grants`)."""
        self.counter_plus: dict[str, float] = {}
        """Per player, how many more counters each placement on their permanents gets per copy of
        a replacement static ("that many plus one"); `ctrPlus:<player>` counts it in play."""
        """The sides whose cards go to exile instead of their graveyard while a source stays."""
        for at, (side, name, rule) in enumerate(self.statics):
            gate = self._static_gate(side, rule.get("condition"))
            presence = [] if gate else self.net.cards[f"{side}:{name}"]["presence"]
            if gate:
                own = tuple(GRANTED.get(str(m.get("keyword")), str(m.get("keyword")))
                            for m in rule.get("modifiers") or [] if _own_grant(m))
                if own:
                    self.gated_grants.append((side, name, own, gate))
            here = f"bf:{side}:{name}"
            for modifier in rule.get("modifiers") or []:
                if not isinstance(modifier, Mapping):
                    continue
                kind = str(modifier.get("kind", ""))
                player = (modifier.get("player") or modifier.get("players") or {})
                player_kind = player.get("kind") if isinstance(player, Mapping) else None
                targets = [other(side)] if player_kind in {"opponent", "opponentsOf"} else \
                    [side, other(side)] if player_kind == "eachPlayer" else [side]
                if kind in PERMISSIONS:
                    self.net.families[f"permission:{kind}"] += 1
                    if kind == "additionalLandPlay":
                        amount = self.quantity(modifier.get("count"), side)
                        presence += [(f"extraLand:{side}", amount), (f"landDrops:{side}", amount)]
                    elif kind == "noMaximumHandSize":
                        presence.append((f"noMaxHand:{side}", const(1)))
                    elif kind == "playLandsFromGraveyard":
                        place = self.net.place(f"perm:{side}:landsFromGraveyard", "permission", side,
                                               conserved=False)
                        self.permissions[f"landsFromGraveyard:{side}"] = place
                        presence.append((place, const(1)))
                    else:
                        self.net.unclassified[f"permission:{kind}:noArc"] += 1
                elif kind == "prohibitActivation" and _object_sources(modifier) is not None:
                    # "its activated abilities can't be activated": the abilities of an object, not
                    # every activation of a player. An Aura's enchanted creature: a guard on that
                    # creature's own activations (`attached_activation_prohibitions`); another
                    # object is not read
                    if _object_sources(modifier) == "attachedPermanent":
                        self.net.families[f"prohibition:{kind}:attached"] += 1
                        self.attached_prohibitions.append((side, name))
                    else:
                        self.net.unclassified[f"prohibition:{kind}:{_object_sources(modifier)}"] += 1
                elif kind in PROHIBITIONS:
                    self.net.families[f"prohibition:{kind}"] += 1
                    scope = PROHIBITIONS[kind]
                    if kind == "prohibitPlayerAction" and modifier.get("action") == "gainLife":
                        scope = "gainLife"  # "players can't gain life" (`life_gain_prohibited`)
                    caused = modifier.get("causedBy") or {}
                    # a trigger suppression with no player named stops every player's triggers
                    for s in (targets if player_kind else [side, other(side)] if scope == "trigger" else [other(side)]):
                        place = self.net.place(f"prohibit:{scope}:{s}:{name}", "prohibition", s, conserved=False)
                        self.prohibited[f"{scope}:{s}"].append(place)
                        presence.append((place, const(1)))
                        if scope == "trigger" and isinstance(caused, Mapping) and caused.get("kind") == "enterBattlefield":
                            self.enter_suppressions.append(
                                (place, s, side, name, (caused.get("object") or {}).get("where")))
                        if scope == "attack":
                            objects = modifier.get("objects") or {}
                            self.attack_filters[place] = objects.get("where") if isinstance(objects, Mapping) else None
                elif kind == "attackTax":
                    # each creature attacking the source's controller costs its controller this much
                    # (CR 508.1h): a generic cost on its attack, not on any spell
                    self.net.families[f"cost:{kind}"] += 1
                    raw = modifier.get("amount")
                    k = (self.quantity(raw, side).constant() or 1.0) if raw is not None else 1.0
                    self.attack_taxes[other(side)].append((k, f"{side}:{name}"))
                elif kind in COSTS:
                    self.net.families[f"cost:{kind}"] += 1
                    if COSTS[kind] == "reducer":
                        raw = modifier.get("amount")
                        per = self.quantity(raw, side) if raw is not None else const(1)
                        where = modifier.get("where") or ({"kind": "self", "name": name}
                                                          if kind == "reduceOwnGenericCastingCost" else None)
                        if kind == "reduceOwnGenericCastingCost" and per.constant() is None:
                            # affinity-like: the reduction counts what the side has
                            for coef, place, _ in getattr(per, "terms", ()):
                                self.reducers[side].append((where, (-coef, place, False)))
                        else:
                            k = per.constant() or 1.0
                            owner = side if kind == "reduceOwnGenericCastingCost" else side
                            self.reducers[owner].append((where, (-k, here, False)))
                    else:
                        raw = modifier.get("amount")
                        k = (self.quantity(raw, side).constant() or 1.0) if raw is not None else 1.0
                        for s in targets if player_kind else [other(side), side]:
                            if kind == "increaseOwnCastingCost" and s != side:
                                continue
                            self.reducers[s].append((modifier.get("where"), (k, here, True)))
                elif kind in TIMING:
                    self.net.families[f"timing:{kind}"] += 1
                    if kind in {"grantFlashCasting", "castAsThoughFlash"}:
                        place = self.net.place(f"perm:{side}:flash:{name}", "permission", side, conserved=False)
                        self.flash[side].append((modifier.get("where"), place))
                        presence.append((place, const(1)))
                    elif kind == "castOnlyAtSorceryTiming":
                        for s in targets if player_kind else [other(side)]:
                            place = self.net.place(f"prohibit:instant:{s}:{name}", "prohibition", s,
                                                   conserved=False)
                            self.prohibited[f"instant:{s}"].append(place)
                            presence.append((place, const(1)))
                elif _smaller_cant_block(modifier):
                    # "creatures with power less than this creature's can't block it": a guard on
                    # each block of it (`power_block_restrictions`)
                    self.net.families["block:smallerPower"] += 1
                    self.smaller_cant_block.add((side, name))
                elif _blocks_only_flyers(modifier) and (modifier.get("blockers") or {}).get("kind") in \
                        {"self", "attachedPermanent"}:
                    # "can block only creatures with flying": a keyword of the kind (`_keywords`),
                    # or of the creature an Aura enchants
                    self.net.families["block:onlyFlyers"] += 1
                    if (modifier.get("blockers") or {}).get("kind") == "attachedPermanent":
                        self.attached.setdefault(f"{side}:{name}", {"power": 0.0, "toughness": 0.0, "keywords": set()})[
                            "keywords"].add(BLOCKS_ONLY_FLYERS)
                elif kind == "grantKeyword" and _counter_grant(modifier) and \
                        str(modifier.get("keyword")) in COMBAT_KEYWORDS:
                    # "each creature you control with a +1/+1 counter on it has ...": read in
                    # combat, from its kind's counters (`ctr`) while the source is there
                    self.net.families["grant:withCounter"] += 1
                    self.net.counter_grants[side].append((str(modifier.get("keyword")), name))
                elif kind == "grantKeyword" and str(modifier.get("keyword")) in UNTARGETABLE and \
                        (modifier.get("objects") or {}).get("kind") in {"permanents", "union"}:
                    # "other creatures you control have hexproof": a target move on one of them waits
                    # until the source leaves (`untargetable_targets`)
                    self.net.families["grant:untargetable"] += 1
                    place = self.net.place(f"untargetable:{side}:{name}:{at}", "prohibition", side, conserved=False)
                    presence.append((place, const(1)))
                    objects = modifier["objects"]
                    for selector in objects.get("selectors") or [] if objects.get("kind") == "union" else [objects]:
                        if not isinstance(selector, Mapping) or selector.get("kind") != "permanents":
                            continue
                        controller = (selector.get("controller") or {}).get("kind")
                        for q in [side] if controller in {"controllerOf", "you"} else \
                                [other(side)] if controller in {"opponentsOf", "opponent"} else [side, other(side)]:
                            self.untargetable.append((q, place, selector.get("where"),
                                                      name if selector.get("excludeSource") else None))
                elif (modifier.get("objects") or {}).get("kind") == "attachedPermanent" and \
                        kind in {*CONTINUOUS, "grantKeyword"}:
                    # an Aura's bonus goes to the creature it enchants (`attach_variants`), not to all
                    self.net.families[f"attached:{kind}"] += 1
                    attached = self.attached.setdefault(f"{side}:{name}",
                                                        {"power": 0.0, "toughness": 0.0, "keywords": set()})
                    power, toughness = modifier.get("power"), modifier.get("toughness")
                    if kind in CONTINUOUS and self._count_bonus(side, name, modifier, "attached"):
                        attached["counted"] = True
                    if kind in CONTINUOUS and isinstance(power, Mapping) and power.get("kind") == "integer":
                        attached["power"] += _number(power.get("value"))
                    if kind in CONTINUOUS and isinstance(toughness, Mapping) and toughness.get("kind") == "integer":
                        attached["toughness"] += _number(toughness.get("value"))
                    elif kind == "grantKeyword":
                        keyword = GRANTED.get(str(modifier.get("keyword")), str(modifier.get("keyword")))
                        if keyword in COMBAT_KEYWORDS:
                            attached["keywords"].add(keyword)
                elif gate and _own_grant(modifier):
                    # "this has flying as long as ...": its kind moves to the kind with the keyword
                    # while the condition holds (`conditional_grants`)
                    self.net.families["grant:selfConditional"] += 1
                elif gate and kind in CONTINUOUS and (modifier.get("objects") or {}).get("kind") == "self" and \
                        all((modifier.get(key) or {"kind": "integer"}).get("kind") == "integer"
                            for key in ("power", "toughness")) and (side, name) in self.net.kinds:
                    # "this gets +N/+N as long as ...": a lasting bonus of its own kind while the
                    # condition holds (`_gated_static`); a kind derived from it reads it (`power_of`)
                    self.net.families["pump:selfConditional"] += 1
                    presence += [(place, carried_const(_number((modifier.get(key) or {}).get("value"))))
                                 for place, key in ((f"boost:{side}:{name}", "power"), (f"tough:{side}:{name}", "toughness"))
                                 if _number((modifier.get(key) or {}).get("value"))]
                elif kind == "replaceDamage" and self._damage_shield(side, name, modifier, presence):
                    self.net.families["replaceDamage:prevent"] += 1
                elif kind == "replaceEventQuantity" and self._counter_plus(side, modifier, presence):
                    self.net.families["replace:counterPlacement"] += 1
                elif kind == "replaceGraveyardDestination" and (modifier.get("to") or {}).get("kind") == "exile":
                    # a card that would go to these graveyards goes to exile instead, while the
                    # source stays (CR 614.1a): an urgent move from the graveyard to exile
                    owners = (modifier.get("graveyardOwners") or {}).get("kind")
                    for q in [other(side)] if owners in {"opponent", "opponentsOf"} else \
                            [side] if owners in {"you", "controllerOf"} else [side, other(side)]:
                        place = self.net.place(f"gyExile:{q}", "rule", q, conserved=False)
                        presence.append((place, const(1)))
                        self.gy_exile.add(q)
                elif kind in CONTINUOUS and (modifier.get("objects") or {}).get("kind") == "self" and \
                        self._count_bonus(side, name, modifier, "self"):
                    self.net.families["count:self"] += 1
                elif kind in CONTINUOUS:
                    power = modifier.get("power")
                    if isinstance(power, Mapping) and power.get("kind") == "integer":
                        objects = modifier.get("objects") or {}
                        if objects.get("kind") != "self":
                            filtered = self._filtered_anthem(side, name, modifier)
                            presence += filtered if filtered is not None else \
                                [(f"anthem:{side}", const(float(power.get("value") or 0)))]
                elif kind == "replaceLifeGain" and self._life_gain_plus(side, name, modifier):
                    self.net.families["replace:lifeGain"] += 1
                else:
                    self.net.unclassified[f"modifier:{kind}"] += 1
            if gate:
                self._gated_static(side, name, at, gate, presence)

    def _life_gate(self, side: str, condition: Any) -> tuple[Guard, Guard] | None:
        """A static's own condition on a player's life ("as long as you have at least N life",
        "N more life than you started with", CR 611.3a: it applies only while that holds), as the
        guards that hold while it does and while it does not. None without a condition, or one
        the net does not read (the static then always applies)."""
        from .graph import other

        if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
            return None
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if right.get("kind") != "integer" or op not in {">=", ">", "<=", "<"}:
            return None
        start = left.get("kind") == "subtract" and (left.get("right") or {}).get("kind") == "startingLifeTotal"
        life = left.get("left") or {} if start else left
        if life.get("kind") != "lifeTotal" or start and (left.get("right") or {}).get("player") != life.get("player"):
            return None
        player = (life.get("player") or {}).get("kind")
        if player not in {"controllerOf", "opponentsOf"}:
            return None
        q = side if player == "controllerOf" else other(side)
        # life = startLife + lifeGained - lifeLost: the condition is a bound on what was gained
        terms = ((-1.0, f"startLife:{q}", False), (1.0, f"lifeLost:{q}", False),
                 *(((1.0, self.net.place(f"startTotal:{q}", "rule", q, conserved=False), False),) if start else ()))
        n = _number(right.get("value")) + (1 if op == ">" else -1 if op == "<" else 0)
        gained = f"lifeGained:{q}"
        if op in {">=", ">"}:
            return (Guard(gained, ">=", Lin(n, terms, floor=-1e9)), Guard(gained, "<=", Lin(n - 1, terms, floor=-1e9)))
        return (Guard(gained, "<=", Lin(n, terms, floor=-1e9)), Guard(gained, ">=", Lin(n + 1, terms, floor=-1e9)))

    def _static_gate(self, side: str, condition: Any) -> tuple[Guard, Guard] | None:
        """A static's own condition the net reads (CR 611.3a: it applies only while that holds),
        as the guards that hold while it does and while it does not: a player's life
        (`_life_gate`), the life a player lost this turn ("as long as you've lost life this
        turn": `lifeLost` less `lostAtTurn`), the card types among the cards in a player's
        graveyard (delirium: `gyTypes`, `graveyard_types`). None otherwise (the static then
        always applies)."""
        from .graph import other

        life = self._life_gate(side, condition)
        if life is not None or not isinstance(condition, Mapping) or condition.get("kind") != "compare":
            return life
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if right.get("kind") != "integer" or op not in {">=", ">"}:
            return None
        n = _number(right.get("value")) + (1 if op == ">" else 0)
        player = (left.get("player") or (left.get("zone") or {}).get("player") or {}).get("kind")
        if player not in {"controllerOf", "you", "opponentsOf", "opponent"}:
            return None
        q = side if player in {"controllerOf", "you"} else other(side)
        if left.get("kind") == "lifeLostThisTurn" or left.get("kind") == "countEventsThisTurn" and \
                left.get("event") == "lifeLost" and left.get("measure") == "amount" and not left.get("where"):
            since = ((1.0, f"lostAtTurn:{q}", False),)
            return (Guard(f"lifeLost:{q}", ">=", Lin(n, since, floor=-1e9)),
                    Guard(f"lifeLost:{q}", "<=", Lin(n - 1, since, floor=-1e9)))
        if left.get("kind") == "countDistinctCardTypes" and (left.get("zone") or {}).get("kind") == "graveyard" \
                and not left.get("where"):
            self.graveyard_type_counts.add(q)
            count = self.net.place(f"gyTypes:{q}", "rule", q, conserved=False)
            return Guard(count, ">=", const(n)), Guard(count, "<=", const(n - 1))
        return None

    def _gated_static(self, side: str, name: str, at: int, gate: tuple[Guard, Guard],
                      arcs: list[tuple[str, Expr]]) -> None:
        """What a static with a condition (`_static_gate`) adds (`arcs`) comes and goes with it:
        its source's presence counts the copies there (`static:`), an urgent move adds the arcs
        to a copy while the condition holds (`on:` counts those), and another takes them back
        once it fails. Arcs that read the marking stay with the presence (always on)."""
        card = self.net.cards[f"{side}:{name}"]
        if not arcs:
            return
        if any(weight.constant() is None for _, weight in arcs):
            self.net.unclassified["staticCondition:weightNotConstant"] += 1
            card["presence"] += arcs
            return
        here = self.net.place(f"static:{side}:{name}:{at}", "rule", side, conserved=False)
        on = self.net.place(f"on:{side}:{name}:{at}", "rule", side, conserved=False)
        holds, fails = gate
        card["presence"].append((here, const(1)))
        card.setdefault("gated", []).append((on, holds, arcs))
        self.net.add(Transition(
            f"{on}:holds", "static", side, name, f"{name}'s condition holds", urgent=True,
            guards=[holds, Guard(on, "<=", Lin(-1.0, ((1.0, here, False),), floor=-1e9))],
            outputs=[(on, const(1)), *arcs], provenance={"card": name, "path": "staticAbility.condition"}))
        self.net.add(Transition(
            f"{on}:fails", "static", side, name, f"{name}'s condition no longer holds", urgent=True,
            guards=[fails], inputs=[(on, const(1)), *arcs],
            provenance={"card": name, "path": "staticAbility.condition"}))

    def _damage_shield(self, side: str, name: str, modifier: Mapping[str, Any], presence: list[Any]) -> bool:
        """"If a source an opponent controls would deal damage to you, prevent N of that damage"
        (`replaceDamage` with a `prevent` replacement of a constant amount, to players): a place
        its source's presence fills with N per protected player, which every damage arc from the
        sources it names to that player subtracts (`shielded`). False when unread."""
        from .graph import other

        event = modifier.get("event") or {}
        replacement = modifier.get("replacement") or {}
        amount = replacement.get("amount") or {}
        recipients = event.get("recipients") or []
        if replacement.get("kind") != "prevent" or amount.get("kind") != "integer" or \
                event.get("damage") not in {"any", "combat"} or not recipients:
            return False
        protected: list[str] = []
        for recipient in recipients:
            player = recipient.get("player") or {} if isinstance(recipient, Mapping) else {}
            if not isinstance(recipient, Mapping) or recipient.get("kind") != "player" or \
                    player.get("kind") not in {"controllerOf", "opponentsOf"}:
                return False
            protected.append(side if player.get("kind") == "controllerOf" else other(side))
        source = event.get("source") or {}
        controller = (source.get("controller") or {}).get("kind")
        if source and (source.get("kind") != "objects" or controller not in {None, "opponentsOf"}):
            return False
        for q in protected:
            for s in [other(q)] if controller == "opponentsOf" else [q, other(q)]:
                place = self.net.place(f"prevent:{q}:{s}:{name}", "rule", q, conserved=False)
                self.net.shields[(q, s)].append((place, event.get("damage") == "combat"))
                presence.append((place, const(_number(amount.get("value")))))
        return True

    def _counter_plus(self, side: str, modifier: Mapping[str, Any], presence: list[Any]) -> bool:
        """"If one or more counters would be put on a creature you control, that many plus N are
        put on it instead" (`replaceEventQuantity` of a `counterPlacement` on permanents, adding a
        constant): while its source is there, `ctrPlus:<player>` holds N (`counter_variants`).
        False when unread (on players, or another quantity)."""
        from .graph import other

        event = modifier.get("event") or {}
        quantity = modifier.get("quantity") or {}
        right = quantity.get("right") or {}
        player = (event.get("player") or {}).get("kind")
        if event.get("kind") != "counterPlacement" or event.get("recipientKind") != "permanent" or \
                quantity.get("kind") != "add" or (quantity.get("left") or {}).get("kind") != "eventQuantity" or \
                right.get("kind") != "integer" or player not in {"controllerOf", "opponentsOf"}:
            return False
        q = side if player == "controllerOf" else other(side)
        extra = _number(right.get("value"))
        presence.append((self.net.place(f"ctrPlus:{q}", "rule", q, conserved=False), const(extra)))
        self.counter_plus[q] = extra
        return True

    def _plus_cases(self, sides: Sequence[str]) -> list[tuple[str, dict[str, float], list[Guard]]]:
        """The counter bonuses a placement on these sides' permanents may get (`counter_plus`):
        one case per number of replacement copies in play (0 to 2) on each side that has one, as
        (id suffix, extra counters per side, guards on `ctrPlus`)."""
        cases: list[tuple[str, dict[str, float], list[Guard]]] = [("", {}, [])]
        for q in sides:
            step = self.counter_plus.get(q)
            if not step:
                continue
            cases = [(f"{suffix}{'' if not k else f'+ctr{q}{k}'}", {**extra, q: step * k},
                      [*guards, Guard(f"ctrPlus:{q}", ">=", const(step * k)),
                       Guard(f"ctrPlus:{q}", "<=", const(step * k))])
                     for suffix, extra, guards in cases for k in range(3)]
        return cases

    def _count_bonus(self, side: str, name: str, modifier: Mapping[str, Any], target: str) -> bool:
        """+X/+X for each permanent a filter accepts ("for each Aura on the battlefield", "for
        each enchantment you control", `k * count`), on itself or on the creature it enchants:
        kept for `count_bonuses`. The count reads every player's permanents (`allPlayers`) or its
        controller's. The affected creature left out of the count (`excludeAffectedObject`) is
        not told apart: it counts only when it matches the filter itself."""
        parsed = [_counted(modifier.get(key)) for key in ("power", "toughness")]
        counts = [count for _, count in (p for p in parsed if p is not None)]
        if any(p is None for p in parsed) or any(c != counts[0] for c in counts):
            return False
        count = counts[0]
        player = count.get("player") or {}
        if count.get("kind") in {"countOpponentCounters", "countPlayerCounters"}:
            # a player's poison counters: the count reads their place
            from .graph import other

            whose = side if player.get("kind") in {"controllerOf", "you"} else other(side)
            poisoned = other(whose) if count.get("kind") == "countOpponentCounters" else whose
            place = self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
            self.count_filters[place] = ((), {"poison": poisoned})
            self.count_bonuses_of.append((place, target, side, name, parsed[0][0], parsed[1][0]))  # type: ignore[index]
            return True
        if count.get("allPlayers"):
            sides: tuple[str, ...] = tuple(self.net.players)
        elif not player or (player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"):
            sides = (side,)
        else:
            return False
        key = json.dumps([sides, count.get("where")], sort_keys=True)
        place = next((p for p, f in self.count_filters.items() if json.dumps([f[0], f[1]], sort_keys=True) == key),
                     None) or self.net.place(f"counted:{len(self.count_filters)}", "rule", None, conserved=False)
        self.count_filters[place] = (sides, count.get("where"))
        self.count_bonuses_of.append((place, target, side, name, parsed[0][0], parsed[1][0]))  # type: ignore[index]
        return True

    def count_bonuses(self) -> None:
        """The bonus a count static gives follows its count: `counted:i` holds the count the
        bonuses were brought to, and an urgent move brings them one step up or down while it
        differs from the permanents the filter accepts on the battlefield (the kinds' zones for a
        creature card). A creature's own count static adds to its kind's `boost` and `tough`
        (kept while none is out, so one that enters has it); an Aura's adds per Aura on the kinds
        it enchants (`enchants`), and its cast gives the count at once (`attach_variants`)."""
        for place, (sides, where) in sorted(self.count_filters.items()):
            terms: list[tuple[float, str, bool]] = []
            if isinstance(where, Mapping) and set(where) == {"poison"}:
                terms.append((1.0, f"poison:{where['poison']}", False))
            for q in sides:
                for card, definition in sorted(self.definitions.get(q, {}).items()):
                    if not self._matches(definition, where):
                        continue
                    kinds = [k for (s, k), info in self.net.kinds.items() if s == q and str(info.get("card") or k) == card]
                    zones = [f"{z}:{q}:{k}" for k in kinds for z in BATTLEFIELD_ZONES] if kinds else [f"bf:{q}:{card}"]
                    terms += [(1.0, z, False) for z in zones if z in self.net.places]
            self.net.counted[place] = Lin(0.0, tuple(terms))
            unit: list[tuple[str, Lin]] = []
            for counted, target, side, name, power, toughness in self.count_bonuses_of:
                if counted != place:
                    continue
                if target == "self":
                    for (q, kind), info in sorted(self.net.kinds.items()):
                        if q == side and str(info.get("card") or kind) == name and not info.get("parents"):
                            unit += [(f"boost:{q}:{kind}", carried_const(power)), (f"tough:{q}:{kind}", carried_const(toughness))]
                            self.net.count_unborn += [(place, f"{q}:{kind}", f"boost:{q}:{kind}", power),
                                                      (place, f"{q}:{kind}", f"tough:{q}:{kind}", toughness)]
                    continue
                for enchants in sorted(p for p in self.net.places if p.startswith(f"enchants:{side}:{name}:")):
                    q, kind = enchants.split(":", 4)[3:]
                    unit += [(f"boost:{q}:{kind}", Lin(0.0, ((power, enchants, False),), floor=-1e9)),
                             (f"tough:{q}:{kind}", Lin(0.0, ((toughness, enchants, False),), floor=-1e9))]
            if not unit or not terms:
                continue
            down: list[tuple[str, Expr]] = [(p, Lin(-w.const, tuple((-c, x, h) for c, x, h in w.terms), floor=-1e9))
                                            for p, w in unit]
            card = next(n for c, _, _, n, _, _ in self.count_bonuses_of if c == place)
            self.net.add(Transition(f"{place}:up", "count", None, card, f"{card}'s count goes up", urgent=True,
                                    guards=[Guard(place, "<=", Lin(-1.0, tuple(terms), floor=-1e9))],
                                    outputs=[(place, const(1)), *[(p, w) for p, w in unit]]))
            self.net.add(Transition(f"{place}:down", "count", None, card, f"{card}'s count goes down", urgent=True,
                                    guards=[Guard(place, ">=", Lin(1.0, tuple(terms)))],
                                    inputs=[(place, const(1))], outputs=down))

    def _filtered_anthem(self, side: str, name: str, modifier: Mapping[str, Any]) -> list[tuple[str, Expr]] | None:
        """+X/+Y to the creatures of its controller that a filter accepts ("other Vampires you
        control get +1/+1"): the lasting bonus of each creature kind of that side the filter
        accepts, the source's own kind left out for "other" (CR 613.4c). None (the side-wide
        anthem) when the modifier has no filter or reaches another player's creatures."""
        objects = modifier.get("objects") or {}
        where, another = objects.get("where"), bool(objects.get("excludeSource"))
        controller = objects.get("controller") or {}
        if objects.get("kind") != "permanents" or not (where or another) or \
                controller.get("kind") != "controllerOf" or (controller.get("object") or {}).get("kind") != "self":
            return None
        values = [modifier.get(key) or {} for key in ("power", "toughness")]
        if any(not isinstance(v, Mapping) or v.get("kind") != "integer" for v in values):
            return None
        power, toughness = (_number(v.get("value")) for v in values)
        # "creatures you control get +X/+Y": every creature of the side, an unlisted card or token
        # included (`UNKNOWN_KINDS`: a token made this turn), whatever its card
        every = not another and where == {"kind": "cardTypeContains", "value": "Creature"}
        accepted: dict[str, Mapping[str, Any]] = {}
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q == side and every and kind in UNKNOWN_KINDS:
                accepted[kind] = info
                continue
            if q != side or kind in UNKNOWN_KINDS or definition is None or another and info.get("card") == name or \
                    where and not self.kind_accepts(definition, info, where):
                continue
            accepted[kind] = info
        arcs: list[tuple[str, Expr]] = []
        for kind, kept in accepted.items():
            if any(parent in accepted for parent in lineage(kind, kept)[1:]):
                continue  # a derived kind reads its parents' lasting bonus (`power_of`): not twice
            arcs += [(place, carried_const(amount)) for place, amount in
                     ((f"boost:{side}:{kind}", power), (f"tough:{side}:{kind}", toughness)) if amount]
        own = self.definitions.get(side, {}).get(name)
        if another and (side, name) in self.net.kinds and own is not None and \
                (not where or self.kind_accepts(own, self.net.kinds[(side, name)], where)):
            # "other ... you control": each copy gives the others; one entering gets it from a copy
            # already there (read before it enters), and `anthems_leave` takes it back
            zones = tuple(f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES)
            self.anthem_others.append((side, name, power, toughness, zones))
            arcs += [(place, Least(const(amount), Lin(0.0, tuple((amount, z, False) for z in zones))))
                     for place, amount in ((f"boost:{side}:{name}", power), (f"tough:{side}:{name}", toughness))
                     if amount > 0]
        return arcs

    def _matches(self, definition: Mapping[str, Any], where: Any) -> bool:
        from .cast_profile import matches

        if isinstance(where, Mapping) and where.get("kind") == "self":
            return str(definition.get("name", "")) == where.get("name")
        return matches(definition, where if isinstance(where, Mapping) else None)

    def kind_accepts(self, definition: Mapping[str, Any] | None, info: Mapping[str, Any], where: Any) -> bool:
        """A filter on a creature kind of the lattice: its card's tests read on the card, its
        keyword tests on the kind's own keywords (a derived kind has those it gained). Every kind
        that satisfies the filter is accepted, the base kind and each kind derived from it."""
        return definition is not None and _kind_matches(definition, info["keywords"], where, self._matches)

    def kind_colors(self) -> None:
        """Each creature kind's colours (`colors`, mana letters), read from its card's mana cost
        (`card_colors`), for protection in blocks (`_can_block`). A token, or a kind whose card no
        list defines, reads as colourless: it may block (the net claims no win it can't see)."""
        from .cast_profile import card_colors

        for (q, kind), info in self.net.kinds.items():
            if info.get("colorsSet") is not None:
                info["colors"] = info["colorsSet"]  # an effect set its colours (`_blank_kind`)
                continue
            card = str(info.get("card") or kind)
            definition = None if info.get("token") or kind in UNKNOWN_KINDS else \
                self.definitions.get(q, {}).get(card) or \
                next((d.get(card) for d in self.definitions.values() if d.get(card)), None)
            info["colors"] = frozenset(card_colors(definition)) if definition else frozenset()

    def build(self) -> PetriNet:
        """Order: card places, statics (they change casts), triggers and abilities, casts, control."""
        for side in ("me", "opponent"):
            for name in self.definitions[side]:
                self.card_places(side, name)
                definition = self.definitions[side][name]
                self.net.cards[f"{side}:{name}"] = {"presence": [], "power": _power(definition),
                                                    "creature": _is_type(definition, "Creature"),
                                                    "land": _is_type(definition, "Land"),
                                                    "rules": [r for r in definition.get("rules") or []
                                                              if isinstance(r, Mapping)]}
                if _is_type(definition, "Creature") and not _split_faces(definition) and \
                        name not in self.borrowed[side]:  # its faces are the kinds; a borrowed card has none
                    register_kind(self.net, side, name, power=_power(definition) if _x_entering(definition)
                                  else _entering_power(definition),
                                  toughness=_toughness(definition), keywords=_keywords(definition))
                    if definition.get("transformedFrom"):
                        self.net.kinds[(side, name)]["card"] = str(definition["transformedFrom"])  # dies as its card
                    elif name in self.pieces[side] or definition.get("isToken") or \
                            "Token" in str(definition.get("typeLine") or "").split():
                        # a token: no card goes to a zone, and it ceases to exist there (CR 111.7)
                        self.net.kinds[(side, name)].update(cardCopy=False, token=True)
                    elif name in self.faces[side]:
                        self.net.kinds[(side, name)]["card"] = self.faces[side][name]  # a face dies as its card
                elif (animation := _animation(definition)) is not None and name not in self.borrowed[side]:
                    # a land (or artifact) that becomes a creature until end of turn: a kind of its
                    # own, the permanent again in cleanup (`base`)
                    _, power, toughness, keywords = animation
                    creature = register_kind(self.net, side, name + ANIMATED, power=power, toughness=toughness,
                                             keywords=keywords, card=name)
                    self.net.kinds[(side, creature)].update(base=name, animated=True)
            for unknown in UNKNOWN_KINDS:
                register_kind(self.net, side, unknown, power=0.0, toughness=1.0)
        self.copy_token_kinds()
        self.base_kinds = frozenset(self.net.kinds)
        for (side, kind), info in self.seed_kinds.items():
            if (side, kind) not in self.net.kinds:
                register_kind(self.net, side, kind, power=info["power"], toughness=info["toughness"],
                              keywords=info["keywords"], card=info.get("card"))
                self.net.kinds[(side, kind)].update(info)
        self.etb: dict[str, list[Any]] = defaultdict(list)
        self.etb_if: dict[str, list[Any]] = defaultdict(list)
        self.untapped_lands: set[str] = set()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                for rule in definition.get("rules") or []:
                    if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility":
                        self.statics.append((side, name, rule))
        self.classify_statics()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                if any(_damage_lifegain(r) for r in definition.get("rules") or []):
                    # "whenever enchanted creature deals damage, you gain that much life": a keyword
                    # of the creature it enchants (`LIFE_ON_DAMAGE`), read in combat as lifelink
                    self.net.families["attached:lifeOnDamage"] += 1
                    self.attached.setdefault(f"{side}:{name}", {"power": 0.0, "toughness": 0.0, "keywords": set()})[
                        "keywords"].add(LIFE_ON_DAMAGE)
        for key, attached in sorted(self.attached.items()):
            side, name = key.split(":", 1)
            if _is_type(self.definitions[side].get(name) or {}, "Equipment") and \
                    (attached["power"] or attached["toughness"]):
                self.net.equipment[(side, name)] = {
                    "power": attached["power"], "toughness": attached["toughness"],
                    # the combat keywords it gives move with it (haste only lifts summoning sickness)
                    "keywords": tuple(sorted(k for k in attached["keywords"] if k in COMBAT_KEYWORDS and k != "haste"))}
        self.watch_enters()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") == "triggeredAbility" and not _damage_lifegain(rule):
                        self.trigger(side, name, index, rule)
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    kind = rule.get("kind")
                    if kind == "manaAbility":
                        self.mana_ability(side, name, index, rule, definition)
                    elif kind == "activatedAbility":
                        self.activated(side, name, index, rule)
                    elif kind == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "equip":
                        self.equip(side, name, index, rule["ability"])
                    elif kind == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "cycling":
                        # an ability activated from the hand: its mana cost, discarding the card, its
                        # effects (CR 702.29a)
                        ability = rule["ability"]
                        self.activated(side, name, index, {
                            **ability, "kind": "activatedAbility",
                            "costs": [*([ability["cost"]] if isinstance(ability.get("cost"), Mapping) else []),
                                      *(ability.get("costs") or [])]})
                if _is_type(definition, "Land"):
                    self.basic_mana(side, name, definition, rules)
        self.casts()
        self.animated_variants()
        self.installed_triggers()
        self.owed_pick_moves()
        self.picked_enters()
        self.granted_abilities()
        self.granted_returns()
        self.copies_for_each_target()
        self.named_searches()
        self.derived_abilities()
        self.fights()
        self.untargetable_targets()
        self.blank_moves()
        self.prowess()
        self.equipment_moves()
        self.exile_instead()
        self.sweeps()
        self.destroy_each()
        self.add_land_untaps()
        self.poison_grants()
        self.kind_colors()
        self.graveyard_types()
        add_control_net(self.net)
        self.blocked_targets()
        self.sweep_fates()
        self.convoke_taps()
        self.blocked_attacker_shrinks()
        self.blocked_grants()
        self.proliferates()
        self.sagas()
        self.edicts()
        self.attack_restrictions()
        self.power_block_restrictions()
        self.regenerations()
        self.zero_toughness_dies()
        self.damage_leaves()
        self.damage_regenerations()
        self.dooms()
        self.aura_links()
        self.aura_abilities()
        self.attached_activation_prohibitions()
        self.auras_fall()
        self.auras_leave()
        self.count_bonuses()
        self.artifacts_leave()
        self.permanent_counters_leave()
        self.anthems_leave()
        self.suppressions_leave()
        self.left_this_turn()
        self.activation_gates()
        keepable = self.keepable_spells()
        self.held_targets()
        self.kept_spells(keepable)
        self.copy_stack_items(keepable)
        self.held_activations()
        self.exile_returns()
        self.graveyard_enter_returns()
        self.until_returns()
        self.draws_at_once()
        self.discard_requests()
        self.dredges()
        self.delayed_exile_moves()
        self.undying_returns()
        self.persist_returns()
        self.damage_signals()
        self.delayed_return_moves()
        self.leaving_kinds()
        self.zone_change_signals()
        self.attached_death_signals()
        self.granted_return_deaths()
        self.installed_signals()
        self.combat_signals()
        self.life_gain_bonuses()
        self.player_signals()
        self.library_seen_leaves()
        self.milled_names()
        self.known_library_order()
        self.unseen_draws()
        self.forced_triggers()
        self.attach_at_once()
        self.untaps_at_once()
        self.colors_spent_counters()
        self.own_discards_named()
        self.target_controller_draws()
        self.targeted_pumps()
        self.walkers_die()
        self.self_pumps_shared()
        self.lost_players_triggers()
        self.delves()
        self.attacks_declared_first()
        self.conditions_read_after_costs()
        self.marks_follow()
        self.generic_splits()
        self.life_gain_prohibited()
        for guard, side, card, present in self._presence_guards:
            guard.rhs = self._presence_rhs(side, card, present)  # every kind of the card now known
        for guard, side, kind, n in self._count_guards:
            # its creatures in play, blocked attackers in their pair places included
            others = [p for p in in_play_places(self.net, side, kind) if p != guard.place]
            guard.rhs = Lin(n, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD)
        self.draw_signals()
        self.stack_waits()
        self.draws_atomic()
        merge_duplicates(self.net)
        self.net.builder_base_kinds = self.base_kinds
        return self.net

    def own_discards_named(self) -> None:
        """"Discard a card" of the effect's controller's own choice (not a cost, which
        `discard_variants` names): one move per card of theirs, which goes from their hand to their
        graveyard by name. The unnamed move stays, for a hand the net cannot name. A move whose
        discard `_named_discards` already named (`discardNamed`) is left as it is."""
        for t in list(self.net.transitions.values()):
            side = t.side
            if side is None or t.provenance.get("discards") or t.provenance.get("discardNamed"):
                continue
            arc = next((w for p, w in t.outputs if p == f"discarded:{side}"), None)
            if not (isinstance(arc, Least) and arc.a.constant() == 1.0
                    and isinstance(arc.b, Lin) and [term[1] for term in arc.b.terms] == [f"hand:{side}"]):
                continue
            for card in sorted(self.definitions.get(side, {})):
                if f"hand:{side}:{card}" not in self.net.places:
                    continue
                self.net.add(replace(
                    t, id=f"{t.id}-{card}", label=f"{t.label}, discarding {card}",
                    inputs=[*t.inputs, (f"hand:{side}:{card}", const(1))], reads=list(t.reads),
                    resets=list(t.resets), transfers=list(t.transfers), guards=list(t.guards),
                    outputs=[*t.outputs, (self.net.place(f"gy:{side}:{card}", "card", side), const(1))],
                    provenance={**t.provenance, "discards": card}))


    def target_controller_draws(self) -> None:
        """"The controller of the chosen target draws N" (a `drawCards` whose player is the
        controller of a `chosenTarget`): only the chosen permanent's controller draws. The walker
        reads the player as either side; a move aimed at one permanent (its `targetKind`) keeps
        that side's draw."""
        from .graph import other

        for t in self.net.transitions.values():
            aimed = t.provenance.get("targetKind")
            if t.side is None or not aimed or not t.provenance.get("targetId"):
                continue
            rules = (self.definitions.get(t.side, {}).get(str(t.card)) or {}).get("rules") or []
            rule = _node_at(rules, str(t.provenance.get("path") or ""))
            # a cast's path is its mana cost: the card's spell abilities
            effects = [e for r in ([rule] if isinstance(rule, Mapping) and "effects" in rule else
                                   [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"]
                                   if t.kind == "cast" else [])
                       for e in r.get("effects") or []]
            draws = [e for e in effects if isinstance(e, Mapping) and e.get("kind") == "drawCards"
                     and (e.get("player") or {}).get("kind") == "controllerOf"
                     and ((e.get("player") or {}).get("object") or {}).get("kind") == "chosenTarget"
                     and ((e.get("player") or {}).get("object") or {}).get("id") == t.provenance.get("targetId")]
            if draws:
                gone = f"drawReq:{other(str(aimed[0]))}"
                t.outputs = [arc for arc in t.outputs if arc[0] != gone]


    def targeted_pumps(self) -> None:
        """"Target creature you control gets +X/+Y until end of turn" (a `modifyPowerToughness` on a
        `chosenTarget` among its controller's creatures): one move per creature kind of theirs and
        place the creature is in, the pump on that one creature (toughness included,
        `_pump_variants`: the kind's bonus when it is the kind's only creature, else its pumped
        kind), in place of the side-wide power the edge gave. A move that already put it on a kind
        (a keyword grant) is left as it is."""
        for t in list(self.net.transitions.values()):
            side = t.side
            if side is None or t.provenance.get("grant") or t.provenance.get("selfPump"):
                continue
            wide = [(p, w) for p, w in t.outputs if p == f"powerEot:{side}" and w.constant() is not None]
            if len(wide) != 1:
                continue
            rules = (self.definitions.get(side, {}).get(str(t.card)) or {}).get("rules") or []
            rule = _node_at(rules, str(t.provenance.get("path") or ""))
            found = [rule] if isinstance(rule, Mapping) and "effects" in rule else \
                [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] if t.kind == "cast" else []
            pump: tuple[float, float] | None = None
            for r in found:
                decisions = {str(d.get("id")): d for d in ((r.get("declaration") or {}).get("decisions") or [])
                             if isinstance(d, Mapping)}
                for e in r.get("effects") or []:
                    target = (e.get("object") or {}) if isinstance(e, Mapping) else {}
                    if e.get("kind") != "modifyPowerToughness" or not e.get("duration") or \
                            target.get("kind") != "chosenTarget":
                        continue
                    decision = decisions.get(str(target.get("id"))) or {}
                    controller = ((decision.get("candidates") or {}).get("controller") or {})
                    values = [e.get(key) or {} for key in ("power", "toughness")]
                    if controller.get("kind") == "controllerOf" and \
                            (controller.get("object") or {}).get("kind") == "self" and \
                            all(v.get("kind") == "integer" for v in values):
                        pump = (_number(values[0].get("value")), _number(values[1].get("value")))
            if pump is None or wide[0][1].constant() != pump[0]:
                continue
            kinds = [kind for (q, kind), info in sorted(self.net.kinds.items())
                     if q == side and kind not in UNKNOWN_KINDS and not kind.startswith("token:")]
            if not kinds:
                continue
            del self.net.transitions[t.id]
            kept = [arc for arc in t.outputs if arc is not wide[0] and arc != wide[0]]
            for kind in kinds:
                for variant in self._pump_variants(
                        t, side, kind, self.net.kinds[(side, kind)], pump, kept, (f"{t.id}@pump:{kind}", ""),
                        {**t.provenance, "target": kind, "pumped": kind}):
                    # its resets and transfers kept (`_pump_variants` makes a target's variant)
                    self.net.add(replace(variant, resets=list(t.resets), transfers=list(t.transfers)))


    def walkers_die(self) -> None:
        """A planeswalker with no loyalty goes to its owner's graveyard (CR 704.5i), as a
        state-based check, once its loyalty is known (read from its counters, or printed and put
        on it as it enters: the Engine's card has no printed loyalty)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                loyalty = f"loyalty:{side}:{name}"
                if not _is_type(definition, "Planeswalker") or loyalty not in self.net.places:
                    continue
                known = self.net.place(f"loyaltyKnown:{side}:{name}", "rule", side)
                self.net.add(Transition(
                    f"walkerDies:{side}:{name}", "die", side, name, f"{name} has no loyalty left", urgent=True,
                    guards=[Guard(known, ">=", const(1)), Guard(loyalty, "<=", const(0))],
                    inputs=[(f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1)), (known, const(1))],
                    outputs=[(self.net.place(f"gy:{side}:{name}", "card", side), const(1)), (f"gy:{side}", const(1))]))


    def generic_splits(self) -> None:
        """The generic part of a cost may be paid with any mana in the pool (CR 601.2h, 106.4):
        `fire` pays it greedily (colourless first, then the most plentiful colour), one fixed
        choice, when a later cost may need the colour it spends. Each move with a constant generic
        part gets one variant per colour that pays one of it with that colour, the rest as before:
        one per distinct first mana spent. A variant whose payment is the greedy one reaches the
        same marking as the move (a search's seen markings drop it); colourless, always spent
        first, has none."""
        for t in list(self.net.transitions.values()):
            if t.generic is None:
                continue
            side, amount = t.generic
            n = amount.constant()
            if n is None or n < 1:
                continue
            pool = f"mana:{side}"
            for color in COLORS:
                if color == "C":
                    continue
                place = f"mana:{side}:{color}"
                inputs, ok = list(t.inputs), True
                for target in (place, pool):
                    at = [i for i, (p, _) in enumerate(inputs) if p == target]
                    if not at:
                        inputs.append((target, const(1)))
                    elif (w := inputs[at[0]][1].constant()) is not None and len(at) == 1:
                        inputs[at[0]] = (target, const(w + 1))
                    else:
                        ok = False
                if not ok:
                    continue
                guards, outputs = list(t.guards), list(t.outputs)
                if t.max_fires is not None:
                    # a limited move's variants count against its own limit (`fired:<move>`)
                    fired = self.net.place(f"fired:{t.id}", "rule", side, conserved=False)
                    guards.append(Guard(fired, "<=", const(t.max_fires - 1)))
                    outputs.append((fired, const(1)))
                self.net.add(replace(
                    t, id=f"{t.id}@gen:{color}", label=f"{t.label} (pays its generic with {color} first)",
                    inputs=inputs, reads=list(t.reads), guards=guards, outputs=outputs, max_fires=None,
                    resets=list(t.resets), transfers=list(t.transfers),
                    generic=(side, const(n - 1)) if n > 1 else None,
                    provenance={**t.provenance, "genericFirst": color}))

    def colors_spent_counters(self) -> None:
        """A creature that enters with a +1/+1 counter per colour of mana spent to cast it (a
        `putEnteringCounters` counting `colorsOfManaSpentToCastSource`, its own or the one of the
        creature a clone copies, CR 707.2): one cast per set of extra colours its controller's mana
        can make, each paid with one mana of that colour from the generic part. With k colours
        spent it enters as `counted_kind` k, a kind of its own with k counters in its body: two of
        them with different counters are not one kind (one power), as a fight or a block needs."""
        from itertools import combinations

        makes: dict[str, set[str]] = defaultdict(set)
        for t in self.net.transitions.values():  # a mana ability, a trigger or a spell that adds mana
            for place, _ in t.outputs:
                parts = place.split(":")
                if len(parts) == 3 and parts[0] == "mana" and parts[2] in "WUBRG":
                    makes[parts[1]].add(parts[2])
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or t.side is None or t.generic is None or t.generic[1].constant() is None:
                continue
            side = t.side
            kind = str(t.provenance.get("copies") or t.card or "")
            info = self.net.kinds.get((side, kind))
            definition = self.definitions.get(side, {}).get(str((info or {}).get("card") or kind)) or {}
            if info is None or info.get("parents") or not _counts_colors_spent(definition):
                continue
            # a copy of one that entered with counters copies the card, not its counters (CR 707.2)
            entered = kind
            if info.get("counted") is not None and (side, str(info.get("card"))) in self.net.kinds:
                kind = str(info.get("card"))
            pips = {p.split(":")[2] for p, _ in t.inputs if p.count(":") == 2 and p.startswith(f"mana:{side}:")
                    and p.split(":")[2] in "WUBRG"}
            generic = t.generic[1].constant() or 0.0
            extra = sorted(makes[side] - pips)
            variants: list[Transition] = []
            for size in range(0, min(len(extra), int(generic)) + 1):
                for added in combinations(extra, size):
                    spent = len(pips) + size
                    into = counted_kind(self.net, side, kind, spent) if spent else kind
                    entering = {f"{zone}:{side}:{entered}": f"{zone}:{side}:{into}" for zone in IDLE_ZONES}
                    variants.append(replace(
                        t, id=f"{t.id}@colors:{''.join(added)}" if added else t.id,
                        label=f"{t.label} ({spent} colours)",
                        inputs=[*t.inputs, *((f"mana:{side}:{c}", const(1)) for c in added),
                                *([(f"mana:{side}", const(size))] if size else [])],
                        generic=(side, const(generic - size)), reads=list(t.reads), resets=list(t.resets),
                        transfers=list(t.transfers), guards=list(t.guards),
                        outputs=[(entering.get(p, p), w) for p, w in t.outputs],
                        provenance={**t.provenance, "colorsSpent": spent}))
            del self.net.transitions[t.id]
            for variant in variants:
                self.net.add(variant)

    def lost_players_triggers(self) -> None:
        """A player who lost has left the game with everything they control (CR 800.4a): their
        triggered abilities no longer resolve. Losses are state-based actions, checked before any
        trigger, so a creature dying in the damage that kills its opponent does not drain its
        controller through the loser's trigger."""
        for t in self.net.transitions.values():
            if t.kind == "trigger" and t.side in self.net.players:
                t.guards = [*t.guards, Guard(f"Lost:{t.side}", "<=", const(0))]

    def attacks_declared_first(self) -> None:
        """Attackers are declared as the declare-attackers step begins, before any player gets
        priority (CR 508.1, 508.2): a move made at instant speed in that step comes after the
        declaration, so it ends the attacks its player has left (`attacks:<side>`, filled as the
        step begins and emptied as it ends: 0 in every other step, where the reset does nothing).
        A move meant before the attacks is made in the beginning of combat. Mana abilities need
        no priority and keep them."""
        for t in self.net.transitions.values():
            if t.kind not in {"cast", "activate"} or t.side not in self.net.players or \
                    any(p == sorcery_window(t.side) for p, _ in (*t.inputs, *t.reads)):
                continue
            place = f"attacks:{t.side}"
            if place not in t.resets:
                t.resets.append(place)

    def self_pumps_shared(self) -> None:
        """A creature's pump or counters on itself (`self_pumps`) go on its kind, whose bonus places
        are one creature's bonus (the kind's creatures share one power): with N creatures of the
        kind on the battlefield, one creature's +X is +X/N on each (the kind's average, as an
        observation reads it). One move per count, up to `SELF_PUMP_COPIES` and more."""
        families = ("boostEot", "toughEot", "boost", "tough")
        for t in list(self.net.transitions.values()):
            holder = t.provenance.get("selfPump")
            if not holder:
                continue
            side, name = str(holder).split(":", 1)
            # the kind the bonus goes on: the creature's own, or the kind a keyword it gains moves
            # it to (a derived kind)
            name = next((place.split(":", 2)[2] for place, _ in t.outputs
                         if place.split(":", 1)[0] in families and place.count(":") >= 2
                         and place.split(":", 2)[1] == side), name)
            own = {f"{zone}:{side}:{name}" for zone in families}
            zones = [f"{zone}:{side}:{name}" for zone in (*BATTLEFIELD_ZONES, "struck", "done")
                     if f"{zone}:{side}:{name}" in self.net.places]
            if not zones:
                continue
            first, rest = zones[0], tuple((-1.0, z, False) for z in zones[1:])
            joins = any(place.split(":", 1)[0] in BATTLEFIELD_ZONES and place.split(":", 2)[1:] == [side, name]
                        for place, _ in t.outputs) and \
                not any(place.split(":", 1)[0] in BATTLEFIELD_ZONES and place.split(":", 2)[1:] == [side, name]
                        for place, _ in t.inputs)
            if joins:
                # it joins N creatures of the kind: each bonus place, their average, becomes
                # (N * b + its own) / (N + 1), its own the pump (none on the other places)
                given = {p: (w.constant() or 0.0) for p, w in t.outputs if p in own}
                kept = [arc for arc in t.outputs if arc[0] not in own]
                t.guards = [*t.guards, Guard(first, "<=", Lin(0.0, rest, floor=-1e9))]  # the first of its kind
                for n in range(1, SELF_PUMP_COPIES):
                    last = n == SELF_PUMP_COPIES - 1
                    shared = [(p, Lin(given.get(p, 0.0) / (n + 1), ((-1.0 / (n + 1), p, False),), floor=-1e9))
                              for p in sorted(own) if p in self.net.places or p in given]
                    self.net.add(replace(
                        t, id=f"{t.id}@joins{n}", label=f"{t.label} (joining {n} of its kind)",
                        inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets),
                        transfers=list(t.transfers), outputs=[*kept, *shared],
                        guards=[*t.guards[:-1], Guard(first, ">=", Lin(float(n), rest, floor=-1e9)),
                                *([] if last else [Guard(first, "<=", Lin(float(n), rest, floor=-1e9))])],
                        provenance={**t.provenance, "joins": n}))
                continue
            t.guards = [*t.guards, Guard(first, "<=", Lin(1.0, rest, floor=-1e9))]  # alone (or gone)
            for n in range(2, SELF_PUMP_COPIES + 1):
                self.net.add(replace(
                    t, id=f"{t.id}@copies{n}", label=f"{t.label} ({n} of its kind)",
                    inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards[:-1], Guard(first, ">=", Lin(float(n), rest, floor=-1e9)),
                            *([] if n == SELF_PUMP_COPIES else [Guard(first, "<=", Lin(float(n), rest, floor=-1e9))])],
                    outputs=[(p, carried_const((w.constant() or 0.0) / n)) if p in own and w.constant() is not None
                             else (p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "copies": n}))

    def activation_gates(self) -> None:
        """An ability's `activationCondition` (CR 602.5b) guards every activation of it. The
        condition is read as the conjunction of its `and` operands; each one the net can read
        becomes a guard, any other is counted unread and left open:
        - "only if you control N permanents a filter accepts" (`compare` of `countPermanents` with
          a number): the count, read on the battlefield places of the cards and creature kinds the
          filter accepts (a kind derived by a grant or an Aura with the keywords it gained);
        - a timing window ("only during your turn", "only before attackers are declared":
          `duringControllerTurn`, `notYourTurn`, `duringControllerMainPhase`, `duringSteps`, and
          `and` / `or` / `not` of them): the phase token in one of the steps it admits;
        - `sorceryTiming`: the controller's sorcery window.
        Run once every kind is registered."""
        for side, name, index, condition in self.activation_conditions:
            guards: list[Guard] = []
            for part in _conjuncts(condition):
                guard = self._activation_gate(side, name, index, part)
                if guard is None:
                    self.net.unclassified[f"activationCondition:{part.get('kind')}"] += 1
                else:
                    guards.append(guard)
            if not guards:
                continue
            for t in self.net.transitions.values():
                if t.kind == "activate" and t.side == side and t.provenance.get("card") == name and \
                        t.provenance.get("ability") == index:
                    t.guards.extend(guards)

    def _activation_gate(self, side: str, name: str, index: int, condition: Mapping[str, Any]) -> Guard | None:
        """The guard of one conjunct of an `activationCondition`, or None when the net cannot read it."""
        if condition.get("kind") == "sorceryTiming":
            self.net.families["activationCondition:sorceryTiming"] += 1
            return Guard(sorcery_window(side), ">=", const(1))
        window = self._timing_window(side, condition)
        if window is not None:
            self.net.families["activationCondition:window"] += 1
            phases = sorted(phase_place(p, step) for p, step in window if phase_place(p, step) in self.net.places)
            if not phases:
                return Guard(self.net.place(f"never:{side}:{name}:{index}", "rule", side), ">=", const(1))
            # one phase token runs through the turns: it lies in one of the admitted steps
            return Guard(phases[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in phases[1:]), floor=0.0))
        return self._count_gate(side, name, index, condition)

    def _timing_window(self, side: str, condition: Mapping[str, Any]) -> set[tuple[str, str]] | None:
        """The (active player, step) pairs a timing condition admits, as the Engine reads it
        (`duringSteps` names its steps; the end of combat step is not one it offers), or None when
        the condition is not only about the turn and the step."""
        from .graph import other

        players = tuple(self.net.players)
        kind = condition.get("kind")
        if kind == "duringControllerTurn":
            who = (condition.get("player") or {}).get("kind")
            if who not in {None, "controller", "controllerOf", "you"}:
                return None
            return {(side, step) for step in STEPS}
        if kind == "notYourTurn":
            return {(other(side), step) for step in STEPS}
        if kind == "duringControllerMainPhase":
            return {(side, step) for step in SORCERY_STEPS}
        if kind == "duringSteps":
            named = [str(step) for step in condition.get("steps") or []]
            steps = {ENGINE_STEPS[step] for step in named if step in ENGINE_STEPS and step not in UNOFFERED_STEPS}
            for step in named:
                if step not in ENGINE_STEPS and step not in UNOFFERED_STEPS:
                    self.net.unclassified[f"activationCondition:duringSteps:{step}"] += 1
            return {(p, step) for p in players for step in steps}
        if kind == "not":
            inner = condition.get("operand")
            window = self._timing_window(side, inner) if isinstance(inner, Mapping) else None
            return None if window is None else {(p, step) for p in players for step in STEPS} - window
        if kind in {"and", "or"}:
            windows: list[set[tuple[str, str]]] = []
            for operand in condition.get("operands") or []:
                window = self._timing_window(side, operand) if isinstance(operand, Mapping) else None
                if window is None:
                    return None
                windows.append(window)
            if not windows:
                return None
            return set.intersection(*windows) if kind == "and" else set.union(*windows)
        return None

    def _count_gate(self, side: str, name: str, index: int, condition: Mapping[str, Any]) -> Guard | None:
        """"Activate only if you control N permanents a filter accepts"."""
        from .graph import other

        left, right = condition.get("left") or {}, condition.get("right") or {}
        op = condition.get("operator")
        if condition.get("kind") != "compare" or left.get("kind") != "countPermanents" or \
                right.get("kind") != "integer" or op not in {">=", ">"}:
            return None
        need = _number(right.get("value")) + (1.0 if op == ">" else 0.0)
        who = (left.get("player") or {}).get("kind")
        q = other(side) if who in {"opponentsOf", "opponent"} else side
        where = left.get("where")
        terms: list[tuple[float, str, bool]] = []
        for place in sorted(self.net.places):
            zone, _, rest = place.partition(":")
            owner, _, kind = rest.partition(":")
            if zone not in BATTLEFIELD_ZONES or owner != q or not kind:
                continue
            info = self.net.kinds.get((q, kind))
            card = str((info or {}).get("card") or kind)
            definition = self.definitions.get(q, {}).get(card)
            if definition is None or (left.get("excludeSource") and card == name and q == side):
                continue
            if (self.kind_accepts(definition, info, where) if info is not None
                    else where is None or self._matches(definition, where)):
                terms.append((1.0, place, False))
        self.net.families["activationCondition:count"] += 1
        if terms:
            first, rest_terms = terms[0][1], tuple((-c, p, h) for c, p, h in terms[1:])
            return Guard(first, ">=", Lin(need, rest_terms, floor=0.0))
        return Guard(self.net.place(f"never:{side}:{name}:{index}", "rule", side), ">=", const(1))

    def attached_activation_prohibitions(self) -> None:
        """An Aura's "enchanted creature's activated abilities can't be activated" (CR 602.5):
        each activation (mana abilities included) whose source is a creature kind the Aura may
        enchant waits while the Aura is on more creatures of the kind than the zone the ability is
        activated from holds besides one: `enchants:side:Aura:q:kind <= <source zone> - 1`. Which
        creature of a kind wears it is not told apart, so the enchanted ones are counted in that
        zone. Activations of every other permanent are left alone. Run once every activation and
        `enchants:` place is built."""
        if not self.attached_prohibitions:
            return
        for t in self.net.transitions.values():
            if t.kind not in {"activate", "mana"} or t.side is None or t.card is None or t.id.startswith("equip:"):
                continue
            q = str(t.side)
            kind = str(t.provenance.get("grantedTo") or t.provenance.get("sourceKind") or t.card)
            places = [f"enchants:{side}:{aura}:{q}:{kind}" for side, aura in self.attached_prohibitions]
            places = [p for p in places if p in self.net.places]
            if not places:
                continue
            own = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES]
            source = next((p for p, w in (*t.inputs, *t.reads) if p in own and (w.constant() or 0) > 0), None)
            terms = ((1.0, source, False),) if source else tuple((1.0, p, False) for p in own)
            for place in places:
                t.guards.append(Guard(place, "<=", Lin(-1.0, terms), "prohibition"))

    def power_block_restrictions(self) -> None:
        """A creature that creatures with less power can't block (`smaller_cant_block`): each
        block of it by a kind is guarded on that kind's power reaching the attacker's, as the
        blockers' end-of-turn bonus: `boostEot:blocker >= power(attacker) - (power(blocker) less it)`."""
        if not self.smaller_cant_block:
            return
        for t in self.net.transitions.values():
            if t.kind != "block" or not t.id.startswith("block:"):
                continue
            p, a = t.id.split(":")[1:3]
            info = self.net.kinds.get((p, a))
            if info is None or (p, str(info.get("card"))) not in self.smaller_cant_block:
                continue
            q = str(t.side)
            attacker = power_of(p, a, info)
            for place, _ in t.inputs:
                zone, owner, b = (place.split(":", 2) + ["", ""])[:3]
                binfo = self.net.kinds.get((owner, b)) if zone == "bf" and owner == q else None
                if binfo is None:
                    continue
                blocker = power_of(q, b, binfo)
                own = f"boostEot:{q}:{b}"
                rhs = Lin(attacker.const - blocker.const,
                          (*attacker.terms, *((-c, pl, h) for c, pl, h in blocker.terms if pl != own)), floor=-1e9)
                t.guards.append(Guard(own, ">=", rhs))

    def attack_restrictions(self) -> None:
        """What keeps a creature from attacking, or makes it cost (CR 508.1c, 508.1h): a "can't
        attack" static blocks each attack whose creature its filter accepts while its source stays
        (`prohibit:attack:` > 0); an attack tax is a generic cost on each attack, per copy of its
        source on the battlefield. Run once the control net has the attacks."""
        from .graph import other

        for t in self.net.transitions.values():
            if t.kind != "attack" or t.side is None:
                continue
            side, kind = str(t.side), t.id.split(":", 2)[2]
            info = self.net.kinds.get((side, kind))
            if info is None:
                continue
            definition = next((self.definitions.get(q, {}).get(str(name)) for q in (side, other(side))
                               for name in (info.get("base") or kind, info.get("card") or kind)
                               if self.definitions.get(q, {}).get(str(name)) is not None), None)
            for place in self.prohibited.get(f"attack:{side}", []):
                where = self.attack_filters.get(place)
                if where and not (definition is not None and self.kind_accepts(definition, info, where)):
                    continue
                t.guards.append(Guard(place, "<=", const(0), "prohibition"))
            terms = tuple((k, f"{zone}:{source.split(':', 1)[0]}:{source.split(':', 1)[1]}", False)
                          for k, source in self.attack_taxes.get(side, []) for zone in BATTLEFIELD_ZONES)
            if terms:
                t.generic = (side, Lin(0.0, terms, floor=0.0))

    def held_targets(self) -> None:
        """A targeted move whose target the other player can take at instant speed waits on the
        stack (CR 601.2, 608.2b): the answer comes between the cast and the resolution. Each such
        variant becomes three transitions, read from the untargeted move it was made from:
        `~cast` pays its costs while the target is there and marks `held:{side}:{move}@{target}`;
        `~resolve` (kind `resolve`) takes the held mark and does the rest, the target included;
        `~fizzle` (kind `resolve`) takes it once no resolution can reach its target, and
        only the move's own card moves (a permanent still enters; an instant goes to the graveyard;
        nothing of its effects). One move waits at a time, and only mine. `PetriNet.resolve_held` fires them;
        the search answers at the AND node after `~cast`. A target nobody can take stays atomic."""
        from .graph import other

        takers: set[tuple[str, str]] = set()  # (side, kind) an instant-speed move of the other player takes
        for u in self.net.transitions.values():
            if u.side is None or u.kind == "resolve" or \
                    not any(p == f"window:instant:{u.side}" for p, _ in (*u.reads, *u.inputs)):
                continue
            for place, _ in u.inputs:
                zone, _, rest = place.partition(":")
                q, _, kind = rest.partition(":")
                if zone in BATTLEFIELD_ZONES and kind and q in self.net.players:
                    takers.add((f"{u.side}>{q}", kind))
        held: dict[tuple[str, str, str], list[Transition]] = defaultdict(list)
        # every targeted variant as built, the held ones included: an enter trigger's new target
        originals = {tid: t for tid, t in self.net.transitions.items() if tid in self.target_bases}
        retarget: dict[str, tuple[Transition, str]] = {}
        for t in list(self.net.transitions.values()):
            found = self._held_mark(t)
            if found is None:
                continue
            mark, q, aimed = found
            if (f"{other(str(t.side))}>{q}", aimed) not in takers:
                continue
            held[(mark, q, aimed)].append(t)
        for (mark, q, kind), variants in held.items():
            first = variants[0]
            base = self.target_bases[first.id]
            side = str(first.side)
            lock = f"stack:{side}"
            for t in variants:
                del self.net.transitions[t.id]
            # the cast: the costs, the target there now (any zone a variant reads it in)
            zones = _target_zones(variants, base, q, kind, self.net.pairs)
            for place in zones:
                self.net.add(Transition(
                    f"{base.id}@{kind}~cast{_zone_suffix(place, self.net.pairs)}",
                    first.kind, first.side, first.card, f"{base.label} -> {kind} (on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER)],
                    outputs=[(mark, const(1)), (lock, const(1))], generic=base.generic, max_fires=base.max_fires,
                    urgent=first.urgent, priority=first.priority,
                    provenance={**first.provenance, "held": mark}))
            steps = self._resolutions(mark, variants, base)
            card = str(first.card or "")
            own = [(p, w) for p, w in base.outputs if _own_place(p, side, card)]
            # once no resolution can take its target: gone, or somewhere the move cannot reach it
            # (its worst case for me, so a proof that holds with it holds)
            gone = [Guard(place, "<=", const(0)) for place in zones]
            if base.id in self.enter_targets:
                again = f"retarget:{side}:{base.id}"
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", first.side, first.card,
                    f"{base.label}: it enters, its trigger needs another target",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=[*own, (again, const(1))],
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
                retarget.setdefault(again, (base, side))
            else:
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", first.side, first.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=own,
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
            for step in steps:
                self.net.add(step)
            self.net.resolvers[mark] = steps
        # a step does not end while a move waits on the stack (CR 117.4, 500.2): it resolves or
        # fizzles first (`resolve_held`, or its `~resolve` and `~fizzle` moves)
        for lock in sorted({f"stack:{first.side}" for (_, _, _), (first, *_) in held.items()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))
        self._retargets(retarget, originals)

    def held_activations(self) -> None:
        """An activated ability whose own effects can reach its source (damage to each creature
        on a creature) may be activated again while it waits on the stack (CR 117.3c: its
        controller holds priority), and it resolves even once its source is gone (CR 113.7a).
        Next to the immediate move (now only while nothing waits), each such activation of mine
        (`holdable`: mana its only cost, no target) gets two transitions:
        `~hold` pays the costs, reads the source and the window as the move does, and adds a token
        to `pending:{side}:{card}:{index}[:n{X}]` (and to the `stack:{side}` lock);
        `~resolve` (kind `resolve`, a choice of mine: `Mover`) takes one token and gives the move's
        outputs, without reading the source. Several may wait at once, and any of them may resolve
        next (the stack's order is the order they were held in: a line holds them in the reverse
        of the order it resolves them). No step ends, and no sorcery-speed move is made, while one
        waits (CR 117.4, 307.1). An ability that cannot hit its own source stays atomic."""
        sources: dict[tuple[str, str], set[str]] = defaultdict(set)  # each card's kinds
        for (q, kind), info in self.net.kinds.items():
            sources[(q, str(info.get("card") or kind))].add(kind)
        made: dict[str, list[tuple[Transition, str]]] = defaultdict(list)
        for t in list(self.net.transitions.values()):
            side, card, index = t.side, t.card, t.provenance.get("ability")
            if t.kind != "activate" or side != "me" or card is None or not isinstance(index, int) or \
                    (side, card, index) not in self.holdable or t.provenance.get("target") is not None:
                continue
            kinds = sources.get((side, str(card)), set())
            hits = [p for p, w in t.outputs if p.split(":", 1)[0] in {"swept", "dmg"}
                    and p.split(":", 2)[1:2] == [side] and p.split(":", 2)[2:] and p.split(":", 2)[2] in kinds
                    and not (isinstance(w, Lin) and not w.terms and w.const <= 0)]
            if not hits:
                continue
            chosen = t.provenance.get("chosen")
            pending = f"pending:{side}:{card}:{index}" + (f":n{chosen}" if chosen is not None else "")
            outputs = sorted(t.outputs, key=repr)
            group = made[pending]
            known = next((p for u, p in group if sorted(u.outputs, key=repr) == outputs), None)
            if known is None:  # the same activation with other effects (a derived kind's self-pump)
                known = pending if not group else f"{pending}#{len(group)}"
            group.append((t, known))
        lock = ""
        for group in made.values():
            resolved: set[str] = set()
            for t, pending in group:
                side = str(t.side)
                lock = f"stack:{side}"
                self.net.place(pending, "rule", side)
                self.net.place(lock, "rule", side)
                # on top of one that waits, it is held too (the same as its immediate move, and
                # each step is one the Engine shows: an activation, then a pass that resolves it)
                t.guards.append(Guard(lock, "<=", const(0), ORDER))
                self.net.add(Transition(
                    f"{t.id}~hold", "activate", t.side, t.card, f"{t.label} (on the stack)",
                    inputs=list(t.inputs), reads=list(t.reads), guards=t.guards[:-1],
                    outputs=[(pending, const(1)), (lock, const(1))], generic=t.generic, max_fires=t.max_fires,
                    priority=t.priority, provenance={**t.provenance, "pending": pending, "hold": True}))
                if pending in resolved:
                    continue
                resolved.add(pending)
                self.net.add(Transition(
                    f"act:{pending.split(':', 1)[1]}~resolve", "resolve",
                    t.side, t.card, f"{t.label} (resolves)", inputs=[(pending, const(1)), (lock, const(1))],
                    outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
                    provenance={**t.provenance, "pending": pending}))
        if not lock:
            return
        sorcery = sorcery_window(lock.split(":", 1)[1])
        for t in self.net.transitions.values():
            # nothing ends the step and no sorcery-speed move is made while an activation waits
            if t.side == lock.split(":", 1)[1] and (t.kind in {"pass", "attack", "land"} or any(
                    p == sorcery for p, _ in (*t.inputs, *t.reads))) and \
                    not any(g.place == lock and g.op == "<=" for g in t.guards):
                t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def copies_for_each_target(self) -> None:
        """"Whenever a player casts an instant or sorcery spell that targets only this creature,
        that player copies that spell for each other creature [a player] controls that the spell
        could target; each copy targets a different one" (`target_cast_triggers`, CR 707.10c). A
        cast of one target aimed at a creature of a kind with that trigger does the copies too,
        with it: its effect on each other creature of the copies' side (the caster's, as the Engine
        does it) that the spell and the copy's filter accept. A change of control takes every such
        creature not the caster's already over (their places
        moved to their stolen kinds, their counts with them); any other effect the spell's own
        single-target variants resolve (damage marked or lethal, a pump, a removal, ...) is one
        copy per other kind, resolved as that kind's variant (`_copy_each`); a spell with no
        variant aimed at any other kind is not built (`copyForEach:` unclassified)."""
        from .graph import other

        for side, name, casters, item, rule in self.target_cast_triggers:
            alternatives = _copies_for_each_target(rule) or []
            only = item.get("targets") or {}
            if not only.get("only") or [a.get("kind") for a in only.get("anyOf") or []] != ["self"]:
                self.net.unclassified["trigger:spellCast:targets"] += 1
                continue
            for t in list(self.net.transitions.values()):
                base = self.target_bases.get(t.id)
                kind = t.provenance.get("target")
                spell = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
                if t.kind != "cast" or base is None or kind is None or t.provenance.get("targets") or \
                        t.side not in casters or not any(p == f"{z}:{side}:{kind}" for p, _ in (*t.inputs, *t.reads)
                                                         for z in BATTLEFIELD_ZONES) or \
                        str((self.net.kinds.get((side, str(kind))) or {}).get("card") or kind) != name or \
                        item.get("where") and not self._matches(spell, item["where"]):
                    continue
                caster = str(t.side)
                allowed = _spell_target_sides(spell, caster)
                copies: list[tuple[str, str, list[str]]] = []  # (side, kind, its battlefield places)
                for alternative in alternatives:
                    controller = alternative.get("controller")
                    # "each other creature that player controls": the Engine aims the copies at
                    # the casting player's creatures (the copies' controller), whatever player the
                    # IR names (the trigger's controller included); no controller: either side
                    holders = [caster] if isinstance(controller, Mapping) else [side, other(side)]
                    for (q, k), info in sorted(self.net.kinds.items()):
                        definition = self.definitions.get(q, {}).get(str(info.get("card")))
                        if q not in holders or q not in allowed or k in UNKNOWN_KINDS or \
                                alternative.get("where") and not self.kind_accepts(definition, info, alternative["where"]):
                            continue
                        zones = [f"{z}:{q}:{k}" for z in BATTLEFIELD_ZONES if f"{z}:{q}:{k}" in self.net.places]
                        if zones and (q, k) not in [(c[0], c[1]) for c in copies]:
                            copies.append((q, k, zones))
                if not copies:
                    continue
                effect = str(t.provenance.get("effect"))
                if t.provenance.get("pumpedKind") and (side, kind) in [(c[0], c[1]) for c in copies]:
                    # the other creatures of the target's kind get a copy too: the pump is on
                    # each of them, the kind's bonus (the target stays in its kind)
                    self._pump_on_kind(t, side, str(kind), str(t.provenance["pumpedKind"]))
                if effect == "gainControlPermanent":
                    self._steal_each(t, caster, copies)
                elif not self._copy_each(t, base, caster, (side, str(kind)), copies):
                    self.net.unclassified[f"copyForEach:{effect}"] += 1
                    continue
                t.provenance = {**t.provenance, "copiesForEach": name}

    def _pump_on_kind(self, t: Transition, q: str, kind: str, into: str) -> None:
        """A move that pumps one creature of `q`'s `kind` alone (it moves to its pumped kind `into`,
        `_pump_variants`) made a pump on every creature of the kind: the creature stays where it
        is (read, not taken) and the pump goes on the kind's end-of-turn bonus."""
        info, pumped = self.net.kinds[(q, kind)], self.net.kinds[(q, into)]
        at = next((i for i, (p, _) in enumerate(t.inputs) if p.split(":", 2)[1:] == [q, kind]
                   and p.split(":", 1)[0] in BATTLEFIELD_ZONES), None)
        if at is None:
            return
        place = t.inputs[at][0]
        zone = place.split(":", 1)[0]
        t.inputs = [*t.inputs[:at], *t.inputs[at + 1:]]
        t.reads = [*t.reads, (place, const(1))]
        t.outputs = [arc for arc in t.outputs if arc[0] != f"{zone}:{q}:{into}"] + \
            [(f"boostEot:{q}:{kind}", carried_const(pumped["power"] - info["power"])),
             (f"toughEot:{q}:{kind}", carried_const(pumped["toughness"] - info["toughness"]))]
        t.provenance = {**{k: v for k, v in t.provenance.items() if k != "pumpedKind"}, "targetKind": (q, kind)}

    def _kind_wide_copy(self, v: Transition, q: str, kind: str) -> Transition:
        """A pump variant that moves one creature of `kind` to its pumped kind, as the pump on
        every creature of the kind (`_pump_on_kind`), `v` left as it is."""
        w = replace(v, inputs=list(v.inputs), reads=list(v.reads), outputs=list(v.outputs),
                    guards=list(v.guards), provenance=dict(v.provenance))
        self._pump_on_kind(w, q, kind, str(v.provenance["pumpedKind"]))
        return w

    def _copy_each(self, t: Transition, base: Transition, caster: str, aimed: tuple[str, str],
                   copies: Sequence[tuple[str, str, list[str]]]) -> bool:
        """The copies of a cast `t` of one target (`copies_for_each_target`), each its spell's own
        effect on one other creature: per other kind of `copies` that a variant of the same spell
        (`target_bases`) is aimed at, `t` puts a pending copy `copy:{caster}:{base.id}@{q}:{k}`
        while a creature of that kind is there (CR 707.10c), which resolves at once (urgent) as
        one of those variants does on its target: its target arcs and what it adds to its base
        (damage marked or lethal, a pump, a removal, ...), not the spell's costs nor its card's
        moves (a copy is not cast, CR 707.10). One copy per kind: what the net tracks of a kind
        (its marked damage, its bonus) is one creature's. With its target gone, the copy fizzles
        (CR 608.2b). False when no other kind has a variant."""
        variants = [v for v in self.net.transitions.values()
                    if self.target_bases.get(v.id) is base and v.kind == base.kind
                    and not v.provenance.get("targets") and not v.provenance.get("copiesForEach")]
        made = False
        for q, k, zones in copies:
            if (q, k) == aimed:
                continue  # the creature it targets, and the others of its kind with it
            own = [v for v in variants if v.provenance.get("target") == k and any(
                p in zones for p, _ in (*_arc_difference(v.inputs, base.inputs), *_arc_difference(v.reads, base.reads)))]
            if not own:
                continue
            # a pump moves one creature to its pumped kind (`_pump_variants`): every creature of
            # the kind gets a copy, so the copy is the kind's bonus
            own = [self._kind_wide_copy(v, q, k) if v.provenance.get("pumpedKind") else v for v in own]
            pending = f"copy:{caster}:{base.id}@{q}:{k}"
            t.outputs.append((pending, Least(const(1), Lin(0.0, tuple((BIG_GUARD, z, False) for z in zones)))))
            made = True
            if pending in self.net.places:
                continue  # its resolutions made for another variant of the same cast
            self.net.place(pending, "rule", caster)
            for v in own:
                self.net.add(Transition(
                    f"{v.id}~copy", "resolve", caster, base.card, f"{v.label} (a copy)",
                    inputs=[(pending, const(1)), *_arc_difference(v.inputs, base.inputs)],
                    reads=_arc_difference(v.reads, base.reads), guards=_guard_difference(v.guards, base.guards),
                    outputs=_arc_difference(v.outputs, base.outputs),
                    transfers=[m for m in v.transfers if m not in base.transfers],
                    resets=[r for r in v.resets if r not in base.resets], urgent=True,
                    provenance={**v.provenance, "copyOf": base.id}))
            self.net.add(Transition(
                f"{base.id}@{q}:{k}~copy~fizzle", "resolve", caster, base.card, f"{base.label} -> {k} (a copy fizzles)",
                inputs=[(pending, const(1))], guards=[Guard(z, "<=", const(0)) for z in zones], urgent=True,
                provenance={"card": base.card, "copyOf": base.id, "fizzle": True}))
        return made

    def _steal_each(self, t: Transition, caster: str, copies: Sequence[tuple[str, str, list[str]]]) -> None:
        """The copies of a change of control: each other creature of `copies` not the caster's
        goes to the caster's stolen kind, where the cast puts its own target."""
        arrived = next((p.split(":", 1)[0] for p, _ in t.outputs if p.startswith(tuple(
            f"{z}:{caster}:stolen:" for z in BATTLEFIELD_ZONES))), "bf")
        moved: list[tuple[float, str, bool]] = []
        for q, k, zones in copies:
            if q == caster:
                continue  # its controller's already
            stolen = self.stolen_kind(caster, q, k)
            self.net.place(f"{arrived}:{caster}:{stolen}", "zone", caster)
            t.transfers += [(z, f"{arrived}:{caster}:{stolen}") for z in zones]
            moved += [(1.0, z, False) for z in zones]
        if not moved:
            return
        # the counts of the others: all of them, but the target the cast takes itself
        q = next(c[0] for c in copies if c[0] != caster)
        others = Lin(-1.0, tuple(moved), floor=0.0)
        t.inputs += [(f"creatures:{q}", others), (f"perms:{q}", others)]
        t.outputs += [(f"creatures:{caster}", others), (f"perms:{caster}", others)]

    def _held_mark(self, t: Transition) -> tuple[str, str, str] | None:
        """The `held:` mark of a targeted move of mine that may wait on the stack (`held_targets`,
        `kept_spells`): (the mark, the target's side, its kind), or None. Mine only: the search
        answers for the opponent between my move and its resolution; it has no point where I
        answer theirs."""
        base = self.target_bases.get(t.id)
        aimed = t.provenance.get("target")
        if base is None or aimed is None or t.side != "me" or t.kind not in {"cast", "activate", "trigger"}:
            return None
        target = next((p for p, _ in (*_arc_difference(t.inputs, base.inputs), *_arc_difference(t.reads, base.reads))
                       if p.split(":", 2)[2:] == [str(aimed)] and p.split(":", 1)[0] in BATTLEFIELD_ZONES
                       or self.net.pairs.get(p, ("", ""))[1] == str(aimed)), None)  # a blocked attacker
        if target is None:
            return None
        q = target.split(":", 2)[1]
        return f"held:{t.side}:{base.id}@{q}:{aimed}", q, str(aimed)

    def _resolutions(self, mark: str, variants: Sequence[Transition], base: Transition) -> list[Transition]:
        """A waiting move's resolutions, one per variant: the held mark and the stack's lock
        taken, then what the variant does beyond its base (its target), and all it outputs."""
        lock = f"stack:{base.side}"
        return [Transition(
            f"{t.id}~resolve", "resolve", t.side, t.card, f"{t.label} (resolves)",
            inputs=[(mark, const(1)), (lock, const(1)), *_arc_difference(t.inputs, base.inputs)],
            reads=_arc_difference(t.reads, base.reads), guards=_guard_difference(t.guards, base.guards),
            outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
            provenance={**t.provenance, "held": mark}) for t in variants]

    def keepable_spells(self) -> dict[str, tuple[str, str, list[Transition], Transition]]:
        """The targeted casts of mine a copy effect of mine may copy (`stack_copies`): per `held:`
        mark, (the target's side, its kind, the variants, their base). Read before
        `held_targets` takes the variants whose target the opponent may answer."""
        if not self.stack_copies:
            return {}
        groups: dict[str, tuple[str, str, list[Transition], Transition]] = {}
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or (found := self._held_mark(t)) is None:
                continue
            base = self.target_bases[t.id]
            definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            if base.id in self.enter_targets or not self._copy_sources(str(t.side), definition):
                continue
            mark, q, aimed = found
            groups.setdefault(mark, (q, aimed, [], base))[2].append(t)
        return groups

    def _copy_sources(self, side: str, definition: Mapping[str, Any]) -> list[str]:
        """The copy trigger places (`stack_copies`) of `side` whose filter accepts a spell of `definition`."""
        return [place for place, (s, _, where, _) in sorted(self.stack_copies.items())
                if s == side and (not where or self._matches(definition, where))]

    def kept_spells(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """A spell of mine I keep on the stack while I go on acting (CR 117.3c: its caster gets
        priority first), so that a copy effect of mine copies it (`stack_copies`). `~keep` pays its
        costs with its target there and marks `kept:{side}:{move}@{target}` and the lock
        `kept:{side}`; `~release` (my move) turns it into the `held:` mark of the same move, which
        resolves once the opponent passes, as a held move does (`held_targets`, `resolve_held`).
        No step ends while it is kept. Giving the opponent a window between the keep and my next
        move only adds answers of theirs, so a proof through it holds.

        The bound: a keep is offered only for a targeted spell of mine that a copy effect of mine
        accepts (`keepable_spells`), only while a card with that copy effect is in my hand or on
        the battlefield, and one spell kept at a time."""
        for mark, (q, kind, variants, base) in groups.items():
            side = str(base.side)
            kept, lock = mark.replace("held:", "kept:", 1), f"kept:{side}"
            self.net.place(kept, "rule", side)
            self.net.place(lock, "rule", side)
            if mark not in self.net.resolvers:
                # its target nobody answers: atomic casts as before, and the resolutions of the
                # kept one once released
                steps = self._resolutions(mark, variants, base)
                zones = _target_zones(variants, base, q, kind, self.net.pairs)
                own = [(p, w) for p, w in base.outputs if _own_place(p, side, str(base.card or ""))]
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", side, base.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (f"stack:{side}", const(1))],
                    guards=[Guard(place, "<=", const(0)) for place in zones], outputs=own,
                    provenance={**variants[0].provenance, "held": mark, "fizzle": True}))
                for step in steps:
                    self.net.add(step)
                self.net.resolvers[mark] = steps
            definition = self.definitions.get(side, {}).get(str(base.card)) or {}
            cards = sorted({str(self.stack_copies[place][1]) for place in self._copy_sources(side, definition)})
            near = [f"{zone}:{side}:{card}" for card in cards for zone in ("hand", *BATTLEFIELD_ZONES)
                    if f"{zone}:{side}:{card}" in self.net.places]
            if not near:
                continue
            source = Guard(near[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in near[1:]), floor=-BIG_GUARD))
            for place in _target_zones(variants, base, q, kind, self.net.pairs):
                self.net.add(Transition(
                    f"{base.id}@{kind}~keep{_zone_suffix(place, self.net.pairs)}",
                    base.kind, side, base.card, f"{base.label} -> {kind} (kept on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER), source],
                    outputs=[(kept, const(1)), (lock, const(1))], generic=base.generic, max_fires=base.max_fires,
                    provenance={**variants[0].provenance, "kept": kept}))
            self.net.add(Transition(
                f"{base.id}@{kind}~release", "activate", side, base.card, f"{base.label} -> {kind} (let it resolve)",
                inputs=[(kept, const(1)), (lock, const(1))],
                guards=[Guard(f"stack:{side}", "<=", const(0), ORDER)],
                outputs=[(mark, const(1)), (self.net.place(f"stack:{side}", "rule", side), const(1))],
                provenance={"card": base.card, "release": kept, "held": mark}))
        for lock in sorted({f"kept:{base.side}" for _, _, _, base in groups.values()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def copy_stack_items(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """"Copy target instant or sorcery spell you control" (`copyStackItem`; its trigger's place
        `trig:{side}:{card}:copy{i}`, `stack_copies`): it copies a spell of mine kept on the stack
        (`kept_spells`), which stays there. One move per kept mark it may read and per variant of
        that spell (a new target, when the copy may choose one; else the kept one's): the variant's
        target arcs and the spell's effects, not its card's own moves (a copy is not cast and goes
        to no zone, CR 707.10, 707.12). The copy resolves as the trigger does. With no kept spell
        it accepts, the trigger does nothing (no target, CR 603.3d)."""
        for place, (side, card, where, new_targets) in sorted(self.stack_copies.items()):
            marks: list[str] = []
            for mark, (_, _, variants, base) in sorted(groups.items()):
                definition = self.definitions.get(side, {}).get(str(base.card)) or {}
                if base.side != side or where and not self._matches(definition, where):
                    continue
                kept = mark.replace("held:", "kept:", 1)
                marks.append(kept)
                cast = {p for p, _, _ in self.listeners.get(f"spellCast:{side}", [])}
                effects = [(p, w) for p, w in base.outputs
                           if p.split("@", 1)[0] not in cast and not _card_move_place(p, side, str(base.card))]
                choices = [v for _, _, vs, b in groups.values() if b is base for v in vs] if new_targets else variants
                for v in {v.id: v for v in choices}.values():
                    copy = Transition(
                        f"trigger:{side}:{card}:copy~{v.id}~{kept}", "trigger", side, card,
                        f"{card} copies {v.label}",
                        inputs=[(place, const(1)), *_arc_difference(v.inputs, base.inputs)],
                        reads=[(kept, const(1)), *_arc_difference(v.reads, base.reads)],
                        guards=_guard_difference(v.guards, base.guards),
                        outputs=[*effects, *_arc_difference(v.outputs, base.outputs)],
                        transfers=list(v.transfers), resets=list(v.resets),
                        provenance={**v.provenance, "card": card, "copies": kept, "path": "copyStackItem"})
                    if not _no_op(copy):  # a copy that gives back all it takes (its own source
                        self.net.add(copy)  # flickered from where it is, for nothing): a cycle
            self.net.add(Transition(
                f"trigger:{side}:{card}:copy~none~{place}", "trigger", side, card, f"{card} has no spell to copy",
                inputs=[(place, const(1))], guards=[Guard(m, "<=", const(0)) for m in marks],
                provenance={"card": card, "path": "copyStackItem", "declined": True}))

    def dredges(self) -> None:
        """Dredge N (CR 702.52): a draw of its owner's may be replaced by milling N cards and
        returning the card with dredge from the graveyard to hand; only with N cards in the
        library. A mill as any other (`milled_names`, `known_library_order` name the cards)."""
        for side in self.net.players:
            if f"drawReq:{side}" not in self.net.places:
                continue
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                count = next((_number((rule.get("ability") or {}).get("count", {}).get("value"))
                              for rule in definition.get("rules") or [] if isinstance(rule, Mapping)
                              and rule.get("kind") == "keywordAbility"
                              and (rule.get("ability") or {}).get("kind") == "dredge"), 0.0)
                if count < 1:
                    continue
                milled = const(count)
                self.net.add(Transition(
                    f"dredge:{side}:{name}", "dredge", side, name, f"{side} dredges {name} ({int(count)})",
                    inputs=[(f"drawReq:{side}", const(1)), (f"lib:{side}", milled),
                            (self.net.place(f"gy:{side}:{name}", "card", side), const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"libOut:{side}", milled), (f"gy:{side}", milled),
                             (f"hand:{side}", const(1)), (f"hand:{side}:{name}", const(1))],
                    provenance={"card": name, "path": "dredge"}))

    def unseen_draws(self) -> None:
        """A draw of the opponent's from a library I have not seen (CR 121.1): I cannot know the
        card, so the draw may be any card of its list, each a draw of its own. The search makes a
        chance node of draws of different cards, and a proof must answer every one of them (the
        worst card for me). No copies are counted, so the opponent may draw a card more often than
        it has copies (one exiled by name, `exile:side:name`, included): more choices for it,
        never fewer, so a proof stays sound. The list is not a count to trust: it may be a guess
        from the cards seen (`net_planner` gives one copy of each). Its cards seen on top are
        drawn first (`known_library_order`). Each draw fires the triggers on that player's draws
        (`player_signals` ran before these moves were made)."""
        for side in self.net.players:
            if side == "me" or f"drawReq:{side}" not in self.net.places:
                continue
            library, seen = f"lib:{side}", f"libSeen:{side}"
            names = sorted(self.definitions.get(side, {}))
            unseen = Guard(seen, "<=", Lin(-1.0, ((1.0, library, False),), floor=-1e9))
            known = [Guard(f"known:{side}", "<=", const(0), "order")] if f"known:{side}" in self.net.places else []
            for name in names:
                if _is_type(self.definitions[side][name], "Token"):
                    continue
                self.net.add(Transition(
                    f"draw:{side}:{name}@unseen", "draw", side, name, f"{side} draws {name} (unseen)",
                    inputs=[(f"drawReq:{side}", const(1)), (library, const(1))],
                    guards=[unseen, *known],
                    outputs=[(f"hand:{side}", const(1)), (f"libOut:{side}", const(1)),
                             (self.net.place(f"hand:{side}:{name}", "card", side), const(1)),
                             *self.signal(f"cardDrawn:{side}")],
                    provenance={"card": name, "unseen": True}))

    def draws_at_once(self) -> None:
        """A draw a step, spell or ability asks for (`drawReq`) happens as it is asked (CR 121.1,
        608.2): no step ends while one waits, so a draw is not placed at every later step."""
        waits = [Guard(f"drawReq:{q}", "<=", const(0), ORDER) for q in self.net.players
                 if f"drawReq:{q}" in self.net.places]
        # the target of a fused spell's later half is chosen as it is cast (`_fused_half`)
        waits += [Guard(place, "<=", const(0), ORDER) for place in sorted(self._fuse_choices)]
        for t in self.net.transitions.values():
            if t.kind == "pass":
                t.guards.extend(waits)

    def draws_atomic(self) -> None:
        """The cards one request asks a player to draw are drawn as one event (CR 121.2, 608.2c:
        "draw two cards" is not a draw, another move, then a draw): once the first card of a
        request is drawn, no other move is made until the request is done. Each move that spends
        a draw request of a player (a draw, a dredge in its place) marks `drawing:{player}`; while
        it is marked, every other move that is not urgent waits for the request to be done (no
        card asked of that player), and clears the mark as it is made. Before the first card, the
        request waits only for the passes (`draws_at_once`). Run last: every move is made."""
        locks: list[tuple[str, str]] = []
        for q in self.net.players:
            request = f"drawReq:{q}"
            if request not in self.net.places:
                continue
            drawers = [t for t in self.net.transitions.values()
                       if not t.urgent and any(p == request for p, _ in t.inputs)]
            if not drawers:
                continue
            lock = self.net.place(f"drawing:{q}", "rule", q)
            for t in drawers:
                t.outputs.append((lock, const(1)))
            locks.append((request, lock))
        if not locks:
            return
        # the request done (none asked) while the mark is on: request <= big * (1 - mark), at least 0
        big = 1e6
        waits = [Guard(request, "<=", Lin(big, ((-big, lock, False),)), ORDER) for request, lock in locks]
        for t in self.net.transitions.values():
            if t.urgent or any(p.startswith("drawReq:") for p, _ in t.inputs):
                continue
            t.guards.extend(waits)
            t.resets += [lock for _, lock in locks]

    def stack_waits(self) -> None:
        """No step ends while a move of a player waits on the stack (CR 117.4, 500.2), whatever put
        it there: a held move (`held_targets`), a kept spell let go (`kept_spells`), a held
        activation (`held_activations`). Each `stack:{side}` lock guards every pass, so a waiting
        move none of whose resolutions can fire is a line that cannot go on, not a spell that
        stays on the stack, its effect never done, while the turn goes by."""
        locks = sorted(p for p in self.net.places if p.startswith("stack:"))
        if not locks:
            return
        for t in self.net.transitions.values():
            if t.kind != "pass":
                continue
            guarded = {g.place for g in t.guards if g.op == "<="}
            t.guards += [Guard(lock, "<=", const(0), ORDER) for lock in locks if lock not in guarded]

    def discard_requests(self) -> None:
        """A discard a spell or ability asks of a target player (`discardReq`, or `discardUnless`
        with a way out) happens as it resolves, after its draws (CR 608.2c: in the order written),
        one card at a time; no step ends while one waits. The discarding player picks the cards
        (CR 701.9a). Mine by name: one move per card of my list, from `hand:me:<card>` to my
        graveyard by name. An unnamed move covers a card the net cannot name (forced when no card
        is named), and a forced one ends the request on an empty hand. The opponent's hand is
        hidden: their discard is forced and unnamed (their named cards stay), as many as the hand
        holds up to the count. With a way out ("unless you discard a land"), I may instead discard
        one card the filter accepts while the whole count still waits."""
        requests = sorted(p for p in self.net.places if p.startswith("discardReq:")) + sorted(self.discard_unless)
        waits = [Guard(place, "<=", const(0), ORDER) for place in requests]
        for place in requests:
            q = self.discard_unless[place][0] if place in self.discard_unless else place.split(":", 1)[1]
            hand = f"hand:{q}"
            after = [Guard(f"drawReq:{q}", "<=", const(0), ORDER)] if f"drawReq:{q}" in self.net.places else []
            tag = "" if place.startswith("discardReq:") else f"@{place.split(':', 1)[1].rsplit(':', 1)[0]}"
            base = f"discard:{q}{tag}"
            moved = [(f"gy:{q}", const(1)), (f"discarded:{q}", const(1))]
            prov = {"request": place}
            self.net.add(Transition(
                f"{base}:none", "discard", q, None, f"{q} has no card left to discard",
                inputs=[(place, const(1))], guards=[Guard(hand, "<=", const(0)), *after], urgent=True,
                provenance=dict(prov)))
            if q != "me":
                self.net.add(Transition(
                    base, "discard", q, None, f"{q} discards a card", inputs=[(place, const(1)), (hand, const(1))],
                    outputs=list(moved), guards=list(after), urgent=True, provenance=dict(prov)))
                continue
            names = [c for c in sorted(self.definitions.get(q, {})) if f"hand:{q}:{c}" in self.net.places]
            hidden = Guard(hand, ">=", Lin(1.0, tuple((1.0, f"hand:{q}:{c}", False) for c in names)))
            unnamed = dict(inputs=[(place, const(1)), (hand, const(1))], outputs=list(moved), provenance=dict(prov))
            self.net.add(Transition(  # no named card in hand: no choice
                f"{base}:hidden", "discard", q, None, f"{q} discards a card the net does not name",
                guards=[hidden, *(Guard(f"hand:{q}:{c}", "<=", const(0)) for c in names), *after], urgent=True,
                **unnamed))  # type: ignore[arg-type]
            if names:
                self.net.add(Transition(
                    f"{base}:hidden?", "discard", q, None, f"{q} discards a card the net does not name",
                    guards=[hidden, *after], **unnamed))  # type: ignore[arg-type]
            if place.startswith("discardReq:"):
                self._named_request_discards(place, q, names)
            way_out = self.discard_unless.get(place)
            for c in names:
                named_in = [(hand, const(1)), (f"hand:{q}:{c}", const(1))]
                named_out = [*moved, (self.net.place(f"gy:{q}:{c}", "card", q), const(1))]
                self.net.add(Transition(
                    f"{base}:{c}", "discard", q, c, f"{q} discards {c}", inputs=[(place, const(1)), *named_in],
                    outputs=list(named_out), guards=list(after), provenance={**prov, "discards": c}))
                if way_out is not None and self._matches(self.definitions[q][c], way_out[2]):
                    # the way out: this one card for the whole count, before any other is discarded
                    self.net.add(Transition(
                        f"{base}:{c}~instead", "discard", q, c, f"{q} discards {c} instead",
                        inputs=[(place, way_out[1]), *named_in], outputs=list(named_out), guards=list(after),
                        provenance={**prov, "discards": c, "instead": True}))
        for t in self.net.transitions.values():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                # the discards are made as the effect resolves: no player gets priority (CR
                # 608.2) until the last one, so no land, cast, activation or tap comes between
                t.guards.extend(waits)

    def _named_request_discards(self, place: str, q: str, names: list[str]) -> None:
        """A move that asks one card of my hand (`discardReq`) and draws me no card has nothing to
        wait for: the move names the card at once, one
        variant per card of my list held in hand (`~discard:<card>`, from `hand:me:<card>` to my
        graveyard by name), and `~discard:none` for an empty hand. The move itself, which leaves
        the request to `discard_requests`, stays for a hand holding a card the net does not name
        (the hidden-card fallback)."""
        if not names:
            return
        hand = f"hand:{q}"
        named = Lin(1.0, tuple((1.0, f"hand:{q}:{c}", False) for c in names))
        for t in list(self.net.transitions.values()):
            asks = [w for p, w in t.outputs if p == place]
            if len(asks) != 1 or asks[0].constant() != 1.0 or "~discard:" in t.id or any(
                    p in {f"drawReq:{q}", hand} for p, _ in t.outputs):
                continue
            kept = [(p, w) for p, w in t.outputs if p != place]
            marked = {**t.provenance, "discardNamed": q}
            self.net.add(replace(
                t, id=f"{t.id}~discard:none", inputs=list(t.inputs), reads=list(t.reads), outputs=list(kept),
                resets=list(t.resets), transfers=list(t.transfers), provenance=dict(marked),
                guards=[*t.guards, Guard(hand, "<=", const(0))]))
            for c in names:
                self.net.add(replace(
                    t, id=f"{t.id}~discard:{c}", label=f"{t.label}, {q} discarding {c}",
                    inputs=[*t.inputs, (hand, const(1)), (f"hand:{q}:{c}", const(1))], reads=list(t.reads),
                    outputs=[*kept, (f"gy:{q}", const(1)), (f"discarded:{q}", const(1)),
                             (self.net.place(f"gy:{q}:{c}", "card", q), const(1))],
                    resets=list(t.resets), transfers=list(t.transfers), provenance={**marked, "discards": c},
                    guards=list(t.guards)))
            # the move itself: a hidden card in hand
            t.guards = [*t.guards, Guard(hand, ">=", named)]
            t.provenance = {**t.provenance, "discardNamed": q}

    def delves(self) -> None:
        """Delve (CR 702.66): each card its caster exiles from their graveyard as the spell is cast
        pays for {1} of its generic cost. One variant of each cast per number k of cards exiled,
        from 1 to the generic cost, the generic cost lowered by k (none with a cost reducer: what is
        left to pay is then no constant). The variant needs k cards in the graveyard and asks k
        exiles (`delveReq`), which come before anything else reads the graveyard or a step ends.
        Mine are my choice: by name for a card with a use there (a move reads it by name, or a rule
        of its own works from the graveyard: a trigger, a cast from it, dredge), unnamed for the
        others (forced when no card with a use is there). The opponent's are forced and unnamed:
        their named cards stay (more moves of theirs, never fewer)."""
        casts = [t for t in self.net.transitions.values() if t.kind == "cast" and t.side is not None
                 and t.generic is not None and "delve" in {str(a.get("kind")) for a in _keyword_abilities(
                     self.definitions.get(t.side, {}).get(str(t.card)) or {})}]
        sides = sorted({str(t.side) for t in casts})
        used: dict[str, list[str]] = {}
        for side in sides:
            gy = f"gy:{side}:"
            names = {p[len(gy):] for t in self.net.transitions.values()
                     for p in [*(a for a, _ in [*t.inputs, *t.reads]), *(g.place for g in t.guards)]
                     if p.startswith(gy)}
            names |= {name for name, definition in self.definitions.get(side, {}).items()
                      if any(isinstance(r, Mapping) and r.get("triggerZone") == "graveyard"
                             for r in definition.get("rules") or [])
                      or {str(a.get("kind")) for a in _keyword_abilities(definition)} & {*GRAVEYARD_CASTS, "dredge"}}
            used[side] = sorted(n for n in names if f"{gy}{n}" in self.net.places)
        for t in casts:
            generic = t.generic[1] if t.generic else None
            if not isinstance(generic, Lin) or generic.terms:
                self.net.unclassified["delve:reducedCost"] += 1
                continue
            side = str(t.side)
            request = self.net.place(f"delveReq:{side}", "rule", side)
            for k in range(1, int(generic.const) + 1):
                left = generic.const - k
                self.net.add(replace(
                    t, id=f"{t.id}+delve{k}", label=f"{t.label}, exiling {k} from the graveyard (delve)",
                    inputs=list(t.inputs), reads=list(t.reads), outputs=[*t.outputs, (request, const(float(k)))],
                    resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards, Guard(f"gy:{side}", ">=", const(float(k)))],
                    generic=(side, Lin(left, (), floor=0.0)) if left > 0 else None,
                    provenance={**t.provenance, "delve": k}))
        for side in sides:
            request, graveyard = f"delveReq:{side}", f"gy:{side}"
            if request not in self.net.places:
                continue
            exile = self.net.place(f"exile:{side}", "zone", side)
            waits = Guard(request, "<=", const(0), ORDER)
            for t in self.net.transitions.values():
                if t.kind == "pass" or any(p == graveyard or p.startswith(f"{graveyard}:")
                                           for p, _ in [*t.inputs, *t.reads]):
                    t.guards.append(waits)
            # each exile is one of the request's (`request`: the relaxation spends its count only)
            unnamed = dict(inputs=[(request, const(1)), (graveyard, const(1))], outputs=[(exile, const(1))],
                           provenance={"request": request})
            if side != "me":
                self.net.add(Transition(f"delve:{side}", "delve", side, None, f"{side} exiles a card (delve)",
                                        urgent=True, **unnamed))  # type: ignore[arg-type]
                continue
            kept = tuple((1.0, f"{graveyard}:{c}", False) for c in used[side])
            spare = Guard(graveyard, ">=", Lin(1.0, kept))
            self.net.add(Transition(  # no card with a use there: no choice
                f"delve:{side}:spare", "delve", side, None, f"{side} exiles a card with no use there (delve)",
                guards=[spare, *(Guard(p, "<=", const(0)) for _, p, _ in kept)], urgent=True,
                **unnamed))  # type: ignore[arg-type]
            if kept:
                self.net.add(Transition(
                    f"delve:{side}:spare?", "delve", side, None, f"{side} exiles a card with no use there (delve)",
                    guards=[spare], **unnamed))  # type: ignore[arg-type]
            for c in used[side]:
                self.net.add(Transition(
                    f"delve:{side}:{c}", "delve", side, c, f"{side} exiles {c} (delve)",
                    inputs=[(request, const(1)), (graveyard, const(1)), (f"{graveyard}:{c}", const(1))],
                    outputs=[(exile, const(1))], provenance={"delves": c, "request": request}))

    def _retargets(self, retarget: Mapping[str, tuple[Transition, str]], originals: Mapping[str, Transition]) -> None:
        """An enter trigger whose first target left before it was put on the stack takes another
        (CR 603.3d): one choice of mine per target its card's variants name, the permanent already
        there. It is not optional while one is left (my passes wait for it); with none left, it
        is removed from the stack."""
        for again, (base, side) in retarget.items():
            variants = [t for tid, t in originals.items() if self.target_bases.get(tid) is base]
            places: list[str] = []
            for t in variants:
                taken = _arc_difference(t.inputs, base.inputs)
                read = _arc_difference(t.reads, base.reads)
                places += [p for p, _ in (*taken, *read) if p.split(":", 1)[0] in BATTLEFIELD_ZONES
                           and p.split(":", 2)[2:] == [str(t.provenance.get("target"))]]
                self.net.add(Transition(
                    f"{t.id}~retarget", "trigger", t.side, t.card, f"{t.label} (its trigger's new target)",
                    inputs=[(again, const(1)), *taken], reads=read, guards=_guard_difference(t.guards, base.guards),
                    outputs=_arc_difference(t.outputs, base.outputs), transfers=list(t.transfers),
                    resets=list(t.resets), provenance={**t.provenance, "retarget": again}))
            self.net.add(Transition(
                f"{base.id}~notarget", "trigger", side, base.card, f"{base.label}: its trigger has no target",
                inputs=[(again, const(1))], guards=[Guard(p, "<=", const(0)) for p in sorted(set(places))],
                provenance={"retarget": again}))
            for t in self.net.transitions.values():
                if t.kind == "pass" and t.side == side:
                    t.guards.append(Guard(again, "<=", const(0)))

    def attach_at_once(self) -> None:
        """An Equipment's attach is chosen as its equip or trigger resolves, as the Engine asks
        for it: while a request (`equipReq`) is open, only the moves that answer one (a carrier,
        or staying put) and the urgent ones are enabled. A request left open would let the attach
        fire between any other moves, one search position per order. One prohibition guard per
        request (no request open): the relaxation ignores them, as it ignores every prohibition,
        since it never takes the request's token away and would hold every other move closed for
        good once an equip fired. Run last."""
        requests = sorted(p for p in self.net.places if p.startswith("equipReq:"))
        answered = {p for t in self.net.transitions.values() for p, _ in t.inputs if p in requests}
        if not requests or set(requests) - answered:
            return  # a request nothing answers would hold the game: leave the net as it is
        guards = [Guard(p, "<=", const(0), "prohibition") for p in requests]
        for t in self.net.transitions.values():
            if not t.urgent and not any(p in answered for p, _ in t.inputs):
                t.guards += guards

    def untaps_at_once(self) -> None:
        """"Untap up to N lands" is chosen in full as the spell resolves (CR 608.2): while its
        tokens (`untapLands`) are left, the moves of its controller wait but the untaps, the
        `:done` that drops the rest and the urgent ones. A token kept for later would untap a land
        tapped after the spell resolved. Prohibition guards (none left): the relaxation ignores
        them. Run last."""
        for side in sorted(self.untapped_lands):
            place = f"untapLands:{side}"
            guard = Guard(place, "<=", const(0), "prohibition")
            for t in self.net.transitions.values():
                if t.side == side and not t.urgent and not any(p == place for p, _ in t.inputs) and \
                        not any(g.place == place for g in t.guards):
                    t.guards.append(guard)

    def library_seen_leaves(self) -> None:
        """The cards a player has looked at and ordered on top of their library (`libSeen`) are
        the first to leave it: a move that takes cards from the library (a draw, a mill) takes
        as many from the seen ones, down to none. Run once every transition exists."""
        for t in self.net.transitions.values():
            for side in self.net.players:
                library, seen = f"lib:{side}", f"libSeen:{side}"
                taken = [w for p, w in t.inputs if p == library]
                if not taken or any(p == library for p, _ in t.outputs) or any(p == seen for p, _ in t.inputs):
                    continue
                t.inputs.append((seen, Least(taken[0], tokens(seen))))

    def milled_names(self) -> None:
        """A mill (cards from a library to its owner's graveyard) also moves the named card when
        the library left holds that name only: the milled cards are then known (the draws keep
        every outcome; a mill is no choice, so a library of several names moves none by name).
        Run once every transition exists."""
        big = 1e6
        named = {side: [p.split(":", 2)[2] for p in self.net.places if p.startswith(f"lib:{side}:")]
                 for side in self.net.players}
        for t in self.net.transitions.values():
            if t.kind == "draw":
                continue
            for side in self.net.players:
                library, yard = f"lib:{side}", f"gy:{side}"
                taken = [w for p, w in t.inputs if p == library]
                # a mill: what leaves the library (the same weight) reaches the graveyard
                if not taken or not any(p == yard and w is taken[0] for p, w in t.outputs):
                    continue
                names = named[side]
                if any(p.startswith(f"{library}:") for p, _ in t.inputs):
                    continue  # a move that names its card already
                for name in names:
                    # big while the library holds `name` only and no card on top is known (those
                    # are named by `known_library_order`), else 0
                    only = Lin(big, ((big, f"{library}:{name}", False), (-big, library, False),
                                     (-big, f"known:{side}", False)))
                    moved = Least(taken[0], only)
                    t.inputs.append((f"{library}:{name}", moved))
                    t.outputs.append((self.net.place(f"{yard}:{name}", "card", side), moved))

    def _library_reordered(self, t: Transition) -> str | None:
        """"shuffle" when the move's rule shuffles its controller's library for sure, "order" when
        it puts cards of it back in an order its controller chooses or may shuffle it ("look at
        the top N, put them back in any order, you may shuffle"), else None."""
        rules = (self.definitions.get(str(t.side), {}).get(str(t.card)) or {}).get("rules") or []
        rule = _node_at(rules, str(t.provenance.get("path") or ""))
        # a cast's path is its mana cost: the card's spell abilities
        found = [rule] if isinstance(rule, Mapping) and "effects" in rule else \
            [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] if t.kind == "cast" else []
        mine = {"controllerOf", "ownerOf", "you"}
        out: str | None = None
        for r in found:
            for effect, optional in _library_effects(r.get("effects")):
                zone = effect.get("zone") or effect.get("to") or {}
                if not isinstance(zone, Mapping) or zone.get("kind") != "library" or \
                        (zone.get("player") or {}).get("kind") not in mine:
                    continue
                if effect.get("kind") == "shuffleZone" and not optional:
                    return "shuffle"
                if effect.get("kind") == "shuffleZone" or \
                        (effect.get("kind") == "moveCards" and effect.get("order")):
                    out = "order"
        return out

    def known_library_order(self) -> None:
        """The cards a player knows on top of their library, in order (`top:side:depth:name`,
        `known_depth` deep, `known:side` of them; the reader fills them from the Engine's ordered
        library): a draw takes the known top card as itself (CR 121.1), the next one rising to the
        top; with none known, a draw is the chance it was. A move that takes a set number of cards
        from the top (a mill) moves the known ones up by that many; one that takes a card from
        anywhere in the library (a search, then a shuffle, CR 701.20) or an unset number forgets
        the order, and a search forgets the seen cards too (`libSeen`). Run once every transition
        exists."""
        depth_of = self.known_depth
        for side in self.net.players:
            library = f"lib:{side}"
            names = sorted(p.split(":", 2)[2] for p in self.net.places if p.startswith(f"{library}:"))
            if not names:
                continue
            known = self.net.place(f"known:{side}", "rule", side)
            stack = [[self.net.place(f"top:{side}:{depth}:{name}", "rule", side) for name in names]
                     for depth in range(1, depth_of + 1)]
            gone = self.net.place(f"topGone:{side}", "rule", side)

            def shift(k: int, stack: list[list[str]] = stack, gone: str = gone, width: int = len(names),
                      depth_of: int = depth_of) -> tuple[list[tuple[str, str]], list[str]]:
                """The known cards moved up by `k`: the top `k` leave, the rest rise."""
                transfers = [(place, gone) for level in stack[:k] for place in level]
                transfers += [(stack[depth + k][i], stack[depth][i]) for depth in range(depth_of - k)
                              for i in range(width)]
                return transfers, [gone]

            forget = [place for level in stack for place in level] + [known]
            for t in list(self.net.transitions.values()):
                top = t.provenance.get("toTop")
                if top in names and any(p == library for p, _ in t.outputs):
                    # a card put on top of the library: the known cards one deeper, it the known top
                    t.transfers += [(place, gone) for place in stack[-1]]
                    t.transfers += [(stack[depth][i], stack[depth + 1][i]) for depth in range(depth_of - 2, -1, -1)
                                    for i in range(len(names))]
                    t.resets.append(gone)
                    t.outputs += [(stack[0][names.index(str(top))], const(1)),
                                  (known, Least(const(1), Lin(float(depth_of), ((-1.0, known, False),), floor=0.0)))]
                    continue
                reordered = self._library_reordered(t) if t.side == side else None
                if reordered:
                    # its controller puts the top cards back in an order of their choice, or
                    # shuffles: which card is on top is no longer known (`libSeen` stays for a
                    # reorder, the same cards still on top)
                    t.resets += [*forget, *([f"libSeen:{side}"] if reordered == "shuffle" else [])]
                elif t.provenance.get("shuffles") == side:
                    # another player's spell shuffles this library (`named_searches`)
                    t.resets += [*forget, f"libSeen:{side}"]
                    continue
                taken = [w for p, w in t.inputs if p == library]
                if not taken or any(p == library for p, _ in t.outputs):
                    continue
                if t.kind == "draw":
                    t.guards.append(Guard(known, "<=", const(0), ORDER))  # the chance: nothing known on top
                    name = next((p.split(":", 2)[2] for p, _ in t.inputs if p.startswith(f"{library}:")), None)
                    if name is None:
                        continue
                    transfers, resets = shift(1)
                    self.net.add(Transition(
                        f"{t.id}@top", "draw", t.side, t.card, f"{t.label} (the known top card)",
                        inputs=[*t.inputs, (stack[0][names.index(name)], const(1)), (known, const(1))],
                        reads=list(t.reads), guards=t.guards[:-1], outputs=list(t.outputs),
                        transfers=[*t.transfers, *transfers], resets=[*t.resets, *resets],
                        urgent=t.urgent, priority=t.priority, provenance={**t.provenance, "knownTop": True}))
                    continue
                milled = any(p == f"gy:{side}" and w is taken[0] for p, w in t.outputs) or \
                    any(p == f"libOut:{side}" and w is taken[0] for p, w in t.outputs)
                count = taken[0].a if isinstance(taken[0], Least) else taken[0]
                fixed = int(count.const) if isinstance(count, Lin) and not count.terms else 0
                if milled and fixed >= 1:
                    k = min(fixed, depth_of)
                    if any(p == f"gy:{side}" for p, _ in t.outputs):
                        # the known cards among those milled reach the graveyard as themselves
                        for level in stack[:k]:
                            for i, place in enumerate(level):
                                card = names[i]
                                t.inputs.append((f"{library}:{card}", tokens(place)))
                                t.outputs.append((self.net.place(f"gy:{side}:{card}", "card", side), tokens(place)))
                    transfers, resets = shift(k)
                    t.inputs.append((known, Least(const(float(k)), tokens(known))))
                    t.transfers += transfers
                    t.resets += resets
                elif milled:
                    t.resets += forget
                else:  # a card picked from the library: it is shuffled after
                    t.resets += [*forget, f"libSeen:{side}"]

    def forced_triggers(self) -> None:
        """A triggered ability with nothing to choose (one way to resolve it: no target, no
        "you may", no mode) resolves without its controller's say: its transition is urgent, so
        no search can leave it pending (an opponent's "when this dies, each player loses 4 life"
        hits me in the middle of my turn; my own "when this dies, I lose 2" costs me even when a
        plan would rather skip it). Run last, once every transition exists."""
        consumers: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            for place, _ in t.inputs:
                if place.startswith("trig:"):
                    consumers[place].append(t)
        for ts in consumers.values():
            ts = [t for t in ts if not t.provenance.get("noTarget")]  # its no-target removal waits on none
            # the card a discard takes (`_named_discards`) is no choice of the trigger's: the
            # discarding player's, which the net leaves to the hand's order
            if len({t.id.split("~discard:", 1)[0] for t in ts}) == 1 and \
                    all(t.kind == "trigger" and t.id.startswith("trigger:") for t in ts):
                for t in ts:
                    t.urgent = True

    def _event_amount(self, t: Transition, place: str, amount: str | None) -> Transition:
        """A trigger that reads its event's value ("whenever you gain life, ... that much") takes
        it from a place the event fills with that value beside the trigger's token (`player_signals`):
        the trigger spends what is there. Two copies of the listener: the first takes all of it."""
        placeholder = f"bound:event:{amount}"
        if amount is None or not any(placeholder in w.places() for _, w in [*t.inputs, *t.outputs]):
            return t
        pooled = self.net.place(f"{place}:amount", "event", t.side)
        self.event_amounts[place] = pooled
        stats = {placeholder: tokens(pooled)}
        t.inputs = [*_bind_arcs(t.inputs, stats), (pooled, tokens(pooled))]
        t.outputs = _bind_arcs(t.outputs, stats)
        return t

    def _life_gain_plus(self, side: str, name: str, modifier: Mapping[str, Any]) -> bool:
        """"If <player> would gain life, they gain that much plus N instead" (a `replaceLifeGain`
        whose quantity adds an integer to the event's): recorded for `life_gain_bonuses`."""
        from .graph import other

        quantity = modifier.get("quantity") or {}
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        if quantity.get("kind") != "add" or left.get("kind") != "eventQuantity" or right.get("kind") != "integer":
            return False
        who = ((modifier.get("event") or {}).get("player") or {}).get("kind")
        players = [side] if who in {"controllerOf", "you"} else [other(side)] if who in {"opponentsOf", "opponent"} \
            else [] if who else [side, other(side)]
        for q in players:
            self.life_gain_plus.append((q, side, name, _number(right.get("value"))))
        return bool(players)

    def life_gain_bonuses(self) -> None:
        """Each life gain of a player grows by N per copy of a "that much plus N" card on the
        battlefield (CR 614.1a): a move that gains life (a constant or a count that may be 0, only
        when it is not) gains that much more. Run before `player_signals`, which reads the gain."""
        for q, side, name, plus in self.life_gain_plus:
            copies = Lin(0.0, tuple((plus, f"{zone}:{side}:{name}", False) for zone in ("bf", "tapped")))
            place = f"lifeGained:{q}"
            for t in self.net.transitions.values():
                gained = [w for p, w in t.outputs if p == place and w.constant() != 0]
                if not gained:
                    continue
                w = gained[0]
                if w.constant() is not None:
                    t.outputs.append((place, copies))
                elif isinstance(w, Lin):  # the bonus only when the gain is not 0
                    some = Lin(w.const * 1e6, tuple((c * 1e6, p, h) for c, p, h in w.terms))
                    t.outputs.append((place, Least(copies, some)))

    def draw_signals(self) -> None:
        """Each card a player draws (CR 121.2) fires the triggers that listen to that player's
        draws: one token per copy of the listening card on the battlefield. Every draw move gets
        it, whichever pass made it (an unseen card, a known top card), and once. Run last."""
        for t in self.net.transitions.values():
            if t.kind != "draw" or t.side not in self.net.players:
                continue
            fed = self.signal(f"cardDrawn:{t.side}")
            if not {p for p, _ in fed} & {p for p, _ in t.outputs}:
                t.outputs += fed

    def player_signals(self) -> None:
        """A player's life gain (each event, CR 119.9) and discard (each card discarded, CR
        701.9a) fire the triggers that listen to that player: one token per copy of the
        listening card on the battlefield, per card discarded. Draws: `draw_signals`."""
        for t in self.net.transitions.values():
            for side in self.net.players:
                gained = [w for p, w in t.outputs if p == f"lifeGained:{side}" and w.constant() != 0]
                if gained:
                    t.outputs += self.signal(f"lifeGained:{side}")
                    # the value, while a listener is there to take it (its trigger token's place)
                    t.outputs += [(self.event_amounts[place], Least(w, Lin(0.0, tuple((1e6, p, h) for _, p, h in self.on_battlefield(s, card).terms))))
                                  for place, s, card in self.listeners.get(f"lifeGained:{side}", [])
                                  if place in self.event_amounts for w in gained]
                for p, w in list(t.outputs):
                    if p != f"discarded:{side}":
                        continue
                    cards = w.constant() if w.constant() is not None else \
                        w.a.constant() if isinstance(w, Least) else None
                    if cards != 0:
                        t.outputs += [(place, Lin(0.0, tuple((c * (cards or 1.0), q, h) for c, q, h in weight.terms)))
                                      if isinstance(weight, Lin) else (place, weight)
                                      for place, weight in self.signal(f"playerDiscardedCard:{side}")]

    def combat_signals(self) -> None:
        """A creature's own combat triggers (CR 508.1m: when it attacks; CR 510.3a: when it deals
        combat damage to a player) get a token from its attack, from each of its unblocked
        hits (one per combat damage step) and from a strike that tramples over its blockers
        (when the excess is not 0); its block triggers from the blocks (`block_signals`)."""
        for place, side, name, event in self.combat_triggers:
            for t in self.net.transitions.values():
                if t.side != side or t.card != name:
                    continue
                if event == "declaredAttacker" and t.kind == "attack" or \
                        event == "combatDamageToPlayer" and t.kind == "hit" and t.id.startswith(f"hit:{side}:"):
                    t.outputs.append((place, const(1)))
                elif event == "combatDamageToPlayer" and t.kind == "strike":
                    # a blocked trampler's excess, or what it tramples over several blockers
                    excess = [w for p, w in t.outputs if p.startswith("lifeLost:") and p != f"lifeLost:{side}"]
                    if excess:
                        t.outputs.append((place, Least(const(1), excess[0])))
        self.block_signals()

    def block_signals(self) -> None:
        """A creature's own block triggers (`_block_event`) get tokens from the blocks: "whenever
        this becomes blocked by a creature" one per creature blocking it (CR 509.3d), from the
        first block (one creature, two with menace) and from each creature that joins it
        (`#help`), "by one or more" once, from the first block; "whenever this blocks" one per
        creature of the card that blocks. A filter on the
        other creature counts only the blockers (or the attacker) it accepts."""
        for place, side, name, (role, where, once) in self.block_triggers:
            for t in self.net.transitions.values():
                if t.kind != "block":
                    continue
                attacker = next((p.split(":", 2) for p, _ in (*t.inputs, *t.reads)
                                 if p.startswith(("atk:", "blockedKind:"))), None)
                if attacker is None:
                    continue
                _, p, a = attacker
                blockers = [(p_b.split(":", 2)[1], p_b.split(":", 2)[2], w.constant() or 0.0)
                            for p_b, w in t.inputs if p_b.startswith("bf:")]
                if role == "blockedBy":
                    if p != side or self.net.kinds.get((p, a), {}).get("card") != name:
                        continue
                    count = sum(n for q, b, n in blockers if self._block_partner(q, b, where))
                    if once:
                        count = min(count, 0.0 if t.id.endswith("#help") else 1.0)
                else:
                    count = sum(n for q, b, n in blockers if q == side and
                                self.net.kinds.get((q, b), {}).get("card") == name)
                    count = count if self._block_partner(p, a, where) else 0.0
                if count:
                    t.outputs.append((place, const(count)))

    def _block_partner(self, side: str, kind: str, where: Any) -> bool:
        """Whether the creature of `kind` passes a block trigger's filter on the other creature
        (no filter: any creature; a kind no list defines: only with no filter)."""
        if not where:
            return True
        info = self.net.kinds.get((side, kind), {})
        definition = self.definitions.get(side, {}).get(str(info.get("card") or kind))
        return definition is not None and self.kind_accepts(definition, info, where)

    def undying_returns(self) -> None:
        """Undying (CR 702.93a): when a creature with undying dies, if it had no +1/+1 counters on
        it, it returns to the battlefield under its owner's control with a +1/+1 counter. It
        returns as `counted_kind` 1, a kind of its own with the counter in its body; a death of a
        kind with counters (`counted`) fires nothing (`zone_change_signals`). Nothing to choose:
        the return is urgent (`forced_triggers`)."""
        for side in self.net.players:
            for card, definition in self.definitions.get(side, {}).items():
                if (side, card) not in self.net.kinds or self.net.kinds[(side, card)].get("counted") or \
                        not any(a.get("kind") == "undying" for a in _keyword_abilities(definition)):
                    continue
                place = self.net.place(f"trig:{side}:{card}:undying", "event", side, "dies without counters")
                self.watchers.append({"place": place, "side": side, "card": card, "self": True, "sides": None,
                                      "where": None, "another": False, "died": True, "bare": "+1/+1"})
                back = counted_kind(self.net, side, card, 1)
                self.net.add(Transition(
                    f"trigger:{side}:{card}:undying", "trigger", side, card, f"{card} returns (undying)",
                    inputs=[(place, const(1)), (f"gy:{side}:{card}", const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"new:{side}:{back}", const(1)), (f"perms:{side}", const(1)),
                             (f"creatures:{side}", const(1))],
                    provenance={"card": card, "keyword": "undying", "path": "rules.keywordAbility"}))

    def persist_returns(self) -> None:
        """Persist (CR 702.79a): when a creature with persist dies, if it had no -1/-1 counters on
        it, it returns to the battlefield under its owner's control with a -1/-1 counter. Like
        undying (`undying_returns`), it returns as `counted_kind` -1, a kind of its own with the
        counter in its body; a death of that kind fires nothing (`zone_change_signals`), nor one
        of a kind holding -1/-1 counters (`mctr:`) put by an effect. A +1/+1 counter put on the
        returned kind cancels its -1/-1 counter (CR 704.5q, `persist_cancels`): the creature is
        of its card's kind again, and persists again. A card with toughness 1 would return as a
        0/0 and die at once: the net does not build its return (a kind's toughness is at least 1)."""
        for side in self.net.players:
            for card, definition in self.definitions.get(side, {}).items():
                if (side, card) not in self.net.kinds or self.net.kinds[(side, card)].get("counted") or \
                        not any(a.get("kind") == "persist" for a in _keyword_abilities(definition)):
                    continue
                if self.net.kinds[(side, card)]["toughness"] <= 1:
                    self.net.unclassified["persist:toughness1"] += 1
                    continue
                place = self.net.place(f"trig:{side}:{card}:persist", "event", side, "dies without -1/-1 counters")
                self.watchers.append({"place": place, "side": side, "card": card, "self": True, "sides": None,
                                      "where": None, "another": False, "died": True, "bare": "-1/-1"})
                back = counted_kind(self.net, side, card, -1)
                self.net.add(Transition(
                    f"trigger:{side}:{card}:persist", "trigger", side, card, f"{card} returns (persist)",
                    inputs=[(place, const(1)), (f"gy:{side}:{card}", const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"new:{side}:{back}", const(1)), (f"perms:{side}", const(1)),
                             (f"creatures:{side}", const(1))],
                    provenance={"card": card, "keyword": "persist", "path": "rules.keywordAbility"}))
                self.persist_cancels(side, back)

    def persist_cancels(self, side: str, kind: str) -> None:
        """A +1/+1 counter on a creature of a kind with a -1/-1 counter in its body (`counted_kind`
        -1) and a -1/-1 counter cancel (CR 704.5q, a state-based action): the creature moves to
        the kind it was counted from, the +1/+1 counter (`ctr:`) and the bonus it gave (`boost`,
        `tough`) gone with the -1/-1 counter. One creature per firing, in each zone it may be in."""
        info = self.net.kinds[(side, kind)]
        base = str(info.get("uncounted") or "")
        if (side, base) not in self.net.kinds or (info.get("counted") or 0) >= 0:
            return
        plus = self.net.place(f"ctr:{side}:{kind}", "rule", side)
        for zone in IDLE_ZONES:  # in combat, once it leaves it (a block pair holds its kind)
            self.net.add(Transition(
                f"cancel:{side}:{kind}@{zone}", "clear", side, info.get("card"),
                f"a +1/+1 and a -1/-1 counter on {kind} cancel", urgent=True,
                inputs=[(f"{zone}:{side}:{kind}", const(1)), (plus, const(1)),
                        (f"boost:{side}:{kind}", const(1)), (f"tough:{side}:{kind}", const(1))],
                outputs=[(f"{zone}:{side}:{base}", const(1))],
                provenance={"card": info.get("card"), "path": "counterAnnihilation", "kind": kind}))

    def zone_change_signals(self) -> None:
        """A permanent leaving the battlefield fires the dies / leaves triggers that watch it.

        Read once every transition is built, from its arcs: a transition that takes a permanent
        off a side's count (`perms`, not given back) moves the permanent it consumes from a
        battlefield place (or, for a combat death, the creature whose damage it reads) to the
        zone its outputs name: the graveyard (a creature there "dies"; a token too), exile, hand
        or library. Each trigger watching that permanent gets a token: its own trigger (one per
        leaving copy) or a watcher (one per copy of the watching card in play; "another" leaves
        the watcher out when it is the one leaving)."""
        if not self.watchers:
            return
        for t in list(self.net.transitions.values()):
            for side, kind, zone in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature")
                died = zone == "gy" and creature
                for w in self.watchers:
                    if w["died"] and not died:
                        continue
                    leaving_self = side == w["side"] and card == w["card"]
                    if w.get("bare") and info is not None and (info.get("counted") or 0) * (1 if w["bare"] == "+1/+1" else -1) > 0:
                        continue  # it had +1/+1 counters (undying) or -1/-1 counters (persist) on it
                    if w["self"]:
                        if leaving_self:  # split per kind when it reads the kind that left
                            held = f"mctr:{side}:{kind}"
                            t.outputs.append(((w.get("kinds") or {}).get(kind, w["place"]), Unless(held, const(1))
                                              if w.get("bare") == "-1/-1" and held in self.net.places else const(1)))
                        continue
                    where, counter = _counter_filter(w["where"])
                    if side not in w["sides"] or not self._watched(side, card, creature, where):
                        continue
                    # the watcher's copies there as the event began: those that died with it in
                    # the same check too (`dying:`, CR 603.10a)
                    dying = f"dying:{w['side']}:{w['card']}"
                    presence: Expr = Lin(-1.0 if (w["another"] and leaving_self) else 0.0,
                                         tuple((1.0, f"{z}:{w['side']}:{w['card']}", False) for z in BATTLEFIELD_ZONES) +
                                         (((1.0, dying, False),) if dying in self.net.places else ()),
                                         floor=0.0)
                    if counter is not None:
                        # "a creature with a counter on it": its kind's counters (`ctr:`, `mctr:`)
                        held = f"{'ctr' if counter == '+1/+1' else 'mctr'}:{side}:{kind}"
                        if held not in self.net.places:
                            continue
                        presence = Least(presence, Lin(0.0, ((BIG_GUARD, held, False),), floor=0.0))
                    fired = w["place"]
                    if fired in self.card_triggers:
                        # it acts on the card that left: none for a token (it ceases to exist)
                        if info is not None and (info.get("token") or not info.get("cardCopy")):
                            continue
                        fired = self.card_trigger(fired, side, card, zone)
                        if fired is None:
                            continue
                    t.outputs.append((fired, presence))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def until_returns(self) -> None:
        """A card exiled until its source leaves the battlefield (CR 610.3a) returns under its
        owner's control as soon as no copy of the source is there, whatever took it away (it died,
        was exiled, returned to hand or sacrificed): an urgent move read on the source's absence,
        not on the move that took it. It is a new object (CR 400.7), untapped and just arrived, and
        its enter triggers fire (`_picked_enter`). Which copy of a source holds which card is not
        told apart: with two copies, the cards wait for the last one to leave. An Aura is not
        returned (it would be attached as it enters): it stays in exile."""
        for place in sorted(self.until_links):
            _, side, card, q, name = place.split(":", 4)
            definition = self.definitions.get(q, {}).get(name)
            if definition is None or _is_type(definition, "Aura") or \
                    "Aura" in str(definition.get("typeLine") or ""):
                self.net.unclassified["untilSourceLeaves:notReturned"] += 1
                continue
            t = self.net.add(Transition(
                f"until:{side}:{card}:{q}:{name}", "return", q, name, f"{name} returns ({card} has left)", urgent=True,
                inputs=[(place, const(1)), (f"exile:{q}", Least(const(1), tokens(f"exile:{q}")))],
                guards=[self._presence_guard(side, card, False)], outputs=self.enter_arcs(q, name, definition),
                provenance={"card": name, "returns": name, "picks": name, "source": card}))
            self._picked_enter(t)

    def damage_signals(self) -> None:
        """"Whenever this creature is dealt damage" (CR 120.3, 603.2): a token on its trigger
        place from each move that deals damage to a creature of its card's kinds on its side:
        combat strikes and assigned shares and fights (marked on `dmg:`), pings and burn (marked,
        or lethal: the variant that takes the creature away), damage to each creature (its fates).
        A `combatOnly` trigger reads only combat damage (`strike`), a `noncombatOnly` one the rest.
        Damage of 0 is no damage dealt (CR 120.8). Run once every move that deals damage is built."""
        for place, side, card, event in self.damage_triggers:
            kinds = {kind for (s, kind), info in self.net.kinds.items()
                     if s == side and str(info.get("card") or kind) == card}
            for t in list(self.net.transitions.values()):
                combat = t.kind == "strike"
                if event.get("combatOnly") and not combat or event.get("noncombatOnly") and combat:
                    continue
                dealt = self._damage_dealt(t, side, kinds)
                if dealt is not None:
                    t.outputs.append((place, dealt))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), place]}

    def _damage_dealt(self, t: Transition, side: str, kinds: set[str]) -> Expr | None:
        """One when `t` deals damage to a creature of `kinds` of `side` (at most one per move;
        read on the amount when it may be 0), else None."""
        for place, weight in t.outputs:
            zone, _, rest = place.partition(":")
            q, _, kind = rest.partition(":")
            if zone == "dmg" and q == side and kind in kinds:
                amount = weight.constant()
                if amount is not None:
                    return const(1) if amount > 0 else None
                return Least(const(1), weight)
        target = t.provenance.get("target")
        if t.provenance.get("effect") == "dealDamage" and target in kinds and \
                any(p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":", 2)[1:] == [side, str(target)]
                    for p, _ in t.inputs):
            return const(1)  # lethal: the creature it takes away was dealt the damage
        if any(t.id.startswith(f"swept:{side}:{kind}:{fate}") for kind in kinds for fate in ("dies", "finished")):
            return const(1)  # damage to each creature, lethal
        return None

    def sagas(self) -> None:
        """Sagas (CR 714): `lore:side:Saga:n` counts the Sagas of a kind with n lore counters. One
        enters with a counter (its chapter 1 triggers); each precombat main phase of its
        controller adds one (the next chapter triggers); once its last chapter has triggered and
        left the stack, it is sacrificed (CR 714.4)."""
        for (side, name), chapters in sorted(self.saga_chapters.items()):
            definition = self.definitions.get(side, {}).get(name) or {}
            final = max([int(_number((rule.get("finalChapter") or {}).get("value")))
                         for rule in definition.get("rules") or [] if isinstance(rule, Mapping)
                         and rule.get("marker") == "sagaProgression"] or [max(c for c, _ in chapters)])
            lore = [f"lore:{side}:{name}:{n}" for n in range(final + 1)]
            for place in lore[1:]:
                self.net.place(place, "counter", side)

            def fills(n: int, weight: Expr, chapters: list[tuple[int, str]] = chapters) -> list[tuple[str, Expr]]:
                return [(place, weight) for chapter, place in chapters if chapter == n]

            here = {f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES}
            for t in list(self.net.transitions.values()):
                if any(p in here for p, _ in t.inputs) or t.kind == "pass":
                    continue
                entered = [w for p, w in t.outputs if p in here]
                for weight in entered:  # it enters with its first lore counter
                    t.outputs += [(lore[1], weight), *fills(1, weight)]
            passed = self.net.transitions.get(f"pass:{side}:draw")
            if passed is not None:
                # precombat main: a lore counter on each (CR 714.3b), last chapter first so a
                # Saga moves one chapter only
                for n in range(final - 1, 0, -1):
                    passed.outputs += fills(n + 1, tokens(lore[n]))
                    passed.transfers.append((lore[n], lore[n + 1]))
            last = [place for chapter, place in chapters if chapter == final]
            self.net.add(Transition(
                f"saga:{side}:{name}:sacrificed", "sacrifice", side, name, f"{name} is sacrificed (last chapter)",
                urgent=True, guards=[Guard(place, "<=", const(0)) for place in last],
                inputs=[(lore[final], const(1)), (f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1))],
                outputs=[(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))],
                provenance={"card": name, "saga": final}))

    def delayed_exile_moves(self) -> None:
        """"At the beginning of the next end step, exile the tokens": once its controller's end
        step comes, each token owed (`delayed:side:kind:step`) leaves the battlefield from
        wherever it is (a token exiled ceases to exist); one owed with none of its kind left (it
        died first) is forgotten."""
        for owner, token, step in sorted(self.delayed_exiles):
            owed = f"delayed:{owner}:{token}:{step}"
            now = Guard(phase_place(owner, step), ">=", const(1))
            for zone in (*IDLE_ZONES, "atk"):
                self.net.add(Transition(
                    f"delayed:{owner}:{token}:{step}:exile{'' if zone == 'bf' else '@' + zone}", "exile", owner, token,
                    f"{token} is exiled ({step})", urgent=True, guards=[now],
                    inputs=[(owed, const(1)), (f"{zone}:{owner}:{token}", const(1)),
                            (f"creatures:{owner}", const(1)), (f"perms:{owner}", const(1))],
                    outputs=[(f"exile:{owner}", const(0))],  # to exile (it ceases to exist there)
                    provenance={"card": token, "delayed": step}))
            left = Lin(0.0, tuple((1.0, f"{zone}:{owner}:{token}", False) for zone in (*IDLE_ZONES, "atk")), floor=0.0)
            self.net.add(Transition(
                f"delayed:{owner}:{token}:{step}:gone", "clear", owner, token, f"no {token} left to exile",
                urgent=True, guards=[now, Guard(owed, ">=", const(1)), Guard(f"bf:{owner}:{token}", "<=", Lin(
                    0.0, tuple((-c, p, h) for c, p, h in left.terms if p != f"bf:{owner}:{token}"), floor=-BIG_GUARD))],
                inputs=[(owed, tokens(owed))]))

    def delayed_return_moves(self) -> None:
        """"When this dies, return it to its owner's hand at the beginning of the next end step"
        (`_delayed_return_step`): once that step of either player comes (CR 603.7), the card owed
        (`returns:side:card:step`) goes from its owner's graveyard to their hand, where it may be
        used at once (discarded as a cost); one no longer in the graveyard (exiled) is forgotten.
        Approximation: one that dies during that very step returns in it, not at the next one."""
        from .graph import other

        for side, name, step in sorted(self.delayed_returns):
            owed = f"returns:{side}:{name}:{step}"
            grave = self.net.place(f"gy:{side}:{name}", "card", side)
            now = Guard(phase_place(side, step), ">=",
                        Lin(1.0, ((-1.0, phase_place(other(side), step), False),), floor=-BIG_GUARD))
            self.net.add(Transition(
                f"{owed}:return", "return", side, name, f"{name} returns to its owner's hand ({step})", urgent=True,
                guards=[now], inputs=[(owed, const(1)), (grave, const(1)), (f"gy:{side}", const(1))],
                outputs=[(self.net.place(f"hand:{side}:{name}", "card", side), const(1)), (f"hand:{side}", const(1))],
                provenance={"card": name, "delayed": step}))
            self.net.add(Transition(
                f"{owed}:gone", "clear", side, name, f"no {name} left to return", urgent=True,
                guards=[now, Guard(owed, ">=", const(1)), Guard(grave, "<=", const(0))],
                inputs=[(owed, tokens(owed))]))

    def attached_death_signals(self) -> None:
        """"When the creature this is attached to dies": every move that puts a creature of a kind
        into the graveyard fires the trigger of each Aura (`enchants:`) or Equipment (`carry:`) of
        that name linked to the kind, once. Which creature of a kind dies is not told apart: with
        a link to the kind, the one that dies may be the one it is attached to. Run once every move
        that takes a creature away is built."""
        if not self.attached_deaths:
            return
        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                if (q, kind) not in self.net.kinds:
                    continue
                info = self.net.kinds[(q, kind)]
                for place, side, name in self.attached_deaths:
                    if zone not in self.attached_zones.get(place, {"gy"}):
                        continue
                    links = [p for p in (f"enchants:{side}:{name}:{q}:{kind}",
                                         *([f"carry:{side}:{name}:{kind}"] if q == side else []))
                             if p in self.net.places]
                    if not links:
                        continue
                    fired = place
                    if place in self.card_triggers:
                        # "return that card": the card the creature was (none for a token)
                        split = None if info.get("token") or not info.get("cardCopy") else \
                            self.card_trigger(place, q, str(info.get("card")), zone)
                        if split is None:
                            continue
                        fired = split
                    t.outputs.append((fired, Least(const(1), Lin(0.0, tuple((1.0, p, False) for p in links)))))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def copy_token_kinds(self) -> None:
        """The kinds of the token copies a trigger makes of the card its event names ("create a
        token that's a copy of it, except it's 1/1", `_event_card_plan`): one per creature card of
        its controller's the event may name, registered with the cards' own kinds so every move
        that enumerates kinds sees them."""
        for side in ("me", "opponent"):
            for definition in self.definitions[side].values():
                for rule in definition.get("rules") or []:
                    plan = _event_card_plan(rule) if isinstance(rule, Mapping) and \
                        rule.get("kind") == "triggeredAbility" else None
                    if plan is None or not plan["copied"]:
                        continue
                    event = rule.get("event") or {}
                    events = event.get("events") if event.get("kind") == "oneOf" else [event]
                    filters = [item.get("where") for item in events or [] if isinstance(item, Mapping)]
                    for card, copied in self.definitions[side].items():
                        info = self.net.kinds.get((side, card))
                        if info is None or info.get("token") or not _is_type(copied, "Creature") or \
                                not any(not where or self._matches(copied, where) for where in filters or [None]):
                            continue
                        self.copy_kind(side, card, plan["copy"])

    def copy_kind(self, side: str, card: str, body: tuple[float, float] | None) -> str:
        """The kind of a token copy of `card` (CR 707.2): its keywords, the body the copy's
        exception sets (`body`, else the card's), a token (it ceases to exist as it leaves)."""
        definition = self.definitions.get(side, {}).get(card) or {}
        power, toughness = body if body is not None else (_power(definition), _toughness(definition))
        kind = f"token:{card}:copy:{power:g}x{toughness:g}"
        if (side, kind) not in self.net.kinds:
            register_kind(self.net, side, kind, power=power, toughness=toughness, keywords=_keywords(definition),
                          card=card)
            self.net.kinds[(side, kind)].update(copyOf=card)
        return kind

    def _enter_triggers(self, side: str, card: str) -> tuple[list[tuple[str, Expr]], list[tuple[str, Expr]]]:
        """The enter triggers of `card` as it enters by a move that is not its cast (as
        `picked_enters` reads them): the arcs of those with nothing to choose, and a place on the
        stack for each with a target or a condition (`_pending_enter`)."""
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        for k, (ins, outs, more) in enumerate(self.etb.get(f"{side}:{card}", [])):
            if more:
                outputs.append((self._pending_enter(side, card, k, ins, outs, more), const(1)))
                continue
            inputs += list(ins)
            outputs += list(outs)
        for k, ((ins, outs, more), (place, least)) in enumerate(self.etb_if.get(f"{side}:{card}") or []):
            outputs.append((self._pending_enter(side, card, f"if{k}", ins, outs, more, condition=(place, least)),
                            const(1)))
        return inputs, outputs

    def card_trigger(self, place: str, q: str, card: str, zone: str) -> str | None:
        """The trigger place of `place` (a trigger acting on the card its event names,
        `card_triggers`) for the card `card` of `q` that left the battlefield to `zone`, and its
        resolution, built once: the card moves from that zone ("exile it", "return that card to
        the battlefield" with its enter triggers, "return it to its owner's hand"), then a token
        copy of it enters ("If you do, create a token that's a copy of it", with the card's enter
        triggers, CR 707.2). A move needs the card still there; with it gone the trigger does
        nothing. None (not built) for another player's card, a card in another zone than the
        graveyard or exile, or a copy of a noncreature card."""
        spec = self.card_triggers[place]
        side, name, index, plan = spec["side"], spec["card"], spec["index"], spec["plan"]
        definition = self.definitions.get(q, {}).get(card)
        copy = bool(plan["copied"])
        if q != side or definition is None or zone not in {"gy", "exile"} or \
                (copy and not _is_type(definition, "Creature")):
            self.net.unclassified["trigger:eventCard:notBuilt"] += 1
            return None
        at = f"{place}@{card}" + ("" if zone == "gy" else f":{zone}")
        if at in self.net.places:
            return at
        self.net.place(at, "event", side, f"{self.net.places[place].label} ({card})")
        held = [(f"gy:{q}:{card}", const(1)), (f"gy:{q}", const(1))] if zone == "gy" else [(f"exile:{q}", const(1))]
        inputs: list[tuple[str, Expr]] = [(at, const(1))]
        outputs: list[tuple[str, Expr]] = []
        to = plan["to"]
        if to is not None:
            inputs += held
            if to == "exile":
                outputs.append((f"exile:{q}", const(1)))
            elif to == "hand":
                outputs += [(f"hand:{q}:{card}", const(1)), (f"hand:{q}", const(1))]
            else:  # the battlefield, under its controller's control: it enters as itself
                ins, outs = self._enter_triggers(q, card)
                inputs += ins
                outputs += [*self.enter_arcs(q, card, definition), *outs]
        if copy:
            token = self.copy_kind(q, card, plan["copy"])
            info = self.net.kinds[(q, token)]
            ready = "haste" in info["keywords"]
            outputs += [(f"creatures:{q}", const(1)), (f"perms:{q}", const(1)),
                        (f"{'bf' if ready else 'new'}:{q}:{token}", const(1)),
                        *([(f"artifacts:{q}", const(1))] if _is_type(definition, "Artifact") else []),
                        *self._tokens_enter(q, token, const(1), {"Creature", *_permanent_types(definition)})]
            ins, outs = self._enter_triggers(q, card)
            inputs += ins
            outputs += outs
        suffix = f"@{card}" + ("" if zone == "gy" else f":{zone}")
        provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects", "eventCard": card}
        t = self.net.add(Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name,
            f"{name} trigger ({card}{'' if zone == 'gy' else ', ' + zone})", inputs=inputs, outputs=outputs,
            urgent=not plan["optional"], provenance=provenance))
        if plan["optional"]:
            self.net.add(Transition(
                f"{t.id}:declined", "trigger", side, name, f"{name} trigger declined ({card})",
                inputs=[(at, const(1))], provenance={**provenance, "declined": True}))
        elif to is not None:
            # the card has left the zone it was put into: the trigger does nothing (CR 400.7)
            self.net.add(Transition(
                f"{t.id}:gone", "trigger", side, name, f"{name} trigger ({card} gone)", urgent=True,
                inputs=[(at, const(1))], guards=[Guard(held[0][0], "<=", const(0))],
                provenance={**provenance, "declined": True}))
        return at

    def _installs(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """The triggers an ability creates until end of turn ("whenever a creature dies this turn,
        ...", `installCreatedTrigger`, CR 603.7): each one it resolves sets a listener place
        `installed:` (cleared at cleanup, `add_control_net`), whose events fire the created
        trigger once per listener (`installed_signals`, `installed_triggers`). Another lifetime or
        a trigger that fires once is not built."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        if not 0 <= index < len(rules):
            return []
        out: list[tuple[str, Expr]] = []
        for n, (path, node) in enumerate(p for p in _paths(rules[index], f"rules[{index}]")
                                         if p[1].get("kind") == "installCreatedTrigger"):
            event = node.get("event") or {}
            if (node.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn" or node.get("oneShot") or \
                    event.get("kind") not in LEAVE_EVENTS or (event.get("object") or {}).get("kind"):
                self.net.unclassified[f"installCreatedTrigger:{event.get('kind')}"] += 1
                continue
            listener = f"installed:{side}:{name}:{index}:{n}"
            if listener not in self.installed:
                self.net.place(listener, "rule", side, "a created trigger until end of turn", conserved=False)
                pending = self.net.place(f"trig:{side}:{name}:{index}:installed{n}", "event", side,
                                         "dies" if event.get("kind") == "permanentDied" else "leaves the battlefield")
                self.installed[listener] = {"side": side, "card": name, "index": index, "path": path,
                                            "pending": pending, "event": event, "effects": node}
            out.append((listener, const(1)))
        return out

    def installed_triggers(self) -> None:
        """The resolution of each trigger an effect created (`_installs`): its effects' arcs (a
        -1/-1 on each other creature shrinks their kinds, `_team_pump`), one variant per target."""
        for listener, spec in list(self.installed.items()):
            side, name, index = spec["side"], spec["card"], spec["index"]
            self._only_path = f"{spec['path']}.effects"
            try:
                inputs, outputs, picks = self.effect_arcs(side, name, index)
            finally:
                self._only_path = None
            provenance = {"card": name, "ability": index, "path": spec["path"], "installed": listener}
            base = Transition(
                f"trigger:{side}:{name}:{index}:{spec['pending'].rsplit(':', 1)[1]}", "trigger", side, name,
                f"{name} created trigger ({self.net.places[spec['pending']].label})",
                inputs=[(spec["pending"], const(1)), *inputs], outputs=list(outputs), provenance=provenance)
            for variant in self.expand_picks(base, picks):
                self.net.add(variant)
            if _optional(spec["effects"]):
                self.net.add(Transition(f"{base.id}:declined", "trigger", side, name, f"{base.label} declined",
                                        inputs=[(spec["pending"], const(1))],
                                        provenance={**provenance, "declined": True}))

    def installed_signals(self) -> None:
        """A permanent leaving the battlefield (a creature dying: destroyed, sacrificed, in combat
        or with no toughness left, `zero_toughness_dies`) fires each created trigger whose event
        it matches, once per listener set (`_installs`). Run once every move that takes a
        permanent away is built."""
        from .graph import other

        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                info = self.net.kinds.get((q, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(q, {}).get(card, {}), "Creature")
                for listener, spec in self.installed.items():
                    event, side = spec["event"], spec["side"]
                    if event.get("kind") == "permanentDied" and not (zone == "gy" and creature):
                        continue
                    player = (event.get("player") or {}).get("kind")
                    sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                        [side] if player in {"controllerOf", "you"} else [side, other(side)]
                    where, _ = _counter_filter(event.get("where"))
                    if q not in sides or not self._watched(q, card, creature, where) or \
                            (event.get("excludeSource") and q == side and card == spec["card"]):
                        continue
                    t.outputs.append((spec["pending"], tokens(listener)))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), spec["pending"]]}

    def anthems_leave(self) -> None:
        """A permanent whose static gives other creatures a lasting +X/+Y (`presence` on their
        kinds' `boost` and `tough`) takes it back as it leaves the battlefield (CR 611.3a); the
        +X/+Y its other copies got from it, only when one of them stays (read before it leaves).
        A counter replacement's "plus N" (`ctrPlus`) goes with its source the same way."""
        others = {(side, card): (power, toughness, zones) for side, card, power, toughness, zones in self.anthem_others}
        for t in list(self.net.transitions.values()):
            for side, kind, _ in self._leaving(t):
                card = str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)
                own = others.get((side, card))
                for place, weight in self.net.cards.get(f"{side}:{card}", {}).get("presence", []):
                    if place.startswith("ctrPlus:") and weight.constant():
                        t.inputs.append((place, Least(weight, tokens(place))))
                        continue
                    if place.split(":", 1)[0] not in ("boost", "tough") or \
                            own is not None and place in (f"boost:{side}:{card}", f"tough:{side}:{card}"):
                        continue
                    amount = weight.constant()
                    if amount:
                        t.outputs.append((place, carried_const(-amount)))
                if own is None:
                    continue
                power, toughness, zones = own
                for place, amount in ((f"boost:{side}:{card}", power), (f"tough:{side}:{card}", toughness)):
                    if amount > 0:
                        # -X when a copy stays: max(-X, X - X * copies there before it leaves)
                        t.outputs.append((place, Lin(amount, tuple((-amount, z, False) for z in zones), floor=-amount)))

    def permanent_counters_leave(self) -> None:
        """The counters on a card's permanents (`pctr:side:card:counter`) leave with the last of
        them (a new object, CR 400.7): once no permanent of the card is on the battlefield, in any
        zone or as any creature kind of it."""
        for place in sorted(p for p in self.net.places if p.startswith("pctr:")):
            _, side, rest = place.split(":", 2)
            card = rest.rsplit(":", 1)[0]
            kinds = [kind for (q, kind), info in self.net.kinds.items() if q == side and info.get("card") == card]
            zones = [z for z in (*(f"{zone}:{side}:{card}" for zone in IDLE_ZONES),
                                 *(f"{zone}:{side}:{kind}" for kind in kinds for zone in BATTLEFIELD_ZONES))
                     if z in self.net.places]
            zones = list(dict.fromkeys(zones))
            if not zones:
                continue
            rest_of = tuple((-1.0, z, False) for z in zones[1:])
            self.net.add(Transition(
                f"{place}:leaves", "clear", side, card, f"the counters on {card} leave with it", urgent=True,
                guards=[Guard(place, ">=", const(1e-9)), Guard(zones[0], "<=", Lin(0.0, rest_of, floor=-1e9))],
                inputs=[(place, tokens(place))]))

    def artifacts_leave(self) -> None:
        """An artifact creature that leaves the battlefield (it dies in combat, it is destroyed,
        sacrificed, exiled or bounced) leaves its controller's artifact count too, as it entered
        it (`enter_arcs`); a land that is a creature (`_animation`) its land count. Run once every
        move that takes a creature away is built."""
        for t in self.net.transitions.values():
            for side, kind, _ in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                definition = self.definitions.get(side, {}).get(str((info or {}).get("card") or kind)) or {}
                for card_type, count in (("Artifact", f"artifacts:{side}"), ("Land", f"lands:{side}")):
                    if info is None or not _is_type(definition, card_type) or any(p == count for p, _ in t.inputs):
                        continue
                    t.inputs.append((count, Least(const(1), tokens(count))))

    def left_this_turn(self) -> None:
        """Every move that takes a permanent of a player's off the battlefield counts it in that
        player's `leftThisTurn` (read by "if a permanent you controlled left the battlefield this
        turn", reset at the turn's start). Run once every move that takes a permanent away is built."""
        for t in self.net.transitions.values():
            for side, kind, zone in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                card = str((info or {}).get("card") or kind)
                if zone == "gy" and (info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature")):
                    # a creature of the player's died: "if a creature died this turn" (morbid)
                    t.outputs.append((f"creaturesDied:{side}", const(1)))
            for side in {side for side, _, _ in self._leaving(t)}:
                taken = [w for p, w in t.inputs if p == f"perms:{side}"]
                given = sum(w.constant() or 1.0 for p, w in t.outputs if p == f"perms:{side}")
                # one input of the count and none back: as many as it takes (a sweep's included)
                gone = taken[0] if len(taken) == 1 and not given else \
                    const(max(1.0, sum(w.constant() or 1.0 for w in taken) - given))
                t.outputs.append((f"leftThisTurn:{side}", gone))

    def _leaving(self, t: Transition) -> list[tuple[str, str, str]]:
        """(side, kind or card, destination zone) of each permanent `t` takes off the battlefield."""
        out = []
        for side in self.net.players:
            taken = sum(w.constant() or 1.0 for p, w in t.inputs if p == f"perms:{side}")
            given = sum(w.constant() or 1.0 for p, w in t.outputs if p == f"perms:{side}")
            if taken <= given:
                # another permanent entering as one leaves (a creature whose cast returns one of
                # mine to hand): the one taken from the battlefield to a named zone has left
                for p, w in t.inputs:
                    zone, _, rest = p.partition(":")
                    owner, _, held = rest.partition(":")
                    if zone not in BATTLEFIELD_ZONES or owner != side or not held or (w.constant() or 0) <= 0:
                        continue
                    card = (self.net.kinds.get((side, held)) or {}).get("card") or held
                    gone = next((z for z in ("hand", "gy", "lib") if any(o == f"{z}:{side}:{card}" for o, _ in t.outputs)),
                                None)
                    if gone is not None:
                        out.append((side, held, gone))
                continue
            # every permanent it takes (a cost that sacrifices two, then a third): those of the
            # kinds it does not put back on the battlefield
            back = {p.split(":", 2)[2] for p, _ in t.outputs
                    if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":")[1:2] == [side]}
            several = [p.split(":", 2)[2] for p, w in t.inputs
                       if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":")[1:2] == [side]
                       and (w.constant() or 0) > 0 and p.split(":", 2)[2] not in back]
            if taken - given >= 2 and len(several) >= 2:
                zone = next((z for z in ("exile", "hand", "lib") if any(p == f"{z}:{side}" or p.startswith(f"{z}:{side}:")
                                                                         for p, _ in t.outputs)), "gy")
                out += [(side, k, zone) for k in several[:int(taken - given)] if not self._changes_control(t, side, k)]
                continue
            # the one that leaves: not a kind put back (a source tapped for the cost, untapped ->
            # tapped, while another permanent is sacrificed), unless every kind taken is put back
            # (an attacker past combat damage, `struck`/`done`, is still on the battlefield)
            taken_kinds = [p.split(":", 2)[2] for p, w in t.inputs
                           if p.split(":", 1)[0] in (*BATTLEFIELD_ZONES, "struck", "done") and p.split(":")[1:2] == [side]
                           and (w.constant() or 0) > 0]
            kind = next((k for k in taken_kinds if k not in back), taken_kinds[0] if taken_kinds else None)
            if kind is None:
                # a blocked attacker taken from its pair place, or one between or after its strikes
                kind = next((seat[1] for p, w in t.inputs if (seat := self._in_combat(p)) is not None
                             and seat[0] == side and (w.constant() or 0) > 0), None)
            if kind is None:
                kind = next((p.split(":", 2)[2] for p, _ in t.inputs if p.startswith(f"dmg:{side}:")), None)
            if kind is None and t.side == side and t.card:
                kind = t.card
            if kind is None:
                continue
            if self._changes_control(t, side, kind):
                continue
            zone = next((z for z in ("exile", "hand", "lib") if any(p == f"{z}:{side}" or p.startswith(f"{z}:{side}:")
                                                                     for p, _ in t.outputs)), "gy")
            out.append((side, kind, zone))
        return out

    def _in_combat(self, place: str) -> tuple[str, str] | None:
        """(side, kind) of the attacker a place holds past its declaration: a blocked one's pair
        place (`net.pairs`), `struck` or `done`."""
        if place in self.net.pairs:
            return self.net.pairs[place]
        zone, _, rest = place.partition(":")
        side, _, kind = rest.partition(":")
        return (side, kind) if zone in {"struck", "done"} and side in self.net.players and kind else None

    def blocked_targets(self) -> None:
        """A move aimed at an attacking creature (its `:attacking` target variant, taken or read
        from `atk:`: "target attacking creature", or removal aimed at an attacker) may aim at it
        once blocked (its pair place), between its strikes (`struck`) or once it has struck
        (`done`): it is still an attacking creature on the battlefield (CR 506.4) until combat
        ends. Taken from its pair, it leaves its blockers blocking nothing (as `dooms` does). Run
        once combat exists. Damage marked on an attacker is not read there (more moves)."""
        for t in list(self.net.transitions.values()):
            base = self.target_bases.get(t.id)
            target = t.provenance.get("target")
            if base is None or target is None or ":attacking" not in t.id:
                continue
            at = next(((i, p) for i, (p, _) in enumerate([*t.inputs, *t.reads])
                       if p.startswith("atk:") and p.split(":", 2)[2] == str(target)
                       and p.split(":")[1] in self.net.players), None)
            if at is None:
                continue
            index, place = at
            q = place.split(":")[1]
            wheres = [f"{zone}:{q}:{target}" for zone in ("struck", "done")] + \
                [pair for pair, held in sorted(self.net.pairs.items()) if held == (q, str(target))]
            for where in wheres:
                if where not in self.net.places:
                    continue
                blocked = [(f"blockedKind:{q}:{target}", Least(const(1), tokens(f"blockedKind:{q}:{target}")))] \
                    if where in self.net.pairs else []
                inputs, reads = list(t.inputs), list(t.reads)
                if index < len(inputs):
                    inputs[index] = (where, inputs[index][1])
                else:
                    reads[index - len(inputs)] = (where, reads[index - len(inputs)][1])
                tag = where.split(":", 3)[3].replace(":", "@") if where in self.net.pairs else where.split(":")[0]
                variant = self.net.add(replace(
                    t, id=f"{t.id}@{tag}", label=f"{t.label} ({tag})", inputs=[*inputs, *blocked], reads=reads,
                    outputs=list(t.outputs), guards=list(t.guards), resets=list(t.resets),
                    transfers=list(t.transfers), provenance=dict(t.provenance)))
                self.target_bases[variant.id] = base

    def suppressions_leave(self) -> None:
        """A static's prohibition holds while its source is on the battlefield (CR 611.3a): a
        trigger suppression and "players can't gain life" (`prohibit:trigger:`, `prohibit:gainLife:`)
        lose the source's token on every move that takes it off the battlefield (`_leaving`),
        whatever took it away."""
        sources: dict[tuple[str, str], list[str]] = defaultdict(list)
        for scope, places in self.prohibited.items():
            if scope.split(":")[0] not in {"trigger", "gainLife"}:
                continue
            for place in places:
                _, _, _, card = place.split(":", 3)
                for side in self.net.players:
                    if any(p == place for p, _ in self.net.cards.get(f"{side}:{card}", {}).get("presence", [])):
                        sources[(side, card)].append(place)
        if not sources:
            return
        for t in list(self.net.transitions.values()):
            for side, kind, _ in self._leaving(t):
                card = str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)
                for place in sources.get((side, card), []):
                    if not any(p == place for p, _ in t.outputs):
                        t.outputs.append((place, Lin(0.0, ((-1.0, place, False),), floor=-1.0)))

    def life_gain_prohibited(self) -> None:
        """"Players can't gain life" (`prohibitPlayerAction` of `gainLife`, CR 119.7): while it is
        there, no move gains its player life (lifelink, gain effects) nor signals that they did."""
        for side in self.net.players:
            places = self.prohibited.get(f"gainLife:{side}", [])
            if not places:
                continue
            gate = Lin(BIG_GUARD, tuple((-BIG_GUARD, p, False) for p in places))  # 0 once one is there
            signalled = {place for place, _, _ in self.listeners.get(f"lifeGained:{side}", [])}
            for t in self.net.transitions.values():
                if not any(p == f"lifeGained:{side}" for p, _ in t.outputs):
                    continue
                t.outputs = [(p, Least(w, gate)) if p == f"lifeGained:{side}" or p.split("@")[0] in signalled else (p, w)
                             for p, w in t.outputs]

    def _changes_control(self, t: Transition, side: str, kind: str) -> bool:
        """Whether `t` puts the permanent of `kind` on another player's battlefield: a change of
        control, which is not leaving the battlefield (CR 603.6c, 603.10a)."""
        card = (self.net.kinds.get((side, kind)) or {}).get("card") or kind
        for place, _ in t.outputs:
            zone, _, rest = place.partition(":")
            other, _, arrived = rest.partition(":")
            if zone in BATTLEFIELD_ZONES and other in self.net.players and other != side and arrived:
                info = self.net.kinds.get((other, arrived)) or {}
                if (info.get("card") or arrived.removeprefix("stolen:")) == card:
                    return True
        return False

    def _watched(self, side: str, card: str, creature: bool, where: Any) -> bool:
        if not where:
            return True
        definition = self.definitions.get(side, {}).get(card)
        if definition is None:
            # a token or an unlisted creature: only its being a creature is known
            definition = {"name": card, "typeLine": "Creature" if creature else ""}
        return self._matches(definition, where)


def build_petri_net(deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = (),
                    *, zero_test_library: bool = False, known_depth: int = 0) -> PetriNet:
    """Pure function: two compiled decklists (with Engine `rules`) to an executable Petri net.
    `deck_a` is side "me", `deck_b` side "opponent".

    The creature kinds form a lattice: a card's kind, and the kinds derived from it (a keyword
    granted, an Aura's keywords, a stolen creature), each knowing its parents (`lineage`). A move
    that enumerates kinds (a target, a grant, a sweep) must see every kind of the lattice, but a
    derived kind is made while some move is expanded, possibly after a move that enumerated the
    kinds. So the net is built again with the kinds the last build made, until no build makes a
    new one (at most `KIND_PASSES` builds).

    `known_depth`: how many cards on top of a library the net keeps known in order, at least
    `KNOWN_DEPTH` and at most `KNOWN_DEPTH_CAP` (`known_library_depth` reads it from a decision)."""
    seed: dict[tuple[str, str], Mapping[str, Any]] | None = None
    net = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, known_depth=known_depth).build()
    for _ in range(KIND_PASSES - 1):
        known = set(seed) if seed is not None else set(net.builder_base_kinds)
        if set(net.kinds) <= known:
            break
        seed = {key: dict(info) for key, info in net.kinds.items()}
        net = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, seed_kinds=seed,
                         known_depth=known_depth).build()
    return net


KIND_PASSES = 3
"""Builds of a net at most (`build_petri_net`): the first makes the derived kinds, the next see
them all; a third covers a kind derived from one only the second made."""


# -- a marking from a live Engine decision -------------------------------------------------------


def _damage_lifegain(rule: Any) -> bool:
    """"Whenever enchanted creature deals damage, you gain that much life": a trigger on the damage
    the creature an Aura enchants deals, whose only effect is its controller gaining that much."""
    if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility" or rule.get("condition"):
        return False
    event = rule.get("event") or {}
    source = event.get("source") or {}
    if event.get("kind") != "eventPattern" or event.get("lemma") != "dealDamage" or \
            source.get("kind") != "attachedPermanent" or (source.get("attachment") or {}).get("kind") != "self":
        return False
    effects = rule.get("effects") or []
    if len(effects) != 1 or not isinstance(effects[0], Mapping) or effects[0].get("kind") != "gainLife":
        return False
    amount, player = effects[0].get("amount") or {}, effects[0].get("player") or {}
    return amount.get("kind") == "decisionResult" and amount.get("decisionId") == "damageAmount" and \
        player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"


def _aura_kinds(net: PetriNet) -> dict[tuple[str, str, str, str], str]:
    """(Aura's side, Aura, creature's side, kind) -> the derived kind the Aura's cast moves a
    creature of that kind to, read from the casts themselves (a creature leaves `bf:q:kind` for
    `bf:q:derived`, the Aura enchanting the derived kind)."""
    out: dict[tuple[str, str, str, str], str] = {}
    for t in net.transitions.values():
        if t.kind != "cast" or not t.card or t.side is None:
            continue
        left = [p.split(":", 2) for p, _ in t.inputs if p.startswith("bf:") and p.count(":") >= 2]
        entered = {p.split(":", 2)[2] for p, _ in t.outputs if p.startswith("bf:") and p.count(":") >= 2}
        for _, q, kind in left:
            for derived in entered:
                if derived != kind and f"enchants:{t.side}:{t.card}:{q}:{derived}" in net.places and \
                        kind in net.kinds.get((q, derived), {}).get("parents", ()):
                    out[(t.side, str(t.card), q, kind)] = derived
    return out


def _stolen_aura_kind(net: PetriNet, sides: Mapping[str, Mapping[str, Any]], side: str, owner: str, name: str,
                      worn_by: Sequence[tuple[str, str]],
                      derived_by: Mapping[tuple[str, str, str, str], str]) -> str | None:
    """The kind on `side` of a stolen creature that wears Auras: an Aura's cast derives its
    owner's kind (`_aura_kinds`), so the kind is read on the owner's side, then the equal stolen
    kind on `side` (the same card, keywords and body: `stolen_kind`). None when there is none."""
    owner_side = next((q for q in net.players if str(sides.get(q, {}).get("id")) == owner), None)
    if owner_side is None or (owner_side, name) not in net.kinds:
        return None
    kind = name
    for aura_side, aura in worn_by:
        kind = derived_by.get((aura_side, aura, owner_side, kind), kind)
    if kind == name:
        return None
    info = net.kinds[(owner_side, kind)]
    return same_kind(net, side, info.get("card"), token=bool(info.get("token")), stolen=True,
                     keywords=info["keywords"], power=info["power"], toughness=info["toughness"])


def marking_from_decision(net: PetriNet, decision: Mapping[str, Any], *,
                          decks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> dict[str, float]:
    """The marking of the visible state of one Engine decision, as an agent receives it:
    `{"playerId", "observation", ...}` (the observation is `Decision.game.raw`). My library is my
    list less what is visible; the opponent's hand and library are counts. Thresholds are set from
    now: life lost 0 against the current life, cards removed 0 against the current library.
    A pruned net (`prune.pruned`) is read through the net it was pruned from: the reader learns
    from moves the position can never make (an Aura's casts give the kind it holds its creature
    in), and the places are shared."""
    net = net.full or net
    observation = decision.get("observation") or (decision.get("game") or {})
    me_id = str(decision.get("playerId") or decision.get("player_id") or "")
    # a card on an adventure is one the Engine lets its player cast from exile as its creature
    # (CR 715.3d): an `adventureCastPermission` naming it. The Engine omits an empty list.
    on_adventure = {str(p.get("cardInstanceId")) for p in observation.get("permissions") or []
                    if isinstance(p, Mapping) and p.get("kind") == "adventureCastPermission"}
    players = [p for p in observation.get("players") or [] if isinstance(p, Mapping)]
    sides: dict[str, Mapping[str, Any]] = {}
    for player in players:
        sides["me" if str(player.get("id")) == me_id else "opponent"] = player
    marking: dict[str, float] = defaultdict(float)
    lost = [s for s, p in sides.items() if p.get("hasLost")]
    turn_of = int(observation.get("activePlayer", 0) or 0)
    active_now = str(players[turn_of].get("id")) if 0 <= turn_of < len(players) else me_id
    blocks_now = ENGINE_STEPS.get(str(observation.get("step") or ""), "") == "declareBlockers"
    combat = observation.get("combat") or {}
    live_stats = observation.get("calculatedStats")
    stats: Mapping[str, Any] = live_stats if isinstance(live_stats, Mapping) else {}
    attacking = {str(a.get("attackerId")) for a in combat.get("attackers") or [] if isinstance(a, Mapping)}
    blocking = {str(b.get("blockerId")) for b in combat.get("blockers") or [] if isinstance(b, Mapping)}
    placed: dict[str, tuple[str, str]] = {}
    permanents: dict[str, tuple[str, str]] = {}  # every permanent's, a land an Aura is on too
    zones: dict[str, str] = {}
    attachments: list[tuple[str, str, str]] = []
    auras: list[tuple[str, str, str]] = []
    turn = observation.get("turnNumber")
    attackers_this_turn = Counter(str(e.get("playerId")) for e in observation.get("events") or []
                                  if isinstance(e, Mapping) and e.get("kind") == "attackerDeclared"
                                  and e.get("turnNumber") == turn)
    # the life each player lost this turn before this read: life paid or lost, and damage to the
    # player (not to a permanent; infect gives poison instead)
    lost_this_turn: dict[str, float] = defaultdict(float)
    for e in observation.get("events") or []:
        if not isinstance(e, Mapping) or e.get("turnNumber") != turn:
            continue
        detail = e.get("detail") or {}
        if e.get("kind") == "lifeLost" or e.get("kind") == "damageDealt" and not e.get("cardInstanceId") \
                and not detail.get("infect"):
            lost_this_turn[str(e.get("playerId"))] += _number(detail.get("amount", 0))
    # a card with two faces on the battlefield shows the face it was put there with; the net names
    # its card ("Front // Back") unless that face is a kind of its own
    faces = {face: name for name in (key.split(":", 1)[1] for key in net.cards) if " // " in name
             for face in name.split(" // ") if not any(f"bf:{s}:{face}" in net.places for s in net.players)}
    # an Aura that gives keywords holds its creature in a derived kind (`attach_variants`): the
    # Auras on each creature, and the kind each Aura's cast moves a creature of a kind to
    auras_on: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            if isinstance(card, Mapping) and card.get("attachedTo") and \
                    "Aura" in str(_definition(card).get("typeLine") or ""):
                auras_on[str(card["attachedTo"])].append((side, faces.get(_card_name(card), _card_name(card))))
    derived_by = _aura_kinds(net) if auras_on else {}
    # the keywords an Equipment gives move with it (`equipment_moves`): the creature it is on is
    # in its kind with them, whether the Engine shows them or not
    worn: dict[str, list[str]] = defaultdict(list)
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            gives = (net.equipment.get((side, faces.get(_card_name(card), _card_name(card)))) or {}).get("keywords") \
                if isinstance(card, Mapping) and card.get("attachedTo") else None
            if gives:
                worn[str(card["attachedTo"])] += list(gives)
            # a keyword it has while an opponent is poisoned enough (the Engine may not show it)
            least, kept = net.poison_keywords.get((side, faces.get(_card_name(card), _card_name(card)))
                                                  if isinstance(card, Mapping) else ("", ""), (0.0, ()))
            if kept and any(_number(((sides.get(q, {}).get("counters") or {}) if isinstance(
                    sides.get(q, {}).get("counters"), Mapping) else {}).get("poison")) >= least
                    for q in net.players if q != side):
                worn[str(card.get("instanceId") or "")] += list(kept)
    for side in net.players:  # every life first: a static's condition may read another player's
        player = sides.get(side, {})
        marking[f"startLife:{side}"] = _number(player.get("life", 20))
        if lost_this_turn.get(str(player.get("id"))):
            marking[f"lostAtTurn:{side}"] = -float(lost_this_turn[str(player.get("id"))])
        if f"startTotal:{side}" in net.places:
            marking[f"startTotal:{side}"] = _number(player.get("startingLife", player.get("startingLifeTotal", 20)))
    died_this_turn = Counter(str(e.get("playerId")) for e in observation.get("events") or []
                             if isinstance(e, Mapping) and e.get("kind") == "permanentDied"
                             and e.get("turnNumber") == turn and (e.get("detail") or {}).get("wasCreature"))
    for side in net.players:
        player = sides.get(side, {})
        if attackers_this_turn.get(str(player.get("id"))):
            marking[f"attacked:{side}"] = float(attackers_this_turn[str(player.get("id"))])
        if died_this_turn.get(str(player.get("id"))):
            marking[f"creaturesDied:{side}"] = float(died_this_turn[str(player.get("id"))])
        if player.get("hasLost"):
            marking[f"Lost:{side}"] = 1
        else:
            marking[f"Alive:{side}"] = 1 + len(lost)
        library = player.get("library")
        size = float(len(library)) if isinstance(library, list) else \
            _number(player.get("libraryCount") or player.get("librarySize"))
        marking[f"libSize:{side}"] = size
        marking[f"lib:{side}"] = size
        if isinstance(library, list) and f"libSeen:{side}" in net.places:
            # the Engine lists a library in order, its top last, each card the player does not know
            # hidden in its place: the cards known from the top down are seen
            top = 0
            for card in reversed(library):
                if not isinstance(card, Mapping) or _hidden_card(card):
                    break
                top += 1
            if top:
                marking[f"libSeen:{side}"] = float(top)
            # the known cards in order, from the top down, as deep as the net keeps them
            depth = 0
            for card in reversed(library[len(library) - top:]):
                place = f"top:{side}:{depth + 1}:{_card_name(card)}"
                if depth >= KNOWN_DEPTH_CAP or place not in net.places:
                    break
                marking[place] = 1
                depth += 1
            if depth:
                marking[f"known:{side}"] = float(depth)
        if isinstance(library, list):
            # the cards of a library the reader is shown (the opponent's too, when it is known to
            # me): its copies by name, which a draw by name takes (the known top card's `@top`,
            # `known_library_order`); a library seen whole leaves no draw `@unseen`, so without
            # them its player could not draw. My list's count below replaces mine.
            in_library = Counter(faces.get(_card_name(c), _card_name(c)) for c in library
                                 if isinstance(c, Mapping) and not _hidden_card(c))
            for name, copies in in_library.items():
                if f"lib:{side}:{name}" in net.places:
                    marking[f"lib:{side}:{name}"] = float(copies)
        limit = player.get("maxHandSize", 7)
        if limit is None:
            marking[f"noMaxHand:{side}"] = max(marking[f"noMaxHand:{side}"], 1)
        marking[f"handLimit:{side}"] = _number(limit if limit is not None else 7)
        counters = player.get("counters") or {}
        if isinstance(counters, Mapping):
            marking[f"poison:{side}"] = _number(counters.get("poison"))
            # the player's other counters (energy, ...) pay `payPlayerCounters` costs from the
            # side's counter pool (a planeswalker's loyalty is its own, `loyalty:side:name`)
            marking[f"counters:{side}"] = sum(_number(v) for k, v in counters.items() if k != "poison")
        hand = player.get("hand")
        hand_cards = [c for c in hand if isinstance(c, Mapping)] if isinstance(hand, list) else []
        marking[f"hand:{side}"] = float(len(hand_cards)) if hand_cards or isinstance(hand, list) else \
            _number(player.get("handCount") or player.get("handSize"))
        seen: Counter[str] = Counter()
        for card in hand_cards:
            name = faces.get(_card_name(card), _card_name(card))
            if name and f"hand:{side}:{name}" in net.places:
                marking[f"hand:{side}:{name}"] += 1
            seen[name] += 1
        for item in observation.get("stack") or []:
            # a spell of the player's on the stack is a card out of its library too
            card = item.get("card") if isinstance(item, Mapping) else None
            if isinstance(card, Mapping) and str(card.get("owner") or card.get("controller")) == str(player.get("id")):
                seen[faces.get(_card_name(card), _card_name(card))] += 1
        for zone, short in (("graveyard", "gy"), ("exile", "exile")):
            cards = [c for c in player.get(zone) or [] if isinstance(c, Mapping)]
            marking[f"{short}:{side}"] = float(len(cards))
            for card in cards:
                name = faces.get(_card_name(card), _card_name(card))
                seen[name] += 1
                if short == "gy" and f"gy:{side}:{name}" in net.places:
                    marking[f"gy:{side}:{name}"] += 1
                if short == "exile" and f"adventure:{side}:{name}" in net.places \
                        and str(card.get("instanceId")) in on_adventure:
                    # an adventurer exiled on an adventure (castable from there), not one exiled otherwise
                    marking[f"adventure:{side}:{name}"] += 1
                    marking[f"adventure:{side}"] += 1
        for t in net.transitions.values() if f"gyTypes:{side}" in net.places else ():
            # the card types in the graveyard (`graveyard_types`), before a static on the
            # battlefield reads their count
            if t.id.startswith(f"gyType:{side}:") and t.id.endswith(":gains") and all(g.holds(marking) for g in t.guards):
                for place, weight in t.outputs:
                    marking[place] += weight.value(marking)
        boosts: dict[str, list[float]] = defaultdict(list)
        toughs: dict[str, list[float]] = defaultdict(list)
        live_kinds: set[str] = set()  # kinds read from the Engine's live stats, the anthem included
        damaged: dict[str, list[float]] = defaultdict(list)  # the damage marked on each creature of a kind
        for card in player.get("battlefield") or []:
            if not isinstance(card, Mapping):
                continue
            name = faces.get(_card_name(card), _card_name(card))
            seen[name] += 1
            definition = _definition(card)
            creature = "Creature" in str(definition.get("typeLine") or "")
            owner = str(card.get("owner") or "")
            stolen = bool(owner) and owner != str(card.get("controller") or owner) and (side, f"stolen:{name}") in net.kinds
            kind = f"stolen:{name}" if stolen else \
                name if (side, name) in net.kinds or not creature else \
                UNKNOWN_TOKEN if card.get("isToken") or "Token" in str(definition.get("typeLine") or "").split() \
                else UNKNOWN_KIND
            worn_by = auras_on.get(str(card.get("instanceId") or ""), [])
            for aura_side, aura in worn_by:
                kind = derived_by.get((aura_side, aura, side, kind), kind)
            if stolen and worn_by and kind == f"stolen:{name}":
                kind = _stolen_aura_kind(net, sides, side, owner, name, worn_by, derived_by) or kind
            plus_on = _number((card.get("counters") or {}).get("+1/+1")) if isinstance(card.get("counters"), Mapping) else 0.0
            minus_on = _number((card.get("counters") or {}).get("-1/-1")) if isinstance(card.get("counters"), Mapping) else 0.0
            if creature and plus_on and (side, f"{kind} [{int(plus_on)}]") in net.kinds:
                kind = f"{kind} [{int(plus_on)}]"  # entered with its counters (`counted_kind`)
            elif creature and minus_on == 1 and not plus_on and (side, f"{kind} [-1]") in net.kinds:
                kind = f"{kind} [-1]"  # returned with its -1/-1 counter (persist)
            engine_stats = stats.get(str(card.get("instanceId") or ""))
            # a noncreature permanent the Engine shows with a power is a creature now (`_animation`)
            animated = not creature and isinstance(engine_stats, Mapping) and "currentPower" in engine_stats \
                and (side, name + ANIMATED) in net.kinds
            if animated:
                kind, creature = name + ANIMATED, True
            elif not creature and f"fresh:{side}:{name}" in net.places and \
                    (card.get("summoningSick") or card.get("summoningSickness")):
                marking[f"fresh:{side}:{name}"] += 1  # it entered this turn (`animated_variants`)
            keywords_on = [*((engine_stats.get("keywords") or ()) if isinstance(engine_stats, Mapping) else ()),
                           *worn.get(str(card.get("instanceId") or ""), ())]
            if creature and keywords_on and (side, kind) in net.kinds:
                # a keyword the Engine shows on it (granted this turn), or its Equipment gives:
                # the kind derived for it
                kind = _keyword_kind(net, side, kind, keywords_on)
            tapped = bool(card.get("tapped"))
            # summoning sickness holds back a creature only, and not one with haste (CR 302.6,
            # 702.10): a land or an artifact that entered this turn taps at once
            # the haste of its kind, or of the card as the Engine shows it (a haste granted this turn)
            # as blocks are declared, the defending player's creatures block, sick or not (CR 302.6)
            sick = bool(card.get("summoningSick") or card.get("summoningSickness")) and creature \
                and not (blocks_now and (side == "me") != (active_now == me_id)) \
                and "haste" not in (net.kinds.get((side, kind)) or {}).get("keywords", ()) \
                and "haste" not in _keywords(definition)
            zone = "tapped" if tapped else "new" if sick else "bf"
            instance = str(card.get("instanceId") or "")
            permanents[instance] = (side, kind)
            zones[instance] = zone
            if creature and instance in attacking:
                zone = "atk"
            elif creature and instance in blocking:
                zone = "blocking"
            if creature and (side, kind) in net.kinds:
                placed[instance] = (side, kind)
                plus = _number((card.get("counters") or {}).get("+1/+1")) if isinstance(card.get("counters"), Mapping) else 0.0
                if plus and f"ctr:{side}:{kind}" in net.places:
                    marking[f"ctr:{side}:{kind}"] += plus
                minus = _number((card.get("counters") or {}).get("-1/-1")) if isinstance(card.get("counters"), Mapping) else 0.0
                # the counters in a counted kind's body (`counted_kind`) are not counted again
                minus -= max(0.0, -float(net.kinds[(side, kind)].get("counted") or 0))
                if minus > 0 and f"mctr:{side}:{kind}" in net.places:
                    marking[f"mctr:{side}:{kind}"] += minus
            loyalty = _number((card.get("counters") or {}).get("loyalty")) if isinstance(card.get("counters"), Mapping) else 0.0
            if f"loyalty:{side}:{name}" in net.places and isinstance(card.get("counters"), Mapping) and \
                    "loyalty" in card["counters"]:
                marking[f"loyalty:{side}:{name}"] = marking.get(f"loyalty:{side}:{name}", 0.0) + loyalty
                marking[f"loyaltyKnown:{side}:{name}"] = 1.0  # `walkers_die`
            for counter, amount in (card.get("counters") or {}).items() if isinstance(card.get("counters"), Mapping) else ():
                if f"pctr:{side}:{name}:{counter}" in net.places:
                    marking[f"pctr:{side}:{name}:{counter}"] += _number(amount)  # its own (`_own_counter`)
            lore = _number((card.get("counters") or {}).get("lore")) if isinstance(card.get("counters"), Mapping) else 0.0
            if lore and f"lore:{side}:{name}:{int(lore)}" in net.places:
                marking[f"lore:{side}:{name}:{int(lore)}"] += 1  # a Saga's chapter (`sagas`)
            if (side, name) in net.equipment:
                attachments.append((side, name, str(card.get("attachedTo") or "")))
            elif "Aura" in str(definition.get("typeLine") or "") and card.get("attachedTo"):
                auras.append((side, name, str(card.get("attachedTo"))))
            if creature and f"dmgEach:{side}:{kind}" in net.places:
                damaged[kind].append(_number(card.get("damageMarked")))
            elif creature and _number(card.get("damageMarked")) > 0:
                marking[f"dmg:{side}:{kind}"] += _number(card.get("damageMarked"))
            if creature and (side, kind) in net.kinds:
                # the live power and toughness the Engine computes (an Aura on it, a static, a
                # pump) when it shows them; else the printed ones with modifiers and counters
                shown = stats.get(instance)
                live: Mapping[str, Any] = shown if isinstance(shown, Mapping) else {}
                if "currentPower" in live and "currentToughness" in live:
                    live_kinds.add(kind)
                    power, toughness = _number(live["currentPower"]), _number(live["currentToughness"])
                else:
                    power, toughness = _live_power(card, definition), _live_toughness(card, definition)
                boosts[kind].append(power - net.kinds[(side, kind)]["power"])
                toughs[kind].append(toughness - net.kinds[(side, kind)]["toughness"])
            marking[net.place(f"{zone}:{side}:{kind}", "card", side)] += 1
            marking[f"perms:{side}"] += 1
            for card_type, count in (("Land", "lands"), ("Creature", "creatures"), ("Artifact", "artifacts")):
                if card_type in str(definition.get("typeLine") or card.get("typeLine") or ""):
                    marking[f"{count}:{side}"] += 1
            if animated:
                marking[f"creatures:{side}"] += 1
            for target, weight in net.cards.get(f"{side}:{name}", {}).get("presence", []):
                if target.startswith("landDrops:"):
                    continue  # the land drops left are read from the observation
                marking[target] += weight.value(marking)
            for on, holds, arcs in net.cards.get(f"{side}:{name}", {}).get("gated", []):
                if holds.holds(marking):  # a static whose condition holds now adds its arcs
                    marking[on] += 1
                    for target, weight in arcs:
                        marking[target] += weight.value(marking)
        for kind, values in boosts.items():
            # one kind, one power: the creatures' live power differs from the kind's by its average;
            # the side's anthem, which the net adds itself, is out of a live power
            bonus = sum(values) / len(values) - (marking.get(f"anthem:{side}", 0.0) if kind in live_kinds else 0.0)
            # the live value replaces what a static's presence put on the kind (an anthem whose
            # condition does not hold now adds nothing), a zero too
            if bonus or marking.get(f"boost:{side}:{kind}"):
                marking[f"boost:{side}:{kind}"] = bonus
        for kind, values in damaged.items():
            # the kind's damage is on one creature (`dmg`), on top of what each has (`dmgEach`):
            # what the least damaged one has is on each, the most damaged one carries the rest.
            # Bounded: a third creature's damage between the two is read as the least
            each = min(values) if len(values) > 1 else 0.0
            if each > 0:
                marking[f"dmgEach:{side}:{kind}"] += each
            if max(values) > each:
                marking[f"dmg:{side}:{kind}"] += max(values) - each
        for kind, values in toughs.items():
            if any(values) or marking.get(f"tough:{side}:{kind}"):
                marking[f"tough:{side}:{kind}"] = sum(values) / len(values)
        for kind in {*boosts, *toughs}:
            # a derived kind's power also reads its parents' lasting bonuses (`lineage`): its own
            # place holds what the live value adds to them
            for zone in ("boost", "tough"):
                place = f"{zone}:{side}:{kind}"
                parents = sum(marking.get(f"{zone}:{side}:{k}", 0.0) for k in lineage(kind, net.kinds[(side, kind)])[1:])
                if parents and place in marking:
                    marking[place] -= parents
        if side == "me" and decks and decks.get("me"):
            known = Counter(str(_definition(c).get("name", "")) for c in _main(decks["me"]))
            for name, copies in known.items():
                left = copies - seen.get(name, 0)
                if left > 0 and f"lib:me:{name}" in net.places:
                    marking[f"lib:me:{name}"] = float(left)
        pool = player.get("manaPool") or []
        for unit in pool if isinstance(pool, list) else []:
            # a unit of the pool, as the Engine shows it: {"symbol": "W"} (or a bare symbol)
            symbol = (unit.get("symbol") or unit.get("color")) if isinstance(unit, Mapping) else unit
            color = str(symbol or "C").strip("{}")[:1].upper()
            color = color if color in COLORS else "C"
            marking[f"mana:{side}:{color}"] += 1
            marking[f"mana:{side}"] += 1
    active_index = int(observation.get("activePlayer", 0) or 0)
    active_id = str(players[active_index].get("id")) if 0 <= active_index < len(players) else me_id
    active = "me" if active_id == me_id else "opponent"
    step = ENGINE_STEPS.get(str(observation.get("step") or "main1"), "main1")
    if step == "combatDamage" and _first_strikes_only(net, observation, combat, placed):
        step = "firstStrikeDamage"
    _set_phase(marking, net.players, active, step)
    _combat_progress(net, marking, combat, placed, step)
    # a regeneration shield on a creature (CR 701.15a): on its kind, when the net reads shields
    for modifier in observation.get("ruleModifiers") or []:
        if isinstance(modifier, Mapping) and modifier.get("kind") == "regenerationShield" and \
                str(modifier.get("cardInstanceId")) in placed:
            side, kind = placed[str(modifier.get("cardInstanceId"))]
            if f"shield:{side}:{kind}" in net.places:
                marking[f"shield:{side}:{kind}"] += 1
    for side, name, holder in attachments:
        # an Equipment is attached to a creature of a kind, or to nothing
        carrier = placed.get(holder)
        place = f"carry:{side}:{name}:{carrier[1]}" if carrier and carrier[0] == side else f"loose:{side}:{name}"
        if carrier and place not in net.places and (carrier[0], carrier[1]) in net.kinds:
            # on a creature in the kind its keywords made: carried by its own kind
            place = f"carry:{side}:{name}:{lineage(carrier[1], net.kinds[carrier])[-1]}"
        if place in net.places:
            marking[place] += 1
    for side, name, holder in auras:
        # an Aura on a creature of a kind (`auras_fall` sends it to the graveyard with it), or on
        # a land by name (`land_attach_variants`)
        carrier = placed.get(holder) or permanents.get(holder)
        if carrier and holder not in placed:
            # a land: it is the land `land+Aura`, in the zone it is in
            enchanted = _land_aura_kind(carrier[1], name)
            was, now = (f"{zones.get(holder, 'bf')}:{carrier[0]}:{k}" for k in (carrier[1], enchanted))
            if now in net.places and marking.get(was, 0.0) >= 1:
                marking[was] -= 1
                marking[now] += 1
                carrier = (carrier[0], enchanted)
        place = f"enchants:{side}:{name}:{carrier[0]}:{carrier[1]}" if carrier else ""
        if place in net.places:
            marking[place] += 1
    _granted(net, marking, observation, placed)
    remaining = sides.get(active, {}).get("landPlaysRemaining")
    marking[f"landDrops:{active}"] = float(remaining) if isinstance(remaining, (int, float)) else \
        1 + marking[f"extraLand:{active}"]
    if step == "declareAttackers":
        # attackers are being declared: every creature not declared yet may still be (the pass
        # into the step fills this; the Engine may show the declarations one by one)
        declared = sum(1 for c in sides.get(active, {}).get("battlefield") or []
                       if isinstance(c, Mapping) and str(c.get("instanceId") or "") in attacking)
        marking[f"attacks:{active}"] = max(0.0, marking[f"creatures:{active}"] - declared)
        if any(isinstance(e, Mapping) and e.get("kind") == "attackDeclared" and e.get("turnNumber") == turn
               for e in observation.get("events") or []):
            # the declaration is done (`attacks_declared_first`): priority in the step, no attack left
            marking[f"attacks:{active}"] = 0.0
        else:
            # not finished yet: the attack triggers of the creatures declared so far are still to
            # come (the Engine puts them on the stack once the declaration is done, CR 508.3a)
            for instance in sorted(attacking):
                attacker = placed.get(instance)
                attack = net.transitions.get(f"attack:{attacker[0]}:{attacker[1]}") if attacker else None
                for place, weight in attack.outputs if attack is not None else []:
                    if place.startswith("trig:"):
                        marking[place] += weight.value(marking)
    used = _used_this_turn(sides.get(active, {}), turn)
    for place in net.places:
        if place.startswith(f"once:{active}:"):
            marking[place] = 0 if place.split(":", 2)[2] in used else 1
    _held_links(net, marking, sides)
    for counted_place, counted_expr in net.counted.items():
        # the count bonuses are in the bonuses the Engine shows; a kind with none out keeps its own
        marking[counted_place] = counted_expr.value(marking)
    for counted_place, holder, bonus_place, unit in net.count_unborn:
        if not any(marking.get(f"{zone}:{holder}") for zone in BATTLEFIELD_ZONES):
            added = unit * marking[counted_place]
            marking[bonus_place] += added
            # a creature of a kind derived from it (an Aura's keywords) reads this bonus through
            # its lineage: its own place, set from its live power, gives it back
            side, kind = holder.split(":", 1)
            stat = bonus_place.split(":", 1)[0]
            for (q, derived), info in net.kinds.items():
                if q == side and derived != kind and kind in lineage(derived, info)[1:] and \
                        any(marking.get(f"{zone}:{q}:{derived}") for zone in BATTLEFIELD_ZONES):
                    marking[f"{stat}:{q}:{derived}"] -= added
    return {k: v for k, v in marking.items() if v}


def _granted(net: PetriNet, marking: dict[str, float], observation: Mapping[str, Any],
             placed: Mapping[str, tuple[str, str]]) -> None:
    """An activated ability granted this turn (an `abilityGranted` event) to a creature on the
    battlefield: a `granted` token on its kind, for the piece whose rule is that ability; one the
    creature has activated since is used up (only for a creature with no activated ability of its
    own, whose activations can be told apart)."""
    turn = observation.get("turnNumber")
    events = [e for e in observation.get("events") or [] if isinstance(e, Mapping) and e.get("turnNumber") == turn]
    for event in events:
        ability = (event.get("detail") or {}).get("ability") if event.get("kind") == "abilityGranted" else None
        holder = placed.get(str(event.get("cardInstanceId") or ""))
        if not isinstance(ability, Mapping) or holder is None:
            continue
        side, kind = holder
        rule = {key: value for key, value in ability.items() if key != "temporaryUntilTurn"}
        piece = next((key.split(":", 1)[1] for key, card in net.cards.items() if key.startswith(f"{side}:")
                      and ":granted:" in key and (card.get("rules") or [None])[0] == rule), None)
        place = f"granted:{side}:{piece}:{kind}"
        if piece is None or place not in net.places:
            continue
        own = (net.cards.get(f"{side}:{kind}") or {}).get("rules") or []
        used = not any(r.get("kind") == "activatedAbility" for r in own) and any(
            e.get("kind") == "activatedAbilityPutOnStack" and e.get("cardInstanceId") == event.get("cardInstanceId")
            and _number(e.get("sequence")) > _number(event.get("sequence")) for e in events)
        if not used:
            marking[place] += 1


def _counts_colors_spent(definition: Mapping[str, Any]) -> bool:
    """Does the card enter with a +1/+1 counter per colour of mana spent to cast it?"""
    from .cast_profile import _walk

    return any(r.get("kind") == "replacementEffect" and (r.get("event") or {}).get("kind") == "wouldEnterBattlefield"
               and any(n.get("kind") == "putEnteringCounters" and n.get("counter") == "+1/+1"
                       and (n.get("count") or {}).get("kind") == "colorsOfManaSpentToCastSource"
                       for n in _walk(r.get("replacement")))
               for r in definition.get("rules") or [] if isinstance(r, Mapping))


def _first_strikes_only(net: PetriNet, observation: Mapping[str, Any], combat: Mapping[str, Any],
                        placed: Mapping[str, tuple[str, str]]) -> bool:
    """Is a combat damage step the Engine names `combatDamage` the first-strike one (CR 510.4)?
    Since the attackers were declared (the events going back that far), a first or double
    striker among the combatants has dealt damage and no other combatant has."""
    events = [e for e in observation.get("events") or [] if isinstance(e, Mapping)]
    start = max((i for i, e in enumerate(events) if e.get("kind") in {"attackDeclared", "attackerDeclared"}),
                default=None)
    if start is None:
        return False
    dealt = {str((e.get("detail") or {}).get("source")) for e in events[start:] if e.get("kind") == "damageDealt"}
    combatants = {str(e.get(key)) for key, group in (("attackerId", "attackers"), ("blockerId", "blockers"))
                  for e in combat.get(group) or [] if isinstance(e, Mapping)}
    early = {c for c in combatants if c in placed and
             {"firstStrike", "doubleStrike"} & set(net.kinds[placed[c]]["keywords"])}
    return bool(early & dealt) and not (combatants - early) & dealt


def _combat_progress(net: PetriNet, marking: dict[str, float], combat: Mapping[str, Any],
                     placed: Mapping[str, tuple[str, str]], step: str) -> None:
    """Where an attacker stands in the combat. A blocked attacker stays blocked (CR 509.1h): it
    sits in its BlockedBy pair place, not in `atk`, where it would hit the player. Damage is dealt
    as its step begins (CR 510.2), so the strikes of the steps up to the current one are dealt: an
    unblocked attacker has moved on to `struck` or `done`, and a pair owes only the later ones."""
    if step not in STEPS:
        return
    now = STEPS.index(step)
    blockers_of: dict[str, list[str]] = defaultdict(list)
    for entry in combat.get("blockers") or []:
        if isinstance(entry, Mapping):
            blockers_of[str(entry.get("attackerId"))].append(str(entry.get("blockerId")))
    for entry in combat.get("attackers") or []:
        if not isinstance(entry, Mapping) or str(entry.get("attackerId")) not in placed:
            continue
        attacker = str(entry.get("attackerId"))
        p, a = placed[attacker]
        if marking.get(f"atk:{p}:{a}", 0.0) < 1:
            continue
        steps = _strike_steps(net.kinds[(p, a)]["keywords"])
        due = [s for s in steps if STEPS.index(s) > now]
        blockers = [placed[b] for b in blockers_of.get(attacker, []) if b in placed]
        if not blockers_of.get(attacker):
            if len(due) < len(steps):
                marking[f"atk:{p}:{a}"] -= 1
                marking[f"{'struck' if due else 'done'}:{p}:{a}"] += 1
            continue
        if len(blockers) != len(blockers_of[attacker]) or len({q for q, _ in blockers}) != 1:
            continue  # a blocker no kind names: the pair is not in the net
        q = blockers[0][0]
        names = [b for _, b in blockers]
        # the first blocker (two with menace) in the pair, the others helping; the division of
        # the damage is still to assign
        heads = [[x] for x in names] + [[x, y] for i, x in enumerate(names) for j, y in enumerate(names) if i != j]
        order = next((o for o in heads if f"pair:{p}:{a}:{q}:{'+'.join(o)}" in net.places), None)
        if order is None:
            continue
        helpers = list(names)
        for b in order:
            helpers.remove(b)
        if any(f"help:{p}:{a}:{q}:{b}" not in net.places for b in helpers):
            continue
        label = "+".join(order)
        marking[f"atk:{p}:{a}"] -= 1
        marking[f"pair:{p}:{a}:{q}:{label}"] += 1
        marking[f"blockedKind:{p}:{a}"] += 1
        marking[f"owedA:{p}:{a}:{q}:{label}"] += len(due)
        trample = "trample" in net.kinds[(p, a)]["keywords"]
        deathtouch = "deathtouch" in net.kinds[(p, a)]["keywords"]
        for b in order:
            owed = [s for s in _strike_steps(net.kinds[(q, b)]["keywords"]) if STEPS.index(s) > now]
            marking[f"owedB:{p}:{a}:{q}:{label}:{b}"] += len(owed)
            marking[f"firstB:{p}:{a}:{q}:{b}"] += 1
        for b in helpers:
            owed = [s for s in _strike_steps(net.kinds[(q, b)]["keywords"]) if STEPS.index(s) > now]
            marking[f"help:{p}:{a}:{q}:{b}"] += 1
            marking[f"helped:{p}:{a}"] += 1
            if trample:
                marking[f"helpTough:{p}:{a}"] += 1.0 if deathtouch else \
                    toughness_left(q, b, net.kinds[(q, b)]).value(marking)
            marking[f"owedH:{p}:{a}:{q}:{b}"] += len(owed)


def _conditional_at(definition: Mapping[str, Any], path: str) -> bool:
    """Is the effect at `path` done only on a condition or a choice: under a conditional, an
    optional effect, or with a condition of its own (it may do nothing to its target)?"""
    parts = path.split(".")
    for depth in range(1, len(parts) + 1):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        if isinstance(node, Mapping) and (node.get("condition") or {}).get("kind") == "wasKicked":
            continue  # each cast does one branch of it, always (`_kicker_branch`)
        if isinstance(node, Mapping) and (node.get("condition") or node.get("kind") in
                                          {"conditional", "conditionalEffect", "optionalEffects", *OPTIONAL_EFFECTS}):
            return True
    return False


def _any_controller(event: Mapping[str, Any]) -> bool:
    """"Whenever a creature enters", under anyone's control (`anyController`, CR 603.2)."""
    return event.get("kind") == "permanentEntered" and bool(event.get("anyController")) and not event.get("player")


def _on_event_controller(effects: Any) -> bool:
    """Effects done to the controller (or owner) of the object the event names ("deals 1 damage
    to that creature's controller")."""
    from .cast_profile import _walk
    from .walker import TRIGGERING_OBJECTS

    return any(node.get("kind") in {"controllerOf", "ownerOf"} and
               (node.get("object") or {}).get("kind") in TRIGGERING_OBJECTS for node in _walk(effects))


def _departed_condition(definition: Mapping[str, Any], path: str) -> tuple[str, Any] | None:
    """(target id, filter) of a conditional over the effect at `path` that holds when the chosen
    target, as it last existed, matched a filter ("if it was a ...", `departedObjectMatches`)."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = node.get("condition") if isinstance(node, Mapping) and node.get("kind") == "conditional" else None
        if isinstance(condition, Mapping) and condition.get("kind") == "departedObjectMatches":
            target = condition.get("object") or {}
            if target.get("kind") == "chosenTarget" and target.get("id"):
                return str(target["id"]), condition.get("where")
    return None


COMBAT_STATES: Mapping[str, tuple[str, ...]] = {"isAttacking": ("atk",), "isBlocking": ("blocking",)}
"""A target filter's combat state atoms to the battlefield places of a creature in that state."""


def _combat_zones(where: Any) -> frozenset[str] | None:
    """The places a target must be in when its filter asks for an attacking or blocking creature
    (`isAttacking`, `isBlocking`, an `or` of them, within an `and`); None when it asks for no
    combat state, or mixes one with other alternatives the net does not split."""
    if not isinstance(where, Mapping):
        return None
    kind = where.get("kind")
    if kind in COMBAT_STATES:
        return frozenset(COMBAT_STATES[str(kind)])
    operands = [o for o in where.get("operands") or [] if isinstance(o, Mapping)]
    if kind == "or" and operands:
        parts = [_combat_zones(o) for o in operands]
        if any(p is None for p in parts):
            return None
        return frozenset(zone for p in parts if p is not None for zone in p)
    if kind == "and":
        found = [p for p in (_combat_zones(o) for o in operands) if p is not None]
        return frozenset.intersection(*found) if found else None
    return None


def _without_combat(where: Any) -> Any:
    """A filter with its combat state atoms read as true (the places carry them, `_combat_zones`)."""
    if not isinstance(where, Mapping):
        return where
    if where.get("kind") in COMBAT_STATES:
        return {"kind": "any"}
    if where.get("kind") in {"and", "or"}:
        return {**where, "operands": [_without_combat(o) for o in where.get("operands") or []]}
    return where


def _spell_x(definition: Mapping[str, Any]) -> bool:
    """An instant or sorcery with X in its mana cost whose effects use the X paid."""
    return (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")) and \
        "{X}" in str(definition.get("manaCost") or "") and \
        any(_mentions_x(r.get("effects")) for r in definition.get("rules") or []
            if isinstance(r, Mapping) and r.get("kind") == "spellAbility")


X_GATE = 1e6
"""Larger than any arc an X-conditional branch gates (`_x_gate`)."""


def _x_gate(definition: Mapping[str, Any], path: str) -> Expr | None:
    """The effect at `path` in a branch of a conditional comparing the X paid with a number ("if
    X is 5 or more"): an expression of X, `X_GATE` or more where the branch is taken and 0 where it
    is not (X a whole number), to cap the branch's arcs with; None outside such a branch."""
    parts = path.split(".")
    gates: list[Expr] = []
    x = f"bound:chosen:{X_DECISION}"
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        if not isinstance(node, Mapping) or node.get("kind") != "conditional" or condition.get("kind") != "compare":
            continue
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if not (left.get("kind") == "decisionResult" and left.get("decisionId") == X_DECISION
                and right.get("kind") == "integer" and op in {">=", ">", "<=", "<"}):
            continue
        branch = parts[depth].split("[", 1)[0]
        if branch not in {"then", "else"}:
            continue
        n = _number(right.get("value"))
        least = {">=": n, ">": n + 1}.get(str(op))  # the branch "X >= least" ...
        most = {"<=": n, "<": n - 1}.get(str(op))  # ... or "X <= most"
        if branch == "else":
            least, most = (None, least - 1) if least is not None else (most + 1 if most is not None else None, None)
        if least is not None:
            gates.append(Lin(-X_GATE * (least - 1), ((X_GATE, x, False),), floor=0.0))
        elif most is not None:
            gates.append(Lin(X_GATE * (most + 1), ((-X_GATE, x, False),), floor=0.0))
    if not gates:
        return None
    gate = gates[0]
    for more in gates[1:]:
        gate = Least(gate, more)
    return gate


def _starting_loyalty(definition: Mapping[str, Any]) -> int | None:
    """A planeswalker's printed loyalty, the loyalty it enters with (CR 306.5b): the Engine's
    `startingLoyalty` rules marker, else a numeric `loyalty` on the card; None when neither says
    (an older Engine, a printed X)."""
    for rule in definition.get("rules") or []:
        marker = rule.get("startingLoyalty") if isinstance(rule, Mapping) else None
        if isinstance(marker, Mapping) and marker.get("kind") == "integer":
            return int(_number(marker.get("value")))
    printed = definition.get("loyalty")
    return int(str(printed).strip()) if printed is not None and str(printed).strip().isdigit() else None


def _kicker_branch(definition: Mapping[str, Any], path: str) -> str | None:
    """The branch ("then" or "else") of an "if this spell was kicked" conditional the effect at
    `path` is in, or None."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        if isinstance(node, Mapping) and node.get("kind") in {"conditional", "conditionalEffect"} and \
                (node.get("condition") or {}).get("kind") == "wasKicked":
            for branch in ("then", "else"):
                if parts[depth].startswith(branch):
                    return branch
    return None


def _kicked_branch(definition: Mapping[str, Any], path: str) -> bool:
    """Is the effect at `path` in the `then` branch of an "if this spell was kicked" conditional?"""
    return _kicker_branch(definition, path) == "then"


def _kicker(definition: Mapping[str, Any]) -> tuple[str, bool, Any] | None:
    """A kicker the net pays (CR 702.33a): (its mana, whether it sacrifices a permanent, that
    permanent's filter). None: no kicker, a multikicker, or a cost of another kind (a discard, two
    sacrifices)."""
    for ability in _keyword_abilities(definition):
        if ability.get("kind") != "kicker" or ability.get("repeatable"):
            continue
        single = ability.get("cost")
        pending = [single] if isinstance(single, Mapping) else []
        pending += [c for c in ability.get("costs") or [] if isinstance(c, Mapping)]
        mana, sacrifices, where = "", 0, None
        while pending:
            cost = pending.pop(0)
            if isinstance(cost.get("costs"), list):  # a composite cost: its parts
                pending += [c for c in cost["costs"] if isinstance(c, Mapping)]
            elif cost.get("kind") == "payMana":
                mana += str(cost.get("manaCost") or "")
            elif cost.get("kind") == "sacrificePermanent" and _number(cost.get("count") or 1) == 1 and \
                    (cost.get("permanent") or {}).get("kind") != "self":
                sacrifices += 1
                where = cost.get("where")
            else:
                return None
        if sacrifices > 1 or not (mana or sacrifices):
            return None
        return mana, sacrifices == 1, where
    return None


def _unless_discard(definition: Mapping[str, Any], path: str) -> tuple[Any] | None:
    """The effect at `path` in the branch taken when an offered discard was not made ("discard
    two cards unless you discard a land": a `tryPayCost` of `discardCard`, then a conditional on
    `costWasPaid` false): the filter of the one card discarded instead, in a 1-tuple (None for
    any card); None outside such a branch."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        if not isinstance(node, Mapping) or node.get("kind") != "conditional" or \
                condition.get("kind") != "costWasPaid":
            continue
        branch = parts[depth].split("[", 1)[0]
        if (branch == "then") != (condition.get("value") is False):
            continue  # the branch of a paid cost
        siblings = _node_at(definition.get("rules"), ".".join(parts[:depth - 1]) + "." +
                            parts[depth - 1].split("[", 1)[0]) if depth > 1 else None
        for effect in [e for e in siblings if isinstance(e, Mapping)] if isinstance(siblings, list) else []:
            cost = effect.get("cost") or {}
            if effect.get("kind") == "tryPayCost" and effect.get("id") == condition.get("decisionId") \
                    and cost.get("kind") == "discardCard":
                return (cost.get("where"),)
    return None


def _library_effects(effects: Any, optional: bool = False) -> Iterator[tuple[Mapping[str, Any], bool]]:
    """Every effect of a list, nested ones too, and whether it sits under an `optionalEffects`."""
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        yield effect, optional
        yield from _library_effects(effect.get("effects"), optional or effect.get("kind") == "optionalEffects")


OWN_COUNTERS_ELSEWHERE = frozenset({"+1/+1", "-1/-1", "loyalty", "lore", "poison"})
"""Counter kinds the net keeps elsewhere: in a creature kind's body and bonus (`ctr:`, `mctr:`),
a planeswalker's loyalty, a Saga's lore, a player's poison."""


def _own_counter(node: Any) -> str | None:
    """The counter kind of a `putCounters` effect or a `removeCounters` cost on its own permanent
    (`self`), one the net does not keep elsewhere (`OWN_COUNTERS_ELSEWHERE`): a charge, a spore.
    Its counters are the permanent's own (`pctr:side:card:counter`)."""
    if not isinstance(node, Mapping) or node.get("kind") not in {"putCounters", "removeCounters"}:
        return None
    on = node.get("permanent") or node.get("object") or {}
    counter = str(node.get("counter") or "")
    if not isinstance(on, Mapping) or on.get("kind") != "self" or not counter or counter in OWN_COUNTERS_ELSEWHERE:
        return None
    return counter


def _node_at(root: Any, path: str) -> Any:
    """The IR node at a provenance path (`rules[1].effects[0]`), or None."""
    node: Any = {"rules": root}
    for name, index in re.findall(r"([A-Za-z_]+)(?:\[(\d+)\])?", path):
        node = node.get(name) if isinstance(node, Mapping) else None
        if index:
            node = node[int(index)] if isinstance(node, list) and int(index) < len(node) else None
        if node is None:
            return None
    return node


def _becomes(definition: Mapping[str, Any], path: str) -> tuple[str | None, float | None, float | None] | None:
    """What a target creature becomes with "loses all abilities" until end of turn (the
    `installLoseAllAbilities` at `path`), read on the effects beside it on the same target: its
    new colours (`setColors`, mana letters; None: its own) and base power and toughness
    (`setBasePowerToughness`, constants; None: its own). None when the loss lasts otherwise, or
    a change beside it is not one the net reads."""
    effect = _node_at(definition.get("rules"), path)
    siblings = _node_at(definition.get("rules"), path.rsplit("[", 1)[0]) if "[" in path else None
    if not isinstance(effect, Mapping) or not isinstance(siblings, list) or \
            (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
        return None
    colors: str | None = None
    power: float | None = None
    toughness: float | None = None
    for other in siblings:
        if not isinstance(other, Mapping) or other is effect or other.get("object") != effect.get("object"):
            continue
        if (other.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
            return None
        if other.get("kind") == "setColors" and isinstance(other.get("colors"), list):
            colors = "".join(c for c in "WUBRG" if c in {str(x) for x in other["colors"]})
        elif other.get("kind") == "setBasePowerToughness":
            values = [other.get(key) or {} for key in ("power", "toughness")]
            if not all(isinstance(v, Mapping) and v.get("kind") == "integer" for v in values):
                return None
            power, toughness = _number(values[0].get("value")), _number(values[1].get("value"))
        elif other.get("kind") not in {"modifySubtypeSet", "setCardTypes", "addCardType"}:
            return None  # another change on the same creature: not read with this one
    return colors, power, toughness


PLAYER_EVENTS = {"cardDrawn": "a card drawn", "lifeGained": "life gained", "playerDiscardedCard": "a card discarded"}
"""Player events the net signals (`player_signals`), with their trigger label."""
EVENT_AMOUNTS = {"lifeGained": "lifeGainedAmount"}
"""The value a player event gives its triggers ("that much"), by the decision id they read it from."""

OWN_REMOVALS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "modifyPowerToughness"})


def _target_decision(definition: Mapping[str, Any], path: str, *keys: str) -> Mapping[str, Any] | None:
    """The target decision of the effect at `path` (its `keys` name a chosen target), declared
    by the effect's rule or by another rule of the card."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping):
        return None
    aimed = next((effect.get(k) for k in keys if isinstance(effect.get(k), Mapping)), None) or {}
    rule = _node_at(definition.get("rules"), path.split(".", 1)[0])
    if aimed.get("kind") == "decisionResult" and isinstance(rule, Mapping):
        # chosen as the effect resolves: the `choosePermanents` it names
        from .cast_profile import _walk

        return next((e for e in _walk(rule.get("effects")) if e.get("kind") == "choosePermanents"
                     and e.get("id") == aimed.get("decisionId")), None)
    if aimed.get("kind") not in {"chosenTarget", "chosenTargets"}:
        return None
    for rules in ([rule], definition.get("rules") or []):
        for candidate_rule in rules:
            decisions = ((candidate_rule or {}).get("declaration") or {}).get("decisions") or [] \
                if isinstance(candidate_rule, Mapping) else []
            for decision in decisions:
                if isinstance(decision, Mapping) and decision.get("id") == aimed.get("id"):
                    return decision
    return None


def _shrink(definition: Mapping[str, Any], path: str) -> float | None:
    """X of a -X/-X (a fixed negative toughness change) on a chosen target creature at `path`."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
            (effect.get("object") or {}).get("kind") != "chosenTarget":
        return None
    toughness = effect.get("toughness") or {}
    value = toughness.get("value") if isinstance(toughness, Mapping) and toughness.get("kind") == "integer" else None
    return float(-value) if isinstance(value, int) and value < 0 else None


def _fight(definition: Mapping[str, Any]) -> dict[str, Any] | None:
    """A spell's fight between a chosen creature of its caster's and a chosen creature of
    another player's, and the fixed +X/+Y the spell gives the first (0, 0 if none)."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
        fight = next((e for e in effects if e.get("kind") == "fightPermanents"), None)
        first, second = ((fight or {}).get(k) or {} for k in ("first", "second"))
        if fight is None or first.get("kind") != "chosenTarget" or second.get("kind") != "chosenTarget":
            continue
        pump = (0.0, 0.0)
        for e in effects:
            values = [e.get(k) or {} for k in ("power", "toughness")]
            if e.get("kind") == "modifyPowerToughness" and (e.get("object") or {}).get("id") == first.get("id") and \
                    all(v.get("kind") == "integer" for v in values):
                pump = (_number(values[0].get("value")), _number(values[1].get("value")))
        return {"pump": pump, "first": str(first.get("id"))}
    return None
def _deathtouch_mark(dealt: Lin, info: Mapping[str, Any], toughness: Lin) -> Lin:
    """The damage a fighter marks: its power, and for a deathtouch one the other's toughness too
    (any damage it deals is lethal, CR 702.2b), so the marked damage reaches it."""
    if "deathtouch" not in info["keywords"]:
        return dealt
    return Lin(dealt.const + toughness.const, (*dealt.terms, *toughness.terms), floor=dealt.floor)


def _counter_filter(where: Any) -> tuple[Any, str | None]:
    """A filter with "a +1/+1 (or -1/-1) counter on it" (`hasCounter`) split into the filter
    without that test, read on the card, and the counter, read on the kind's counters."""
    if not isinstance(where, Mapping):
        return where, None
    if where.get("kind") == "hasCounter" and where.get("counter") in {"+1/+1", "-1/-1"}:
        return None, str(where.get("counter"))
    if where.get("kind") == "and":
        rest, counter = [], None
        for operand in where.get("operands") or []:
            if isinstance(operand, Mapping) and operand.get("kind") == "hasCounter" and \
                    operand.get("counter") in {"+1/+1", "-1/-1"} and counter is None:
                counter = str(operand.get("counter"))
            else:
                rest.append(operand)
        if counter is not None:
            return ({**where, "operands": rest} if len(rest) > 1 else rest[0] if rest else None), counter
    return where, None


def _present(side: str, kind: str) -> Guard:
    """A creature of the kind is on the battlefield, in any of its places there."""
    return Guard(f"bf:{side}:{kind}", ">=", Lin(1.0, tuple((-1.0, f"{z}:{side}:{kind}", False)
                                                        for z in BATTLEFIELD_ZONES if z != "bf"), floor=-1e9))


def _kind_matches(definition: Mapping[str, Any], keywords: Iterable[str], where: Any,
                  matches: Callable[[Mapping[str, Any], Any], bool]) -> bool:
    """A filter on a creature kind: its `hasKeyword` tests read on the kind's keywords (granted
    ones included), the rest on its card."""
    if not isinstance(where, Mapping):
        return True
    kind = where.get("kind")
    if kind == "hasKeyword":
        return str(where.get("value")) in set(keywords)
    if kind == "not":
        return not _kind_matches(definition, keywords, where.get("operand"), matches)
    if kind in {"and", "or"}:
        tests = (_kind_matches(definition, keywords, operand, matches) for operand in where.get("operands") or [])
        return all(tests) if kind == "and" else any(tests)
    return matches(definition, where)


def _target_pump(definition: Mapping[str, Any], path: str) -> tuple[float, float] | None:
    """+X/+Y (fixed, toughness not lowered) on a chosen target creature at `path`."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
            (effect.get("object") or {}).get("kind") != "chosenTarget":
        return None
    values = [effect.get(key) or {} for key in ("power", "toughness")]
    if any(not isinstance(v, Mapping) or v.get("kind") != "integer" or not isinstance(v.get("value"), int)
           for v in values):
        return None
    power, toughness = (float(v["value"]) for v in values)
    return (power, toughness) if toughness >= 0 else None


def _target_controllers(definition: Mapping[str, Any], path: str) -> set[str]:
    """Whose permanents the target of the effect at `path` may be: {"foe", "own"} unless its
    candidates name a controller; the opponent's when the target is not read."""
    decision = _target_decision(definition, path, "permanent", "object", "recipient")
    if decision is None:
        return {"foe"}
    controller = (decision.get("candidates") or {}).get("controller")
    if not isinstance(controller, Mapping):
        return {"foe", "own"}
    if controller.get("kind") in {"opponentsOf", "opponent"}:
        return {"foe"}
    if controller.get("kind") in {"you", "controllerOf"} and \
            (controller.get("object") or {"kind": "self"}).get("kind") == "self":
        return {"own"}
    return {"foe", "own"}


def _targets_a_player(definition: Mapping[str, Any], path: str) -> bool:
    """Is the effect at `path` aimed at a chosen target that may be either player (its
    candidates are players or any target, not only opponents)?"""
    decision = _target_decision(definition, path, "player", "recipient")
    if decision is None:
        return False
    candidates = decision.get("candidates") or {}
    kinds = {candidates.get("kind")} | {part.get("kind") for part in candidates.get("sets") or []
                                        if isinstance(part, Mapping)}
    if (candidates.get("where") or {}).get("kind") == "isOpponentOf" and candidates.get("kind") == "players":
        return False  # "target opponent": players filtered to the opponents
    return bool(kinds & {"players", "anyTarget"})


def _target_player_edict(rule: Mapping[str, Any]) -> tuple[Any, int, bool] | None:
    """A spell's "target player sacrifices N creatures": the target player chooses N of their
    creatures (`chooseCards` from their permanents), then sacrifices the cards chosen. (The
    creature filter, N, whether the target may be either player), or None."""
    from .walker import _types_in

    if not isinstance(rule, Mapping):
        return None
    decisions = {str(d.get("id")): d for d in (rule.get("declaration") or {}).get("decisions") or []
                 if isinstance(d, Mapping)}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    for choose in effects:
        player = choose.get("player") or {}
        source = choose.get("from") or {}
        decision = decisions.get(str(player.get("id"))) if player.get("kind") == "chosenTarget" else None
        if choose.get("kind") != "chooseCards" or decision is None or source.get("kind") != "eachPermanent" or \
                source.get("player") != player or "Creature" not in _types_in(source.get("where")):
            continue
        sacrificed = any(e.get("kind") == "sacrificePermanents" and e.get("player") == player and
                         (e.get("objects") or {}).get("kind") == "decisionResult" and
                         (e.get("objects") or {}).get("decisionId") == choose.get("id") for e in effects)
        candidates = decision.get("candidates") or {}
        if not sacrificed or candidates.get("kind") != "players":
            continue
        count = int(_number((choose.get("count") or {}).get("value")) or 1)
        either = (candidates.get("where") or {}).get("kind") != "isOpponentOf"
        return source.get("where"), count, either
    return None


def _controller_of_self(player: Any) -> bool:
    """`player` is the controller of the ability's own source."""
    return isinstance(player, Mapping) and player.get("kind") == "controllerOf" and \
        (player.get("object") or {}).get("kind") == "self"


def _other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def _mirrored_place(place: str) -> str:
    """A place seen from the other player's side (`res:me:...` <-> `res:opponent:...`)."""
    parts = place.split(":")
    return ":".join(_other(part) if part in {"me", "opponent"} else part for part in parts)


def _mirrored_arcs(entry: tuple[Any, Any, Any]) -> tuple[Any, Any, Any]:
    """An ability's arcs and target picks as its controller's opponent would have them: an
    ability of a card that changed sides (`picked_enters`)."""
    inputs, outputs, picks = entry
    return [(_mirrored_place(p), w) for p, w in inputs], [(_mirrored_place(p), w) for p, w in outputs], [({**edge, "from": _mirrored_place(str(edge.get("from"))),
                                           "to": _mirrored_place(str(edge.get("to")))}, how, what)
                                          for edge, how, what in picks]


HELPFUL_EFFECTS = frozenset({"grantKeyword", "modifyPowerToughness", "putCounters", "untapPermanent"})
"""Effects on each permanent of a chosen player that help that player (a mode aimed at me)."""


def _mode_player(rules: Sequence[Mapping[str, Any]], mode: str) -> str | None:
    """The player a mode of a modal spell is aimed at when the mode chooses a target player whose
    permanents its effects reach (`eachPermanent` of that `chosenTarget`, a "possessor" target):
    the opponent when only an opponent may be chosen, or when the effect harms them (damage, a
    destruction); me for a grant, a pump, +1/+1 counters, an untap (the walker puts those on the
    caster's own permanents). None when the mode chooses no such player."""
    for rule in rules:
        for choice in (rule.get("declaration") or {}).get("decisions") or []:
            candidates = choice.get("candidates") if isinstance(choice, Mapping) else None
            if not isinstance(candidates, Mapping) or candidates.get("kind") != "players" or \
                    (choice.get("condition") or {}).get("value") != mode:
                continue
            if (candidates.get("where") or {}).get("kind") == "isOpponentOf":
                return "opponent"
            for effect in _walk_effects(rule.get("effects")):
                for key in ("object", "recipient", "permanent", "permanents"):
                    reached = effect.get(key)
                    player = reached.get("player") if isinstance(reached, Mapping) else None
                    if not isinstance(player, Mapping) or player.get("kind") != "chosenTarget" or \
                            player.get("id") != choice.get("id"):
                        continue
                    helps = effect.get("kind") in HELPFUL_EFFECTS and effect.get("counter") != "-1/-1" and \
                        all(_number((effect.get(k) or {}).get("value")) >= 0 for k in ("power", "toughness"))
                    return "me" if helps else "opponent"
    return None


def _mode_choice(rules: Sequence[Mapping[str, Any]]) -> tuple[str, list[str], int, int] | None:
    """A spell whose caster chooses one or more of its modes (a `chooseModes` of a maximum above
    1, its effects conditioned on the choice): the decision's id, its modes, and the fewest and
    most modes chosen (the most no more than the modes, none repeated), else None."""
    for rule in rules:
        if rule.get("kind") != "spellAbility":
            continue
        for decision in (rule.get("declaration") or {}).get("decisions") or []:
            if not isinstance(decision, Mapping) or decision.get("kind") != "chooseModes":
                continue
            maximum, minimum = decision.get("maximum"), decision.get("minimum")
            top = _number(maximum.get("value")) if isinstance(maximum, Mapping) else _number(maximum)
            low = _number(minimum.get("value")) if isinstance(minimum, Mapping) else _number(minimum)
            options = [str(o) for o in decision.get("options") or []]
            if top > 1 and len(options) > 1:
                return str(decision.get("id")), options, max(1, int(low)), min(int(top), len(options))
    return None


def _selection_mode(rules: Any, path: str) -> tuple[str, str] | None:
    """The (decision, mode) of the `selectionContains` conditional whose branch holds the effect
    at `path` (`rules[i].effects[j]...`), else None."""
    head = re.match(r"rules\[\d+\]\.effects\[\d+\]", path)
    node = _node_at(rules, head.group(0)) if head else None
    condition = (node.get("condition") or {}) if isinstance(node, Mapping) else {}
    if node is None or node.get("kind") != "conditional" or condition.get("kind") != "selectionContains" or \
            "value" not in condition:
        return None
    return str((condition.get("selection") or {}).get("decisionId")), str(condition["value"])


def _modal_effects(effects: Any) -> Iterator[tuple[Mapping[str, Any], tuple[str, str] | None]]:
    """A rule's top-level effects, and those in the `then` of a conditional on a chosen mode (a
    `selectionContains`), each with the (decision, mode) it needs (None at the top)."""
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        condition = effect.get("condition") or {}
        if effect.get("kind") == "conditional" and condition.get("kind") == "selectionContains" and \
                "value" in condition:
            selection = (str((condition.get("selection") or {}).get("decisionId")), str(condition["value"]))
            yield from ((e, selection) for e in effect.get("then") or [] if isinstance(e, Mapping))
        else:
            yield effect, None


def _delayed_exile_step(definition: Mapping[str, Any], path: str) -> str | None:
    """The step at whose beginning the tokens the `createTokens` at `path` makes are exiled, by a
    delayed trigger the same ability installs (it captures their binding and moves them to
    exile, CR 603.7); None otherwise."""
    from .cast_profile import _walk

    made = _node_at(definition.get("rules"), path)
    head = re.match(r"rules\[\d+\]", path)
    if not isinstance(made, Mapping) or made.get("kind") != "createTokens" or not made.get("bind") or not head:
        return None
    bind = str(made["bind"])
    for node in _walk(_node_at(definition.get("rules"), head.group(0))):
        if node.get("kind") != "installDelayedStepTrigger" or bind not in (node.get("captureBindings") or []):
            continue
        if any(e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "exile" and
               (e.get("cards") or {}).get("binding") == bind for e in _walk(node.get("effects"))):
            return ENGINE_STEPS.get(str(node.get("step")), str(node.get("step")))
    return None


def _move_key(t: Transition) -> tuple[Any, ...]:
    """What a move does, whatever choices named it: its arcs and guards, in any order."""
    return (tuple(sorted((p, str(w)) for p, w in t.inputs)), tuple(sorted((p, str(w)) for p, w in t.outputs)),
            tuple(sorted((p, str(w)) for p, w in t.reads)), tuple(sorted(str(g) for g in t.guards)),
            tuple(t.transfers), tuple(t.resets), str(t.generic))


def _delayed_return_step(rule: Mapping[str, Any]) -> str | None:
    """The step of "when this dies, return this card to its owner's hand at the beginning of the
    next <step>": a dies trigger of its own whose one effect installs a delayed step trigger that
    moves the card itself (`self`) to its owner's hand. None otherwise.

    A return of the card that died named as the event's card (`triggeringCard`) is not read: the
    Engine installs that delayed trigger and resolves it, but moves no card (the card stays in the
    graveyard), so a line that counts on the card in hand would not hold there. Read it again once
    the Engine moves the triggering card."""
    event = rule.get("event") or {}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if event.get("kind") != "permanentDied" or (event.get("object") or {}).get("kind") != "self" or \
            len(effects) != 1 or effects[0].get("kind") != "installDelayedStepTrigger":
        return None
    inner = [e for e in effects[0].get("effects") or [] if isinstance(e, Mapping)]
    if len(inner) != 1 or inner[0].get("kind") != "moveCards" or \
            (inner[0].get("cards") or {}).get("kind") != "self" or \
            (inner[0].get("to") or {}).get("kind") != "hand":
        return None  # (`triggeringCard`: the Engine gap above)
    return ENGINE_STEPS.get(str(effects[0].get("step")), str(effects[0].get("step")))


def _delayed(definition: Mapping[str, Any], path: str) -> bool:
    """The effect at `path` lies inside a delayed trigger an ability installs (CR 603.7)."""
    head = re.match(r"rules\[\d+\](?:\.effects\[\d+\])+", path)
    if not head:
        return False
    steps = re.findall(r"\.effects\[\d+\]", head.group(0))
    at = head.group(0)[: head.group(0).index(".effects")]
    for step in steps[:-1] if path == head.group(0) else steps:
        at += step
        node = _node_at(definition.get("rules"), at)
        if isinstance(node, Mapping) and node.get("kind") in {"installDelayedStepTrigger", "installCreatedTrigger"}:
            return True
    return False


def _sacrifices_when_unattached(definition: Mapping[str, Any]) -> bool:
    """An Equipment or Aura whose own trigger on becoming unattached sacrifices the permanent it
    was attached to (`permanentUnattached` of itself, `sacrificePermanent` of the triggering one)."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        if event.get("kind") == "permanentUnattached" and (event.get("object") or {}).get("kind") == "self" and \
                any(isinstance(e, Mapping) and e.get("kind") == "sacrificePermanent"
                    and (e.get("permanent") or {}).get("kind") == "triggeringPermanent" for e in rule.get("effects") or []):
            return True
    return False


def _bindings(definition: Mapping[str, Any]) -> dict[str, Any]:
    """A card's bound values: `stats`, the decision ids an additional sacrifice binds to the
    sacrificed creature's power or toughness; `sacrificed`, the bindings of the objects its
    effects sacrifice; `dealt`, the bindings of the damage its effects deal, to their amount;
    `chosen`, the bindings of the numbers its effects choose as they resolve; `values`, the
    numbers a `bind` names ("where X is the number of ..."), to their quantity."""
    out: dict[str, Any] = {"stats": {}, "sacrificed": set(), "dealt": {}, "chosen": set(), "values": {}}
    stack: list[Any] = [definition.get("rules")]
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            if node.get("kind") == "sacrificePermanent":
                for key, stat in (("bindPowerAs", "power"), ("bindToughnessAs", "toughness")):
                    if node.get(key):
                        out["stats"][str(node[key])] = stat
            if node.get("kind") == "sacrificePermanents" and node.get("bind"):
                out["sacrificed"].add(str(node["bind"]))
            if node.get("kind") == "chooseNumber" and node.get("bind"):
                out["chosen"].add(str(node["bind"]))
            if node.get("kind") == "dealDamage" and node.get("bindDealtAs") and node.get("amount") is not None:
                out["dealt"][str(node["bindDealtAs"])] = node["amount"]
            if node.get("kind") == "loseLife" and node.get("bind") and node.get("amount") is not None:
                out["dealt"][str(node["bind"])] = node["amount"]  # "you gain life equal to the life lost"
            if node.get("kind") == "bind" and node.get("id") and isinstance(node.get("value"), Mapping) and \
                    str(node["value"].get("kind")) in BOUND_COUNTS:
                out["values"][str(node["id"])] = node["value"]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def _x_in_costs(rule: Mapping[str, Any]) -> int:
    """How many {X} an activated ability's mana costs hold."""
    return sum(str(c.get("manaCost") or "").count("{X}") for c in rule.get("costs") or []
               if isinstance(c, Mapping) and c.get("kind") == "payMana")


def _paid_x(definition: Mapping[str, Any]) -> bool:
    """A card with an activated ability that announces X and pays it in its costs."""
    return any(isinstance(rule, Mapping) and rule.get("kind") == "activatedAbility" and _x_in_costs(rule)
               for rule in definition.get("rules") or [])


def _sacrificed_creature(definition: Mapping[str, Any]) -> tuple[Any, bool] | None:
    """A spell that sacrifices one of its controller's creatures, as an additional cost or as an
    effect: (the filter, whether the source is excluded), or None."""
    from .walker import _types_in

    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        declaration = rule.get("declaration") or {}
        decisions = {str(d.get("id")): d for d in declaration.get("decisions") or [] if isinstance(d, Mapping)}
        for cost in declaration.get("additionalCosts") or []:
            chosen = cost.get("permanent") or {} if isinstance(cost, Mapping) else {}
            if isinstance(cost, Mapping) and cost.get("kind") == "sacrificePermanent" and chosen.get("kind") == "chosenObject":
                candidates = (decisions.get(str(chosen.get("id"))) or {}).get("candidates") or {}
                if "Creature" in _types_in(candidates.get("where")):
                    return candidates.get("where"), bool(candidates.get("excludeSource"))
        for effect in rule.get("effects") or []:
            player = (effect.get("player") or {}) if isinstance(effect, Mapping) else {}
            if isinstance(effect, Mapping) and effect.get("kind") == "sacrificePermanents" \
                    and player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self" \
                    and "Creature" in _types_in(effect.get("where")) \
                    and (effect.get("count") or {}).get("value", 1) == 1:
                return effect.get("where"), False
    return None


def _bind_expr(expr: Expr, stats: Mapping[str, Lin]) -> Expr:
    """`expr` with the placeholder places of `stats` replaced by their expressions."""
    if isinstance(expr, Lin):
        if not any(place in stats for _, place, _ in expr.terms):
            return expr
        total, terms = expr.const, []
        for coef, place, harmful in expr.terms:
            if place in stats:
                total += coef * stats[place].const
                terms += [(coef * c, p, h) for c, p, h in stats[place].terms]
            else:
                terms.append((coef, place, harmful))
        return Lin(total, tuple(terms), expr.floor)
    if isinstance(expr, Least):
        return Least(_bind_expr(expr.a, stats), _bind_expr(expr.b, stats))
    if isinstance(expr, Unless):
        return Unless(expr.place, _bind_expr(expr.inner, stats))
    return expr


def _bind_arcs(arcs: Iterable[tuple[str, Expr]], stats: Mapping[str, Lin]) -> list[tuple[str, Expr]]:
    return [(place, _bind_expr(weight, stats)) for place, weight in arcs]


def _live_power(card: Mapping[str, Any], definition: Mapping[str, Any]) -> float:
    """Printed power, its modifier and +1/+1 and -1/-1 counters, as the SDK's `Card.power`."""
    printed = str(definition.get("power") or "0")
    base = float(printed) if printed.lstrip("-").isdigit() else 0.0
    counters = card.get("counters") or {}
    plus = _number(counters.get("+1/+1")) if isinstance(counters, Mapping) else 0.0
    minus = _number(counters.get("-1/-1")) if isinstance(counters, Mapping) else 0.0
    return base + _number(card.get("powerModifier")) + plus - minus


OPTIONAL_EFFECTS = frozenset({"optionalPayCostPerformEffects", "optionalAction"})


def _optional(rule: Mapping[str, Any]) -> bool:
    """A triggered ability whose effects start with a choice to do them ("you may", "you may
    pay"), with nothing done on a refusal."""
    return any(isinstance(e, Mapping) and e.get("kind") in OPTIONAL_EFFECTS and not e.get("declineEffects")
               for e in rule.get("effects") or [])


def _returns_self_attached(rule: Mapping[str, Any]) -> bool:
    """A trigger whose effects move its own card from the graveyard to the battlefield and attach
    it to the permanent whose entering triggered it."""
    from .cast_profile import _walk

    nodes = list(_walk(rule.get("effects")))
    return any(n.get("kind") == "moveCards" and (n.get("cards") or {}).get("kind") == "self"
               and (n.get("from") or {}).get("kind") == "graveyard" and (n.get("to") or {}).get("kind") == "battlefield"
               for n in nodes) and \
        any(n.get("kind") == "attachPermanent" and (n.get("to") or {}).get("kind") == "observedEventObject"
            for n in nodes)


COPY_EXCEPTIONS = frozenset({"setBasePowerToughness", "removeSupertype", "removeManaCost", "addSubtypes",
                             "addCardTypes"})
"""The exceptions of a token copy the net reads (CR 707.9b): its body, not legendary, no mana cost;
a type or subtype added changes nothing the net reads."""

EVENT_OBJECTS = frozenset({"triggeringCard", "triggeringPermanent"})
"""The object an event names: the card, or the permanent it was as it left (CR 400.7, 707.2: a
copy of the permanent that died is a copy of that card)."""


def _event_card_plan(rule: Any) -> dict[str, Any] | None:
    """A trigger whose every effect acts on the card its event names (`triggeringCard`, CR 400.7):
    it moves the card ("exile it", "return that card to the battlefield", "return it to its
    owner's hand") and/or makes a token copy of it ("create a token that's a copy of it, except
    it's 1/1"), maybe as a choice ("you may ..., if you do ..."). Its plan: where the card goes
    (`to`, None: it stays), the copy's body (`copy`: (power, toughness), None for the card's own
    or for no copy, `copied` telling which), and whether its controller may decline. None for a
    trigger with any other effect (its arcs are read from the effect graph)."""
    if not isinstance(rule, Mapping):
        return None
    plan: dict[str, Any] = {"to": None, "copy": None, "copied": False, "optional": False}

    def visit(effects: Any) -> bool:
        for effect in effects or []:
            if not isinstance(effect, Mapping):
                return False
            kind = effect.get("kind")
            if kind in {"optionalAction", "optionalEffects", "performAction"}:
                if effect.get("declineEffects"):
                    return False
                plan["optional"] = plan["optional"] or kind != "performAction"
                inner = [*(effect.get("effects") or effect.get("actions") or []),
                         *([effect["action"]] if isinstance(effect.get("action"), Mapping) else []),
                         *(effect.get("onPerformed") or [])]
                if not visit(inner):
                    return False
            elif kind == "moveCards" and (effect.get("cards") or {}).get("kind") in EVENT_OBJECTS and \
                    plan["to"] is None and (effect.get("to") or {}).get("kind") in {"exile", "battlefield", "hand"}:
                plan["to"] = (effect.get("to") or {}).get("kind")
            elif kind == "createTokens" and not plan["copied"]:
                token = effect.get("token") or {}
                quantity = effect.get("quantity") or {"kind": "integer", "value": 1}
                if token.get("kind") != "copyOf" or (token.get("object") or {}).get("kind") not in EVENT_OBJECTS or \
                        quantity.get("kind") != "integer" or _number(quantity.get("value")) != 1:
                    return False
                for change in token.get("except") or []:
                    if not isinstance(change, Mapping) or change.get("kind") not in COPY_EXCEPTIONS:
                        return False
                    if change.get("kind") == "setBasePowerToughness":
                        body = [change.get(key) or {} for key in ("power", "toughness")]
                        if any(v.get("kind") != "integer" for v in body):
                            return False
                        plan["copy"] = (_number(body[0].get("value")), _number(body[1].get("value")))
                plan["copied"] = True
            else:
                return False
        return True

    if not visit(rule.get("effects")) or (plan["to"] is None and not plan["copied"]):
        return None
    return plan


def _attached_departure(event: Any) -> tuple[str, ...] | None:
    """"When enchanted creature is put into exile" (a `move` event pattern whose subject is the
    permanent the source is attached to, from the battlefield, CR 603.10a): the zones it fires
    for, as the net names them; None for another event."""
    if not isinstance(event, Mapping) or event.get("kind") != "eventPattern" or event.get("lemma") != "move":
        return None
    moved = (event.get("subject") or {}).get("object") or {}
    if moved.get("kind") != "attachedPermanent" or ((moved.get("attachment") or {"kind": "self"}).get("kind") != "self") \
            or event.get("from") not in (None, "battlefield"):
        return None
    zones = {"graveyard": "gy", "exile": "exile", "hand": "hand", "library": "lib"}
    to = event.get("to")
    if to is None:
        return tuple(zones.values())
    return (zones[str(to)],) if to in zones else None


def _paths(node: Any, path: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Every mapping with a `kind` in an IR node, with its provenance path (`rules[0].effects[1]`)."""
    if isinstance(node, Mapping):
        if node.get("kind"):
            yield path, node
        for key, value in node.items():
            yield from _paths(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _paths(value, f"{path}[{i}]")


def _exile_returns(rule: Any) -> bool:
    """A rule that exiles an object, then puts that same object onto the battlefield (a flicker:
    an `exilePermanent` bound, a `moveCards` of the bound objects to the battlefield)."""
    if not isinstance(rule, Mapping):
        return False
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    bound = {e.get("bind") for e in effects if e.get("kind") == "exilePermanent" and e.get("bind")}
    return any(e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "battlefield" and
               (e.get("cards") or {}).get("kind") == "boundObjects" and (e.get("cards") or {}).get("binding") in bound
               for e in effects)


PAIRED_EFFECTS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "tapPermanent"})
"""The effects an "up to N targets" move may take two creatures with (`_target_pairs`)."""


def _summed(arcs: Iterable[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
    """Constant arcs on the same place added up (two creatures of one kind take 2 of its place)."""
    total: dict[str, float] = {}
    other: list[tuple[str, Expr]] = []
    for place, weight in arcs:
        value = weight.constant()
        if value is None:
            other.append((place, weight))
        else:
            total[place] = total.get(place, 0.0) + value
    return [*((place, const(value)) for place, value in total.items()), *other]


def _walk_effects(node: Any) -> Iterator[Mapping[str, Any]]:
    """Every mapping with a `kind` in a rule, at any depth (effects inside conditionals, choices)."""
    if isinstance(node, Mapping):
        if node.get("kind"):
            yield node
        for value in node.values():
            yield from _walk_effects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_effects(value)


def _poison_condition(condition: Any) -> float | None:
    """`an opponent has at least n poison counters` (a player quantifier over the opponents of
    the source's controller): n; None for any other condition."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "playerQuantifier" or \
            condition.get("quantifier") != "some" or (condition.get("players") or {}).get("kind") != "opponentsOf":
        return None
    inner = condition.get("condition") or {}
    left, right = inner.get("left") or {}, inner.get("right") or {}
    if inner.get("kind") != "compare" or left.get("kind") != "countPlayerCounters" or \
            left.get("counter") != "poison" or right.get("kind") != "integer":
        return None
    least = _number(right.get("value"))
    return {">=": least, ">": least + 1}.get(str(inner.get("operator")))


def _land_aura_kind(land: str, aura: str) -> str:
    """The land of a name an Aura enchants, as a land of its own (`land_attach_variants`)."""
    return f"{land}+{aura}"


def _enchants_land(definition: Mapping[str, Any]) -> bool:
    """An Aura that may enchant any land ("enchant land")."""
    return "Aura" in str(definition.get("typeLine") or "") and \
        _enchant_filter(definition) == {"kind": "cardTypeContains", "value": "Land"}


def _enchant_filter(definition: Mapping[str, Any]) -> Any:
    """The `where` of an Aura's enchant keyword (what it may enchant)."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and (rule.get("ability") or {}).get("kind") == "enchant":
            return (rule.get("ability") or {}).get("where")
    return None


def _target_conditions(effects: Any) -> dict[int, tuple[Any, bool, bool]]:
    """Counters put under a condition on their own target ("if target creature is legendary,
    put a +1/+1 counter on it": a `conditional` whose condition is `objectMatchesFilter` of the
    chosen target the `putCounters` names): per such effect (by `id`), the filter, whether it
    must hold (the `then` branch) or not (`else`), and whether the other branch puts no
    counters (a target that does not meet it gets none)."""
    from .cast_profile import _walk

    out: dict[int, tuple[Any, bool, bool]] = {}
    for node in _walk(effects):
        condition = node.get("condition")
        if node.get("kind") not in {"conditional", "conditionalEffect"} or not isinstance(condition, Mapping) or \
                condition.get("kind") != "objectMatchesFilter":
            continue
        aimed = condition.get("object") or {}
        if not isinstance(aimed, Mapping) or aimed.get("kind") != "chosenTarget":
            continue
        for branch, other_branch in (("then", "else"), ("else", "then")):
            alone = not any(x.get("kind") == "putCounters" for x in _walk(node.get(other_branch)))
            for x in _walk(node.get(branch)):
                on = x.get("permanent") or {}
                if x.get("kind") == "putCounters" and on.get("kind") == "chosenTarget" and \
                        str(on.get("id")) == str(aimed.get("id")):
                    out[id(x)] = (condition.get("where"), branch == "then", alone)
    return out


def _condition_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition holding and for it not holding: a count of events this turn the
    net keeps (`_events_this_turn`), or morbid ("a creature died this turn", any player's:
    `creaturesDied`); None for a condition it does not read."""
    from .graph import other

    if not isinstance(condition, Mapping):
        return None
    check = _events_this_turn(condition, side)
    if check is not None:
        place, least = check
        return [Guard(place, ">=", const(least))], [Guard(place, "<=", const(least - 1))]
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if condition.get("kind") == "compare" and condition.get("operator") in {">=", ">"} and \
            left.get("kind") == "countEventsThisTurn" and left.get("event") == "permanentDied" and \
            not left.get("player") and right.get("kind") == "integer" and \
            (left.get("where") or {}).get("kind") == "cardTypeContains" and \
            (left.get("where") or {}).get("value") == "Creature":
        least = _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
        theirs = ((-1.0, f"creaturesDied:{other(side)}", False),)
        return [Guard(f"creaturesDied:{side}", ">=", Lin(least, theirs, floor=-BIG_GUARD))], \
            [Guard(f"creaturesDied:{side}", "<=", Lin(least - 1, theirs, floor=-BIG_GUARD))]
    return None


def _named_search(definition: Mapping[str, Any]) -> tuple[int, frozenset[str], bool] | None:
    """A spell that chooses a card name, then searches its target opponent's zones for up to N
    cards with that name (`chooseCards` from cards in their zones of the chosen name) and
    exiles them: (N, the zones searched as the net names them: `hand`, `lib`, `gy`, whether
    they draw a card for each card exiled from their hand: a `drawCards` counting the exiled
    cards bound `#from:hand`), else None."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        decisions = {str(d.get("id")): d for d in (rule.get("declaration") or {}).get("decisions") or []
                     if isinstance(d, Mapping)}
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
        named = {str(e.get("id")) for e in effects if e.get("kind") == "chooseCardName"}
        for choose in effects:
            sets = (choose.get("from") or {}).get("sets") or []
            if choose.get("kind") != "chooseCards" or not sets or _number(choose.get("minimum", 0)) != 0:
                continue
            zones = [part.get("zone") or {} for part in sets if isinstance(part, Mapping)]
            players = {str((zone.get("player") or {}).get("id")) for zone in zones}
            decision = decisions.get(next(iter(players))) if len(players) == 1 else None
            if decision is None or ((decision.get("candidates") or {}).get("where") or {}).get("kind") != "isOpponentOf":
                continue
            if not all(isinstance(part, Mapping) and (part.get("where") or {}).get("kind") == "chosenCardName"
                       and str((part.get("where") or {}).get("decisionId")) in named for part in sets):
                continue
            exiled = any(e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "exile" and
                         (e.get("cards") or {}).get("decisionId") == choose.get("id") for e in effects)
            maximum = choose.get("maximum")
            if exiled:
                bound = {str(e.get("bind")) for e in effects if e.get("kind") == "moveCards"
                         and (e.get("cards") or {}).get("decisionId") == choose.get("id") and e.get("bind")}
                draws = any(e.get("kind") == "drawCards" and str((e.get("player") or {}).get("id")) in players
                            and ((e.get("count") or {}).get("objects") or {}).get("binding")
                            in {f"{b}#from:hand" for b in bound} for e in effects)
                short = {"hand": "hand", "library": "lib", "graveyard": "gy"}
                searched = frozenset(short[str(zone.get("kind"))] for zone in zones if zone.get("kind") in short)
                return (int(_number(maximum.get("value") if isinstance(maximum, Mapping) else maximum) or 1),
                        searched, draws)
    return None


def _creature_count_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition comparing the creatures a player controls with a number ("if
    your opponents control no creatures": `countPermanentsControlledByOpponents` of creatures)
    holding and not holding, on the player's `creatures` count; None for another condition."""
    from .graph import other

    if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
        return None
    left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
    where = left.get("where") or {}
    player = (left.get("player") or {}).get("kind")
    if left.get("kind") != "countPermanentsControlledByOpponents" or player not in {"controllerOf", "you"} or \
            where != {"kind": "cardTypeContains", "value": "Creature"} or right.get("kind") != "integer":
        return None
    n, place = _number(right.get("value")), f"creatures:{other(side)}"
    bounds = {"<=": (("<=", n), (">=", n + 1)), "<": (("<=", n - 1), (">=", n)),
              ">=": ((">=", n), ("<=", n - 1)), ">": ((">=", n + 1), ("<=", n))}.get(str(op))
    if bounds is None:
        return None
    (hold_op, hold), (fail_op, fail) = bounds
    return [Guard(place, hold_op, const(hold))], [Guard(place, fail_op, const(fail))]


def _own_card_count_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition comparing the cards in a zone of the source's controller with a
    number ("as long as you have one or fewer cards in hand", "seven or more cards in your
    graveyard"), holding and not holding, on that player's zone count; None for another."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
        return None
    left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
    zone = left.get("zone") or {}
    player = zone.get("player") or {}
    short = {"hand": "hand", "graveyard": "gy", "library": "lib"}.get(str(zone.get("kind")))
    if left.get("kind") != "countCards" or left.get("where") or short is None or right.get("kind") != "integer" or \
            player.get("kind") not in {"controllerOf", "you"} or \
            (player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") != "self"):
        return None
    n, place = _number(right.get("value")), f"{short}:{side}"
    bounds = {"<=": (("<=", n), (">=", n + 1)), "<": (("<=", n - 1), (">=", n)),
              ">=": ((">=", n), ("<=", n - 1)), ">": ((">=", n + 1), ("<=", n))}.get(str(op))
    if bounds is None:
        return None
    (hold_op, hold), (fail_op, fail) = bounds
    return [Guard(place, hold_op, const(hold))], [Guard(place, fail_op, const(fail))]


def _events_this_turn(condition: Mapping[str, Any], side: str) -> tuple[str, float] | None:
    """A condition `count of <event> this turn >= n` the net counts (attacks declared by the
    controller: `attacked:side`); None for any other."""
    if condition.get("kind") != "compare" or condition.get("operator") not in {">=", ">"}:
        return None
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if left.get("kind") != "countEventsThisTurn" or right.get("kind") != "integer":
        return None
    if left.get("where") or (left.get("player") or {}).get("kind") not in {"controllerOf", "you"}:
        return None
    least = _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
    if left.get("event") in {"attackerDeclared", "attackDeclared"}:
        return f"attacked:{side}", least
    if left.get("event") == "permanentLeftBattlefield":
        # revolt: a permanent of the controller's left the battlefield this turn (`leftThisTurn`)
        return f"leftThisTurn:{side}", least
    return None


def _per_attachment(definition: Mapping[str, Any]) -> tuple[float, float]:
    """The power and toughness a creature gains per permanent attached to it, from a static on
    itself whose amount counts the permanents attached to it (`k * count` or `count`)."""
    out = [0.0, 0.0]
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
            continue
        for modifier in rule.get("modifiers") or []:
            if not isinstance(modifier, Mapping) or (modifier.get("objects") or {}).get("kind") != "self":
                continue
            for index, key in enumerate(("power", "toughness")):
                out[index] += _per_attached_count(modifier.get(key))
    return out[0], out[1]


def _counted(quantity: Any) -> tuple[float, Mapping[str, Any]] | None:
    """`count` or `k * count` of permanents: (k, the count)."""
    if not isinstance(quantity, Mapping):
        return None
    if quantity.get("kind") == "countPermanents" and "attachedTo" not in str(quantity.get("where")):
        return 1.0, quantity
    if quantity.get("kind") in {"countOpponentCounters", "countPlayerCounters"} and quantity.get("counter") == "poison":
        return 1.0, quantity
    if quantity.get("kind") == "multiply":
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        for factor, count in ((left, right), (right, left)):
            inner = _counted(count)
            if isinstance(factor, Mapping) and factor.get("kind") == "integer" and inner is not None:
                return _number(factor.get("value")) * inner[0], inner[1]
    return None


def _per_attached_count(quantity: Any) -> float:
    if not isinstance(quantity, Mapping):
        return 0.0
    kind = quantity.get("kind")
    if kind == "countPermanents" and "attachedTo" in str(quantity.get("where")):
        return 1.0
    if kind == "multiply":
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        for factor, count in ((left, right), (right, left)):
            if isinstance(factor, Mapping) and factor.get("kind") == "integer":
                return _number(factor.get("value")) * _per_attached_count(count)
    return 0.0


def _live_toughness(card: Mapping[str, Any], definition: Mapping[str, Any]) -> float:
    """Printed toughness, its modifier and +1/+1 and -1/-1 counters."""
    printed = str(definition.get("toughness") or "0")
    base = float(printed) if printed.lstrip("-").isdigit() else 0.0
    counters = card.get("counters") or {}
    plus = _number(counters.get("+1/+1")) if isinstance(counters, Mapping) else 0.0
    minus = _number(counters.get("-1/-1")) if isinstance(counters, Mapping) else 0.0
    return base + _number(card.get("toughnessModifier")) + plus - minus


def _conjuncts(condition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The operands of a condition read as a conjunction (nested `and` flattened): each becomes
    its own guard, and the guards together admit what all of them admit."""
    if condition.get("kind") != "and":
        return [condition]
    return [part for operand in condition.get("operands") or [] if isinstance(operand, Mapping)
            for part in _conjuncts(operand)]


def _number(value: Any) -> float:
    """A count from an observation field: a number, a numeric string, or a mapping holding one
    (`count`, `amount`, `value`); anything else is 0."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    if isinstance(value, Mapping):
        for key in ("count", "amount", "value"):
            if key in value:
                return _number(value[key])
    return 0.0


def _with_copies(weight: Expr, side: str) -> Expr:
    """A storm spell's effect: once for the spell, once per copy (the storm count)."""
    value = weight.constant()
    if value is None:
        return weight
    return Lin(value, ((value, f"storm:{side}", False),))


def _mentions_x(value: Any) -> bool:
    """A quantity that is (or holds) the X chosen as the spell is cast: a `decisionResult` of
    the `xValue` decision."""
    if isinstance(value, Mapping):
        if value.get("kind") == "decisionResult" and value.get("decisionId") == "xValue":
            return True
        return any(_mentions_x(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_mentions_x(v) for v in value)
    return False


def _x_entering(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The entering options of a creature whose counters count the X paid (`entering_options`
    with more than one X), else none."""
    from .cast_profile import entering_options

    if not _is_type(definition, "Creature") or "{X}" not in str(definition.get("manaCost") or ""):
        return []
    options = entering_options(definition)
    return options if len({o["x"] for o in options}) > 1 else []


def _entry_copy(definition: Mapping[str, Any]) -> Any:
    """The filter of the creature a permanent may enter as a copy of, among its controller's:
    a replacement of its own entering that copies a chosen permanent. None otherwise."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "replacementEffect" or \
                (rule.get("event") or {}).get("kind") != "wouldEnterBattlefield" or \
                ((rule.get("event") or {}).get("object") or {}).get("kind") != "self":
            continue
        for replacement in rule.get("replacement") or []:
            if not isinstance(replacement, Mapping) or replacement.get("kind") != "copyEnteringPermanent":
                continue
            decision = next((d for d in rule.get("decisions") or [] if isinstance(d, Mapping)
                             and d.get("id") == replacement.get("decisionId")), None)
            if decision is not None and decision.get("kind") == "chooseBattlefieldPermanent" and \
                    decision.get("controlledByEnteringController"):
                return decision.get("where") or {"kind": "cardTypeContains", "value": "Creature"}
    return None


def _toughness_printed(definition: Mapping[str, Any]) -> float:
    toughness = str(definition.get("toughness", ""))
    return float(toughness) if toughness.lstrip("-").isdigit() else _toughness(definition)


def _entering_power(definition: Mapping[str, Any]) -> float:
    """Printed power, plus the counters it enters with at its best X (as the v1 graph's clock)."""
    from .cast_profile import entering_options

    printed = _power(definition)
    options = entering_options(definition)
    return max(0.0, printed + max(float(o["power"]) for o in options)) if options else printed


KNOWN_DEPTH = 3
"""How many cards on top of a library the net keeps known in order (`known_library_order`), at
least: `known_library_depth` makes room for the cards a decision shows."""
KNOWN_DEPTH_CAP = 8
"""How many at most: each level is a place per card name of the library, and each move that puts
a card on top moves every level down."""


def known_library_depth(observation: Mapping[str, Any]) -> int:
    """The depth of the known cards on top of a library a net needs for this observation (the
    `observation` of a decision): the most known top cards of a player (the reader's
    `libSeen`), and one more for a card put on top of them, so it does not push the last known one
    out; `KNOWN_DEPTH` at least, `KNOWN_DEPTH_CAP` at most."""
    known = 0
    for player in observation.get("players") or []:
        library = player.get("library") if isinstance(player, Mapping) else None
        if not isinstance(library, list):
            continue
        top = 0
        for card in reversed(library):  # the top last
            if not isinstance(card, Mapping) or _hidden_card(card):
                break
            top += 1
        known = max(known, top)
    return min(KNOWN_DEPTH_CAP, max(KNOWN_DEPTH, known + 1))


def _hidden_card(card: Mapping[str, Any]) -> bool:
    """A card the Engine shows face down to the viewer: hidden in its zone, or with no name."""
    return str(card.get("instanceId", "")).startswith("hidden:") or _card_name(card) in {"", "Hidden card"}


def _incarnation(card: Mapping[str, Any]) -> int | None:
    """The Engine's incarnation number of a card where it is (a new one each time it changes zone),
    from its `trackedZoneObject:object:incarnation:<n>:...` flag."""
    for flag in (card.get("flags") or {}):
        match = re.match(r"trackedZoneObject:object:incarnation:(\d+):", str(flag))
        if match:
            return int(match.group(1))
    return None


ONCE_PER_TURN_FLAGS = ("activationRestriction", "loyaltyAbility")
"""The ids of the Engine's once-per-turn activation limits (CR 602.5b, CR 606.3): a permanent
whose ability with such a limit was activated this turn carries the flag `<id>:turn:<turn>`."""


def _used_this_turn(player: Mapping[str, Any], turn: Any) -> set[str]:
    """The names of `player`'s permanents whose once-per-turn ability is used this turn (every
    copy of the name: one copy still free keeps the name's `once:` place)."""
    if turn is None:
        return set()
    marks = {f"{kind}:turn:{turn}" for kind in ONCE_PER_TURN_FLAGS}
    used: set[str] = set()
    free: set[str] = set()
    for card in player.get("battlefield") or []:
        if not isinstance(card, Mapping):
            continue
        flags = card.get("flags") or {}
        on = {str(f) for f, v in flags.items() if v} if isinstance(flags, Mapping) else {str(f) for f in flags}
        (used if on & marks else free).add(_card_name(card))
    return used - free


def _held_links(net: PetriNet, marking: dict[str, float], sides: Mapping[str, Mapping[str, Any]]) -> None:
    """A card held in exile by a permanent on the battlefield until it leaves (`held:`, read by
    its leave trigger): the Engine does not list the link, so each such source takes the exiled
    permanent card that changed zone first after it entered (the next incarnation number), one
    card per source."""
    sources: list[tuple[int, str, str]] = []
    exiled: list[tuple[int, str, str]] = []
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            number = _incarnation(card) if isinstance(card, Mapping) else None
            name = _card_name(card) if isinstance(card, Mapping) else ""
            if number is not None and any(p.startswith(f"held:{side}:{name}:") for p in net.places):
                sources.append((number, side, name))
        for card in sides.get(side, {}).get("exile") or []:
            number = _incarnation(card) if isinstance(card, Mapping) else None
            if number is not None:  # in its owner's exile
                exiled.append((number, side, _card_name(card)))
    taken: set[int] = set()
    for number, side, name in sorted(sources):
        for later, owner, card in sorted(exiled):
            place = f"held:{side}:{name}:{owner}:{card}"
            if later > number and later not in taken and place in net.places:
                marking[place] += 1
                taken.add(later)
                break


def _card_name(card: Mapping[str, Any]) -> str:
    name = str(_definition(card).get("name") or card.get("name") or "")
    if _definition(card).get("isToken") and name.endswith(" Token"):
        name = name[: -len(" Token")]  # a token set up by a position: "Saproling Token"
    return name


def _token_key(token: Any) -> str:
    import json

    return json.dumps(token, sort_keys=True, default=str)


def net_summary(net: PetriNet) -> dict[str, Any]:
    kinds = Counter(t.kind for t in net.transitions.values())
    return {"places": len(net.places), "transitions": len(net.transitions), "byKind": dict(sorted(kinds.items())),
            "staticFamilies": dict(sorted(net.families.items())),
            "unclassified": dict(net.unclassified.most_common())}


