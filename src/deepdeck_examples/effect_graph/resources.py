"""What a side can still do with its cards and its mana, read from the net's own tokens and moves.

A position is worth more than the damage it deals: a land makes mana every turn, a card in hand is something
to spend it on, a permanent in play has been paid for. The net holds all of it (the pool, emptied by the pass
out of each step; the sources and what they make; each card's cost, the taxes in play included), so nothing
is written here about any card. `Resources.cards` plays the next turns of one side as a flow:

- **mana perishes**: a turn has what its sources make and what already floats, and what it does not spend is
  lost. Only a source that is used up (a Lotus Petal) keeps its mana for a later turn, unless a permanent
  says that unspent mana stays (Omnath): the net says so (`keep:side:symbol`), and it then adds up;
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


class Resources:
    """The mana, cards and development of both sides of one net."""

    def __init__(self, net: PetriNet) -> None:
        self.net = net
        self.sources: dict[str, dict[str, list[Source]]] = {q: defaultdict(list) for q in net.players}
        self.costs: dict[str, dict[str, list[Way]]] = {q: defaultdict(list) for q in net.players}
        self._ways: dict[tuple[object, ...], Way] = {}
        """Each way to cast a card, by all that tells it from the others but the cards it takes."""
        self.lands: dict[str, set[str]] = {q: set() for q in net.players}
        untapped = {a for t in net.transitions.values() if t.kind == "pass" for a, b in t.transfers
                    if a.startswith("tapped:") and b.startswith("bf:")}
        for t in net.transitions.values():
            q = t.side
            if q is None or q not in self.sources:
                continue
            if t.kind == "mana":
                self._source(q, t, untapped)
            elif t.kind in ("cast", "land"):
                prefix = f"hand:{q}:"
                card = next((p[len(prefix):] for p, w in t.inputs if p.startswith(prefix) and w.constant() == 1), None)
                if card is None:
                    continue
                if t.kind == "land":
                    self.lands[q].add(card)
                    continue
                self._way(q, card, t)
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
        self._read = sorted({*self._read, *(p for _, s in found for _, w in s.counted for _, p, _ in getattr(w, "terms", ()))})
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

    def _mean(self, q: str) -> tuple[float, float]:
        """(the share of lands, the mean cost of the rest) among the cards of a side, each name once."""
        spells = [self._printed(q, card) for card in self.costs[q] if card not in self.lands[q]]
        lands = len(self.lands[q])
        if not spells:
            return LAND_SHARE, SPELL_COST
        return LAND_SHARE if not lands else min(0.6, max(0.2, lands / (lands + len(spells)))), sum(spells) / len(spells)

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
        return min(open_) if open_ else (self._printed(q, card) if self.costs[q].get(card) else self._means[q][1], 0)

    def _made(self, q: str, kind: str, marking: Mapping[str, float], lasting: bool) -> float:
        """The most mana one permanent of `kind` makes at once, its conditions read at `marking`."""
        return max((s.at(marking) for s in self.sources[q].get(kind, ()) if s.lasts == lasting
                    and all(g.holds(marking) for g in s.move.guards if g.family != "order")
                    and all(marking.get(p, 0.0) >= w.value(marking) for p, w in s.move.reads
                            if not p.startswith(("phase:", "window:")))), default=0.0)

    def cards(self, marking: Mapping[str, float], q: str) -> float:
        """The cards `q` has played, or will within the turns read, each by the time it counts."""
        play: dict[str, float] = defaultdict(float)
        ready: dict[str, float] = defaultdict(float)
        hand: dict[str, float] = {}
        library: dict[str, float] = {}
        others = 0.0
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
            if zone in {"hand", "playable"}:  # a card that may be played from exile is one in hand, this turn
                hand[name] = hand.get(name, 0.0) + n
                others += n if zone == "playable" else 0.0
            else:
                play[name] += n
                if zone == "bf" or zone == "new" and name in self.lands[q]:
                    ready[name] += n
        total = marking.get(f"hand:{q}", 0.0) + others
        step = next((i for i, s in enumerate(STEPS) if marking.get(phase_place(q, s), 0.0) >= 1), None)
        mine = step is not None and step <= STEPS.index("main2")
        keeps = any(marking.get(p, 0.0) >= 1 for p in self._keeps[q])
        pool = marking.get(f"mana:{q}", 0.0) if mine or keeps else 0.0
        drops = marking.get(f"landDrops:{q}", 0.0) if mine else 0.0
        to_come = self._to_come(q, library)
        # a permanent may let more lands be played each turn, and lands be played from the graveyard
        more = marking.get(f"extraLand:{q}", 0.0)
        buried = tuple((card, n) for card in sorted(self.lands[q]) if (n := marking.get(f"gy:{q}:{card}", 0.0)) >= 1) \
            if marking.get(f"perm:{q}:landsFromGraveyard", 0.0) >= 1 else ()
        key = (q, mine, more, buried, keeps, pool, drops, total, to_come, tuple(sorted(play.items())), tuple(sorted(ready.items())) if mine else (),
               tuple(sorted(hand.items())), marking.get(f"lands:{q}", 0.0), self._taxes(marking))
        found = self._memo.get(key)
        if found is None:
            if len(self._memo) >= 50_000:
                self._memo.clear()
            found = self._memo[key] = self._flow(marking, q, play, ready, hand, total, mine, pool, drops, keeps,
                                                 to_come, more, buried)
        return found

    def _to_come(self, q: str, library: Mapping[str, float]) -> tuple[float, float]:
        """(the share of lands, the mean cost of the rest) among the cards `q` will draw."""
        if not library:
            return self._means[q]
        lands = spells = paid = 0.0
        for card, n in library.items():
            if card in self.lands[q]:
                lands += n
                continue
            spells += n
            paid += n * (self._printed(q, card) if card in self.costs[q] else self._means[q][1])
        return lands / (lands + spells), paid / spells if spells else self._means[q][1]

    def _printed(self, q: str, card: str) -> float:
        """The least mana a card costs with nothing else to pay, taxes and reductions left out."""
        ways = self.costs[q][card]
        return min(way.price({}) for way in [w for w in ways if w.plain] or ways)

    @staticmethod
    def _taken(held: list[list[float]], spell: list[float]) -> bool:
        """Takes the cards `spell` exiles, the ones that cost the most first; False when there are not enough."""
        rest = sorted((c for c in held if c is not spell and c[0] > 0), key=lambda c: -c[1])
        if sum(c[0] for c in rest) < spell[4]:
            return False
        left = spell[4]
        for card in rest:
            gone = min(left, card[0])
            card[0] -= gone
            left -= gone
        return True

    def _taxes(self, marking: Mapping[str, float]) -> tuple[float, ...]:
        """What the costs read of the position."""
        return tuple(marking.get(p, 0.0) for p in self._read)

    def _flow(self, marking: Mapping[str, float], q: str, play: Mapping[str, float], ready: Mapping[str, float],
              hand: Mapping[str, float], total: float, mine: bool, pool: float, drops: float,
              keeps: bool, to_come: tuple[float, float], more: float = 0.0,
              buried: tuple[tuple[str, float], ...] = ()) -> float:
        share, mean = to_come
        # the board once untapped: a source's condition ("if you control ...") is read there
        board = {p: n for p, n in marking.items() if not p.startswith((f"tapped:{q}:", f"new:{q}:"))}
        permanents = 0.0
        for kind, n in play.items():
            board[f"bf:{q}:{kind}"] = n
            info = self.net.kinds.get((q, kind)) or {}
            card = str(info.get("card") or kind.split("+", 1)[0])
            if card not in self.lands[q] and not info.get("token") and card in self.costs[q]:
                permanents += n
        lasting = sum(n * self._made(q, kind, board, True) for kind, n in play.items())
        stock = sum(n * self._made(q, kind, board, False) for kind, n in ready.items()
                    if not self._made(q, kind, board, True))
        now = pool + (sum(n * self._made(q, kind, board, True) for kind, n in ready.items()) if mine or not keeps else 0.0)
        if q not in self.net.players or not self.lands[q]:
            lasting = max(lasting, marking.get(f"lands:{q}", 0.0))  # (a side whose cards are not known)
            now = max(now, lasting) if mine else now
        lands: list[float] = []
        held: list[list[float]] = []  # [how many, cost, mana it makes each turn, mana it makes once, cards it takes]
        # (a land in hand is played before it is returned to pay for a spell)
        landed = {**board, **{f"bf:{q}:{c}": board.get(f"bf:{q}:{c}", 0.0) + n for c, n in hand.items() if c in self.lands[q]}}
        for card, n in sorted(hand.items()):
            if card in self.lands[q]:
                with_it = {**board, f"bf:{q}:{card}": board.get(f"bf:{q}:{card}", 0.0) + 1}
                made = self._made(q, card, with_it, True)
                if card in self._raises[q]:  # (a Locus more, the last Urza land: the others make more too)
                    made += sum(k * (self._made(q, kind, with_it, True) - self._made(q, kind, board, True))
                                for kind, k in play.items())
                lands += [made] * int(n)
            elif card in self.costs[q]:
                each, once = self._made(q, card, board, True), self._made(q, card, board, False)
                mana, taken = self.cost(q, card, landed, hand)
                held += [[1.0, mana, each, once, float(taken)] for _ in range(int(n))]
        for card, n in buried:
            lands += [self._made(q, card, {**board, f"bf:{q}:{card}": board.get(f"bf:{q}:{card}", 0.0) + 1}, True)] * int(n)
        lands.sort()
        hidden = max(0.0, total - sum(hand.values()))
        maybe = hidden * share
        if hidden:
            held.append([hidden * (1.0 - share), mean, 0.0, 0.0, 0.0])
        worth = permanents
        for turn in range(0 if mine else 1, TURNS):
            left = max(0.0, TURNS - turn - 0.5) / TURNS  # (still in hand: never as good as played)
            if turn > 0:  # the turn's own draw
                held.append([1.0 - share, mean, 0.0, 0.0, 0.0])
                maybe += share
            if turn > 0:
                now = lasting + (now if keeps else 0.0)  # (what floated is gone, unless the net keeps it)
            for _ in range(int(1 + more if turn > 0 else drops)):
                made = lands.pop() if lands else 0.0
                if not made and maybe > 0:
                    made, maybe = min(1.0, maybe), maybe - min(1.0, maybe)
                lasting += made
                now += made
            # what makes mana first, then the most cards it can pay
            for spell in sorted(held, key=lambda c: (not (c[2] or c[3]), c[4], c[1])):
                copies, cost, each, once, others = spell
                if copies <= 0 or cost > now + stock:
                    continue
                if others and not self._taken(held, spell):
                    continue
                cast = copies if cost <= 0 else min(copies, (now + stock) / cost)
                spent = cast * cost
                stock -= max(0.0, spent - now)
                now = max(0.0, now - spent) + cast * each
                lasting += cast * each
                stock += cast * once
                spell[0] -= cast
                worth += cast * left
            for copies, cost, _, _, _ in held:
                if copies > 0 and cost > 0:
                    worth += copies * CLOSE / TURNS * min(1.0, (lasting + stock) / cost)
            worth += SOURCE / TURNS * lasting
        return worth
