"""Hypothesis verifier: is a linear goal on the marking reachable this turn, and if not, why.

A hypothesis is a set of linear constraints on the marking at the end of named steps of the turn
("Victory(me) >= 1", "the power of my trampler >= 10 at declare blockers", "life lost >= 20 by
combat damage only"). `Verifier.verify` answers *infeasible*, with a small set of facts that
conflict (an irreducible infeasible subset), or *feasible*, with the action counts per step and
how much slack each constraint has.

Method: the Petri state equation unfolded by step of the turn. `sigma[k][t]` counts how often t
fires in step k; the marking at the end of step k is `E_k = M_k + C * sigma_k`, and `E_k >= 0`.
The pass from step k to k+1 is the control net's own `pass` transition applied to `E_k`: its resets
(the mana pool, CR 106.4), transfers and outputs are linear, so "temporary" places need no list,
the net says which places a boundary empties. Only the order inside a step is dropped; every cost
is kept. Reads and guards hold somewhere in their step (an indicator per transition and step).
A weight that reads the marking (an attacker's power) is a product `sigma * E`, bounded by
McCormick envelopes from bounds that a first, looser solve finds (optimisation-based bound
tightening).

It is a relaxation of the net: every firing sequence of the net (with the search's opponent, who
only blocks) satisfies the constraints, so *infeasible* is sound, while *feasible* may be
optimistic. The few big-M constants assume no place holds more than `BIG` tokens in one turn.

Blocks: the opponent's best block is the max-weight assignment of its untapped blockers to the
attackers (the net's own block transitions: evasion restricts which pairs exist, menace needs a
pair, one block group per attacker), with prevented damage as weight (trample prevents only the
lethal share). For each choice of attackers (how many of each kind) that blockers could meet,
the assignment is fixed in the state equation; the hypothesis must survive every choice's best
block to be refuted. A block lost because its blocker or attacker left before blocks is dropped.

Only transitions backward-relevant to the hypothesis enter the problem; places no relevant
transition touches are constants of the step (read from the passes alone). Solver: HiGHS through
SciPy (`milp`, `linprog`).
"""

from __future__ import annotations

import itertools
import math
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix, csr_matrix, hstack, vstack

from .cast_steps import whole_net
from .petri import (
    COLORS,
    FIRST_STRIKE_PASS,
    STEPS,
    Expr,
    Least,
    Lin,
    PetriNet,
    Transition,
    Unless,
    defender_of,
    power_of,
    toughness_of,
)
from .relaxed import CHOICES

INF = math.inf
BIG = 1e4
"""Big-M of the indicators: no place holds more tokens than this in one turn."""
EPS = 1e-6
COMBAT_KINDS = frozenset({"hit", "strike"})
"""Transitions that deal combat damage: the "combat" family of a route."""

Group = tuple[str, ...]


# -- hypotheses ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Constraint:
    """`sum(coef * tokens(place)) op rhs` on the marking at the end of `step` (the last step of the
    horizon when None). `op` is ">=", "<=" or "=="."""

    terms: tuple[tuple[float, str], ...]
    op: str
    rhs: float
    step: str | None = None
    label: str = ""

    def text(self) -> str:
        if self.label:
            return self.label
        lhs = " + ".join(p if c == 1 else f"{c:g}*{p}" for c, p in self.terms)
        return f"{lhs} {self.op} {self.rhs:g}" + (f" at {self.step}" if self.step else "")


@dataclass(frozen=True)
class Hypothesis:
    """Constraints that must all hold; `forbid` lists transitions that never fire (a route, or a
    fact taken away to find a landmark)."""

    constraints: tuple[Constraint, ...]
    forbid: frozenset[str] = frozenset()
    label: str = ""

    def without(self, transitions: Iterable[str]) -> Hypothesis:
        return Hypothesis(self.constraints, self.forbid | frozenset(transitions), self.label)

    def text(self) -> str:
        return self.label or " and ".join(c.text() for c in self.constraints)


def at_least(place: str, value: float, step: str | None = None, label: str = "") -> Constraint:
    return Constraint(((1.0, place),), ">=", float(value), step, label)


def at_most(place: str, value: float, step: str | None = None, label: str = "") -> Constraint:
    return Constraint(((1.0, place),), "<=", float(value), step, label)


def expression_at_least(expr: Lin, value: float, step: str | None = None, label: str = "") -> Constraint:
    """`expr >= value` for an arc weight such as a creature's power. Exact while `value` is above
    the expression's floor (`max(floor, lin) >= v` is `lin >= v` then)."""
    if value <= expr.floor:
        raise ValueError("the floor of the expression already meets the value")
    return Constraint(tuple((c, p) for c, p, _ in expr.terms), ">=", float(value) - expr.const, step,
                      label or f"{_lin_text(expr)} >= {value:g}" + (f" at {step}" if step else ""))


def power_at_least(net: PetriNet, side: str, kind: str, value: float, step: str | None = None) -> Constraint:
    """The power of `side`'s creature kind is at least `value` at the end of `step`."""
    return expression_at_least(power_of(side, kind, net.kinds[(side, kind)]), value, step,
                               f"power of {kind} >= {value:g}" + (f" at {step}" if step else ""))


def victory(player: str = "me", step: str | None = None) -> Hypothesis:
    return Hypothesis((at_least(f"Victory:{player}", 1, step, f"Victory:{player}"),), label=f"Victory:{player}")


# -- results ------------------------------------------------------------------------------------


@dataclass
class Fact:
    """One member of a conflict: an initial count, a hypothesis constraint, a forbidden
    transition, a bound the verifier derived, or the opponent's block."""

    kind: str
    key: str
    value: Any = None
    text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "key": self.key, "value": self.value, "text": self.text}


@dataclass
class Tight:
    constraint: str
    rhs: float
    best: float
    """The best value of the constraint's left side over every plan (max for >=, min for <=)."""

    @property
    def tight(self) -> bool:
        return abs(self.best - self.rhs) <= 1e-6

    def to_dict(self) -> dict[str, Any]:
        return {"constraint": self.constraint, "rhs": self.rhs, "best": self.best, "tight": self.tight}


@dataclass
class Verdict:
    feasible: bool
    hypothesis: Hypothesis
    counts: dict[str, dict[str, float]] = field(default_factory=dict)
    """Feasible: per step, how often each transition fires in a plan with the fewest choices."""
    tight: list[Tight] = field(default_factory=list)
    reason: list[Fact] = field(default_factory=list)
    """Infeasible: facts that conflict (irreducible: drop any one and the rest is feasible). With
    blocks, the union over the refuted attacks."""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    """The opponent's best blocks met: per choice of attackers, the block and whether it refutes."""
    note: str = ""
    context: dict[str, float] = field(default_factory=dict)
    """Places the problem read as constants of each step (phase, starting life, ...), as now:
    a rule made from the reason holds where they are the same."""
    size: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0

    def rule(self) -> dict[str, Any]:
        """The reason as a rule: any position with these initial counts makes the hypothesis
        infeasible, under the same bounds, forbidden transitions and blocks."""
        return {"hypothesis": self.hypothesis.text(),
                "marking": {f.key: f.value for f in self.reason if f.kind == "initial"},
                "empty": sorted(p for f in self.reason if f.kind == "empty" for p in f.value),
                "constraints": [f.text for f in self.reason if f.kind == "hypothesis"],
                "forbid": sorted(f.key for f in self.reason if f.kind == "forbid"),
                "bounds": [f.text for f in self.reason if f.kind == "bound"],
                "context": dict(self.context),
                "blocks": [b for b in self.blocks if b.get("refutes")]}

    def to_dict(self) -> dict[str, Any]:
        return {"feasible": self.feasible, "hypothesis": self.hypothesis.text(), "counts": self.counts,
                "tight": [t.to_dict() for t in self.tight], "reason": [f.to_dict() for f in self.reason],
                "blocks": self.blocks, "note": self.note, "size": self.size, "ms": round(1000 * self.seconds, 2)}


@dataclass
class Route:
    """A family of ways to `Victory`: the loss transition that hands it over and, for a counter
    threshold (life lost), the family of its producers (combat, cast, activate, trigger)."""

    loss: str
    family: str
    hypothesis: Hypothesis


# -- the linear model ---------------------------------------------------------------------------


