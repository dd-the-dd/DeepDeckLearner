"""Line analysis: a best-first (A*) search for a deck's winning lines in the first turns.

A line is a goal (a threat that advances the clock) plus the steps that get it
there, read from the effect graph: the threat's cast routes (hard cast,
alternative cost, reanimation with a way to bin it first, "put from hand",
casting permissions) and, for a condition such as Field of the Dead's seven
land names, the chains of the analysis that feed it. Each step is a piece
group (any of its alternatives) with its mana; see `line_odds`.

Search: a node is a partial line (the goal, the groups chosen so far, the
requirements still open). Its priority is an upper bound of its value,
impact x mean P(by turn 1..H), because adding a piece or mana can only lower
the odds; turns before the earliest turn its mana allows (a lower bound) count
as zero. Nodes are expanded best first; a node whose bound is below the
threshold by the horizon is pruned with the reason. Complete lines come out in
order of value; equivalent lines (same pieces and mana) are merged.
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .cast_report import card_condition, card_effect
from .line_odds import (
    ZERO,
    Alternative,
    Cost,
    DeckView,
    Group,
    LineModel,
    add_costs,
    cost_key,
    cost_text,
    cost_total,
    exact_curve,
)
from .line_sim import condition_curve, support_effect

HORIZON = 4
THRESHOLD = 0.02
MAX_NODES = 400
MAX_LINES = 12
MAX_PRUNED = 12
MAX_SUPPORTS = 6
CHEAT_KINDS = ("reanimation", "fromHand", "permission")
ROLE_TEXT = {
    "threat": "Lancer {alts}",
    "land": "Jouer {alts}",
    "binner": "Mettre {goal} au cimetière avec {alts}",
    "outlet": "Défausser {goal} avec {alts}",
    "inHand": "Avoir {alts} en main",
    "reanimation": "Réanimer {goal} avec {alts}",
    "fromHand": "Mettre {goal} en jeu depuis la main avec {alts}",
    "permission": "Poser {alts}, puis lancer {goal} sans payer",
    "support": "Lancer {alts}",
    "supportLand": "Jouer {alts}",
}


def percent(p: float) -> str:
    """French percentage: 0,3 %, 12 %."""
    value = p * 100
    text = f"{value:.1f}" if value < 10 else f"{value:.0f}"
    return text.replace(".", ",") + " %"


@dataclass(order=True)
class Node:
    priority: float
    order: int
    goal: tuple[str, ...] = field(compare=False)
    family: str = field(compare=False)
    groups: tuple[Group, ...] = field(compare=False)
    open: tuple[tuple[str, Any], ...] = field(compare=False)
    impact: float = field(compare=False)
    condition: dict[str, Any] | None = field(compare=False, default=None)
    supports: tuple[str, ...] = field(compare=False, default=())


@dataclass
class FoundLine:
    goal: tuple[str, ...]
    family: str
    groups: tuple[Group, ...]
    impact: float
    curve: list[float]
    method: str
    model: LineModel
    condition: dict[str, Any] | None = None
    supports: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def score(self) -> float:
        return self.impact * sum(self.curve) / len(self.curve)

    def signature(self) -> tuple[Any, ...]:
        groups = sorted((g.phase, g.land, tuple(sorted((a.card, a.cost, a.then) for a in g.alternatives)))
                        for g in self.groups)
        return tuple(groups), str(self.condition), self.supports


class LineSearch:
    def __init__(self, graph: Mapping[str, Any], side: str = "me", *, chains: Sequence[Mapping[str, Any]] | None = None,
                 horizon: int = HORIZON, threshold: float = THRESHOLD, on_the_play: bool = True,
                 samples: int = 2000, max_nodes: int = MAX_NODES) -> None:
        self.graph = graph
        self.side = side
        self.horizon = horizon
        self.threshold = threshold
        self.on_the_play = on_the_play
        self.samples = samples
        self.max_nodes = max_nodes
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.cards = {c["name"]: c for c in graph["cards"] if c["side"] == side}
        self.deck = DeckView.from_graph_cards(list(self.cards.values()))
        self.routes: dict[str, list[dict[str, Any]]] = {}
        for node in graph["nodes"]:
            if node["type"] == "route" and node["side"] == side:
                self.routes.setdefault(str(node["card"]), []).append(node)
        self.chains = [c for c in chains or [] if c.get("side") == side]
        self._curves: dict[tuple[Any, ...], list[float]] = {}
        self._models: dict[tuple[Any, ...], LineModel] = {}
        self.max_land_mana = max((len(u) for u in self.deck.lands.values()), default=1) or 1
        self.fast_mana = sum(len(u) * self.deck.copies[n] for n, u in self.deck.oneshot.items()) \
            + 2 * sum(self.deck.copies[n] for n in self.deck.rituals)
        self.expanded = 0
        self.seconds = 0.0

    # -- goals and first steps ---------------------------------------------------------

    def threats(self) -> dict[str, float]:
        clocks = {}
        for name in self.cards:
            effect = card_effect(self.graph, self.nodes, f"{self.side}:{name}")
            clocks[name] = effect["power"] + effect["damage"]
        top = max(clocks.values(), default=0.0)
        floor = max(1.0, 0.3 * top)
        return {n: 0.5 + 0.5 * v / top for n, v in clocks.items() if v >= floor and top > 0}

    def cost(self, name: str) -> Cost:
        return cost_key(self.cards[name]["profile"]["cost"]) if name in self.cards else ZERO

    def starts(self) -> list[Node]:
        threats = self.threats()
        nodes: list[Node] = []
        open_items: tuple[tuple[str, Any], ...]
        families: dict[tuple[str, str], dict[str, Any]] = {}
        for threat, impact in threats.items():
            for route in self.routes.get(threat, []):
                kind = route["routeKind"]
                deploy = cost_key(route.get("deploy"))
                if kind in {"hardCast", "delve"} or (kind == "alternativeCost" and not route.get("pitch")):
                    if kind == "delve":
                        deploy = (max(0, deploy[0] - (self.horizon - 1)), deploy[1])
                    group = Group("threat", threat, (Alternative(threat, deploy),))
                    nodes.append(self._node((threat,), kind, (group,), (), impact))
                elif kind == "landDrop":
                    group = Group("land", threat, (Alternative(threat),), land=True)
                    condition = card_condition(self.graph, f"{self.side}:{threat}")
                    open_items = (("condition", condition),) if condition else ()
                    nodes.append(self._node((threat,), kind, (group,), open_items, impact, condition=condition))
                elif kind in CHEAT_KINDS and route.get("enabler"):
                    family = families.setdefault((kind, str(route["enabler"])), {"threats": {}, "routes": []})
                    family["threats"][threat] = impact
                    family["routes"].append(route)
        merged: dict[tuple[str, frozenset[str]], list[dict[str, Any]]] = {}
        for (kind, _enabler), family in families.items():
            merged.setdefault((kind, frozenset(family["threats"])), []).append(family)
        for (kind, goal_set), parts in merged.items():
            goal = tuple(sorted(goal_set))
            impact = max(i for p in parts for i in p["threats"].values())
            alternatives = []
            routes = [r for p in parts for r in p["routes"]]
            for part in parts:
                route = part["routes"][0]
                setup = route.get("setup")
                if setup:
                    alternatives.append(Alternative(str(route["enabler"]), cost_key(setup.get("mana")), cost_key(route.get("deploy"))))
                else:
                    alternatives.append(Alternative(str(route["enabler"]), cost_key(route.get("deploy"))))
            phase = "setup" if kind == "permission" else "deploy"
            enabler = Group(kind, kind, tuple(alternatives), phase=phase)
            groups: tuple[Group, ...] = (enabler,)
            open_items = ()
            if kind == "reanimation":
                binners = {b["card"]: b for r in routes for b in r.get("binners") or []}
                open_items = (("bin", tuple(binners.values())),)
            else:
                groups += (self._in_hand(goal, "deploy"),)
            nodes.append(self._node(goal, kind, groups, open_items, impact))
        return nodes

    def _in_hand(self, goal: tuple[str, ...], phase: str) -> Group:
        return Group("inHand", "menace en main", tuple(Alternative(t) for t in goal), phase=phase)

    # -- expansion ---------------------------------------------------------------------

    def expand(self, node: Node) -> list[Node]:
        (kind, payload), rest = node.open[0], node.open[1:]
        children = []
        if kind == "bin":
            usable = [b for b in payload if cost_total(cost_key(b["mana"])) < self.horizon]
            search = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in usable if b["kind"] == "search")
            outlet = tuple(Alternative(b["card"], cost_key(b["mana"])) for b in usable if b["kind"] == "outlet")
            if search:
                group = Group("binner", "carte qui met au cimetière", search, phase="setup")
                children.append(self._child(node, (*node.groups, group), rest))
            if outlet:
                group = Group("outlet", "défausse", outlet, phase="setup")
                children.append(self._child(node, (*node.groups, group, self._in_hand(node.goal, "setup")), rest))
        elif kind == "condition":
            children.append(self._child(node, node.groups, rest))
            for cards in self.supports(node.goal[0]):
                groups = tuple(
                    Group("supportLand" if self.cards[c]["profile"]["isLand"] else "support", c,
                          (Alternative(c, ZERO if self.cards[c]["profile"]["isLand"] else self.cost(c)),),
                          phase="setup", land=self.cards[c]["profile"]["isLand"])
                    for c in cards
                )
                children.append(self._child(node, (*node.groups, *groups), rest, supports=cards))
        return children

    def supports(self, payoff: str) -> list[tuple[str, ...]]:
        """Card sets of the analysis chains that feed a condition of `payoff`."""
        found: dict[frozenset[str], tuple[str, ...]] = {}
        for chain in self.chains:
            cards = list(chain.get("cards") or [])
            steps = chain.get("steps") or []
            if not cards or cards[-1] != payoff or not steps or steps[-1].get("relation") != "condition":
                continue
            prefix = tuple(c for c in cards[:-1] if c in self.cards)
            if prefix and any(not self.cards[c]["profile"]["isLand"] for c in prefix):
                found.setdefault(frozenset(prefix), prefix)
        return sorted(found.values(), key=lambda p: (len(p), p))[:MAX_SUPPORTS]

    def _node(self, goal: tuple[str, ...], family: str, groups: tuple[Group, ...], open_items: tuple[tuple[str, Any], ...],
              impact: float, *, condition: dict[str, Any] | None = None, supports: tuple[str, ...] = ()) -> Node:
        node = Node(0.0, 0, goal, family, groups, open_items, impact, condition, supports)
        node.priority = -self.bound(node)
        return node

    def _child(self, node: Node, groups: tuple[Group, ...], open_items: tuple[tuple[str, Any], ...],
               supports: tuple[str, ...] = ()) -> Node:
        return self._node(node.goal, node.family, groups, open_items, node.impact, condition=node.condition,
                          supports=supports or node.supports)

    # -- odds ----------------------------------------------------------------------------

    def model(self, groups: Sequence[Group]) -> LineModel:
        key = tuple(groups)
        if key not in self._models:
            self._models[key] = LineModel(groups, self.deck, self.horizon)
        return self._models[key]

    def curve(self, groups: Sequence[Group]) -> list[float]:
        key = tuple(groups)
        if key not in self._curves:
            self._curves[key] = exact_curve(self.model(groups), self.horizon, on_the_play=self.on_the_play)
        return self._curves[key]

    def earliest_turn(self, node: Node) -> int:
        """Lower bound on the turn: all the line's mana, with every land the best and all fast mana."""
        need = sum(min(cost_total(a.cost) + cost_total(a.then) for a in g.alternatives) for g in node.groups)
        for kind, payload in node.open:
            if kind == "bin":
                need += min((cost_total(cost_key(b["mana"])) for b in payload), default=0)
        turn = 1
        while turn < self.horizon and turn * self.max_land_mana + self.fast_mana < need:
            turn += 1
        return turn

    def bound_curve(self, node: Node) -> list[float]:
        """Exact odds of the committed groups; a condition line's supports are left to its Monte Carlo."""
        if node.condition:
            return self.curve([g for g in node.groups if g.role not in {"support", "supportLand"}])
        return self.curve(node.groups)

    def bound(self, node: Node) -> float:
        curve = self.bound_curve(node)
        first = self.earliest_turn(node)
        bounded = [0.0 if t < first else p for t, p in enumerate(curve, start=1)]
        return node.impact * sum(bounded) / len(bounded)

    def finish(self, node: Node) -> FoundLine:
        model = self.model(node.groups)
        method, notes = "exact", []
        if not node.condition:
            curve = self.curve(node.groups)
        else:
            curve = condition_curve(self.graph, self.side, self.deck, node.groups, node.condition, node.goal[0],
                                    horizon=self.horizon, on_the_play=self.on_the_play, samples=self.samples)
            method = "monteCarlo"
            notes.append(f"Condition « {node.condition['atLeast']} noms de terrains différents » simulée par Monte Carlo"
                         f" ({self.samples} tirages).")
            for card in node.supports:
                if support_effect(self.graph, self.side, card)["kind"] == "none":
                    notes.append(f"L'effet de {card} n'est pas simulé : seule sa présence compte.")
        return FoundLine(node.goal, node.family, node.groups, node.impact, curve, method, model,
                         node.condition, node.supports, notes)

    # -- the search ---------------------------------------------------------------------------

    def run(self, *, max_lines: int = MAX_LINES, budget: float = 20.0) -> tuple[list[FoundLine], list[FoundLine]]:
        start = time.monotonic()
        try:
            return self._search(start, max_lines, budget)
        finally:
            self.seconds = time.monotonic() - start

    def _search(self, start: float, max_lines: int, budget: float) -> tuple[list[FoundLine], list[FoundLine]]:
        counter = itertools.count()
        heap: list[Node] = []
        lines: dict[tuple[Any, ...], FoundLine] = {}
        pruned: dict[tuple[Any, ...], FoundLine] = {}
        for node in self.starts():
            node.order = next(counter)
            heapq.heappush(heap, node)
        while heap and len(lines) < max_lines and self.expanded < self.max_nodes and time.monotonic() - start < budget:
            node = heapq.heappop(heap)
            self.expanded += 1
            if not node.open:
                found = self.finish(node)
                target = lines if found.curve[-1] >= self.threshold else pruned
                if found.curve[-1] < self.threshold:
                    found.reason = self.reason(found)
                self._merge(target, found)
                continue
            for child in self.expand(node):
                child.order = next(counter)
                if self.bound_curve(child)[-1] < self.threshold:
                    partial = FoundLine(child.goal, child.family, child.groups, child.impact, self.bound_curve(child),
                                        "exact", self.model(child.groups), child.condition, child.supports)
                    partial.reason = self.reason(partial)
                    self._merge(pruned, partial)
                else:
                    heapq.heappush(heap, child)
        ordered = sorted(lines.values(), key=lambda f: -f.score)
        return ordered, sorted(pruned.values(), key=lambda f: -f.curve[-1])[:MAX_PRUNED]

    def _merge(self, found: dict[tuple[Any, ...], FoundLine], line: FoundLine) -> None:
        key = line.signature()
        if key in found:
            seen = found[key]
            seen.goal = tuple(dict.fromkeys(seen.goal + line.goal))
            seen.impact = max(seen.impact, line.impact)
        else:
            found[key] = line

    def reason(self, line: FoundLine) -> str:
        """Why a line is too unlikely: its pieces, its mana or its condition."""
        horizon = self.horizon
        pieces = exact_curve(line.model.pieces_only(), horizon, on_the_play=self.on_the_play)[-1]
        groups = [g for g in line.groups]
        singles = sum(1 for g in groups if sum(self.deck.copies.get(c, 0) for c in g.cards()) == 1)
        if pieces < self.threshold:
            detail = f", dont {singles} à un seul exemplaire" if singles else ""
            return f"{len(groups)} pièce(s){detail} : {percent(pieces)} d'ici le tour {horizon}"
        if line.condition and line.method == "monteCarlo":
            return (f"condition « {line.condition['atLeast']} noms de terrains différents » : "
                    f"{percent(line.curve[-1])} d'ici le tour {horizon}")
        mana = cost_text(add_costs([g.alternatives[0].cost for g in groups] + [g.alternatives[0].then for g in groups]))
        return (f"mana : {mana} — {percent(line.curve[-1])} d'ici le tour {horizon}"
                f" (pièces réunies {percent(pieces)})")


