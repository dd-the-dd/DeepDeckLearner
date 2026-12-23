"""The value of a stable position as a race: my chance to win first, less the opponent's.

`win_share.WinShare` adds shares of the life total. Here each side's threats are played forward, turn by
turn, against what the other side has left to lose:

- a **threat** is a creature in play, the next assembly of a line of my deck (`deck_lines`), or a card
  nobody has seen yet; it arrives on some turn with some chance, and pushes once and then every turn;
- an **answer** is a card that can take a threat away (`cuts.answers_of`, read from the card's rules):
  mine by name, the unseen ones by how often the deck holds one. It ends the biggest threat it can hit,
  from the turn its mana allows;
- the **opponent's hidden cards** go through the very same count as mine: a deck like mine (the only list I
  know), as many cards in hand as it holds, none of them known. Two equal positions are then worth 0 but for
  who plays next;
- a side's **mana** pays for threats and answers together, so mana with nothing to pay for adds nothing;
- **blocks**: each side either sends everything or keeps home the creatures that stop an attacker (the
  net's own `block` moves say which may block which), and the position is read as that 2 x 2 game.

That gives each side the chance to have won by its 1st, 2nd... turn. The value is the chance that I am
first less the chance that the opponent is, in [-1, +1]; nobody within `HORIZON` turns counts 0. Taking a
card from a hand, making mana or killing a creature are worth what they change in the race, and nothing
else is added. It is an estimate: it never proves a move, nor rules one out (docs/net-value-agent.md).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from math import exp, factorial
from typing import Any

from .cuts import Answer, Target, answers_of, feasible, mana_value
from .deck_lines import CACHE, DeckLines, Potential, Seen
from .petri import STEPS, phase_place
from .petri_kinds import toughness_of
from .win import CLOCK_HITS, LIFE, Push, WinTargets, combat_push
from .win_share import WinShare

MODEL = "first-to-win-v1"
HORIZON = 8
"""The turns of each side read ahead."""
COPIES = 3
"""Copies of one threat counted, at most."""
RARE = 0.05
"""A later copy less likely than this by the last turn is left out."""
TINY = 1e-6
OFF_BOARD = frozenset({"counter", "discard"})
"""Answers that only take what is not in play yet."""


@dataclass(frozen=True)
class DeckRates:
    """What a card nobody has seen is, on average, in my deck: `answer` and `land` are shares of the deck,
    `answer_cost` a mean mana value."""

    answer: float = 0.0
    land: float = 0.0
    answer_cost: float = 0.0


@dataclass(frozen=True)
class DeckAnswers:
    """The answers of my deck by card, their mana, the deck's `DeckRates` and its list."""

    answers: Mapping[str, tuple[Answer, ...]]
    costs: Mapping[str, float]
    rates: DeckRates
    copies: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def of_deck(cls, deck: Sequence[Mapping[str, Any]], lines: DeckLines) -> DeckAnswers:
        from .graph import _main_deck

        main = _main_deck(deck)
        cards = {str(c["name"]): c for c in main}
        count = Counter(str(c["name"]) for c in main)  # an entry a copy, as the marking's library counts them
        size = sum(count.values())
        any_creature = Target("", "", frozenset({"Creature"}), 1.0, frozenset(), spell=True)
        found: dict[str, tuple[Answer, ...]] = {}
        for name, card in cards.items():
            read = (replace(a, where=_known(a.where)) for a in answers_of(card) if a.once and a.effect != "stopper")
            if kept := tuple(a for a in read if feasible(a, any_creature)[0]):
                found[name] = kept
        costs = {n: mana_value(c) or 0.0 for n, c in cards.items()}
        lands = sum(count[n] for n in cards if n in lines.lands)
        able = sum(count[n] for n in found)
        rates = DeckRates(able / size if size else 0.0, lands / size if size else 0.0,
                          sum(count[n] * costs[n] for n in found) / able if able else 0.0)
        return cls(found, costs, rates, {n: int(count[n]) for n in cards})