class Aff:
    """A linear expression over model variables plus a constant."""

    __slots__ = ("c", "k")

    def __init__(self, c: Mapping[int, float] | None = None, k: float = 0.0) -> None:
        self.c: dict[int, float] = dict(c or {})
        self.k = k

    @staticmethod
    def var(index: int, coef: float = 1.0) -> Aff:
        return Aff({index: coef})

    def add(self, other: Aff | float, scale: float = 1.0) -> Aff:
        if isinstance(other, Aff):
            for i, v in other.c.items():
                self.c[i] = self.c.get(i, 0.0) + scale * v
            self.k += scale * other.k
        else:
            self.k += scale * other
        return self

    def copy(self) -> Aff:
        return Aff(self.c, self.k)

    def value(self, x: np.ndarray) -> float:
        return self.k + sum(v * float(x[i]) for i, v in self.c.items())


def _sum(items: Iterable[Aff | float]) -> Aff:
    out = Aff()
    for item in items:
        out.add(item)
    return out


class _Model:
    def __init__(self) -> None:
        self.lb: list[float] = []
        self.ub: list[float] = []
        self.integer: list[int] = []
        self.rows: list[tuple[dict[int, float], float, float, Group | None]] = []
        self._compiled: tuple[csr_matrix, np.ndarray, np.ndarray, list[Group | None]] | None = None
        self._prefix: tuple[tuple[csr_matrix, np.ndarray, np.ndarray, list[Group | None]], int] | None = None

    def derive(self) -> _Model:
        """A copy whose bounds and added rows are its own; the rows so far (and their compiled
        matrix) are shared."""
        other = _Model()
        other.lb, other.ub, other.integer = list(self.lb), list(self.ub), list(self.integer)
        other.rows = list(self.rows)
        other._prefix = (self.compiled(), len(self.rows))
        return other

    def var(self, lb: float = 0.0, ub: float = INF, integer: bool = False) -> int:
        self.lb.append(lb)
        self.ub.append(ub)
        self.integer.append(1 if integer else 0)
        return len(self.lb) - 1

    def row(self, aff: Aff, lo: float = -INF, hi: float = INF, group: Group | None = None) -> None:
        coefs = {i: v for i, v in aff.c.items() if v != 0.0}
        if not coefs:
            return  # a constant row: true for every plan the passes allow (checked by the caller)
        self.rows.append((coefs, lo - aff.k, hi - aff.k, group))
        self._compiled = None

    @property
    def groups(self) -> list[Group]:
        return sorted({g for *_, g in self.rows if g is not None})

    def compiled(self) -> tuple[csr_matrix, np.ndarray, np.ndarray, list[Group | None]]:
        if self._compiled is None:
            start = 0
            if self._prefix is not None and self._prefix[1] <= len(self.rows):
                start = self._prefix[1]
            rows_, cols, data = [], [], []
            for r, (coefs, _, _, _) in enumerate(self.rows[start:]):
                for i, v in coefs.items():
                    rows_.append(r)
                    cols.append(i)
                    data.append(v)
            n = len(self.lb)
            extra = coo_matrix((data, (rows_, cols)), shape=(len(self.rows) - start, n)).tocsr()
            lo = np.array([r[1] for r in self.rows[start:]], dtype=float)
            hi = np.array([r[2] for r in self.rows[start:]], dtype=float)
            groups = [r[3] for r in self.rows[start:]]
            if start:
                assert self._prefix is not None
                matrix, plo, phi, pgroups = self._prefix[0]
                if matrix.shape[1] < n:
                    matrix = hstack([matrix, csr_matrix((matrix.shape[0], n - matrix.shape[1]))]).tocsr()
                extra = vstack([matrix, extra]).tocsr()
                lo, hi, groups = np.concatenate([plo, lo]), np.concatenate([phi, hi]), [*pgroups, *groups]
            self._compiled = (extra, lo, hi, groups)
        return self._compiled

    def solve(self, objective: Mapping[int, float] | None = None, *, active: set[Group] | None = None,
              integral: bool = True) -> tuple[str, np.ndarray | None, float]:
        """("optimal" | "infeasible" | "unbounded" | "unknown", x, objective value)."""
        matrix, lo, hi, groups = self.compiled()
        n = len(self.lb)
        c = np.zeros(n)
        for i, v in (objective or {}).items():
            c[i] += v
        mask = np.array([g is None or active is None or g in active for g in groups], dtype=bool)
        constraints = [LinearConstraint(matrix[mask], lo[mask], hi[mask])] if mask.any() else []
        integrality = np.array(self.integer) if integral else np.zeros(n)
        res = milp(c, integrality=integrality, bounds=Bounds(np.array(self.lb), np.array(self.ub)),
                   constraints=constraints)
        if res.status == 0:
            return "optimal", res.x, float(res.fun)
        if res.status == 2:
            return "infeasible", None, INF
        if res.status == 3:
            return "unbounded", None, -INF
        return "unknown", None, INF

    def feasible(self, active: set[Group]) -> bool:
        """Exact test on the soft groups `active` (hard rows always on): LP first, then MILP."""
        status, _, _ = self.solve(active=active, integral=False)
        if status == "infeasible":
            return False
        status, _, _ = self.solve(active=active, integral=True)
        return status != "infeasible"

    def elastic_support(self) -> set[Group] | None:
        """The soft groups of a Farkas certificate of the LP relaxation: an elastic LP (a slack
        per soft row, minimise their sum) and the soft rows with a non-zero dual or slack. None
        when the LP relaxation is feasible."""
        matrix, lo, hi, groups = self.compiled()
        n = len(self.lb)
        blocks = []
        rhs: list[float] = []
        owners: list[Group | None] = []
        for sign, bound in ((1.0, hi), (-1.0, lo)):
            finite = np.isfinite(bound)
            if finite.any():
                blocks.append(sign * matrix[finite])
                rhs.extend((sign * bound[finite]).tolist())
                owners.extend(g for g, f in zip(groups, finite, strict=True) if f)
        if not blocks:
            return None
        a_ub = vstack(blocks).tocsr()
        m = a_ub.shape[0]
        soft = [i for i, g in enumerate(owners) if g is not None]
        slack = coo_matrix(([-1.0] * len(soft), (soft, list(range(len(soft))))), shape=(m, len(soft)))
        a = hstack([a_ub, slack]).tocsr()
        c = np.concatenate([np.zeros(n), np.ones(len(soft))])
        bounds = [(lb if lb > -INF else None, ub if ub < INF else None) for lb, ub in zip(self.lb, self.ub, strict=True)]
        bounds += [(0, None)] * len(soft)
        res = linprog(c, A_ub=a, b_ub=np.array(rhs), bounds=bounds, method="highs")
        if res.status != 0 or res.fun <= 1e-7:
            return None
        marginals = res.ineqlin.marginals
        support: set[Group] = set()
        for j, i in enumerate(soft):
            if abs(marginals[i]) > 1e-9 or res.x[n + j] > 1e-9:
                group = owners[i]
                assert group is not None
                support.add(group)
        return support


def _quickxplain(test: Any, background: list[Group], candidates: list[Group]) -> list[Group]:
    """A minimal subset X of `candidates` with background + X infeasible (Junker's QuickXplain);
    `test(groups)` is True when the groups are feasible together."""

    def qx(base: list[Group], delta: bool, cands: list[Group]) -> list[Group]:
        if delta and not test(set(base)):
            return []
        if len(cands) == 1:
            return list(cands)
        half = len(cands) // 2
        c1, c2 = cands[:half], cands[half:]
        x2 = qx(base + c1, bool(c1), c2)
        x1 = qx(base + x2, bool(x2), c1)
        return x1 + x2

    if test(set(background) | set(candidates)) or not candidates:
        return []
    return qx(list(background), False, list(candidates))


# -- expressions --------------------------------------------------------------------------------


def _lin_text(expr: Lin) -> str:
    parts = [f"{expr.const:g}"] if expr.const else []
    parts += [p if c == 1 else f"{c:g}*{p}" for c, p, _ in expr.terms]
    return " + ".join(parts) or "0"


def _range(expr: Expr, lb: Mapping[str, float], ub: Mapping[str, float]) -> tuple[float, float]:
    """Global (low, high) of a weight when each place lies in [lb, ub]."""
    if isinstance(expr, Lin):
        lo = hi = expr.const
        for c, p, _ in expr.terms:
            a, b = lb.get(p, 0.0), ub.get(p, INF)
            lo += c * (a if c > 0 else b)
            hi += c * (b if c > 0 else a)
        lo = -INF if math.isnan(lo) else lo
        hi = INF if math.isnan(hi) else hi
        return max(expr.floor, lo), max(expr.floor, hi)
    if isinstance(expr, Unless):
        lo, hi = _range(expr.inner, lb, ub)
        return min(0.0, lo), max(0.0, hi)
    if isinstance(expr, Least):
        la, ha = _range(expr.a, lb, ub)
        lb_, hb = _range(expr.b, lb, ub)
        return min(la, lb_), min(ha, hb)
    return -INF, INF


