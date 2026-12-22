"""Effects a player other than the source's controller performs ("they draw a card for each ...").

The Engine's IR names that player in the effect's `performer`, and may leave the effect's own
`player` as the source's controller: the Engine runs the action with the performer as its
controller, so every "controllerOf self" inside it is the performer. `with_performers` writes that
reading into the effect itself (`player`, zones, counts), once, where a deck's rules enter the
graph, so that every reader of `player` sees the player who really acts.

Only effects done to that player are read this way (`PERFORMED`). A choice of cards, permanents
or targets another player makes is left as it is: the net has no such choice for them, and the
player a `forEachPlayer` binds (`boundValue`) is read by the walker itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

PERFORMED = frozenset({"addPlayerCounters", "createTokens", "discardCards", "discardHand", "drawCards", "gainLife",
                       "loseLife", "mill", "shuffleZone"})
"""The effects read with their performer as the acting player."""


def _as_player(node: Any, player: Mapping[str, Any]) -> Any:
    """`node` with each "controllerOf self" read as `player` (an effect a bound player performs)."""
    if isinstance(node, Mapping):
        if node.get("kind") == "controllerOf" and (node.get("object") or {}).get("kind") == "self":
            return player
        return {key: _as_player(value, player) for key, value in node.items()}
    if isinstance(node, list):
        return [_as_player(value, player) for value in node]
    return node


def _performed(effect: Mapping[str, Any]) -> Mapping[str, Any]:
    performer = effect.get("performer")
    if effect.get("kind") not in PERFORMED or not isinstance(performer, Mapping) or \
            performer.get("kind") in {None, "boundValue"}:
        return effect
    out = {key: value if key == "performer" else _as_player(value, performer) for key, value in effect.items()}
    if effect.get("kind") != "shuffleZone":
        # an effect that names no player is done by the one who performs it
        out.setdefault("controller" if effect.get("kind") == "createTokens" else "player", performer)
    return effect if out == effect else out


def with_performers(node: Any) -> Any:
    """`node` (a card's definition, a rule, an effect) with each effect's performer read as the
    player it acts for; `node` itself when nothing in it changes."""
    if isinstance(node, Mapping):
        inner = {key: with_performers(value) if isinstance(value, (Mapping, list)) else value
                 for key, value in node.items()}
        changed = any(inner[key] is not value for key, value in node.items())
        return _performed(inner if changed else node)
    if isinstance(node, list):
        items = [with_performers(value) if isinstance(value, (Mapping, list)) else value for value in node]
        return items if any(new is not old for new, old in zip(items, node, strict=True)) else node
    return node