def _known(where: Any) -> Any:
    """The part of an answer's filter that `cuts.matches` can read; the rest (a color, a player) may match
    or not: it is left out, under a "not" too, where an unread test would refuse everything."""
    if not isinstance(where, Mapping):
        return None
    kind = where.get("kind")
    if kind == "not":
        inner = _known(where.get("operand"))
        return None if inner is None else {"kind": "not", "operand": inner}
    if kind in {"and", "or"}:
        read = [_known(w) for w in where.get("operands") or []]
        if kind == "or" and None in read:
            return None
        return {"kind": kind, "operands": [w for w in read if w is not None]} if any(w is not None for w in read) else None
    return where if kind in {"cardTypeContains", "typeLineContains", "isToken", "compare"} else None


def push_of(line: Any) -> Push:
    """What a line's goal does each turn once there (a line known by its impact alone: that share of a
    life total over `CLOCK_HITS` turns)."""
    return line.per_turn if line.per_turn is not None else Push(life=LIFE * line.impact / CLOCK_HITS)


@dataclass(frozen=True)
class Threat:
    """`arrives[t]`: the chance it arrives on its side's t-th turn ahead, 0 being in play already. It
    pushes `once` as it arrives and `per_turn` on each turn after. `target`: what an answer sees."""

    arrives: tuple[float, ...]
    per_turn: Push
    once: Push = Push()
    target: Target | None = None

    @property
    def lands(self) -> bool:
        return self.arrives[0] >= 1.0


@dataclass(frozen=True)
class Reply:
    """One answer, usable from its side's `turn`-th turn ahead with chance `odds`; `answers` None: unseen,
    so it is taken to work on any threat."""

    turn: int
    odds: float
    answers: tuple[Answer, ...] | None = None

    def hits(self, threat: Threat) -> bool:
        if self.answers is None or threat.target is None:
            return True
        return any(feasible(a, threat.target)[0] for a in self.answers
                   if not (threat.lands and a.effect in OFF_BOARD))


@dataclass
class _Side:
    """What one side brings to the race, before the blocks."""

    board: list[Threat]
    coming: list[Threat]
    replies: list[Reply]


def won_by(threats: Sequence[Threat], replies: Sequence[Reply], targets: WinTargets, first: bool,
           horizon: int = HORIZON) -> tuple[float, ...]:
    """The chance that these threats have won by their side's turn 1, 2... `horizon`, against the other
    side's `replies`. `first`: the threats' side plays the next turn."""
    ends: list[list[tuple[int, float]]] = [[] for _ in threats]
    left = [1.0] * len(threats)
    size = [max(t.per_turn.life / targets.life, t.per_turn.poison / targets.poison) * sum(t.arrives) for t in threats]
    for reply in sorted(replies, key=lambda r: r.turn):
        able = [i for i, t in enumerate(threats) if size[i] * left[i] > TINY and reply.hits(t)]
        if not able:
            continue
        i = max(able, key=lambda j: size[j] * left[j])
        ends[i].append((reply.turn - (0 if first else 1), left[i] * reply.odds))
        left[i] *= 1.0 - reply.odds
    out: list[float] = []
    axes = (("life", targets.life), ("poison", targets.poison), ("mill", targets.library))
    for turn in range(1, horizon + 1):
        alive = 1.0
        for axis, need in axes:
            alive *= 1.0 - _reaches(threats, ends, left, axis, need, turn)
        if turn > targets.library:
            alive = 0.0  # the other side has drawn its library
        out.append(max(1.0 - alive, out[-1] if out else 0.0))
    return tuple(out)


