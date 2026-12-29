"""Which cards carry a deck's plan, which ones work together and why, and which do nothing for it.

`synergies(cards)` reads the Rule IR only. Two measures, both exact odds, no games played:

- **the plan** is the deck's winning lines (`effect_graph.deck_lines`), each worth its impact times the
  odds that it is assembled over the first turns. A card is worth the mean of two losses: every copy of
  it becomes a blank while its substitutes stay, and the same once its substitutes are gone (one of
  four reanimation targets is not worth nothing). A line of several pieces is a package;
- **a link** is read from the deck's Petri net (`card_links`): one card's transition puts tokens in a
  place (a hub) that another card's transition takes from, tests or waits on, filters agreeing. It is worth how much less often the need is met once
  they are gone, times what the card in need is worth to the plan.

Both are in the same unit: a share of what the deck's best card is worth to the plan.

Two families of ways to win are not in the lines and are read from the rows here (`engines`): a trigger on
being targeted fed by a target that costs nothing (it repeats as often as wanted), and a storm spell
fed by cards that give more mana than they cost. Such mana is also linked to the costly cards of the plan
(`fuel_items`); the mana of lands and creatures never is.

`plan` says whether the plan was understood. When it was not (`thin`), no card is said to carry it.

A link is not a synergy by itself. A need that many cards of the game meet (any card in hand, any
creature: `common_needs.json`, a count over the card table) is left out, and one that every card of
the deck meets loses little when one of them goes. Needs of mana and life are never links.

A card is said to do little only when all of its rules are read, no line needs it, it meets no need
and has none met, and it neither answers the opponent, draws, finds, protects nor makes mana.
Interaction is listed on its own ("answers"), with what it answers.
"""

from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import combinations
from math import comb
from pathlib import Path
from typing import Any

from ..effect_graph.deck_lines import DeckLine, DeckLines, Need, Seen, Way
from ..effect_graph.factors import filter_label
from .card_links import (
    Row,
    card_links,
    card_object,
    is_need,
    need_key,
    object_matches,
    objects_of,
    supplies,
    unread_parts,
)

TURNS = 6
"""The turns the plan's odds are averaged over."""
MAX_LINES = 60
MAX_KINDS = 5
"""Kinds of cards (by the needs they meet and their mana) a line's odds are summed over exactly."""
LOOK = 11
"""Cards seen by turn 5 on the play: what a need is met from."""
SCALE = 3
"""A need that grows with each object is read as the mean odds of having 1, 2 and 3 of them."""
COMMON = 0.3
"""A need this share of all cards meets says nothing about two of them."""
BASE_WORTH = 0.25
"""What a card no line needs is worth, as a share of the best card: its links still count for something."""
CARRIES = 0.5
LITTLE = 0.05
"""Under this share of the best card's worth, links included, a card does little."""
UNFED = 0.5
"""A card with one rule nothing feeds may still do the rest of what it says."""
SHOWN = 8
MIN_SCORE = 0.05
SIDE_SECTIONS = {"sideboard", "considering", "maybeboard"}
REPEATED = 1.0
"""What a trigger repeated at will is worth, in wins, when another card uses what it makes; half if none does."""
STORM = 0.75
FUEL_CARDS = 3
"""Cards that pay for more spells a storm turn is asked to hold."""
FUEL_COPIES = 6
COSTLY = (3, 6)
"""The mana values one-shot mana is for: under it a land does, over it the card is not cast."""
CLOCK = 0.3
"""A way to win worth less is no plan."""
UNEXPLAINED = 0.5
UNREAD = 0.25
BASICS = {"Plains", "Island", "Swamp", "Mountain", "Forest"}
SUPPORT_HUBS = {"me:mana", "me:untapped", "me:hand", "me:landDrops", "me:turns", "me:win"}
SUPPORT_HOW = {"cantBeCountered", "ward", "preventDamage", "playerHexproof", "grantPlayerProtection", "castFree",
               "castPermission", "phaseOutPermanent", "costsLess"}
IGNORED_PLACES = {"exile", "win", "turns", "landDrops"}
IGNORED_HOW = {"atMost", "setLandSubtype", "loseAllAbilities", "replaceGraveyardDestination", "minimumCastingMana",
               "prohibitPlayerAction", "prohibitDraw", "transformPermanent", "setPower", "castFromExile", "setCardTypes",
               "exileSource"}
"""Not needs: an upper bound, or what a card does to its own side as a drawback."""
SCALING = {"boost", "permanents", "cards", "distinctNames", "distinctCardTypes", "spellsCast", "costsLess", "arrives", "dies",
           "cast", "leaves", "landPlay", "draw"}

COMMON_NEEDS: dict[str, float] = json.loads((Path(__file__).parent / "common_needs.json").read_text(encoding="utf-8"))
"""The share of all cards that meet each common need (`card_links.common_needs` over the compiled pool)."""


# -- reading the deck ------------------------------------------------------------------------------


def _counted(cards: Iterable[Mapping[str, Any]]) -> Counter[str]:
    """The copies of each name. An entry holds its `quantity`, or stands for one copy of it: the Engine's
    compiled lists repeat the entry once per copy, each with the whole quantity."""
    entries: dict[tuple[str, str], list[int]] = defaultdict(list)
    for card in cards:
        printing = str(card.get("entryId") or card.get("scryfallId") or card.get("id") or "")
        entries[str(card.get("name")), printing].append(max(1, int(card.get("quantity") or card.get("copies") or 1)))
    out: Counter[str] = Counter()
    for (name, _), held in entries.items():
        out[name] += len(held) if len(held) > 1 and set(held) == {len(held)} else sum(held)
    return out


def _land(card: Mapping[str, Any]) -> bool:
    return "Land" in str(card.get("typeLine") or "").split("—")[0]


