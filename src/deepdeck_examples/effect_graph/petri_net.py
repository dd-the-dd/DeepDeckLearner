"""The Petri net's data structures and semantics (schema deepdeck-effect-graph/v2).

Owns the arc expressions (`Lin`, `Unless`, `Least`), `Place`, `Guard`, `Transition` and
`PetriNet` (marking, `enabled`, `fire`), and the helpers that work on arcs, guards and transitions
whatever rule made them (differences, sums, bound weights, duplicate merging, the summary).
Nothing here reads the Engine IR or knows a rule of the game beyond how a cost is paid.
"""

from __future__ import annotations

from collections import ChainMap, Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .pace import breathe
from .petri_zones import COLORS

SCHEMA = "deepdeck-effect-graph/v2"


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
        if self.generic is not None:
            item["generic"] = {"side": self.generic[0], "amount": _expr_dict(self.generic[1])}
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


GENERIC_FIRST = "@gen:"
"""The id tag of a move paying its generic with one colour first (`paid_first`)."""


NAMING = "#naming:"
"""The id tag of a move whose permanent chooses a card name as it enters (`entered_naming`)."""


def entered_naming(t: Transition, name: str) -> Transition | None:
    """`t`, its permanent entering with `name` as its chosen card name (CR 201.4), one of its `names`; None for
    another move or name."""
    place = dict(t.provenance.get("names") or ()).get(name)
    return None if place is None else replace(
        t, id=f"{t.id}{NAMING}{name}", label=f"{t.label}, naming {name}", outputs=[*t.outputs, (place, const(1))],
        provenance={**t.provenance, "naming": name})


def paid_first(t: Transition, color: str) -> Transition | None:
    """`t` paying one of its generic mana with `color`, the rest as before; None when it has no fixed
    generic part, or takes that colour by a weight that reads the marking. The generic part of a cost may
    be paid with any mana in the pool (CR 601.2h, 106.4): `fire` pays it greedily (colourless first, then
    the most plentiful colour), one fixed choice, when a later cost may need the colour it spends. One
    whose payment is the greedy one reaches the same marking as the move (a search's seen markings drop
    it); colourless, always spent first, has none."""
    if t.generic is None or color == "C":
        return None
    side, amount = t.generic
    n = amount.constant()
    if n is None or n < 1:
        return None
    inputs = list(t.inputs)
    for target in (f"mana:{side}:{color}", f"mana:{side}"):
        at = [i for i, (p, _) in enumerate(inputs) if p == target]
        if not at:
            inputs.append((target, const(1)))
        elif len(at) == 1 and (w := inputs[at[0]][1].constant()) is not None:
            inputs[at[0]] = (target, const(w + 1))
        else:
            return None
    guards, outputs = list(t.guards), list(t.outputs)
    if t.max_fires is not None:
        # a limited move's payments count against its own limit (`fired:<move>`)
        fired = f"fired:{t.id}"
        guards.append(Guard(fired, "<=", const(t.max_fires - 1)))
        outputs.append((fired, const(1)))
    return replace(
        t, id=f"{t.id}{GENERIC_FIRST}{color}", label=f"{t.label} (pays its generic with {color} first)",
        inputs=inputs, reads=list(t.reads), guards=guards, outputs=outputs, max_fires=None,
        resets=list(t.resets), transfers=list(t.transfers), generic=(side, const(n - 1)) if n > 1 else None,
        provenance={**t.provenance, "genericFirst": color})