def _reaches(threats: Sequence[Threat], ends: Sequence[Sequence[tuple[int, float]]], left: Sequence[float],
             axis: str, need: float, turn: int) -> float:
    """P(the threats together have pushed `need` on `axis` by `turn`), each on its own."""
    goal = max(1, round(need))
    total: dict[int, float] = {0: 1.0}
    for i, threat in enumerate(threats):
        per, once = getattr(threat.per_turn, axis), getattr(threat.once, axis)
        if per <= 0 and once <= 0:
            continue
        push: dict[int, float] = defaultdict(float)
        for arrival, odds in enumerate(threat.arrives[:turn + 1]):
            if odds <= 0:
                continue
            for end, mass in (*ends[i], (turn, left[i])):
                hits = max(0, min(turn, end) - arrival)
                push[min(goal, round((once if arrival else 0.0) + per * hits))] += odds * mass
        push[0] += max(0.0, 1.0 - sum(push.values()))
        after: dict[int, float] = defaultdict(float)
        for done, p in total.items():
            for more, q in push.items():
                if p * q > 0:
                    after[min(goal, done + more)] += p * q
        total = after
    return total.get(goal, 0.0)


def race(mine: Sequence[float], theirs: Sequence[float], first: bool) -> float:
    """P(mine wins first) - P(theirs does), from each side's chance to have won by its k-th turn; `first`:
    mine plays the next turn. Nobody within the turns given: 0."""
    value = 0.0
    before_me = before_them = 0.0
    for me, them in zip(mine, theirs, strict=True):
        value += (me - before_me) * (1.0 - (before_them if first else them))
        value -= (them - before_them) * (1.0 - (me if first else before_me))
        before_me, before_them = me, them
    return value


