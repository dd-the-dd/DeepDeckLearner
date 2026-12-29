"""The candidate half of the combo search: a linear Petri net of a whole deck, and the repetitive vectors in it.

Each activated ability, cast, trigger and resolution of the deck's cards is a transition with constant
arcs over the places a loop can move: a card's untapped token, its zones, its counters, mana by colour,
pending triggers (`P`), tokens in play. A set of firings `x >= 0` with `C x >= 0` and a strict gain (a
repetitive vector, the generalised T-invariant) can be repeated as far as the counting goes, and the
cards of its support are a combo candidate. `combo_machine` then has to fire it: nothing here is a proof.

The net is optimistic everywhere it is not exact (conditions, timing, summoning sickness, sizes, unknown
effects are left out), so what it rejects is no loop on the rules read here. Two readers:

- `Net.survives(cards)`: the sign test of the same condition, no solver. A transition that takes from a
  place nothing left refills cannot be in a repetitive vector: remove it, and again, until nothing moves
  (what is left is a net without an unmarked siphon). Fast enough for every set of two or three cards.
- `Net.vector(cards)`: the linear program itself (`scipy`), which also balances the amounts.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .combo_machine import (
    BASIC_LAND,
    BATTLEFIELD,
    EXILE,
    GONE,
    GRAVEYARD,
    HAND,
    IGNORED,
    LANDS,
    ME,
    NEVER,
    OPPONENT,
    TOP,
    Info,
    Machine,
    Obj,
    Unknown,
    World,
    _kind,
    _zone,
    parse_mana,
    walk,
)

Place = tuple[Any, ...]
Arcs = dict[Place, float]
MAX_ALTERNATIVES = 2500
"""Ways to resolve one program at most (its choices of one card each), or two per card of a large pool."""
MADE = 1000.0
"""How often a token acts for each time it is made, as good as without end."""
COPY = "'"
"""`Pestermite'`: a token copy of Pestermite."""


@dataclass
class Move:
    """A transition: its arcs (net effect per place), and the cards it needs in play or moves."""

    label: str
    arcs: Arcs
    cards: frozenset[str]


@dataclass
class Draft:
    """A resolution being read: arcs so far, cards needed, what its choices and bindings name."""

    arcs: Arcs
    cards: frozenset[str]
    binds: dict[str, tuple[str, ...]]

    def add(self, *arcs: tuple[Place, float], cards: Iterable[str] = ()) -> Draft:
        total = dict(self.arcs)
        for place, amount in arcs:
            total[place] = total.get(place, 0.0) + amount
        return Draft(total, self.cards.union(cards) if cards else self.cards, self.binds)

    def bind(self, name: Any, value: tuple[str, ...]) -> Draft:
        return Draft(self.arcs, self.cards, {**self.binds, str(name): value})


def gains(place: Place) -> bool:
    """A place whose growth is worth something: a counted gain, mana, a token, a counter, life."""
    return place[0] in {"gain", "mana", "life", "counter"} or (place[0] == "in" and place[2])


class Net:
    """The linear net of `cards` (names of the machine's definitions). Two cards of `pool` never meet in a
    move: a set holds at most one of them, so its moves grow with the pool, not with its square."""

    def __init__(self, machine: Machine, cards: Sequence[str], pool: Iterable[str] = (),
                 twice: Iterable[str] | None = None) -> None:
        """`twice`: the cards the deck plays several copies of (None: any may be)."""
        self.machine = machine
        self.twice = frozenset(cards if twice is None else twice)
        self.copiers = [c for c in cards if any(_kind(n) == "copyStackItem" for n in walk(machine.definitions[c].get("rules")))]
        self._parts: dict[Any, Any] = {}
        """The parts of an effect on "each" object (`_split`)."""
        self.pool = frozenset(pool)
        self.most = max(MAX_ALTERNATIVES, 4 * len(cards))
        self._fits: dict[Any, bool] = {}
        self._kept: list[Any] = []
        """What `_fits` knows by its `id`: kept, or another object could take the same one."""
        self._waiting: dict[Any, bool] = {}
        self.cards = tuple(cards)
        self.holds = frozenset(cards)
        self.moves: list[Move] = []
        self.by_cards: dict[frozenset[str], list[int]] = defaultdict(list)
        self.subjects: list[str] = []
        self.common: list[str] = []
        """The subjects that are not a pool card's."""
        self._mine: dict[frozenset[str], str | None] = {}
        known = self._tokens()
        for _ in range(3):
            # A token met late is a target for what was read before it: read again with the tokens known.
            self._build(known)
            late = [s for s in self.subjects if s not in self.early]
            if not late:
                break
            known += late
        places: dict[Place, int] = {}
        self.makes = [tuple(places.setdefault(p, len(places)) for p, a in m.arcs.items() if a > 0) for m in self.moves]
        self.takes = [tuple(places.setdefault(p, len(places)) for p, a in m.arcs.items() if a < 0) for m in self.moves]
        self.useful = [any(a > 0 and gains(p) for p, a in m.arcs.items()) for m in self.moves]
        # What is dead with every card is dead with fewer.
        self.live = self._fixed(list(range(len(self.moves))))
        for i in self.live:
            self.by_cards[self.moves[i].cards].append(i)

    def _tokens(self) -> list[str]:
        """The tokens the cards say they make."""
        found: list[str] = []
        for card in self.cards:
            for node in walk(self.machine.definitions[card].get("rules")):
                if _kind(node) == "createTokens" and _kind(node.get("token")) != "copyOf":
                    try:
                        found.append(self.machine.token_card(node.get("token") or {}))
                    except Unknown:
                        continue
        return list(dict.fromkeys(found))

    def _build(self, subjects: Sequence[str]) -> None:
        machine, cards = self.machine, self.cards
        self.subjects, self.common = [], []
        self.moves = []
        self.pending: list[tuple[Any, ...]] = []
        self.known: set[Any] = set()
        self.watchers: dict[tuple[str, str | None], list[tuple[str, int]]] = defaultdict(list)
        """(event kind, the pool card it is on or None) -> (subject, trigger program)."""
        self.pool_watchers: dict[str, list[tuple[str, int]]] = defaultdict(list)
        """Event kind -> the triggers of pool cards."""
        self.shields: list[tuple[str, Mapping[str, Any]]] = []
        """Cards that stop or lower the -1/-1 counters put on my creatures (Vizier of Remedies)."""
        self.returners: dict[str, list[tuple[str, Any, str]]] = {"persist": [], "undying": []}
        self.givers: list[str] = []
        """The subjects read so far that give an ability to others."""
        self.reducers: list[tuple[str, Mapping[str, Any]]] = []
        self.permissions: list[tuple[str, Mapping[str, Any]]] = []
        self.recolours = any(_kind(n) == "setColors" for c in cards for n in walk(machine.definitions[c].get("rules")))
        for card in cards:
            self._statics(card)
        for card in cards:
            self._subject(card)
        if any((e := machine.info(c).enchant) and machine._names_lands(e) for c in cards):
            self._subject(BASIC_LAND)
        for subject in subjects:
            self._subject(subject)
        self.early = set(self.subjects)
        for what in ("lifeGained", "lifeLost", "cardDrawn"):
            for watcher, program in dict.fromkeys(w for k, found in self.watchers.items() if k[0] == what for w in found):
                self._later("P", watcher, program, "")
        done = 0
        while self.pending or done < len(self.subjects):
            # Every subject watches before any event is read: a token made late watches from the next pass on.
            while done < len(self.subjects):
                self._read(self.subjects[done])
                done += 1
            if self.pending:
                self._expand(*self.pending.pop())
        for symbol in "WUBRGC":
            self._move("", Draft({("mana", symbol): -1, ("mana", "1"): 1}, frozenset(), {}))
            self._move("", Draft({("mana", "*"): -1, ("mana", symbol): 1}, frozenset(), {}))
        self._move("", Draft({("mana", "*"): -1, ("mana", "1"): 1}, frozenset(), {}))
        self._move("", Draft({("draw",): -1, ("gain", "draws"): 1}, frozenset(), {}))
        for target in sorted({p[1] for move in self.moves for p in move.arcs if p[0] == "zone" and p[2] == TOP}):
            self._move("draw", Draft({("draw",): -1, ("zone", target, TOP): -1, ("zone", target, HAND): 1},
                                     frozenset({target}), {}))

        for move in list(self.moves):
            # A token that acts was made: in the loop or, once and for all, before it, by the same cards.
            for place in [p for p, a in move.arcs.items() if p[0] == "in" and p[2] and a > 0]:
                self._move("", Draft({("made", place[1]): MADE}, move.cards, {}))

    # -- cards ---------------------------------------------------------------------------------------------------

    def info(self, subject: str) -> Info:
        return self.machine.info(subject.removesuffix(COPY))

    def token(self, subject: str) -> bool:
        return subject.endswith(COPY) or subject not in self.machine.definitions

    def owner(self, subject: str) -> tuple[str, ...]:
        """The card a set must hold for this subject to exist: a copy needs what it copies, a plain token no card."""
        card = subject.removesuffix(COPY)
        return (card,) if card in self.holds else ()

    def _pool_card(self, cards: frozenset[str]) -> str | None:
        """The pool card among these, if any."""
        if not self.pool:
            return None
        if cards not in self._mine:
            self._mine[cards] = next((c for c in cards if c in self.pool), None)
        return self._mine[cards]

    def _meet(self, subject: str, draft: Draft) -> bool:
        """It can be in a set with the cards of the draft."""
        card = subject.removesuffix(COPY)
        return card not in self.pool or self._pool_card(draft.cards) in {None, card}

    def fits(self, subject: str, where: Any, zone: str = BATTLEFIELD) -> bool:
        """The filter may accept it (tapped or not, unknown filters accept)."""
        if not where:
            return True
        key = (subject, id(where), zone == BATTLEFIELD)
        found = self._fits.get(key)
        if found is None:
            found = self._fits[key] = self._may_fit(subject, where, zone)
            self._kept.append(where)
        return found

    def _may_fit(self, subject: str, where: Any, zone: str) -> bool:
        if self.recolours and any(_kind(n) == "colorContains" for n in walk(where)):
            return True
        for tapped in (False, True):
            target = Obj(0, subject.removesuffix(COPY), zone, tapped, token=self.token(subject))
            try:
                if self.machine.fits(World((target,)), target, where, {"self": -1, "live": True, "event": ()}):
                    return True
            except Unknown:
                return True
        return False

    def _statics(self, card: str) -> None:
        for modifier, _condition, _where in self.info(card).statics:
            kind = modifier.get("kind")
            if kind == "preventCounters" and modifier.get("counter") in {None, "-1/-1"}:
                self.shields.append((card, modifier.get("objects") or {}))
            elif kind == "replaceEventQuantity" and _kind(modifier.get("event")) == "counterPlacement" \
                    and _kind(modifier.get("quantity")) == "subtract":
                self.shields.append((card, modifier["event"]))
            elif kind == "grantKeyword" and modifier.get("keyword") in self.returners:
                self.returners[modifier["keyword"]].append((card, modifier.get("objects") or {}, card))
            elif kind == "reduceCastingCost":
                self.reducers.append((card, modifier))
            elif kind in {"castingPermission", "playCardsFromTopLibrary"}:
                self.permissions.append((card, modifier))

    def _subject(self, subject: str) -> None:
        if subject in self.known:
            return
        self.known.add(subject)
        self.subjects.append(subject)
        if subject.removesuffix(COPY) not in self.pool:
            self.common.append(subject)
        for program in self.info(subject).triggers:
            for node in walk(self.machine.programs[program].event):
                mine = subject.removesuffix(COPY)
                self.watchers[_kind(node), mine if mine in self.pool else None].append((subject, program))
                if mine in self.pool:
                    self.pool_watchers[_kind(node)].append((subject, program))

    # -- transitions ------------------------------------------------------------------------------------------------

    def _move(self, label: str, draft: Draft) -> None:
        arcs = {p: a for p, a in draft.arcs.items() if a}
        key = (draft.cards, frozenset(arcs.items()))
        if arcs and key not in self.known:
            self.known.add(key)
            self.moves.append(Move(label, arcs, draft.cards))

    def _read(self, subject: str) -> None:
        """The abilities and casts of a subject; its triggers are read when an event puts one in `P`."""
        info = self.info(subject)
        empty = Draft({}, frozenset(self.owner(subject)), {})
        for program in info.abilities:
            self._activated(subject, subject, program, empty)
        for objects, program in info.grants:
            for host in self._near(empty.cards)[:]:
                if _kind(objects) == "attachedPermanent" and self._may_carry(info, host) \
                        or _kind(objects) in {"permanents", "eachPermanent"} and self.fits(host, objects.get("where")):
                    self._activated(host, subject, program, empty.add(cards=self.owner(host)))
        for other in list(self.givers):
            other_info = self.info(other)
            if other != subject and self._meet(other, empty):
                for objects, program in other_info.grants:
                    if _kind(objects) == "attachedPermanent" and self._may_carry(other_info, subject):
                        self._activated(subject, other, program, empty.add(cards=self.owner(other)))
        if info.grants:
            self.givers.append(subject)
        if not self.token(subject) and "Land" not in info.type_line:
            self._casts(subject, info, empty)

    def _may_carry(self, info: Info, host: str) -> bool:
        where = info.enchant.get("where") if info.enchant else {"kind": "cardTypeContains", "value": "Creature"}
        return self.fits(host, where)

    def _activated(self, subject: str, giver: str, program: int, draft: Draft) -> None:
        text = self.machine.programs[program]
        drafts = self._choices(text.decisions, draft, subject, program)
        if text.once:
            drafts = [d.add((("once", subject, text.once), -1)) for d in drafts]
        drafts = [d.add(*((("made", s), -1.0) for s in dict.fromkeys((subject, giver)) if self.token(s) and s != BASIC_LAND)) for d in drafts]
        for cost in text.costs:
            drafts = [paid for d in drafts for paid in self._cost(cost, d, subject, giver)]
        for effect in text.effects:
            drafts = [after for d in drafts for after in self._effect(effect, d, subject, giver)][:self.most]
        for done in drafts:
            self._move(f"{subject}: ability", done)

    def _casts(self, subject: str, info: Info, draft: Draft) -> None:
        ways: list[tuple[str, bool, tuple[str, ...], bool]] = [(HAND, False, (), False)] if info.cost is not None else []
        for giver, modifier in self.permissions:
            own = _kind(modifier.get("object")) == "self"
            if (own and giver != subject) or not self.fits(subject, modifier.get("where"), HAND):
                continue
            zone = TOP if modifier["kind"] == "playCardsFromTopLibrary" else _zone(modifier.get("sourceZone"))
            ways.append((zone, bool(modifier.get("withoutPayingManaCost")), (giver,), bool(modifier.get("onceEachTurn"))))
        reducers = [r for r, m in self.reducers if self.fits(subject, m.get("where"), HAND)]
        for zone, free, needed, once in ways:
            for cheaper in ((), *((r,) for r in reducers)) if not free else ((),):
                generic, pips = info.cost or (0, ())
                paid = draft.add((("zone", subject, zone), -1), (("gain", "casts"), 1), cards=(*needed, *cheaper))
                if once:
                    paid = paid.add((("once", needed[0], "permission"), -1))
                if not free:
                    paid = self._mana(paid, max(0, generic - len(cheaper)), pips)
                paid = self._event(paid, "cast", subject)
                if any(self.machine.programs[p].extra for p in info.spells):
                    paid = paid.add((("extra", subject), -1))
                    self._extra(subject, info, draft)
                if info.spell:
                    paid = paid.add((("zone", subject, GRAVEYARD), 1), (("resolve", subject), 1))
                    self._later("resolve", subject)
                    self._move(f"cast {subject}", paid)
                else:
                    self._move(f"cast {subject}", self._enters(paid, subject))

    def _extra(self, subject: str, info: Info, draft: Draft) -> None:
        """Paying the additional costs of a spell is a move of its own: a copy of the spell does not pay them."""
        for program in info.spells:
            text = self.machine.programs[program]
            due = [c for c in text.extra if _kind(c) != "conditional"]
            drafts = [draft]
            if due:
                drafts = self._choices([d for d in text.decisions if _kind(d) == "chooseObjects"], draft, subject, -1)
            for cost in due:
                drafts = [paid for d in drafts for paid in self._cost(cost, d, subject, subject)]
            for paid in drafts:
                self._move(f"{subject}: additional cost", paid.add((("extra", subject), 1)))

    def _later(self, *what: Any) -> None:
        if what not in self.known:
            self.known.add(what)
            self.pending.append(what)

    def _expand(self, kind: str, *what: Any) -> None:
        """The resolution of a pending trigger or spell: it takes its token from its place."""
        subject = what[0]
        drafts = [Draft({(kind, *what): -1.0}, frozenset(self.owner(subject)), {})]
        if kind == "resolve":
            programs = self.info(subject).spells
        elif kind == "part":
            effect, target = self._parts[what[1]]
            for done in self._effect(effect, drafts[0].bind("each", (target,)).add(cards=self.owner(target)), subject, subject):
                self._move(f"{subject}: each", done)
            return
        elif kind == "again":
            programs = [what[1]]
        elif kind == "P":
            programs = [what[1]]
            about = what[2]
            drafts = [d.bind("event", (about,)).add(cards=self.owner(about) if about else ()) for d in drafts]
            if self.token(subject):
                drafts = [d.add((("made", subject), -1.0)) for d in drafts]
        elif kind in self.returners:
            self._come_back(kind, subject, drafts[0])
            return
        elif kind == "sweep":
            away = self._leaves(drafts[0], what[1], GONE).add((("linked", subject, what[1]), 1))
            self._move(f"{subject}: exile", away)
            return
        else:
            back = drafts[0].add((("linked", subject, what[1]), -1), cards=self.owner(what[1]))
            self._move(f"{subject}: return", self._enters(back, what[1]))
            return
        for program in programs:
            text = self.machine.programs[program]
            outcomes = [o for d in drafts for o in self._choices(text.decisions, d, subject, program if kind != "again" else -1)]
            for effect in text.effects:
                outcomes = [a for d in outcomes for a in self._effect(effect, d, subject, subject)][:self.most]
            for done in outcomes:
                self._move(f"{subject}: {'trigger' if kind == 'P' else 'spell'}", done)

    def _come_back(self, kind: str, subject: str, draft: Draft) -> None:
        """Persist and undying: back from the graveyard, once, unless the counter is prevented or removed."""
        back = self._enters(draft.add((("zone", subject, GRAVEYARD), -1)), subject, clean=False)
        self._move(f"{subject}: {kind}", back.add((("clean", subject, kind), -1)))
        if kind == "persist":
            for shield, selector in self.shields:
                if self.fits(subject, selector.get("where")):
                    self._move(f"{subject}: {kind}", back.add(cards=(shield,)))

    # -- events ----------------------------------------------------------------------------------------------------------

    def _event(self, draft: Draft, what: str, subject: str, *more: Any) -> Draft:
        """Put a token in the place of every trigger that may wait for this event."""
        kinds = {"entered": ("enterBattlefield", "permanentEntered", "tokenCreated"), "counters": ("countersPlaced",),
                 "left": ("permanentDied", "permanentLeftBattlefield", "eventPattern"), "hurt": ("permanentDealtDamage",),
                 "untapped": ("permanentUntapped",), "tapped": ("permanentTapped",), "targeted": ("becameTarget",),
                 "manaMade": ("controlledPermanentManaAbilityActivated",), "gained": ("lifeGained",),
                 "lost": ("lifeLost",), "drew": ("cardDrawn",), "discarded": ("playerDiscardedCard", "cardsDiscarded"),
                 "cast": ("spellCast",), "copied": ("spellCopied",), "struck": ("damageDealtBySource",)}[what]
        mine = self._pool_card(draft.cards)
        found = [w for k in kinds for w in self.watchers.get((k, None), ())]
        found += [w for k in kinds for w in (self.watchers.get((k, mine), ()) if mine else self.pool_watchers.get(k, ()))]
        for watcher, program in dict.fromkeys(found) if found else ():
            key = (watcher, program, what, subject, more)
            waits = self._waiting.get(key)
            if waits is None:
                waits = self._waiting[key] = self._waits(watcher, program, what, subject, more)
            if waits:
                about = subject if what in {"entered", "left", "counters", "untapped", "tapped", "hurt"} else ""
                draft = draft.add((("P", watcher, program, about), 1))
                self._later("P", watcher, program, about)
        return draft

    def _waits(self, watcher: str, program: int, what: str, subject: str, more: tuple[Any, ...]) -> bool:
        text = self.machine.programs[program]
        same = watcher == subject
        me = Obj(0, watcher.removesuffix(COPY), text.zone, token=self.token(watcher))
        objects: tuple[Obj, ...] = (me,)
        other: Obj | None
        if what == "struck":  # The source is the watcher, or carries it (Curiosity).
            sources = {_kind(n.get("source")) for n in walk(text.event) if _kind(n) == "damageDealtBySource"}
            carried = "attachedPermanent" in sources and self._may_carry(self.info(watcher), subject)
            return carried or (same and "self" in sources) or bool(sources & {"permanents", "eachPermanent"})
        if subject in {"", ME, OPPONENT}:
            other = None
        elif same and not self.token(subject):
            other = me
        else:
            other = Obj(1, subject.removesuffix(COPY), BATTLEFIELD, token=self.token(subject))
            objects = (me, other)
        event: tuple[Any, ...] = (what, *more)
        if other is not None:
            event = {"left": ("left", other, *more, (), ()), "cast": ("cast", other.card), "copied": ("copied", other.card)}.get(
                what, (what, other.id, *more))
        if same and self.token(subject) and what in {"entered", "left", "counters", "hurt"} \
                and self._waits_itself(me, text.event, what, more):
            return True
        try:
            return self.machine._matches(World(objects), text.event, event, me) is not None
        except (Unknown, IndexError):
            return True

    def _waits_itself(self, me: Obj, pattern: Any, what: str, more: tuple[Any, ...]) -> bool:
        event = ("left", me, *more, (), ()) if what == "left" else (what, me.id, *more)
        try:
            return self.machine._matches(World((me,)), pattern, event, me) is not None
        except (Unknown, IndexError):
            return True

    # -- zone changes ------------------------------------------------------------------------------------------------------

    def _enters(self, draft: Draft, subject: str, clean: bool = True) -> Draft:
        self._subject(subject)
        info = self.info(subject)
        arcs: list[tuple[Place, float]] = [(("in", subject, self.token(subject)), 1), (("untapped", subject), 1)]
        if clean:
            arcs += [(("clean", subject, k), 1) for k in self.returners]
        arcs += [(("counter", subject, k), n) for k, n in self.machine._starting_counters(info)]
        arcs += [(("once", subject, once), 1) for once in
                 {self.machine.programs[a].once for a in info.abilities if self.machine.programs[a].once}]
        # The permission of a copy is its own, as good as the card's (`_casts`).
        arcs.append((("once", subject.removesuffix(COPY), "permission"), 1))
        return self._event(draft.add(*arcs), "entered", subject)

    def _leaves(self, draft: Draft, subject: str, zone: str) -> Draft:
        draft = draft.add((("in", subject, self.token(subject)), -1), cards=self.owner(subject))
        if not self.token(subject):
            draft = draft.add((("zone", subject, zone), 1))
            if zone == GRAVEYARD:
                for keyword, givers in self.returners.items():
                    if keyword in self.info(subject).keywords:
                        draft = draft.add(((keyword, subject), 1))
                        self._later(keyword, subject)
                    for giver, objects, _ in givers:
                        if self.fits(subject, objects.get("where")) and giver != subject:
                            draft = draft.add(((keyword, subject), 1), cards=(giver,))
                            self._later(keyword, subject)
        return self._event(draft, "left", subject, zone == GRAVEYARD)

    # -- choices, costs, effects ---------------------------------------------------------------------------------------------

    def _near(self, cards: frozenset[str]) -> list[str]:
        """The subjects that can be in a set with these cards: all of them, or the deck's and one pool card's."""
        mine = self._pool_card(cards)
        if mine is None:
            return self.subjects
        return [s for s in self.common if s not in {mine, mine + COPY}] + [s for s in (mine, mine + COPY) if s in self.known]

    def _pool(self, source: Any, cards: frozenset[str]) -> list[tuple[str, str]]:
        """(subject, zone) a set of candidates may hold; a player is its own subject."""
        kind = _kind(source)
        if kind == "union":
            return [p for s in source.get("operands") or source.get("options") or [] for p in self._pool(s, cards)]
        if kind == "anyTarget":
            return [(OPPONENT, ""), *((s, BATTLEFIELD) for s in self._near(cards) if "Creature" in self.info(s).type_line)]
        if kind in {"players", "opponentsOf"}:
            return [(OPPONENT, "")] + ([(ME, "")] if kind == "players" else [])
        player = source.get("controller") or source.get("player") or (source.get("zone") or {}).get("player") \
            if isinstance(source, Mapping) else None
        if _kind(player) == "opponentsOf":
            return []
        if kind in {"permanents", "eachPermanent"}:
            return [(s, BATTLEFIELD) for s in self._near(cards) if not self.info(s).spell and self.fits(s, source.get("where"))]
        if kind in {"cards", "cardsInZone"}:
            zone = _zone(source.get("zone"))
            return [(s, zone) for s in self._near(cards) if not self.token(s) and self.fits(s, source.get("where"), zone)]
        if kind == "spells":
            return [(s, "stack") for s in self._near(cards) if self.info(s).spell and self.fits(s, source.get("where"), HAND)]
        return []

    def _choices(self, decisions: Sequence[Mapping[str, Any]], draft: Draft, subject: str, program: int) -> list[Draft]:
        """One subject per choice. A choice of several targets is one, and the right to resolve again on
        another (`again`): the moves stay as many as the cards, not as their pairs."""
        drafts = [draft]
        for decision in decisions:
            if _kind(decision) not in {"chooseTargets", "chooseObjects"}:
                continue
            source = decision.get("candidates") or {}
            pool = [s for s, _ in self._pool(source, draft.cards)
                    if not (source.get("excludeSource") and s == subject and "Legendary" in self.info(s).type_line)]
            count = decision.get("quantity") or decision.get("maximum", 1)
            try:
                most = int(self.machine.number(World(()), count.get("value") if _kind(count) == "exactly" else count, {}))
            except (Unknown, AttributeError):
                most = 1
            picks: Iterable[tuple[str, ...]] = [(s,) for s in pool]
            if most > 1 and _kind(decision) == "chooseTargets":
                if program >= 0:
                    drafts = [d.add((("again", subject, program), min(most, 3) - 1)) for d in drafts]
                    self._later("again", subject, program)
            elif most > 1:
                picks = [(s,) * most for s in pool] + [(subject, *(s,) * (most - 1)) for s in pool if subject in pool and s != subject]
            minimum = decision.get("minimum", 1)
            out = []
            for current in drafts:
                for pick in picks:
                    if self.pool and not all(self._meet(s, current) for s in pick):
                        continue
                    chosen = current.bind(decision.get("id"), pick).add(
                        cards=[o for s in pick if s not in {ME, OPPONENT} for o in self.owner(s)])
                    if _kind(decision) == "chooseTargets":
                        for target in dict.fromkeys(pick):
                            if target not in {ME, OPPONENT}:
                                chosen = self._event(chosen, "targeted", target)
                    out.append(chosen)
                if minimum == 0 or not pool or decision.get("condition") is not None:
                    out.append(current)
            drafts = out[:self.most]
        return drafts

    def _refs(self, ref: Any, draft: Draft, subject: str, giver: str) -> list[str]:
        """The subjects an expression names, all of them for "each"; `giver` is the card an ability is written on."""
        kind = _kind(ref)
        if kind == "self":
            return [subject]
        if kind in {"attachedPermanent", "attachedObject"}:
            return list(draft.binds.get("host", ()))
        if kind in {"triggeringCard", "triggeringPermanent", "observedEventObject"}:
            return [s for s in draft.binds.get("event", ()) if s]
        for name in ("id", "decisionId", "binding"):
            if isinstance(ref, Mapping) and ref.get(name) is not None:
                key = str(ref[name])
                found = draft.binds.get(key)
                if found is None and ":" in key:
                    found = draft.binds.get(key.rpartition(":")[0], ())[:1]
                return list(found or ())
        return [s for s, _ in self._pool(ref, draft.cards)]

    def _on_host(self, effect: Any) -> bool:
        """The effect speaks of what the card is attached to."""
        found = self._fits.get(id(effect))
        if found is None:
            self._kept.append(effect)
            found = self._fits[id(effect)] = any(_kind(n) in {"attachedPermanent", "attachedObject"} for n in walk(effect))
        return found

    def _hosts(self, draft: Draft, subject: str) -> list[Draft]:
        """An Aura or Equipment acts on what it is attached to: one draft per host."""
        if "host" in draft.binds:
            return [draft]
        hosts = [s for s in self._near(draft.cards) if s != subject and self._may_carry(self.info(subject), s)]
        return [draft.bind("host", (h,)).add(cards=self.owner(h)) for h in hosts] or [draft]

    @staticmethod
    def _mana(draft: Draft, generic: int, pips: Iterable[tuple[str, ...]]) -> Draft:
        # A hybrid pip is paid with any mana here.
        return draft.add((("mana", "1"), -generic), *((("mana", p[0] if len(p) == 1 else "1"), -1) for p in pips))

    def _cost(self, cost: Mapping[str, Any], draft: Draft, subject: str, giver: str) -> list[Draft]:
        kind = _kind(cost)
        if kind == "payMana":
            generic, pips = parse_mana(cost.get("manaCost"))
            return [self._mana(draft, generic, pips)]
        if kind == "tap":
            for target in self._refs(cost.get("object"), draft, subject, giver)[:1]:
                draft = self._event(draft.add((("untapped", target), -1), (("tapped", target), 1)), "tapped", target)
            return [draft]
        if kind == "untap":
            return [self._event(draft.add((("untapped", subject), 1), (("tapped", subject), -1)), "untapped", subject)]
        if kind == "sacrificePermanent":
            for target in self._refs(cost.get("permanent"), draft, subject, giver)[:1]:
                draft = self._leaves(draft, target, GRAVEYARD)
            return [draft]
        if kind == "payLife":
            return [draft.add((("life",), -1))]
        if kind == "payLoyalty":
            amount = self._amount(cost.get("amount"))
            return [draft.add((("counter", subject, "loyalty"), amount))]
        if kind == "removeCounters":
            name = str(cost.get("counter"))
            paid = draft.add((("counter", subject, name), -self._amount(cost.get("count"))))
            return [paid.add((("clean", subject, "undying"), 1)) if name == "+1/+1" else paid]
        if kind == "putCountersOnSource":
            shields = [s for s, selector in self.shields if self.fits(subject, selector.get("where"))]
            return [draft.add((("clean", subject, "persist"), -1)), *(draft.add(cards=(s,)) for s in shields)]
        if kind == "discardCard":
            for target in self._refs(cost.get("card"), draft, subject, giver)[:1]:
                draft = self._event(draft.add((("zone", target, HAND), -1), (("zone", target, GRAVEYARD), 1)), "discarded", "")
            return [draft]
        if kind == "returnPermanentToOwnersHand":
            for target in self._refs(cost.get("permanent"), draft, subject, giver)[:1]:
                draft = self._leaves(draft, target, HAND)
            return [draft]
        if kind == "discardHand":
            return [draft]
        if kind == "exileSource":
            zone = str(cost.get("zone") or BATTLEFIELD)
            return [self._leaves(draft, subject, EXILE) if zone == BATTLEFIELD
                    else draft.add((("zone", subject, zone), -1), (("zone", subject, EXILE), 1))]
        return []

    def _split(self, effect: Mapping[str, Any], field: str, draft: Draft, subject: str, giver: str) -> list[Draft] | None:
        """An effect on each of several objects is, for each, the right to do it: a set of cards is not asked for
        the ones it does not hold."""
        ref = effect.get(field) or {}
        if _kind(ref) not in {"eachPermanent", "permanents", "cards", "cardsInZone"}:
            return None
        named = [t for t in self._refs(ref, draft, subject, giver) if t not in {ME, OPPONENT}]
        if len(named) < 2:
            return None
        zone = _zone(ref.get("zone")) if _kind(ref) in {"cards", "cardsInZone"} else BATTLEFIELD
        for target in named:
            key = (id(effect), subject, target)
            if key not in self._parts:
                self._kept.append(effect)
                name = f"{len(self._parts)}"
                self._parts[key] = name
                self._parts[name] = ({**effect, field: {"kind": "boundObjects", "binding": "each"}, "from": zone}, target)
            self._later("part", subject, self._parts[key])
            draft = draft.add((("part", subject, self._parts[key]), 1))
        return [draft.bind(effect.get("bind") or "moved", tuple(named))]

    def _amount(self, value: Any) -> int:
        """A constant, or one for an amount only the position knows."""
        try:
            return int(self.machine.number(World(()), value, {}))
        except Unknown:
            return 1

    def _effect(self, effect: Mapping[str, Any], draft: Draft, subject: str, giver: str) -> list[Draft]:
        kind = _kind(effect)
        if "host" not in draft.binds and self._on_host(effect):
            return [o for d in self._hosts(draft, subject) for o in self._effect(effect, d, subject, giver)]
        nested: list[Any] = []
        if not hasattr(self.machine, f"_do_{kind}") and kind not in IGNORED:
            return []  # The machine cannot play it: no proof can go through it.
        if kind in {"optionalEffects", "simultaneous", "forEachObject", "optionalPayCostPerformEffects"}:
            nested = [effect.get("effects")]
        elif kind in {"conditional", "conditionalEffect"}:
            nested = [effect.get("then"), effect.get("else")]
            if _kind(effect.get("condition")) in NEVER or _kind(effect.get("condition")) == "wasCastFromZone" \
                    and not self._cast_from(str(effect["condition"].get("zone"))):
                nested = nested[1:]
                if not nested[0]:
                    return [draft]
        elif kind == "forEachPlayer":
            nested = [effect.get("effects")]
        elif kind == "chooseOneEffect":
            nested = [o.get("effects") for o in effect.get("options") or []]
        if nested:
            out = [] if kind in {"simultaneous", "forEachObject", "forEachPlayer"} else [draft]
            if kind == "optionalPayCostPerformEffects":
                paid = self._cost(effect.get("cost") or {}, draft, subject, giver)
            else:
                named = self._refs(effect.get("objects"), draft, subject, giver) if kind == "forEachObject" else []
                if kind == "forEachPlayer":
                    named = [p for p in self._players(effect.get("players"), draft) if p == ME] or [OPPONENT]
                paid = [draft.bind(effect.get("bind"), tuple(named))]
            for effects in nested:
                drafts = paid
                for inner in effects or []:
                    drafts = [a for d in drafts for a in self._effect(inner, d, subject, giver)][:self.most]
                out += drafts if effects else []
            return out or [draft]
        method = getattr(self, f"_do_{kind}", None)
        found: list[Draft] = method(effect, draft, subject, giver) if method is not None else [draft]
        return found

    def _cast_from(self, zone: str) -> bool:
        return any((TOP if m["kind"] == "playCardsFromTopLibrary" else _zone(m.get("sourceZone"))) == zone
                   for _giver, m in self.permissions)

    def _one_by_one(self, effect: Mapping[str, Any], draft: Draft, subject: str, giver: str) -> list[str]:
        return self._refs(effect.get("permanent") or effect.get("objects") or effect.get("object"), draft, subject, giver)

    def _do_untapPermanent(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for target in self._one_by_one(effect, draft, subject, giver):
            if target == str(LANDS):
                draft = draft.add((("mana", "*"), int(draft.binds["lands"][0])))
            elif target not in {ME, OPPONENT}:
                draft = self._event(draft.add((("untapped", target), 1)), "untapped", target)
        return [draft]

    _do_untapPermanents = _do_untapPermanent

    def _do_tapPermanent(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for target in self._one_by_one(effect, draft, subject, giver):
            draft = self._event(draft.add((("tapped", target), 1)), "tapped", target)
        return [draft]

    def _do_createTokens(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        token = effect.get("token") or {}
        amount = self._amount(effect.get("quantity", 1))
        if _kind(token) == "copyOf":
            named = [t.removesuffix(COPY) + COPY for t in self._refs(token.get("object"), draft, subject, giver)
                     if t not in {ME, OPPONENT, ""}]
        else:
            try:
                named = [self.machine.token_card(token)]
            except Unknown:
                return []
        for target in named:
            for _ in range(min(amount, 5)):
                draft = self._enters(draft, target)
                if effect.get("tapped") or effect.get("attacking") or effect.get("blockingAttacker"):
                    draft = draft.add((("untapped", target), -1), (("tapped", target), 1))
        return [draft.bind(effect.get("bind") or "createdTokens", tuple(named))]

    def _do_exilePermanent(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        ref = effect.get("permanent")
        if not effect.get("linkToSource") and (parts := self._split(effect, "permanent", draft, subject, giver)) is not None:
            return parts
        named = [t for t in self._refs(ref, draft, subject, giver) if t not in {ME, OPPONENT}]
        if effect.get("linkToSource"):
            # Each card exiled this way comes back in a move of its own.
            if _kind(ref) == "eachPermanent":
                for target in [t for t in named if t != subject and not self.token(t)]:
                    self._later("sweep", subject, target)
                    draft = draft.add((("sweep", subject, target), 1))
                return [draft]
            for target in named:
                draft = self._leaves(draft, target, GONE).add((("linked", subject, target), 1))
            return [draft]
        for target in named:
            draft = self._leaves(draft, target, EXILE)
        return [draft.bind(effect.get("bind") or "exiled", tuple(named))]

    def _do_moveCards(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        to, ref = effect.get("to") or {}, effect.get("cards")
        zone, kind = _zone(to), _kind(ref)
        if (parts := self._split(effect, "cards", draft, subject, giver)) is not None:
            return parts
        if kind in {"cardsExiledWithSource", "cardExiledWithSource"}:
            for target in [s for s in self._near(draft.cards) if not self.token(s)]:
                self._later("back", subject, target)
                draft = draft.add((("back", subject, target), 1))
            return [draft.add((("mana", "*"), 1))] if zone == BATTLEFIELD else [draft]
        if kind == "attachedObject":  # Animate Dead: any creature card in a graveyard.
            out = []
            for host in [s for s in self._near(draft.cards) if not self.token(s) and self._may_carry(self.info(subject), s)]:
                moved = draft.add((("zone", host, GRAVEYARD), -1), (("animated", subject, host), 1), cards=(host,))
                out.append(self._enters(moved, host))
            return out
        named = [t for t in self._refs(ref, draft, subject, giver) if t not in {ME, OPPONENT}]
        origin = _zone(effect["from"]) if effect.get("from") else self._origin(ref, draft)
        for target in named:
            if self.token(target):
                continue
            draft = draft.add((("zone", target, origin), -1), cards=(target,))
            draft = self._enters(draft, target) if zone == BATTLEFIELD else draft.add(
                (("zone", target, zone if zone != TOP or to.get("position") == "top" else GONE), 1))
        return [draft.bind(effect.get("bind") or "moved", tuple(named))]

    def _origin(self, ref: Any, draft: Draft) -> str:
        """Where the cards moved are: exile when bound by an exile, else the graveyard."""
        return EXILE if _kind(ref) in {"boundObjects", "singleBoundObject"} else GRAVEYARD

    def _do_returnToOwnersHand(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for field in ("object", "objects"):
            if (parts := self._split(effect, field, draft, subject, giver)) is not None:
                return parts
        for target in self._one_by_one(effect, draft, subject, giver):
            if target not in {ME, OPPONENT}:
                draft = self._leaves(draft, target, HAND)
        return [draft]

    def _do_putPermanentOnOwnerLibrary(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for target in self._one_by_one(effect, draft, subject, giver):
            draft = self._leaves(draft, target, TOP if effect.get("position") == "top" else GONE)
        return [draft]

    def _do_sacrificePermanent(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        ref = effect.get("permanent") or effect.get("objects")
        if _kind(ref) == "linkedObject":
            out = []
            for host in [s for s in self._near(draft.cards) if not self.token(s) and "Creature" in self.info(s).type_line]:
                out.append(self._leaves(draft.add((("animated", subject, host), -1)), host, GRAVEYARD))
            return out
        for field in ("permanent", "objects"):
            if (parts := self._split(effect, field, draft, subject, giver)) is not None:
                return parts
        for target in self._refs(ref, draft, subject, giver)[:1]:
            draft = self._leaves(draft, target, GRAVEYARD)
        return [draft]

    _do_destroyPermanent = _do_sacrificePermanent

    def _do_sacrificePermanents(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        if ME not in self._players(effect.get("player"), draft):
            return [draft]
        if effect.get("objects"):
            return self._do_sacrificePermanent({"objects": effect["objects"]}, draft, subject, giver)
        found = [s for s, _ in self._pool({"kind": "permanents", "where": effect.get("where")}, draft.cards)]
        return [draft, *(self._leaves(draft, s, GRAVEYARD) for s in found)]

    def _do_counterSpell(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        """The spell countered goes to the graveyard and does not resolve."""
        out = [draft]
        for target in self._refs(effect.get("spell"), draft, subject, giver):
            if target not in {ME, OPPONENT, ""} and target != subject:
                out.append(draft.add((("resolve", target), -1), cards=self.owner(target)) if self.info(target).spell else draft)
        return out

    def _do_ventureDungeon(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [draft.add((("gain", "ventures"), 1))]

    def _lost(self, draft: Draft, player: str) -> Draft:
        draft = draft.add((("gain", "damage"), 1) if player == OPPONENT else (("life",), -1))
        return self._event(draft, "lost", "", player, 1.0)

    def _gained(self, draft: Draft) -> Draft:
        return self._event(draft.add((("life",), 1)), "gained", "", 1.0)

    def _players(self, ref: Any, draft: Draft) -> tuple[str, ...]:
        try:
            return self.machine.side(ref, dict(draft.binds))
        except Unknown:
            return (OPPONENT,)

    def _do_dealDamage(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        ref = effect.get("recipient")
        if _kind(ref) in {"opponentsOf", "eachOpponent", "controllerOf", "eachPlayer", "ownerOf"}:
            named = list(self._players(ref, draft))
        else:
            named = self._refs(ref, draft, subject, giver)
        plain = draft
        for target in named:
            if target == OPPONENT:
                draft = self._event(self._lost(draft, OPPONENT), "struck", subject)
                plain = draft
                draft = self._gained(draft)  # It may have lifelink.
            elif target == ME:
                draft = plain = self._lost(draft, ME)
            else:
                draft = plain = self._event(draft, "hurt", target, 1.0)
                if self.machine.harms and not self.token(target):
                    draft = plain = self._leaves(draft, target, GRAVEYARD)
        return [plain, draft] if draft is not plain else [draft]

    def _do_gainLife(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [self._gained(draft)]

    def _do_loseLife(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for player in self._players(effect.get("player"), draft):
            draft = self._lost(draft, player)
        return [draft]

    def _do_addMana(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        mana = effect.get("mana")
        draft = self._event(draft, "manaMade", subject, "*")
        if isinstance(mana, str) and not effect.get("spendRestriction"):
            generic, pips = parse_mana(mana)
            return [draft.add((("mana", "C"), generic), *((("mana", p[0] if len(p) == 1 else "*"), 1) for p in pips))]
        if isinstance(mana, str):
            generic, pips = parse_mana(mana)
            return [draft.add((("mana", "1"), generic + len(pips)))]
        if _kind(mana) == "chooseCommanderColor":
            return [draft.add((("mana", "*"), self._amount(mana.get("amount", 1))))] if self.machine.commander else []
        if _kind(mana) == "fixedMana":
            return [draft.add((("mana", str(mana.get("symbol"))), max(self._amount(mana.get("amount", 1)), 5
                                                                       if isinstance(mana.get("amount"), Mapping)
                                                                       and _kind(mana["amount"]) != "integer" else 1)))]
        amount = self._amount(mana.get("amount", 1)) if isinstance(mana, Mapping) and _kind(mana) == "chooseColor" else 5
        return [draft.add((("mana", "*"), amount))]

    def _do_mill(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        for player in self._players(effect.get("player"), draft):
            draft = draft.add((("gain", "mill" if player == OPPONENT else "selfMill"), 1))
        return [draft]

    def _do_drawCards(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [self._event(draft.add((("draw",), max(1, self._amount(effect.get("count"))))), "drew", "")]

    def _do_putCounters(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        name, amount = str(effect.get("counter")), max(1, self._amount(effect.get("count")))
        died: Draft | None = None
        for target in self._one_by_one(effect, draft, subject, giver):
            if target in {ME, OPPONENT}:
                continue
            draft = draft.add((("counter", target, name), amount))
            if name == "+1/+1":
                draft = draft.add((("clean", target, "persist"), 1))
            elif name == "-1/-1":
                draft = draft.add((("clean", target, "undying"), 1))
                if "Creature" in self.info(target).type_line:  # It dies of it, or lives.
                    died = died or self._leaves(draft, target, GRAVEYARD)
            draft = self._event(draft, "counters", target, name, amount)
        return [draft, died] if died is not None else [draft]

    def _do_modifyPowerToughness(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [draft.add((("gain", "power"), 1))]

    def _do_grantExtraTurn(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [draft.add((("gain", "turns"), 1))]

    def _do_choosePermanents(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        ref = effect.get("candidates") or {}
        out = []
        if self.machine._names_lands(ref):
            out.append(draft.bind(effect.get("id"), (str(LANDS),)).bind("lands", (str(self._amount(effect.get("maximum"))),)))
        return out + [draft.bind(effect.get("id"), (s,)).add(cards=self.owner(s)) for s, _ in self._pool(ref, draft.cards)] or [draft]

    def _do_chooseCards(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        named = self._refs(effect.get("from") or effect.get("candidates"), draft, subject, giver)
        return [draft.bind(effect.get("id"), (s,)).add(cards=self.owner(s)) for s in named] + [draft]

    def _resolves(self, draft: Draft, spell: str) -> Draft:
        self._later("resolve", spell)
        return draft.add((("resolve", spell), 1), cards=(spell,))

    def _do_copyStackItem(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        out = []
        for spell in self._refs(effect.get("object"), draft, subject, giver):
            # A spell copies the same card only when another one is on the stack: a second copy, or what copied it.
            others = [c for c in self.copiers if c != spell and self._meet(c, draft)] if spell == subject else []
            for more in [()] if spell != subject or spell in self.twice else [(c,) for c in others]:
                out.append(self._event(self._resolves(draft.add(cards=more), spell), "copied", spell))
        return out or [draft]

    def _do_copyResolvingStackObject(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        return [self._event(self._resolves(draft, subject), "copied", subject), draft]

    def _do_optionalAction(self, effect: Any, draft: Draft, subject: str, giver: str) -> list[Draft]:
        spells = [s for s in self._near(draft.cards) if "Instant" in self.info(s).type_line]
        return [self._event(self._resolves(draft, s), "cast", s).add((("gain", "casts"), 1)) for s in spells] or [draft]

    # -- repetitive vectors ----------------------------------------------------------------------------------------------------

    def _within(self, cards: frozenset[str]) -> list[int]:
        """The live moves that need no other card."""
        if len(cards) > 6:
            return [i for i in self.live if self.moves[i].cards <= cards]
        return [i for size in range(len(cards) + 1) for part in itertools.combinations(sorted(cards), size)
                for i in self.by_cards.get(frozenset(part), ())]

    def _fixed(self, moves: list[int]) -> list[int]:
        """Drop the moves that take from a place no move left refills, until none does."""
        makers: dict[int, int] = defaultdict(int)
        takers: dict[int, list[int]] = defaultdict(list)
        for i in moves:
            for place in self.makes[i]:
                makers[place] += 1
            for place in self.takes[i]:
                takers[place].append(i)
        dry = [place for place in takers if not makers.get(place)]
        gone: set[int] = set()
        while dry:
            for i in takers.get(dry.pop(), ()):
                if i not in gone:
                    gone.add(i)
                    for place in self.makes[i]:
                        makers[place] -= 1
                        if not makers[place]:
                            dry.append(place)
        return [i for i in moves if i not in gone]

    def survives(self, cards: Iterable[str]) -> list[Move]:
        """The moves of `cards` that can be in a repetitive vector, by signs alone; [] when none gains."""
        left = self._fixed(self._within(frozenset(cards)))
        return [self.moves[i] for i in left] if any(self.useful[i] for i in left) else []

    def vector(self, cards: Iterable[str]) -> dict[str, float] | None:
        """A repetitive vector of `cards` with a gain (firings per move), None when the counting forbids one.
        Needs `scipy`."""
        from scipy.optimize import linprog
        from scipy.sparse import csr_matrix, vstack

        moves = self.survives(cards)
        if not moves:
            return None
        places = {p: i for i, p in enumerate(sorted({p for m in moves for p in m.arcs}, key=repr))}
        entries = [(places[p], j, a) for j, m in enumerate(moves) for p, a in m.arcs.items()]
        rows, columns, values = zip(*entries, strict=True)
        matrix = csr_matrix((values, (rows, columns)), shape=(len(places), len(moves)))
        useful = [i for p, i in places.items() if gains(p)]
        gain = csr_matrix(matrix[useful].sum(axis=0))
        # Minimise the firings: C x >= 0, total gain >= 1.
        found = linprog([1.0] * len(moves), A_ub=vstack([-matrix, -gain]),
                        b_ub=[0.0] * len(places) + [-1.0], bounds=(0, 60), method="highs")
        if not found.success:
            return None
        out: dict[str, float] = defaultdict(float)
        for move, times in zip(moves, found.x, strict=True):
            if times > 1e-7 and move.label:
                out[move.label] += float(times)
        return dict(out)

    def links(self) -> dict[str, set[str]]:
        """Card -> the cards it feeds or needs: one makes what the other's moves take."""
        moves = [self.moves[i] for i in self.live]
        makes: dict[Place, set[str]] = defaultdict(set)
        takes: dict[Place, set[str]] = defaultdict(set)
        out: dict[str, set[str]] = defaultdict(set)
        for move in moves:
            for place, amount in move.arcs.items():
                (makes if amount > 0 else takes)[place] |= move.cards
            for card in move.cards:
                out[card] |= move.cards - {card}
        for place, takers in takes.items():
            for maker in makes.get(place, ()):
                out[maker] |= takers - {maker}
                for taker in takers:
                    out[taker] |= {maker} - {taker}
        return out

    def candidates(self, size: int, must: frozenset[str] = frozenset()) -> Iterator[tuple[str, ...]]:
        """Minimal sets of at most `size` linked cards whose moves survive (`must`: one of these is in it)."""
        links = self.links()
        for count in range(1, size + 1):
            for cards in self._linked(links, count, must):
                moves = self.survives(cards)
                if moves and frozenset().union(*(m.cards for m in moves)) == cards:
                    yield tuple(sorted(cards))

    @staticmethod
    def _linked(links: Mapping[str, set[str]], count: int, must: frozenset[str]) -> Iterator[frozenset[str]]:
        seeds = [frozenset({c}) for c in sorted(links) if not must or c in must]
        for _ in range(count - 1):
            grown = {s | {n} for s in seeds for c in s for n in links[c] if n not in s and not (must and n in must)}
            seeds = sorted(grown, key=sorted)
        yield from seeds
