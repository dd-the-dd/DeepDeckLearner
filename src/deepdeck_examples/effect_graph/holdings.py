"""What the opponent may hold in its hidden hand: the hypergeometric law of its unseen cards.

Owns `Holdings` (the unseen copies of each card of the opponent's deck, and its hidden hand's
size) and `at_least_one`. The expectimax weighs each hidden answer by `Holdings.p_holds`; the
proof search only keeps the holdings a tree was searched under.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def at_least_one(unseen: float, copies: float, drawn: float) -> float:
    """Hypergeometric P(at least one of `copies` cards among `drawn` cards taken from `unseen`)."""
    u, k, h = int(unseen), int(copies), int(drawn)
    if k <= 0 or h <= 0 or u <= 0:
        return 0.0
    if h >= u or k >= u:
        return 1.0
    none = 1.0
    for i in range(h):  # P(no copy) = C(U-k, h) / C(U, h), as a product
        none *= max(0.0, (u - k - i) / (u - i))
    return 1.0 - none


@dataclass
class Holdings:
    """What the opponent may hold: the unseen copies of each card of its deck (its list minus
    the cards seen), the unseen cards in all (library and hidden hand) and the hidden hand's size."""

    copies: dict[str, float] = field(default_factory=dict)
    unseen: float = 0.0
    hand: float = 0.0

    def p_holds(self, card: str) -> float:
        return at_least_one(self.unseen, self.copies.get(card, 0.0), self.hand)