class FirstToWinPotential(Potential):
    """`Potential` with the race as its scale: a permanent is worth the points the race loses without it,
    and a card spent for nothing costs what the race says, not a flat price on top."""

    def __init__(self, *args: Any, answers: DeckAnswers | None = None, **options: Any) -> None:
        super().__init__(*args, **options)
        self.deck = answers or DeckAnswers({}, {}, DeckRates())
        self._stops: dict[tuple[str, str], list[str]] = defaultdict(list)
        """(attacker's side, attacker's kind) -> the kinds that may block it."""
        for t in self.net.transitions.values():
            parts = t.id.split(":")
            if t.kind == "block" and t.side is not None and t.card is not None and len(parts) >= 5:
                prefix, suffix = f"block:{parts[1]}:", f":{t.side}:{t.card}"
                if t.id.startswith(prefix) and suffix in t.id:
                    self._stops[(parts[1], t.id[len(prefix):t.id.rindex(suffix)])].append(t.card)
        self._tough = {(side, kind): toughness_of(side, kind, info) for (side, kind), info in self.net.kinds.items()}
        self._targets_of: dict[tuple[str, str], Target] = {}
        self._races: dict[Any, tuple[float, ...]] = {}

    def card_lost(self) -> float:
        return 0.0

    def share(self, marking: Mapping[str, float], root: Mapping[str, float], player: str) -> float:
        return self.note(marking, player)

    # -- the race

    def note(self, marking: Mapping[str, float], player: str) -> float:
        """P(`player` wins first) - P(the other side does) at a stable position."""
        other = next(p for p in self.net.players if p != player)
        first = any(marking.get(phase_place(player, step), 0.0) >= 1 for step in STEPS)
        sides = {p: self._side(marking, p) for p in (player, other)}
        homes = {p: self._guards(marking, p, q) for p, q in ((player, other), (other, player))}
        table: dict[tuple[bool, bool], float] = {}
        for stay in ((a, b) for a in (False, True) for b in (False, True)):
            choice = tuple(s and bool(homes[p]) for s, p in zip(stay, (player, other), strict=True))
            if choice not in table:
                held = dict(zip((player, other), choice, strict=True))
                curves = [self._curve(marking, sides, homes, held, p, q, p == player if first else p == other)
                          for p, q in ((player, other), (other, player))]
                table[choice] = race(curves[0], curves[1], first)  # type: ignore[index]
            table[stay] = table[choice]  # type: ignore[index]
        low = max(min(table[(a, b)] for b in (False, True)) for a in (False, True))
        high = min(max(table[(a, b)] for a in (False, True)) for b in (False, True))
        return (low + high) / 2

    def _curve(self, marking: Mapping[str, float], sides: Mapping[str, _Side], homes: Mapping[str, dict[int, int]],
               held: Mapping[str, bool], player: str, other: str, first: bool) -> tuple[float, ...]:
        out = {i for i in homes[player]} if held[player] else set()  # its own creatures kept home
        if held[other]:
            out |= set(homes[other].values())  # its attackers the other side stops
        side = sides[player]
        threats = (*(t for i, t in enumerate(side.board) if i not in out), *side.coming)
        targets = self._targets(marking, other)
        key = (tuple((t.arrives, t.per_turn, t.once, t.target and (t.target.name, t.target.toughness)) for t in threats),
               tuple((r.turn, r.odds, r.answers and r.answers[0].card) for r in sides[other].replies),
               targets.life, targets.poison, targets.library, first)
        found = self._races.get(key)
        if found is None:
            if self.tick is not None:
                self.tick()
            if len(self._races) >= CACHE:
                self._races.clear()
            found = self._races[key] = won_by(threats, sides[other].replies, targets, first)
        return found

    def _bodies_in_play(self, marking: Mapping[str, float], player: str) -> list[str]:
        """The kinds of `player`'s creatures in play, one entry a copy, always in the same order."""
        return [kind for kind, n in sorted(self.in_play(marking, player).items()) if (player, kind) in self._bodies
                for _ in range(n)]

    def _guards(self, marking: Mapping[str, float], player: str, other: str) -> dict[int, int]:
        """`player`'s creatures that stop an attacker of `other`'s (it dies, or cannot kill the blocker),
        each with the one it stops: the biggest attackers first, the smallest creature that is enough."""
        mine, theirs = self._bodies_in_play(marking, player), self._bodies_in_play(marking, other)

        def size(side: str, kind: str) -> tuple[float, float]:
            return self._bodies[(side, kind)][0].value(marking), self._tough[(side, kind)].value(marking)

        out: dict[int, int] = {}
        for j in sorted(range(len(theirs)), key=lambda j: -size(other, theirs[j])[0]):
            power, tough = size(other, theirs[j])
            if power <= 0:
                continue
            able = [i for i, kind in enumerate(mine) if i not in out and kind in self._stops[(other, theirs[j])]
                    and (size(player, kind)[0] >= tough or size(player, kind)[1] > power)]
            if able:
                out[min(able, key=lambda i: (size(player, mine[i])[0], i))] = j
        return out

    def _side(self, marking: Mapping[str, float], player: str) -> _Side:
        board = []
        for kind in self._bodies_in_play(marking, player):
            power, keywords = self._bodies[(player, kind)]
            tough = self._tough[(player, kind)].value(marking)
            board.append(Threat((1.0,), combat_push(power.value(marking), keywords),
                                target=self._target(player, kind, tough)))
        mine = player == self.player
        coming, replies = self._ahead(marking, self.seen(marking) if mine else self._hidden(marking, player), mine)
        if mine:
            board += self._engines(marking)
        return _Side(board, coming, replies)

    def _target(self, side: str, kind: str, toughness: float) -> Target:
        info = self.net.kinds[(side, kind)]
        found = self._targets_of.get((side, kind))
        if found is None:
            found = self._targets_of[(side, kind)] = Target(
                self.card(side, kind), kind, frozenset({"Creature"}), toughness, frozenset(info.get("keywords") or ()),
                token=bool(info.get("token")), spell=not info.get("token"))
        return found if found.toughness == toughness else replace(found, toughness=toughness)

    def _engines(self, marking: Mapping[str, float]) -> list[Threat]:
        """My permanents that are no creature and yet the goal of a line: what they do every turn."""
        best: dict[str, Push] = {}
        for line in self.lines.lines:
            if line.family != "loop" and line.body is None and line.per_turn is not None and line.per_turn.any():
                for card in line.goal:
                    best.setdefault(card, line.per_turn)
        return [Threat((1.0,), best[self.card(self.player, kind)]) for kind, n in
                sorted(self.in_play(marking, self.player).items())
                if (self.player, kind) not in self._bodies and self.card(self.player, kind) in best for _ in range(n)]

    def _hidden(self, marking: Mapping[str, float], player: str) -> Seen:
        """The other side's cards as I know them: a deck like mine, a hand of cards nobody named."""
        hand = int(marking.get(f"hand:{player}", 0.0))
        return Seen({}, {}, {}, self.deck.copies, sum(self.deck.copies.values()), hand,
                    int(marking.get(f"lands:{player}", 0.0)))

    def _ahead(self, marking: Mapping[str, float], seen: Seen, mine: bool) -> tuple[list[Threat], list[Reply]]:
        """The lines a side has still to assemble and its answers, its mana paying for all of them. Not
        `mine`: a creature whose size depends on my game (`_sized`) pushes as my other ones do on average."""
        rates = self.deck.rates
        held = sum(n for card, n in seen.hand.items() if card in self.lines.lands)
        made = _mana(seen.mana, held + seen.unknown * rates.land, rates.land)
        curves: dict[tuple[str, ...], tuple[list[float], float, Any]] = {}
        for line in self.lines.lines:
            if line.family == "landDrop":
                continue  # a land's body counts once in play: in hand it would make playing the land a loss
            if self.tick is not None:
                self.tick()
            curve = _extended(self.lines.assembled(line, seen))
            cost = sum(min(w.mana for w in need.ways) for need in line.needs if need.ways)
            was = curves.get(line.goal)
            if was is None or sum(curve) > sum(was[0]):
                curves[line.goal] = (curve, cost, line)
        sized = {line: (tough, grows) for line, tough, grows in self._sized}
        usual = [push_of(c[2]).life for c in curves.values() if c[2] not in sized and c[2].body is not None]
        plans: list[tuple[list[float], float, Any, Push]] = []
        for goal, (curve, mana, line) in curves.items():
            push = push_of(line)
            if line in sized and not mine:
                push = Push(life=sum(usual) / len(usual) if usual else 0.0)
            elif line in sized:
                tough, grows = sized[line]
                if tough + sum(per * marking.get(place, 0.0) for place, _, per in grows) <= 0:
                    push = Push()
                elif line.body is not None:
                    push = line.body.resized(push, sum(per * marking.get(place, 0.0) for place, per, _ in grows))
            held_now = min(COPIES, seen.hand.get(goal[0], 0)) if len(goal) == 1 else 0
            plans += [(curve, mana, line, push)] * max(1, held_now)
            if len(goal) == 1 and len(line.needs) == 1:  # and the copies after those
                plans += [(more, mana, line, push) for more in _later(curve, seen, goal[0], max(1, held_now), held_now)]
        cards = [(card, n) for card, n in sorted(seen.hand.items()) if card in self.deck.answers for _ in range(n)]
        spent = [sum(c[t] * cost for c, cost, _, _ in plans) + sum(self.deck.costs.get(card, 0.0) for card, _ in cards)
                 for t in range(HORIZON)]
        scale = [min(1.0, made[t] / spent[t]) if spent[t] > 0 else 1.0 for t in range(HORIZON)]
        coming = []
        for curve, _, line, push in plans:
            once = line.once or Push()
            if not (push.any() or once.any()):
                continue
            body = line.body
            info = self.net.kinds.get((self.player, body.card)) if body is not None else None
            target = None if body is None else Target(
                body.card, body.card, frozenset({"Creature"}), None if info is None else float(info["toughness"]),
                body.keywords, spell=True)
            coming.append(Threat((0.0, *_steps([curve[t] * scale[t] for t in range(HORIZON)])), push, once, target))
        replies, paid = [], 0.0
        for card, _ in cards:
            paid += self.deck.costs.get(card, 0.0)
            turn = next((t for t in range(HORIZON) if made[t] >= paid), None)
            if turn is not None:
                replies.append(Reply(turn + 1, 1.0, self.deck.answers[card]))
        # the draws to come, a card a turn, and the cards in hand nobody named
        replies += _slots(seen.unknown, made, paid, rates.answer_cost, rates.answer)
        return coming, replies