Estimate = tuple[tuple[tuple[float, str], ...], float]


def _estimate(expr: Expr, upper: bool, lb: Mapping[str, float], ub: Mapping[str, float]) -> Estimate | None:
    """A linear estimate `const + sum(coef * place)` above (`upper`) or below the weight, valid
    whatever the marking within the bounds; None when none is finite."""
    if isinstance(expr, Lin):
        terms = tuple((c, p) for c, p, _ in expr.terms)
        if not upper:
            return terms, expr.const  # max(floor, lin) >= lin
        lin_lo = _range(Lin(expr.const, expr.terms, -INF), lb, ub)[0]
        if lin_lo == -INF:
            return None if expr.floor > -1e8 else (terms, expr.const)
        return terms, expr.const + max(0.0, expr.floor - lin_lo)
    if isinstance(expr, Unless):
        lo, hi = _range(expr.inner, lb, ub)
        if upper:
            inner = _estimate(expr.inner, True, lb, ub)
            if inner is None or lo == -INF:
                return None
            return inner[0], inner[1] + max(0.0, -lo)
        return ((), min(0.0, lo)) if lo > -INF else None
    if isinstance(expr, Least):
        if upper:
            for side in (expr.a, expr.b):
                if side.constant() is not None:
                    return (), float(side.constant() or 0.0)
            return _estimate(expr.a, True, lb, ub)
        lo = _range(expr, lb, ub)[0]
        return ((), lo) if lo > -INF else None
    return None


# -- the verifier -------------------------------------------------------------------------------


@dataclass
class _Built:
    model: _Model
    sigma: dict[tuple[int, str], int]
    ends: list[dict[str, Aff]]
    """E_k per step: the marking at the end of each step (variables' places; constants elsewhere)."""
    starts: list[dict[str, Aff]]
    hyp_rows: list[tuple[Constraint, Aff]]
    gains: dict[str, list[Aff]]
    """Every token a place receives over the horizon (cumulative, for the bounds)."""
    losses: dict[str, list[Aff]]
    objective: dict[int, float]
    empty: list[str]
    """The places of the problem that are empty now (the "empty" fact)."""
    transitions: list[Transition] = field(default_factory=list)
    config: tuple[dict[str, int], dict[str, int]] | None = None


