"""Opening hands weighed on the net, for Playbook v5: keep, take a mulligan, and what to put on the bottom.

A hand is worth what the net makes of it: its first turn is played out on several orders of the library
(`turn_tree`), against an opponent of whom nothing is known, and the positions reached are averaged. The net reads
the turns after it from the tokens left: the lands and the mana they make, what each card asks for (`resources`), the
deck's lines and their odds. Playing more turns out said less: against an opponent that does nothing, a hand that
starts late ends in the same place (on 509 hands of real games, the value after one turn told the winner's hand
from the loser's 59 % of the time, after three turns 48 %). A mulligan
to n cards is worth the mean of random hands of seven whose best-looking n cards are kept (`prepare`, before the game).
A mulligan is taken only when the hand is worth clearly less (`clearly_worse`), against the spread of the hands a
mulligan gives: comparing the bare means threw half of the hands away.
Nothing here knows what a land or a combo is.

Exact: the cards left and their copies, and the first draw, which the player who starts does not have (`first`).
Estimated: everything else, by sampling."""

from __future__ import annotations

import math
import random
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from .effect_graph.cast_profile import matches
from .effect_graph.petri_turn import _set_phase

HAND = 7
SMALLEST = 5
"""A hand of this size is kept whatever it is worth: smaller ones win too rarely to tell them apart."""
TURNS = 1
"""Turns played out, the two players' together."""
PLAYOUTS, LEAST = 24, 4
DOUBT = 2.0
"""The standard errors by which a hand must be worse than the mulligan to be given up,"""
CLEAR = 0.75
"""and the part of the spread of the mulligan's hands."""
SHORTLIST = 3
"""The ways to choose the bottom that are played out; the others are only read as they stand."""


@dataclass(frozen=True)
class Worth:
    """An average, its standard error, and how far the values are from one another."""

    mean: float
    error: float
    playouts: int
    spread: float = 0.0

    @classmethod
    def of(cls, values: Sequence[float]) -> Worth:
        spread = statistics.stdev(values) if len(values) > 1 else 1.0
        return cls(statistics.mean(values), spread / math.sqrt(len(values)), len(values), spread)


def clearly_worse(hand: Worth, mulligan: Worth) -> bool:
    return hand.mean + DOUBT * math.hypot(hand.error, mulligan.error) + CLEAR * mulligan.spread < mulligan.mean


class OpeningHands:
    """The hands of one deck, on the net of that deck alone. `position`: the marking of a first turn with any hand,
    whose cards are replaced; `tree`: the playouts on that net (`TurnTree`); `first`: I play first, so my first turn
    starts after its draw."""

    def __init__(self, tree: Any, position: Mapping[str, float], deck: Mapping[str, int], *, seed: int = 11,
                 first: bool = False) -> None:
        self.tree = tree
        self.deck = Counter({name: int(n) for name, n in deck.items() if n > 0})
        self.after: dict[int, Worth] = {}
        """By number of cards kept: what a mulligan to it is worth."""
        self._bare = {p: v for p, v in position.items() if not p.startswith(("hand:me", "lib:me"))}
        if first:
            self._bare = {p: v for p, v in self._bare.items() if not p.startswith(("phase:", "window:"))}
            _set_phase(self._bare, ("me", "opponent"), "me", "main1")
        self._seed = seed
        self._played: tuple[str, ...] | None = None
        """The hand the tree's tables are for,"""
        self._from: dict[str, float] | None = None
        """and its position: another reader of the same tree makes its own."""
        self._cards = [name for name, n in sorted(self.deck.items()) for _ in range(n)]

    def marking(self, hand: Sequence[str]) -> dict[str, float]:
        """The first turn with this hand, every other card of the deck in the library."""
        held = Counter(hand)
        left = len(self._cards) - len(hand)
        out = {**self._bare, "hand:me": float(len(hand)), "lib:me": float(left)}
        if "libSize:me" in out:
            out["libSize:me"] = float(left)
        out.update({f"hand:me:{name}": float(n) for name, n in held.items()})
        out.update({f"lib:me:{name}": float(n) for name, n in (self.deck - held).items()})
        return out

    def _play(self, hand: Sequence[str], bottom: Sequence[str], n: int) -> float:
        """The hand played out on the n-th order of the library (the same for every hand that has these cards)."""
        order = list((self.deck - Counter(hand) - Counter(bottom)).elements())
        order.sort()
        random.Random(1000 * self._seed + n).shuffle(order)
        root = self._root(hand)
        return float(self.tree.tours(dict(root), root, {"me": order, "opponent": []}, TURNS)[0])

    def _read(self, hand: Sequence[str]) -> float:
        """The hand as it stands, nothing played."""
        root = self._root(hand)
        return float(self.tree.note(root, root, "me"))

    def _root(self, hand: Sequence[str]) -> dict[str, float]:
        root = self.marking(hand)
        if self._played != (key := tuple(sorted(hand))) or self.tree.root is not self._from:
            self.tree.notes.clear()  # (the values are counted from the first turn of one hand)
            self.tree.coups.clear()
            self.tree.root = self._from = root
            self._played = key
        return root

    def splits(self, cards: Sequence[str], size: int, most: int = SHORTLIST) -> list[tuple[list[str], list[str]]]:
        """The best-looking ways to keep `size` of these cards: (kept, put on the bottom)."""
        if size >= len(cards):
            return [(list(cards), [])]
        found: dict[tuple[str, ...], tuple[list[str], list[str]]] = {}
        for out in combinations(range(len(cards)), len(cards) - size):
            kept = [c for i, c in enumerate(cards) if i not in out]
            found.setdefault(tuple(sorted(kept)), (kept, [cards[i] for i in out]))
        ranked = sorted(found.items(), key=lambda item: (-self._read(item[1][0]), item[0]))
        return [split for _, split in ranked[:most]]

    def weigh(self, cards: Sequence[str], size: int, *, seconds: float, playouts: int = PLAYOUTS,
              now: Callable[[], float] = time.perf_counter) -> tuple[Worth, list[str]] | None:
        """(what these cards are worth with `size` of them kept, the cards to put on the bottom); None when the time was too short to say."""
        until = now() + seconds
        ways = self.splits(cards, size)
        got: list[list[float]] = [[] for _ in ways]
        for n in range(playouts):
            for (kept, bottom), values in zip(ways, got, strict=True):
                if now() >= until:
                    break
                values.append(self._play(kept, bottom, n))
        done = [(Worth.of(v), way[1]) for v, way in zip(got, ways, strict=True) if len(v) == len(got[0]) and v]
        if not done or done[0][0].playouts < min(LEAST, playouts):
            return None
        return max(done, key=lambda x: x[0].mean)

    def prepare(self, seconds: float, now: Callable[[], float] = time.perf_counter) -> None:
        """What a mulligan to each size is worth: random hands, each played out once."""
        rng = random.Random(self._seed)
        for size, part in ((HAND - 1, 0.6), (HAND - 2, 0.4)):
            until, values = now() + part * seconds, list[float]()
            while now() < until and len(values) < 100:
                kept, bottom = self.splits(rng.sample(self._cards, HAND), size, 1)[0]
                values.append(self._play(kept, bottom, len(values)))
            if len(values) >= LEAST:
                self.after[size] = Worth.of(values)


