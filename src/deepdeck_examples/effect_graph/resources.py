"""What a side can still do with its cards and its mana, read from the net's own tokens and moves.

A position is worth more than the damage it deals: a land makes mana every turn, a card in hand is something
to spend it on, a permanent in play has been paid for. The net holds all of it (the pool, emptied by the pass
out of each step; the sources and what they make; each card's cost, the taxes in play included), so nothing
is written here about any card. `Resources.cards` plays the next turns of one side as a flow:

- **mana perishes**: a turn has what its sources make and what already floats, and what it does not spend is
  lost. Only a source that is used up (a Lotus Petal) keeps its mana for a later turn, unless a permanent
  says that unspent mana stays (Omnath): the net says so (`keep:side:symbol`), and it then adds up;
- **what perishes is worth only what it pays for in time**: a spell that only makes mana (Dark Ritual), or a
  permanent used up for its mana (Lotus Petal), is not a card played: it is worth the cards it lets its side play,
  earlier or at all, and nothing once its mana is gone. A card that may be played from exile counts until its last
  turn, not after. What cards still to be drawn or exiled may be is weighed by the library's shares. So a Ritual
  with nothing to follow loses what it would pay for later, and one whose mana is not needed is never forbidden:
  what else its cast changes (storm, the graveyard) is in the net, and the rest of the value reads it;
- **a land is played each turn**, more when a permanent allows it, from the graveyard too when one says so;
- **development pays**: a land played, or an artifact that makes mana, adds to every turn after;
- **a free spell is not free**: a way to cast a card asks for all its tokens, not its mana alone: another card
  exiled from the hand (Force of Will: that card is gone too), a land returned (Daze), something that has
  happened (Archive Trap), cards in the graveyard (delve). Without them, only the ways left are counted;
- **a card counts from the turn it is played**, a permanent in play for the whole time, one still in hand that
  nothing can pay for within the turns read for how close its mana comes.

The result is a number of cards; `Potential` turns it into a share of the win (`CARD`). Both sides are read
the same way. The cards still to come are the average of the library's own tokens where the net knows them, else
of the deck's names. Approximations: a cost is a number (no colours), an X is 0, and a card played is worth the same whichever it is: what it does beyond that is the rest of
the value's work (damage, creatures, the deck's lines).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from .petri import STEPS, Expr, Guard, PetriNet, Transition, phase_place
from .petri_zones import IN_PLAY_ZONES

TURNS = 4
"""The turns of a side read ahead, the one being played included."""
CARD = 0.08
"""The share of the win one card played is worth."""
CLOSE = 0.25
"""What a card nothing pays for in time is worth, of one played at once, when only its last mana is missing."""
SOURCE = 0.05
"""What one mana a turn is worth with nothing to spend it on yet, of a card: a land is better played than kept."""
LAND_SHARE = 0.4
SPELL_COST = 2.5
"""A deck of which no card is known."""


@dataclass(frozen=True)
class Source:
    """A way a permanent makes mana."""

    move: Transition
    made: float
    lasts: bool
    """It is there again next turn; off: used up, or it does not untap."""
    counted: tuple[tuple[float, Expr], ...] = ()
    """What it makes besides, counted on the position ("{C} for each Locus on the battlefield")."""

    def at(self, marking: Mapping[str, float]) -> float:
        return self.made + sum(sign * w.value(marking) for sign, w in self.counted) if self.counted else self.made


@dataclass
class Way:
    """A way to cast a card from the hand: its mana, and everything else its move asks for."""

    mana: float
    generic: Expr | None
    others: int
    """The other cards of the hand it takes."""
    asks: tuple[tuple[str, float], ...]
    """What must be there: places it reads, or takes from the battlefield."""
    guards: tuple[Guard, ...]
    pitched: set[str]
    """The cards it may take (none: any)."""

    @property
    def plain(self) -> bool:
        return not (self.others or self.asks or self.guards)

    def price(self, marking: Mapping[str, float]) -> float:
        return self.mana + (self.generic.value(marking) if self.generic is not None else 0.0)


@dataclass
class Held:
    """Cards of one kind a side may still play, as the turns read go by."""

    copies: float
    cost: float
    each: float = 0.0
    """The mana it makes each turn once in play."""
    once: float = 0.0
    """The mana it makes once."""
    others: float = 0.0
    """The other cards of the hand it takes."""
    until: int = TURNS
    """The last turn it may be played."""
    counts: float = 1.0
    """0: it does nothing but make mana that is used up."""


@dataclass
class Burst:
    """A spell in hand that only makes mana, there until the end of the phase it is cast in."""

    copies: float
    cost: float
    made: float


BOOKED = ("mana", "storm", "gy", "exile", "trig")
"""What casting any spell writes down, whatever the spell does (and the mana)."""


class Resources:
    """The mana, cards and development of both sides of one net."""

    def __init__(self, net: PetriNet) -> None:
        self.net = net
        self.sources: dict[str, dict[str, list[Source]]] = {q: defaultdict(list) for q in net.players}
        self.costs: dict[str, dict[str, list[Way]]] = {q: defaultdict(list) for q in net.players}
        self.bursts: dict[str, dict[str, list[Source]]] = {q: defaultdict(list) for q in net.players}
        """The spells that do nothing but make mana, and each way they make it."""
        self._ways: dict[tuple[object, ...], Way] = {}
        """Each way to cast a card, by all that tells it from the others but the cards it takes."""
        self.lands: dict[str, set[str]] = {q: set() for q in net.players}
        self.enters: dict[str, dict[str, list[tuple[str, float]]]] = {q: {} for q in net.players}
        """Per side, what each land comes into play with (a Saga's first lore counter)."""
        self.finds: dict[str, dict[str, set[str]]] = {q: defaultdict(set) for q in net.players}
        """Per side, the permanents that leave play to put a land of the library there, and the lands they can take."""
        untapped = {a for t in net.transitions.values() if t.kind == "pass" for a, b in t.transfers
                    if a.startswith("tapped:") and b.startswith("bf:")}
        for t in net.transitions.values():
            q = t.side
            if q is None or q not in self.sources:
                continue
            if t.kind == "mana":
                self._source(q, t, untapped)
            elif t.kind == "activate":
                self._finder(q, t)
            elif t.kind in ("cast", "land"):
                prefix = f"hand:{q}:"
                card = next((p[len(prefix):] for p, w in t.inputs if p.startswith(prefix) and w.constant() == 1), None)
                if card is None:
                    continue
                if t.kind == "land":
                    self.lands[q].add(card)
                    self.enters[q].setdefault(card, [(p, n) for p, w in t.outputs if (n := w.constant()) and not p.startswith(
                        (f"bf:{q}", f"tapped:{q}", "trig:"))])
                    continue
                self._way(q, card, t)
                self._burst(q, card, t)
        for bursts in self.bursts.values():
            for card in [c for c, ways in bursts.items() if not all(way.made or way.counted for way in ways)]:
                del bursts[card]
        self._used_up = {q: self._spent_for_mana(q) for q in net.players}
        """Per side, the permanents that only make mana, and leave play as they do."""
        self._keeps = {q: [p for p in net.places if p.startswith(f"keep:{q}:")] for q in net.players}
        """The places that say a side's unspent mana is not lost."""
        self._means = {q: self._mean(q) for q in net.players}
        self._memo: dict[object, float] = {}
        self._read = sorted({p for costs in self.costs.values() for ways in costs.values() for way in ways
                             for p in (*(p for g in (way.generic, *(g.rhs for g in way.guards)) if g is not None
                                         for _, p, _ in getattr(g, "terms", ())),
                                       *(p for p, _ in way.asks), *(g.place for g in way.guards))})
        """The places a cost reads: taxes, reductions, what a way to cast a card asks for."""
        found = [(q, s) for q, kinds in self.sources.items() for sources in kinds.values() for s in sources]
        cast = [s for kinds in self.bursts.values() for sources in kinds.values() for s in sources]
        self._read = sorted({*self._read, *(p for s in (*cast, *(s for _, s in found)) for _, w in s.counted
                                            for _, p, _ in getattr(w, "terms", ())),
                             *(g.place for s in cast for g in s.move.guards if g.family != "order"),
                             *(p for _, s in found for g in s.move.guards if g.family != "order"
                               for p in (g.place, *(x for _, x, _ in getattr(g.rhs, "terms", ()))))})
        self._raises = {q: {p.split(":", 2)[2] for side, s in found if side == q
                            for place in (*(p for _, w in s.counted for _, p, _ in getattr(w, "terms", ())),
                                          *(p for g in s.move.guards for p in (g.place, *(x for _, x, _ in getattr(g.rhs, "terms", ())))))
                            for p in (place,) if p.startswith((f"bf:{q}:", f"tapped:{q}:"))} for q in net.players}
        """Per side, the permanents a source counts or asks for: one more may raise what the others make."""

    def _way(self, q: str, card: str, t: Transition) -> None:
        """One more way to cast `card`; those that differ only by the card they take are one."""
        held = f"hand:{q}:"
        taken = [p[len(held):] for p, w in t.inputs if p.startswith(held) for _ in range(int(w.constant() or 0))]
        taken.remove(card)
        others = max(len(taken), int(sum(w.constant() or 0.0 for p, w in t.inputs if p == f"hand:{q}")) - 1)
        lands = [(p, w.constant() or 1.0) for p, w in t.inputs if t.provenance.get("returns") and p.startswith((f"bf:{q}:", f"tapped:{q}:"))]
        asks = [(p, w.constant() or 1.0) for p, w in t.reads if not p.startswith(("phase:", "window:"))]
        way = Way(sum(w.constant() or 0.0 for p, w in t.inputs if p == f"mana:{q}"),
                  t.generic[1] if t.generic is not None else None, others, tuple(sorted({*asks, *lands})),
                  tuple(g for g in t.guards if g.family != "order" and not g.place.startswith("lifeLost:")), set(taken))
        known = self._ways.setdefault((q, card, way.mana, way.generic, way.others, way.asks,
                                       tuple(tuple(vars(g).values()) for g in way.guards)), way)
        if known is way:
            self.costs[q][card].append(way)
        else:
            known.pitched |= way.pitched

    def _burst(self, q: str, card: str, t: Transition) -> None:
        """One more way to cast `card`, and the mana it makes; none when it does anything else."""
        made = [w for p, w in t.outputs if p == f"mana:{q}"]
        only = bool(made) and all(p.split(":", 1)[0] in BOOKED for p, _ in t.outputs)
        self.bursts[q][card].append(Source(t, sum(w.constant() or 0.0 for w in made) if only else 0.0, False,
                                           tuple((1.0, w) for w in made if w.constant() is None) if only else ()))

    def _spent_for_mana(self, q: str) -> set[str]:
        prefix = f"bf:{q}:"
        once = {k for k, sources in self.sources[q].items() if not any(s.lasts for s in sources)
                and (self.net.kinds.get((q, k)) or {}).get("power") is None}
        for t in self.net.transitions.values() if once else ():
            for p, _ in (*t.inputs, *t.reads):
                if p.startswith(prefix) and (kind := p[len(prefix):]) in once and t.side == q and (
                        t.kind != "mana" or any(out == f"tapped:{q}:{kind}" for out, _ in t.outputs)):
                    once.discard(kind)
        return once

    def _finder(self, q: str, t: Transition) -> None:
        """A move that uses up a permanent and puts a card of the library in play: the permanent is worth the mana of
        what it finds, so a land that makes none itself is as good a land for the turn as another."""
        took = [p for p, w in t.inputs if (w.constant() or 0.0) >= 1]
        came = {p.split(":", 2)[2] for p, _ in t.outputs if p.startswith((f"bf:{q}:", f"tapped:{q}:"))}
        found = {p[len(f"lib:{q}:"):] for p in took if p.startswith(f"lib:{q}:")} & came
        if found and not any(p == f"mana:{q}" for p in took):
            for p in took:
                if p.startswith(f"bf:{q}:") and (kind := p[len(f"bf:{q}:"):]) not in came:
                    self.finds[q][kind] |= found

    def _source(self, q: str, t: Transition, untapped: set[str]) -> None:
        made = sum(w.constant() or 0.0 for p, w in t.outputs if p == f"mana:{q}") \
            - sum(w.constant() or 0.0 for p, w in t.inputs if p == f"mana:{q}") \
            - ((t.generic[1].constant() or 0.0) if t.generic is not None else 0.0)
        counted = tuple((sign, w) for sign, arcs in ((1.0, t.outputs), (-1.0, t.inputs)) for p, w in arcs
                        if p == f"mana:{q}" and w.constant() is None)
        prefix = f"bf:{q}:"
        kind = next((p[len(prefix):] for p, w in t.inputs if p.startswith(prefix) and w.constant() == 1), None)
        if kind is None or made <= 0 and not counted:
            return
        tapped = f"tapped:{q}:{kind}"
        source = Source(t, made, tapped in untapped and any(p == tapped for p, _ in t.outputs), counted)
        known = self.sources[q][kind]
        if not any(s.made == made and s.counted == counted and s.lasts == source.lasts and s.move.guards == t.guards for s in known):
            known.append(source)

    def _mean(self, q: str) -> tuple[float, float, float]:
        """(the share of lands, that of the cards worth playing, their mean cost) among the cards of a side, each name
        once: the rest only makes mana."""
        known = [card for card in self.costs[q] if card not in self.lands[q]]
        spells = [self._printed(q, card) for card in known if not self._only_mana(q, card)]
        lands = len(self.lands[q])
        if not spells:
            return LAND_SHARE, 1.0 - LAND_SHARE, SPELL_COST
        share = LAND_SHARE if not lands else min(0.6, max(0.2, lands / (lands + len(known))))
        return share, (1.0 - share) * len(spells) / len(known), sum(spells) / len(spells)

    def _only_mana(self, q: str, card: str) -> bool:
        return card in self.bursts[q] or card in self._used_up[q]

    def cost(self, q: str, card: str, marking: Mapping[str, float], hand: Mapping[str, float]) -> tuple[float, int]:
        """(the mana a card asks for at a position, its taxes and reductions included; the other cards of the hand it
        takes), for the cheapest way that has all it needs."""
        open_ = []
        for way in self.costs[q].get(card, ()):
            if any(marking.get(p, 0.0) < n for p, n in way.asks) or not all(g.holds(marking) for g in way.guards):
                continue
            if way.others and way.pitched and \
                    sum(hand.get(c, 0.0) - (c == card) for c in way.pitched) < way.others:
                continue
            open_.append((way.price(marking), way.others))
        return min(open_) if open_ else (self._printed(q, card) if self.costs[q].get(card) else self._means[q][2], 0)

    def _made(self, q: str, kind: str, marking: Mapping[str, float], lasting: bool) -> float:
        """The most mana one permanent of `kind` makes at once, its conditions read at `marking`; for one that leaves
        play to find a land, what the best land still in the library makes (any it names, with a library not known)."""
        own = max((s.at(marking) for s in self.sources[q].get(kind, ()) if s.lasts == lasting
                    and all(g.holds(marking) for g in s.move.guards if g.family != "order")
                    and all(marking.get(p, 0.0) >= w.value(marking) for p, w in s.move.reads
                            if not p.startswith(("phase:", "window:")))), default=0.0)
        if not lasting or not (finds := self.finds[q].get(kind)):
            return own
        here = [c for c in finds if marking.get(f"lib:{q}:{c}", 0.0) >= 1]
        if not here and any(p.startswith(f"lib:{q}:") and n > 0 for p, n in marking.items()):
            return own
        return max(own, *(self._made(q, c, marking, True) for c in here or finds if c not in self.finds[q]), 0.0)

    def cards(self, marking: Mapping[str, float], q: str) -> float:
        """The cards `q` has played, or will within the turns read, each by the time it counts."""
        play: dict[str, float] = defaultdict(float)
        ready: dict[str, float] = defaultdict(float)
        hand: dict[str, float] = {}
        library: dict[str, float] = {}
        exiled: dict[str, float] = {}
        for place, n in marking.items():
            if n <= 0 or (cut := place.find(":")) < 0:
                continue
            zone = place[:cut]
            if zone == "lib":
                side, _, name = place[cut + 1:].partition(":")
                if side == q and name:
                    library[name] = n
                continue
            if zone not in {"hand", "playable"} and zone not in IN_PLAY_ZONES:
                continue
            side, _, name = place[cut + 1:].partition(":")
            if side != q or not name:
                continue
            if zone == "hand":
                hand[name] = hand.get(name, 0.0) + n
            elif zone == "playable":
                exiled[name] = n
            else:
                play[name] += n
                if zone == "bf" or zone == "new" and name in self.lands[q]:
                    ready[name] += n
        total = marking.get(f"hand:{q}", 0.0) + marking.get(f"drawReq:{q}", 0.0)  # (a card about to be drawn is one)
        step = next((i for i, s in enumerate(STEPS) if marking.get(phase_place(q, s), 0.0) >= 1), None)
        mine = step is not None and step <= STEPS.index("main2")
        keeps = any(marking.get(p, 0.0) >= 1 for p in self._keeps[q])
        # what floats is gone with its step: only a main phase plays cards with it, unless the net keeps it
        main = step is not None and STEPS[step] in ("main1", "main2")
        pool = marking.get(f"mana:{q}", 0.0) if main or keeps else 0.0
        drops = marking.get(f"landDrops:{q}", 0.0) if mine else 0.0
        to_come = self._to_come(q, library)
        # the cards that may be played from exile, by name ("": not known yet): how many, of which one more turn
        brief = {name: (n, min(n, marking.get(f"playableNext:{q}:{name}", 0.0))) for name, n in exiled.items()}
        asked = [marking.get(f"exileReq:{q}:top:{when}", 0.0) for when in ("now", "next")]
        if (n := marking.get(f"playable:{q}", 0.0) + sum(asked)) > 0:
            brief[""] = (n, marking.get(f"playableNext:{q}", 0.0) + asked[1])
        # a permanent may let more lands be played each turn, and lands be played from the graveyard
        more = marking.get(f"extraLand:{q}", 0.0)
        buried = tuple((card, n) for card in sorted(self.lands[q]) if (n := marking.get(f"gy:{q}:{card}", 0.0)) >= 1) \
            if marking.get(f"perm:{q}:landsFromGraveyard", 0.0) >= 1 else ()
        key = (q, mine, more, buried, keeps, pool, drops, total, to_come, tuple(sorted(play.items())), tuple(sorted(ready.items())) if mine else (),
               tuple(sorted(hand.items())), tuple(sorted(brief.items())), marking.get(f"lands:{q}", 0.0), self._taxes(marking),
               frozenset(c for kind in (*play, *hand, *(card for card, _ in buried)) for c in self.finds[q].get(kind, ())
                         if c in library))
        found = self._memo.get(key)
        if found is None:
            if len(self._memo) >= 50_000:
                self._memo.clear()
            found = self._memo[key] = self._flow(marking, q, play, ready, hand, total, mine, pool, drops, keeps,
                                                 to_come, brief, more, buried)
        return found

    def _to_come(self, q: str, library: Mapping[str, float]) -> tuple[float, float, float]:
        """(the share of lands, that of the cards worth playing, their mean cost) among the cards `q` will draw."""
        if not library:
            return self._means[q]
        lands = spells = paid = 0.0
        for card, n in library.items():
            if card in self.lands[q]:
                lands += n
            elif not self._only_mana(q, card):
                spells += n
                paid += n * (self._printed(q, card) if card in self.costs[q] else self._means[q][2])
        size = sum(library.values())
        return lands / size, spells / size, paid / spells if spells else self._means[q][2]

    def _printed(self, q: str, card: str) -> float:
        """The least mana a card costs with nothing else to pay, taxes and reductions left out."""
        ways = self.costs[q][card]
        return min(way.price({}) for way in [w for w in ways if w.plain] or ways)

    @staticmethod
    def _taken(held: list[Held], spell: Held) -> bool:
        """Takes the cards `spell` exiles, the ones that cost the most first; False when there are not enough."""
        rest = sorted((c for c in held if c is not spell and c.copies > 0), key=lambda c: -c.cost)
        if sum(c.copies for c in rest) < spell.others:
            return False
        left = spell.others
        for card in rest:
            gone = min(left, card.copies)
            card.copies -= gone
            left -= gone
        return True

    @staticmethod
    def _bursts_for(bursts: list[Burst], mana: float, cost: float) -> list[Burst] | None:
        """The spells that make the mana `cost` lacks, paid from `mana` one after the other: as few as may be, the one
        that makes the least first when it is enough. None: they do not make it."""
        used: list[Burst] = []
        while mana < cost:
            open_ = [b for b in bursts if b.copies > 0 and b.made > b.cost and b.cost <= mana and not any(b is u for u in used)]
            if not open_:
                return None
            enough = [b for b in open_ if mana + b.made - b.cost >= cost]
            best = min(enough, key=lambda b: b.made - b.cost) if enough else max(open_, key=lambda b: b.made - b.cost)
            used.append(best)
            mana += best.made - best.cost
        return used

    def _taxes(self, marking: Mapping[str, float]) -> tuple[float, ...]:
        """What the costs read of the position."""
        return tuple(marking.get(p, 0.0) for p in self._read)

    def _flow(self, marking: Mapping[str, float], q: str, play: Mapping[str, float], ready: Mapping[str, float],
              hand: Mapping[str, float], total: float, mine: bool, pool: float, drops: float,
              keeps: bool, to_come: tuple[float, float, float], brief: Mapping[str, tuple[float, float]],
              more: float = 0.0, buried: tuple[tuple[str, float], ...] = ()) -> float:
        share, spells, mean = to_come
        # the board once untapped: a source's condition ("if you control ...") is read there
        board = {p: n for p, n in marking.items() if not p.startswith((f"tapped:{q}:", f"new:{q}:"))}
        permanents = 0.0
        for kind, n in play.items():
            board[f"bf:{q}:{kind}"] = n
            info = self.net.kinds.get((q, kind)) or {}
            card = str(info.get("card") or kind.split("+", 1)[0])
            if card not in self.lands[q] and not info.get("token") and card in self.costs[q] \
                    and kind not in self._used_up[q]:
                permanents += n
        lasting = sum(n * self._made(q, kind, board, True) for kind, n in play.items())
        stock = sum(n * self._made(q, kind, board, False) for kind, n in ready.items()
                    if not self._made(q, kind, board, True))
        now = pool + (sum(n * self._made(q, kind, board, True) for kind, n in ready.items()) if mine or not keeps else 0.0)
        if q not in self.net.players or not self.lands[q]:
            lasting = max(lasting, marking.get(f"lands:{q}", 0.0))  # (a side whose cards are not known)
            now = max(now, lasting) if mine else now
        lands: list[tuple[float, int]] = []  # (what it adds each turn, the last turn it may be played)
        held: list[Held] = []
        bursts: list[Burst] = []
        # (a land in hand is played before it is returned to pay for a spell)
        landed = {**board, **{f"bf:{q}:{c}": board.get(f"bf:{q}:{c}", 0.0) + n for c, n in hand.items() if c in self.lands[q]}}
        mine_now = 0 if mine else 1
        cards = [(card, n, TURNS) for card, n in sorted(hand.items())]
        for card, (n, longer) in sorted(brief.items()):  # (what could only be played this turn is lost once it is over)
            cards += [(card, k, last) for k, last in ((longer, 1), (n - longer, 0)) if k > 0 and last >= mine_now]
        for card, n, until in cards:
            if not card:
                lands_left = n * share
                if n * spells > 0:
                    held.append(Held(n * spells, mean, until=until))
                while lands_left > 0:
                    lands.append((min(1.0, lands_left), until))
                    lands_left -= 1.0
            elif card in self.lands[q]:
                with_it = {**board, f"bf:{q}:{card}": board.get(f"bf:{q}:{card}", 0.0) + 1}
                for place, k in self.enters[q].get(card, ()):
                    with_it[place] = with_it.get(place, 0.0) + k
                made = self._made(q, card, with_it, True)
                if card in self._raises[q]:  # (a Locus more, the last Urza land: the others make more too)
                    made += sum(k * (self._made(q, kind, with_it, True) - self._made(q, kind, board, True))
                                for kind, k in play.items())
                lands += [(made, until)] * int(n)
            elif card in self.costs[q]:
                mana, taken = self.cost(q, card, landed, hand)
                if card in self.bursts[q] and until == TURNS:
                    makes = max((s.at(marking) for s in self.bursts[q][card]
                                 if all(g.holds(marking) for g in s.move.guards if g.family != "order")), default=0.0)
                    bursts += [Burst(1.0, mana, makes) for _ in range(int(n))]
                    continue
                each, once = self._made(q, card, board, True), self._made(q, card, board, False)
                counts = 0.0 if self._only_mana(q, card) else 1.0
                held += [Held(1.0, mana, each, once, float(taken), until, counts) for _ in range(int(n))]
        for card, n in buried:
            with_it = {**board, f"bf:{q}:{card}": board.get(f"bf:{q}:{card}", 0.0) + 1}
            for place, k in self.enters[q].get(card, ()):
                with_it[place] = with_it.get(place, 0.0) + k
            lands += [(self._made(q, card, with_it, True), TURNS)] * int(n)
        hidden = max(0.0, total - sum(hand.values()))
        maybe = hidden * share
        if hidden:
            held.append(Held(hidden * spells, mean))
        worth = permanents
        for turn in range(mine_now, TURNS):
            left = max(0.0, TURNS - turn - 0.5) / TURNS  # (still in hand: never as good as played)
            if turn > 0:  # the turn's own draw
                held.append(Held(spells, mean))
                maybe += share
            if turn > 0:
                now = lasting + (now if keeps else 0.0)  # (what floated is gone, unless the net keeps it)
            for _ in range(int(1 + more if turn > 0 else drops)):
                best = max((land for land in lands if land[1] >= turn), key=lambda land: (land[0], -land[1]), default=None)
                made = best[0] if best is not None else 0.0
                if best is not None:
                    lands.remove(best)
                if not made and maybe > 0:
                    made, maybe = min(1.0, maybe), maybe - min(1.0, maybe)
                lasting += made
                now += made
            # what makes mana first, then the most cards it can pay (the ones held before the ones that may come)
            for spell in sorted(held, key=lambda c: (not (c.each or c.once), c.others, c.cost, -c.copies)):
                if spell.copies <= 0 or spell.until < turn:
                    continue
                short = self._bursts_for(bursts, now + stock, spell.cost)
                if short is None or spell.others and not self._taken(held, spell):
                    continue
                cast = min(spell.copies, 1.0, *(b.copies for b in short)) if short else \
                    spell.copies if spell.cost <= 0 else min(spell.copies, (now + stock) / spell.cost)
                for burst in short:  # (as often as the card is there)
                    burst.copies -= cast
                now += cast * (sum(b.made - b.cost for b in short) - spell.cost)
                if now < 0:
                    now, stock = 0.0, max(0.0, stock + now)
                now += cast * spell.each
                lasting += cast * spell.each
                stock += cast * spell.once
                spell.copies -= cast
                worth += cast * left * spell.counts
            for spell in held:
                if spell.copies > 0 and spell.cost > 0 and spell.until > turn:
                    worth += spell.counts * spell.copies * CLOSE / TURNS * min(1.0, (lasting + stock) / spell.cost)
            worth += SOURCE / TURNS * lasting
        return worth