class _Deck:
    def __init__(self, cards: Sequence[Mapping[str, Any]], links: Mapping[str, Sequence[Row]] | None) -> None:
        self.cards: dict[str, Mapping[str, Any]] = {}
        self.side: dict[str, Mapping[str, Any]] = {}
        main = []
        for card in cards:
            aside = card.get("isSideboard") or str(card.get("section") or "main").lower() in SIDE_SECTIONS
            (self.side if aside else self.cards).setdefault(str(card.get("name")), card)
            if not aside:
                main.append(card)
        self.copies = _counted(main)
        self.size = sum(self.copies.values())
        self.rows: dict[str, Sequence[Row]] = {n: (links or {}).get(n) or card_links(c) for n, c in self.cards.items()}
        self.objects = objects_of(row for rows in self.rows.values() for row in rows)
        self.lands = {n for n, c in self.cards.items() if _land(c)}
        self.unread = sorted(n for n, c in self.cards.items() if not c.get("rules") and not (
            n in self.lands and any(t in str(c.get("typeLine")) for t in BASICS)))


@lru_cache(maxsize=65536)
def _at_least(copies: int, size: int, seen: int, n: int) -> float:
    """P(at least `n` of `copies` among `seen` cards of `size`)."""
    seen = min(seen, size)
    if copies < n:
        return 0.0
    return 1.0 - sum(comb(copies, k) * comb(size - copies, seen - k) for k in range(n)) / comb(size, seen)


# -- ways to win read from the rows ------------------------------------------------------------------


@dataclass(frozen=True)
class Engine:
    """A way to win the lines do not hold, and what it leads to."""

    line: DeckLine
    title: str
    why: tuple[str, ...]
    uses: tuple[str, ...] = ()
    """The cards that turn what it makes into a win."""


def _mana_value(deck: _Deck, name: str) -> int:
    return next((int(row["object"]["manaValue"]) for row in deck.rows[name] if row["rule"] == -1 and row.get("object")), 0)


def fuel(deck: _Deck) -> dict[str, tuple[int, bool]]:
    """The nonland cards that give more mana than they cost the turn they are played (a ritual, a petal, not
    a creature that waits a turn): how much more, and whether they are cast."""
    out: dict[str, tuple[int, bool]] = {}
    for name, rows in deck.rows.items():
        if name in deck.lands or deck.cards[name].get("isToken"):
            continue
        creature = "Creature" in str(deck.cards[name].get("typeLine"))
        for row in rows:
            if row["how"] != "addMana" or row["ability"] not in {"spellAbility", "manaAbility"}:
                continue
            held = row["zone"] == "hand"
            if creature and not held:
                continue
            gain = int(row["amount"] or _mana_value(deck, name) + 1) - (0 if held else _mana_value(deck, name))
            if gain > 0:
                out[name] = max(out.get(name, (0, False)), (gain, not held))
    return out


def _uses(deck: _Deck, reader: str, rule: int, common: Mapping[str, float]) -> list[str]:
    """The cards that wait for what a rule of `reader` makes: an uncommon need of the hub it fills, or a
    win once the library is empty."""
    made = [row for row in deck.rows[reader] if row["rule"] == rule and row["direction"] == "produces"]
    drains = any(row.get("other") == "me:library" for row in made)
    out = []
    for name, rows in deck.rows.items():
        if name == reader or name in deck.lands:
            continue
        waits = any(is_need(n) and common.get(need_key(n), 0.0) < COMMON and not _ignored(n, name, deck, common)
                    and supplies(n, made, deck.objects) for n in rows)
        wins = drains and any(r["hub"] == "me:win" and r["direction"] == "produces" for r in rows) \
            and any(r["hub"] == "me:library" and r["direction"] == "reads" for r in rows)
        if waits or wins:
            out.append(name)
    return out


def engines(deck: _Deck, common: Mapping[str, float]) -> list[Engine]:
    out = []
    for name, rows in deck.rows.items():
        for row in rows:
            if row["hub"] != "me:targeted" or row["direction"] != "triggers on" or row["limit"]:
                continue
            made = [r for r in rows if r["rule"] == row["rule"] and r["direction"] == "produces" and r["hub"] in PLACES]
            free = [n for n, other in deck.rows.items() if n != name and (r := supplies(row, other, deck.objects)) and r["amount"] is None]
            if not free or not made:
                continue
            uses = _uses(deck, name, row["rule"], common)
            ways = tuple(Way(n, _mana_value(deck, n)) for n in free)
            line = DeckLine((name,), (Need((Way(name, _mana_value(deck, name)),)), Need(ways)), REPEATED if uses else REPEATED / 2, "repeat")
            does = f"{'fills' if made[0]['hub'] == 'me:graveyard' else 'feeds'} {PLACES[made[0]['hub']]}"
            why = [f"{_names(free, 5)} can target {_names([name])} for free, again and again.", f"Each time, {_names([name])} {does}."]
            if uses:
                why.append(f"{_names(uses, 5)} {'uses' if len(uses) == 1 else 'use'} what that brings.")
            out.append(Engine(line, f"{_names(free)} {'targets' if len(free) == 1 else 'target'} {_names([name])} for free, which {does}", tuple(why), tuple(uses)))
    storm = {n for n, rows in {**deck.rows, **{n: card_links(c) for n, c in deck.side.items() if c.get("rules")}}.items()
             if any(r["how"] == "copyStackItem" and any(o["rule"] == r["rule"] and o["how"] == "spellsCast" for o in rows) for r in rows)
             and any(r["hub"] in {"opponent:life", "opponent:library"} or r["how"] == "createTokens" for r in rows)}
    main = [n for n in storm if n in deck.cards]
    wishes = [n for n, rows in deck.rows.items() if any(
        r["hub"] == "me:sideboard" and r["direction"] == "consumes" and any(
            object_matches(card_object(deck.side[s]), r["filter"]) for s in storm if s in deck.side) for r in rows)]
    burst = {n: gain for n, (gain, cast) in fuel(deck).items() if cast}
    if main or wishes:
        ends = (*(Way(n, _mana_value(deck, n)) for n in sorted(main)), *(Way(n, _mana_value(deck, n) + 2, finds=True) for n in sorted(wishes)))
        if sum(deck.copies[n] for n in burst) >= FUEL_COPIES:
            each = Need(tuple(Way(n) for n in sorted(burst)), stays=False)
            goal = tuple(w.card for w in ends)
            out.append(Engine(DeckLine(goal, (Need(ends, stays=False), *[each] * FUEL_CARDS), STORM, "storm"),
                              f"{_names(sorted(burst, key=lambda n: -burst[n]))} pay for a storm turn that ends with {_names(goal)}",
                              (f"{_names(sorted(burst, key=lambda n: -burst[n]), 6)} give more mana than they cost, so each is one more spell this turn.",
                               *([f"{_names(sorted(main))} {'is' if len(main) == 1 else 'are'} copied once for every spell cast before."] if main else []),
                               *([f"{_names(sorted(wishes))} {'finds' if len(wishes) == 1 else 'find'} such a spell in the sideboard."] if wishes else []))))
    return out


