"""Analyses over an effect graph: synergies, chains, anti-synergies, interactions.

- A synergy is a same-side path producer -> resource -> reader or consumer
  (directly, through a condition, or through an event the resource signals).
- A chain follows such links for up to MAX_HOPS abilities and ends where a
  side's clock advances (creatures for it, damage or life loss to the other).
- An anti-synergy is a same-side consumer of a resource another card reads.
- An interaction is a cross-side edge: one side targets (or takes from) a
  resource the other side's abilities read, consume or move.

Every item keeps the provenance of the edges it rests on, and a French label.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from .cast_report import CastLayer
from .castability import SAMPLES
from .graph import OPPONENT_WIN_RESOURCES, WIN_RESOURCES

MAX_HOPS = 5
MAX_CHAINS = 40
MAX_FOUND = 20000
QUIET = {"mana", "library"}
"""Resources too common to make a chain or an anti-synergy interesting."""
RELATION_LABELS = {
    "consumes": "consumes",
    "reads": "reads",
    "moves": "moves",
    "condition": "condition",
    "trigger": "trigger",
}


class GraphIndex:
    def __init__(self, graph: Mapping[str, Any]) -> None:
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.outputs: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        self.inputs: dict[str, list[tuple[str, str, dict[str, Any]]]] = defaultdict(list)
        self.targets: list[dict[str, Any]] = []
        self.takes: list[dict[str, Any]] = []
        requires: dict[str, list[str]] = defaultdict(list)
        triggers: dict[str, list[str]] = defaultdict(list)
        signals: dict[str, list[str]] = defaultdict(list)
        condition_reads: list[dict[str, Any]] = []
        for edge in graph["edges"]:
            kind, source, target = edge["type"], edge["from"], edge["to"]
            if kind == "produces":
                self.outputs[source].append((target, edge))
            elif kind == "moves":
                via = edge.get("via", "")
                if via.endswith(":handSizeCap"):
                    continue  # a discard to the cap is a loss, not a plan
                self.outputs[via].append((target, edge))
                self.inputs[source].append((via, "moves", edge))
                if self.nodes.get(source, {}).get("side") != self.nodes.get(via, {}).get("side"):
                    self.takes.append(edge)
            elif kind in {"consumes", "reads"}:
                if self.nodes.get(target, {}).get("type") == "condition":
                    condition_reads.append(edge)
                else:
                    self.inputs[source].append((target, kind, edge))
            elif kind == "requires":
                requires[source].append(target)
            elif kind == "triggersOn":
                triggers[source].append(target)
            elif kind == "signals":
                signals[source].append(target)
            elif kind == "targets":
                self.targets.append(edge)
        for edge in condition_reads:
            for ability in requires[edge["to"]]:
                self.inputs[edge["from"]].append((ability, "condition", edge))
        for resource, events in signals.items():
            for event in events:
                for ability in triggers[event]:
                    edge = {"type": "triggersOn", "from": event, "to": ability, "provenance": {}}
                    self.inputs[resource].append((ability, "trigger", edge))

    def card(self, node_id: str) -> str | None:
        node = self.nodes.get(node_id, {})
        return node.get("card") if node.get("type") == "ability" else None

    def label(self, node_id: str) -> str:
        return str(self.nodes.get(node_id, {}).get("label", node_id))

    def side(self, node_id: str) -> str:
        return str(self.nodes.get(node_id, {}).get("side", ""))

    def resource(self, node_id: str) -> str:
        return str(self.nodes.get(node_id, {}).get("resource", ""))

    def puts_into_play(self, ability: str) -> float:
        """1 for cheating cards into play from another zone, 0.5 for another clock source."""
        side = self.side(ability)
        outputs = self.outputs.get(ability, [])
        if any(e["type"] == "moves" and self.resource(t) in WIN_RESOURCES and self.side(t) == side for t, e in outputs):
            return 1.0
        return 0.5 if self.wins(ability) else 0.0

    def wins(self, ability: str) -> bool:
        side = self.side(ability)
        for target, edge in self.outputs.get(ability, []):
            if self.resource(target) in WIN_RESOURCES and self.side(target) == side and edge["type"] in {"produces", "moves"}:
                return True
        return any(
            e["from"] == ability and self.resource(e["to"]) in OPPONENT_WIN_RESOURCES
            for e in self.targets
        )


def _edge_ref(edge: Mapping[str, Any]) -> dict[str, Any]:
    return {"edge": edge.get("id"), "type": edge.get("type"), **(edge.get("provenance") or {})}


def synergies(index: GraphIndex) -> list[dict[str, Any]]:
    result = []
    for ability, outputs in index.outputs.items():
        card = index.card(ability)
        if card is None:
            continue
        for resource, produced in outputs:
            for reader, relation, edge in index.inputs.get(resource, []):
                other = index.card(reader)
                if other is None or other == card or index.side(reader) != index.side(ability):
                    continue
                result.append(
                    {
                        "side": index.side(ability),
                        "from": ability,
                        "to": reader,
                        "resource": resource,
                        "relation": relation,
                        "cards": [card, other],
                        "text": f"{card} → {index.label(resource)} → {other} ({RELATION_LABELS[relation]})",
                        "provenance": [_edge_ref(produced), _edge_ref(edge)],
                        "weight": (0.1 if index.resource(resource) in QUIET else 1.0)
                        * (1.2 if relation in {"condition", "trigger"} else 1.0)
                        + index.puts_into_play(reader),
                    }
                )
    return result


def chains(index: GraphIndex) -> list[dict[str, Any]]:
    """Paths of abilities, same side, ending where that side's clock advances."""
    found: dict[tuple[str, ...], dict[str, Any]] = {}

    def walk(path: list[str], steps: list[dict[str, Any]]) -> None:
        current = path[-1]
        cards = [c for c in (index.card(a) for a in path) if c]
        if len(path) > 1 and index.wins(current) and len(set(cards)) >= 2:
            key = tuple(cards)
            if key not in found or len(found[key]["steps"]) > len(steps):
                found[key] = {
                    "side": index.side(path[0]),
                    "cards": list(key),
                    "abilities": list(path),
                    "steps": list(steps),
                    # Same shape as the other analysis items, which the UI lists alike.
                    "provenance": _unique_refs(ref for s in steps for ref in s["provenance"]),
                    "text": " → ".join(
                        [index.label(path[0])]
                        + [f"{index.label(s['resource'])} → {index.label(s['to'])}" for s in steps]
                    ),
                }
            return
        if len(path) > MAX_HOPS or len(found) >= MAX_FOUND:
            return
        for resource, produced in index.outputs.get(current, []):
            if index.resource(resource) in QUIET:
                continue
            for reader, relation, edge in index.inputs.get(resource, []):
                if index.card(reader) in cards or index.side(reader) != index.side(current):
                    continue
                step = {"resource": resource, "to": reader, "relation": relation,
                        "provenance": [_edge_ref(produced), _edge_ref(edge)]}
                walk([*path, reader], [*steps, step])

    for ability in list(index.outputs):
        if index.card(ability) is not None:
            walk([ability], [])
    return _diverse(sorted(found.values(), key=lambda c: (-len(c["cards"]), len(c["steps"]), c["text"])))


