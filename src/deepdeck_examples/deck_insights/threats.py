"""What beats a deck, and the same table read the other way: which decks our disruption beats.

`threats(cards, pool)` ranks the cards that take the most from a deck; `disrupts(cards, meta_decks)`
says which of our cards are good against which decks. Both read one cell function, `harm`, so they agree.

**The joined net.** The deck is read once as plans (`plans.py`): places that need tokens (its pieces) and
the transition that wins. A disruption card (`disruption.py`) is joined on the opponent's side: it removes
tokens (discard, removal, graveyard exile, land destruction), cancels a transition on the stack (counters),
or disables or taxes transitions while it stays (locks). Then the ways to win are recomputed. This is a
condensed net, one place per role, not the executable net of `effect_graph.petri`; the two-sided effect
graph has no arc for most locks (a graveyard replacement, a ban on activations), so they are read here.

- An answer that acts once makes the plan need one more token in the role it hits, for the share of that
  role it can legally hit (its filter, damage against toughness, hexproof...).
- A permanent that stays turns the matching pieces off. Attacks on mana are the drop of P(the deck's key
  mana), attacks on many spells the drop of P(three live spells by turn 3).
- **Harm** is the share of the deck's odds to have a plan ready that is lost: a plan the card does not touch lowers it.
- **Time.** Used from turn c, a card counts only for the part of the plan not done by then (play and draw
  averaged). A removal still answers a body for `CLOCK` more turns.
- **The deck answers back**: P(it holds a counterspell, a discard or a removal that stops the card in time)
  is taken off, exact odds. One that costs mana counts half, and half again when it must come the same turn.
- **What is hit.** The permanent itself, or what it makes: one token gone stops neither a source that makes
  more nor the other tokens, a sweep sets such a source back by half.

Harm and how often a card is met (`meta_pool`) stay two numbers. The decks a caller passes as `meta_decks`
are a sample: the counts say how many of these lists play a card, never a share of a metagame.

Simplifications: harm is for the card in hand (`evidence.chanceToHold` is apart); mana counts only for the
turns before a plan's whole cost is paid; a card's own drawback is not read; the numbers rank, they are not win rates.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from statistics import median
from typing import Any

from ..deck_profile import (
    CHEAT_ABOVE,
    ManaBase,
    _fetch_targets,
    _walk,
    cards_seen,
    cheapest_cost,
    is_land,
    land_colors,
    land_kind,
    main_deck,
)
from ..dependency import LATE_TURN, assembled
from ..effect_graph.cast_profile import parse_cost
from .disruption import ONCE, disruption, hits, interacts, object_of, text_of
from .plans import (
    DeckRead,
    Piece,
    Plan,
    activates,
    makes_mana,
    read_deck,
    relies,
    union,
    with_plans,
)

MODEL = 3
"""Raise it when `harm` changes: every stored cell is then stale."""
CLOCK = 2
"""Turns a body on the table takes to win: a removal used that much later still answers it."""
YARD_RESTART = 0.5
"""An engine whose whole graveyard is exiled once starts again: half of its games."""
CARD_PRICE = 0.9
"""What is left of a card's value for each extra card it costs (Force of Will)."""
COLOUR_ODDS = 0.75
"""A colour is ours when its lands show up this often by turn 3."""
NARROW_LOSS, NARROW_GAIN = 0.2, 2.0
"""Sideboard hate scores at least this, and this many times the median deck's."""
WEAK = 0.05
"""Below this harm a card is close to dead, and a kind of answer is no weak point."""
GOOD = 0.2
"""From this harm a card is a real answer to a deck."""
PER_KIND = 3
"""Cards shown per kind of answer on the same piece; the others are named in `evidence.similar`."""
SAME_LIST = 0.7
"""Two lists sharing this part of their main deck are one deck."""

FAMILY = {
    "graveyard": "graveyard hate", "yardLock": "graveyard hate", "yardEnter": "graveyard hate",
    "yardCast": "graveyard hate", "nameCard": "graveyard hate", "uncast": "locks on cards put into play",
    "counter": "counterspells", "discard": "hand disruption", "removal": "removal",
    "landDestruction": "land destruction", "landType": "locks on nonbasic lands",
    "noUntap": "locks on untapping", "untapLimit": "locks on untapping", "activation": "locks on activated abilities",
    "spellLimit": "limits on spells per turn", "castBan": "bans on casting", "tax": "taxes on spells",
    "minimumCost": "taxes on spells", "manaValueLock": "locks on one mana value",
    "enterTriggers": "locks on enter triggers", "cantAttack": "locks on attacks",
    "hexproofPlayer": "player hexproof", "abilityCounter": "ability counters",
}
DOES = {
    "graveyard": "exiles {n} from the graveyard", "yardLock": "keeps {n} out of the graveyard",
    "yardEnter": "keeps {n} from entering the battlefield from the graveyard",
    "yardCast": "stops {n} from being cast from the graveyard", "nameCard": "takes every copy of {n}",
    "uncast": "exiles {n} when put into play without being cast", "counter": "counters {n}",
    "discard": "takes {n} from the hand", "landDestruction": "destroys {n}", "landType": "turns {n} into another land type",
    "noUntap": "keeps {n} tapped", "untapLimit": "stops {n} from untapping together",
    "activation": "stops the abilities of {n}", "spellLimit": "stops {n} from being cast in the same turn",
    "castBan": "forbids casting {n}", "tax": "makes {n} cost more", "minimumCost": "makes {n} cost at least three",
    "manaValueLock": "counters {n}", "enterTriggers": "stops the triggers of {n}", "cantAttack": "stops {n} from attacking",
    "hexproofPlayer": "stops {n} from targeting the player", "abilityCounter": "counters the ability of {n}",
}
"""What a card does, `{n}` being the main cards it hits. Removal says how instead (`REMOVES`)."""
REMOVES = {"destroy": "destroys {n}", "exile": "exiles {n}", "bounce": "returns {n} to the hand", "damage": "kills {n}",
           "shrink": "kills {n}", "edict": "forces the sacrifice of {n}"}
AIMS = {
    "reanimation": "reanimation", "combo": "combo", "outside": "combo", "giantThreat": "plan to put a huge creature into play",
    "army": "token army", "altWin": "combo finish", "storm": "storm turn", "graveyard": "graveyard engine",
    "bigMana": "big mana turns", "landToken": "huge land token", "burn": "burn plan", "explosive": "explosive start",
    "threats": "attack", "spells": "game plan",
}


# -- one effect on one plan -------------------------------------------------------------------


def _kills(effect: Mapping[str, Any], body: Mapping[str, Any]) -> bool:
    if not hits(effect.get("where"), body):
        return False
    how, words = effect["how"], set(body["keywords"])
    if how != "edict" and not effect.get("each") and words & {"hexproof", "shroud", "protection"}:
        return False
    if how in {"damage", "shrink", "edict"} and "Creature" not in body["types"]:
        return False
    if how in {"damage", "shrink"} and effect["amount"] < (body["toughness"] if body["toughness"] is not None else 3):
        return False
    return not (how in {"destroy", "damage"} and "indestructible" in words)


