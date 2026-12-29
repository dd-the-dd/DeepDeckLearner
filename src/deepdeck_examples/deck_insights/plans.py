"""A deck's ways to win as a small net, for the threats: what each piece is and how it can be hit.

A **plan** is a `dependency.Path` seen as a net: each role is a place that needs tokens (copies of
interchangeable cards), and winning is the transition that takes one token from each. The plans are
those of `dependency.deck_paths` (reanimation, combos, assembled threats, alternative wins) and, read
here, the deck's threats (creatures that hit, token makers, planeswalkers), a storm turn, a graveyard
engine, big mana lands, a land that becomes a huge token, burn, and an explosive start.
`P(plan)` is the chance to have seen its tokens by its turn (`dependency.assembled`, exact), 0 before the
first turn its mana allows.

Each piece says where its token lives on the way (hand, stack, graveyard, battlefield), so a disruption
card has a place to take tokens from or a transition to stop. `Plan.need_more` and `Plan.without` are the
two things it can do: ask for one more token in a role, or turn cards off.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any

from ..deck_profile import (
    CHEAT_ABOVE,
    ManaBase,
    _fetch_targets,
    _front,
    _percentile,
    _walk,
    cards_seen,
    cheapest_cost,
    is_land,
    land_colors,
    land_kind,
    main_deck,
    mana_role,
)
from ..dependency import Path, Role, assembled, deck_paths
from ..effect_graph.cast_profile import cast_profile, subtypes
from ..effect_graph.cuts import _int
from .disruption import disruption, object_of, text_of, tokens_of

CROWD = 20
"""Creatures from which a deck with few single threats wins by their number."""
MANY_THREATS = 12
"""From this many threats a deck wins by landing two of them by turn 4, below by keeping one by turn 5."""
SPELLS_LIVE = 3
MIN_PLAN = 0.1


@dataclass(frozen=True)
class Piece:
    """What one card is to a plan: how it can be hit."""

    name: str
    copies: int
    spell: Mapping[str, Any]
    cast: bool = True
    """It uses the stack; False for a land, or a card put into play or binned."""
    hand: bool = True
    bodies: tuple[Mapping[str, Any], ...] = ()
    """The objects the plan needs on the battlefield: the permanent itself, or the tokens it makes."""
    yard: bool = False
    """The plan needs it in the graveyard, or a full graveyard to pay for it."""
    returns: bool = False
    """It comes back to the battlefield from the graveyard."""
    yard_cast: bool = False
    cheated: bool = False
    storm: bool = False
    trigger: bool = False
    player: bool = False
    """It wins by targeting a player."""
    ability: bool = False
    """The plan uses its activated ability, not only its body."""
    uses: frozenset[str] | None = None
    """The kinds of its abilities the plan was seen to activate ("ability", "mana"), None when it was not played."""
    fuel: int = 0
    """The mana it nets, for one-shot mana."""
    need: int = 1
    """How many of its copies the plan needs, for a card it finds by itself."""
    itself: Mapping[str, Any] | None = None
    """The card as a permanent, when the plan needs it to stay. `bodies` may be what it makes instead."""
    makes: int = 0
    """The tokens it makes, when the plan attacks with them."""
    again: bool = False
    """It keeps making them (Field of the Dead): one token gone stops nothing."""


@dataclass(frozen=True)
class Plan:
    path: Path
    pieces: tuple[tuple[Piece, ...], ...]
    first: int = 1
    """The first turn its mana allows."""
    lasting: bool = False
    """It wins by attacking: a few turns after it is assembled."""
    mana: int = 0
    """What it costs in all: before that turn it also needs its fast mana (`fast` cards)."""
    fast: int = 0
    given: tuple[Piece, ...] = ()
    """The cards the plan finds by itself (in the library it mills): nothing to draw, everything to lose."""
    kept: float = 1.0
    """What is left of `given`."""
    order: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        return self.path.label

    def p(self, turn: int | None = None) -> float:
        turn = self.path.turn if turn is None else turn
        if turn < self.first:
            return 0.0
        short = self.mana - turn if turn < self.path.turn else 0
        paid = 1.0 if short <= 0 else sum(assembled((self.fast,), (short,), 0, self.path.size, cards_seen(turn, on_play))
                                          for on_play in (True, False)) / 2 if self.fast >= short else 0.0
        return self.path.p(turn) * paid * self.kept

    @property
    def everything(self) -> tuple[tuple[Piece, ...], ...]:
        """The pieces by role, the ones it finds by itself last."""
        return (*self.pieces, self.given) if self.given else self.pieces

    def role(self, i: int) -> str:
        return self.path.roles[i].label if i < len(self.path.roles) else "the cards it finds by itself"

    def undone(self, turn: int, slack: int = 0) -> float:
        """The share of the plan still to come when an answer of this turn is ready (play and draw averaged)."""
        whole, turn = self.p(), max(0, turn - slack)
        done = [self.p(t) if t > 0 else 0.0 for t in (turn - 1, turn)]
        return max(0.0, 1 - sum(done) / 2 / whole) if whole and turn else 1.0

    def deadline(self, slack: int = 0) -> int:
        """The last turn an answer still stops half of the plan."""
        return max((t for t in range(self.path.turn + slack + 1) if self.undone(t, slack) >= 0.5), default=0)

    def need_more(self, role: int, more: int = 1) -> Plan:
        """One token (or `more`) of this role was taken or cancelled."""
        roles = tuple(replace(r, need=r.need + more) if role == j else r for j, r in enumerate(self.path.roles))
        return replace(self, path=replace(self.path, roles=roles))

    def without(self, dead: Mapping[str, float]) -> Plan:
        """These cards do nothing any more (a share of each, in whole copies)."""
        kept = self.kept
        for q in self.given:
            kept *= 1 - dead.get(q.name, 0.0)
        if not any(dead.get(c) for r in self.path.roles for c, _ in r.cards):
            return replace(self, kept=kept)
        roles = tuple(replace(r, cards=tuple((c, round(n * (1 - dead.get(c, 0.0)))) for c, n in r.cards))
                      for r in self.path.roles)
        # A tutor finds nothing once every copy of a role is dead.
        tutors = self.path.tutors if all(any(n for _, n in r.cards) for r in roles) else 0
        return replace(self, kept=kept, path=replace(self.path, roles=roles, tutors=tutors))


@dataclass
class DeckRead:
    """Everything the threats read from a deck; `plans` is the slow part."""

    cards: list[Mapping[str, Any]]
    plans: list[Plan]
    copies: Counter[str] = field(default_factory=Counter)
    by_name: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    ms: float = 0.0

    @cached_property
    def spells(self) -> list[Mapping[str, Any]]:
        return [c for c in self.cards if not is_land(c)]

    @cached_property
    def objects(self) -> dict[str, dict[str, Any]]:
        return {name: object_of(c) for name, c in self.by_name.items()}

    @cached_property
    def rows(self) -> dict[str, list[dict[str, Any]]]:
        """Its own disruption, to answer back."""
        return {name: found for name, c in self.by_name.items() if (found := disruption(c))}

    @cached_property
    def basic_types(self) -> set[str]:
        return {t for c in self.cards if is_land(c) and "Basic" in _front(c.get("typeLine"))
                for t in subtypes(_front(c.get("typeLine")))}

    @cached_property
    def base(self) -> ManaBase:
        kinds = Counter(land_kind(c, self.basic_types) for c in self.cards if is_land(c))
        return ManaBase(tuple(sorted(kinds.items())), len(self.cards))

    @cached_property
    def key(self) -> int:
        """The mana 95% of its castable spells ask for."""
        costs = [cheapest_cost(c) for c in self.spells]
        return max(1, _percentile([x for x in costs if x <= CHEAT_ABOVE], 0.95))

    @cached_property
    def sources(self) -> Counter[str]:
        """Lands that make each colour."""
        fetchable: dict[str, str] = {}
        lands = {n: c for n, c in self.by_name.items() if is_land(c)}
        for c in lands.values():
            if _fetch_targets(c) is None:
                for t in subtypes(_front(c.get("typeLine"))):
                    fetchable[t] = "".join(sorted(set(fetchable.get(t, "")) | set(land_colors(c, {}))))
        out: Counter[str] = Counter()
        for n, c in lands.items():
            for color in land_colors(c, fetchable):
                out[color] += self.copies[n]
        return out

    @cached_property
    def whole(self) -> float:
        return union(p.p() for p in self.plans)

    def live(self, dead: Mapping[str, float]) -> float:
        """P(three spells that do something among the cards seen by turn 3), against the whole deck's."""
        left = round(sum(1 - dead.get(str(c.get("name")), 0.0) for c in self.spells))
        odds = [assembled((n,), (SPELLS_LIVE,), 0, len(self.cards), cards_seen(3)) for n in (left, len(self.spells))]
        return odds[0] / odds[1] if odds[1] else 1.0


