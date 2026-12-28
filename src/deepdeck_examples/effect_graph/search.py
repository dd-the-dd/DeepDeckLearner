"""Best-first search (A*) over the v2 Petri net, from a marking to `Victory(me)`.

g counts the actions taken (a batch transition fired k times in a row, such as k attackers of one
kind, is one action, as in h); h is the budgeted relaxed heuristic of `relaxed.py`. A transposition
table keeps the best g per marking. The heuristic is evaluated lazily: a child is queued with its
parent's h less one (optimistic when h is consistent) and gets its own h when popped, so only the
popped nodes pay for an h.

Only my choices branch, plus the transitions that are nobody's choice (passes, draws, the
cascade); my choices that cannot lead to the goal (outside the relaxation's relevant set) are
pruned. Three reductions keep the tree small: mana is made only when one of my spells or
abilities lacks nothing else (it would be enabled with any mana), mana abilities fire in one
canonical order between two other actions (no permutations), and a node with a single move is
followed at once (a chain of forced passes costs its actions but no h). The opponents' choices stay outside the search for now: they never cast, attack or block,
as in h. Every draw outcome is a separate successor, so the search picks the best draw: an
optimistic max node where a chance node belongs.

AO* hook: `successors` is the one place nodes are expanded. Chance nodes (draws) and opponent
(min) nodes (blocks with identical creatures grouped, the opponent's casts) plug in there by
returning a node kind with the successors; this module only has max nodes.
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from . import netkernel
from .petri import PetriNet, Transition
from .relaxed import CHOICES, INF, Relaxation

MAX_BATCH = 64
"""At most this many repeats of one batch transition in a row (a swarm attacks in one step)."""
MAX_CHAIN = 400
"""At most this many forced moves followed from one node."""
PLENTY = 1000.0


@dataclass(frozen=True)
class Step:
    """One action of a plan: `transition` fired `times` times in a row (a batch, or 1)."""

    transition: str
    times: int = 1


@dataclass
class SearchResult:
    status: str
    """"found" (a plan reaches the goal), "budget" (nodes or time ran out), "dead" (no node left:
    the goal is unreachable without the opponents' help)."""
    plan: list[Step] = field(default_factory=list)
    nodes: int = 0
    """Nodes expanded (each paid for one h)."""
    generated: int = 0
    seconds: float = 0.0
    h0: float = INF
    """h at the root."""

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "actions": len(self.plan), "nodes": self.nodes,
                "generated": self.generated, "ms": round(1000 * self.seconds, 2), "h0": self.h0,
                "plan": [f"{s.transition}x{s.times}" if s.times > 1 else s.transition for s in self.plan]}


def marking_key(marking: Mapping[str, float]) -> tuple[tuple[str, float], ...]:
    """A hashable marking: the places with tokens, rounded (arc weights may be fractional)."""
    if netkernel.KEY is not None:
        return netkernel.KEY(marking)  # type: ignore[no-any-return]
    return tuple(sorted((place, round(value, 6)) for place, value in marking.items() if abs(value) > 1e-9))