def _reach(effect: Mapping[str, Any], piece: Piece, plan: Plan) -> float:
    """How well an answer that acts once hits this piece, 0 to 1."""
    kind = effect["kind"]
    if kind == "counter":
        if not piece.cast or piece.spell["uncounterable"] or piece.storm and not effect.get("many"):
            return 0.0
        return (0.5 if effect.get("tax") else 1.0) if hits(effect.get("where"), piece.spell) else 0.0
    if kind == "discard":
        return (1.0 if effect.get("chosen") else 0.5) if piece.hand and hits(effect.get("where"), piece.spell) else 0.0
    if kind == "removal":
        if not (piece.itself and _kills(effect, piece.itself)):
            if not any(_kills(effect, body) for body in piece.bodies):
                return 0.0
            if piece.makes:
                return (0.5 if piece.again else 1.0) if effect.get("each") else 0.0 if piece.again else 1 / piece.makes
        spread = plan.path.kind == "threats" and effect["how"] == "edict"  # they keep their best one
        tempo = effect["how"] == "bounce" and piece.cast and not piece.cheated  # it is cast again
        return 0.5 if spread or tempo else 1.0
    if kind == "graveyard":
        if not piece.yard or not hits(effect.get("where"), piece.spell):
            return 0.0
        return 1.0 if effect.get("count") is None or plan.path.kind == "reanimation" else 0.4
    if kind == "landDestruction":
        return float("Land" in piece.spell["types"] and bool(hits(effect.get("where"), piece.spell)))
    if kind == "abilityCounter":
        # One trigger countered does not stop a source that triggers again.
        return float(piece.trigger and not piece.again and bool(effect.get("triggered")))
    return 0.0


def _dead(effect: Mapping[str, Any], deck: DeckRead, plan: Plan) -> dict[str, float]:
    """The cards of a plan a lasting effect turns off, and how much of each."""
    kind, where = effect["kind"], effect.get("where")
    if effect.get("named") or kind == "nameCard":
        return _named(effect, deck, plan)
    out: dict[str, float] = {}
    for piece in (p for group in plan.everything for p in group):
        accepts, off = bool(hits(where, piece.spell)), False
        if kind == "yardLock":
            off = piece.yard
        elif kind == "yardEnter":
            off = piece.yard and piece.returns and accepts
        elif kind == "yardCast":
            off = piece.yard and piece.yard_cast and accepts
        elif kind == "uncast":
            off = piece.cheated and accepts
        elif kind == "activation":
            off = accepts and piece.ability and relies(piece, deck.by_name[piece.name], mana=not effect.get("sparesMana"))
        elif kind == "castBan":
            off = piece.cast and accepts
        elif kind == "enterTriggers":
            off = accepts and plan.path.kind in {"combo", "altWin", "graveyard", "explosive", "outside"} and (
                '"enterBattlefield"' in text_of(deck.by_name[piece.name].get("rules")))
        elif kind == "cantAttack":
            off = bool(piece.bodies) and all(hits(where, b) for b in piece.bodies)
        elif kind == "hexproofPlayer":
            off = piece.player
        elif kind == "tax":
            off = bool(piece.fuel) and piece.fuel <= effect["amount"] and accepts and piece.cast
        elif kind == "minimumCost":
            off = bool(piece.fuel) and piece.cast and piece.spell["manaValue"] < effect["amount"]
        elif kind == "landType":
            off = "Land" in piece.spell["types"] and accepts
        elif kind == "noUntap" and accepts and piece.bodies and "Creature" in piece.spell["types"]:
            out[piece.name] = 0.5  # it attacks once
        if off:
            out[piece.name] = 1.0
    if kind == "spellLimit" and plan.path.kind in {"storm", "explosive"}:
        fuel = plan.pieces[-1 if plan.path.kind == "storm" else 0]
        out.update({p.name: 1.0 for p in fuel if p.cast and hits(where, p.spell)})
    return out


def _named(effect: Mapping[str, Any], deck: DeckRead, plan: Plan) -> dict[str, float]:
    """One name is chosen: the card whose loss hurts the plan most, among those the effect can stop."""
    kind, options = effect["kind"], []
    for piece in (p for group in plan.everything for p in group):
        if not hits(effect.get("where"), piece.spell):
            ok = False
        elif kind == "nameCard":
            ok = bool(piece.yard or effect.get("anywhere"))
        elif kind == "activation":
            ok = piece.ability and relies(piece, deck.by_name[piece.name], mana=not effect.get("sparesMana"))
        else:
            ok = piece.cast
        if ok:
            options.append(piece.name)
    best = min(options, key=lambda n: (plan.without({n: 1.0}).p(), n), default=None)
    return {best: 1.0} if best else {}


# -- one effect on the mana and the spells ----------------------------------------------------


def _mana_left(effect: Mapping[str, Any], deck: DeckRead) -> float:
    """What is left of the deck's odds to have its mana (1 when the effect does not touch it)."""
    kind, base = effect["kind"], deck.base
    if not base.lands or kind not in {"landDestruction", "noUntap", "abilityCounter", "tax", "minimumCost", "untapLimit"}:
        return 1.0
    where = effect.get("where")
    lands = [(n, o) for n, o in deck.objects.items() if is_land(deck.by_name[n])]
    if kind == "abilityCounter":
        return _paid(deck, base, scenario="stifle") if effect.get("activated") else 1.0
    if kind in {"landDestruction", "noUntap"}:
        hit = {n for n, o in lands if hits(where, o)}
        if not hit or effect.get("replaced") and deck.basic_types:
            return 1.0
        if kind == "landDestruction":
            basics = any("Basic" in o["types"] for n, o in lands if n in hit)
            loose = replace(base, kinds=tuple((replace(k, basic=False), n) for k, n in base.kinds)) if basics else base
            return _paid(deck, loose, scenario="wasteland")
        kinds: Counter[Any] = Counter()
        for n, _ in lands:
            k, finds = land_kind(deck.by_name[n], deck.basic_types), _fetch_targets(deck.by_name[n])
            only_hit = finds is not None and not (deck.basic_types & finds[0]) and any(
                m in hit and set(o["subtypes"]) & finds[0] for m, o in lands)
            kinds[replace(k, value=0) if n in hit or only_hit else k] += deck.copies[n]
        after = ManaBase(tuple(sorted(kinds.items())), base.size)
        # A land pays once before it stays tapped: the deck keeps a turn of it, a quarter of its game.
        return 0.25 + 0.75 * _paid(deck, after)
    if kind == "untapLimit":
        share = sum(deck.copies[n] for n, o in lands if hits(where, o)) / base.lands
        cheap = sum(1 for c in deck.spells if cheapest_cost(c) <= effect["maximum"] + 1) / max(1, len(deck.spells))
        return 1 - share * (1 - cheap)
    total = 0.0
    for name, card in deck.by_name.items():
        if is_land(card):
            continue
        old = cheapest_cost(card)
        new = old + effect["amount"] if kind == "tax" else max(old, effect["amount"])
        left = 1.0
        if new != old and old <= CHEAT_ABOVE and hits(where, deck.objects[name]):
            turn = max(2, old + 1)
            paid = _p_mana(base, old, turn)
            left = _p_mana(base, new, turn) / paid if paid else 1.0
        total += left * deck.copies[name]
    return total / max(1, len(deck.spells))


