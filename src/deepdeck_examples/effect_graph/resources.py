"""What a side can still do with its cards and its mana, read from the net's own tokens and moves.

A position is worth more than the damage it deals: a land makes mana every turn, a card in hand is something
to spend it on, a permanent in play has been paid for. The net holds all of it (the pool, emptied by the pass
out of each step; the sources and what they make; each card's cost, the taxes in play included), so nothing
is written here about any card. `Resources.cards` plays the next turns of one side as a flow:

- **mana perishes**: a turn has what its sources make and what already floats, and what it does not spend is
  lost. Only a source that is used up (a Lotus Petal) keeps its mana for a later turn, unless a permanent
  says that unspent mana stays (Omnath): the net says so (`keep:side:symbol`), and it then adds up;
- **development pays**: a land played, or an artifact that makes mana, adds to every turn after;
- **a card counts from the turn it is played**, a permanent in play for the whole time, one still in hand that
  nothing can pay for within the turns read for how close its mana comes.

The result is a number of cards; `Potential` turns it into a share of the win (`CARD`). Both sides are read
the same way. Approximations: a cost is a number (no colours), an X is 0, the cards still to come are the
deck's average, and a card played is worth the same whichever it is: what it does beyond that is the rest of
the value's work (damage, creatures, the deck's lines).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from .petri import STEPS, Expr, PetriNet, Transition, phase_place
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


class Resources:
    """The mana, cards and development of both sides of one net."""

    def __init__(self, net: PetriNet) -> None:
        self.net = net
        self.sources: dict[str, dict[str, list[Source]]] = {q: defaultdict(list) for q in net.players}
        self.costs: dict[str, dict[str, list[tuple[float, Expr | None]]]] = {q: defaultdict(list) for q in net.players}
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
                paid = sum(w.constant() or 0.0 for p, w in t.inputs if p == f"mana:{q}")
                way = (paid, t.generic[1] if t.generic is not None else None)
                if way not in self.costs[q][card]:
                    self.costs[q][card].append(way)
        self._keeps = {q: [p for p in net.places if p.startswith(f"keep:{q}:")] for q in net.players}
        """The places that say a side's unspent mana is not lost."""
        self._means = {q: self._mean(q) for q in net.players}
        self._memo: dict[object, float] = {}
        self._read = sorted({p for costs in self.costs.values() for ways in costs.values() for _, g in ways
                             if g is not None for _, p, _ in getattr(g, "terms", ())})
        """The places a cost reads (taxes, reductions)."""

    def _source(self, q: str, t: Transition, untapped: set[str]) -> None:
        made = sum(w.constant() or 0.0 for p, w in t.outputs if p == f"mana:{q}") \
            - sum(w.constant() or 0.0 for p, w in t.inputs if p == f"mana:{q}") \
            - ((t.generic[1].constant() or 0.0) if t.generic is not None else 0.0)
        prefix = f"bf:{q}:"
        kind = next((p[len(prefix):] for p, w in t.inputs if p.startswith(prefix) and w.constant() == 1), None)
        if kind is None or made <= 0:
            return
        tapped = f"tapped:{q}:{kind}"
        source = Source(t, made, tapped in untapped and any(p == tapped for p, _ in t.outputs))
        known = self.sources[q][kind]
        if not any(s.made == made and s.lasts == source.lasts and s.move.guards == t.guards for s in known):
            known.append(source)

    def _mean(self, q: str) -> tuple[float, float]:
        """(the share of lands, the mean cost of the rest) among the cards of a side, each name once."""
        spells = [min(paid + (g.value({}) if g is not None else 0.0) for paid, g in ways)
                  for card, ways in self.costs[q].items() if card not in self.lands[q]]
        lands = len(self.lands[q])
        if not spells:
            return LAND_SHARE, SPELL_COST
        return LAND_SHARE if not lands else min(0.6, max(0.2, lands / (lands + len(spells)))), sum(spells) / len(spells)

    def cost(self, q: str, card: str, marking: Mapping[str, float]) -> float:
        """The mana a card asks for at a position, its taxes and reductions included."""
        ways = self.costs[q].get(card)
        if not ways:
            return self._means[q][1]
        return min(paid + (g.value(marking) if g is not None else 0.0) for paid, g in ways)

    def _made(self, q: str, kind: str, marking: Mapping[str, float], lasting: bool) -> float:
        """The most mana one permanent of `kind` makes at once, its conditions read at `marking`."""
        return max((s.made for s in self.sources[q].get(kind, ()) if s.lasts == lasting
                    and all(g.holds(marking) for g in s.move.guards if g.family != "order")
                    and all(marking.get(p, 0.0) >= w.value(marking) for p, w in s.move.reads
                            if not p.startswith(("phase:", "window:")))), default=0.0)

    def cards(self, marking: Mapping[str, float], q: str) -> float:
        """The cards `q` has played, or will within the turns read, each by the time it counts."""
        play: dict[str, float] = defaultdict(float)
        ready: dict[str, float] = defaultdict(float)
        hand: dict[str, float] = {}
        for place, n in marking.items():
            if n <= 0 or (cut := place.find(":")) < 0:
                continue
            zone = place[:cut]
            if zone != "hand" and zone not in IN_PLAY_ZONES:
                continue
            side, _, name = place[cut + 1:].partition(":")
            if side != q or not name:
                continue
            if zone == "hand":
                hand[name] = n
            else:
                play[name] += n
                if zone == "bf" or zone == "new" and name in self.lands[q]:
                    ready[name] += n
        total = marking.get(f"hand:{q}", 0.0)
        step = next((i for i, s in enumerate(STEPS) if marking.get(phase_place(q, s), 0.0) >= 1), None)
        mine = step is not None and step <= STEPS.index("main2")
        keeps = any(marking.get(p, 0.0) >= 1 for p in self._keeps[q])
        pool = marking.get(f"mana:{q}", 0.0) if mine or keeps else 0.0
        drops = marking.get(f"landDrops:{q}", 0.0) if mine else 0.0
        key = (q, mine, keeps, pool, drops, total, tuple(sorted(play.items())), tuple(sorted(ready.items())) if mine else (),
               tuple(sorted(hand.items())), marking.get(f"lands:{q}", 0.0), self._taxes(marking))
        found = self._memo.get(key)
        if found is None:
            if len(self._memo) >= 50_000:
                self._memo.clear()
            found = self._memo[key] = self._flow(marking, q, play, ready, hand, total, mine, pool, drops, keeps)
        return found

    def _taxes(self, marking: Mapping[str, float]) -> tuple[float, ...]:
        """What the costs read of the position."""
        return tuple(marking.get(p, 0.0) for p in self._read)

    def _flow(self, marking: Mapping[str, float], q: str, play: Mapping[str, float], ready: Mapping[str, float],
              hand: Mapping[str, float], total: float, mine: bool, pool: float, drops: float,
              keeps: bool = False) -> float:
        share, mean = self._means[q]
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
        held: list[list[float]] = []  # [how many, cost, mana it makes each turn, mana it makes once]
        for card, n in sorted(hand.items()):
            if card in self.lands[q]:
                with_it = {**board, f"bf:{q}:{card}": board.get(f"bf:{q}:{card}", 0.0) + 1}
                lands += [self._made(q, card, with_it, True)] * int(n)
            elif card in self.costs[q]:
                each, once = self._made(q, card, board, True), self._made(q, card, board, False)
                held += [[1.0, self.cost(q, card, marking), each, once] for _ in range(int(n))]
        lands.sort()
        hidden = max(0.0, total - sum(hand.values()))
        maybe = hidden * share
        if hidden:
            held.append([hidden * (1.0 - share), mean, 0.0, 0.0])
        worth = permanents
        for turn in range(0 if mine else 1, TURNS):
            left = max(0.0, TURNS - turn - 0.5) / TURNS  # (still in hand: never as good as played)
            if turn > 0:  # the turn's own draw
                held.append([1.0 - share, mean, 0.0, 0.0])
                maybe += share
            if turn > 0:
                now = lasting + (now if keeps else 0.0)  # (what floated is gone, unless the net keeps it)
            if turn > 0 or drops >= 1:
                made = lands.pop() if lands else 0.0
                if not made and maybe > 0:
                    made, maybe = min(1.0, maybe), maybe - min(1.0, maybe)
                lasting += made
                now += made
            # what makes mana first, then the most cards it can pay
            for spell in sorted(held, key=lambda c: (not (c[2] or c[3]), c[1])):
                copies, cost, each, once = spell
                if copies <= 0 or cost > now + stock:
                    continue
                cast = copies if cost <= 0 else min(copies, (now + stock) / cost)
                spent = cast * cost
                stock -= max(0.0, spent - now)
                now = max(0.0, now - spent) + cast * each
                lasting += cast * each
                stock += cast * once
                spell[0] -= cast
                worth += cast * left
            for copies, cost, _, _ in held:
                if copies > 0 and cost > 0:
                    worth += copies * CLOSE / TURNS * min(1.0, (lasting + stock) / cost)
            worth += SOURCE / TURNS * lasting
        return worth
