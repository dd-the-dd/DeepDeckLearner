"""The subtypes a card gives itself in its rules text."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_IN_PLAY = {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}}


def own_subtypes(rules: Any) -> list[str]:
    """The subtypes a card gives itself in its text ("This land is every nonbasic land type", Planar Nexus): a
    characteristic-defining ability, true in every zone (CR 604.3). One with a condition is not."""
    return [
        str(change["subtype"])
        for rule in rules if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility"
        and rule.get("activeWhile") in (None, _IN_PLAY)
        for change in rule.get("modifiers") or []
        if isinstance(change, Mapping) and change.get("kind") == "addSubtype" and change.get("subtype")
        and change.get("objects") == {"kind": "self"}
    ] if isinstance(rules, (list, tuple)) else []


def with_own_subtypes(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """The card with the subtypes its text gives it (`own_subtypes`) on its type line; the card itself without any."""
    line = str(definition.get("typeLine") or "")
    head, _, tail = line.partition("—")
    printed = tail.split()
    more = [s for s in own_subtypes(definition.get("rules")) if s not in printed]
    return {**definition, "typeLine": f"{head.strip()} — {' '.join([*printed, *more])}"} if more else definition