@lru_cache(maxsize=65536)
def _p_mana(base: ManaBase, need: int, turn: int, scenario: str | None = None) -> float:
    return base.p_mana(need, turn, scenario=scenario)


def _paid(deck: DeckRead, after: ManaBase, scenario: str | None = None) -> float:
    """How often the deck still pays for a spell the turn after its curve, against how often it did."""
    total = 0.0
    costs = Counter(min(cheapest_cost(c), CHEAT_ABOVE) for c in deck.spells)
    for cost, count in costs.items():
        turn = max(2, cost + 1)
        before = _p_mana(deck.base, cost, turn) if cost else 1.0
        total += count * (_p_mana(after, cost, turn, scenario) / before if cost and before else 1.0)
    return min(1.0, total / max(1, len(deck.spells)))


def _dead_spells(effect: Mapping[str, Any], deck: DeckRead) -> dict[str, float]:
    """The deck's spells, in a plan or not, that a lasting effect stops."""
    kind, where, out = effect["kind"], effect.get("where"), {}
    if kind not in {"manaValueLock", "castBan", "landType", "activation"} or effect.get("named"):
        return {}
    for name, card in deck.by_name.items():
        obj = deck.objects[name]
        if is_land(card):
            continue
        if kind == "manaValueLock":
            out[name] = float(obj["manaValue"] == effect["value"] and not obj["uncounterable"])
        elif kind == "castBan":
            out[name] = float(bool(hits(where, obj)))
        elif kind == "landType":
            out[name] = _colour_screw(card, effect, deck)
        elif hits(where, obj) and "Creature" not in obj["types"]:
            spares = bool(effect.get("sparesMana"))
            out[name] = float(activates(card, mana=not spares) and not (spares and makes_mana(card)))
    return {n: share for n, share in out.items() if share}