class Verifier:
    """The verifier of one position (net and marking) for `player`, over the rest of the active
    player's turn up to `last_step`. Reuse it across hypotheses: bounds are cached."""

    def __init__(self, net: PetriNet, marking: Mapping[str, float], player: str | None = None, *,
                 last_step: str = "end", integral: bool = True, max_attack_choices: int = 64) -> None:
        self.net = net = whole_net(net)  # it reads each transition as a move
        self.m0 = {p: float(v) for p, v in marking.items()}
        self.player = player or net.players[0]
        self.opponent = defender_of(net, self.player)
        self.integral = integral
        self.max_attack_choices = max_attack_choices
        active, step = self._phase()
        self.active = active
        first, last = STEPS.index(step), STEPS.index(last_step)
        if last < first:
            raise ValueError(f"the marking is at {step}, after {last_step}")
        steps = STEPS[first:last + 1]
        # the first-strike damage step is in the horizon only when a pass reaches it (a net with
        # a first or double striker: its pass out of declare blockers into it, `add_control_net`;
        # the relaxed horizon keeps that step open whether or not one is in combat)
        into_first = net.transitions.get(f"pass:{active}:declareBlockers{FIRST_STRIKE_PASS}")
        if "declareBlockers" in steps[:-1] and into_first is None:
            steps = tuple(s for s in steps if s != "firstStrikeDamage")
        self.steps: tuple[str, ...] = steps
        self.passes: list[Transition] = []
        for k, s in enumerate(self.steps[:-1]):
            if into_first is not None and s == "declareBlockers" and self.steps[k + 1] == "firstStrikeDamage":
                self.passes.append(into_first)
            else:
                self.passes.append(net.transitions[f"pass:{active}:{s}"])
        self.sims = [dict(self.m0)]
        for t in self.passes:
            self.sims.append(_apply(t, self.sims[-1]))
        candidates = [t for t in net.transitions.values() if t.kind != "pass" and (
            t.kind not in CHOICES or t.side in (None, self.player))]
        blocks = [t for t in net.transitions.values() if t.kind == "block" and t.side == self.opponent
                  and not t.id.endswith("#help")] if active == self.player else []
        live = self._live([*candidates, *blocks])
        self.candidates = [t for t in candidates if t.id in live]
        self.blocks = [t for t in blocks if t.id in live]
        touched: set[str] = set()
        for t in [*self.candidates, *self.blocks]:
            touched |= {p for p, _ in [*t.inputs, *t.outputs]} | set(t.resets)
            touched |= {p for pair in t.transfers for p in pair}
            if t.generic is not None:
                touched |= {f"mana:{t.generic[0]}", *(f"mana:{t.generic[0]}:{c}" for c in COLORS)}
        # a place only the passes write is still a variable if a pass writes it from a variable
        changed = True
        while changed:
            changed = False
            for t in self.passes:
                for p, w in t.outputs:
                    if p not in touched and any(q in touched for q in w.places()):
                        touched.add(p)
                        changed = True
                for src, dst in t.transfers:
                    if dst not in touched and src in touched:
                        touched.add(dst)
                        changed = True
        self.touched = touched
        self.untyped = _untyped_pools(self.candidates, self.m0)
        """The mana pools that may hold mana of an unknown type (`UNKNOWN_MANA`)."""
        self.producers: dict[str, list[Transition]] = defaultdict(list)
        self.consumers: dict[str, list[Transition]] = defaultdict(list)
        for t in self.candidates:
            for p, _ in t.outputs:
                self.producers[p].append(t)
            for src, dst in t.transfers:
                self.producers[dst].append(t)
                self.consumers[src].append(t)
            for p, _ in t.inputs:
                self.consumers[p].append(t)
            for p in t.resets:
                self.consumers[p].append(t)
            if t.generic is not None:
                for p in (f"mana:{t.generic[0]}", *(f"mana:{t.generic[0]}:{c}" for c in COLORS)):
                    self.consumers[p].append(t)
        self.allowed = {t.id: self._steps_allowed(t) for t in [*self.candidates, *self.blocks]}
        self.signed = {p for p, v in self.m0.items() if v < 0}
        for t in self.candidates:
            for p, w in t.outputs:
                if _range(w, {}, {})[0] < 0:
                    self.signed.add(p)
        self._bounds: dict[frozenset[str], dict[str, dict[str, float]]] = {}

    # -- setup

    def _phase(self) -> tuple[str, str]:
        for player in self.net.players:
            for step in STEPS:
                if self.m0.get(f"phase:{player}:{step}", 0.0) >= 1:
                    return player, step
        raise ValueError("the marking has no phase token")

    def _live(self, transitions: list[Transition]) -> set[str]:
        """Transitions that may fire this turn: forward reachability of the places that may hold
        a token (now, after a pass, or produced by a live transition)."""
        positive = {p for sim in self.sims for p, v in sim.items() if v > 0}
        live: set[str] = set()
        changed = True
        while changed:
            changed = False
            for t in transitions:
                if t.id in live:
                    continue
                needs = [p for p, w in [*t.inputs, *t.reads] if (w.constant() or 0.0) > 0]
                needs += [g.place for g in t.guards if g.op == ">=" and (g.rhs.constant() or 0.0) > 0]
                if t.generic is not None and (t.generic[1].constant() or 0.0) > 0:
                    needs.append(f"mana:{t.generic[0]}")
                if all(p in positive for p in needs):
                    live.add(t.id)
                    changed = True
                    positive |= {p for p, w in t.outputs if w.constant() != 0.0}
                    positive |= {dst for _, dst in t.transfers}
            for t in self.passes:  # what a pass writes from a place that may hold tokens
                for p, w in t.outputs:
                    if p not in positive and w.constant() is None and w.places() & positive:
                        positive.add(p)
                        changed = True
                for src, dst in t.transfers:
                    if src in positive and dst not in positive:
                        positive.add(dst)
                        changed = True
        return live

    def static(self, place: str) -> bool:
        return place not in self.touched

    def _steps_allowed(self, t: Transition) -> list[int]:
        if t.max_fires is not None and t.max_fires - self.m0.get(f"fired:{t.id}", 0.0) <= 0:
            return []
        out = []
        for k, sim in enumerate(self.sims):
            ok = True
            for p, w in t.reads:
                if self.static(p) and all(self.static(q) for q in w.places()) and sim.get(p, 0.0) < w.value(sim):
                    ok = False
            for g in t.guards:
                if self.static(g.place) and all(self.static(q) for q in g.rhs.places()) and not g.holds(sim):
                    ok = False
            if ok:
                out.append(k)
        return out

    def _remaining(self, t: Transition) -> float:
        return INF if t.max_fires is None else t.max_fires - self.m0.get(f"fired:{t.id}", 0.0)

    # -- relevance

    def relevant(self, hypothesis: Hypothesis) -> tuple[list[Transition], set[str], set[str]]:
        """Transitions backward-relevant to the hypothesis, the places they need, and the places
        wanted only down. A place wanted up keeps all its producers (its value in the problem is
        at least the real one), a place wanted down all its consumers (at most the real one). The
        places of a kept transition's weights are wanted both ways (exact); the passes, whose
        weights are linear, carry wants in the weight's direction (attacks left = creatures: more
        creatures, more attacks). A place wanted only down gets no lower bound: its producers may
        be gone."""
        up: set[str] = set()
        down: set[str] = set()
        frontier: list[tuple[str, bool]] = []
        chosen: dict[str, Transition] = {}

        def want(place: str, more: bool) -> None:
            target = up if more else down
            if place not in target:
                target.add(place)
                frontier.append((place, more))

        def larger(expr: Expr, more: bool) -> None:
            """Want `expr` larger (`more`) or smaller in the real run's order."""
            pos, neg = _signed_places(expr)
            for q in pos:
                want(q, more)
            for q in neg:
                want(q, not more)

        def both(expr: Expr) -> None:
            for q in expr.places() | {q for side in _signed_places(expr) for q in side}:
                want(q, True)
                want(q, False)

        def arcs(t: Transition) -> None:
            # a weight that reads the marking is a product in the problem: its places are
            # wanted both ways (their values are the real ones)
            for p, w in [*t.inputs, *t.reads]:
                want(p, True)
                both(w)
            for _, w in t.outputs:
                both(w)
            for g in t.guards:
                want(g.place, g.op == ">=")
                both(g.rhs)
            if t.generic is not None:
                side, amount = t.generic
                want(f"mana:{side}", True)
                for c in COLORS:
                    want(f"mana:{side}:{c}", True)
                both(amount)
            for src, dst in t.transfers:
                if dst in up:
                    want(src, True)
                if dst in down:
                    want(src, False)

        for c in hypothesis.constraints:
            for coef, place in c.terms:
                if c.op in (">=", "=="):
                    want(place, coef > 0)
                if c.op in ("<=", "=="):
                    want(place, coef < 0)
        while True:
            while frontier:
                place, more = frontier.pop()
                for t in self.passes:
                    for p, w in t.outputs:
                        if p == place:
                            larger(w, more)
                    for src, dst in t.transfers:
                        if dst == place:
                            want(src, more)
                for t in (self.producers if more else self.consumers).get(place, []):
                    if t.id not in chosen and self.allowed.get(t.id):
                        chosen[t.id] = t
                        arcs(t)
            for t in list(chosen.values()):
                arcs(t)  # wants found later change which way an output's weight must go
            attacks = {_attacker_of(t) for t in chosen.values() if t.kind == "attack" and t.side == self.player}
            for g in self.blocks:
                if _attacker(g)[0] in attacks and g.id not in chosen and self.allowed.get(g.id):
                    chosen[g.id] = g
                    arcs(g)
            if not frontier:
                break
        return list(chosen.values()), up | down, down - up

    # -- the model

    def _build(self, transitions: list[Transition], places: set[str], loose: set[str],
               bounds: Mapping[str, Mapping[str, float]],
               hypothesis: Hypothesis | None = None,
               blocks: str = "slots") -> _Built:
        model = _Model()
        K = len(self.steps)
        lb = {p: (-INF if p in self.signed or p in loose else 0.0) for p in places}
        ub: dict[str, float] = {}
        for p in places:
            if self.static(p):  # a constant of each step: its range over the turn
                values = [sim.get(p, 0.0) for sim in self.sims]
                lb[p], ub[p] = min(values), max(values)
        lb.update(bounds.get("lb", {}))
        ub.update(bounds.get("ub", {}))
        fires = bounds.get("fires", {})
        var_places = sorted(p for p in places if not self.static(p))
        integral = self.integral
        mine = [t for t in transitions if t.kind != "block" or t.side != self.opponent]
        # the opponent's blocks: no block until `_configure` sets one ("slots"), or any ("free":
        # bounds valid for every block met later)
        blocks_y = {t.id: (INF if blocks == "free" else 0.0) for t in transitions
                    if t.kind == "block" and t.side == self.opponent}
        k_blocks = self.steps.index("declareBlockers") if "declareBlockers" in self.steps else -1
        starts: list[dict[str, Aff]] = []
        for _ in range(K):
            starts.append({p: Aff.var(model.var(min(lb[p], 0.0))) for p in var_places})
        for p in var_places:
            # the empty places are one fact: "nothing else is there", as now
            group = ("initial", p) if self.m0.get(p, 0.0) else ("empty",)
            model.row(starts[0][p], self.m0.get(p, 0.0), self.m0.get(p, 0.0), group)
        sigma: dict[tuple[int, str], int] = {}
        ends: list[dict[str, Aff]] = []
        all_gains: dict[str, list[Aff]] = defaultdict(list)
        all_losses: dict[str, list[Aff]] = defaultdict(list)
        objective: dict[int, float] = {}
        for k in range(K):
            sim = self.sims[k]
            gains: dict[str, list[Aff]] = defaultdict(list)
            losses: dict[str, list[Aff]] = defaultdict(list)
            deferred: list[Any] = []
            for t in [*mine, *(self.net.transitions[g] for g in blocks_y)]:
                if k not in self.allowed.get(t.id, []):
                    continue
                if t.kind == "block" and t.side == self.opponent:
                    if k != k_blocks:
                        continue
                    s = model.var(0.0, blocks_y[t.id], integral)
                else:
                    s = model.var(0.0, self._remaining(t), integral)
                sigma[(k, t.id)] = s
                if t.kind in CHOICES and t.side == self.player:
                    objective[s] = 1.0
                sv = Aff.var(s)

                def arc(place: str, w: Expr, sign: float, t: Transition = t, s: int = s, k: int = k,
                        gains: dict[str, list[Aff]] = gains, losses: dict[str, list[Aff]] = losses,
                        deferred: list[Any] = deferred) -> Aff | None:
                    """Add the arc's flow (sign +1 output, -1 input); returns the magnitude."""
                    if place not in places or self.static(place):
                        return None
                    value = self._weight_in_step(w, k)
                    if value is not None:
                        amount = Aff.var(s, value)
                        (gains if value * sign > 0 else losses)[place].append(Aff.var(s, abs(value)))
                        return amount
                    lo, _ = _range(w, lb, ub)
                    zp = model.var(0.0)
                    zn = model.var(0.0) if lo < 0 else None
                    z = Aff.var(zp)
                    if zn is not None:
                        z.add(Aff.var(zn), -1.0)
                    (gains if sign > 0 else losses)[place].append(Aff.var(zp))
                    if zn is not None:
                        (losses if sign > 0 else gains)[place].append(Aff.var(zn))
                    deferred.append(("mccormick", t, s, w, z, place))
                    return z

                for p, w in t.inputs:
                    arc(p, w, -1.0)
                for p, w in t.outputs:
                    arc(p, w, 1.0)
                if t.generic is not None:
                    side, amount_expr = t.generic
                    pool = f"mana:{side}"
                    paid = arc(pool, amount_expr, -1.0)
                    colours = [f"mana:{side}:{c}" for c in COLORS if f"mana:{side}:{c}" in var_places]
                    if paid is not None and colours:
                        split = Aff()
                        for colour in colours:
                            g = model.var(0.0)
                            losses[colour].append(Aff.var(g))
                            split.add(Aff.var(g))
                        # mana of an unknown type is in the pool's total only: it may pay the rest
                        model.row(split.add(paid, -1.0), -INF if pool in self.untyped else 0.0, 0.0)
                for src, dst in t.transfers:
                    moved = model.var(0.0)
                    model.row(Aff.var(moved).add(sv, -BIG), hi=0.0)
                    if src in var_places:
                        losses[src].append(Aff.var(moved))
                    if dst in var_places:
                        gains[dst].append(Aff.var(moved))
                for p in t.resets:
                    if p in var_places:
                        cut = model.var(0.0)
                        model.row(Aff.var(cut).add(sv, -BIG), hi=0.0)
                        losses[p].append(Aff.var(cut))
                checks = [(p, w, ">=") for p, w in t.reads if not _all_static(self, p, w)]
                checks += [(g.place, g.rhs, g.op) for g in t.guards if not _all_static(self, g.place, g.rhs)]
                if checks:
                    deferred.append(("indicator", t, s, checks))
            hi = {p: starts[k][p].copy().add(_sum(gains[p])) for p in var_places}
            lo = {p: starts[k][p].copy().add(_sum(losses[p]), -1.0) for p in var_places}
            end = {p: starts[k][p].copy().add(_sum(gains[p])).add(_sum(losses[p]), -1.0) for p in var_places}
            for p in var_places:
                if lb[p] > -INF:
                    model.row(end[p], lo=lb[p])
                all_gains[p].extend(gains[p])
                all_losses[p].extend(losses[p])
            ends.append(end)

            def evaluate(est: Estimate | None, upper: bool, k: int = k, hi: dict[str, Aff] = hi,
                         lo: dict[str, Aff] = lo) -> Aff | None:
                """An estimate evaluated in step k: each place at its highest or lowest value of
                the step, whichever moves the estimate the asked way."""
                if est is None:
                    return None
                out = Aff(k=est[1])
                for c, p in est[0]:
                    if self.static(p):
                        out.add(self.sims[k].get(p, 0.0), c)
                    elif p in hi:
                        out.add((hi if (c > 0) == upper else lo)[p], c)
                    else:
                        bound = (ub.get(p, INF) if (c > 0) == upper else lb.get(p, 0.0))
                        if not math.isfinite(bound):
                            return None
                        out.add(bound, c)
                return out

            for item in deferred:
                if item[0] == "mccormick":
                    _, t, s, w, z, place = item
                    self._mccormick(model, t, s, w, z, place, lb, ub, fires, evaluate)
                else:
                    _, t, s, checks = item
                    self._indicator(model, t, s, checks, lb, ub, fires, evaluate, hi, lo, sim)
            if k + 1 < K:
                self._pass(model, self.passes[k], k, end, starts[k + 1], var_places, places, lb, ub, all_gains)
        for t in mine:
            if math.isfinite(self._remaining(t)):  # fires at most so often over the whole turn
                fired = _sum(Aff.var(v) for (k, tid), v in sigma.items() if tid == t.id)
                if len(fired.c) > 1:
                    model.row(fired, hi=self._remaining(t))
                if self._remaining(t) <= 1 and fired.c:
                    self._once_cut(model, t, fired, ends[-1], lb)
        hyp_rows: list[tuple[Constraint, Aff]] = []
        if hypothesis is not None:
            for i, c in enumerate(hypothesis.constraints):
                k = K - 1 if c.step is None else self.steps.index(c.step)
                lhs = Aff()
                for coef, p in c.terms:
                    lhs.add(ends[k][p] if p in ends[k] else self.sims[k].get(p, 0.0), coef)
                hyp_rows.append((c, lhs))
                group = ("hypothesis", str(i))
                if not lhs.c:
                    holds = _compare(lhs.k, c.op, c.rhs)
                    if not holds:  # a constant that fails: a row no plan meets
                        model.row(Aff.var(model.var(0.0, 0.0)).add(-1.0), 0.0, 0.0, group)
                    continue
                lo_, hi_ = {">=": (c.rhs, INF), "<=": (-INF, c.rhs), "==": (c.rhs, c.rhs)}[c.op]
                model.row(lhs, lo_, hi_, group)
            for tid in sorted(hypothesis.forbid):
                fired = _sum(Aff.var(v) for (k, t), v in sigma.items() if t == tid)
                if fired.c:
                    model.row(fired, hi=0.0, group=("forbid", tid))
        empty = [p for p in var_places if not self.m0.get(p, 0.0)]
        return _Built(model, sigma, ends, starts, hyp_rows, all_gains, all_losses, objective, empty,
                      transitions=transitions)

    def _weight_in_step(self, w: Expr, k: int) -> float | None:
        """The weight's value when it is the same all step long (a constant, or places only the
        passes change), else None."""
        value = w.constant()
        if value is not None:
            return value
        if all(self.static(p) for p in w.places()):
            return w.value(self.sims[k])
        return None

    def _mccormick(self, model: _Model, t: Transition, s: int, w: Expr, z: Aff, place: str,
                   lb: Mapping[str, float], ub: Mapping[str, float], fires: Mapping[str, float],
                   evaluate: Any) -> None:
        """z = sigma * w, w within [L, U] (global) and within the step's linear estimates, sigma
        within [0, S]: the McCormick envelope (a soft group: a bound the verifier derived)."""
        low, high = _range(w, lb, ub)
        cap = min(fires.get(t.id, INF), self._remaining(t))
        group: Group = ("bound", t.id, place, f"{low:g}", f"{high:g}", f"{cap:g}")
        sv = Aff.var(s)
        if high < INF:
            model.row(z.copy().add(sv, -high), hi=0.0, group=group)
        if low > -INF:
            model.row(z.copy().add(sv, -low), lo=0.0, group=group if low != 0 else None)
        if cap < INF and low > -INF:
            est = evaluate(_estimate(w, True, lb, ub), True)
            if est is not None:
                model.row(z.copy().add(est, -cap).add(sv, -low), hi=-cap * low, group=group)
        if cap < INF and high < INF:
            est = evaluate(_estimate(w, False, lb, ub), False)
            if est is not None:
                model.row(z.copy().add(est, -cap).add(sv, -high), lo=-cap * high, group=group)

    def _once_cut(self, model: _Model, t: Transition, fired: Aff, last: Mapping[str, Aff],
                  lb: Mapping[str, float]) -> None:
        """A transition that fires at most once, guarded by a threshold on a counter that only
        grows (life lost >= starting life + life gained): if it fires in any step, the counter
        meets the threshold's lowest value by the end of the turn. Valid whatever the step, and
        much tighter than the per-step indicators once sigma is fractional."""
        steps = [k for k in self.allowed.get(t.id, []) if k < len(self.sims)]
        checks = [(g.place, g.rhs) for g in t.guards if g.op == ">="] + list(t.reads)
        for place, w in checks:
            if place not in last or not self._grows_only(place) or not steps:
                continue
            if not all(self.static(q) for q in w.places()):
                continue
            need = min(w.value(self.sims[k]) for k in steps)
            gap = need - lb.get(place, 0.0)
            if gap <= 0 or not math.isfinite(gap):
                continue
            # last - need >= -gap (1 - fired)
            model.row(last[place].copy().add(fired, -gap), lo=need - gap)

    def _grows_only(self, place: str) -> bool:
        if self.consumers.get(place) or place in self.signed:
            return False
        return not any(place in t.resets or any(p == place for p, _ in t.inputs)
                       or any(src == place for src, _ in t.transfers) for t in self.passes)

    def _indicator(self, model: _Model, t: Transition, s: int, checks: list[tuple[str, Expr, str]],
                   lb: Mapping[str, float], ub: Mapping[str, float], fires: Mapping[str, float],
                   evaluate: Any, hi: Mapping[str, Aff], lo: Mapping[str, Aff], sim: Mapping[str, float]) -> None:
        """Reads and guards hold at some moment of the step when t fires: with delta = 1 when t
        fires, the place's highest (>=) or lowest (<=) value of the step meets the weight's
        optimistic estimate."""
        cap = min(fires.get(t.id, INF), self._remaining(t))
        if cap <= 1:
            delta = Aff.var(s)
        else:
            d = model.var(0.0, 1.0, True)
            model.row(Aff.var(s).add(Aff.var(d), -min(cap, BIG)), hi=0.0)
            delta = Aff.var(d)
        for place, w, op in checks:
            k_hi = hi.get(place)
            k_lo = lo.get(place)
            if op == ">=":
                have = k_hi if k_hi is not None else Aff(k=sim.get(place, 0.0))
                est = _estimate(w, False, lb, ub)
                need = evaluate(est, False)
                if est is None or need is None:
                    continue
                # have - need >= -M (1 - delta), M the largest shortfall when t does not fire
                gap = _est_range(est, lb, ub)[1] - lb.get(place, 0.0)
                if gap <= 0:
                    continue
                big = min(gap, BIG)
                model.row(have.copy().add(need, -1.0).add(delta, -big), lo=-big)
            else:
                have = k_lo if k_lo is not None else Aff(k=sim.get(place, 0.0))
                est = _estimate(w, True, lb, ub)
                limit = evaluate(est, True)
                if est is None or limit is None:
                    continue
                gap = ub.get(place, INF) - _est_range(est, lb, ub)[0]
                if gap <= 0:
                    continue
                big = min(gap, BIG)
                model.row(have.copy().add(limit, -1.0).add(delta, big), hi=big)

    def _pass(self, model: _Model, t: Transition, k: int, before: Mapping[str, Aff], nxt: Mapping[str, Aff],
              var_places: list[str], places: set[str], lb: Mapping[str, float], ub: Mapping[str, float],
              all_gains: dict[str, list[Aff]]) -> None:
        """The control net's pass from step k: inputs, transfers, resets, then outputs read on the
        marking before it, exactly as `PetriNet.fire`."""
        sim = self.sims[k]

        def at(place: str) -> Aff:
            return before[place].copy() if place in before else Aff(k=sim.get(place, 0.0))

        def weight(w: Expr) -> Aff:
            value = w.constant()
            if value is not None:
                return Aff(k=value)
            if isinstance(w, Lin) and all(p in before or self.static(p) for _, p, _ in w.terms):
                lin = Aff(k=w.const)
                for c, p, _ in w.terms:
                    lin.add(at(p), c)
                lin_lo = _range(Lin(w.const, w.terms, -INF), lb, ub)[0]
                if lin_lo >= w.floor:
                    return lin
            # not linear: a fresh value between the weight's estimates on this marking
            v = model.var(-INF)
            for upper in (True, False):
                est = _estimate(w, upper, lb, ub)
                if est is None:
                    continue
                e = Aff(k=est[1])
                for c, p in est[0]:
                    e.add(at(p), c)
                if upper:
                    model.row(Aff.var(v).add(e, -1.0), hi=0.0)
                else:
                    model.row(Aff.var(v).add(e, -1.0), lo=0.0)
            low = _range(w, lb, ub)[0]
            if low > -INF:
                model.row(Aff.var(v), lo=low)
            return Aff.var(v)

        cur = {p: at(p) for p in var_places}
        for p, w in t.inputs:
            if p in cur:
                cur[p].add(weight(w), -1.0)
        for src, dst in t.transfers:
            moved = cur[src] if src in cur else at(src)
            if dst in cur:
                cur[dst].add(moved)
                all_gains[dst].append(moved.copy())
            if src in cur:
                cur[src] = Aff()
        for p in t.resets:
            if p in cur:
                cur[p] = Aff()
        for p, w in t.outputs:
            if p in cur:
                gained = weight(w)
                cur[p].add(gained)
                all_gains[p].append(gained.copy())
        for p in var_places:
            model.row(nxt[p].copy().add(cur[p], -1.0), 0.0, 0.0)

    def _configure(self, base: _Built, attack: dict[str, int], block: dict[str, int]) -> _Built:
        """The base problem with `attack[kind]` attackers of each enumerated kind and the
        opponent's block `block`, less the blocks whose blocker or attacker left before blocks
        (each leaver costs at most one block). Only bounds and one row change: the matrix is
        shared."""
        model = base.model.derive()
        sigma, starts = base.sigma, base.starts
        k_blocks = self.steps.index("declareBlockers")
        if "declareAttackers" in self.steps:
            k_attack = self.steps.index("declareAttackers")
            for kind, count in attack.items():
                v = sigma.get((k_attack, f"attack:{self.player}:{kind}"))
                if v is not None:
                    model.lb[v] = model.ub[v] = float(count)
                elif count:
                    model.lb.append(1.0)  # an attack the problem cannot make: no plan
                    model.ub.append(0.0)
                    model.integer.append(0)
        dropped = Aff()
        for g, y in block.items():
            v = sigma.get((k_blocks, g))
            if v is not None:
                model.ub[v] = float(y)
                dropped.add(float(y)).add(Aff.var(v), -1.0)
        built = replace(base, model=model, config=(attack, block))
        if block:
            model.row(dropped.add(self._leavers(base, attack, block, starts[k_blocks]), -1.0), hi=0.0,
                      group=("block",))
        return built

    def _leavers(self, base: _Built, attack: Mapping[str, int], block: Mapping[str, int],
                 start: Mapping[str, Aff]) -> Aff:
        """Blockers and attackers of the block gone when blocks are declared."""
        transitions = base.transitions
        k_blocks = self.steps.index("declareBlockers")
        leavers = Aff()
        growing = {dst for t in transitions if t.kind != "block" for p, _ in t.outputs for dst in [p]}
        growing |= {p for t in self.passes[:k_blocks] for p, _ in t.outputs}
        # a transfer grows its destination only when its source can hold something: a defender's
        # `new:` place that nothing fills moves nothing to its battlefield place as blocks begin
        transfers = [pair for t in [*transitions, *self.passes[:k_blocks]] for pair in t.transfers]
        while True:
            more = {dst for src, dst in transfers
                    if dst not in growing and (src in growing or self.m0.get(src, 0) > 0)}
            if not more:
                break
            growing |= more
        blockers: dict[str, float] = defaultdict(float)
        attackers: set[str] = set()
        for g in block:
            kind, used = _attacker(self.net.transitions[g])
            attackers.add(kind)
            for b, c in used.items():
                blockers[b] = max(blockers[b], c)
        for b in blockers:
            place = f"bf:{self.opponent}:{b}"
            if place in growing or place not in start:
                leavers.add(self.m0.get(place, 0.0))
            else:
                leavers.add(self.m0.get(place, 0.0)).add(start[place], -1.0)
        for a in attackers:
            place = f"atk:{self.player}:{a}"
            declared = float(attack[a]) if a in attack else self.m0.get(place, 0.0)
            if place in start:
                leavers.add(declared).add(start[place], -1.0)
        return leavers

    # -- bounds

    def bounds(self, transitions: list[Transition], places: set[str], loose: set[str]) -> dict[str, dict[str, float]]:
        """Upper bounds of the places in weights that read the marking and of how often the
        transitions with such weights (and the attacks) fire this turn: one LP each on the model
        with loose products (optimisation-based bound tightening). Cached per relevant set."""
        key = frozenset(t.id for t in transitions)
        if key in self._bounds:
            return self._bounds[key]
        relaxed = self._build(transitions, places, loose, {}, blocks="free")
        targets: set[str] = set()
        fired: set[str] = set()
        for t in transitions:
            weights = [w for _, w in [*t.inputs, *t.outputs]]
            if t.generic is not None:
                weights.append(t.generic[1])
            for k in self.allowed.get(t.id, []):
                for w in weights:
                    if self._weight_in_step(w, k) is None:
                        fired.add(t.id)
                        targets |= {p for p in w.places() if not self.static(p)}
            if t.kind == "attack":
                fired.add(t.id)
            for _, w in t.reads:
                targets |= {q for q in w.places() if not self.static(q)}
            for g in t.guards:
                targets |= {q for q in {g.place, *g.rhs.places()} if not self.static(q)}
                fired.add(t.id)
        result: dict[str, dict[str, float]] = {"ub": {}, "lb": {}, "fires": {}}
        written = {p for t in self.passes for p in [*t.resets, *(q for q, _ in [*t.inputs, *t.outputs]),
                                                    *(q for pair in t.transfers for q in pair)]}
        for p in sorted(targets):
            if p not in relaxed.starts[0] or (p in self.signed and p in written):
                continue  # a pass may move a negative amount: no bound
            total = _sum(relaxed.gains.get(p, [])).add(self.m0.get(p, 0.0))
            result["ub"][p] = _maximum(relaxed.model, total)
            if p in self.signed:
                spent = _sum(relaxed.losses.get(p, []))
                result["lb"][p] = self.m0.get(p, 0.0) - _maximum(relaxed.model, spent)
        for tid in sorted(fired):
            total = _sum(Aff.var(v) for (k, t), v in relaxed.sigma.items() if t == tid)
            if total.c:
                result["fires"][tid] = math.floor(_maximum(relaxed.model, total) + 1e-6)
        self._bounds[key] = result
        return result

    # -- verification

    def verify(self, hypothesis: Hypothesis) -> Verdict:
        started = time.perf_counter()
        transitions, places, loose = self.relevant(hypothesis)
        bounds = self.bounds(transitions, places, loose)
        base = self._build(transitions, places, loose, bounds, hypothesis)
        size = {"transitions": len(transitions), "places": len(places), "steps": len(self.steps),
                "variables": len(base.model.lb), "rows": len(base.model.rows)}
        context = {p: self.m0.get(p, 0.0) for p in sorted(places) if self.static(p)}
        status, x, _ = base.model.solve(base.objective, integral=self.integral)
        if status == "infeasible":
            verdict = Verdict(False, hypothesis, reason=self._explain(base), size=size, context=context,
                              note="infeasible even with no blocks")
            verdict.seconds = time.perf_counter() - started
            return verdict
        configs = self._attack_choices(transitions, bounds, base, x)
        if configs is None:
            verdict = self._feasible(hypothesis, base, x, size)
            verdict.note = f"blocks not checked: more than {self.max_attack_choices} choices of attackers"
            verdict.seconds = time.perf_counter() - started
            return verdict
        if not configs:
            verdict = self._feasible(hypothesis, base, x, size)
            verdict.seconds = time.perf_counter() - started
            return verdict
        refuted: list[tuple[dict[str, int], dict[str, int], _Built]] = []
        met: list[dict[str, Any]] = []
        for attack in configs:
            block = self._defend(attack, self._powers(attack, None, None))
            seen: list[dict[str, int]] = []
            survivor: tuple[_Built, np.ndarray | None] | None = None
            for _ in range(3):
                built = self._configure(base, attack, block)
                status, x, _ = built.model.solve(built.objective, integral=self.integral)
                if status == "infeasible":
                    survivor = None
                    break
                survivor = (built, x)
                seen.append(block)
                if x is None:
                    break
                # the opponent sees the attackers' power when blocks are declared
                better = self._defend(attack, self._powers(attack, built, x))
                if better in seen:
                    break
                block = better
            if survivor is None:
                refuted.append((attack, block, built))
                met.append({"attack": attack, "block": block, "refutes": True})
                continue
            met.append({"attack": attack, "block": block, "refutes": False})
            verdict = self._feasible(hypothesis, survivor[0], survivor[1], size)
            verdict.blocks = met
            verdict.seconds = time.perf_counter() - started
            return verdict
        reason: dict[tuple[str, str], Fact] = {}
        hint: list[Group] | None = None
        for _, _, built in refuted:
            hint = self._conflict(built, hint)
            for group in hint:
                fact = self._fact(group, built)
                if (fact.kind, fact.key) in reason and fact.kind == "empty":
                    reason[(fact.kind, fact.key)].value = sorted(set(reason[(fact.kind, fact.key)].value) | set(fact.value))
                reason.setdefault((fact.kind, fact.key), fact)
        for _attack, block, _ in refuted:
            for g in block:
                for b in _attacker(self.net.transitions[g])[1]:
                    place = f"bf:{self.opponent}:{b}"
                    reason.setdefault(("initial", place), Fact("initial", place, self.m0.get(place, 0.0),
                                                               f"{place} = {self.m0.get(place, 0.0):g} now"))
        verdict = Verdict(False, hypothesis, reason=list(reason.values()), blocks=met, size=size, context=context,
                          note=f"every choice of attackers ({len(configs)}) meets a block that refutes it")
        verdict.seconds = time.perf_counter() - started
        return verdict

    def _attack_choices(self, transitions: list[Transition], bounds: Mapping[str, Mapping[str, float]],
                        base: _Built, x: np.ndarray | None) -> list[dict[str, int]] | None:
        """The choices of attackers to check against blocks ([] when blocks cannot matter, None
        when there are too many), the unblocked plan's own choice first."""
        if self.active != self.player or "declareBlockers" not in self.steps:
            return []
        relevant = {t.id for t in transitions}
        blocked: dict[str, list[Transition]] = defaultdict(list)
        for g in self.blocks:
            kind, used = _attacker(g)
            if g.id in relevant and all(self.m0.get(f"bf:{self.opponent}:{b}", 0.0) >= c for b, c in used.items()):
                blocked[kind].append(g)
        if not blocked:
            return []
        if "declareAttackers" not in self.steps:
            choice = {a: int(self.m0.get(f"atk:{self.player}:{a}", 0.0)) for a in blocked}
            return [choice] if any(choice.values()) else []
        ranges: dict[str, int] = {}
        for a in sorted(blocked):
            cap = bounds.get("fires", {}).get(f"attack:{self.player}:{a}", 0.0)
            if not math.isfinite(cap):
                return None
            if cap >= 1:
                ranges[a] = int(cap)
        if not ranges:
            return []
        total = math.prod(n + 1 for n in ranges.values())
        if total > self.max_attack_choices:
            return None
        kinds = sorted(ranges)
        choices = [dict(zip(kinds, combo, strict=True))
                   for combo in itertools.product(*(range(ranges[a] + 1) for a in kinds))]
        if x is not None:
            planned = {a: int(round(sum(x[v] for (k, t), v in base.sigma.items()
                                        if t == f"attack:{self.player}:{a}"))) for a in kinds}
            # the unblocked plan's attack first, then the widest attacks (blockers spread thinner)
            choices.sort(key=lambda c: (c != planned, -sum(c.values())))
        return choices

    def _powers(self, attack: Mapping[str, int], built: _Built | None, x: np.ndarray | None) -> dict[str, float]:
        """Each attacking kind's power when blockers are declared: now, or in a plan."""
        marking = dict(self.m0)
        if built is not None and x is not None and "declareBlockers" in self.steps:
            k = self.steps.index("declareBlockers")
            marking = dict(self.sims[k])
            for p, aff in built.starts[k].items():
                marking[p] = aff.value(x)
        return {a: max(0.0, power_of(self.player, a, self.net.kinds[(self.player, a)]).value(marking))
                for a in attack if (self.player, a) in self.net.kinds}

    def _defend(self, attack: Mapping[str, int], power: Mapping[str, float]) -> dict[str, int]:
        """The opponent's best block: a max-weight assignment of its untapped blockers to the
        attackers over the net's block transitions (one group per attacker), weighted by the
        damage it prevents (trample: the lethal share of the first blocker)."""
        groups: list[tuple[Transition, str, dict[str, float]]] = []
        for g in self.blocks:
            kind, used = _attacker(g)
            if attack.get(kind, 0) > 0 and all(self.m0.get(f"bf:{self.opponent}:{b}", 0.0) >= c
                                               for b, c in used.items()):
                groups.append((g, kind, used))
        if not groups:
            return {}
        model = _Model()
        ys = [model.var(0.0, float(attack[kind]), True) for _, kind, _ in groups]
        objective: dict[int, float] = {}
        per_attacker: dict[str, Aff] = defaultdict(Aff)
        per_blocker: dict[str, Aff] = defaultdict(Aff)
        for y, (_g, kind, used) in zip(ys, groups, strict=True):
            per_attacker[kind].add(Aff.var(y))
            for b, c in used.items():
                per_blocker[b].add(Aff.var(y), c)
            objective[y] = -1e-3  # block whenever it costs nothing
        for kind, aff in per_attacker.items():
            model.row(aff, hi=float(attack[kind]))
            info = self.net.kinds[(self.player, kind)]
            prevented = model.var(0.0)
            objective[prevented] = -1.0
            model.row(Aff.var(prevented).add(aff, -power.get(kind, 0.0)), hi=0.0)
            if "trample" in info["keywords"]:
                lethal = Aff()
                for y, (_g, k2, used) in zip(ys, groups, strict=True):
                    if k2 == kind:
                        first = next(iter(used))
                        share = 1.0 if "deathtouch" in info["keywords"] else max(
                            1.0, toughness_of(self.opponent, first, self.net.kinds[(self.opponent, first)]).value(self.m0))
                        lethal.add(Aff.var(y), share)
                model.row(Aff.var(prevented).add(lethal, -1.0), hi=0.0)
        for b, aff in per_blocker.items():
            model.row(aff, hi=self.m0.get(f"bf:{self.opponent}:{b}", 0.0))
        status, x, _ = model.solve(objective, integral=True)
        if x is None:
            return {}
        return {g.id: int(round(x[y])) for y, (g, _, _) in zip(ys, groups, strict=True) if round(x[y]) > 0}

    def _feasible(self, hypothesis: Hypothesis, built: _Built, x: np.ndarray | None, size: dict[str, int]) -> Verdict:
        counts: dict[str, dict[str, float]] = {}
        if x is not None:
            for (k, tid), v in sorted(built.sigma.items()):
                if x[v] > 1e-6:
                    value = float(round(x[v])) if self.integral else round(float(x[v]), 6)
                    counts.setdefault(self.steps[k], {})[tid] = value
        tight = []
        for c, lhs in built.hyp_rows:
            if not lhs.c:
                tight.append(Tight(c.text(), c.rhs, lhs.k))
                continue
            sign = -1.0 if c.op == ">=" else 1.0
            status, _, value = built.model.solve({i: sign * v for i, v in lhs.c.items()}, integral=self.integral)
            best = (INF if sign < 0 else -INF) if status == "unbounded" else sign * value + lhs.k
            tight.append(Tight(c.text(), c.rhs, best if c.op != "==" else c.rhs))
        return Verdict(True, hypothesis, counts=counts, tight=tight, size=size)

    def _conflict(self, built: _Built, hint: list[Group] | None = None) -> list[Group]:
        """An irreducible conflict: the soft groups of the LP relaxation's Farkas certificate,
        made minimal by QuickXplain (on the LP alone when the LP relaxation already fails, an
        infeasible subset of it fails with integers too; else on the integer problem). A `hint`
        (another attack's conflict) is reused when it conflicts here too."""
        model = built.model
        if hint and set(hint) <= set(model.groups) and not model.feasible(set(hint)):
            return hint
        support = model.elastic_support()
        if support is not None:
            candidates = sorted(support)

            def test(active: set[Group]) -> bool:
                return model.solve(active=active, integral=False)[0] != "infeasible"
        else:
            candidates = model.groups
            test = model.feasible
        # the hypothesis first: QuickXplain keeps the earliest candidates it can
        candidates.sort(key=lambda g: (g[0] != "hypothesis", g[0] != "block", g))
        return _quickxplain(test, [], candidates)

    def _explain(self, built: _Built) -> list[Fact]:
        return [self._fact(g, built) for g in self._conflict(built)]

    def _fact(self, group: Group, built: _Built) -> Fact:
        kind = group[0]
        if kind == "empty":
            return Fact("empty", "empty", list(built.empty), "these places are empty now: " + ", ".join(built.empty))
        if kind == "initial":
            value = self.m0.get(group[1], 0.0)
            return Fact("initial", group[1], value, f"{group[1]} = {value:g} now")
        if kind == "hypothesis":
            return Fact("hypothesis", group[1], None, "the hypothesis")
        if kind == "forbid":
            return Fact("forbid", group[1], None, f"{group[1]} never fires")
        if kind == "bound":
            _, tid, place, low, high, cap = group
            fires = f", at most {cap} firings" if float(cap) < BIG - 1 else ""
            return Fact("bound", f"{tid}->{place}", {"weight": [float(low), float(high)], "fires": float(cap)},
                        f"{tid} adds {low}..{high} to {place} per firing{fires}")
        return Fact("block", "block", None, "the opponent's best block")

    # -- routes and landmarks

    def routes(self) -> list[Route]:
        """The families of `Victory` for the player: each opponent's loss transition that hands
        over an `Alive` token, and for a loss on a growing counter (life lost, poison, cards
        removed) each family of that counter's producers alone (combat damage, casts,
        activations, triggers)."""
        player = self.player
        alive = f"Alive:{player}"
        losses = [t for t in self.net.transitions.values() if t.kind == "lose" and t.side != player
                  and any(p == alive for p, _ in t.outputs)]
        goal = (at_least(f"Victory:{player}", 1, label=f"Victory:{player}"),)
        out = []
        for t in losses:
            others = frozenset(o.id for o in losses if o.id != t.id)
            out.append(Route(t.id, "any", Hypothesis(goal, others, f"Victory:{player} by {t.id}")))
            counters = [g.place for g in t.guards if g.op == ">="]
            for counter in counters:
                families: dict[str, set[str]] = defaultdict(set)
                for producer in self.producers.get(counter, []):
                    families["combat" if producer.kind in COMBAT_KINDS else producer.kind].add(producer.id)
                if len(families) < 2:
                    continue
                for family in sorted(families):
                    rest = frozenset(i for f, ids in families.items() if f != family for i in ids)
                    out.append(Route(t.id, family, Hypothesis(goal, others | rest,
                                                              f"Victory:{player} by {t.id}, {family} only")))
        return out

    def verify_routes(self) -> list[tuple[Route, Verdict]]:
        return [(route, self.verify(route.hypothesis)) for route in self.routes()]

    def landmarks(self, hypothesis: Hypothesis, candidates: Iterable[str] | None = None) -> list[str]:
        """Transitions every plan for the hypothesis needs: forbidding one makes it infeasible.
        Candidates default to the transitions of a feasible plan."""
        if candidates is None:
            verdict = self.verify(hypothesis)
            if not verdict.feasible:
                return []
            candidates = sorted({t for counts in verdict.counts.values() for t in counts})
        return [t for t in candidates if not self.verify(hypothesis.without([t])).feasible]



