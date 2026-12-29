"""Nodes, edges and the pure builder of a two-deck effect graph.

Node types: card, ability, resource (per side and zone), event, condition,
permission and rule (the game rules that come from no card: the hand-size cap
and the land drop). Edge types: has, produces, consumes, moves, reads,
triggersOn, requires, enables, affects, targets, signals, plus three that
mark a line's resilience: protects (a permission that keeps spells from being
countered, or damage from landing), recurs (cards got back from the
graveyard) and copies (a permanent that becomes a copy of another; when it
does not enter, entering replacements such as counters do not apply). Every node and edge
carries its side ("me" or "opponent") and the provenance of the IR it came
from, so a user can check it against the card.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..own_subtypes import with_own_subtypes
from .game_pieces import paid_as_it_resolves, separate_modes, with_chapter_abilities
from .quantities import evaluate_quantity

SIDES = ("me", "opponent")
SCHEMA = "deepdeck-effect-graph/v1"

# Resources per side. `lands` has a distinct-names facet read by conditions.
RESOURCES = {
    "hand": "Hand",
    "library": "Library",
    "graveyard": "Graveyard",
    "exile": "Exile",
    "lands": "Lands in play",
    "creatures": "Creatures (clock)",
    "permanents": "Permanents",
    "artifacts": "Artifacts",
    "mana": "Mana",
    "life": "Life",
    "counters": "Counters",
    "stack": "Spells on the stack",
    "landDrops": "Extra land drops",
    "turns": "Extra turns",
    "win": "Wins the game",
    "sideboard": "Cards outside the game",
}
WIN_RESOURCES = {"creatures", "win"}
"""Producing these for a side advances its clock."""
OPPONENT_WIN_RESOURCES = {"life"}
"""Targeting these on the other side advances a clock (damage, life loss)."""


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def resource_id(side: str, name: str) -> str:
    return f"res:{side}:{name}"


class GraphBuilder:
    """Accumulates nodes and edges, de-duplicated by id."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.edges: list[dict[str, Any]] = []
        self.unmapped: list[dict[str, Any]] = []
        self.cards: dict[str, dict[str, Any]] = {}

    def node(self, node_id: str, kind: str, label: str, side: str, **extra: Any) -> str:
        if node_id not in self.nodes:
            self.nodes[node_id] = {"id": node_id, "type": kind, "label": label, "side": side, **extra}
        return node_id

    def resource(self, side: str, name: str) -> str:
        return self.node(resource_id(side, name), "resource", RESOURCES[name], side, resource=name)

    def edge(
        self,
        kind: str,
        source: str,
        target: str,
        side: str,
        provenance: Mapping[str, Any],
        **extra: Any,
    ) -> dict[str, Any]:
        item = {
            "id": f"e{len(self.edges)}",
            "type": kind,
            "from": source,
            "to": target,
            "side": side,
            "provenance": dict(provenance),
            **{k: v for k, v in extra.items() if v is not None},
        }
        self.edges.append(item)
        return item

    def missing(self, side: str, provenance: Mapping[str, Any], kind: str) -> None:
        self.unmapped.append({"side": side, "kind": kind, **provenance})

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": SCHEMA,
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
            "unmapped": self.unmapped,
            "cards": list(self.cards.values()),
        }


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition", card)
    return definition if isinstance(definition, Mapping) else card


def _main_deck(deck: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        with_chapter_abilities(paid_as_it_resolves(separate_modes(with_own_subtypes(_definition(c)))))
        for c in deck
        if not c.get("isSideboard") and str(c.get("section", "main")) not in {"sideboard", "considering"}
    ]