class Moves(dict[str, Transition]):
    """A net's moves by id. A move's other payments (`paid_first`) are not listed: like the player who
    first asks whether a card can be cast, a reader sees the move once. Asked for by its id
    (`<move>@gen:<colour>`), a payment is made, and kept. So is the name a permanent chooses as it enters
    (`<move>#naming:<card>`): as listed, the move has named none that matters. And so is a move with a number
    (an X) larger than those written (`numbers.Numbers`)."""

    def __init__(self, moves: Mapping[str, Transition] | None = None) -> None:
        super().__init__(moves or {})
        self._paid: dict[str, tuple[Transition, Transition | None]] = {}
        """Each payment (or name) asked for, with the move it was made from."""
        self.numbers: Any = None
        """The moves whose chosen number has no maximum (`numbers.attach`)."""

    def _larger(self, tid: str) -> Transition | None:
        made: Transition | None = self.numbers.make(tid) if self.numbers is not None else None
        return made

    def payment(self, tid: str) -> Transition | None:
        plain, tag, name = tid.partition(NAMING)
        if tag:
            entering = self.get(plain)
            if entering is None:
                return None
            kept = self._paid.get(tid)
            if kept is None or kept[0] is not entering:
                kept = self._paid[tid] = (entering, entered_naming(entering, name))
            return kept[1]
        base, tag, color = tid.rpartition(GENERIC_FIRST)
        t = super().get(base) or self._larger(base) if tag else None
        if t is None or color not in COLORS:
            return None
        made = self._paid.get(tid)
        if made is None or made[0] is not t:
            made = self._paid[tid] = (t, paid_first(t, color))
        return made[1]

    def payments(self, t: Transition) -> list[Transition]:
        """The other payments of a move of the net, one per colour it may pay its generic with first."""
        if t.generic is None:
            return []
        return [paid for color in COLORS if (paid := self.payment(f"{t.id}{GENERIC_FIRST}{color}")) is not None]

    def __missing__(self, tid: str) -> Transition:
        paid = self.payment(tid) or self._larger(tid)
        if paid is None:
            raise KeyError(tid)
        return paid

    def __contains__(self, tid: object) -> bool:
        return super().__contains__(tid) or isinstance(tid, str) and (
            self.payment(tid) is not None or self._larger(tid) is not None)

    def get(self, tid: str, default: Any = None) -> Any:
        found = super().get(tid)
        return found if found is not None else self.payment(tid) or self._larger(tid) or default


class NetTooLarge(Exception):
    """The net being built has more transitions than its `most`."""