def verify(net: PetriNet, marking: Mapping[str, float], hypothesis: Hypothesis, *, player: str | None = None,
           last_step: str = "end") -> Verdict:
    """One-shot verification; build a `Verifier` to check several hypotheses on one position."""
    return Verifier(net, marking, player, last_step=last_step).verify(hypothesis)


# -- helpers ------------------------------------------------------------------------------------


def _apply(t: Transition, marking: Mapping[str, float]) -> dict[str, float]:
    """`PetriNet.fire` without the enabledness test (the passes of the horizon, on constants)."""
    before = dict(marking)
    after = dict(marking)
    produced = [(p, w.value(before)) for p, w in t.outputs]
    for p, w in t.inputs:
        after[p] = after.get(p, 0.0) - w.value(before)
    for src, dst in t.transfers:
        moved = after.get(src, 0.0)
        after[src] = 0.0
        after[dst] = after.get(dst, 0.0) + moved
    for p in t.resets:
        after[p] = 0.0
    for p, gain in produced:
        after[p] = after.get(p, 0.0) + gain
    return after


def _est_range(est: Estimate, lb: Mapping[str, float], ub: Mapping[str, float]) -> tuple[float, float]:
    low = high = est[1]
    for c, p in est[0]:
        a, b = lb.get(p, 0.0), ub.get(p, INF)
        low += c * (a if c > 0 else b)
        high += c * (b if c > 0 else a)
    return (-INF if math.isnan(low) else low), (INF if math.isnan(high) else high)


