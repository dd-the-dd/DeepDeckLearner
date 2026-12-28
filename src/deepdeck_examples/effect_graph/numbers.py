"""A move whose controller chooses a number (an X, CR 107.3), whatever the number.

The builder writes such a move out for its first numbers, up to past every number the cards compare it
with (`written`): from there each arc weight grows by the same amount from one number to the next. So a
move for any larger number is the last one written plus that growth, made when asked for by its id
(`<move>:n14`), like another payment (`petri_net.Moves`): no net has a largest X. A family of moves
whose last three numbers do not grow evenly is not extended, and said so (`attach`).

Owns the families of a net (`Numbers`), the larger moves (`make`), and the one the relaxation reads in
place of them all (`optimistic`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .petri_net import Expr, Guard, Least, Lin, PetriNet, Transition, Unless, const

WRITTEN = 10
"""The numbers written out at least: a larger one is made when asked for."""
OPEN = "openNumber"
"""The provenance key of a move whose number has no maximum: the letter of its id tag."""
TAG = re.compile(r":([nx])(\d+)(?![^:~@^#])")


def _template(name: str, letter: str, n: int) -> str:
    return re.sub(rf":{letter}{n}(?![^:~@^#])", f":{letter}*", name)


def _constants(expr: Expr) -> tuple[Any, list[float]] | None:
    """The shape of a weight and its constants; None for a weight of another make."""
    if isinstance(expr, Lin):
        return ("lin", expr.terms, expr.floor), [expr.const]
    if isinstance(expr, Unless):
        inner = _constants(expr.inner)
        return None if inner is None else (("unless", expr.place, inner[0]), inner[1])
    if isinstance(expr, Least):
        a, b = _constants(expr.a), _constants(expr.b)
        return None if a is None or b is None else (("least", a[0], b[0]), a[1] + b[1])
    return None


def _grown(last: Expr, before: Expr, k: float) -> Expr:
    """`last` grown `k` times by what it has more than `before` (the same shape)."""
    if isinstance(last, Lin) and isinstance(before, Lin):
        return last if last.const == before.const else Lin(last.const + k * (last.const - before.const), last.terms, last.floor)
    if isinstance(last, Unless) and isinstance(before, Unless):
        return Unless(last.place, _grown(last.inner, before.inner, k))
    if isinstance(last, Least) and isinstance(before, Least):
        return Least(_grown(last.a, before.a, k), _grown(last.b, before.b, k))
    return last


def _weights(t: Transition) -> list[tuple[str, str, Expr]]:
    return [*(("in", p, w) for p, w in t.inputs), *(("read", p, w) for p, w in t.reads),
            *(("out", p, w) for p, w in t.outputs), *((f"guard{g.op}{g.family}", g.place, g.rhs) for g in t.guards),
            *([("generic", t.generic[0], t.generic[1])] if t.generic is not None else [])]


@dataclass(frozen=True)
class Family:
    """The last two moves written of one choice of a number, and that number."""

    template: str
    letter: str
    before: Transition
    last: Transition
    n: int

    def slopes(self) -> list[tuple[str, str, float]]:
        """(kind of arc, place, what one more adds) for each arc that grows by a plain amount."""
        out = []
        for (kind, place, a), (_, _, b) in zip(_weights(self.before), _weights(self.last), strict=True):
            low, high = _constants(a), _constants(b)
            if low is not None and high is not None and sum(high[1]) != sum(low[1]):
                out.append((kind, place, sum(high[1]) - sum(low[1])))
        return out


class Numbers:
    """The families of one net, by the id of their last move written."""

    def __init__(self, net: PetriNet) -> None:
        self.families: dict[str, Family] = {}
        self.templates: dict[str, Family] = {}
        self.uneven: list[Transition] = []
        """The last move of each family that does not grow evenly."""
        self._made: dict[str, Transition] = {}
        self._at: dict[str, list[tuple[Family, Transition]]] = {}
        groups: dict[tuple[str, str], dict[int, Transition]] = defaultdict(dict)
        for t in net.transitions.values():
            letter = t.provenance.get(OPEN)
            if letter:
                n = int(t.provenance["chosen" if letter == "n" else "x"])
                groups[_template(t.id, str(letter), n), str(letter)][n] = t
        for (template, letter), moves in groups.items():
            n = max(moves)
            family = self._even(template, letter, [moves.get(n - k) for k in (2, 1, 0)], n)
            if family is None:
                self.uneven.append(moves[n])
            else:
                self.families[moves[n].id] = self.templates[template] = family
        self.places: dict[str, list[Family]] = defaultdict(list)
        """The families whose moves need a token of a place named after their number (one waiting on the stack)."""
        for family in self.families.values():
            for place, _ in family.last.inputs:
                named = _template(place, family.letter, family.n)
                if named != place:
                    self.places[named].append(family)

    @staticmethod
    def _even(template: str, letter: str, moves: Sequence[Transition | None], n: int) -> Family | None:
        one, two, three = moves
        if one is None or two is None or three is None:
            return None
        rows = []
        for k, t in enumerate((one, two, three)):
            row, values = [], []
            for kind, place, w in _weights(t):
                read = _constants(w)
                if read is None:
                    return None
                row.append((kind, _template(place, letter, n - 2 + k), read[0]))
                values += read[1]
            rows.append((row, t.resets, t.transfers, t.kind, t.batch, t.max_fires, t.urgent, t.priority))
            if k == 0:
                first = values
            elif k == 1:
                second = values
        if rows[0] != rows[1] or rows[1] != rows[2]:
            return None
        if any(abs(a + c - 2 * b) > 1e-9 for a, b, c in zip(first, second, values, strict=True)):
            return None
        return Family(template, letter, two, three, n)

    def make(self, tid: str) -> Transition | None:
        """The move of this id, when it is a written one with a larger number."""
        done = self._made.get(tid)
        if done is not None:
            return done
        for tag in TAG.finditer(tid):
            n = int(tag[2])
            family = self.templates.get(_template(tid, tag[1], n))
            if family is not None and n > family.n:
                made = self._made[tid] = self.move(family, n)
                return made
        return None

    @staticmethod
    def move(family: Family, n: int) -> Transition:
        before, last, letter = family.before, family.last, family.letter
        k = n - family.n

        def name(text: str) -> str:
            return re.sub(rf":{letter}{family.n}(?![^:~@^#])", f":{letter}{n}", text)

        def arcs(a: Sequence[tuple[str, Expr]], b: Sequence[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
            return [(name(p), _grown(w, v, k)) for (_, v), (p, w) in zip(a, b, strict=True)]

        provenance = {key: name(v) if isinstance(v, str) else v for key, v in last.provenance.items() if key != "merged"}
        provenance |= {key: n for key in ("chosen", "x") if key in provenance}
        generic = last.generic
        if generic is not None and before.generic is not None:
            generic = (generic[0], _grown(generic[1], before.generic[1], k))
        return replace(
            last, id=name(last.id), label=last.label.replace(f"(chooses {family.n})", f"(chooses {n})").replace(
                f"(X={family.n})", f"(X={n})"),
            inputs=arcs(before.inputs, last.inputs), reads=arcs(before.reads, last.reads),
            outputs=arcs(before.outputs, last.outputs), generic=generic,
            guards=[Guard(name(g.place), g.op, _grown(g.rhs, b.rhs, k), g.family)
                    for b, g in zip(before.guards, last.guards, strict=True)],
            resets=list(last.resets), transfers=list(last.transfers), provenance=provenance)

    def larger(self, t: Transition, payable: Callable[[Transition], bool]) -> Iterator[Transition]:
        """After the last move written of a choice, the moves of its larger numbers, while the next one is payable."""
        family = self.families.get(t.id)
        if family is None or not any(kind in ("in", "generic") and more > 0 for kind, _, more in family.slopes()):
            return
        n = family.n
        while True:
            n += 1
            made = self.make(re.sub(rf":{family.letter}{family.n}(?![^:~@^#])", f":{family.letter}{n}", t.id))
            if made is None or not payable(made):
                return
            yield made

    def at(self, place: str) -> list[tuple[Family, Transition]]:
        """The moves that take a token of `place`, named after a number larger than the written ones."""
        found = self._at.get(place)
        if found is None:
            found = []
            for tag in TAG.finditer(place):
                n = int(tag[2])
                for family in self.places.get(_template(place, tag[1], n), ()):
                    if family.letter == tag[1] and n > family.n:
                        t = self.move(family, n)
                        found.append((family, self._made.setdefault(t.id, t)))
            self._at[place] = found
        return found


def attach(net: PetriNet) -> None:
    """Read the families of `net`; one that does not grow evenly stops at its last number written: for the
    opponent, a reply the net lacks, so a proof through that move is flagged (`approx` places)."""
    found = net.transitions.numbers = Numbers(net)
    for t in found.uneven:
        net.unclassified["chooseNumber:uneven"] += 1
        if t.side != "me" and not t.provenance.get("approximate"):
            t.outputs.append((net.place("approxXCap", "rule", None, conserved=False), const(1)))
            t.provenance = {**t.provenance, "approximate": "its number stops at the last one written"}


def optimistic(net: PetriNet, t: Transition) -> Transition | None:
    """The last move written of a choice, with what it gives read for the largest number its controller could
    pay: never less than any larger number gives, for the relaxation (which has no larger move to fire).
    None when `t` is no such move, or gives no more for more."""
    numbers = net.transitions.numbers
    family = numbers.families.get(t.id) if numbers is not None else None
    if family is None:
        return None
    paid: tuple[str, float, float] | None = None  # the place that pays, for the last number, and for one more
    for (kind, place, a), (_, _, b) in zip(_weights(family.before), _weights(family.last), strict=True):
        low, high = a.constant(), b.constant()
        if kind in ("in", "generic") and low is not None and high is not None and high > low:
            pool = f"mana:{place}" if kind == "generic" else place
            if paid is None or kind == "generic":
                paid = (pool, high, high - low)
    if paid is None:
        return None
    pool, cost, step = paid
    outputs, changed = [], False
    for (_, a), (p, b) in zip(family.before.outputs, family.last.outputs, strict=True):
        low, high = a.constant(), b.constant()
        if low is not None and high is not None and high > low:
            more = (high - low) / step
            b, changed = Lin(high - more * cost, ((more, pool, False),)), True
        outputs.append((p, b))
    return replace(t, outputs=outputs) if changed else None


def optimistic_weights(net: PetriNet) -> Iterator[Expr]:
    """The weights `optimistic` reads that the net's own moves do not have (the compiled net keeps them)."""
    numbers = net.transitions.numbers
    for tid in () if numbers is None else numbers.families:
        t = net.transitions.get(tid)
        read = optimistic(net, t) if t is not None else None
        if read is not None:
            yield from (w for _, w in read.outputs)


def compared(rules: Any) -> bool:
    """Whether some filter or condition of these rules reads the chosen number."""
    from .petri_ir import _mentions_x

    if isinstance(rules, Mapping):
        return any(key in ("where", "condition", "filter", "left", "right") and _mentions_x(v) or compared(v)
                   for key, v in rules.items())
    return isinstance(rules, (list, tuple)) and any(map(compared, rules))