def _colour_screw(card: Mapping[str, Any], effect: Mapping[str, Any], deck: DeckRead) -> float:
    """P(a spell lacks a colour by turn 4 when every land the effect changes makes only its colour)."""
    if cheapest_cost(card) == 0:
        return 0.0
    chance = 1.0
    for color in parse_cost(str(card.get("manaCost") or "").split("//")[0])["pips"]:
        if color == effect.get("color") or color not in "WUBRG":
            continue
        sources = sum(deck.copies[n] for n, c in deck.by_name.items()
                      if is_land(c) and not hits(effect.get("where"), deck.objects[n]) and color in land_colors(c, {}))
        # Fetches cracked before it lands find a basic; half of them do.
        finds = sum(deck.copies[n] for n, c in deck.by_name.items() if is_land(c) and _fetch_targets(c)) if sources else 0
        chance *= holding(4, sources + finds // 2, len(deck.cards)) if sources else 0.0
    return 1 - chance


# -- the cell: one card against one deck ------------------------------------------------------


@dataclass(frozen=True)
class Harm:
    kind: str
    loss: float
    """The share of the plans' odds it takes, its turn counted, before the deck answers back."""
    turn: int
    cards: int = 0
    opening: bool = False
    from_hand: bool = False
    each: bool = False
    colors: tuple[str, ...] = ()
    how: str = ""
    plan: str = ""
    plan_kind: str = ""
    role: str = ""
    """The role or resource it hits: a place of the net."""
    pieces: tuple[str, ...] = ()
    resource: str = ""
    """"mana" or "spells" when the harm is not on a piece of a plan."""
    deadline: int = 0
    """The last turn it still stops half of the plan."""
    in_time: float = 1.0
    raw: float = 0.0
    """The same loss if it were always in time."""
    response: float = 0.0
    """P(the deck holds something that stops it)."""
    whole: tuple[str, ...] = ()
    """The pieces a removal hits themselves, not only a token they make."""

    @property
    def value(self) -> float:
        # An opening-hand card is free only in the first seven cards; the others can be drawn until their deadline.
        late = holding(0) / holding(max(1, self.deadline)) if self.opening else 1.0
        return float(self.loss * (1 - self.response) * CARD_PRICE ** self.cards * late)


@lru_cache(maxsize=4096)
def holding(turn: int, copies: int = 4, size: int = 60) -> float:
    """P(one of the copies among the opening hand and the draws of `turn` turns, play and draw averaged)."""
    seen = (7, 7) if turn == 0 else (cards_seen(turn), cards_seen(turn, False))
    return sum(assembled((min(copies, size),), (1,), 0, size, s) for s in seen) / 2


def _free_way(way: Mapping[str, Any], deck: DeckRead) -> bool:
    """Is the condition of a free cost one this deck meets?"""
    condition = way.get("condition")
    if not condition:
        return True
    text, kinds = text_of(condition), {p.path.kind for p in deck.plans}
    if '"spellCast"' in text:
        return "storm" in kinds
    if '"cardsEnteredGraveyard"' in text:
        return "graveyard" in kinds
    if '"opponentsOf"' in text:
        theirs = [n for n in _walk(condition) if (n.get("controller") or n.get("player") or {}).get("kind") == "opponentsOf"]
        wanted = {str(n.get("value")) for t in theirs for n in _walk(t) if n.get("kind") == "subtypeContains"}
        return any(wanted & set(o["subtypes"]) for name, o in deck.objects.items() if is_land(deck.by_name[name]))
    return True


def _slack(kind: str, plan: Plan) -> int:
    if plan.path.kind == "graveyard" and FAMILY[kind] == "graveyard hate":
        return CLOCK  # the engine needs its graveyard turn after turn
    return CLOCK if plan.lasting and kind in {"removal", "cantAttack", "noUntap"} else 0


@dataclass(frozen=True)
class _Joined:
    """An effect joined to the deck's net, its time not counted yet."""

    effect: Mapping[str, Any]
    hits: tuple[tuple[int, float, tuple[str, ...], Mapping[str, float]], ...]
    """Per plan: the role it hits (-1: none), the share, the cards hit, and the cards turned off."""
    mana: float
    spells: float
    stopped: tuple[str, ...]

    def empties(self, plan: Plan) -> bool:
        """A whole graveyard exiled under an engine that lives there."""
        return self.effect["kind"] == "graveyard" and self.effect.get("count") is None and plan.path.kind == "graveyard"

    @staticmethod
    def yard(plan: Plan) -> dict[str, float]:
        return {q.name: 1.0 for group in plan.everything for q in group if q.yard}

    def fire(self, i: int, plan: Plan, left: float) -> list[tuple[float, Plan]]:
        """The plan after the effect, `left` of it still to come: (probability, plan) pairs."""
        role, share, _, dead = self.hits[i]
        if self.empties(plan):
            return [(left * YARD_RESTART, plan.without(self.yard(plan))), (1 - left * YARD_RESTART, plan)]
        if role == len(plan.pieces) and not dead:  # what the plan finds by itself is gone
            return [(left * share, replace(plan, kept=0.0)), (1 - left * share, plan)]
        if dead:
            return [(left, plan.without(dead)), (1 - left, plan)]
        if role < 0:
            return [(1.0, plan)]
        more = 2 if self.effect.get("each") and plan.path.kind == "threats" else 1
        return [(left * share, plan.need_more(role, more)), (1 - left * share, plan)]


def _paid_cards(effect: Mapping[str, Any], deck: DeckRead) -> tuple[str, ...]:
    """The cards an attack on the mana hits: lands, or the spells that cost more."""
    kind, where, names = effect["kind"], effect.get("where"), []
    for name, card in deck.by_name.items():
        land = is_land(card)
        if kind in {"landDestruction", "noUntap", "untapLimit"}:
            hit = land and hits(where, deck.objects[name])
        elif kind == "abilityCounter":
            hit = land and bool(_fetch_targets(card))
        else:
            hit = not land and hits(where, deck.objects[name]) and (kind != "minimumCost" or cheapest_cost(card) < effect["amount"])
        if hit:
            names.append(name)
    return tuple(sorted(names, key=lambda n: (-deck.copies[n], n)))


def _together(parts: Sequence[_Joined]) -> _Joined:
    """The lasting effects of one card, all at once (Grafdigger's Cage: no entering and no casting from there)."""
    found = []
    for of_plan in zip(*(j.hits for j in parts), strict=True):
        dead: dict[str, float] = {}
        for _, _, _, d in of_plan:
            dead.update({n: max(share, dead.get(n, 0.0)) for n, share in d.items()})
        role, _, names, _ = max(of_plan, key=lambda x: len(x[3]))
        found.append((role, 1.0, tuple(n for n in names if n in dead), dead))
    return _Joined(parts[0].effect, tuple(found), min(j.mana for j in parts), min(j.spells for j in parts), ())


def _join(effect: Mapping[str, Any], deck: DeckRead) -> _Joined:
    kind = effect["kind"]
    found: list[tuple[int, float, tuple[str, ...], dict[str, float]]] = []
    once = kind in ONCE and kind != "nameCard"
    dead_spells = {} if once else _dead_spells(effect, deck)
    for plan in deck.plans:
        if once:
            names: tuple[str, ...] = ()
            best, where, share = plan.p(), -1, 0.0
            restart = kind == "graveyard" and effect.get("count") is None and plan.path.kind == "graveyard"
            for i, group in enumerate(plan.everything):
                reach = {q.name: _reach(effect, q, plan) for q in group}
                part = sum(q.copies * reach[q.name] for q in group) / max(1, sum(q.copies for q in group))
                if part <= 0:
                    continue
                if i == len(plan.pieces):  # a card with a spare copy survives an answer that hits one
                    many = effect.get("each") or kind == "graveyard" and effect.get("count") is None
                    reach = {q.name: reach[q.name] if many or q.copies <= q.need else 0.0 for q in group}
                    part = max(reach.values())
                    after = plan.p() * (1 - part)
                else:
                    after = plan.p() - part * (plan.p() - plan.need_more(i).p()) - restart * part * YARD_RESTART
                if after < best:
                    best, where, share = after, i, part
                    names = tuple(q.name for q in sorted(group, key=lambda q: (-q.copies, q.name)) if reach[q.name])
            found.append((where, share, names, {}))
        else:
            dead = _dead(effect, deck, plan)
            cast = {q.name for group in plan.pieces for q in group if q.cast}
            dead = {**{n: s for n, s in dead_spells.items() if n in cast}, **dead}
            role = next((i for i, r in enumerate(plan.path.roles) if any(dead.get(c) for c, _ in r.cards)), -1)
            if role < 0 and any(dead.get(q.name) for q in plan.given):
                role = len(plan.pieces)
            in_role = {q.name for q in plan.everything[role]} if role >= 0 else set()
            names = tuple(sorted((n for n in dead if n in in_role), key=lambda n: (-dead[n] * deck.copies[n], n)))
            found.append((role, 1.0, names, dead))
    stopped = tuple(sorted(dead_spells, key=lambda n: (-dead_spells[n] * deck.copies[n], n)))
    return _Joined(effect, tuple(found), _mana_left(effect, deck), deck.live(dead_spells) if dead_spells else 1.0, stopped)


def _lost(uses: Sequence[tuple[_Joined, int]], deck: DeckRead, *, always: bool = False) -> float:
    """The share of the plans' odds these effects take together, each from its turn."""
    lead = max(deck.plans, key=lambda q: q.p())
    after, mana, spells = [], 1.0, 1.0
    for i, plan in enumerate(deck.plans):
        states = [(1.0, plan)]
        for joined, turn in uses:
            left = 1.0 if always else plan.undone(turn, _slack(joined.effect["kind"], plan))
            states = [(p * q, new) for p, state in states for q, new in joined.fire(i, state, left) if q > 0]
        after.append(sum(p * state.p() for p, state in states))
    for joined, turn in uses:
        left = 1.0 if always else lead.undone(turn, 1)
        mana *= 1 - left * (1 - joined.mana)
        spells *= 1 - left * (1 - joined.spells)
    return 1 - mana * min(spells, union(after) / deck.whole)


def _effect_harm(effect: Mapping[str, Any], deck: DeckRead) -> tuple[Harm, _Joined] | None:
    """The best way to use one effect against the deck. None when it takes nothing."""
    if effect["kind"] == "manaValueLock" and "value" not in effect:
        options = [_effect_harm({**effect, "value": v, "ways": [{"turn": v * effect["perValue"], "cards": 0}]}, deck)
                   for v in (0, 1, 2)]
        return max((o for o in options if o), key=lambda o: o[0].value, default=None)
    if not deck.whole:
        return None
    joined = _join(effect, deck)
    raw = _lost([(joined, 0)], deck, always=True)
    if raw < 0.005:
        return None
    lead = max(deck.plans, key=lambda q: q.p())
    drops = [plan.p() - sum(p * s.p() for p, s in joined.fire(i, plan, 1.0)) for i, plan in enumerate(deck.plans)]
    main = max(range(len(drops)), key=lambda i: drops[i])
    # On a piece of a plan, or on the mana and the spells of the whole deck?
    pieces_left = union(p.p() - d for p, d in zip(deck.plans, drops, strict=True)) / deck.whole
    on_plan = drops[main] > 0.005 and pieces_left <= min(joined.mana, joined.spells)
    plan = deck.plans[main] if on_plan else lead
    role, _, names, _ = joined.hits[main]
    resource = "" if on_plan else "mana" if joined.mana <= joined.spells else "spells"
    room = _slack(effect["kind"], plan) if on_plan else 1
    best: Harm | None = None
    for way in effect["ways"]:
        if not _free_way(way, deck):
            continue
        turn = int(way["turn"])
        found = Harm(
            effect["kind"], _lost([(joined, turn)], deck), turn, int(way["cards"]), bool(way.get("openingHand")),
            bool(effect.get("fromHand")), bool(effect.get("each")), tuple(effect["colors"]), str(effect.get("how", "")),
            plan.label, plan.path.kind, plan.role(role) if on_plan else resource,
            names if on_plan else joined.stopped or _paid_cards(effect, deck), resource, plan.deadline(room), plan.undone(turn, room), raw)
        if best is None or found.value > best.value:
            best = found
    if best and effect["kind"] == "removal":
        best = replace(best, whole=tuple(q.name for group in plan.pieces for q in group if q.itself and _kills(effect, q.itself)))
    return (best, joined) if best and best.loss >= 0.005 else None


def _answers_back(card: Mapping[str, Any], harm: Harm, deck: DeckRead) -> float:
    """P(the deck holds a card that stops this one in time), mana aside."""
    if harm.from_hand or not deck.rows:
        return 0.0
    target, count = object_of(card), 0.0
    stays = not {"Instant", "Sorcery"} & set(target["types"]) and harm.kind not in ONCE
    for name, rows in deck.rows.items():
        found = _stops([r for r in rows if r["kind"] == "removal"] if harm.opening else rows, target, stays=stays)
        if not found or found[1] > max(1, harm.turn) + (stays and found[0] == "removes"):
            continue
        # An answer that costs mana slows the deck down as well: half. A discard, or a counterspell to pay for,
        # is in time on the same turn only when the deck plays first.
        ready = max(1, found[1]) if found[0] == "takes" else found[1]
        first = 0.5 if found[0] != "removes" and ready >= max(1, harm.turn) and stays else 1.0
        count += deck.copies[name] * found[2] * (0.5 if found[1] else CARD_PRICE) * first
    return holding(max(1, harm.turn), round(count), len(deck.cards)) if round(count) else 0.0


def harm(card: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], deck: DeckRead,
         memo: dict[str, Any] | None = None) -> Harm | None:
    """One cell of the table: the most this card takes from the deck. `memo`: kept per deck, cards that
    read the same share the work."""
    memo = {} if memo is None else memo
    best: Harm | None = None
    for row in rows:
        key = text_of(row)
        if key not in memo:
            memo[key] = _effect_harm(row, deck)
        if memo[key] and (best is None or memo[key][0].value > best.value):
            best = memo[key][0]
    if best is None:
        return None
    locks = [text_of(r) for r in rows if r["kind"] not in {*ONCE, "manaValueLock"}]
    parts = [memo[k] for k in locks if memo[k]]
    if len(parts) > 1 and best.kind not in ONCE:
        joined = _together([j for _, j in parts])
        best = replace(best, loss=_lost([(joined, best.turn)], deck), raw=_lost([(joined, 0)], deck, always=True))
    return replace(best, response=round(_answers_back(card, best, deck), 4))