def _mana(now: float, held: float, rate: float) -> list[float]:
    """The mana a side has had in all by its turn 1, 2...: what it makes `now`, a land a turn as long as it
    holds or draws one."""
    out: list[float] = []
    total = 0.0
    for turn in range(1, HORIZON + 1):
        total += now + min(turn, held + rate * turn)
        out.append(total)
    return out


def _arrivals(hand: float, made: Sequence[float], cost: float) -> list[tuple[int, float]]:
    """(turn, odds) of each card of a hand and of the draws to come, one after the other as the mana pays
    for a card of mean `cost`."""
    out = []
    whole = int(hand)
    for slot in range(whole + HORIZON):
        drawn = max(1, slot - whole + 1)
        turn = next((t + 1 for t in range(HORIZON) if made[t] >= cost * (slot + 1) and made[t] > 0), None)
        if turn is not None and max(turn, drawn) <= HORIZON:
            out.append((max(turn, drawn), 1.0))
    return out


def _later(curve: Sequence[float], seen: Seen, card: str, counted: int, held: int) -> list[list[float]]:
    """The odds by turn of each copy of a one-card threat after the `counted` ones, `held` of them in hand:
    the copies drawn by a turn follow a Poisson law of their mean number."""
    rate = seen.library.get(card, 0) / seen.unseen if seen.unseen else 0.0
    out = []
    for drawn in range(counted - held + 1, COPIES - held + 1):
        odds = []
        for turn in range(1, HORIZON + 1):
            mean = rate * (seen.unknown + turn)
            odds.append(curve[turn - 1] * (1.0 - exp(-mean) * sum(mean**k / factorial(k) for k in range(drawn))))
        if odds[-1] < RARE:
            break
        out.append(odds)
    return out