class PetriNet:
    def __init__(self, players: Sequence[str]) -> None:
        self.players = tuple(players)
        self.places: dict[str, Place] = {}
        self.transitions = Moves()
        self.most: int | None = None
        """The transitions it may have while it is built (`NetTooLarge` beyond); None: any number."""
        self.unclassified: Counter[str] = Counter()
        """IR shapes this net could not turn into arcs (a static's modifier kind, a trigger event)."""
        self.unread: dict[str, list[str]] = {}
        """Cards the Engine compiled only in part: `text`, more paragraphs than rules (`petri_unread.text_gaps`).
        `petri_unread.unread_effects` says, card by card, which compiled effect is in no move."""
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
        self.asks: dict[str, list[tuple[list[tuple[Expr, str, Expr, bool]], Expr | None, Expr]]] = {}
        """What the cast of a counterspell asks of the player it counters ("unless they pay ..."): each amount
        with the comparisons it is asked under (whether each must hold); None for an amount the net does not read.
        The last is how many times it is asked: once for the spell, once more for each copy.
        No move reads it: a reader of the stack does (`TurnTree.contrer`)."""
        self.aimless: set[str] = set()
        """The casts of a spell that must have a target (CR 601.2c) which name none: a spell or an ability
        on the stack, or a permanent the net has no variant for (`CastsBuilder.cast`). They stay moves
        of the net; a reader that lists the plays of a position with an empty stack leaves them out."""
        self.needs_stack: set[str] = set()
        """Those of `aimless` whose target is on the stack: no player's choice there (`Mover`). A reader of the stack
        pays for one by naming it."""
        self.arrivals: dict[tuple[str, str], list[tuple[str, Expr, str | None]]] = {}
        """Per card put into a graveyard, (player, name): the trigger places it feeds, with how many tokens, and the
        zone it must come from (`graveyard_arrivals`). The moves that name the card feed them already."""
        self.shields: dict[tuple[str, str], list[tuple[str, bool]]] = defaultdict(list)
        """Per (protected player, source side): the places holding how much of each damage a
        source of that side deals to the player is prevented, and whether only combat damage
        (`replaceDamage` statics, while their source is there; `shielded`)."""
        """Per side and Equipment: the power and toughness it gives the creature it is attached to.
        Where it is: `loose:side:E` (attached to nothing) or `carry:side:E:kind`."""
        self.counted: dict[str, Expr] = {}
        """`counted:i` -> the number of permanents, or the amount (a life total), a count bonus reads:
        the count its bonuses were last brought to (`count_bonuses`); the reader sets it."""
        self.counted_per: dict[str, float] = {}
        """`counted:i` -> N, for a bonus given for every N of its amount: the place holds the whole
        groups of N, rounded down."""
        self.count_unborn: list[tuple[str, str, str, float]] = []
        """(counted place, creature kind zone prefix side:kind, bonus place, per-unit amount): the
        bonus a creature's count static gives its kind, for the reader to set while none is out."""
        self._urgent: tuple[int, list[Transition]] = (-1, [])
        self._weights: dict[tuple[str, Expr], tuple[str, Expr]] = {}  # (`arc`, while it is built)
        self._anchors: dict[str | None, list[tuple[int, Transition]]] = {}
        self.kernel: Any = None
        """The compiled integer net (`netkernel.attach`); None: the Python code below runs."""
        self.per_cast: dict[str, tuple[str, tuple[str, ...]]] = {}
        """What a tax "for each other spell that player has cast this turn" counts (`perCast:`): the place of the spells
        cast, and those of its source's copies in play. It holds the product of the two (`LocksBuilder.taxes_per_spell`)."""
        self.cast_counts: dict[str, tuple[str, bool, frozenset[str] | None]] = {}
        """Per place that counts spells cast: (by whom, this game or this turn, the cards counted or None for all)."""
        self.fired_once: dict[str, tuple[str, str]] = {}
        """Per `fired:` place of a trigger limited to once each turn, its card's only trigger: (side, card)."""
        self.wished: dict[str, float] = {}
        """`side:<player>:<card>` -> its copies in the sideboard, for the cards a wish can take."""
        self.full: PetriNet | None = None
        """The net this one was pruned from (`prune.pruned`): a position is read through it."""
        # each `held:` place's resolutions and fizzle, in order (`held_targets`, `resolve_held`)
        self.resolvers: dict[str, list[Transition]] = {}

    # building

    def arc(self, place: str, weight: Expr) -> tuple[str, Expr]:
        """The arc, the same object for every equal one: a weight is never changed once made (`Expr` is frozen).
        A big net has a million arcs and a few thousand different ones. A pass that knows a move by a weight it
        shares with another arc (`w is taken[0]`, a mill) must have run before its arcs go through here."""
        made = (place, weight)
        return self._weights.setdefault(made, made)

    def share_arcs(self) -> None:
        """Every arc and guard amount of the finished net, once each (`arc`)."""
        amounts: dict[Expr, Expr] = {}
        for t in self.transitions.values():
            t.inputs = [self.arc(*a) for a in t.inputs]
            t.reads = [self.arc(*a) for a in t.reads]
            t.outputs = [self.arc(*a) for a in t.outputs]
            for guard in t.guards:
                guard.rhs = amounts.setdefault(guard.rhs, guard.rhs)
        self._weights = {}

    def place(self, place_id: str, kind: str, side: str | None = None, label: str = "",
              conserved: bool = True) -> str:
        if place_id not in self.places:
            self.places[place_id] = Place(place_id, kind, side, label or place_id, conserved)
        return place_id

    def add(self, transition: Transition) -> Transition:
        breathe()
        if self.most is not None and len(self.transitions) >= self.most:
            raise NetTooLarge(self.most)
        base, n = transition.id, 1
        while transition.id in self.transitions:
            n += 1
            transition.id = f"{base}#{n}"
        # lists of its own: one shared by the variants of a move would take what is added to each of them (a card put
        # on top of a library, a shuffle) once per variant
        transition.inputs, transition.reads, transition.outputs, transition.guards, transition.resets, \
            transition.transfers = (list(transition.inputs), list(transition.reads), list(transition.outputs),
                                    list(transition.guards), list(transition.resets), list(transition.transfers))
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
        return sorted((p for p, v in marking.items() if v > 0 and (p in self.resolvers or p.startswith("held:") and self.resolving(p))),
                      reverse=True)

    def resolving(self, place: str) -> Sequence[Transition]:
        """The moves that resolve what waits at `place`: those of the net, or of a number larger than it writes."""
        found = self.resolvers.get(place)
        if found is None and self.transitions.numbers is not None and place.startswith("held:"):
            return [t for _, t in self.transitions.numbers.at(place) if t.provenance.get("held")]
        return found or ()

    def resolve_held(self, marking: Mapping[str, float]) -> dict[str, float]:
        """The marking once every move waiting on the stack (`held:` places, `held_targets`) has
        resolved, the last one first: each resolves when its target is still there, else fizzles
        (CR 608.2b), then the urgent transitions settle. Deterministic: no choice is made here."""
        current = self.settle(marking)
        for _ in range(64):
            waiting = self.waiting(current)
            if not waiting:
                break
            step = next((t for t in self.resolving(waiting[0]) if self.enabled(current, t)), None)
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
            "unread": {name: list(parts) for name, parts in sorted(self.unread.items())},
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