# -- report -------------------------------------------------------------------------------------


def _group_dict(group: Group, deck: DeckView) -> dict[str, Any]:
    alternatives = [{"card": a.card, "copies": deck.copies.get(a.card, 0), "cost": cost_text(a.cost)}
                    for a in group.alternatives]
    return {"role": group.role, "label": " / ".join(group.cards()), "phase": group.phase, "land": group.land,
            "copies": sum(a["copies"] for a in alternatives), "alternatives": alternatives}


def _steps(line: FoundLine) -> list[dict[str, Any]]:
    """Ordered steps. `committed` (cards and mana spent so far) is the hook for later phases: the
    weight of an opponent's answer at a step is P(they have it) x what is committed before it.
    `reveals` (what the step tells the opponent) is left empty until that phase is built."""
    goal = " / ".join(line.goal)
    steps = []
    cards = mana = 0
    for group in sorted(line.groups, key=lambda g: g.phase != "setup"):
        alts = " / ".join(group.cards())
        if group.role != "inHand":
            cards += 1
            mana += min(cost_total(a.cost) + cost_total(a.then) for a in group.alternatives)
        steps.append({"phase": group.phase, "text": ROLE_TEXT.get(group.role, "{alts}").format(alts=alts, goal=goal),
                      "committed": {"cards": cards, "mana": mana}, "reveals": []})
    if line.condition:
        steps.append({"phase": "deploy", "text": f"Atteindre {line.condition['atLeast']} noms de terrains différents"
                                                 f" avec {goal} en jeu, puis faire arriver un terrain",
                      "committed": {"cards": cards, "mana": mana}, "reveals": []})
    return steps