def union(odds: Iterable[float]) -> float:
    miss = 1.0
    for p in odds:
        miss *= 1 - p
    return 1 - miss


# -- what a card is, from its rules -----------------------------------------------------------


def _keyword(card: Mapping[str, Any], *names: str) -> bool:
    found = {str((r.get("ability") or {}).get("kind")) for r in card.get("rules") or []}
    found |= {str(a.get("kind")) for r in card.get("rules") or [] for a in r.get("abilities") or [] if isinstance(a, Mapping)}
    return bool(found & set(names))


def _hand_mana(card: Mapping[str, Any]) -> bool:
    return any(r.get("activationZone") == "hand" and '"addMana"' in text_of(r) for r in card.get("rules") or [])


def _returns(card: Mapping[str, Any]) -> bool:
    """It puts itself from the graveyard onto the battlefield (Bloodghast, Narcomoeba)."""
    for rule in card.get("rules") or []:
        if '"graveyard"' in text_of(rule) and any(
                n.get("kind") == "moveCards" and (n.get("to") or {}).get("kind") == "battlefield"
                and ((n.get("cards") or {}).get("kind") == "self"
                     or ((n.get("cards") or {}).get("object") or {}).get("kind") == "self") for n in _walk(rule)):
            return True
    return False


def _enters(card: Mapping[str, Any]) -> bool:
    return any(r.get("kind") == "triggeredAbility" and '"enterBattlefield"' in text_of(r.get("event")) for r in card.get("rules") or [])


