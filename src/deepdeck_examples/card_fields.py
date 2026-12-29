"""A card's cost and mana value, from an observed card or from its compiled definition. No pilot nor client is loaded."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from deepdeck_agent import Card


def definition(value: Card | Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        return value.definition
    candidate = value.get("definition", value)
    return candidate if isinstance(candidate, Mapping) else value


def card_mana_cost(value: Card | Mapping[str, Any]) -> str:
    if not isinstance(value, Mapping):
        return value.mana_cost
    fields = definition(value)
    return str(fields.get("manaCost") or value.get("manaCost") or "")


def mana_value(value: Card | Mapping[str, Any] | None) -> int:
    if value is None:
        return 0
    fields = definition(value)
    explicit = fields.get("manaValue")
    if explicit is None and isinstance(value, Mapping):
        explicit = value.get("manaValue")
    if isinstance(explicit, (int, float)):
        return max(0, int(explicit))
    result = 0
    for symbol in re.findall(r"\{([^}]+)\}", card_mana_cost(value)):
        if symbol.isdigit():
            result += int(symbol)
        elif symbol.upper() not in {"X", "Y", "Z"}:
            hybrid_numbers = [int(part) for part in symbol.split("/") if part.isdigit()]
            result += max(hybrid_numbers, default=1)
    return result
