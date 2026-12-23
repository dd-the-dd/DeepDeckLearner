"""The Engine's predefined tokens (Clue, Treasure, Food, Blood, ...): a card's IR names them
(`createTokens` with a `namedToken`) without their rules, which the Engine keeps apart. A copy of
the Engine's compiled definitions (`game_pieces.json`, its source named inside), read by name."""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any


@cache
def _definitions() -> dict[str, dict[str, Any]]:
    data = json.loads((Path(__file__).with_name("game_pieces.json")).read_text("utf-8"))
    return {str(key).lower(): value for key, value in data["definitions"].items()}


def game_piece(name: str) -> dict[str, Any] | None:
    """The compiled definition of a predefined token, named as the card's IR names it."""
    piece = _definitions().get(name.lower())
    return None if piece is None else {**piece, "name": name}


def named_tokens(rules: Any) -> list[tuple[str, Any]]:
    """The predefined tokens some `createTokens` in `rules` makes: (name, its controller)."""
    out: list[tuple[str, Any]] = []
    stack = [rules]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            token = node.get("token")
            if node.get("kind") == "createTokens" and isinstance(token, dict) and token.get("kind") == "namedToken" \
                    and game_piece(str(token.get("name") or "")) is not None:
                out.append((str(token["name"]), node.get("controller")))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


RULE_KINDS = frozenset({"keywordAbility", "triggeredAbility", "activatedAbility", "staticAbility", "manaAbility"})


def token_name(token: Any) -> str | None:
    """The name of a token a `createTokens` describes inline: its own, else its subtypes (CR
    111.4: "Saproling", "Elf Warrior"); None for a copy or a token with no subtype."""
    if not isinstance(token, dict) or token.get("kind") == "namedToken" or "types" not in token:
        return None
    name = token.get("name") or " ".join(str(s) for s in token.get("subtypes") or [])
    return str(name) or None


def inline_token(token: Any) -> dict[str, Any] | None:
    """A token the IR describes inline (types, subtypes, power, toughness, abilities) as a card
    definition, with a fixed power and toughness; None otherwise."""
    name = token_name(token)
    if name is None:
        return None
    stats: list[str | None] = []
    for key in ("power", "toughness"):
        value = token.get(key)
        if value is None and "Creature" not in (token.get("types") or []):
            stats.append(None)
            continue
        if not isinstance(value, dict) or value.get("kind") != "integer" or not isinstance(value.get("value"), int):
            return None  # an X/X token: its size is the effect's, not the token's
        stats.append(str(value["value"]))
    rules = [ability if ability.get("kind") in RULE_KINDS
             else {"kind": "keywordAbility", "ability": ability, "source": {"kind": "self"}}
             for ability in token.get("abilities") or [] if isinstance(ability, dict)]
    types = " ".join(["Token", *(str(t) for t in token.get("types") or [])])
    subtypes = " ".join(str(s) for s in token.get("subtypes") or [])
    definition: dict[str, Any] = {"name": name, "typeLine": f"{types} — {subtypes}" if subtypes else types,
                                  "manaCost": "", "rules": rules, "isToken": True}
    if stats[0] is not None:
        definition.update(power=stats[0], toughness=stats[1])
    if isinstance(token.get("colors"), list):
        definition["colors"] = list(token["colors"])  # it has no mana cost to read them from (CR 105.2)
    return definition


def inline_tokens(rules: Any) -> list[tuple[dict[str, Any], Any, dict[str, Any]]]:
    """The tokens some `createTokens` in `rules` describes inline: (their definition, their
    controller, the IR token)."""
    out: list[tuple[dict[str, Any], Any, dict[str, Any]]] = []
    stack = [rules]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("kind") == "createTokens":
                definition = inline_token(node.get("token"))
                if definition is not None:
                    out.append((definition, node.get("controller"), node["token"]))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out