def _yard_cast(card: Mapping[str, Any]) -> bool:
    return _keyword(card, "flashback", "escape", "graveyardCastWithDiscard") or any(
        m.get("kind") == "castingPermission" and m.get("sourceZone") == "graveyard"
        for r in card.get("rules") or [] for m in r.get("modifiers") or [])


def _yard_paid(card: Mapping[str, Any]) -> bool:
    """A threat worth little without a graveyard: delve, escape, power counted from a graveyard."""
    return _keyword(card, "delve", "escape") or any(
        m.get("kind") == "setBasePowerToughness" and "graveyard" in text_of(m).casefold()
        for r in card.get("rules") or [] for m in r.get("modifiers") or [])


def activates(card: Mapping[str, Any], *, mana: bool) -> bool:
    kinds = {"activatedAbility", "manaAbility"} if mana else {"activatedAbility"}
    return any(r.get("kind") in kinds and r.get("activationZone") in {None, "battlefield"}
               for r in card.get("rules") or []) or "Planeswalker" in _front(card.get("typeLine"))


def relies(piece: Piece, card: Mapping[str, Any], *, mana: bool) -> bool:
    """Stopping the activated abilities of the card stops the plan; `mana`: its mana abilities are stopped too.
    A nonland card that makes mana is taken to be there for that, unless the plan was seen to use the rest."""
    if piece.uses is not None:
        return bool(piece.uses & ({"ability", "mana"} if mana else {"ability"}))
    if not mana and not is_land(card) and makes_mana(card):
        return False
    return activates(card, mana=mana)


def makes_mana(card: Mapping[str, Any]) -> bool:
    return any(r.get("kind") == "manaAbility" for r in card.get("rules") or [])


def _hits_player(card: Mapping[str, Any]) -> float:
    """The damage or life a spell takes from a player it targets."""
    best = 0.0
    for rule in card.get("rules") or []:
        players = {str(d.get("id")) for d in (rule.get("declaration") or {}).get("decisions") or []
                   if any(c.get("kind") in {"players", "anyTarget"} for c in [
                       d.get("candidates") or {}, *((d.get("candidates") or {}).get("sets") or [])])}
        for node in _walk(rule.get("effects") or []):
            if node.get("kind") in {"dealDamage", "loseLife", "mill"}:
                target = node.get("recipient") or node.get("player") or {}
                if str(target.get("id")) in players:
                    amount = (node.get("amount") or node.get("count") or {}).get("value")
                    best = max(best, float(amount) if isinstance(amount, (int, float)) else 1.0)
    return best


def _big_land(card: Mapping[str, Any]) -> bool:
    """A land that makes two mana or more, alone or with its friends (Ancient Tomb, Cloudpost, Tron)."""
    if not is_land(card):
        return False
    for rule in card.get("rules") or []:
        for node in _walk(rule) if rule.get("kind") == "manaAbility" else []:
            mana = node.get("mana") if node.get("kind") == "addMana" else None
            if isinstance(mana, str) and mana.count("{") >= 2:
                return True
            if isinstance(mana, Mapping) and (mana.get("kind") == "conditionalMana" or isinstance(mana.get("amount"), Mapping)
                                              and mana["amount"].get("kind") == "countPermanents"):
                return True
    return False