def fuel_items(deck: _Deck, plan: Plan) -> list[dict[str, Any]]:
    """One-shot mana and the costly cards of the plan it pays for."""
    burst = fuel(deck)
    put = {c for line in plan.lines.lines if line.family in {"reanimation", "fromHand", "permission"} for c in line.goal}
    costly = sorted((n for n in deck.cards if n not in deck.lands and n not in burst and n not in put and plan.share(n) >= CARRIES
                     and COSTLY[0] <= _mana_value(deck, n) <= COSTLY[1]), key=lambda n: (-plan.share(n), n))
    if not burst or not costly:
        return []
    copies = sum(deck.copies[n] for n in burst)
    met = _at_least(copies, deck.size - 1, LOOK - 1, 1)
    gain = sum(g * deck.copies[n] for n, (g, _) in burst.items()) / copies
    payers = sorted(burst, key=lambda n: (-burst[n][0] * deck.copies[n], n))
    best = costly[0]
    return [{
        "type": "pair" if len(payers) == len(costly) == 1 else "package", "cards": [*costly[:4], *payers][:SHOWN], "missing": [],
        "score": plan.share(best) * met * min(1.0, gain / _mana_value(deck, best)),
        "title": f"{_names(payers)} {'pays' if len(payers) == 1 else 'pay'} early for {_names(costly)}",
        "why": [f"{_names(payers, 6)} {'gives' if len(payers) == 1 else 'give'} more mana than {'it costs' if len(payers) == 1 else 'they cost'}, {gain:.1f} on average.",
                *(f"{n.split(' // ')[0]} costs {_mana_value(deck, n)}." for n in costly[:3]),
                f"One of the {copies} is there {round(100 * met)}% of the time by turn 5."],
        "evidence": {"source": "mana", "met": round(met, 4), "gain": round(gain, 2), "readers": costly, "suppliers": {n: deck.copies[n] for n in payers}},
    }]


# -- the plan ----------------------------------------------------------------------------------------


class Plan:
    """The deck's lines read from an opening hand, with cards or lines taken away."""

    def __init__(self, deck: _Deck, common: Mapping[str, float]) -> None:
        self.deck = deck
        spread = [{**c, "isSideboard": False, "section": "main", "quantity": 1} for n, c in deck.cards.items() for _ in range(deck.copies[n])]
        found = DeckLines.of_deck(spread, max_lines=MAX_LINES)
        self.engines = engines(deck, common)
        self.lines = DeckLines([*found.lines, *(e.line for e in self.engines)], lands=found.lands or deck.lands, tutors=found.tutors,
                               costs=found.costs or {n: _mana_value(deck, n) for n in deck.cards}, turns=TURNS, card_cost=found.card_cost)
        for line, needs in self.lines._needs.items():
            self.lines._needs[line] = self._levelled(needs)
        self.uses = {id(line): {w.card for need in self.lines._needs[line] for w in need.ways} | set(self.lines.lands) for line in self.lines.lines}
        real = [line for line in self.lines.lines if line.impact >= CLOCK]
        self.ways = real or self.lines.lines
        """The lines the plan is measured on: the weak ones only when there is nothing else."""
        self.worths: dict[tuple[int, frozenset[str]], float] = {}
        self.whole = self.goals()
        self.total = sum(self.whole.values())
        self.alone = {n: self.total - sum(self.goals({n}).values()) for n in self.lines.pieces if n in deck.cards}
        """What the plan loses without each card, its substitutes still there."""
        self.loss = {n: (lost + self.last(n)) / 2 for n, lost in self.alone.items()}
        self.best = max((v for n, v in self.loss.items()), default=0.0)

    def _levelled(self, needs: tuple[Need, ...]) -> tuple[Need, ...]:
        """The needs as they are, or with the mana of like cards made equal when they hold too many kinds:
        the exact odds sum over the draws of every kind. The two kinds nearest in mana that meet the same
        needs become one, at the average of their copies."""
        found: dict[str, dict[int, int]] = defaultdict(dict)
        for i, need in enumerate(needs):
            for way in need.ways:
                found[way.card][i] = way.mana
        kinds: dict[tuple[tuple[int, int], ...], set[str]] = defaultdict(set)
        for card, meets in found.items():
            kinds[tuple(sorted(meets.items()))].add(card)

        def copies(kind: tuple[tuple[int, int], ...]) -> int:
            return sum(self.deck.copies[c] for c in kinds[kind])

        while len(kinds) > MAX_KINDS:
            near = [(sum(abs(x - y) for (_, x), (_, y) in zip(p, q, strict=True)), min(copies(p), copies(q)), p, q)
                    for p, q in combinations(sorted(kinds), 2) if [i for i, _ in p] == [i for i, _ in q]]
            if not near:
                break
            _, _, p, q = min(near)
            m, n = copies(p), copies(q)
            both = tuple((i, round((x * m + y * n) / max(1, m + n))) for (i, x), (_, y) in zip(p, q, strict=True))
            cards = kinds.pop(p) | kinds.pop(q)
            kinds[both] |= cards
        mana = {(card, i): x for kind, cards in kinds.items() for card in cards for i, x in kind}
        return tuple(replace(need, ways=tuple(replace(w, mana=mana[w.card, i]) for w in need.ways)) for i, need in enumerate(needs))

    def worth(self, line: DeckLine, without: Iterable[str] = ()) -> float:
        gone = frozenset(without) & self.uses[id(line)]  # (a card the line has no use for changes nothing)
        key = (id(line), gone)
        if key not in self.worths:
            self.worths[key] = self._worth(line, gone)
        return self.worths[key]

    def _worth(self, line: DeckLine, gone: frozenset[str]) -> float:
        library = {n: k for n, k in self.deck.copies.items() if n not in gone}  # (a card gone is a blank: same size)
        odds = self.lines.assembled(line, Seen({}, {}, {}, library, self.deck.size, 7))
        return line.impact * sum(odds) / len(odds)

    def goals(self, without: Iterable[str] = (), dropped: DeckLine | None = None) -> dict[tuple[str, ...], float]:
        """What each goal is worth: its best line."""
        out: dict[tuple[str, ...], float] = {}
        for line in self.ways:
            if line is not dropped:
                out[line.goal] = max(out.get(line.goal, 0.0), self.worth(line, without))
        return out

    def last(self, card: str) -> float:
        """What the plan loses without the card when it has no substitute left: the worth of its goals, the
        other cards of its roles gone."""
        out: dict[tuple[str, ...], float] = {}
        for line in self.ways:
            roles = [{w.card for w in need.ways} for need in line.needs]
            if any(card in role for role in roles):
                others = {c for role in roles if card in role for c in role} - {card}
                out[line.goal] = max(out.get(line.goal, 0.0), self.worth(line, others))
        return max(sum(out.values()), self.alone[card])

    def share(self, card: str) -> float:
        """What the plan loses without the card, as a share of the best card's."""
        return self.loss.get(card, 0.0) / self.best if self.best else 0.0


