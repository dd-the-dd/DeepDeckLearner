"""The combos of a decklist, and those one card away, read from the Rule IR (`combos`).

Two halves, after Karp and Miller. `combo_net` counts: on the linear net of the whole deck, which sets of at
most `MAX_CARDS` cards may hold a repetitive vector. `combo_machine` proves: it plays the candidate's
abilities until a position covers an earlier one of the same line with a strict gain. Only what is played is
reported as infinite.

A win that is no loop (empty my library, then win because it is empty) is a "winning" item, never an
infinite one. No card name and no list of known combos is read here.

Not found: loops of four different cards or more, loops that need a land, a particular size of board or an
opponent's action, and cards the Engine compiles only in part (`unread`).
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .combo_machine import Loop, Machine, _kind, _zone, walk
from .combo_net import Net

MAX_CARDS = 3
"""Most different cards in a combo."""
PASSES = ((250, False), (150, True), (600, False), (600, True))
"""(positions tried per candidate, with a second copy of one card): every candidate a little, then the ones left
further. Most proofs of the exam take less than 150 positions, the longest 421."""
DECK_BUDGET, POOL_BUDGET = 60_000, 60_000
"""Positions tried in all: for the deck's own combos, then for those one card away."""
SLICE = 30
"""Pool cards read in one net: a deck's event wakes the triggers of every card in the net."""
MOST_MISSING = 40
"""Items one card away reported at most."""

WORDS = {"mana": "mana", "damage": "damage", "turns": "turns", "mill": "mill", "tokens": "creature tokens",
         "life": "life", "draws": "card draw", "selfMill": "self-mill", "casts": "spell casts",
         "counters": "counters", "power": "power"}
WEIGHT = {"damage": 1.0, "turns": 1.0, "mill": 0.95, "tokens": 0.95, "mana": 0.85, "draws": 0.8, "power": 0.8,
          "life": 0.7, "counters": 0.7, "selfMill": 0.6, "casts": 0.6}
"""How close the gain is to a win."""
KILLS = frozenset(("damage", "turns", "mill", "tokens", "mana"))
"""Gains that end the game, or nearly: no need to look for a card more."""
_REMINDER = re.compile(r"\([^()]*\)")