def line_label(line: FoundLine) -> str:
    parts = [" / ".join(g.cards()) for g in sorted(line.groups, key=lambda g: g.phase != "setup")
             if g.role not in {"threat", "land", "inHand"}]
    goal = " / ".join(line.goal)
    return (" → ".join(parts) + f" → {goal}") if parts else goal


def line_dict(line: FoundLine, deck: DeckView, index: int) -> dict[str, Any]:
    setup = add_costs(a.cost for g in line.groups if g.phase == "setup" for a in g.alternatives[:1])
    deploy = add_costs([a.cost for g in line.groups if g.phase == "deploy" for a in g.alternatives[:1]]
                       + [a.then for g in line.groups for a in g.alternatives[:1]])
    mana = f"Déploiement : {cost_text(deploy)}"
    if cost_total(setup):
        mana = f"Préparation : {cost_text(setup)} · " + mana
    first = next((t for t, p in enumerate(line.curve, start=1) if p > 0), None)
    return {
        "id": f"line-{index}",
        "label": line_label(line),
        "goal": list(line.goal),
        "family": line.family,
        "impact": round(line.impact, 3),
        "steps": _steps(line),
        "pieces": [_group_dict(g, deck) for g in line.groups],
        "mana": {"setup": cost_text(setup), "deploy": cost_text(deploy), "text": mana},
        "curve": [round(p, 4) for p in line.curve],
        "earliestTurn": first,
        "score": round(line.score, 4),
        "method": line.method,
        "notes": line.notes,
        **({"reason": line.reason} if line.reason else {}),
    }


