"""The combos of a decklist, and those one card away, read from the Rule IR (`combos`).

Two halves, after Karp and Miller. `combo_net` counts: on the linear net of the whole deck, which sets of
cards may hold a repetitive vector (`combo_sets`, no number of cards given in advance). `combo_machine` proves: it plays the candidate's
abilities until a position covers an earlier one of the same line with a strict gain. Only what is played is
reported as infinite.

A win that is no loop (empty my library, then win because it is empty) is a "winning" item, never an
infinite one, and only when the whole text that empties it leaves me alive and the library empty. No card name and no list of known combos is read here.

The search goes on until its budget of positions (or `seconds`) is spent, the likeliest sets first, and says
what it left: `search.complete` is true when no set of the net is undecided. A combo that needs cards of the
sideboard names them in `sideboard`. "Refuted" means that no line loops from the cards in play with
`combo_machine.STASH` mana: a loop that starts with more is not found. Not found either: loops that need a land, a particular size of board or an
opponent's action, and cards the Engine compiles only in part (`unread`).
"""

from __future__ import annotations

import heapq
import itertools
import re
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .combo_machine import Loop, Machine, _kind, _zone, walk
from .combo_net import Net
from .combo_sets import Sets

DEPTHS = (250, 600, 3000, 8000, 20000)
"""Positions tried per candidate: every candidate a little, then the ones left further. Most proofs of the exam
take less than 150 positions, the longest 421."""
PASSES = ((250, False), (150, True), (600, False), (600, True))
"""(positions, with a second copy of one card) for the cards that are not in the deck."""
MINIMAL, LARGER = (0, 1, 2, 3, 5), (4, 6, 7, 8, 9)
"""The order of the depths: a minimal set of the net is tried far before the sets a card larger are begun."""
ROOM = (16, 40)
"""(mana at the start, objects in play) when the smaller sets of a proved loop are played."""
ENDING = (16, 120)
"""The same when a payoff is played beside a proved loop: one that makes creatures fills the board."""
PROGRAM = 50
"""What a linear program costs, in positions."""
POOL_CARDS = 3
"""For the cards that are not in the deck: sets of so many cards at most."""
SETS_BUDGET, DECK_BUDGET, POOL_BUDGET = 200_000, 60_000, 60_000
"""Positions tried in all: for the minimal sets of the deck, for the larger ones, then for those one card away."""
SLICE = 30
"""Pool cards read in one net: a deck's event wakes the triggers of every card in the net."""
MOST_MISSING = 40
"""Items one card away reported at most."""

WORDS = {"mana": "mana", "damage": "damage", "turns": "turns", "mill": "mill", "tokens": "creature tokens",
         "ventures": "dungeon rooms", "life": "life", "draws": "card draw", "selfMill": "self-mill", "casts": "spell casts",
         "counters": "counters", "power": "power"}
WEIGHT = {"damage": 1.0, "turns": 1.0, "mill": 0.95, "tokens": 0.95, "mana": 0.85, "draws": 0.8, "power": 0.8,
          "life": 0.7, "counters": 0.7, "ventures": 0.75, "selfMill": 0.6, "casts": 0.6}
"""How close the gain is to a win."""
KILLS = frozenset(("damage", "turns", "mill", "tokens", "mana", "ventures"))
"""Gains that end the game, or nearly: no need to look for a card more."""
NOW = frozenset(("damage", "turns", "mill"))
"""Gains that end it without waiting for my next attack."""
LIFE = 20
"""The life I have to pay with, at the most cautious."""
DUNGEON = {"name": "Lost Mine of Phandelver", "rooms": [
    {"room": "Cave Entrance", "gives": {"scry": 1}}, {"room": "Mine Tunnels", "gives": {"treasure": 1}},
    {"room": "Dark Pool", "gives": {"damage": 1, "life": 1}}, {"room": "Temple of Dumathoin", "gives": {"draws": 1}}]}
"""A dungeon anyone may enter, by the way through it that takes life from the opponent: a rule of the game, no card of
a deck. The machine counts the rooms and does not play them."""
PAYS = {"dealDamage": "damage", "loseLife": "damage", "mill": "mill", "createTokens": "tokens", "modifyPowerToughness": "power",
        "putCounters": "counters"}