FAMILY_TEXT = {
    "reanimation": "brings back from the graveyard", "fromHand": "puts into play from hand", "permission": "casts for free",
    "copy": "becomes a copy without the counters of", "loop": "loop with", "stopper": "stops the drawback of",
    "deathTrigger": "turns into damage the death of", "fling": "turns into damage the power of",
    "powerToCards": "turns into cards the power of", "pumpToDamage": "pumps", "altWin": "sets up the win of",
}


def _names(names: Sequence[str], limit: int = 3) -> str:
    shown = [n.split(" // ")[0] for n in names[:limit]]
    if len(names) > limit:
        return ", ".join(shown) + f" and {len(names) - limit} more"
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + f" and {shown[-1]}" if shown else ""


def _verb(names: Sequence[str], text: str) -> str:
    """The singular verb of a phrase, made plural after several names."""
    if len(names) < 2:
        return text
    first, _, rest = text.partition(" ")
    plural = first[:-2] if first.endswith("shes") else first[:-1] if first.endswith("s") else first
    return f"{plural} {rest}".strip()


def line_items(plan: Plan) -> list[dict[str, Any]]:
    """One item per line of several pieces: what the plan loses without it."""
    items = []
    for engine in plan.engines if plan.best else []:
        line = engine.line
        held = list(dict.fromkeys(tuple(w.card for w in need.ways) for need in line.needs))
        members = list(dict.fromkeys([*(c for role in held for c in role[:4]), *engine.uses]))
        items.append({
            "type": "pair" if len(members) == 2 else "package", "cards": members, "missing": [], "score": min(1.0, plan.worth(line) / plan.best),
            "title": engine.title, "why": list(engine.why),
            "evidence": {"source": "line", "family": line.family, "lineWorth": round(plan.worth(line), 4), "planTotal": round(plan.total, 4),
                         "assumedImpact": line.impact, "roles": [list(role) for role in held], "uses": list(engine.uses),
                         "readers": [line.family, *line.goal]},
        })
    for line in plan.lines.lines:
        if len(line.needs) < 2 or not plan.best or line.family in {"repeat", "storm"}:
            continue
        roles = [[w.card for w in need.ways if w.card in plan.deck.cards] for need in line.needs]
        goal = [c for c in line.goal if c in plan.deck.cards]
        makers = [c for role in roles for c in role if c not in goal]
        cards = list(dict.fromkeys([*makers, *goal]))
        if len(cards) < 2:
            continue
        worth = plan.worth(line)
        lost = plan.total - sum(plan.goals(dropped=line).values())
        verb = FAMILY_TEXT.get(line.family, "works with")
        if line.family == "altWin":  # (the win card, the card that sets it up)
            title = f"{_names(goal[1:])} {verb} {_names(goal[:1])}"
        elif line.family == "loop" or not makers:
            title = f"{_names(cards, 4)} repeat each other's abilities for free"
        elif roles[0] and any(c in makers for c in roles[0]):
            title = f"{_names(roles[0])} {_verb(roles[0], verb)} {_names(goal)}"
        else:
            title = f"{_names(list(dict.fromkeys(makers)))} {_verb(makers, verb)} {_names(goal)}"
        why = [f"One of: {_names(role, 5)}." if len(role) > 1 else f"{role[0]}." for role in roles if role]
        why.append(f"With all of them it is worth {round(100 * line.impact)}% of a win; without one, this way to win is gone.")
        items.append({
            "type": "pair" if len(cards) == 2 else "package", "cards": cards, "missing": [],
            "score": min(1.0, worth / plan.best), "title": title, "why": why,
            "evidence": {"source": "line", "family": line.family, "planLoss": round(lost, 4), "lineWorth": round(worth, 4),
                         "planTotal": round(plan.total, 4), "roles": roles, "readers": [line.family, *sorted(set(makers))]},
        })
    return items


# -- links ---------------------------------------------------------------------------------------------


