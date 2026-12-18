"""Evaluate the quantity formulas carried by effect-graph edges.

Quantities are the Engine's own IR expressions (`integer`, `minimum`,
`countObjects`...) plus two formulas the graph adds: `revealUntil` (reveal
from the top until `count` cards match a filter) and `all` (every card of a
resource). They are evaluated against a library (the decklist before a game,
the remaining library in a game) and, optionally, the sizes of visible
resources. Anything else evaluates to None: unknown, never guessed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..rule_language import matches_card

LAND_FILTER = {"kind": "cardTypeContains", "value": "Land"}


def evaluate_quantity(
    quantity: Mapping[str, Any] | None,
    library: Sequence[Mapping[str, Any]] = (),
    *,
    resources: Mapping[str, float] | None = None,
) -> float | None:
    """Expected value of `quantity`; `resources` maps resource names to visible sizes."""
    if not isinstance(quantity, Mapping):
        return None
    kind = quantity.get("kind")
    if kind == "integer":
        value = quantity.get("value", 0)
        # A malformed integer (not a number) is unknown, never a crash.
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if kind == "revealUntil":
        return reveal_until(quantity, library)
    if kind == "revealTake":
        # Top N looked at, the matching ones taken: N x the matching share (at most `atMost`).
        if not library:
            return 0.0
        count = evaluate_quantity(quantity.get("count"), library, resources=resources)
        if count is None:
            return None
        from .cast_profile import matches

        share = sum(matches(c, quantity.get("take")) for c in library) / len(library)
        cap = evaluate_quantity(quantity.get("atMost"), library, resources=resources)
        return min(count * share, cap) if cap is not None else count * share
    if kind == "all":
        if resources is None:
            return None
        value = resources.get(str(quantity.get("of")))
        return None if value is None else float(value)
    if kind in {"minimum", "maximum"}:
        values = [evaluate_quantity(q, library, resources=resources) for q in quantity.get("operands", [])]
        known = [v for v in values if v is not None]
        if not known:
            return None
        if kind == "minimum":
            # An unknown operand can only lower a minimum: the known ones bound it.
            return min(known)
        return max(known) if len(known) == len(values) else None
    if kind == "multiply":
        operands = quantity.get("operands") or [quantity.get("left"), quantity.get("right")]
        values = [evaluate_quantity(q, library, resources=resources) for q in operands]
        if not values or any(v is None for v in values):
            return None
        result = 1.0
        for value in values:
            result *= value or 0.0
        return result
    if kind == "product":
        values = [evaluate_quantity(q, library, resources=resources) for q in quantity.get("of", [])]
        if not values or any(v is None for v in values):
            return None
        result = 1.0
        for value in values:
            result *= value or 0.0
        return result
    return None


def reveal_until(quantity: Mapping[str, Any], library: Sequence[Mapping[str, Any]]) -> float:
    """Expected cards revealed until `count` cards match the `stop` filter.

    With K matching cards and M others, each other card comes before the
    count-th match with probability count / (K + 1), so
    E = count * M / (K + 1) + count. Treasure Hunt (stop: nonland, count 1)
    gives L / (K + 1) + 1. With a `track` filter only revealed cards matching
    it are counted (the lands among them).
    """
    if not library:
        return 0.0
    stop = quantity.get("stop") or {"kind": "any"}
    count = int(quantity.get("count", 1))
    matching = [c for c in library if matches_card(c, stop)]
    others = [c for c in library if not matches_card(c, stop)]
    k = len(matching)
    count = min(count, k)
    before = len(others) * count / (k + 1) if k else float(len(others))
    track = quantity.get("track")
    if track is None:
        return before + count
    share_before = sum(matches_card(c, track) for c in others) / len(others) if others else 0.0
    share_stop = sum(matches_card(c, track) for c in matching) / k if k else 0.0
    return before * share_before + count * share_stop