"""What an effect of a payoff can add to a loop."""
HARMLESS = frozenset(("chooseCardName", "bind", "revealFromTopUntilCount", "moveCards", "exilePermanent", "loseLife", "dealDamage", "shuffleZone"))
"""The effects `_empties_library` follows."""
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


def combos(cards: Sequence[Mapping[str, Any]], pool: Iterable[Mapping[str, Any]] = (),
           seconds: float | None = None) -> dict[str, Any]:
    """The combos of `cards` (compiled cards: `name`, `typeLine`, `manaCost`, `rules`...; `quantity` or one entry
    per copy; `section`: main when absent, commander, sideboard, any other is left out), and those one card of
    `pool` completes. `seconds`: look for the deck's own combos that long, instead of a number of positions; for
    those that need the sideboard, as long again."""
    began = time.perf_counter()
    commander = any(card.get("section") == "commander" for card in cards)
    copies: Counter[str] = Counter()
    known: dict[str, Mapping[str, Any]] = {}
    for card in cards:
        if card.get("section", "main") in {"main", "commander"}:
            copies[card["name"]] += int(card.get("quantity") or 1)
            known[card["name"]] = card
    aside: dict[str, Mapping[str, Any]] = {}
    for card in cards:
        if card.get("section") == "sideboard" and card["name"] not in known:
            copies[card["name"]] += int(card.get("quantity") or 1)
            aside[card["name"]] = card
    unread = sorted(n for n, c in {**aside, **known}.items() if not readable(c))
    deck = sorted(n for n, c in known.items() if n not in unread and _spell(c))
    side = sorted(n for n, c in aside.items() if n not in unread and _spell(c))
    others = {c["name"]: c for c in pool if c["name"] not in known and c["name"] not in aside and _spell(c) and readable(c)}
    definitions = {**others, **aside, **known}

    search = _Search(definitions, copies, commander, seconds)
    loops = search.deck(deck)
    items = [_item(loop, (), copies) for loop in loops]
    for item, loop in zip(items, loops, strict=True):
        item["evidence"].update(_sheet(loop, loops, definitions, deck, search.prover))
    items += _winning(definitions, deck, ())
    if side:
        more = search.deck([*deck, *side], frozenset(side))
        for loop in more:
            item = _item(loop, (), copies)
            item["evidence"].update(_sheet(loop, [*loops, *more], definitions, [*deck, *side], search.prover))
            items.append(_aside(item, side))
        items += [_aside({**item, "missing": []}, side) for item in _winning(definitions, deck, side)]
    missing = [_item(loop, tuple(c for c in loop.cards if c not in known), copies)
               for loop in search.pool(deck, sorted(others))]
    missing += _winning(definitions, deck, sorted(others)) if others else []
    items.sort(key=lambda i: (-i["score"], i["cards"]))
    missing.sort(key=lambda i: (-i["score"], i["cards"]))
    return {"kind": "combos", "version": 1, "items": items + missing[:MOST_MISSING], "unread": unread,
            "ms": round((time.perf_counter() - began) * 1000, 1),
            "search": {"candidates": search.candidates, "tried": search.tried, "complete": search.complete,
                       "every_set": search.every_set, "sideboard": bool(side),
                       "sizes": search.sizes, "undecided": search.undecided}}


def _aside(item: dict[str, Any], side: Sequence[str]) -> dict[str, Any]:
    """The item, saying which of its cards are in the sideboard."""
    needs = [c for c in item["cards"] if c in side]
    item["sideboard"] = needs
    item["title"] = item["title"].replace("One card away from a winning", "Winning") + f" (needs the sideboard: {', '.join(needs)})"
    item["why"] = [f"In the sideboard, not in the deck as it is: {', '.join(needs)}.", *item["why"]]
    return item


def _spell(card: Mapping[str, Any]) -> bool:
    return "Land" not in str(card.get("typeLine") or "") and bool(card.get("rules") or not card.get("oracleText"))