# -- the table --------------------------------------------------------------------------------


Card = Mapping[str, Any]


def distinct(cards: Iterable[Card]) -> dict[str, Card]:
    out: dict[str, Card] = {}
    for card in cards:
        if not card.get("isToken"):
            out.setdefault(str(card.get("name")), card)
    return out


def read_pool(pool: Iterable[Card]) -> dict[str, list[dict[str, Any]]]:
    """Each disrupting card's rows, by name: what a database stores once per card."""
    return {name: found for name, card in distinct(pool).items() if (found := disruption(card))}


def column(pool: Mapping[str, Card], rows: Mapping[str, Sequence[Mapping[str, Any]]], deck: DeckRead) -> dict[str, Harm]:
    """The table's column of one deck: every pool card that takes something from it."""
    memo: dict[str, Any] = {}
    return {name: found for name, r in rows.items() if (found := harm(pool[name], r, deck, memo))}


def rules_version(card: Card) -> str:
    """Changes when the card's compiled rules do."""
    facts = [card.get(k) for k in ("rules", "manaCost", "typeLine", "power", "toughness")]
    return hashlib.sha256(f"{MODEL}{text_of(facts)}".encode()).hexdigest()[:12]


def deck_version(deck: DeckRead) -> str:
    facts = sorted((n, k, rules_version(deck.by_name[n])) for n, k in deck.copies.items())
    return hashlib.sha256(text_of(facts).encode()).hexdigest()[:12]


def table_rows(deck_id: str, deck: DeckRead, pool: Mapping[str, Card], cells: Mapping[str, Harm]) -> list[dict[str, Any]]:
    """The cells as storable rows. A row is stale when its card's or its deck's version changes; no other row is."""
    version = deck_version(deck)
    return [{"card": name, "deck": deck_id, "harm": round(h.value, 4), "kind": h.kind, "piece": h.role, "turn": h.turn,
             "deadline": h.deadline, "response": h.response, "rules": rules_version(pool[name]), "deckVersion": version}
            for name, h in cells.items()]


# -- the sample of decks ----------------------------------------------------------------------


def _main_copies(deck: Mapping[str, Any]) -> Counter[str]:
    return Counter(str(c.get("name")) for c in main_deck(deck["cards"]) if not c.get("isToken"))


def group_decks(meta_decks: Sequence[Mapping[str, Any]]) -> list[list[int]]:
    """Near-identical lists together: a list joins the first group whose first list shares `SAME_LIST` of
    the larger main deck with it. That first list stands for the group."""
    copies = [_main_copies(d) for d in meta_decks]
    groups: list[list[int]] = []
    for i, mine in enumerate(copies):
        near = next((g for g in groups if sum((mine & copies[g[0]]).values()) >= SAME_LIST * max(
            sum(mine.values()), sum(copies[g[0]].values()), 1)), None)
        if near is None:
            groups.append([i])
        else:
            near.append(i)
    return groups


