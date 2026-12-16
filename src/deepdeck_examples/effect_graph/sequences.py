"""Land sequences: when a land-names payoff (Field of the Dead) comes online, and through what chain.

Everything is read from the graph's resource edges, through `land_play`'s classification of the
deck. That classification has no card names:

- **diggers** put lands into the hand ("reveal" until a nonland, "take" the lands of the top N);
- **accelerators** turn lands in hand into lands in play: extra land drops ("drops"), a spell of
  extra drops ("bloom"), or all the lands in hand at once ("dump");
- the **payoff** is active at N distinct land names ("namesPayoff").

`chain` writes the resulting resource chain, with the exact law of each dig. `payoff_turns`
plays the deck's own shuffles out (`land_play`, a labelled Monte Carlo). `given_hand` conditions
on an opening hand by rejection, `without` blanks a group of cards, and `opening_odds` gives the
exact chance of a starting combination.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .line_odds import SEED

ACCELERATORS = ("drops", "bloom", "dump")
DIGGERS = ("reveal", "take")
BLANK = "(blank)"


def roles(search: Any) -> dict[str, list[str]]:
    """The deck's cards by land-engine role, as `land_play` read them from the graph."""
    used = search.land_engine().play_out.used_cards()
    out = {"accelerators": sorted({c for k in ACCELERATORS for c in used.get(k, [])}),
           "diggers": sorted({c for k in DIGGERS for c in used.get(k, [])}),
           "payoff": sorted(used.get("namesPayoff", [])),
           "rebuy": sorted(used.get("rebuy", []))}
    return out


def chain(search: Any, digs: Sequence[Mapping[str, Any]]) -> list[str]:
    """The resource chain in words, with the means of the exact dig laws."""
    play = search.land_engine().play_out
    used = play.used_cards()
    lines = []
    for law in digs:
        lines.append(f"{law['card']} → +{law['mean']:g} lands in hand on average (P(≥ 2) "
                     f"{round(100 * law['atLeast'].get('2', 0))}%, P(≥ 3) {round(100 * law['atLeast'].get('3', 0))}%)")
    if used.get("dump"):
        lines.append(f"{' / '.join(used['dump'])} → every land in hand onto the battlefield at end of turn")
    if used.get("drops") or used.get("bloom"):
        lines.append(f"{' / '.join(sorted(set(used.get('drops', []) + used.get('bloom', []))))} → extra land drops")
    for name, need in sorted(play.fields.items()):
        lines.append(f"lands in play with {need} different names → {name} active: a token for each land after")
    for name in used.get("rebuy", []):
        lines.append(f"{name} → a dig back on top of the library → drawn again")
    return lines


def payoff_turns(search: Any, orders: Iterable[Sequence[str]]) -> list[int | None]:
    engine = search.land_engine()
    return [engine.trace(order, cache=False).field for order in orders]


def curve(turns: Sequence[int | None], horizon: int) -> list[float]:
    n = max(1, len(turns))
    return [round(sum(1 for t in turns if t is not None and t <= turn) / n, 4) for turn in range(1, horizon + 1)]


def shuffles(search: Any, samples: int, seed: int = SEED) -> list[list[str]]:
    orders: list[list[str]] = search.land_engine().orders(samples, seed)
    return orders


def given_hand(search: Any, cards: Sequence[str], samples: int, seed: int = SEED, hand_size: int = 7) -> list[list[str]]:
    """Shuffles whose opening hand holds each of `cards` (rejection sampling, same seed)."""
    rng = random.Random(seed)
    library = [n for n, k in search.deck.copies.items() for _ in range(k)]
    out: list[list[str]] = []
    tries = 0
    while len(out) < samples and tries < 400 * samples:
        tries += 1
        rng.shuffle(library)
        hand = library[:hand_size]
        if all(c in hand for c in cards):
            out.append(list(library))
    return out


def without(orders: Iterable[Sequence[str]], cards: Iterable[str]) -> list[list[str]]:
    """The same shuffles with these cards blanked (they do nothing, the deck keeps its size)."""
    gone = set(cards)
    return [[BLANK if c in gone else c for c in order] for order in orders]


def opening_odds(copies: Mapping[str, int], groups: Sequence[Sequence[str]], size: int, hand: int = 7) -> float:
    """Exact P(the opening hand holds at least one card of each group), groups disjoint."""
    counts = [sum(copies.get(c, 0) for c in group) for group in groups]
    rest = size - sum(counts)
    total = 0.0

    def walk(i: int, taken: int, ways: int) -> None:
        nonlocal total
        if i == len(counts):
            if taken <= hand:
                total += ways * math.comb(rest, hand - taken)
            return
        for k in range(1, min(counts[i], hand - taken) + 1):
            walk(i + 1, taken + k, ways * math.comb(counts[i], k))

    walk(0, 0, 1)
    return total / math.comb(size, hand)