def _transition_outline(t: Transition) -> tuple[Any, ...]:
    """A part of `_transition_key` that is quick to read: two equal keys have equal outlines."""
    return (t.kind, t.side, t.card, tuple(sorted([p for p, _ in t.inputs])), tuple(sorted([p for p, _ in t.outputs])),
            len(t.reads), len(t.guards), len(t.resets), len(t.transfers), t.generic is None, t.urgent, t.priority)


def merge_duplicates(net: PetriNet) -> None:
    """Moves built twice under two ids (two blockers of one kind striking alike, one target reached
    by two orders of variant tags) become one: the first id is kept and records the others in its
    provenance (`merged`); the moves waiting on the stack (`resolvers`) point to it. A limited move
    (`max_fires`, counted per id) is kept as it is."""
    kept: dict[tuple[Any, ...], Transition] = {}
    alias: dict[str, Transition] = {}
    outlines: dict[str, Any] = {}
    for tid, t in net.transitions.items():
        breathe()
        if t.max_fires is None:
            outlines[tid] = _transition_outline(t)
    alike = Counter(outlines.values())
    for tid, t in list(net.transitions.items()):
        if t.max_fires is not None or alike[outlines[tid]] == 1:
            continue  # (no other move has its outline: no other has its key)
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


BIG_GUARD = 1e6
"""A bound no count reaches, for a guard's right side that may go below zero."""


def carried_const(value: float) -> Lin:
    """A constant arc weight that may be negative (a malus added to a bonus place)."""
    return Lin(float(value), (), floor=-1e9)


def carried(place: str) -> Lin:
    """An arc weight that copies a bonus place's value, a malus included (no floor at 0)."""
    return Lin(0.0, ((1.0, place, False),), floor=-1e9)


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


def _guard_difference(guards: Sequence[Guard], base: Sequence[Guard]) -> list[Guard]:
    left = list(base)
    out = []
    for g in guards:
        if g in left:
            left.remove(g)
        else:
            out.append(g)
    return out


def _move_key(t: Transition) -> tuple[Any, ...]:
    """What a move does, whatever choices named it: its arcs and guards, in any order."""
    return (tuple(sorted((p, str(w)) for p, w in t.inputs)), tuple(sorted((p, str(w)) for p, w in t.outputs)),
            tuple(sorted((p, str(w)) for p, w in t.reads)), tuple(sorted(str(g) for g in t.guards)),
            tuple(t.transfers), tuple(t.resets), str(t.generic))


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


def _renamed_arcs(arcs: Iterable[tuple[str, Expr]], to: Mapping[str, str]) -> list[tuple[str, Expr]]:
    """The arcs with each place `to` names replaced by its new name (a move copied to another kind)."""
    return [(to.get(p, p), w) for p, w in arcs]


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


def net_summary(net: PetriNet) -> dict[str, Any]:
    kinds = Counter(t.kind for t in net.transitions.values())
    return {"places": len(net.places), "transitions": len(net.transitions), "byKind": dict(sorted(kinds.items())),
            "staticFamilies": dict(sorted(net.families.items())),
            "unclassified": dict(net.unclassified.most_common())}
