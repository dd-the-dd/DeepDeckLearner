"""Landmarks: what an opponent's response must touch to matter to my relaxed plan.

Owns the cut of the opponent's branching (Hoffmann, Porteous and Sebastia 2004): the places my
relaxed plan uses at a node (`plan_landmarks`), the test of a response against them
(`Landmarks.touches`, from a transition's `arcs_of`), and the strict test (`verified_landmarks`:
a place whose tokens no other route replaces). `expr_places` (every place a weight reads) is
shared with the move generator and the block enumeration.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .petri import Expr, Least, Transition, Unless
from .relaxed import INF, HResult, Relaxation


@dataclass(frozen=True)
class Landmarks:
    """What an opponent response must touch to matter to my plan."""

    places: frozenset[str] = frozenset()
    """Places my relaxed plan uses: consumed, read or guarded by its transitions (plan landmarks)."""
    harmful: frozenset[str] = frozenset()
    """Places whose growth hurts a transition of the plan: a guard's threshold that rises with
    them (life gained against a loss), a tax term, a prohibition's inhibitor."""
    plan: frozenset[str] = frozenset()
    """The relaxed plan's transitions."""

    def touched_by(self, t: Transition) -> bool:
        return self.touches(*arcs_of(t))

    def touches(self, taken: frozenset[str], grown: frozenset[str]) -> bool:
        """`touched_by` from a transition's `arcs_of` (computed once per search)."""
        return not taken.isdisjoint(self.places) or not grown.isdisjoint(self.harmful)


def expr_places(e: Expr) -> set[str]:
    """Every place a weight reads. `Expr.places` gives the places whose growth moves it; an
    `Unless` also reads its own place (the weight drops to 0 once it holds a token)."""
    if isinstance(e, Unless):
        return {e.place} | expr_places(e.inner)
    if isinstance(e, Least):
        return expr_places(e.a) | expr_places(e.b)
    return e.places()


def arcs_of(t: Transition) -> tuple[frozenset[str], frozenset[str]]:
    """The places `t` takes tokens from (inputs, resets, transfers out) and the places it grows."""
    taken = frozenset({p for p, w in t.inputs if (w.constant() or 1.0) > 0} | set(t.resets)
                      | {a for a, _ in t.transfers})
    return taken, frozenset(p for p, _ in t.outputs)


def plan_landmarks(relaxation: Relaxation, result: HResult) -> Landmarks:
    """The places of `result`'s relaxed plan (`relaxation.evaluate`)."""
    net = relaxation.net
    places: set[str] = {relaxation.goal}
    harmful: set[str] = set()
    plan: list[str] = []
    for tid in result.plan:
        plan += relaxation.pump_bodies.get(tid, (tid,))  # a pump (`set_pumps`): its body's moves
    for tid in plan:
        t = net.transitions[tid]
        for p, w in [*t.inputs, *t.reads]:
            places.add(p)
            harmful |= _harmful_terms(w)
        if t.generic is not None:
            places.add(f"mana:{t.generic[0]}")
        for g in t.guards:
            if g.op == ">=":
                places.add(g.place)
                harmful |= g.rhs.helpful(True)
            else:
                harmful.add(g.place)
                harmful |= g.rhs.helpful(False)
            if g.family != "structural":
                harmful.add(g.place)
        for _, w in t.outputs:
            harmful |= _inhibitors(w)
    return Landmarks(frozenset(places), frozenset(harmful - places), frozenset(plan))


def _harmful_terms(weight: Any) -> set[str]:
    out = {place for coef, place, harmful in getattr(weight, "terms", ()) if harmful or coef > 0}
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _harmful_terms(getattr(weight, part))
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)  # an inhibitor
    return out


def _inhibitors(weight: Any) -> set[str]:
    out: set[str] = set()
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _inhibitors(getattr(weight, part))
    return out


def verified_landmarks(relaxation: Relaxation, marking: Mapping[str, float],
                       candidates: Iterable[str], *, limit: int = 40) -> list[str]:
    """The candidates that are landmarks in the strict sense: with the place emptied the relaxed
    goal is unreachable (Hoffmann et al.'s verification test, on the tokens held now). Only places
    holding tokens are tried (the ones a response can destroy), at most `limit` of them."""
    if relaxation.evaluate(marking).h == INF:
        return []
    out: list[str] = []
    for place in sorted(p for p in candidates if marking.get(p, 0.0) > 0)[:limit]:
        if place == relaxation.goal or place.startswith(("phase:", "window:", "Alive:")):
            continue
        emptied = {k: v for k, v in marking.items() if k != place}
        if relaxation.evaluate(emptied).h == INF:
            out.append(place)
    return out
