"""Winning lines that are neither a threat nor a loop: several cheap cards on one turn.

Two shapes, read from the cards and never from their names:

- **one event frees every copy** (`freed_copies`): a spell that costs nothing once an opponent has searched
  their library (Archive Trap). A card of the deck that makes them search frees all the copies at hand, so
  the line is worth as many copies as are cast that turn. A card that puts one more on top of the library
  (Scheming Symmetry finds it, Noxious Revival takes it back from the graveyard) and a card that draws it
  give one more copy;
- **a hand of lands put into play at once** (`land_bursts`): a permanent that puts every land of the hand
  into play (Manabond) and a spell that digs lands into the hand (Treasure Hunt). What it is worth is
  played on shuffled copies of the list: the lands that enter, the different names in play, and what the
  deck's own lands do with them (Field of the Dead, Dark Depths with Thespian's Stage).

Each is a `DeckLine`, so its odds at a position are the exact ones every other line has.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from .cast_profile import matches
from .deck_lines import DeckLine, Need, Way
from .land_play import card_behaviour
from .petri_ir import _event_cost, _searches
from .win import Push, impact

if TYPE_CHECKING:
    from .deck_lines import _PieceSearch

SHUFFLES = 400
"""The shuffled lists a burst of lands is played on, once per deck, always the same ones."""
OTHER_CARDS = 7
"""The other cards seen by the turn of the burst: five of the opening hand and two draws."""
LANDS_PLAYED = 2
"""The lands already played by then: they do not enter with the burst."""
MOST_COPIES = 3
CHEAP = 2
"""The most mana a card that helps the line may cost."""


def _rules(search: _PieceSearch, name: str) -> list[Mapping[str, Any]]:
    return [r for r in (search.definitions.get(name) or {}).get("rules") or [] if isinstance(r, Mapping)]


def _way(search: _PieceSearch, name: str) -> Way:
    return Way(name, int(search.cards[name]["profile"]["cost"]["total"]))


def _tops(search: _PieceSearch, card: str) -> dict[str, bool]:
    """The cheap spells that put a copy of `card` on top of my library: from it (True) or from my graveyard."""
    me = search.side
    out: dict[str, bool] = {}
    for edge in search.graph["edges"]:
        name = str((edge.get("provenance") or {}).get("card") or "")
        if edge["type"] != "moves" or edge["side"] != me or edge["to"] != f"res:{me}:library" or \
                edge.get("position") != "top" or name not in search.cards or name == card or \
                search.cards[name]["profile"]["permanent"] or _way(search, name).mana > CHEAP or \
                edge.get("filter") and not matches(search.cards[card], edge["filter"]):
            continue
        if edge["from"] == f"res:{me}:library":
            out[name] = True
        elif edge["from"] == f"res:{me}:graveyard":
            out.setdefault(name, False)
    return out


def freed_copies(search: _PieceSearch) -> Iterator[DeckLine]:
    """The lines of a spell one event makes free, by the number of copies cast."""
    for name, card in search.cards.items():
        asked = next((a for a in (_event_cost(alt.get("when"), "opponent") for alt in
                                  card["profile"].get("alternativeCosts") or []) if a), None)
        if asked is None or not asked[0].startswith("searched:") or card["profile"]["permanent"]:
            continue
        once, _ = search.push(name)
        frees = [n for n in search.cards if any("opponent" in _searches(r, "me", "opponent") for r in _rules(search, n))]
        if not once or not frees:
            continue
        draws = [n for n in search.cards if n != name and not search.cards[n]["profile"]["permanent"]
                 and _way(search, n).mana <= CHEAP and "draw" in card_behaviour(search.graph, search.side, n)["actions"]]
        tops = _tops(search, name)
        both = [n for n, found in tops.items() if found and n in frees]
        backs = [n for n, found in tops.items() if not found]
        copy, free = Need((Way(name),), stays=False), _need(search, frees)
        for copies in range(1, min(MOST_COPIES, search.deck.copies[name]) + 1):
            yield _copies(search, name, once, copies, [free, *[copy] * copies])
            if draws and both:  # what frees them finds one more, drawn at once
                yield _copies(search, name, once, copies + 1,
                              [_need(search, both), _need(search, draws), *[copy] * copies])
            if draws and backs and copies < MOST_COPIES:  # one already cast comes back
                yield _copies(search, name, once, copies + 1,
                              [free, _need(search, backs), _need(search, draws), *[copy] * copies])


def _need(search: _PieceSearch, names: Sequence[str]) -> Need:
    return Need(tuple(_way(search, n) for n in names), stays=False)


def _copies(search: _PieceSearch, name: str, once: Push, times: int, needs: Sequence[Need]) -> DeckLine:
    done = once.scaled(times)
    return DeckLine((name,), tuple(needs), impact(done, Push(), search.win), "freedCopies", done, Push())


def land_bursts(search: _PieceSearch) -> Iterator[DeckLine]:
    """The line of a permanent that puts the hand's lands into play, with a spell that digs for lands."""
    does = {n: card_behaviour(search.graph, search.side, n)["actions"] for n in search.cards}
    dumps = [n for n, a in does.items() if "dump" in a]
    digs = [n for n, a in does.items() if "reveal" in a and not search.cards[n]["profile"]["permanent"]]
    if not dumps or not digs:
        return
    lands = {n for n, c in search.cards.items() if c["profile"]["isLand"]}
    starts = search.starts()
    named = [(n.goal[0], int(n.condition["atLeast"]), n.impact) for n in starts
             if n.condition and n.condition.get("kind") == "distinctLandNames"]
    pairs = [([set(g.cards()) for g in n.groups], n.impact) for n in starts
             if n.family == "copy" and all(set(g.cards()) & lands for g in n.groups)]
    for dig in digs:
        size = _burst(search, dumps[0], dig, does[dig]["reveal"], lands, named, pairs)
        if size > 0:
            yield DeckLine((dumps[0], dig), (Need(tuple(_way(search, n) for n in dumps)), _need(search, [dig])),
                           size, "landBurst")


def _burst(search: _PieceSearch, dump: str, dig: str, reveal: Mapping[str, Any], lands: set[str],
           named: Sequence[tuple[str, int, float]], pairs: Sequence[tuple[Sequence[set[str]], float]]) -> float:
    """The mean share of the win of one burst."""
    rest = Counter(search.deck.copies)
    rest.subtract({dump: 1, dig: 1})
    deck = sorted(rest.elements())
    stops = {n: matches(search.cards[n], reveal.get("stop")) for n in rest if n in search.cards}
    rng = random.Random(f"{dump}+{dig}")
    total = 0.0
    for _ in range(SHUFFLES):
        rng.shuffle(deck)
        seen, left = deck[:OTHER_CARDS], int(reveal.get("amount") or 1)
        for card in deck[OTHER_CARDS:]:
            seen.append(card)
            left -= int(stops.get(card, True))
            if left <= 0:
                break
        there = Counter(c for c in seen if c in lands)
        enter = max(0, sum(there.values()) - LANDS_PLAYED)
        size = max((worth for groups, worth in pairs if enter and all(g & set(there) for g in groups)), default=0.0)
        for goal, least, each in named:
            if there[goal] and len(there) >= least:
                size = max(size, min(1.0, each * enter * there[goal]))
        total += size
    return total / SHUFFLES