class _Search:
    """Candidates from the net, each proved or dropped by the machine."""

    def __init__(self, definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int],
                 commander: bool = False, seconds: float | None = None) -> None:
        self.copies = copies
        self.reader, self.prover = Machine(definitions), Machine(definitions)
        self.reader.harms = True  # Damage may be aimed at my own creatures.
        self.reader.commander = self.prover.commander = commander
        self.seconds = seconds
        self.found: dict[frozenset[str], frozenset[str]] = {}
        """Cards of a proved loop -> its gains."""
        self.candidates = self.tried = self.undecided = 0
        self.sizes: dict[str, dict[str, int]] = {}
        """Number of cards -> how many minimal sets of the net were proved, refuted (every position played) or left."""
        self.complete = self.every_set = True
        self.sets: Sets | None = None

    def deck(self, deck: Sequence[str], side: frozenset[str] = frozenset()) -> list[Loop]:
        """The minimal sets of the net first, whatever their size, each a little; then the sets one card larger
        than one that did not loop, or that loops without winning; then all of those left, further and further.
        `side`: only the sets that hold one of these cards, the others having been looked at."""
        self.sets = sets = Sets(Net(self.reader, deck, twice=[n for n in deck if self.copies.get(n, 0) > 1]))
        first, stop = self.prover.states, time.perf_counter() + (self.seconds or 0.0)
        out: list[Loop] = []
        verdict: dict[frozenset[str], str] = {}
        waiting: list[tuple[int, int, int, tuple[frozenset[str], int, int]]] = []
        order = itertools.count()

        def add(cards: frozenset[str], depth: int, apart: int) -> None:
            """`apart`: the cards added to a minimal set."""
            verdict[cards] = "left"
            heapq.heappush(waiting, (LARGER[depth] if apart else MINIMAL[depth], len(cards), next(order), (cards, depth, apart)))

        begun = [0]
        """Positions tried when the minimal sets were done with."""

        def spent() -> bool:
            if self.seconds is not None:
                return time.perf_counter() >= stop
            states = self.prover.states - first
            if not sets.complete or (waiting and waiting[0][0] < LARGER[0]):
                begun[0] = states
                return states + PROGRAM * sets.programs >= SETS_BUDGET
            return states - begun[0] >= DECK_BUDGET

        minimal = sets.minimal()
        while not spent():
            if not sets.complete and (not waiting or waiting[0][0] >= LARGER[0]):
                if (some := next(minimal, None)) is not None and (not side or some & side):
                    add(some, 0, 0)
                continue
            if not waiting:
                break
            _, _, _, (cards, depth, apart) = heapq.heappop(waiting)
            known = [gains for f, gains in self.found.items() if f <= cards]
            if cards in self.found or any(KILLS & gains for gains in known):
                del verdict[cards]  # A part of it wins already.
                continue
            # A part of it loops already: worth a word only when the loop now wins (a drain on infinite casts).
            enough = frozenset(WEIGHT.keys() - KILLS) if known else frozenset[str]()
            loop, cut = self._try(cards, DEPTHS[depth], enough)
            if loop is not None:
                loop = self._least(loop, enough)
                verdict[cards] = "proved"
                if frozenset(loop.cards) not in self.found:
                    self.found[frozenset(loop.cards)] = frozenset(dict(loop.gain))
                    out.append(loop)
            elif not cut:
                verdict[cards] = "refuted"
            elif depth + 1 < len(DEPTHS):
                add(cards, depth + 1, apart)
            if depth == 0 and (loop is None or not KILLS & dict(loop.gain).keys()):
                for larger in sets.beside(cards):
                    if larger not in verdict and (not side or larger & side):
                        add(larger, 0, apart + 1)
        left = sum(1 for how in verdict.values() if how == "left")
        self.undecided += left
        self.every_set = self.every_set and sets.complete
        self.complete = self.complete and sets.complete and not left
        self.candidates += len(verdict)
        self.tried += len(verdict) - left
        for cards in sets.found:
            if side and not cards & side:
                continue
            row = self.sizes.setdefault(str(len(cards)), {"proved": 0, "refuted": 0, "left": 0})
            row[verdict.get(cards, "left")] += 1
        return out

    def _try(self, cards: frozenset[str], positions: int, enough: frozenset[str]) -> tuple[Loop | None, bool]:
        """A loop of the cards, or of the cards with a second copy of one the deck plays twice; and, when there is
        none, whether a limit was met."""
        names, cut = tuple(sorted(cards)), False
        more = [(*names, n) for n in names
                if self.copies.get(n, 0) > 1 and "Legendary" not in self.prover.info(n).type_line]
        for objects in (names, *more):
            if loop := self.prover.loop(objects, positions, enough):
                return loop, False
            cut = cut or self.prover.cut
        return None, cut

    def _least(self, loop: Loop, enough: frozenset[str]) -> Loop:
        """The loop of fewer cards that gains as much, when a card can be taken away. Each smaller set is played, with
        more mana and more objects: the linear net does not see what doubles at each turn of a loop."""
        best = max(dict(loop.gain), key=lambda g: WEIGHT.get(g, 0.5))
        machine = self.prover
        usual = machine.stash, machine.most_objects
        for card in loop.cards if len(loop.cards) > 1 else ():
            machine.stash, machine.most_objects = ROOM
            try:
                smaller, _ = self._try(frozenset(loop.cards) - {card}, DEPTHS[1], enough)
            finally:
                machine.stash, machine.most_objects = usual
            if smaller is not None and best in dict(smaller.gain):
                return self._least(smaller, enough)
        return loop

    def pool(self, deck: Sequence[str], pool: Sequence[str]) -> list[Loop]:
        found: set[tuple[str, ...]] = set()
        for first in range(0, len(pool), SLICE):
            part = pool[first:first + SLICE]
            net = Net(self.reader, [*deck, *part], part)
            found.update(c for size in range(2, POOL_CARDS + 1) for c in net.candidates(size, frozenset(part)))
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
    if "ventures" in gains:
        why.append("Every four rooms finish the dungeon Lost Mine of Phandelver: by its Dark Pool the opponent loses 1 life "
                   "and you gain 1, and its last room makes you draw a card.")
    return {"cards": list(loop.cards), "missing": list(missing), "score": round(score, 3),
            "title": f"{'One card away from infinite' if missing else 'Infinite'} {what}: {names}", "why": why,
            "evidence": {"type": "infinite", "gain_per_loop": gains, "copies": dict(loop.copies),
                         "mana_to_start": loop.mana_to_start, "steps_per_loop": len(loop.steps),
                         "tokens_have_haste": loop.hasty, "uses": {card: list(how) for card, how in loop.uses},
                         "lands": loop.lands, "replay": dict(loop.replay), **({"dungeon": DUNGEON} if "ventures" in gains else {}),
                         "in_deck": {n: copies.get(n, 0) for n in loop.cards}}}