def run_lines(graph: Mapping[str, Any], side: str = "me", *, chains: Sequence[Mapping[str, Any]] | None = None,
              horizon: int = HORIZON, threshold: float = THRESHOLD, on_the_play: bool = True,
              samples: int = 2000) -> tuple[LineSearch, list[FoundLine], list[FoundLine]]:
    search = LineSearch(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                        on_the_play=on_the_play, samples=samples)
    if not search.cards:
        return search, [], []
    lines, pruned = search.run()
    return search, lines, pruned


def analyze_lines(graph: Mapping[str, Any] | None = None, side: str = "me", *,
                  chains: Sequence[Mapping[str, Any]] | None = None, horizon: int = HORIZON,
                  threshold: float = THRESHOLD, on_the_play: bool = True, samples: int = 2000,
                  found: tuple[LineSearch, list[FoundLine], list[FoundLine]] | None = None) -> dict[str, Any]:
    """The surviving lines of one side, the pruned ones with why, and the keep/mulligan profiles.

    `found`: a `run_lines` result to report instead of searching `graph` again.
    """
    from .hands import hand_profiles

    started = time.monotonic()
    if found is None:
        if graph is None:
            raise ValueError("analyze_lines needs a graph or a run_lines result")
        found = run_lines(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                          on_the_play=on_the_play, samples=samples)
    search, lines, pruned = found
    return {
        "side": search.side,
        "params": {"horizon": search.horizon, "threshold": search.threshold, "onThePlay": search.on_the_play},
        "lines": [line_dict(line, search.deck, i) for i, line in enumerate(lines, start=1)],
        "pruned": [line_dict(line, search.deck, i) for i, line in enumerate(pruned, start=1)],
        "expanded": search.expanded,
        "searchSeconds": round(search.seconds, 3),
        "profiles": hand_profiles(search, lines),
        "seconds": round(time.monotonic() - started + search.seconds, 3),
        "approximations": APPROXIMATIONS,
    }