def _slots(unknown: int, made: Sequence[float], paid: float, cost: float, rate: float) -> list[Reply]:
    """The answers still to draw, `rate` of the cards, after the `paid` mana of the ones held."""
    if rate <= 0:
        return []
    rest = [max(0.0, m - paid) for m in made]
    return [Reply(turn, rate * odds) for turn, odds in _arrivals(unknown, rest, cost * rate)]


def _extended(odds: Sequence[float]) -> list[float]:
    """The odds of a line by my turn 1 to `HORIZON`: past the turns counted, the same chance a turn as on
    the last one."""
    curve = list(odds[1:]) or [0.0]
    last = curve[-2] if len(curve) > 1 else (odds[0] if odds else 0.0)
    rate = (curve[-1] - last) / (1.0 - last) if last < 1.0 else 0.0
    while len(curve) < HORIZON:
        curve.append(curve[-1] + (1.0 - curve[-1]) * max(0.0, rate))
    return curve[:HORIZON]


def _steps(curve: Sequence[float]) -> list[float]:
    """The chance of each turn, from the chance by each turn (kept from falling)."""
    out, best = [], 0.0
    for value in curve:
        out.append(max(0.0, value - best))
        best = max(best, value)
    return out


class FirstToWin(WinShare):
    """`Evaluator` `first-to-win-v1`: the lines are played out as `WinShare` plays them, and their ends are
    valued by the race."""

    def signed(self, root: Mapping[str, float], marking: Mapping[str, float], player: str) -> float:
        over = self.result(marking, player)
        if over is not None:
            return over
        if not isinstance(self.potential, FirstToWinPotential):
            return super().signed(root, marking, player)
        return self.potential.note(marking, player)