def readable(card: Mapping[str, Any]) -> bool:
    """The card's rules are compiled, all of them: as many rules as paragraphs of text at least."""
    text = str(card.get("oracleText") or "")
    rules = [r for r in card.get("rules") or [] if _kind(r) != "rulesMarker"]
    if not text:
        return True
    lines = [line for line in _REMINDER.sub("", text).split("\n") if line.strip() and not line.lstrip().startswith("•")]
    front, _, back = str(card.get("name") or "").partition(" // ")
    if front == back:  # one card printed on both sides: its text is there twice
        lines = lines[:(len(lines) + 1) // 2]
    return len(lines) <= len(rules)


def combos(cards: Sequence[Mapping[str, Any]], pool: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """The combos of `cards` (compiled cards: `name`, `typeLine`, `manaCost`, `rules`...; `quantity` or one entry
    per copy; a `section` other than main or commander is left out), and those one card of `pool` completes."""
    began = time.perf_counter()
    copies: Counter[str] = Counter()
    known: dict[str, Mapping[str, Any]] = {}
    for card in cards:
        if card.get("section", "main") in {"main", "commander"}:
            copies[card["name"]] += int(card.get("quantity") or 1)
            known[card["name"]] = card
    unread = sorted(n for n, c in known.items() if not readable(c))
    deck = sorted(n for n, c in known.items() if n not in unread and _spell(c))
    others = {c["name"]: c for c in pool if c["name"] not in known and _spell(c) and readable(c)}
    definitions = {**others, **known}

    search = _Search(definitions, copies)
    items = [_item(loop, (), copies) for loop in search.deck(deck)]
    items += _winning(definitions, deck, ())
    missing = [_item(loop, tuple(c for c in loop.cards if c not in known), copies)
               for loop in search.pool(deck, sorted(others))]
    missing += _winning(definitions, deck, sorted(others)) if others else []
    items.sort(key=lambda i: (-i["score"], i["cards"]))
    missing.sort(key=lambda i: (-i["score"], i["cards"]))
    return {"kind": "combos", "version": 1, "items": items + missing[:MOST_MISSING], "unread": unread,
            "ms": round((time.perf_counter() - began) * 1000, 1),
            "search": {"candidates": search.candidates, "tried": search.tried, "complete": search.complete}}


def _spell(card: Mapping[str, Any]) -> bool:
    return "Land" not in str(card.get("typeLine") or "") and bool(card.get("rules") or not card.get("oracleText"))


class _Search:
    """Candidates from the net, smallest first, each proved or dropped by the machine."""

    def __init__(self, definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int]) -> None:
        self.copies = copies
        self.reader, self.prover = Machine(definitions), Machine(definitions)
        self.reader.harms = True  # Damage may be aimed at my own creatures.
        self.found: dict[frozenset[str], frozenset[str]] = {}
        """Cards of a proved loop -> its gains."""
        self.candidates = self.tried = 0
        self.complete = True

    def deck(self, deck: Sequence[str]) -> list[Loop]:
        net = Net(self.reader, deck)
        return self._prove(sorted({c for size in range(1, MAX_CARDS + 1) for c in net.candidates(size)},
                                  key=lambda c: (len(c), c)), DECK_BUDGET)

    def pool(self, deck: Sequence[str], pool: Sequence[str]) -> list[Loop]:
        found: set[tuple[str, ...]] = set()
        for first in range(0, len(pool), SLICE):
            part = pool[first:first + SLICE]
            net = Net(self.reader, [*deck, *part], part)
            found.update(c for size in range(2, MAX_CARDS + 1) for c in net.candidates(size, frozenset(part)))
        return self._prove(sorted(found, key=lambda c: (len(c), c)), POOL_BUDGET)

    def _prove(self, candidates: Sequence[tuple[str, ...]], budget: int) -> list[Loop]:
        out = []
        end = self.prover.states + budget
        tried: set[tuple[str, ...]] = set()
        for positions, twice in PASSES:
            for cards in candidates:
                known = [gains for f, gains in self.found.items() if f <= set(cards)]
                if frozenset(cards) in self.found or any(KILLS & gains for gains in known):
                    continue
                if self.prover.states >= end:
                    self.complete = False
                    break
                tried.add(cards)
                # A part of it loops already: worth a word only when the loop now wins (a drain on infinite casts).
                loop = self._loop(cards, positions, twice, frozenset(WEIGHT.keys() - KILLS) if known else frozenset())
                if loop is not None:
                    self.found[frozenset(cards)] = frozenset(dict(loop.gain))
                    out.append(loop)
        self.candidates += len(candidates)
        self.tried += len(tried)
        return out

    def _loop(self, cards: tuple[str, ...], positions: int, twice: bool, enough: frozenset[str]) -> Loop | None:
        """A loop of the cards; `twice`: of the cards with a second copy of one the deck plays twice."""
        more = [(*cards, n) for n in cards
                if self.copies.get(n, 0) > 1 and "Legendary" not in self.prover.info(n).type_line]
        for names in more if twice else [cards]:
            if loop := self.prover.loop(names, positions, enough):
                return loop
        return None


def _item(loop: Loop, missing: tuple[str, ...], copies: Mapping[str, int]) -> dict[str, Any]:
    gains = dict(loop.gain)
    names = " + ".join(f"{n} x{k}" if k > 1 else n for n, k in loop.copies)
    best = sorted(gains, key=lambda g: -WEIGHT.get(g, 0.5))
    what = " and ".join(WORDS.get(g, g) for g in best[:2])
    # Fewer cards, less mana, more copies: the likelier to be assembled. A missing card costs a third.
    pieces = sum(k for _, k in loop.copies)
    likely = 1.0 - 0.1 * (pieces - 2) - 0.02 * min(loop.mana_to_start, 10)
    score = WEIGHT.get(best[0], 0.5) * max(0.3, min(1.0, likely)) * (0.67 if missing else 1.0)
    why = [f"Start with {', '.join(loop.start)}."]
    why += [f"Before the loop: {step}" for step in loop.setup]
    why += list(loop.steps)
    until = "until your library is empty" if gains.keys() & {"draws", "selfMill"} else "as often as you like"
    why.append("The position is at least as good as before, with more "
               + ", ".join(WORDS.get(g, g) for g in gains) + f": repeat {until}.")
    return {"cards": list(loop.cards), "missing": list(missing), "score": round(score, 3),
            "title": f"{'One card away from infinite' if missing else 'Infinite'} {what}: {names}", "why": why,
            "evidence": {"type": "infinite", "gain_per_loop": gains, "copies": dict(loop.copies),
                         "mana_to_start": loop.mana_to_start, "steps_per_loop": len(loop.steps),
                         "tokens_have_haste": loop.hasty,
                         "in_deck": {n: copies.get(n, 0) for n in loop.cards}}}


# -- winning combinations: an empty library -------------------------------------------------------------------------


def _mine(player: Any) -> bool:
    return _kind(player) in {"controllerOf", "you"}


def _my_library(zone: Any) -> bool:
    return isinstance(zone, Mapping) and _kind(zone) == "library" and _mine(zone.get("player"))


def _wins_when_empty(rules: Any) -> bool:
    """It wins the game on a comparison with the number of cards in my library, at its bottom."""
    for node in walk(rules):
        condition = node.get("condition") or {}
        if _kind(condition) != "compare" or not any(_kind(n) == "winGame" and _mine(n.get("player")) for n in walk(node)):
            continue
        sides = [("<=", condition.get("left")), (">=", condition.get("right"))]
        if any(isinstance(side, Mapping) and _kind(side) == "countCards" and _my_library(side.get("zone")) and condition.get("operator") == operator
               for operator, side in sides):
            return True
    return False


def _empties_library(rules: Any) -> bool:
    """It exiles my whole library: all of it, or down to a card whose name I choose (one I do not play)."""
    exiled = [n.get("cards") for n in walk(rules) if _kind(n) == "moveCards" and _zone(n.get("to")) == "exile"]
    if any(isinstance(c, Mapping) and _kind(c) == "cardsInZone" and _my_library(c.get("zone")) and not c.get("where") for c in exiled):
        return True
    revealed = {str(n.get("bind")) for n in walk(rules) if _kind(n) == "revealFromTopUntilCount"
                and _kind(n.get("where")) == "chosenCardName" and _my_library(n.get("zone"))}
    return any(str(n.get("binding")) in revealed for c in exiled if c for n in walk(c))


def _winning(definitions: Mapping[str, Mapping[str, Any]], deck: Sequence[str], pool: Sequence[str]) -> list[dict[str, Any]]:
    """Pairs of the deck, or of a deck card and a pool card when a pool is given."""
    names = [*deck, *pool]
    winners = [n for n in names if _wins_when_empty(definitions[n].get("rules"))]
    emptiers = [n for n in names if _empties_library(definitions[n].get("rules"))]
    out = []
    for winner in winners:
        for emptier in emptiers:
            missing = [n for n in (emptier, winner) if n in set(pool)]
            if winner == emptier or len(missing) != bool(pool):
                continue
            draws = any(_kind(n) == "replaceDraw" for n in walk(definitions[winner].get("rules")))
            last = f"With {winner} on the battlefield, draw a card: you win the game." if draws else \
                f"{winner} finds no card in your library: you win the game."
            out.append({"cards": [emptier, winner], "missing": missing, "score": 0.67 if missing else 1.0,
                        "title": f"{'One card away from a winning' if missing else 'Winning'} combination: {emptier} + {winner}",
                        "why": [f"{emptier} exiles your whole library.", last],
                        "evidence": {"type": "winning", "copies": {emptier: 1, winner: 1}}})
    return out