def meta_pool(meta_decks: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The disruption cards of a sample of lists, by what their rules do. `lists` and `groups` count the
    lists and the distinct decks (`group_decks`) playing it, `main` / `side` the lists where it is in each."""
    groups = group_decks(meta_decks)
    of = {i: g for g, members in enumerate(groups) for i in members}
    out: dict[str, dict[str, Any]] = {}
    seen: dict[str, bool] = {}
    for i, deck in enumerate(meta_decks):
        for card in deck["cards"]:
            name = str(card.get("name"))
            if name not in seen:
                seen[name] = not card.get("isToken") and bool(disruption(card))
            if not seen[name]:
                continue
            row = out.setdefault(name, {"card": card, "lists": set(), "groups": set(), "copies": 0, "main": set(), "side": set()})
            row["lists"].add(i)
            row["groups"].add(of[i])
            row["copies"] += 1
            row["side" if card.get("isSideboard") else "main"].add(i)
    return {name: {**{k: len(v) if isinstance(v, set) else v for k, v in row.items()},
                   "sampleLists": len(meta_decks), "sampleGroups": len(groups)} for name, row in out.items()}


def baseline(columns: Iterable[Mapping[str, Harm]], names: Iterable[str]) -> dict[str, float]:
    """Each card's median harm over reference decks (their columns): how good it is against everyone."""
    found = list(columns)
    return {n: round(median(c[n].value if n in c else 0.0 for c in found), 4) for n in names} if found else {}


# -- the deck's own answers -------------------------------------------------------------------


def _stops(rows: Iterable[Mapping[str, Any]], target: Mapping[str, Any], *, stays: bool) -> tuple[str, int, float] | None:
    """(how, from which turn, how surely) these rows stop a card. `stays`: it is a permanent worth removing."""
    best: tuple[str, int, float] | None = None
    if "Land" in target["types"]:
        return None
    for row in rows:
        how, sure = "", 1.0
        if row["kind"] == "counter" and not target["uncounterable"]:
            how, sure = "counters", 0.5 if row.get("tax") else 1.0
        elif row["kind"] == "discard" and row.get("chosen"):
            how = "takes"
        elif row["kind"] == "removal" and stays and _kills(row, target):
            how = "removes"
        if not how or not hits(row.get("where"), target):
            continue
        turn = min((int(w["turn"]) for w in row["ways"] if not w.get("condition")), default=99)
        if best is None or (turn, -sure) < (best[1], -best[2]):
            best = (how, turn, sure)
    return best


def castable(row: Mapping[str, Any], deck: DeckRead) -> bool:
    """The deck's lands make the colours this way of answering asks for."""
    colors = {c for c, n in deck.sources.items() if holding(3, n, len(deck.cards)) >= COLOUR_ODDS}
    return set(row["colors"]) <= colors


def _own_answers(cards: Mapping[str, Card], deck: DeckRead, top: Sequence[tuple[str, float, bool]], pool: Mapping[str, Card], kind: str,
                 most: int = 8) -> list[dict[str, Any]]:
    """The cards that stop the most of the top threats, each threat counted for what it takes."""
    whole = sum(weight for _, weight, _ in top)
    out: list[dict[str, Any]] = []
    for name, card in cards.items():
        rows = [r for r in disruption(card) if castable(r, deck)]
        answered = {t: (*found, weight) for t, weight, stays in top
                    if (found := _stops(rows, object_of(pool[t]), stays=stays)) and found[1] <= LATE_TURN}
        if not answered or not whole:
            continue
        turn = min(a[1] for a in answered.values())
        score = sum(a[2] * a[3] for a in answered.values()) / whole * (1.0 if turn <= 1 else 0.85 if turn == 2 else 0.6)
        verbs: dict[str, list[str]] = {}
        for threat, (how, *_) in answered.items():
            verbs.setdefault(how, []).append(threat)
        lead = "Already in the deck:" if kind == "ownAnswer" else "For the sideboard:"
        out.append({"type": kind, "cards": [name], "missing": [], "score": round(score, 4),
                    "title": f"{lead} {_short(name)} answers {len(answered)} of the {len(top)} cards that hurt most.",
                    "why": [f"It {how} {_names(names, 4)}." for how, names in verbs.items()] + [
                        "It can be used for free." if turn == 0 else f"It can be used from turn {turn}."],
                    "evidence": {"answers": sorted(answered), "of": len(top), "turn": turn}})
    out = sorted((i for i in out if i["score"] >= WEAK), key=lambda i: (-i["score"], i["evidence"]["turn"], i["cards"][0]))
    return out[:most]


# -- what beats this deck ---------------------------------------------------------------------


def _family(h: Harm) -> str:
    return "sweepers" if h.each else FAMILY[h.kind]


def _short(name: str) -> str:
    return name.split(" // ")[0]


def _names(names: Sequence[str], most: int = 3) -> str:
    more = f" and {len(names) - most} more" if len(names) > most else ""
    return ", ".join(_short(n) for n in names[:most]) + more


def _pct(p: float) -> str:
    return f"{round(100 * p)}%"


def _start(h: Harm) -> str:
    return "from the opening hand" if h.opening else "for free" if h.turn == 0 else f"from turn {h.turn}"


def _list(names: Sequence[str], word: str = "and") -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {word} " + names[-1]


def _objects(h: Harm, deck: DeckRead, most: int = 3) -> list[str]:
    """The main cards hit, or what they make when only that is hit."""
    plan = next(p for p in deck.plans if p.label == h.plan)
    pieces = {q.name: q for group in plan.everything for q in group} if h.kind == "removal" else {}
    out = []
    for name in h.pieces[:most]:
        piece = pieces.get(name)
        alone = piece is not None and piece.makes and not (piece.itself and name in h.whole)
        out.append(f"the {'tokens' if h.each else 'token'} of {_short(name)}" if alone else _short(name))
    return out


def _says(name: str, h: Harm, deck: DeckRead, who: str) -> str:
    """The card, the piece it hits, the consequence and the turn it must be there by."""
    # An answer that acts once hits one of them. "Karn, the Great Creator" is Karn here: the evidence has whole names.
    hit = [n.split(",")[0] for n in _objects(h, deck)] or [f"{who} cards"]
    does = (REMOVES[h.how] if h.kind == "removal" else DOES[h.kind]).format(
        n=_list(hit, "or" if h.kind in ONCE and not h.each else "and"))
    if h.each:
        does += " at once"
    effect = "stops" if h.raw >= 0.6 else "weakens" if h.raw >= 0.3 else "slows down"
    aim = "mana" if h.resource == "mana" else "spells" if h.resource else AIMS[h.plan_kind]
    when = "it is used" if h.kind in ONCE else "it is in play"
    return f"{_short(name)} {does}: it {effect} {who} {aim} if {when} by turn {max(1, h.deadline)}."


def _evidence(h: Harm, deck: DeckRead) -> dict[str, Any]:
    return {
        "answer": h.kind, "family": _family(h), "plan": h.plan_kind, "role": h.role, "pieces": list(h.pieces),
        "hits": _objects(h, deck, 8), "harm": round(h.value, 4), "scoreMeaning": "a ranking score from the net, not a win rate",
        "planOdds": round(deck.whole, 4), "planOddsAfter": round(deck.whole * (1 - h.loss), 4),
        "lossIfInTime": round(h.raw, 4), "inTime": round(h.in_time, 4), "turn": h.turn, "deadline": h.deadline,
        "extraCards": h.cards, "openingHand": h.opening, "deckAnswers": h.response,
    }


def _why(h: Harm, deck: DeckRead, who: str) -> list[str]:
    plan = next(p for p in deck.plans if p.label == h.plan)
    why = []
    if not h.resource:
        why.append(f"{who.capitalize()} {AIMS[plan.path.kind]} needs {_needs(plan)}, together by turn {plan.path.turn} "
                   f"in {_pct(plan.p())} of draws.")
        if plan.order:
            why.append("In order: " + ", then ".join(plan.order) + ".")
        others = [p for p in deck.plans if p is not plan]
        second = max(others, key=lambda p: p.p(), default=None)
        why.append(f"There is another way to win, not hit the same way: {_needs(second)}." if second
                   else "There is no second way to win that we can read.")
    elif h.resource == "mana":
        why.append("It counts the spells that can no longer be paid for in time.")
    late = f" That is often too late: half of the plan is done by turn {max(1, h.deadline)}." if h.turn > max(1, h.deadline) else ""
    why.append(f"It works {_start(h)}.{late}")
    if h.response >= 0.05:
        why.append(f"{who.capitalize()} own answers to it are in hand in {_pct(h.response)} of draws.")
    return why


def _needs(plan: Plan) -> str:
    """The cards of each role of a plan."""
    parts = []
    for role in plan.path.roles:
        names = [_short(n).split(",")[0] for n, k in role.cards if k]
        shown = " or ".join(names[:3]) + (" or another" if len(names) > 3 else "")
        parts.append(f"{role.need} of {shown}" if role.need > 1 else shown)
    return ", plus ".join(parts)


def threats(cards: Sequence[Card], pool: Iterable[Card], sideboard_pool: Iterable[Card] = (), *,
            met: Mapping[str, Mapping[str, Any]] | None = None, everyone: Mapping[str, float] | None = None,
            deck: DeckRead | None = None, plans: Iterable[Mapping[str, Any]] = (), limit: int = 20) -> dict[str, Any]:
    """`cards`: the compiled deck, one entry per physical card. `pool`: any compiled cards (those of
    `meta_pool` for a metagame sample, passed again as `met` for the counts). `everyone`: `baseline` over
    reference decks, to tell sideboard hate from cards good against everyone. `deck`: `read_deck(cards)`
    when it is stored. `plans`: plans found elsewhere, such as combos (`plans.outside_plan`). Items: "hate", "general" ("threat" without `everyone`), "pair", "noWeakPoint" (a
    kind of answer that does little), "ownAnswer", "sideboard"."""
    began = time.perf_counter()
    pool_cards = distinct(pool)
    deck = with_plans(deck, plans) if deck else read_deck(cards, plans)
    rows = read_pool(pool_cards.values())
    found = column(pool_cards, rows, deck)
    # Cards that do about the same: those met more often first.
    lists = {n: int(row.get("lists", 0)) for n, row in (met or {}).items()}
    ranked = sorted(found, key=lambda n: (-round(found[n].value * 20), -lists.get(n, 0), -found[n].value, found[n].turn, n))
    groups: dict[tuple[str, str], list[str]] = {}
    for name in ranked:
        groups.setdefault((_family(found[name]), found[name].role), []).append(name)
    items: list[dict[str, Any]] = []
    for name in ranked:
        h = found[name]
        same = groups[(_family(h), h.role)]
        if len(items) >= limit or h.value < WEAK:
            break
        if same.index(name) >= PER_KIND:
            continue
        usual = None if everyone is None else everyone.get(name, 0.0)
        kind = "threat" if usual is None else "hate" if h.value >= max(NARROW_LOSS, NARROW_GAIN * usual) else "general"
        why = _why(h, deck, "your")
        if usual is not None:
            why.append("It does far more here than against the median deck of the sample." if kind == "hate"
                       else "It does not stand out here: it is about as good against the median deck of the sample."
                       if h.value < NARROW_GAIN * usual else "Few decks fear it, and it only does a little here.")
        seen = None
        if met is not None:
            row = met.get(name, {})
            seen = {k: row.get(k, 0) for k in ("lists", "groups", "copies", "main", "side", "sampleLists", "sampleGroups")}
            why.append(f"{seen['lists']} of the {seen['sampleLists']} lists of the local sample play it (a sample, not metagame shares).")
        items.append({"type": kind, "cards": [name], "missing": [], "score": round(min(1.0, h.value), 4),
                      "title": _says(name, h, deck, "your"),
                      "why": why, "evidence": {**_evidence(h, deck), "everyone": usual, "met": seen,
                                               "chanceToHold": round(holding(0 if h.opening else max(h.turn, h.deadline)), 4),
                                               "similar": [n for n in same[PER_KIND:15] if found[n].value >= WEAK]}})
    top = [(i["cards"][0], float(i["score"]), found[i["cards"][0]].kind not in ONCE) for i in items]
    items += _pairs(found, rows, deck, [n for n, _, _ in top])
    best: dict[str, float] = {"sweepers" if e.get("each") else FAMILY[str(e["kind"])]: 0.0 for r in rows.values() for e in r}
    for h in found.values():
        best[_family(h)] = max(best[_family(h)], h.value)
    for family, most in sorted(best.items()):
        if most < WEAK:
            items.append({"type": "noWeakPoint", "cards": [], "missing": [], "score": round(most, 4),
                          "title": f"No weak point: {family}.",
                          "why": ["No card of this kind in the pool does more than slow this deck down."],
                          "evidence": {"family": family, "bestHarm": round(most, 4)}})
    own = distinct(c.get("definition", c) for c in cards)
    items += _own_answers(own, deck, top, pool_cards, "ownAnswer")
    candidates = {n: c for n, c in distinct(sideboard_pool).items() if n not in own}
    items += _own_answers(candidates, deck, top, pool_cards, "sideboard")
    unread = sorted(n for n, c in {**pool_cards, **own}.items() if interacts(c) is None)
    return {"kind": "threats", "version": 1, "items": items, "unread": unread, "ms": round(1000 * (time.perf_counter() - began), 1)}


def _pairs(found: Mapping[str, Harm], rows: Mapping[str, Sequence[Mapping[str, Any]]], deck: DeckRead, top: Sequence[str],
           singles: int = 6, most: int = 3) -> list[dict[str, Any]]:
    """The best pairs among the best card of each kind: two answers on the same net, when they do more together."""
    leaders: dict[tuple[str, str], str] = {}
    for name in top:
        leaders.setdefault((_family(found[name]), found[name].role), name)
    names = list(leaders.values())[:singles]
    used = {}
    for name in names:
        tried = [t for row in rows[name] if (t := _effect_harm(row, deck)) and t[0].kind == found[name].kind]
        used[name] = max(tried, key=lambda t: t[0].value)
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            (ha, ja), (hb, jb) = used[a], used[b]
            both = _lost([(ja, ha.turn), (jb, hb.turn)], deck)
            gain = both - max(ha.loss, hb.loss)
            if gain >= 0.1:
                out.append((both, gain, a, b, ha, hb))
    out.sort(key=lambda x: (-x[0], -x[1], x[2], x[3]))
    return [{"type": "pair", "cards": [a, b], "missing": [], "score": round(both, 4),
             "title": f"{_short(a)} and {_short(b)} together do much more than either alone.",
             "why": [_says(a, ha, deck, "your"), _says(b, hb, deck, "your")],
             "evidence": {"together": round(both, 4), "alone": [round(ha.loss, 4), round(hb.loss, 4)], "gain": round(gain, 4)}}
            for both, gain, a, b, ha, hb in out[:most]]


# -- what our cards beat ----------------------------------------------------------------------


def cast_odds(card: Card, h: Harm, ours: DeckRead) -> float:
    """P(our lands pay for the card by the turn it is needed): the mana, then each colour."""
    if h.turn == 0 or h.opening:
        return 1.0
    turn = max(h.turn, h.deadline)
    chance = _p_mana(ours.base, h.turn, turn)
    pips = parse_cost(str(card.get("manaCost") or "").split("//")[0])["pips"]
    for color in h.colors:
        if ours.sources:
            seen = (cards_seen(turn), cards_seen(turn, False))
            chance *= sum(assembled((ours.sources[color],), (min(max(1, int(pips.get(color, 1))), 2),), 0, len(ours.cards), s) for s in seen) / 2
    return chance


def disrupts(cards: Sequence[Card], meta_decks: Sequence[Mapping[str, Any]], *, reads: Mapping[int, DeckRead] | None = None,
             ours: DeckRead | None = None, limit: int = 60) -> dict[str, Any]:
    """Which of our disruption cards are good against which decks: the cells of `threats`, by row.

    `cards`: our compiled deck, `isSideboard` marking the sideboard. `meta_decks`: `{"name", "cards"}` lists,
    with `"plans"` for those found elsewhere (`plans.outside_plan`);
    near-identical ones count once (`group_decks`). `reads`: stored `read_deck`s by index in `meta_decks`.
    Items: "summary" (per deck: our best cards, or that we have no good answer, and what to bring in and take
    out), "answer" (one card against one deck) and "breadth" (one card against the sample). The swaps are a
    suggestion read from the net, not a measured win rate."""
    began = time.perf_counter()
    ours = ours or read_deck(cards)
    all_cards = distinct(cards)
    rows = read_pool(all_cards.values())
    copies = {side: Counter(str(c.get("name")) for c in cards if bool(c.get("isSideboard")) == (side == "side"))
              for side in ("main", "side")}
    # Our lands and the cards of our own plans stay in, whatever they do to the opponent.
    ours_wins = {q.name for p in ours.plans if p.path.kind != "spells" for group in p.pieces for q in group}
    ours_wins |= {n for n, c in all_cards.items() if is_land(c)}
    reads = reads or {}
    summaries: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    seen: list[tuple[str, Mapping[str, float]]] = []
    for members in group_decks(meta_decks):
        first = members[0]
        more = meta_decks[first].get("plans") or ()
        deck = with_plans(reads[first], more) if first in reads else read_deck(meta_decks[first]["cards"], more)
        title = str(meta_decks[first].get("name") or f"deck {first + 1}")
        cells = column(all_cards, rows, deck)
        worth = {n: h.value * cast_odds(all_cards[n], h, ours) for n, h in cells.items()}
        seen.append((title, worth))
        order = sorted(rows, key=lambda n: (-worth.get(n, 0.0), n))
        have = {n: {side: round(holding(max(cells[n].turn, cells[n].deadline) if not cells[n].opening else 0, k, max(40, len(ours.cards))), 4)
                    for side in ("main", "side") if (k := copies[side][n])} for n in cells}
        best = [n for n in order if worth.get(n, 0.0) >= GOOD]
        dead = [n for n in reversed(order) if copies["main"][n] and n not in ours_wins and worth.get(n, 0.0) < WEAK]
        out_slots = sum(copies["main"][n] for n in dead)
        bring = [n for n in best if copies["side"][n]]
        why = [_says(n, cells[n], deck, "their") for n in best[:5]]
        if bring:
            why.append(f"Suggestion: bring in {_names(bring, 5)}.")
        if dead:
            why.append(f"Suggestion: take out {_names(dead, 5)}, which do little here.")
        good = _names(best, 3)
        summaries.append({
            "type": "summary", "cards": best[:5], "missing": [], "score": round(worth.get(order[0], 0.0), 4) if order else 0.0,
            "title": f"Against {title}: {good}." if best else f"Against {title}: no good answer.",
            "why": why or ["None of our cards does more than slow this deck down."],
            "evidence": {
                "deck": title, "lists": len(members), "similarLists": [str(meta_decks[i].get("name")) for i in members[1:]],
                "noGoodAnswer": not best, "plans": [{"label": p.label, "turn": p.path.turn, "odds": round(p.p(), 4)} for p in deck.plans],
                "in": {n: copies["side"][n] for n in bring}, "out": {n: copies["main"][n] for n in dead}, "outCopies": out_slots,
                "basis": "suggestion from the net, not a measured win rate"}})
        for n in order:
            if worth.get(n, 0.0) < 2 * WEAK:
                break
            h = cells[n]
            answers.append({
                "type": "answer", "cards": [n], "missing": [], "score": round(worth[n], 4),
                "title": f"{_short(n)} is {'strong' if worth[n] >= 0.4 else 'good' if worth[n] >= GOOD else 'fair'} against {title}. "
                         f"{_says(n, h, deck, 'their')}",
                "why": _why(h, deck, "their"),
                "evidence": {**_evidence(h, deck), "deck": title, "castInTime": round(worth[n] / h.value, 4), "chanceToHold": have[n],
                             "copies": {s: copies[s][n] for s in ("main", "side")}, "rules": rules_version(all_cards[n])}})
    breadth: list[dict[str, Any]] = []
    for n in rows:
        strong = sorted((t for t, w in seen if w.get(n, 0.0) >= GOOD))
        weak = sorted((t for t, w in seen if w.get(n, 0.0) < WEAK))
        side = "main" if copies["main"][n] else "side"
        breadth.append({
            "type": "breadth", "cards": [n], "missing": [], "score": round(len(strong) / max(1, len(seen)), 4),
            "title": f"{_short(n)} really hurts {len(strong)} of the {len(seen)} decks of the sample and is close to dead against {len(weak)}.",
            "why": [f"Good against {_names(strong, 5)}." if strong else "It is no real answer to any deck of the sample.",
                    f"Close to dead against {_names(weak, 5)}." if weak else "It is never close to dead."],
            "evidence": {"hurts": strong, "dead": weak, "decks": len(seen), "median": round(median(w.get(n, 0.0) for _, w in seen), 4)
                         if seen else 0.0, "where": side, "copies": {s: copies[s][n] for s in ("main", "side")}}})
    breadth.sort(key=lambda i: (-i["score"], i["cards"][0]))
    answers.sort(key=lambda i: (-i["score"], i["evidence"]["deck"], i["cards"][0]))
    unread = sorted(n for n, c in all_cards.items() if interacts(c) is None)
    return {"kind": "disrupts", "version": 1, "items": [*summaries, *answers[:limit], *breadth], "unread": unread,
            "ms": round(1000 * (time.perf_counter() - began), 1)}
