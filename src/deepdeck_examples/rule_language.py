"""Agent rules written in the Engine's canonical card language.

Users describe how their deck plays; an LLM writes that as *card roles*:
which cards matter (a card filter), when (a game condition) and how much
each zone is worth for them (an equity bonus per zone). Filters, numbers and
conditions use the exact JSON shapes the Engine's Oracle parser emits, so a
condition can be compiled from Oracle English ("if you control Delver of
Secrets") with `POST /oracle/rules` and pasted here.

Only a bounded subset is evaluated, on the agent's own observation, so a
rule can never read hidden information. Anything outside the subset is
rejected when the rule is saved, never silently ignored during a game.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from deepdeck_agent import Card, Game

from .strategic_graph import mana_value

ZONES = ("hand", "library", "graveyard", "battlefield", "exile")
VALUE_ZONES = ("hand", "top", "graveyard", "battlefield", "cast")
"""`cast` adjusts the equity of casting the card now (cast_scorer.py)."""
CONVERTER_KINDS = ("noMaxHandSize", "landsToBattlefield", "landfallTokens", "discardPayoff")
"""Resource conversions a role can declare for cards the text detector misses (equity.py)."""
OPERATORS: dict[str, Callable[[float, float], bool]] = {
    ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}
CARD_FILTERS = frozenset(
    {
        "and",
        "or",
        "not",
        "any",
        "cardTypeContains",
        "subtypeContains",
        "typeLineContains",
        "nameEquals",
        "isLegendary",
        "compare",
    }
)
CARD_NUMBERS = frozenset({"manaValueOf", "powerOf", "toughnessOf", "integer"})
GAME_NUMBERS = frozenset(
    {"countCards", "countPermanents", "countDistinctCardTypes", "lifeTotal", "integer", "add"}
)
CONDITIONS = frozenset({"and", "or", "not", "compare", "always"})
PLAYERS = frozenset({"controllerOf", "ownerOf", "you", "opponentsOf", "opponent", "eachPlayer"})
CARD_TYPES = (
    "Artifact",
    "Battle",
    "Creature",
    "Enchantment",
    "Instant",
    "Kindred",
    "Land",
    "Planeswalker",
    "Sorcery",
)
MAX_DEPTH = 8
MAX_ROLES = 32
ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


# -- validation --------------------------------------------------------------


def _kind(value: Any, where: str) -> str:
    if not isinstance(value, Mapping) or not isinstance(value.get("kind"), str):
        raise ValueError(f"{where} must be an object with a kind.")
    return str(value["kind"])


def validate_card_filter(value: Any, where: str = "card", depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise ValueError(f"{where} is nested too deeply.")
    kind = _kind(value, where)
    if kind not in CARD_FILTERS:
        raise ValueError(f"{where}: unsupported card filter {kind!r}.")
    if kind in {"and", "or"}:
        operands = value.get("operands")
        if not isinstance(operands, list) or not 1 <= len(operands) <= 12:
            raise ValueError(f"{where}: {kind} needs 1-12 operands.")
        for item in operands:
            validate_card_filter(item, where, depth + 1)
    elif kind == "not":
        validate_card_filter(value.get("operand"), where, depth + 1)
    elif kind in {"cardTypeContains", "subtypeContains", "typeLineContains", "nameEquals"}:
        text = value.get("value")
        if not isinstance(text, str) or not 0 < len(text) <= 120:
            raise ValueError(f"{where}: {kind} needs a short text value.")
    elif kind == "compare":
        _validate_compare(value, where, CARD_NUMBERS, depth)


def validate_condition(value: Any, where: str = "when", depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise ValueError(f"{where} is nested too deeply.")
    kind = _kind(value, where)
    if kind not in CONDITIONS:
        raise ValueError(f"{where}: unsupported condition {kind!r}.")
    if kind in {"and", "or"}:
        operands = value.get("operands")
        if not isinstance(operands, list) or not 1 <= len(operands) <= 12:
            raise ValueError(f"{where}: {kind} needs 1-12 operands.")
        for item in operands:
            validate_condition(item, where, depth + 1)
    elif kind == "not":
        validate_condition(value.get("operand"), where, depth + 1)
    elif kind == "compare":
        _validate_compare(value, where, GAME_NUMBERS, depth)


def _validate_compare(
    value: Mapping[str, Any], where: str, numbers: frozenset[str], depth: int
) -> None:
    if value.get("operator") not in OPERATORS:
        raise ValueError(f"{where}: compare needs an operator among {', '.join(OPERATORS)}.")
    for side in ("left", "right"):
        _validate_number(value.get(side), where, numbers, depth + 1)


def _validate_number(value: Any, where: str, numbers: frozenset[str], depth: int) -> None:
    if depth > MAX_DEPTH:
        raise ValueError(f"{where} is nested too deeply.")
    kind = _kind(value, where)
    if kind not in numbers:
        raise ValueError(f"{where}: unsupported number {kind!r}.")
    if kind == "integer" and not isinstance(value.get("value"), int):
        raise ValueError(f"{where}: integer needs a whole value.")
    if kind == "add":
        operands = value.get("operands")
        if not isinstance(operands, list) or not 1 <= len(operands) <= 6:
            raise ValueError(f"{where}: add needs 1-6 operands.")
        for item in operands:
            _validate_number(item, where, numbers, depth + 1)
    if kind in {"countCards", "countDistinctCardTypes"}:
        zone = value.get("zone")
        if _kind(zone, where) not in ZONES:
            raise ValueError(f"{where}: zone must be one of {', '.join(ZONES)}.")
        _validate_player(zone.get("player"), where)
    if kind == "lifeTotal":
        _validate_player(value.get("player"), where)
    if kind in {"countCards", "countPermanents"} and "where" in value:
        validate_card_filter(value["where"], where, depth + 1)


def _validate_player(value: Any, where: str) -> None:
    if value is not None and _kind(value, where) not in PLAYERS:
        raise ValueError(f"{where}: unsupported player {value.get('kind')!r}.")


def normalize_card_roles(raw: Any) -> list[dict[str, Any]]:
    """Validate the card roles of a strategy graph; raise ValueError on anything unknown."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_ROLES:
        raise ValueError(f"cardRoles must contain at most {MAX_ROLES} roles.")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or set(item) - {
            "id",
            "name",
            "enabled",
            "card",
            "when",
            "zoneValue",
            "converts",
        }:
            raise ValueError(
                "Card roles use only id, name, enabled, card, when, zoneValue and converts."
            )
        key = item.get("id")
        if not isinstance(key, str) or not ID.fullmatch(key) or key in seen:
            raise ValueError("Card role ids are unique, 1-64 letters, digits, - or _.")
        seen.add(key)
        name = item.get("name", key)
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 100:
            raise ValueError("Card role names need 1-100 characters.")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("Card role enabled must be a boolean.")
        validate_card_filter(item.get("card"), f"cardRoles.{key}.card")
        when = item.get("when", {"kind": "always"})
        validate_condition(when, f"cardRoles.{key}.when")
        converts = item.get("converts", [])
        if not isinstance(converts, list) or set(converts) - set(CONVERTER_KINDS):
            raise ValueError(f"cardRoles.{key}.converts lists {', '.join(CONVERTER_KINDS)}.")
        zones = item.get("zoneValue", {} if converts else None)
        if not isinstance(zones, dict) or not (zones or converts) or set(zones) - set(VALUE_ZONES):
            raise ValueError(f"cardRoles.{key}.zoneValue maps {', '.join(VALUE_ZONES)} to bonuses.")
        clean_zones: dict[str, float] = {}
        for zone, bonus in zones.items():
            if (
                isinstance(bonus, bool)
                or not isinstance(bonus, (int, float))
                or not -1 <= bonus <= 1
            ):
                raise ValueError(f"cardRoles.{key}.zoneValue.{zone} must be between -1 and 1.")
            clean_zones[zone] = float(bonus)
        role = {
            "id": key,
            "name": name.strip(),
            "enabled": enabled,
            "card": item["card"],
            "when": when,
            "zoneValue": clean_zones,
        }
        if converts:
            role["converts"] = sorted(set(converts))
        result.append(role)
    return result


