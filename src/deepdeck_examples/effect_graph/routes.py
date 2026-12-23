"""Cast layer: every way a card can reach the battlefield or resolve.

A route is the card's own cost (hard cast, alternative cost, delve) or a path
found elsewhere in the same side's graph: reanimation (graveyard -> battlefield)
with the ways to bin the card first (a search to the graveyard, a discard
outlet), "put from hand onto the battlefield" (Show and Tell, Sneak Attack) and
casting permissions (Aluren). Every route keeps the edges it rests on.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .cast_profile import matches, parse_cost

ZERO = {"generic": 0, "pips": {}, "total": 0}
PLAY_RESOURCES = {"creatures", "permanents", "artifacts"}


def _add(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    pips = dict(a["pips"])
    for color, n in b["pips"].items():
        pips[color] = pips.get(color, 0) + n
    generic = a["generic"] + b["generic"]
    return {"generic": generic, "pips": pips, "total": generic + sum(pips.values())}


def _ref(edge: Mapping[str, Any]) -> dict[str, Any]:
    return {"edge": edge.get("id"), "type": edge.get("type"), **(edge.get("provenance") or {})}


class RouteFinder:
    def __init__(self, graph: Mapping[str, Any]) -> None:
        self.nodes = {n["id"]: n for n in graph["nodes"]}
        self.cards = {(c["side"], c["name"]): c for c in graph["cards"]}
        self.edges = graph["edges"]

    def resource(self, node_id: str) -> tuple[str, str]:
        node = self.nodes.get(node_id, {})
        return str(node.get("side", "")), str(node.get("resource", ""))

    def ability(self, ability_id: str) -> Mapping[str, Any]:
        node: Mapping[str, Any] = self.nodes.get(ability_id, {})
        return node

    def enabler_cost(self, ability_id: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """(mana on the deploy turn, setup: the enabler permanent cast earlier or None)."""
        ability = self.ability(ability_id)
        card = self.cards.get((str(ability.get("side")), str(ability.get("card"))), {})
        cost = card.get("profile", {}).get("cost", ZERO)
        if ability.get("abilityType") == "spellAbility" or ability.get("ownEntry"):
            return cost, None  # a permanent's own enter trigger happens on the turn it is cast
        activation = ZERO
        for edge in self.edges:
            if edge["type"] == "consumes" and edge["to"] == ability_id and edge.get("manaCost"):
                activation = _add(activation, parse_cost(edge["manaCost"]))
        return activation, {"card": card.get("name"), "mana": cost}

    def binners(self, side: str) -> list[dict[str, Any]]:
        """Ways to put a chosen card of mine into my graveyard."""
        found: dict[str, dict[str, Any]] = {}
        for edge in self.edges:
            if edge["type"] != "moves" or edge["side"] != side or not str(edge.get("via", "")).startswith("ability:"):
                continue
            (s_from, r_from), (s_to, r_to) = self.resource(edge["from"]), self.resource(edge["to"])
            if s_from != side or s_to != side or r_to != "graveyard":
                continue
            kind = "search" if r_from == "library" and edge.get("chosen") else "outlet" if r_from == "hand" else None
            if kind is None:
                continue
            ability = self.ability(edge["via"])
            name = str(ability.get("card"))
            mana, setup = self.enabler_cost(edge["via"])
            if setup is not None:
                mana = _add(mana, setup["mana"])
            item = {"card": name, "kind": kind, "mana": mana, "filter": edge.get("filter"), "provenance": [_ref(edge)]}
            if name not in found or mana["total"] < found[name]["mana"]["total"]:
                found[name] = item
        return sorted(found.values(), key=lambda b: (b["mana"]["total"], b["card"]))

    def routes(self, side: str, name: str) -> list[dict[str, Any]]:
        card = self.cards[(side, name)]
        profile = card["profile"]
        definition = {"name": name, "typeLine": card.get("typeLine") or "", "manaCost": card.get("manaCost")}
        result: list[dict[str, Any]] = []
        if profile["isLand"]:
            return [{
                "routeKind": "landDrop", "label": "Play the land", "start": "hand", "deploy": ZERO,
                "pieces": [], "tags": ["landDrop"], "card": name, "side": side,
            }]
        result.append({
            "routeKind": "hardCast", "label": "Cast normally", "start": "hand", "deploy": profile["cost"],
            "pieces": [], "timing": profile["timing"], "tags": [f"spell:{name}"],
        })
        if profile.get("delve"):
            result.append({
                "routeKind": "delve", "label": "Cast with delve", "start": "hand", "deploy": profile["cost"],
                "pieces": [], "delve": True, "timing": profile["timing"], "tags": [f"spell:{name}", "zone:graveyard"],
            })
        for alt in profile["alternativeCosts"]:
            extra = []
            if alt.get("exileFromHand"):
                extra.append("exiler une carte")
            if alt.get("returnLand"):
                extra.append("return a land")
            if alt.get("life"):
                extra.append(f"{alt['life']} PV")
            result.append({
                "routeKind": "alternativeCost", "label": "Alternative cost: " + (", ".join(extra) or "free"),
                "start": "hand", "deploy": alt["mana"], "pieces": [], "pitch": alt.get("exileFromHand"),
                "returnLand": alt.get("returnLand"), "life": alt.get("life", 0), "condition": alt.get("condition"),
                "timing": profile["timing"], "tags": [f"spell:{name}"],
            })
        if profile["permanent"]:
            result += self.cheat_routes(side, name, definition)
        for route in result:
            route["card"] = name
            route["side"] = side
        return result

    def cheat_routes(self, side: str, name: str, definition: Mapping[str, Any]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        binners = self.binners(side)
        seen: set[tuple[str, str]] = set()
        for edge in self.edges:
            if edge["type"] != "moves" or edge["side"] != side or not str(edge.get("via", "")).startswith("ability:"):
                continue
            (s_from, r_from), (s_to, r_to) = self.resource(edge["from"]), self.resource(edge["to"])
            if s_to != side or r_to not in PLAY_RESOURCES or s_from != side:
                continue
            if r_from not in {"graveyard", "hand"} or not matches(definition, edge.get("filter")):
                continue
            ability = self.ability(edge["via"])
            enabler = str(ability.get("card"))
            if enabler == name or (enabler, r_from) in seen:
                continue
            seen.add((enabler, r_from))
            mana, setup = self.enabler_cost(edge["via"])
            haste = bool(self.cards.get((side, enabler), {}).get("profile", {}).get("grantsHaste"))
            route: dict[str, Any] = {
                "enabler": enabler, "deploy": mana, "pieces": [enabler], "setup": setup,
                "provenance": [_ref(edge)], "haste": haste,
            }
            if r_from == "graveyard":
                usable = [b for b in binners if matches(definition, b.get("filter")) and b["card"] != name]
                route.update(routeKind="reanimation", label=f"Reanimate with {enabler}", start="graveyard",
                             binners=usable, tags=["zone:graveyard", f"spell:{enabler}"])
            else:
                route.update(routeKind="fromHand", label=f"Mettre en jeu depuis la main avec {enabler}", start="hand",
                             tags=[f"spell:{enabler}"])
            result.append(route)
        for node in self.nodes.values():
            # Only a "cast without paying" permission is a route (Aluren); the other permissions with a
            # filter (enter-trigger stoppers, can't-be-countered, ward) protect or hose, they cast nothing.
            if node["type"] != "permission" or node["side"] != side or not node.get("filter") \
                    or not node.get("casts") or not node.get("free"):
                continue
            if not matches(definition, node["filter"]):
                continue
            source = next((e["from"] for e in self.edges if e["type"] == "enables" and e["to"] == node["id"]), None)
            if source is None:
                continue
            enabler = str(self.ability(source).get("card"))
            if enabler == name:
                continue
            _, setup = self.enabler_cost(source)
            result.append({
                "routeKind": "permission", "label": f"Cast for free thanks to {enabler}", "enabler": enabler,
                "start": "hand", "deploy": ZERO, "pieces": [enabler], "setup": setup, "tags": [f"spell:{enabler}"],
            })
        return result


def find_routes(graph: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """`side:name` -> routes, for every card of both sides."""
    finder = RouteFinder(graph)
    return {f"{side}:{name}": finder.routes(side, name) for side, name in finder.cards}