def _finishers(loop: Loop, definitions: Mapping[str, Mapping[str, Any]], deck: Sequence[str], machine: Machine) -> list[dict[str, Any]]:
    """The cards of the deck that turn the loop into a win, each with its ending played: a storm spell cast after the
    loop, or a permanent that each turn of it makes do something: a drain, creatures, a creature that grows. Whatever the
    loop, the same question is asked of every card of the deck. `proved` is false when the ending could not be played:
    the card is worth a look, no more."""
    gains, out = dict(loop.gain), []
    for name in deck:
        card = definitions[name]
        kinds = {_kind(n) for n in walk(card.get("rules"))}
        if "casts" in gains and any(_kind(n) == "keywordAbility" and _kind(n.get("ability")) == "storm" for n in walk(card.get("rules"))) \
                and kinds & {"createTokens", "dealDamage", "loseLife", "mill"}:
            ending = machine.storm(name)
            gives, hasty = ending or ({}, False)
            out.append({"card": name, "cost": card.get("manaCost"), "by": "storm", "proved": ending is not None, "gives": gives,
                        "now": bool(gives.keys() & NOW) or hasty})
        elif not gains.keys() & NOW and name not in loop.cards and ("triggeredAbility" in kinds or "mana" in gains and "activatedAbility" in kinds):
            pays = {PAYS[k] for k in kinds & PAYS.keys()}
            if paid := _paid(loop, name, pays, machine):
                gives, haste = paid
                out.append({"card": name, "cost": card.get("manaCost"), "by": "each loop", "proved": True, "gives": gives,
                            "haste": haste, "now": bool(gives.keys() & NOW) or haste == "all"})
            elif pays and machine.cut and machine.triggers_in(name, loop):
                out.append({"card": name, "cost": card.get("manaCost"), "by": "each loop", "proved": False, "gives": {}, "haste": "", "now": False})
    return sorted(out, key=lambda f: (not f["proved"], not f["now"], f["card"]))