def _signed_places(expr: Expr) -> tuple[set[str], set[str]]:
    """The places whose growth raises the weight and those whose growth lowers it (taxes
    included)."""
    if isinstance(expr, Lin):
        return {p for c, p, _ in expr.terms if c > 0}, {p for c, p, _ in expr.terms if c < 0}
    if isinstance(expr, Unless):
        pos, neg = _signed_places(expr.inner)
        return pos | {expr.place}, neg | {expr.place}
    if isinstance(expr, Least):
        pa, na = _signed_places(expr.a)
        pb, nb = _signed_places(expr.b)
        return pa | pb, na | nb
    return set(), set()


def _untyped_pools(transitions: Iterable[Transition], marking: Mapping[str, float]) -> set[str]:
    """The mana pools (`mana:side`) that may hold more than their colour places say: mana already
    there, or that some transition adds, whose type is not known (it is in the total only)."""

    def of(place: str) -> str:
        return ":".join(place.split(":")[:2])

    out: set[str] = set()
    for amounts in [marking.items(), *([(p, w.constant() or 0.0) for p, w in t.outputs] for t in transitions)]:
        extra: dict[str, float] = defaultdict(float)
        for place, value in amounts:
            if place.startswith("mana:"):
                extra[of(place)] += value if place == of(place) else -value
        out |= {pool for pool, value in extra.items() if value > 0}
    return out