def _ignored(row: Row, card: str, deck: _Deck, common: Mapping[str, float]) -> bool:
    side, _, place = str(row["hub"]).partition(":")
    if row["direction"] == "reads" and any(o["arc"] == "inhibit" and (o["rule"], o["hub"]) == (row["rule"], row["hub"]) for o in deck.rows[card]):
        return True  # it wants few of them
    if row["how"] in IGNORED_HOW or place in IGNORED_PLACES or place.startswith("counters") or side == "opponent" and place != "graveyard":
        return True
    if row["filter"] and row["filter"].get("kind") == "self" or place == "untapped" and card in deck.lands:
        return True  # (every untap effect would name every land)
    if row["how"] == "tap" and any(o["rule"] == row["rule"] and o["how"] in {"sacrificeSelf", "exileSource"} for o in deck.rows[card]):
        return True  # it is gone once used
    if row.get("object") and row["hub"] == "me:battlefield":
        return True  # it moves itself from there: no other card helps
    words = set(filter_label(row.get("filter")).replace(" or ", " ").split())
    if words == {"Land"} and place in {"battlefield", "hand"} and row["direction"] != "triggers on" and not row.get("least"):
        return True  # every deck has lands
    if words <= BASICS | {"Land", "Basic", "non-Basic"} and words and (card in deck.lands or words & {*BASICS, "Basic"}):
        return True  # the mana base
    # a card of any graveyard: mine, unless any card of mine would do
    return row["hub"] == "opponent:graveyard" and any(
        row["path"] == other["path"] and other["hub"] == "me:graveyard" and common.get(need_key(other), 0.0) < COMMON
        for other in deck.rows[card])


PLACES = {"me:graveyard": "your graveyard", "me:battlefield": "the battlefield", "me:hand": "your hand",
          "me:library": "your library", "me:stack": "the stack", "opponent:graveyard": "the opponent's graveyard"}


PLURALS = {"Sorcery": "sorceries", "Land": "lands", "Creature": "creatures", "Artifact": "artifacts", "Instant": "instants",
           "Enchantment": "enchantments", "Planeswalker": "planeswalkers"}
READS = {"manaValueOf": "mana value", "powerOf": "power", "toughnessOf": "toughness"}
BOUNDS = {"<=": "{} or less", ">=": "{} or more", "==": "{}", "<": "less than {}", ">": "more than {}", "!=": "other than {}"}