def _paid(loop: Loop, name: str, kinds: set[str], machine: Machine) -> tuple[dict[str, float], str] | None:
    """What each turn of the loop gives more with the card in play, and which of the creatures it makes have haste
    ("all", "some", "none"; "" when it makes none). None when it gives nothing, or when it could not be played."""
    gains = dict(loop.gain)
    if not kinds:
        return None
    names = [n for n, k in loop.copies for _ in range(k)]
    new = kinds - gains.keys()
    usual, machine.stash, machine.most_objects = (machine.stash, machine.most_objects), *ENDING
    fuller = machine.loop((*names, name), DEPTHS[2], frozenset(WEIGHT.keys() - new) if new else frozenset(), beside=name)
    machine.stash, machine.most_objects = usual
    if fuller is None:
        return None
    gives = {k: v for k, v in fuller.gain if k in new and k != "tokens"}
    made, hasty = fuller.adds
    if made:
        gives["tokens"] = float(made)
    return (gives, "" if not made else "all" if hasty == made else "some" if hasty else "none") if gives else None


def _sheet(loop: Loop, loops: Sequence[Loop], definitions: Mapping[str, Mapping[str, Any]], deck: Sequence[str],
           machine: Machine) -> dict[str, Any]:
    """What a player asks of a combo: what can stand in for a piece, how it ends the game, and when."""
    cards = frozenset(loop.cards)
    best = max(dict(loop.gain), key=lambda g: WEIGHT.get(g, 0.5))
    instead: dict[str, list[str]] = {}
    for other in loops:
        theirs = frozenset(other.cards)
        if len(theirs) == len(cards) and len(theirs & cards) == len(cards) - 1 and best in dict(other.gain):
            instead.setdefault(next(iter(cards - theirs)), []).extend(theirs - cards)
    gains = dict(loop.gain)
    finishers = _finishers(loop, definitions, deck, machine)
    core = min((frozenset(o.cards) for o in loops if frozenset(o.cards) < cards), key=lambda c: (len(c), sorted(c)), default=cards)
    wins = sorted(gains.keys() & NOW)
    return {"payoffs": sorted(cards - core), "instead": {n: sorted(set(v)) for n, v in sorted(instead.items())}, "finishers": finishers,
            "wins_now": bool(wins) or ("tokens" in gains and loop.hasty),
            "wins_by": wins or (["tokens"] if "tokens" in gains else [])}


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
    """One of its abilities, followed to its end, exiles my whole library and leaves me alive with it empty."""
    return any(_exiles_library(rule) and _survived(rule) for rule in rules or [])


def _survived(rule: Mapping[str, Any]) -> bool:
    """Nothing in the text fills the library again, nor costs me life by the number of cards exiled, and I know every
    effect of it. What I do not know is refused: a false win is worse than a missed one."""
    lost = 0.0
    for effect in rule.get("effects") or []:
        kind = _kind(effect)
        if kind not in HARMLESS or (kind == "moveCards" and _zone(effect.get("to")) == "library"):
            return False
        if kind in {"loseLife", "dealDamage"}:
            amount = effect.get("amount") or {}
            if _kind(amount) != "integer":
                return False  # As many as the cards exiled: a library's worth of life.
            lost += float(amount.get("value") or 0)
    paid = [n for n in walk([rule.get("costs"), rule.get("additionalCosts")]) if _kind(n) == "payLife"]
    return not paid and lost < LIFE


def _exiles_library(rules: Any) -> bool:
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