class NetSearch:
    """A* over one net for one player; reuse it across decisions (the relaxation compiles once)."""

    def __init__(self, net: PetriNet, player: str | None = None, *, relaxation: Relaxation | None = None) -> None:
        self.net = net
        self.player = player or net.players[0]
        self.goal = f"Victory:{self.player}"
        self.relaxation = relaxation or Relaxation(net, self.player, budgets=True)
        relevant = set(self.relaxation.compiled)
        self.candidates: list[Transition] = [
            t for t in net.transitions.values()
            if not t.urgent and (
                (t.kind in CHOICES and t.side in (None, self.player)
                 and (t.id in relevant or t.kind == "block"))  # a block keeps me alive
                or t.kind not in CHOICES
            )
        ]
        self.spenders = [t for t in self.candidates if t.kind in {"cast", "activate"}]
        self.mana_places = [p for p in net.places if p == f"mana:{self.player}"
                            or p.startswith(f"mana:{self.player}:") and len(p.split(":")) == 3]

    def h(self, marking: Mapping[str, float]) -> float:
        return self.relaxation.evaluate(marking).h

    def _wants_mana(self, marking: Mapping[str, float]) -> bool:
        """Some spell or ability of mine lacks only mana."""
        rich = dict(marking)
        for place in self.mana_places:
            rich[place] = PLENTY
        return any(self.net.enabled(rich, t) for t in self.spenders)

    def moves(self, marking: Mapping[str, float], last: str | None = None) -> list[tuple[Step, dict[str, float]]]:
        """The max node's moves: every enabled candidate, settled (urgent transitions fire), a
        batch transition once per number of repeats. `last` is the previous step's transition."""
        out: list[tuple[Step, dict[str, float]]] = []
        mana_ok: bool | None = None
        for t in self.candidates:
            if t.kind == "mana":
                if last is not None and self.net.transitions[last].kind == "mana" and t.id < last:
                    continue  # canonical order between two other actions
                if mana_ok is None:
                    mana_ok = self._wants_mana(marking)
                if not mana_ok:
                    continue
            if not self.net.enabled(marking, t):
                continue
            numbers = self.net.transitions.numbers
            if numbers is not None:  # each larger X the mana pays for
                for more in itertools.takewhile(lambda x: self.net.enabled(marking, x), numbers.larger(t)):
                    out.append((Step(more.id, 1), self.net.settle(self.net.fire(marking, more))))
            for paid in self.net.transitions.payments(t):  # its generic paid with one colour first
                if self.net.enabled(marking, paid):
                    out.append((Step(paid.id, 1), self.net.settle(self.net.fire(marking, paid))))
            current = self.net.fire(marking, t)
            out.append((Step(t.id, 1), self.net.settle(current)))
            if t.batch:
                for times in range(2, MAX_BATCH + 1):
                    if not self.net.enabled(current, t):
                        break
                    current = self.net.fire(current, t)
                    out.append((Step(t.id, times), self.net.settle(current)))
        return out

    def successors(self, marking: Mapping[str, float],
                   last: str | None = None) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The moves, each followed through the forced moves after it (a node with one move)."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        for step, child in self.moves(marking, last):
            steps = [step]
            for _ in range(MAX_CHAIN):
                if child.get(self.goal, 0.0) >= 1:
                    break
                after = self.moves(child, steps[-1].transition)
                if len(after) != 1:
                    break
                steps.append(after[0][0])
                child = after[0][1]
            out.append((tuple(steps), child))
        return out

    def search(self, marking: Mapping[str, float], *, max_nodes: int = 400,
               max_seconds: float = 0.5) -> SearchResult:
        started = time.perf_counter()
        root = self.net.settle(marking)
        if root.get(self.goal, 0.0) >= 1:
            return SearchResult("found", [], 0, 0, time.perf_counter() - started, 0.0)
        h0 = self.h(root)
        if h0 == INF:
            return SearchResult("dead", [], 1, 0, time.perf_counter() - started, INF)
        counter = itertools.count()
        # (f, -g, tie, g, evaluated, marking, path)
        queue: list[tuple[float, int, int, int, bool, dict[str, float], tuple[Step, ...]]] = [
            (h0, 0, next(counter), 0, True, root, ())]
        best_g: dict[tuple[tuple[str, float], ...], int] = {marking_key(root): 0}
        nodes = 1
        generated = 0
        while queue:
            if nodes >= max_nodes or time.perf_counter() - started >= max_seconds:
                return SearchResult("budget", [], nodes, generated, time.perf_counter() - started, h0)
            f, _, _, g, evaluated, current, path = heapq.heappop(queue)
            key = marking_key(current)
            if best_g.get(key, g) < g:
                continue  # reached again more cheaply since it was queued
            if not evaluated:
                nodes += 1
                h = self.h(current)
                if h == INF:
                    continue
                if g + h > f:
                    heapq.heappush(queue, (g + h, -g, next(counter), g, True, current, path))
                    continue
                f = g + h
            if current.get(self.goal, 0.0) >= 1:
                return SearchResult("found", list(path), nodes, generated, time.perf_counter() - started, h0)
            parent_h = f - g
            for steps, child in self.successors(current, path[-1].transition if path else None):
                generated += 1
                child_g = g + len(steps)
                child_key = marking_key(child)
                if best_g.get(child_key, child_g + 1) <= child_g:
                    continue
                best_g[child_key] = child_g
                if child.get(self.goal, 0.0) >= 1:
                    return SearchResult("found", [*path, *steps], nodes, generated,
                                        time.perf_counter() - started, h0)
                estimate = max(0.0, parent_h - len(steps))
                heapq.heappush(queue, (child_g + estimate, -child_g, next(counter), child_g, False, child,
                                       (*path, *steps)))
        return SearchResult("dead", [], nodes, generated, time.perf_counter() - started, h0)