def _fills_yard(card: Mapping[str, Any]) -> bool:
    if _keyword(card, "dredge"):
        return True
    for rule in card.get("rules") or []:
        for node in _walk(rule.get("effects") or []):
            kind = node.get("kind")
            player = (node.get("player") or node.get("performer") or {}).get("kind")
            if kind in {"mill", "revealFromTopUntilCount"} and player in {None, "controllerOf", "chosenTarget"}:
                return True
            if kind in {"discardCards", "discardHand"} and player == "controllerOf":
                return True
        if any(c.get("kind") in {"discardCard", "discardCards", "discardHand"} and (c.get("card") or {}).get("kind") != "self"
               for c in rule.get("costs") or []):
            return True
    return False


def _finds_spell(card: Mapping[str, Any]) -> bool:
    """A search of its controller's library for something else than a land."""
    for rule in card.get("rules") or []:
        wheres = [(n.get("candidates") or {}).get("where") for n in _walk(rule.get("effects") or [])
                  if n.get("kind") == "chooseCards" and ((n.get("candidates") or {}).get("zone") or {}).get("kind") == "library"]
        if any('"Land"' not in text_of(w) or '"not"' in text_of(w) for w in wheres):
            return True
        text = text_of(rule.get("effects"))
        if not wheres and '"recordLibrarySearch"' in text and '"Land"' not in text:
            return True
    return False


def _cheats(card: Mapping[str, Any]) -> bool:
    """It puts a card from its controller's hand onto the battlefield (Show and Tell, Sneak Attack)."""
    if is_land(card):
        return False
    for rule in card.get("rules") or []:
        text = text_of(rule.get("effects"))
        if rule.get("kind") in {"spellAbility", "activatedAbility"} and '"hand"' in text and '"chooseCards"' in text and any(
                n.get("kind") == "moveCards" and (n.get("to") or {}).get("kind") == "battlefield"
                and (n.get("cards") or {}).get("kind") == "decisionResult" for n in _walk(rule.get("effects") or [])) and (
                '"library"' not in text):
            return True
    return False


def _hitter(card: Mapping[str, Any]) -> bool:
    """A threat: a body of power 2, one that grows or flips, a planeswalker, a token maker."""
    if _hand_mana(card):
        return False
    if is_land(card):
        return any((t["power"] or 0) < 10 for t in _fighters(card))  # a huge token is its own plan
    if cheapest_cost(card) > CHEAT_ABOVE:
        return False
    if "Planeswalker" in _front(card.get("typeLine")):
        return True
    rules = card.get("rules") or []
    if "Creature" in _front(card.get("typeLine")):
        faces = [float(f["power"]) for r in rules for f in r.get("transformFaces") or []
                 if isinstance(f, Mapping) and str(f.get("power")).isdigit()]
        grows = any(m.get("kind") in {"modifyPowerToughness", "setBasePowerToughness"}
                    and (m.get("objects") or {}).get("kind") == "self" for r in rules for m in r.get("modifiers") or [])
        return (object_of(card)["power"] or 0) >= 2 or max(faces, default=0) >= 2 or grows or '"transformPermanent"' in text_of(rules)
    return not _keyword(card, "storm") and any("Creature" in t["types"] for t in _fighters(card))