def cards_it_finds(definition: Mapping[str, Any], deck: Sequence[Mapping[str, Any]]) -> set[str]:
    """The cards of the deck that this card's own rules can search its owner's library for."""
    asked: list[Any] = []

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            zone = node.get("zone")
            if node.get("kind") == "cards" and isinstance(zone, Mapping) and zone.get("kind") == "library":
                asked.append(node.get("where"))
            for part in node.values():
                walk(part)
        elif isinstance(node, (list, tuple)):
            for part in node:
                walk(part)

    walk(definition.get("rules"))
    return {str(c.get("name")) for c in deck for where in asked if matches(c, where if isinstance(where, Mapping) else None)}


class HandsAtHand:
    """The hands of a deck whose whole net is too large, each on a net of the cards that hand can reach (its own, the
    deck's lands, what they search for): `made` gives, for the names in a hand, the playouts on that net and the
    position of a first turn. The other cards of the library are drawn as cards the net does not know. A mulligan is
    worth what such hands are worth, read the same way: the two sides of the comparison miss the same things."""

    def __init__(self, made: Callable[[frozenset[str]], tuple[Any, Mapping[str, float]]], deck: Mapping[str, int], *,
                 seed: int = 11, first: bool = False) -> None:
        self.deck = Counter({name: int(n) for name, n in deck.items() if n > 0})
        self.after: dict[int, Worth] = {}
        self._made, self._first, self._seed = made, first, seed

    def of(self, cards: Sequence[str]) -> OpeningHands:
        tree, position = self._made(frozenset(cards))
        return OpeningHands(tree, position, self.deck, seed=self._seed, first=self._first)

    def weigh(self, cards: Sequence[str], size: int, *, seconds: float, playouts: int = PLAYOUTS,
              now: Callable[[], float] = time.perf_counter) -> tuple[Worth, list[str]] | None:
        """As `OpeningHands.weigh`; the net of the hand is made on the same time, a third of which is left at least."""
        until = now() + seconds
        hands = self.of(cards)
        return hands.weigh(cards, size, seconds=max(until - now(), seconds / 3), playouts=playouts, now=now)

    def splits(self, cards: Sequence[str], size: int, most: int = SHORTLIST) -> list[tuple[list[str], list[str]]]:
        return self.of(cards).splits(cards, size, most)


def prepare_at_hand(ways: Sequence[HandsAtHand], seconds: float, now: Callable[[], float] = time.perf_counter) -> None:
    """`OpeningHands.prepare` for hands that each need a net: every random hand serves both players' starts (`ways`)
    and both sizes."""
    rng, until = random.Random(ways[0]._seed), now() + seconds
    cards = [name for name, n in sorted(ways[0].deck.items()) for _ in range(n)]
    values: dict[tuple[int, int], list[float]] = {(i, size): [] for i in range(len(ways)) for size in (HAND - 1, HAND - 2)}
    n = 0
    while n < 100 and now() < until:
        seven = rng.sample(cards, HAND)
        for i, way in enumerate(ways):
            hands = way.of(seven)
            for size in (HAND - 1, HAND - 2):
                kept, bottom = hands.splits(seven, size, 1)[0]
                values[i, size].append(hands._play(kept, bottom, n))
        n += 1
    for (i, size), found in values.items():
        if len(found) >= LEAST:
            ways[i].after[size] = Worth.of(found)
