"""Legal sets for a card selection the Engine constrains as a whole.

`with different names`, `with total mana value 6 or less`, `that share a land type`: no one card breaks such a
constraint, a set does. The Engine states each one in the decision (`choice.setConstraints`) with the value it reads
for every candidate, so an agent never has to guess it from the card's text. A set that breaks one is refused.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

SEARCH_BUDGET = 20_000


def constraints_of(choice: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [each for each in choice.get("setConstraints") or [] if isinstance(each, Mapping)]


def _one_value_each(members: Sequence[Sequence[str]], used: frozenset[str] = frozenset()) -> bool:
    return not members or any(
        value not in used and _one_value_each(members[1:], used | {value}) for value in members[0]
    )


def _admits(constraint: Mapping[str, Any], ids: Sequence[str]) -> bool:
    kind, values = constraint.get("kind"), constraint.get("values") or {}
    if kind == "sharedValue" and constraint.get("onlyBetweenCards") and len(ids) < 2:
        return True
    if any(i not in values for i in ids):
        return False  # a card whose value cannot be read is never part of a constrained set
    read = [values[i] for i in ids]
    if kind == "distinctValues":
        return len(set(read)) == len(read)
    if kind == "equalValues":
        return len(set(read)) <= 1
    if kind == "totalAtMost":
        return bool(sum(read) <= int(constraint["value"]))
    if kind == "totalAtLeast":
        return bool(sum(read) >= int(constraint["value"]))
    if kind == "sharedValue":
        return bool(read) and bool(set(read[0]).intersection(*read[1:]))
    if kind == "oneValueEach":
        return _one_value_each(read)
    if kind == "distinctValueCountAtLeast":
        return len({value for member in read for value in member}) >= int(constraint["value"])
    return True  # a kind this version does not know: the Engine has the last word


def admits(choice: Mapping[str, Any], ids: Sequence[str]) -> bool:
    """Whether the cards are a legal set for every constraint the choice states."""
    return all(_admits(each, ids) for each in constraints_of(choice))


def _may_be_completed(constraint: Mapping[str, Any], ids: Sequence[str]) -> bool:
    """Whether more cards may still make a legal set of these."""
    kind = constraint.get("kind")
    if kind in {"totalAtLeast", "distinctValueCountAtLeast"}:
        return True
    if kind == "totalAtMost" and any(v < 0 for v in (constraint.get("values") or {}).values()):
        return True
    return not ids or _admits(constraint, ids)


def legal_set(choice: Mapping[str, Any], wanted: Sequence[str], preferred: Sequence[str]) -> list[str]:
    """`wanted` when the choice admits it; otherwise the set closest to it that the choice admits: the cards of
    `preferred`, best first, that go together. `wanted` as it is when no legal set was found."""
    stated = constraints_of(choice)
    wanted = list(wanted)
    if not stated or admits(choice, wanted):
        return wanted
    order = list(dict.fromkeys([*wanted, *preferred]))
    minimum = max(0, int(choice.get("minimum", 0)))
    maximum = min(len(order), max(minimum, int(choice.get("maximum", len(order)))))

    def fits(ids: list[str]) -> bool:
        return all(_may_be_completed(each, ids) for each in stated)

    kept: list[str] = []
    for card in order:
        if len(kept) >= maximum or (len(kept) >= max(minimum, len(wanted)) and admits(choice, kept)):
            break
        if fits([*kept, card]):
            kept.append(card)
    if len(kept) >= minimum and admits(choice, kept):
        return kept
    budget = SEARCH_BUDGET

    def search(chosen: list[str], start: int, size: int) -> list[str] | None:
        nonlocal budget
        if len(chosen) == size:
            return list(chosen) if admits(choice, chosen) else None
        for index in range(start, len(order) - (size - len(chosen)) + 1):
            if budget <= 0:
                return None
            budget -= 1
            if fits([*chosen, order[index]]):
                found = search([*chosen, order[index]], index + 1, size)
                if found is not None:
                    return found
        return None

    aim = min(maximum, max(minimum, len(wanted)))
    for size in [*range(aim, minimum - 1, -1), *range(aim + 1, maximum + 1)]:
        found = search([], 0, size)
        if found is not None:
            return found
    return wanted
