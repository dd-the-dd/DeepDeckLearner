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