# -- evaluation --------------------------------------------------------------


def _field(card: Card | Mapping[str, Any], key: str) -> Any:
    if isinstance(card, Card):
        definition = card.raw.get("definition", card.raw)
    else:
        definition = card.get("definition", card)
    if isinstance(definition, Mapping) and key in definition:
        return definition[key]
    raw = card.raw if isinstance(card, Card) else card
    return raw.get(key)


def _type_line(card: Card | Mapping[str, Any]) -> str:
    return card.type_line if isinstance(card, Card) else str(_field(card, "typeLine") or "")


def _name(card: Card | Mapping[str, Any]) -> str:
    return card.name if isinstance(card, Card) else str(_field(card, "name") or "")


def _stat(card: Card | Mapping[str, Any], key: str) -> int:
    if isinstance(card, Card):
        return card.power if key == "power" else card.toughness
    try:
        return int(str(_field(card, key) or 0))
    except ValueError:
        return 0


def matches_card(card: Card | Mapping[str, Any], expression: Mapping[str, Any]) -> bool:
    kind = expression["kind"]
    if kind == "any":
        return True
    if kind == "and":
        return all(matches_card(card, item) for item in expression["operands"])
    if kind == "or":
        return any(matches_card(card, item) for item in expression["operands"])
    if kind == "not":
        return not matches_card(card, expression["operand"])
    if kind in {"cardTypeContains", "typeLineContains"}:
        return str(expression["value"]).casefold() in _type_line(card).casefold()
    if kind == "subtypeContains":
        subtypes = _type_line(card).partition("—")[2].casefold().split()
        return str(expression["value"]).casefold() in subtypes
    if kind == "nameEquals":
        return _name(card).casefold() == str(expression["value"]).casefold()
    if kind == "isLegendary":
        return _type_line(card).startswith("Legendary")
    if kind == "compare":
        left = _card_number(card, expression["left"])
        right = _card_number(card, expression["right"])
        return OPERATORS[expression["operator"]](left, right)
    return False