def _add_rules_level(builder: GraphBuilder, side: str) -> None:
    """Game rules no card states: draw step, land drop, cleanup discard to seven."""
    rules = {
        "manaPool": "Mana empties at each step",
        "drawStep": "Draw step",
        "landDrop": "One land per turn",
        "handSizeCap": "Maximum hand size of 7",
    }
    for key, label in rules.items():
        builder.node(f"rule:{side}:{key}", "rule", label, side, rule=key)
    origin = {"card": None, "ability": None, "path": "rules of the game"}
    hand, lands, graveyard = (builder.resource(side, n) for n in ("hand", "lands", "graveyard"))
    library = builder.resource(side, "library")
    builder.edge("consumes", library, f"rule:{side}:drawStep", side, origin, quantity={"kind": "integer", "value": 1})
    builder.edge("produces", f"rule:{side}:drawStep", hand, side, origin, quantity={"kind": "integer", "value": 1})
    builder.edge(
        "moves", hand, lands, side, origin, via=f"rule:{side}:landDrop",
        filter={"kind": "cardTypeContains", "value": "Land"}, quantity={"kind": "integer", "value": 1},
    )
    builder.edge(
        "moves", hand, graveyard, side, origin, via=f"rule:{side}:handSizeCap",
        quantity={"kind": "excessOver", "value": 7},
    )
    # Resources that announce events abilities trigger on.
    builder.node(f"event:{side}:landEnters", "event", "A land enters", side, event="landEnters")
    builder.node(f"event:{side}:creatureEnters", "event", "A creature enters", side, event="creatureEnters")
    builder.node(f"event:{side}:spellCast", "event", "A spell is cast", side, event="spellCast")
    builder.edge("signals", lands, f"event:{side}:landEnters", side, origin)
    builder.edge("affects", f"rule:{side}:manaPool", builder.resource(side, "mana"), side, origin)
    builder.edge("signals", builder.resource(side, "creatures"), f"event:{side}:creatureEnters", side, origin)
    builder.edge("signals", builder.resource(side, "stack"), f"event:{side}:spellCast", side, origin)


def build_effect_graph(
    deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    """Pure function: two compiled decklists (with Engine `rules`) to a JSON graph.

    `deck_a` is side "me", `deck_b` side "opponent". Quantities on produce
    edges are also evaluated against their side's decklist (`expected`).
    """
    from .cast_profile import cast_profile
    from .walker import walk_card

    builder = GraphBuilder()
    libraries: dict[str, list[Mapping[str, Any]]] = {}
    for side, deck in zip(SIDES, (deck_a, deck_b), strict=True):
        main = _main_deck(deck)
        libraries[side] = main
        if not main:
            continue
        _add_rules_level(builder, side)
        seen: set[str] = set()
        for definition in main:
            name = str(definition.get("name", ""))
            if name in seen:
                builder.cards[f"{side}:{name}"]["copies"] += 1
                continue
            seen.add(name)
            builder.cards[f"{side}:{name}"] = {
                "side": side, "name": name, "copies": 1,
                "typeLine": definition.get("typeLine"), "manaCost": definition.get("manaCost"),
                "power": definition.get("power"), "profile": cast_profile(definition),
            }
            walk_card(builder, side, definition)
    for edge in builder.edges:
        quantity = edge.get("quantity")
        if quantity is not None and edge["side"] in libraries:
            expected = evaluate_quantity(quantity, libraries[edge["side"]])
            if expected is not None:
                edge["expected"] = round(expected, 3)
    for card in builder.cards.values():
        key = f"{card['side']}:{card['name']}"
        problems = [u for u in builder.unmapped if f"{u['side']}:{u['card']}" == key]
        node = builder.nodes.get(f"card:{key}", {})
        card["status"] = (
            "noRules" if node.get("noRules") else "unmapped" if problems else "mapped"
        )
    graph = builder.to_dict()
    _add_cast_layer(builder, graph)
    return builder.to_dict()


def _add_cast_layer(builder: GraphBuilder, graph: dict[str, Any]) -> None:
    """A cast node per card, fed by one route node per way to deploy it."""
    from .routes import find_routes

    for key, routes in find_routes(graph).items():
        side, name = key.split(":", 1)
        cast = builder.node(f"cast:{key}", "cast", f"{name} · in play / resolved", side, card=name)
        origin = {"card": name, "ability": None, "path": "manaCost"}
        builder.edge("has", f"card:{key}", cast, side, origin)
        for i, route in enumerate(routes):
            route_id = f"route:{key}:{i}"
            builder.node(route_id, "route", route["label"], side, **{k: v for k, v in route.items() if k not in {"label", "side"}})
            builder.nodes[route_id]["id"] = route_id
            builder.edge("resolves", route_id, cast, side, (route.get("provenance") or [origin])[0])
            if route.get("enabler"):
                builder.edge("enables", f"card:{side}:{route['enabler']}", route_id, side,
                             (route.get("provenance") or [origin])[0])