def _unique_refs(refs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[Any, dict[str, Any]] = {}
    for ref in refs:
        seen.setdefault(ref.get("edge"), ref)
    return list(seen.values())


def _diverse(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Greedy pick per side: long chains first, but each reused card costs."""
    picked: list[dict[str, Any]] = []
    for side in sorted({c["side"] for c in candidates}):
        pool = [c for c in candidates if c["side"] == side]
        uses: dict[str, int] = defaultdict(int)
        for _ in range(min(len(pool), MAX_CHAINS // 2)):
            best = max(pool, key=lambda c: len(c["cards"]) - 0.75 * sum(uses[x] for x in c["cards"]))
            pool.remove(best)
            picked.append(best)
            for card in best["cards"]:
                uses[card] += 1
    return picked


def _merge(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One item per text; the provenance of duplicates is kept on the first."""
    merged: dict[str, dict[str, Any]] = {}
    for item in items:
        if item["text"] in merged:
            seen = merged[item["text"]]["provenance"]
            seen.extend(p for p in item["provenance"] if p not in seen)
        else:
            merged[item["text"]] = item
    return list(merged.values())


def anti_synergies(index: GraphIndex) -> list[dict[str, Any]]:
    result = []
    for resource, uses in index.inputs.items():
        if index.resource(resource) in QUIET:
            continue
        takers = [(a, e) for a, rel, e in uses if rel in {"consumes", "moves"} and index.card(a)]
        readers = [(a, rel, e) for a, rel, e in uses if rel in {"reads", "condition"} and index.card(a)]
        for taker, taken in takers:
            for reader, _relation, read in readers:
                if index.card(taker) == index.card(reader) or index.side(taker) != index.side(reader):
                    continue
                result.append(
                    {
                        "side": index.side(taker),
                        "consumer": taker,
                        "reader": reader,
                        "resource": resource,
                        "cards": [index.card(taker), index.card(reader)],
                        "text": f"{index.card(taker)} empties {index.label(resource)}, which {index.card(reader)} reads",
                        "provenance": [_edge_ref(taken), _edge_ref(read)],
                    }
                )
    return result


def interactions(index: GraphIndex, chain_cards: Mapping[str, set[str]]) -> list[dict[str, Any]]:
    """Cross-side edges: one side targets or takes a resource the other side uses."""
    result = []
    for edge, verb in [*((e, "targets") for e in index.targets), *((e, "takes from") for e in index.takes)]:
        actor = edge["from"] if edge["type"] == "targets" else edge.get("via", "")
        resource = edge["to"] if edge["type"] == "targets" else edge["from"]
        side, victim = index.side(actor), index.side(resource)
        if not index.card(actor) or side == victim:
            continue
        threatened = sorted(
            {
                str(index.card(a))
                for a, _, _ in index.inputs.get(resource, [])
                if index.card(a) and index.side(a) == victim
            }
            | {
                str(index.card(a))
                for a, outs in index.outputs.items()
                if index.card(a) and index.side(a) == victim and any(r == resource for r, _ in outs)
            }
        )
        in_plan = sorted(set(threatened) & chain_cards.get(victim, set()))
        result.append(
            {
                "side": side,
                "actor": actor,
                "resource": resource,
                "card": index.card(actor),
                "threatened": threatened,
                "threatensPlan": in_plan,
                "text": f"{index.card(actor)} {verb} {index.label(resource)} ({victim})"
                + (f": threatens {', '.join(threatened[:4])}" if threatened else ""),
                "provenance": [_edge_ref(edge)],
            }
        )
    return sorted(result, key=lambda i: (-len(i["threatensPlan"]), -len(i["threatened"]), i["text"]))


def coverage(graph: Mapping[str, Any]) -> dict[str, Any]:
    by_side: dict[str, dict[str, Any]] = {}
    for card in graph["cards"]:
        stats = by_side.setdefault(card["side"], {"cards": 0, "mapped": 0, "unmapped": 0, "noRules": []})
        stats["cards"] += 1
        if card["status"] == "mapped":
            stats["mapped"] += 1
        elif card["status"] == "unmapped":
            stats["unmapped"] += 1
        else:
            stats["noRules"].append(card["name"])
    kinds: dict[str, int] = defaultdict(int)
    for item in graph["unmapped"]:
        kinds[item["kind"]] += 1
    return {"bySide": by_side, "unmappedKinds": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}


def analyze_effect_graph(graph: Mapping[str, Any], *, limit: int = 30, samples: int = SAMPLES) -> dict[str, Any]:
    """Synergies, chains, anti-synergies, interactions and coverage of a graph."""
    index = GraphIndex(graph)
    found_chains = chains(index)
    chain_cards: dict[str, set[str]] = defaultdict(set)
    for chain in found_chains:
        chain_cards[chain["side"]].update(chain["cards"])
    pairs = _merge(synergies(index))
    for item in pairs:
        if set(item["cards"]) <= chain_cards[item["side"]]:
            item["weight"] += 2.0
    pairs.sort(key=lambda s: (-s["weight"], s["text"]))
    found_interactions = _merge(interactions(index, chain_cards))
    anti = _merge(anti_synergies(index))
    cast = CastLayer(graph, samples=samples)
    for chain in found_chains:
        turns = [cast.card(f"{chain['side']}:{c}")["turn80"] for c in chain["cards"]]
        chain["achievableTurn"] = None if any(t is None for t in turns) else max(turns)
    layer = cast.report({"allInteractions": found_interactions})
    weights = {(c["card"], c["side"], c["interaction"]): c for c in layer["routeCuts"]}
    for item in found_interactions:
        cut = weights.get((item["card"], item["side"], item["text"]))
        if cut is not None:
            item["routeCut"] = {k: cut[k] for k in ("mode", "weight", "text", "effects")}
            item["weight"] = cut["weight"]
    found_interactions.sort(key=lambda i: (-i.get("weight", 0), -len(i["threatensPlan"]), i["text"]))
    return {
        "castLayer": layer,
        "synergies": pairs[:limit],
        "synergyCount": len(pairs),
        "chains": found_chains,
        "antiSynergies": anti[:limit],
        "antiSynergyCount": len(anti),
        "interactions": found_interactions[:limit],
        "interactionCount": len(found_interactions),
        "coverage": coverage(graph),
    }