def _fighters(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The tokens it makes that attack: some power, or an ability that gives it (not an Eldrazi Spawn)."""
    return [t for t in tokens_of(card) if (t["power"] is None or t["power"] >= 1) or "staticAbility" in t["keywords"]]


def _makes(card: Mapping[str, Any]) -> tuple[int, bool]:
    """(how many tokens it makes, whether it goes on making them)."""
    count, again = 0, False
    for rule in card.get("rules") or []:
        made = [n for n in _walk(rule) if n.get("kind") == "createTokens"]
        if not made:
            continue
        text, event = text_of(rule), rule.get("event") or {}
        count += sum(int(_int(n.get("quantity")) or 2) for n in made)
        gone = any(n.get("kind") == "sacrificePermanent" and (n.get("permanent") or {}).get("kind") == "self" for n in _walk(rule))
        if gone or rule.get("kind") not in {"activatedAbility", "triggeredAbility"}:
            continue
        if event.get("kind") == "sagaChapterReached":
            count += '"grantAbility"' in text  # one now, one with the last chapter
            continue
        events = event.get("events") or [event]
        again |= rule["kind"] == "activatedAbility" or any(
            e.get("kind") not in {"enterBattlefield", "spellCast"} or (e.get("object") or {}).get("kind") not in {None, "self"}
            for e in events)
    return max(1, count), again


def _piece(card: Mapping[str, Any], copies: int, **flags: Any) -> Piece:
    """The card as a piece the deck casts; `flags` say what differs."""
    land = is_land(card)
    permanent = land or not {"Instant", "Sorcery"} & set(_front(card.get("typeLine")).split())
    tokens = tuple(_fighters(card))
    body = object_of(card)
    # A creature is its own body; a land or a spell that makes tokens wins with them.
    bodies = (body,) if permanent and ("Creature" in body["types"] or not tokens) else tokens
    makes, again = _makes(card) if bodies is tokens and tokens else (0, False)
    if flags.get("bodies") == ():
        makes = 0
    base: dict[str, Any] = {
        "itself": body if permanent and flags.get("bodies") != () else None, "makes": makes, "again": again,
        "cast": not land, "hand": not land, "bodies": bodies, "yard_cast": _yard_cast(card), "returns": _returns(card),
        "ability": activates(card, mana=True) and "Creature" not in body["types"],
        "storm": _keyword(card, "storm"), "player": _hits_player(card) > 0 and not permanent,
    }
    return Piece(str(card.get("name")), copies, body, **{**base, **flags})


def _start(roles: Iterable[Sequence[Mapping[str, Any]]], fast: int) -> int:
    """The first turn the dearest role's cheapest card can be cast; fast mana gains a turn, or two."""
    dearest = max((min((cheapest_cost(c) for c in role), default=0) for role in roles), default=0)
    return max(1, dearest - (2 if fast >= 12 else 1 if fast >= 6 else 0))


# -- the plans --------------------------------------------------------------------------------


Cards = Mapping[str, Mapping[str, Any]]


class _Builder:
    def __init__(self, cards: Sequence[Mapping[str, Any]], copies: Counter[str], by_name: Cards) -> None:
        self.cards, self.copies, self.by_name = cards, copies, by_name
        self.fuel = {n: c for n, c in by_name.items() if mana_role(c) in {"oneShot", "ritual"} or _hand_mana(c)
                     or mana_role(c) == "permanent" and not is_land(c) and cheapest_cost(c) == 0}
        self.big = {n: c for n, c in by_name.items() if _big_land(c)}
        self.fast = self.count({**self.fuel, **self.big})
        self.plans: list[Plan] = []

    def count(self, group: Iterable[str]) -> int:
        return sum(self.copies[n] for n in group)

    def pick(self, test: Any) -> dict[str, Mapping[str, Any]]:
        return {n: c for n, c in self.by_name.items() if test(c)}

    def add(self, kind: str, label: str, roles: Sequence[tuple[str, Cards, int, Mapping[str, Any]]], turn: int,
            tutors: int = 0, *, lasting: bool = False, first: int | None = None, extra: int = 0) -> None:
        """`roles`: (label, cards, how many are needed, piece flags: values or functions of the card).
        `extra`: mana the plan pays outside its roles."""
        named = tuple(Role(label, tuple(sorted(((n, self.copies[n]) for n in group), key=lambda kv: (-kv[1], kv[0]))),
                           frozenset(), need) for label, group, need, _ in roles)
        pieces = tuple(tuple(_piece(c, self.copies[n], **{k: v(c) if callable(v) else v for k, v in flags.items()})
                             for n, c in group.items()) for _, group, _, flags in roles)
        cast = [list(group.values()) for _, group, _, flags in roles if flags.get("cast") is not False]
        spends = extra + sum(min((cheapest_cost(c) for c in role), default=0) for role in cast)
        self.plans.append(Plan(Path(kind, label, named, tutors, len(self.cards), turn), pieces,
                               _start(cast, self.fast) if first is None else first, lasting,
                               spends if kind in {"reanimation", "combo", "giantThreat", "altWin"} else 0, self.fast))

    def from_paths(self) -> None:
        for path in deck_paths(self.cards):
            groups = [{n: self.by_name[n] for n, _ in r.cards} for r in path.roles]
            if path.kind == "combat":
                continue  # `threats` reads it with tokens, flips and planeswalkers
            if path.kind == "reanimation":
                spells = {n: c for n, c in groups[0].items() if not _returns(c)}
                if spells:
                    self.add("reanimation", "reanimation", [
                        ("reanimation spells", spells, 1, {}),
                        ("creatures to reanimate", groups[1], 1, {"cast": False, "hand": False, "yard": True, "cheated": True,
                                                                  "returns": True, "yard_cast": False})],
                        path.turn, path.tutors, lasting=True, first=1, extra=1)  # one mana puts the creature there
                continue
            if path.kind == "altWin" and any(
                    _yard_cast(c) and '"Creature"' in text_of(c.get("rules")) and '"movedOntoBattlefield"' in text_of(c.get("rules"))
                    for c in self.by_name.values()):
                # It mills itself and brings the card back from there (Dread Return).
                back = {"cast": False, "hand": False, "yard": True, "returns": True, "yard_cast": False}
                empties = self.pick(lambda c: '"revealFromTopUntilCount"' in text_of(c.get("rules")) and _fills_yard(c))
                if empties:
                    # The cards that empty the library are the ones it draws and casts; all of it goes through the graveyard.
                    end = {n: c for group in groups for n, c in group.items()}
                    self.add("altWin", "emptying its library", [("the cards that empty its library", {**end, **empties}, 1, {
                        **back, **{k: lambda c, drawn=frozenset(empties): str(c.get("name")) in drawn for k in ("cast", "hand")},
                        "bodies": (), "trigger": True})], 4, first=1)
                    continue
            else:
                back = {}
            roles = []
            for r, group in zip(path.roles, groups, strict=True):
                cheat = path.kind == "giantThreat" and all(cheapest_cost(c) > 3 and not is_land(c) for c in group.values())
                roles.append((r.label, group, r.need, {
                    "cheated": cheat, **({"cast": False} if cheat else {}),
                    "trigger": lambda c: '"triggeredAbility"' in text_of(c.get("rules")), **back,
                    # Its trigger wins even once the body is gone.
                    **({"bodies": lambda c: () if _enters(c) else (object_of(c),)} if path.kind == "altWin" else {})}))
            self.add(path.kind, path.label, roles, path.turn, path.tutors, lasting=path.kind in {"giantThreat", "army"})

    def storm(self) -> None:
        cards = self.pick(lambda c: _keyword(c, "storm") and not any(e["kind"] == "counter" for e in disruption(c)))
        finds = self.pick(lambda c: not is_land(c) and (_finds_spell(c) or '"outsideGame"' in text_of(c.get("rules"))))
        mana = {**self.fuel, **self.pick(lambda c: any(m.get("kind") == "reduceCastingCost" for r in c.get("rules") or []
                                                       for m in r.get("modifiers") or []))}
        if cards and self.count(mana) >= 10:
            net = {"fuel": lambda c: max(1, len((cast_profile(c).get("mana") or {}).get("units") or []) - cheapest_cost(c)),
                   "bodies": (), "ability": lambda c: activates(c, mana=True)}
            self.add("storm", "storm turn", [
                ("storm cards and tutors", {**cards, **finds}, 1, {"trigger": lambda c: _keyword(c, "storm")}),
                ("fast mana", mana, 3, net)], 4, first=2)

    def cheat(self) -> None:
        if any(p.path.kind == "giantThreat" for p in self.plans):
            return
        enablers = self.pick(_cheats)
        giants = self.pick(lambda c: not is_land(c) and cheapest_cost(c) > CHEAT_ABOVE
                           and not {"Instant", "Sorcery"} & set(_front(c.get("typeLine")).split()))
        if enablers and giants:
            self.add("giantThreat", "a huge card put into play", [
                ("cards that put one into play", enablers, 1, {}),
                ("huge cards", giants, 1, {"cast": False, "cheated": True})], 5, lasting=True)

    def graveyard(self) -> None:
        recur = self.pick(lambda c: _returns(c) or _yard_cast(c) or _keyword(c, "dredge"))
        fills = self.pick(_fills_yard)
        # The cards that come back win; the ones that only refill the graveyard feed them.
        wins = {n: c for n, c in recur.items() if _returns(c) or _yard_cast(c) and n not in fills}
        works = wins if self.count(wins) >= 6 else recur
        if self.count(recur) >= 10 and self.count(fills) >= 4:
            self.add("graveyard", "graveyard engine", [
                ("cards that fill the graveyard", fills, 1, {"bodies": ()}),
                ("cards that work from the graveyard", works, 2,
                 {"cast": False, "hand": False, "yard": True, "cheated": _returns})], 3, lasting=True, first=1)

    def big_mana(self) -> None:
        def dear(least: int) -> dict[str, Mapping[str, Any]]:
            return self.pick(lambda c: not is_land(c) and str(c.get("name")) not in self.fuel and cheapest_cost(c) >= least)

        payoffs = dear(6) if self.count(dear(6)) >= 4 else dear(4)
        if self.count(self.big) >= 8 and payoffs:
            self.add("bigMana", "big mana lands", [("lands that make several mana", self.big, 2, {"ability": True}),
                                                   ("expensive spells", payoffs, 1, {})], 4, lasting=True, first=3)

    def land_token(self) -> None:
        makers = self.pick(lambda c: is_land(c) and any((t["power"] or 0) >= 10 for t in tokens_of(c)))
        helpers = self.pick(lambda c: str(c.get("name")) not in makers and (
            '"removeAllCounters"' in text_of(c.get("rules")) or is_land(c) and '"becomeCopyOfPermanent"' in text_of(c.get("rules"))))
        if makers and helpers:
            # One reading of the land: this one, which counts every card that sets it off.
            self.plans = [p for p in self.plans if p.path.kind != "combo" or not any(
                q.name in makers for group in p.pieces for q in group)]
            finds = self.pick(lambda c: not is_land(c) and '"recordLibrarySearch"' in text_of(c.get("rules"))
                              and '"Land"' in text_of(c.get("rules")))
            self.add("landToken", "a land that becomes a huge token", [
                ("the land that makes the token", makers, 1, {"trigger": True, "ability": False}),
                ("what sets it off", helpers, 1, {"ability": True})], 4, self.count(finds), lasting=True, first=2)

    def burn(self) -> None:
        spells = self.pick(lambda c: not is_land(c) and "Creature" not in _front(c.get("typeLine")) and _hits_player(c) >= 2
                           and '"mill"' not in text_of(c.get("rules")) and not _keyword(c, "storm"))
        if self.count(spells) >= 16:
            self.add("burn", "burn", [("burn spells and early creatures", {**self.pick(_hitter), **spells}, 5,
                                       {"returns": False, "yard": False})], 5, first=1)

    def explosive(self) -> None:
        early = self.pick(lambda c: not is_land(c) and str(c.get("name")) not in self.fuel and 3 <= cheapest_cost(c) <= CHEAT_ABOVE)
        if self.fast >= 14 and self.count(self.fuel) >= 6 and early and not any(
                p.path.kind in {"storm", "bigMana", "combo", "altWin"} and p.p() >= 0.5 for p in self.plans):
            self.add("explosive", "an explosive start", [
                ("fast mana", {**self.fuel, **self.big}, 2, {"bodies": (), "fuel": 1, "ability": True}),
                ("spells worth ramping to", early, 1, {})], 2, lasting=True, first=1)

    def threats(self) -> None:
        if any(p.path.kind == "burn" for p in self.plans):
            return
        cheated = {q.name for p in self.plans for group in p.pieces for q in group if q.cheated or q.yard}
        cards = {n: c for n, c in self.pick(_hitter).items() if n not in cheated}
        count = self.count(cards)
        crowd = {n: c for n, c in self.pick(lambda c: "Creature" in _front(c.get("typeLine")) and not is_land(c)
                                            and cheapest_cost(c) <= CHEAT_ABOVE and not _hand_mana(c)).items() if n not in cheated}
        if self.count(crowd) >= CROWD and count < MANY_THREATS and not self.plans:
            self.add("threats", "its creatures", [("threats", crowd, 3, {"yard": False, "returns": False, "player": False})],
                     4, lasting=True, first=1)
            return
        # The bodies of a combo deck are its pieces: a second route only when there are many.
        least = MANY_THREATS if any(p.path.kind in {"combo", "altWin", "graveyard"} and p.p() >= 0.5 for p in self.plans) else 6
        if count >= least or cards and not self.plans:
            many = count >= MANY_THREATS
            self.add("threats", "its threats", [("threats", cards, 2 if many else 1, {
                "yard": _yard_paid, "returns": False, "player": False,
                "ability": lambda c: "Planeswalker" in _front(c.get("typeLine")) or is_land(c)})],
                4 if many else 5, lasting=True, first=1)

    def build(self) -> list[Plan]:
        for step in (self.from_paths, self.cheat, self.storm, self.graveyard, self.big_mana, self.land_token, self.burn,
                     self.explosive, self.threats):
            step()
        kept = [p for p in self.plans if p.p() >= MIN_PLAN]
        if any(p.path.kind == "combo" for p in kept):  # the combo ends with that card: one route, not two
            kept = [p for p in kept if p.path.kind != "altWin"]
        if union(p.p() for p in kept) < 0.5 and all(p.path.kind in {"threats", "bigMana", "burn"} for p in kept):
            # Too little of how it wins is read: its spells as a whole stand for the rest.
            others = self.pick(lambda c: not is_land(c) and str(c.get("name")) not in self.fuel)
            self.add("spells", "its spells", [("spells", others, 3, {})], 4, first=1)
            kept.append(self.plans[-1])
        return kept


def outside_plan(plan: Mapping[str, Any], deck: DeckRead) -> Plan | None:
    """A plan found elsewhere (a combo search), as this module reads one. None when the deck lacks a piece.

    `{"label": "combo", "turn": 4, "tutors": 0, "order": [str], "pieces": [{"cards": [names], "need": 1,
    "zones": ["hand", "battlefield"]}]}`: the cards of one piece replace each other, and `zones` are the
    zones the piece goes through, in order. `"uses": {name: ["ability", "mana"]}`, when known, says which abilities
    of the card are activated. A piece starting in the library is found by the combo itself:
    it is not drawn, but graveyard hate or a lock on entering play still stops it (`need` copies of each card). A card that comes back
    lists "graveyard" before "battlefield", or before "stack" when it is cast from there."""
    roles, pieces, given, spends = [], [], [], 0
    for i, piece in enumerate(plan.get("pieces") or []):
        names = sorted({n for n in piece.get("cards") or [] if n in deck.by_name}, key=lambda n: (-deck.copies[n], n))
        need = int(piece.get("need", 1))
        if sum(deck.copies[n] for n in names) < need:
            return None
        zones = [str(z) for z in piece.get("zones") or ["hand", "battlefield"]]
        after = zones[zones.index("graveyard") + 1:] if "graveyard" in zones else []
        drawn = "hand" in zones
        flags = {"hand": drawn, "yard": "graveyard" in zones, "returns": "battlefield" in after, "yard_cast": "stack" in after}
        read = []
        for name in names:
            card = deck.by_name[name]
            cast = drawn and not is_land(card) and bool({"battlefield", "stack"} & set(zones[zones.index("hand") + 1:]))
            stays = "battlefield" in zones and not _enters(card)
            uses = (piece.get("uses") or {}).get(name)
            known = {} if uses is None else {"uses": frozenset(uses), "ability": bool(uses)}
            read.append(_piece(card, deck.copies[name], **flags, **known, need=need, cast=cast, cheated="battlefield" in zones and not cast,
                               trigger=any(r.get("kind") == "triggeredAbility" for r in card.get("rules") or []),
                               **({} if stays else {"bodies": ()})))
        if zones[0] == "library":
            given += read
            continue
        roles.append(Role(str(piece.get("label") or f"piece {i + 1}"), tuple((n, deck.copies[n]) for n in names), frozenset(), need))
        pieces.append(tuple(read))
        spends += min((cheapest_cost(deck.by_name[q.name]) for q in read if q.cast), default=0)
    if not roles:
        return None
    fast = sum(k for n, k in deck.copies.items() if mana_role(deck.by_name[n]) in {"oneShot", "ritual"} or _hand_mana(deck.by_name[n]))
    path = Path("outside", str(plan.get("label") or "combo"), tuple(roles), int(plan.get("tutors", 0)), len(deck.cards),
                int(plan.get("turn", 5)))
    return Plan(path, tuple(pieces), 1, False, spends, fast, tuple(given), order=tuple(str(s) for s in plan.get("order") or ()))


def with_plans(deck: DeckRead, plans: Iterable[Mapping[str, Any]]) -> DeckRead:
    """The deck with the plans found elsewhere (`outside_plan`) besides its own. Its bodies are then no second
    route unless there are many, and a plan of ours on the same cards is dropped."""
    found = [p for plan in plans if (p := outside_plan(plan, deck)) and p.p() > 0]
    if not found:
        return deck
    used = {q.name for p in found for group in p.everything for q in group}
    own = [p for p in deck.plans if p.path.kind != "spells"
           and not (p.path.kind in {"threats", "explosive"} and sum(q.copies for g in p.pieces for q in g) < MANY_THREATS)
           and not (p.path.kind in {"combo", "altWin"} and used & {q.name for g in p.pieces for q in g})]
    return DeckRead(deck.cards, [*found, *own], deck.copies, deck.by_name, deck.ms)


def read_deck(cards: Sequence[Mapping[str, Any]], plans: Iterable[Mapping[str, Any]] = ()) -> DeckRead:
    """The deck's plans and resources (the main deck of `cards`). Up to seconds for a deck with loops.
    `plans`: plans found elsewhere, see `outside_plan`."""
    began = time.perf_counter()
    main = [c for c in main_deck(cards) if not c.get("isToken")]
    copies = Counter(str(c.get("name")) for c in main)
    by_name = {str(c.get("name")): c for c in main}
    deck = with_plans(DeckRead(main, _Builder(main, copies, by_name).build(), copies, by_name), plans)
    deck.ms = round(1000 * (time.perf_counter() - began), 1)
    return deck