def _attacker_of(attack: Transition) -> str:
    return next(p.split(":", 2)[2] for p, _ in attack.outputs if p.startswith("atk:"))


def _all_static(verifier: Verifier, place: str, w: Expr) -> bool:
    return verifier.static(place) and all(verifier.static(q) for q in w.places())


def _attacker(block: Transition) -> tuple[str, dict[str, float]]:
    """A block transition's attacker kind and blockers used (kind -> count), from its inputs."""
    kind = ""
    used: dict[str, float] = {}
    for p, w in block.inputs:
        zone, _, rest = p.partition(":")
        side, _, name = rest.partition(":")
        if zone == "atk":
            kind = name
        elif zone == "bf":
            used[name] = used.get(name, 0.0) + float(w.constant() or 1.0)
    return kind, used


def _maximum(model: _Model, aff: Aff) -> float:
    if not aff.c:
        return aff.k
    status, _, value = model.solve({i: -v for i, v in aff.c.items()}, integral=False)
    if status == "optimal":
        return aff.k - value
    return INF


def _compare(value: float, op: str, rhs: float) -> bool:
    if op == ">=":
        return value >= rhs - EPS
    if op == "<=":
        return value <= rhs + EPS
    return abs(value - rhs) <= EPS


__all__: Sequence[str] = (
    "Constraint", "Fact", "Hypothesis", "Route", "Tight", "Verdict", "Verifier", "at_least", "at_most",
    "expression_at_least", "power_at_least", "verify", "victory",
)