def _card_number(card: Card | Mapping[str, Any], expression: Mapping[str, Any]) -> float:
    kind = expression["kind"]
    if kind == "integer":
        return float(expression["value"])
    if kind == "manaValueOf":
        return float(mana_value(card))
    if kind == "powerOf":
        return float(_stat(card, "power"))
    return float(_stat(card, "toughness"))


def _players(game: Game, value: Mapping[str, Any] | None) -> list[Any]:
    kind = (value or {}).get("kind", "you")
    if kind in {"opponentsOf", "opponent"}:
        return list(game.opponents)
    if kind == "eachPlayer":
        return [game.me, *game.opponents]
    return [game.me]


def _cards_in(game: Game, zone: Mapping[str, Any]) -> Iterable[Card]:
    for player in _players(game, zone.get("player")):
        yield from player.zone(str(zone["kind"]))


def game_number(game: Game, expression: Mapping[str, Any]) -> float:
    kind = expression["kind"]
    if kind == "integer":
        return float(expression["value"])
    if kind == "add":
        return sum(game_number(game, item) for item in expression["operands"])
    if kind == "lifeTotal":
        return float(min(p.life for p in _players(game, expression.get("player"))))
    if kind == "countCards":
        where = expression.get("where", {"kind": "any"})
        return float(sum(matches_card(c, where) for c in _cards_in(game, expression["zone"])))
    if kind == "countDistinctCardTypes":
        types = {
            card_type
            for card in _cards_in(game, expression["zone"])
            for card_type in CARD_TYPES
            if card_type in card.type_line
        }
        return float(len(types))
    if kind == "countPermanents":
        where = expression.get("where", {"kind": "any"})
        players = [game.me, *game.opponents] if expression.get("allPlayers") else [game.me]
        return float(sum(matches_card(c, where) for p in players for c in p.battlefield))
    return 0.0