def _parts(where: Mapping[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """(adjectives, nouns, what follows) of a filter."""
    kind, value = where.get("kind"), str(where.get("value"))
    if kind == "and":
        found = [_parts(w) for w in where.get("operands") or []]
        return [a for p in found for a in p[0]], [n for p in found for n in p[1]], [t for p in found for t in p[2]]
    if kind == "or":
        found = [_parts(w) for w in where.get("operands") or []]
        for i in (0, 2):  # "white or blue", "with mana cost {0} or with mana cost {1}"
            if all(p[i] and not any(p[j] for j in range(3) if j != i) for p in found):
                words = [" or ".join(" ".join(p[i]) for p in found)]
                return (words, [], []) if i == 0 else ([], [], words)
        return [], [" or ".join(dict.fromkeys(say(w) for w in where.get("operands") or []))], []
    if kind == "not":
        inner = _parts(where.get("operand") or {})
        single = {plural: word.lower() for word, plural in PLURALS.items()}
        return ["non" + single.get(w, w.removesuffix(" cards").removesuffix("s") if w == "tokens" else w)
                for w in [*inner[0], *(n.removesuffix(" cards") for n in inner[1])]], [], []
    if kind in {"cardTypeContains", "subtypeContains"}:
        return [], [PLURALS.get(value, f"{value} cards")], []
    if kind in {"typeLineContains", "colorContains"}:
        return [value.lower()], [], []
    if kind == "manaCostEquals":
        return [], [], [f"with mana cost {value}"]
    if kind == "hasKeyword":
        return [], [], [f"with {value}"]
    if kind == "isToken":
        return [], ["tokens"], []
    if kind == "isPermanentCard":
        return [], ["permanent cards"], []
    if kind == "compare":
        left, right = where.get("left") or {}, where.get("right") or {}
        if left.get("kind") == "colorCountOf" and right.get("value") == 0:
            return ["colorless"], [], []
        amount = BOUNDS.get(str(where.get("operator")), "{}").format(right.get("value", "a set number"))
        return [], [], [f"with {READS.get(str(left.get('kind')), 'a number')} {amount}"]
    simple = {"isLegendary": "legendary", "isTapped": "tapped", "isAttacking": "attacking", "isColorless": "colorless"}
    return ([simple[str(kind)]] if kind in simple else []), [], []


def say(where: Any) -> str:
    """A filter in plain words: "legendary creatures", "artifacts with mana cost {0}"."""
    adjectives, nouns, after = _parts(where or {})
    if len(nouns) > 1:  # "Merfolk creatures", "artifact creatures"
        nouns = [" ".join([*(n.removesuffix(" cards").removesuffix("s") for n in nouns if n != "creatures"),
                           "creatures" if "creatures" in nouns else "cards"])]
    return " ".join([*adjectives, *(nouns or ["cards"]), *after])


def _things(row: Row) -> str:
    return say(row.get("filter"))


def _need_text(row: Row) -> str:
    how, things, place = str(row["how"]), _things(row), PLACES.get(str(row["hub"]), str(row["hub"]))
    least = row.get("least")
    if how == "tap":
        return "taps for an ability and can be untapped to use it again"
    if row.get("object"):
        return f"works from {place}" if row["hub"] != "me:targeted" else "triggers when it becomes a target"
    if how == "targeted":
        return "triggers when you target something"
    if how == "boost":
        return f"makes {things} better"
    if how == "pitch":
        return f"can exile one of the {things} in your hand instead of paying mana"
    if how == "costsLess":
        return f"makes {things} cost less" if row["hub"] == "me:stack" else f"costs less with {things} {'on' if row['hub'] == 'me:battlefield' else 'in'} {place}"
    if how in {"sacrificePermanent", "sacrificePermanents"}:
        return f"sacrifices {things}"
    if row["direction"] == "triggers on":
        when = {"arrives": f"arrive in {place}" if row["hub"] != "me:battlefield" else "enter", "dies": "die",
                "cast": "are cast", "draw": "are drawn", "leaves": f"leave {place}", "landPlay": "are played"}.get(how, how)
        nth = f", {least} or more in a turn" if least else ""
        return f"triggers when {things} {when}{nth}"
    if row["direction"] == "consumes" and row.get("other"):
        if row["hub"] == "me:library":
            return f"finds {things} in your library"
        return f"takes {things} from {place}"
    if least:
        return f"needs {least} or more {things} {'on' if row['hub'] == 'me:battlefield' else 'in'} {place}"
    where = f"{'on' if row['hub'] in {'me:battlefield', 'me:stack'} else 'in'} {place}"
    return f"counts {things} {where}" if row["direction"] == "reads" else f"uses {things} {where}"


SUPPLY_TEXT = {"mill": "milling", "discardCard": "discarding", "discardCards": "discarding", "discardHand": "discarding your hand",
               "sacrifice": "sacrificing", "sacrificeSelf": "sacrificing itself", "discardSelf": "being discarded",
               "moveCards": "moving cards there", "dredge": "milling", "resolves": "being one", "cast": "being one",
               "landDrop": "being one", "untap": "untapping", "drawCards": "drawing cards", "createTokens": "making tokens",
               "equip": "targeting it", "targets": "targeting it"}


def _supply_text(row: Mapping[str, Any]) -> str:
    return SUPPLY_TEXT.get(str(row["how"]), "bringing one")


class _Need:
    """One card's need, and the cards of the deck that meet it."""

    def __init__(self, deck: _Deck, card: str, row: Row) -> None:
        self.deck, self.card, self.row = deck, card, row
        found = {n: supplies(row, rows, deck.objects) for n, rows in deck.rows.items()}
        self.by = {n: r for n, r in found.items() if r is not None and n != card}
        self.own = deck.copies[card] - 1 if found.get(card) is not None else 0
        self.itself = found.get(card) is not None
        self.met = self.odds()

    def odds(self, without: Iterable[str] = ()) -> float:
        """How well the need is met by turn 5 when its card is drawn, with some suppliers gone."""
        gone = set(without)
        left = {n: self.deck.copies[n] for n in self.by if n not in gone}
        if self.row["hub"] == "me:library" and self.row["direction"] == "consumes":
            return len(left) / len(self.by) if self.by else 0.0  # each thing to find is one more use
        copies = sum(left.values()) + (0 if gone >= set(self.by) else self.own)
        size, seen = self.deck.size - 1, LOOK - 1
        least = int(self.row.get("least") or 1)
        if least == 1 and self.row["how"] in SCALING:
            return sum(_at_least(copies, size, seen, k) for k in range(1, SCALE + 1)) / SCALE
        return _at_least(copies, size, seen, least)


def _unsure(row: Row, deck: _Deck) -> bool:
    """Whether the filter asks what a card alone does not tell ("mana value equal to its counters")."""
    return any(object_matches(thing, row.get("filter")) is None for thing in deck.objects.values())


def link_needs(deck: _Deck, common: Mapping[str, float]) -> tuple[list[_Need], list[_Need]]:
    """(the needs other cards meet, the needs nothing meets), common needs left out."""
    met: list[_Need] = []
    unmet: list[_Need] = []
    for card, rows in deck.rows.items():
        seen = set()
        for row in rows:
            if not is_need(row) or _ignored(row, card, deck, common) or common.get(need_key(row), 0.0) >= COMMON:
                continue
            key = (need_key(row), row["how"])
            if key in seen:
                continue
            seen.add(key)
            need = _Need(deck, card, row)
            (met if need.by else unmet).append(need)
    return met, unmet


def link_items(deck: _Deck, plan: Plan, needs: Sequence[_Need], common: Mapping[str, float]) -> list[dict[str, Any]]:
    """One item per hub and filter: a package when many cards meet the need, pairs when one or two do."""
    top = max((_at_least(deck.copies[n], deck.size, LOOK, 1) for n in deck.cards if n not in deck.lands), default=1.0) or 1.0

    def value(need: _Need, lost: float) -> float:
        rare = 1.0 - common.get(need_key(need.row), 0.0)
        often = _at_least(deck.copies[need.card], deck.size, LOOK, 1) / top
        return max(plan.share(need.card), BASE_WORTH) * rare * min(1.0, often) * lost

    groups: dict[str, list[_Need]] = defaultdict(list)
    for need in needs:
        if need.row["how"] != "pitch":  # a cost any card of the colour pays: told with what the card answers
            groups[need_key(need.row)].append(need)
    items = []
    for key, group in groups.items():
        best = max(group, key=lambda n: value(n, n.met))
        suppliers = Counter({n: deck.copies[n] for need in group for n in need.by})
        evidence = {"source": "link", "hub": best.row["hub"], "filter": best.row["filter"], "need": key,
                    "commonShare": common.get(key, 0.0)}
        if len(best.by) <= 2 and len(best.by) * len(group) <= 2:
            for need in group:
                for name, row in need.by.items():
                    lost = need.met - need.odds({name})
                    items.append({
                        "type": "pair", "cards": [need.card, name], "missing": [], "score": value(need, lost),
                        "title": f"{_names([need.card])} {_need_text(need.row)}: {_names([name])}",
                        "why": [f"{need.card} {_need_text(need.row)}.", f"{name} is one." if _supply_text(row) == "being one" else f"{name} meets it by {_supply_text(row)}.",
                                f"Without {name}, that is met {round(100 * (need.met - lost))}% of the time by turn 5 instead of "
                                f"{round(100 * need.met)}%."],
                        "evidence": {**evidence, "met": round(need.met, 4), "metWithout": round(need.met - lost, 4),
                                     "readers": [need.card], "rules": [[need.card, need.row["path"]], [name, row["path"]]]},
                    })
            continue
        readers = list(dict.fromkeys(n.card for n in sorted(group, key=lambda n: -value(n, n.met))))
        feeders = sorted((n for n in suppliers if n not in readers), key=lambda n: (-round(plan.share(n), 1), -deck.copies[n], n))
        ways: Counter[str] = Counter()
        for name, row in best.by.items():
            ways[_supply_text(row)] += deck.copies[name]
        alone = best.odds(best.by)
        text = _need_text(best.row) if len({n.row["how"] for n in group}) == 1 else \
            f"uses {_things(best.row)} {'on' if best.row['hub'] == 'me:battlefield' else 'in'} {PLACES.get(str(best.row['hub']), '')}"
        items.append({
            "type": "package", "cards": [*readers, *feeders][:max(SHOWN, len(readers) + 1)], "missing": [],
            "score": value(best, best.met - alone),
            "title": f"{_names(readers)} {_verb(readers, text)}: {sum(suppliers.values())} cards of the deck",
            "why": [*list(dict.fromkeys(f"{n.card} {_need_text(n.row)}." for n in group))[:4],
                    f"Met by {_names(feeders or readers, 5)}: " + ", ".join(
                        f"{k} {'card' if k == 1 else 'cards'} by {t}" for t, k in ways.most_common(3)) + ".",
                    f"That is met {round(100 * best.met)}% by turn 5, and {round(100 * alone)}% without them."],
            "evidence": {**evidence, "met": round(best.met, 4), "metWithout": round(alone, 4), "suppliers": dict(suppliers), "readers": readers,
                         "rules": [[n.card, n.row["path"]] for n in group]},
        })
    return items


def readers_of(item: Mapping[str, Any]) -> set[str]:
    """The cards whose need a link item is about; a line's family and the cards that make it happen."""
    return set(item["evidence"].get("readers", []))


def _told(item: Mapping[str, Any], known: Mapping[str, Any]) -> bool:
    """Whether a better item already says it: the same cards in a line, or the same card's need of them."""
    cards, mine, theirs = set(item["cards"]), readers_of(item), readers_of(known)
    if known["evidence"]["source"] == "line":
        return cards <= set(known["cards"]) or mine == theirs
    return mine <= theirs and cards <= {*known["cards"], *known["evidence"].get("suppliers", {})}


# -- what each card is for ---------------------------------------------------------------------------


ANSWER_TEXT = {"counterSpell": "counters spells", "counterStackObject": "counters a spell or an ability",
               "counterStackObjectUnlessPays": "counters a spell unless its player pays", "destroyPermanent": "destroys {}",
               "exilePermanent": "exiles {}", "dealDamage": "damages {}", "dealDamageEach": "damages each of {}",
               "discardCards": "makes the opponent discard", "returnToOwnersHand": "returns {} to hand",
               "gainControlPermanent": "takes {}", "shrink": "shrinks {}", "sacrificePermanents": "makes the opponent sacrifice",
               "replaceGraveyardDestination": "keeps {} empty", "exileTargetCards": "exiles from {}", "tapPermanent": "taps {}",
               "setLandSubtype": "turns {} into basic land types", "loseAllAbilities": "blanks {}",
               "installLoseAllAbilities": "blanks {}", "removeKeywordsFromPermanents": "strips keywords from {}",
               "prohibitActivation": "stops the abilities of {}", "additionalCastingCost": "taxes {}"}
OPPOSING = {"opponent:battlefield": "the opponent's permanents", "opponent:stack": "the opponent's spells", "opponent:hand": "the opponent's hand",
            "opponent:graveyard": "the opponent's graveyard", "opponent:library": "the opponent's library"}


def answers_of(rows: Iterable[Row]) -> list[str]:
    """What a card does to the other side, in words, from its rows."""
    out = []
    for row in rows:
        taken = row["direction"] == "consumes" and row["hub"] in {"opponent:graveyard", "opponent:hand"} and str(row.get("other")).endswith(":exile")
        if row["direction"] != "answers" and not taken:
            continue
        what = OPPOSING.get(str(row["hub"]), "the opponent") if not row.get("filter") else f"the opponent's {say(row['filter'])}"
        out.append(ANSWER_TEXT.get(str(row["how"]), "exiles {}" if taken else "holds back {}").format(what))
    return list(dict.fromkeys(out))


def _supports(rows: Iterable[Row]) -> bool:
    """Draws, finds, makes mana, protects or hurts the opponent."""
    return any(row["direction"] == "produces" and row["hub"] in SUPPORT_HUBS or row["how"] in SUPPORT_HOW
               or row["hub"] == "me:library" and row["direction"] in {"consumes", "reads"}
               or str(row["hub"]).startswith("opponent:") for row in rows)


def carries(deck: _Deck, plan: Plan, name: str) -> dict[str, Any] | None:
    """Why the plan rests on the card: a piece of its ways to win, or what finds one. None when it is neither
    (its loss is a land's)."""
    lines = plan.ways
    piece = [line for line in lines if name in {w.card for need in line.needs for w in need.ways}]
    finds = [line for line in lines if line not in piece and name in {w.card for need in plan.lines._needs[line] for w in need.ways}]
    if not piece and (not finds or name in deck.lands):
        return None
    total = f"{len(lines)} {'way' if len(lines) == 1 else 'ways'} to win"
    title = f"{_names([name])} is in {len(piece)} of the deck's {total}" if piece else \
        f"{_names([name])} finds a piece of {len(finds)} of the deck's {total}"
    found = list(dict.fromkeys(w.card for line in finds for need in line.needs for w in need.ways
                               if any(t.card == name and w.card in t.finds for t in plan.lines.tutors)))
    return {
        "type": "carries the plan", "cards": [name], "missing": [], "score": plan.share(name), "title": title,
        "why": [*([f"It finds {_names(found, 4)}."] if found else []),
                f"Without it the plan loses {round(100 * plan.alone[name] / plan.total)}% of its worth.",
                f"If its substitutes are gone too, {round(100 * plan.last(name) / plan.total)}% rests on it.",
                f"{deck.copies[name]} {'copy' if deck.copies[name] == 1 else 'copies'} in {deck.size} cards."],
        "evidence": {"planLoss": round(plan.alone[name], 4), "planLossLast": round(plan.last(name), 4), "planTotal": round(plan.total, 4),
                     "copies": deck.copies[name], "ways": len(piece), "findsFor": len(finds)},
    }


def thin(deck: _Deck, plan: Plan, together: Iterable[Mapping[str, Any]]) -> str | None:
    """Why the plan found is not the deck's, in plain English, or None."""
    spells = {n: k for n, k in deck.copies.items() if n not in deck.lands and not deck.cards[n].get("isToken")}
    if (blind := sum(k for n, k in spells.items() if n in deck.unread)) > UNREAD * sum(spells.values()):
        return f"The rules of {blind} of the {sum(spells.values())} nonland cards could not be read."
    ways = [line for line in plan.lines.lines if line.impact >= CLOCK]
    if not ways:
        return "No real way to win was found."
    if len(ways) == 1 and len(ways[0].needs) == 1:
        return f"Only one way to win was found: {_names(ways[0].goal)}."
    known = set(plan.lines.pieces)
    for item in together:
        known |= {*item["cards"], *item["evidence"].get("suppliers", {})}
    acting = {n: k for n, k in spells.items() if not answers_of(deck.rows[n]) and not any(
        row["hub"] == "me:library" and row["direction"] == "consumes" for row in deck.rows[n])}
    lost = sum(k for n, k in acting.items() if n not in known)
    if lost > UNEXPLAINED * sum(acting.values()):
        return f"{lost} of the {sum(acting.values())} nonland cards that neither answer, draw nor search are in no way to win and no synergy found."
    if not any(plan.share(n) >= CARRIES and carries(deck, plan, n) for n in deck.cards):
        return "No card was found that the ways to win rest on."
    return None


def synergies(cards: Sequence[Mapping[str, Any]], *, links: Mapping[str, Sequence[Row]] | None = None,
              common: Mapping[str, float] = COMMON_NEEDS, limit: int = 20) -> dict[str, Any]:
    """The deck's packages, pairs, plan carriers, answers and idle cards (the module's docstring).

    `cards`: the compiled decklist (with `rules`), one entry per copy or with a `quantity`; `links`: the
    stored rows of its cards by name (`card_links`), read from the cards when absent; `common`: the share
    of all cards that meet each need."""
    started = time.perf_counter()
    deck = _Deck(cards, links)
    plan = Plan(deck, common)
    needs, unmet = link_needs(deck, common)
    together: list[dict[str, Any]] = []
    linked = sorted([*line_items(plan), *fuel_items(deck, plan), *link_items(deck, plan, needs, common)], key=lambda i: (-i["score"], i["cards"]))
    for item in linked:
        if item["score"] < MIN_SCORE or len(together) >= limit:
            break
        if not any(_told(item, known) for known in together):
            together.append(item)
    worth = {n: plan.share(n) for n in deck.cards}
    tied: dict[str, float] = {}
    for item in linked:
        for name in [*item["cards"], *item["evidence"].get("suppliers", {})]:
            tied[name] = max(tied.get(name, 0.0), item["score"])
    items = list(together)
    reason = thin(deck, plan, together)
    for name, share in sorted(worth.items(), key=lambda kv: (-kv[1], kv[0])):
        said = carries(deck, plan, name) if share >= CARRIES and not reason else None
        if said:
            items.append(said)
    for name, rows in deck.rows.items():
        does = answers_of(rows)
        if does:
            does += [f"can be paid with one of {sum(deck.copies[c] for c in n.by)} {say(n.row['filter'])} exiled from hand"
                     for n in needs if n.card == name and n.row["how"] == "pitch"]
            items.append({
                "type": "answers", "cards": [name], "missing": [],
                "score": _at_least(deck.copies[name], deck.size, LOOK, 1), "title": f"{_names([name])} {does[0]}",
                "why": [f"{d[0].upper()}{d[1:]}." for d in does], "evidence": {"copies": deck.copies[name], "planShare": round(worth[name], 4)},
            })
            continue
        use = max(worth[name], tied.get(name, 0.0))
        lacking = [n for n in unmet if n.card == name and n.row["how"] not in {"tap", "dies"} and not (n.itself and not n.row["least"]) and not _unsure(n.row, deck)
                   and str(n.row["hub"]).startswith("me:") and n.row["hub"] != "me:sideboard"]
        if name in deck.lands or name in deck.unread or deck.cards[name].get("isToken") or deck.cards[name].get("isGamePiece"):
            continue
        if lacking and use < CARRIES:
            items.append({
                "type": "does little here", "cards": [name], "missing": [], "score": UNFED * (1.0 - use),
                "title": f"{_names([name])} has a rule nothing else in this deck feeds",
                "why": [f"It {_need_text(n.row)}, and no other card here brings any." for n in lacking[:3]],
                "evidence": {"planShare": round(worth[name], 4), "copies": deck.copies[name], "needs": [need_key(n.row) for n in lacking]},
            })
            continue
        if use >= LITTLE or _supports(rows) or unread_parts(deck.cards[name]):
            continue
        if any(is_need(row) and row["how"] not in IGNORED_HOW and (_Need(deck, name, row).by or _unsure(row, deck))
               for row in rows):
            continue  # a common need (any creature) is still one the deck meets
        items.append({
            "type": "does little here", "cards": [name], "missing": [], "score": 1.0 - use,
            "title": f"{_names([name])} does little for this deck's plan",
            "why": ["No way to win needs it, and it meets no need of another card."],
            "evidence": {"planShare": round(worth[name], 4), "linkScore": round(tied.get(name, 0.0), 4), "copies": deck.copies[name]},
        })
    for item in items:
        item["score"] = round(max(0.0, min(1.0, item["score"])), 4)
    return {"kind": "synergies", "version": 1, "items": items,
            "plan": {"understood": reason is None, "reason": reason or ""}, "unread": deck.unread,
            "ms": round(1000 * (time.perf_counter() - started), 1)}