def evaluate_hand(hand: Sequence[str], graph: Mapping[str, Any] | None = None, side: str = "me", *,
                  chains: Sequence[Mapping[str, Any]] | None = None, horizon: int = HORIZON,
                  threshold: float = THRESHOLD, on_the_play: bool = True, samples: int = 2000,
                  found: tuple[LineSearch, list[FoundLine]] | None = None) -> dict[str, Any]:
    """P(at least one line by turn T | this opening hand), per line and overall, with a keep verdict.

    Raises ValueError when the hand is not seven cards of the deck.
    """
    from .hands import HAND, HandEvaluator, verdict

    if len(hand) != HAND:
        raise ValueError(f"Une main de départ compte {HAND} cartes ({len(hand)} reçue(s)).")
    if found is None:
        if graph is None:
            raise ValueError("evaluate_hand needs a graph or a run_lines result")
        search, lines, _ = run_lines(graph, side, chains=chains, horizon=horizon, threshold=threshold,
                                     on_the_play=on_the_play, samples=samples)
    else:
        search, lines = found
    unknown = sorted({c for c in hand if c not in search.deck.copies})
    if unknown:
        raise ValueError("Cartes absentes du deck : " + ", ".join(unknown))
    if not lines:
        return {"hand": list(hand), "curve": [0.0] * search.horizon, "method": "exact", "lines": [], "best": None,
                "verdict": "mulligan", "baseline": None, "text": "Aucune ligne viable dans ce deck."}
    evaluator = HandEvaluator(search, lines[:8])
    result = evaluator.evaluate(hand)
    baseline = evaluator.baseline()
    per_line = [{"id": f"line-{i}", "label": line_label(line), "curve": curve}
                for i, (line, curve) in enumerate(zip(evaluator.lines, result["lines"], strict=True), start=1)]
    per_line.sort(key=lambda item: -sum(item["curve"]))
    decision = verdict(result["curve"], baseline)
    p, base = result["curve"][-1], baseline["mulligan6"][-1]
    return {
        **result,
        "lines": per_line,
        "best": per_line[0] if per_line and per_line[0]["curve"][-1] > 0 else None,
        "verdict": decision,
        "baseline": baseline,
        "text": f"{percent(p)} d'avoir une ligne d'ici le tour {search.horizon}, contre {percent(base)} après un"
                f" mulligan à 6 : {decision}.",
    }


APPROXIMATIONS = [
    "Les probabilités sont exactes (hypergéométrique multivariée) pour les pièces et le mana ; "
    "une condition de noms de terrains (Field of the Dead) est simulée par Monte Carlo.",
    "Un terrain arrivant engagé coûte son mana seulement si tous les terrains choisis arrivent engagés.",
    "Le mana rapide (Lotus Petal, rituels) est réparti au mieux entre le tour de préparation et le tour de déploiement.",
    "Delve : le cimetière est estimé à un objet par tour écoulé.",
    "Pas d'interaction adverse, pas de mulligan dans les courbes de ligne ; le mulligan à 6 n'apparaît que dans la base "
    "de comparaison des mains.",
]