def holds(game: Game, expression: Mapping[str, Any]) -> bool:
    kind = expression["kind"]
    if kind == "always":
        return True
    if kind == "and":
        return all(holds(game, item) for item in expression["operands"])
    if kind == "or":
        return any(holds(game, item) for item in expression["operands"])
    if kind == "not":
        return not holds(game, expression["operand"])
    left = game_number(game, expression["left"])
    right = game_number(game, expression["right"])
    return OPERATORS[expression["operator"]](left, right)


def zone_bonus(
    roles: Sequence[Mapping[str, Any]],
    game: Game,
    card: Card | Mapping[str, Any],
    zone: str,
) -> tuple[float, list[str]]:
    """Sum of the enabled roles' bonuses for this card in this zone, and which applied."""
    total = 0.0
    applied: list[str] = []
    for role in roles:
        bonus = role["zoneValue"].get(zone)
        if not role.get("enabled", True) or bonus is None:
            continue
        if matches_card(card, role["card"]) and holds(game, role["when"]):
            total += float(bonus)
            applied.append(str(role["id"]))
    return total, applied


def declared_converters(
    roles: Sequence[Mapping[str, Any]], game: Game, card: Card | Mapping[str, Any]
) -> set[str]:
    """Converter kinds that enabled roles declare for this card."""
    kinds: set[str] = set()
    for role in roles:
        if (
            role.get("converts")
            and role.get("enabled", True)
            and matches_card(card, role["card"])
            and holds(game, role["when"])
        ):
            kinds.update(role["converts"])
    return kinds


def card_role_language() -> dict[str, Any]:
    """What an LLM may write in cardRoles, for the heuristic catalog."""
    return {
        "schemaVersion": "deepdeck-card-roles/v1",
        "valueUnit": "equity: P(win) - P(lose); 0.1 is a clear preference",
        "zones": list(VALUE_ZONES),
        "converts": list(CONVERTER_KINDS),
        "cardFilters": sorted(CARD_FILTERS),
        "cardNumbers": sorted(CARD_NUMBERS),
        "conditions": sorted(CONDITIONS),
        "gameNumbers": sorted(GAME_NUMBERS),
        "zonesForCounts": list(ZONES),
        "players": sorted(PLAYERS),
        "operators": list(OPERATORS),
        "shapes": {
            "and/or": {"kind": "and", "operands": ["<filter or condition>", "..."]},
            "not": {"kind": "not", "operand": "<filter or condition>"},
            "compare": {
                "kind": "compare",
                "left": "<number>",
                "operator": ">=",
                "right": {"kind": "integer", "value": 1},
            },
            "countCards": {
                "kind": "countCards",
                "zone": {"kind": "graveyard", "player": {"kind": "opponentsOf"}},
                "where": "<card filter>",
            },
            "countPermanents": {
                "kind": "countPermanents",
                "where": "<card filter>",
                "allPlayers": False,
            },
        },
        "example": {
            "id": "reanimator-targets",
            "name": "Big creatures belong in the graveyard while Reanimate is in hand",
            "card": {
                "kind": "and",
                "operands": [
                    {"kind": "cardTypeContains", "value": "Creature"},
                    {
                        "kind": "compare",
                        "left": {"kind": "manaValueOf"},
                        "operator": ">=",
                        "right": {"kind": "integer", "value": 6},
                    },
                ],
            },
            "when": {
                "kind": "compare",
                "left": {
                    "kind": "countCards",
                    "zone": {"kind": "hand"},
                    "where": {"kind": "nameEquals", "value": "Reanimate"},
                },
                "operator": ">=",
                "right": {"kind": "integer", "value": 1},
            },
            "zoneValue": {"graveyard": 0.3, "top": -0.1},
        },
    }
