"""Monte Carlo for what the exact odds cannot count: a distinct-land-names condition.

Field of the Dead needs seven lands with different names, which depends on
which lands are seen, not how many. Each sample plays a turn-by-turn game
with no opponent: one land a turn (the payoff land, then support lands and
new names first), the line's support cards cast as soon as their mana is
there, and their effects read from the graph: an accelerator puts every land
in hand onto the battlefield at end of turn (Manabond), a reveal-until puts
the revealed cards in hand (Treasure Hunt), a draw draws. The line is online
on the first turn a land enters while the payoff is in play and the
condition holds, once every support has been used.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from .cast_profile import matches
from .line_odds import SEED, DeckView, Group, cost_key


def support_effect(graph: Mapping[str, Any], side: str, card: str) -> dict[str, Any]:
    """What a support card does that the simulation knows: accelerator, reveal, draw or none."""
    hand, lands = f"res:{side}:hand", f"res:{side}:lands"
    for edge in graph["edges"]:
        if edge["side"] != side or (edge.get("provenance") or {}).get("card") != card:
            continue
        quantity = edge.get("quantity") or {}
        if edge["type"] == "moves" and edge["from"] == hand and edge["to"] == lands:
            return {"kind": "accelerator"}
        if edge["type"] == "produces" and edge["to"] == hand and quantity.get("kind") == "revealUntil" \
                and "track" not in quantity:
            return {"kind": "reveal", "stop": quantity.get("stop"), "count": int(quantity.get("count", 1))}
        if edge["type"] == "produces" and edge["to"] == hand and quantity.get("kind") == "integer" and "filter" not in edge:
            return {"kind": "draw", "count": int(quantity.get("value", 0))}
    return {"kind": "none"}


def spend(cost: tuple[int, tuple[tuple[str, int], ...]], pool: list[str]) -> list[str] | None:
    """The pool left after paying `cost` (pips with the narrowest sources first), or None."""
    left = list(pool)
    for color, count in cost[1]:
        for _ in range(count):
            options = sorted((u for u in left if color in u), key=len)
            if not options:
                return None
            left.remove(options[0])
    if len(left) < cost[0]:
        return None
    left.sort(key=len)
    return left[cost[0]:]


class ConditionLine:
    """A line with a land-name condition, ready to be played out on a given library order."""

    def __init__(self, graph: Mapping[str, Any], side: str, deck: DeckView, groups: Sequence[Group],
                 condition: Mapping[str, Any], payoff: str) -> None:
        self.deck = deck
        self.payoff = payoff
        self.need = int(condition.get("atLeast", 0))
        self.supports = {g.alternatives[0].card: g for g in groups if g.role in {"support", "supportLand"}}
        self.effects = {card: support_effect(graph, side, card) for card in self.supports}
        self.costs = {card: cost_key(deck.cards[card]["profile"]["cost"]) for card in self.supports}

    def first_turn(self, order: Sequence[str], horizon: int, on_the_play: bool = True, hand_size: int = 7) -> int | None:
        return first_turn(order, self.deck, self.supports, self.effects, self.costs, self.payoff, self.need,
                          horizon, on_the_play, hand_size)

    def curve(self, *, horizon: int, on_the_play: bool = True, samples: int = 2000, seed: int = SEED,
              known: Mapping[str, int] | None = None) -> list[float]:
        """P(online by turn T); `known` cards are in the opening hand, the rest is drawn at random."""
        fixed = [name for name, n in (known or {}).items() for _ in range(n)]
        library = [name for name, n in self.deck.copies.items() for _ in range(n - (known or {}).get(name, 0))]
        rng = random.Random(seed)
        hits = [0] * horizon
        for _ in range(samples):
            rng.shuffle(library)
            turn = self.first_turn(fixed + library, horizon, on_the_play)
            if turn is not None:
                for t in range(turn - 1, horizon):
                    hits[t] += 1
        return [round(h / samples, 4) for h in hits]


def condition_curve(graph: Mapping[str, Any], side: str, deck: DeckView, groups: Sequence[Group],
                    condition: Mapping[str, Any], payoff: str, *, horizon: int, on_the_play: bool = True,
                    samples: int = 2000, seed: int = SEED, known: Mapping[str, int] | None = None) -> list[float]:
    """P(the payoff's land-name condition is met by turn T, using the line's supports)."""
    line = ConditionLine(graph, side, deck, groups, condition, payoff)
    return line.curve(horizon=horizon, on_the_play=on_the_play, samples=samples, seed=seed, known=known)


def first_turn(order: Sequence[str], deck: DeckView, supports: Mapping[str, Group], effects: Mapping[str, dict[str, Any]],
                costs: Mapping[str, Any], payoff: str, need: int, horizon: int, on_the_play: bool,
               hand_size: int = 7) -> int | None:
    hand = Counter(order[:hand_size])
    top = hand_size
    in_play: list[tuple[str, int]] = []
    used: set[str] = set()
    accelerating = False

    def enters(names: Sequence[str], turn: int) -> bool:
        in_play.extend((n, turn) for n in names)
        lands = {n for n, _ in in_play}
        return payoff in lands and len(lands) >= need and used >= set(supports)

    for turn in range(1, horizon + 1):
        if (turn > 1 or not on_the_play) and top < len(order):
            hand[order[top]] += 1
            top += 1
        online = False
        land = _pick_land(hand, deck, in_play, supports, used, payoff)
        if land is not None:
            hand[land] -= 1
            if land in supports:
                used.add(land)
            online = enters([land], turn)
        pool = [u for n, t in in_play for u in deck.lands.get(n, ()) if not (n in deck.tapped and t == turn)]
        for card in sorted(supports, key=lambda c: effects[c]["kind"] != "reveal"):
            if card in used or hand[card] <= 0 or card in deck.lands:
                continue
            left = spend(costs[card], pool)
            if left is None:
                continue
            pool = left
            hand[card] -= 1
            used.add(card)
            effect = effects[card]
            if effect["kind"] == "accelerator":
                accelerating = True
            elif effect["kind"] == "reveal":
                found = 0
                while top < len(order) and found < effect["count"]:
                    card_seen = order[top]
                    top += 1
                    hand[card_seen] += 1
                    known = deck.cards.get(card_seen)  # a blanked copy is a nonland that stops the reveal
                    if known is None or matches(known, effect.get("stop")):
                        found += 1
            elif effect["kind"] == "draw":
                for _ in range(effect["count"]):
                    if top < len(order):
                        hand[order[top]] += 1
                        top += 1
        if accelerating:
            dumped = [n for n in hand.elements() if n in deck.lands]
            for name in dumped:
                hand[name] -= 1
                if name in supports:
                    used.add(name)
            if dumped:
                online = enters(dumped, turn) or online
        if online:
            return turn
    return None


def _pick_land(hand: Counter[str], deck: DeckView, in_play: Sequence[tuple[str, int]], supports: Mapping[str, Group],
               used: set[str], payoff: str) -> str | None:
    names = {n for n, _ in in_play}
    lands = [n for n, k in hand.items() if k > 0 and n in deck.lands]
    if not lands:
        return None
    untapped_colors = {c for n, _ in in_play for u in deck.lands.get(n, ()) for c in u}

    def key(name: str) -> tuple[int, ...]:
        colors = {c for u in deck.lands[name] for c in u}
        return (
            0 if not untapped_colors and name not in deck.tapped else 1,
            0 if name == payoff and payoff not in names else 1,
            0 if name in supports and name not in used else 1,
            0 if name not in names else 1,
            0 if colors - untapped_colors else 1,
            1 if name in deck.tapped else 0,
        )

    return min(sorted(lands), key=key)
