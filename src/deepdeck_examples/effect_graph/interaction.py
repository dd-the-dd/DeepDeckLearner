"""Interaction valued by the matchup: land denial, attack taxes and counterspells, read from the Rule IR.

The value of an answer is the opponent's win chance it removes, and that depends on how their plan is
built, not on the answer alone:

- **Denial** (Wasteland, Ghost Quarter, Boseiju): a targeted destroy whose filter names lands. The target
  is one of their lands the filter accepts (nonbasic for Wasteland). Losing a land costs them that land
  *and* a land drop: with L lands seen by turn T they have min(T, L) - 1 in play, which is exactly the
  line predicate one turn earlier with the land removed (`LineModel.possible(T - 1, counts - land)`).
  Few lands or many land pieces: the drop is large. A replacement ("its controller may search for a basic
  land") gives the land back when basics are left in their library: then only the destroyed card is lost.
- **Tax** (Maze of Ith): a repeatable effect on an attacking creature that stops its combat damage
  without killing it. With N of them in play, their creature lines need N + 1 attackers before the clock
  starts; indestructible or huge threats (Marit Lage) are taxed like any other, hexproof ones are not.
- **Counter**: a line is stopped only on a piece every alternative of which is cast as a spell the
  counter can target; lands, abilities and "put onto the battlefield" pieces don't use the stack, and a
  line with such a route keeps its odds. Countering one copy means they need a second copy of that piece.
  A soft counter ("unless its controller pays {N}") delays the line one turn at most.

- **Pitch costs** (Force of Will, Solitude: exile a blue / white card from your hand): the free way needs
  another matching card in hand. `pitch_odds` is a hypergeometric over the deck's other matching copies
  (the copy cast excluded, its other copies count when they match) with the hand of turn T: the cards seen
  but the answer, minus `spent_by(T)` cast before. A deck with few matching cards rarely casts it free.

Every family replays the opponent's lines on the sampled library orders of their `UnionOdds` (common
random numbers), so a drop is a difference of the same samples, then weights it by my odds of holding the
answer in time.

**Land engines** (`land_play`): a deck with extra land drops, lands put from hand or digs for lands has a
trace per library order. Their lines survive an answer when either the one-land-a-turn play or the engine
play still assembles them (a destroyed land costs the engine play one land in play); my answers are ready
when drawn or dug (`availability`), my attack taxes count the copies drawn or dug, and a utility land of
mine is noted when the extra drops leave room for it without costing the plan its land drop.
"""

from __future__ import annotations

import itertools
import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import comb
from typing import TYPE_CHECKING, Any

from .castability import spent_by
from .cuts import (
    DENY,
    PERMANENT_TYPES,
    Target,
    _candidates_where,
    _decisions,
    _walk,
    answers_of,
    from_their_hand,
    matches,
    targets_of,
)
from .lethal import EARLY_TURNS, MID_TURN
from .line_odds import (
    ZERO,
    Alternative,
    Cost,
    Group,
    LineModel,
    add_costs,
    cost_key,
    cost_total,
    exact_curve,
    seen_cards,
)
from .line_sim import ConditionLine

if TYPE_CHECKING:
    from .matchup_report import Side

DENIAL_TURN = 2
"""The turn the first land is destroyed ("losing one on T2")."""
NON_COMBAT = {"deathTrigger", "fling", "powerToCards", "pumpToDamage"}
"""Line families whose damage is not combat damage (an attack tax does nothing to them)."""
NOT_CAST = {"inHand", "pitch", "land", "supportLand", "copy"}
"""Group roles whose card is not cast as a spell in the line (held, exiled, played as a land)."""
MAX_TAX = 3


# -- reading the IR -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Denial:
    card: str
    where: Any
    replacement: Any = None
    """The filter of the land its controller may fetch back (Ghost Quarter: a basic), or None."""
    free: bool = True
    """Activated with no mana (a land that sacrifices itself)."""


@dataclass(frozen=True)
class Tax:
    card: str
    where: Any


def _mentions(where: Any, value: str) -> bool:
    return f'"{value}"' in json.dumps(where)


def _is_target_controller(player: Any) -> bool:
    if not isinstance(player, Mapping):
        return False
    if player.get("kind") == "boundValue":
        return True
    obj = player.get("object") or {}
    return player.get("kind") == "controllerOf" and isinstance(obj, Mapping) and obj.get("kind") == "chosenTarget"


def _replacement(effects: Any) -> Any:
    """The library filter of a "its controller searches for a land and puts it onto the battlefield"."""
    chosen = None
    for node in _walk(effects):
        if node.get("kind") == "chooseCards":
            candidates = node.get("candidates") or {}
            zone = candidates.get("zone") or {}
            if zone.get("kind") == "library" and _is_target_controller(zone.get("player")):
                chosen = candidates.get("where")
        if node.get("kind") == "moveCards" and chosen is not None:
            to = node.get("to") or {}
            if to.get("kind") == "battlefield" and _is_target_controller(to.get("player")):
                return chosen
    return None


def _sacrifices_self(rule: Mapping[str, Any]) -> bool:
    return any(isinstance(c, Mapping) and c.get("kind") == "sacrificePermanent"
               and (c.get("permanent") or {}).get("kind") == "self" for c in rule.get("costs") or [])


def _pays_mana(rule: Mapping[str, Any]) -> bool:
    return any(isinstance(c, Mapping) and c.get("kind") == "payMana" for c in rule.get("costs") or [])


def denials_of(card: Mapping[str, Any]) -> list[Denial]:
    """Targeted destroy/exile effects whose filter names lands."""
    found = []
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping):
            continue
        decisions = _decisions(rule)
        for effect in _walk(rule.get("effects") or []):
            if effect.get("kind") not in {"destroyPermanent", "exile", "exilePermanent"}:
                continue
            targeted, where = _candidates_where(effect.get("permanent") or effect.get("object"), decisions)
            if targeted and _mentions(where, "Land"):
                found.append(Denial(str(card["name"]), where, _replacement(rule.get("effects")),
                                    free=not _pays_mana(rule) and rule.get("kind") != "spellAbility"))
                break
    return found


def taxes_of(card: Mapping[str, Any]) -> list[Tax]:
    """Repeatable effects on an attacking creature that stop its combat damage without killing it."""
    types = set(str(card.get("typeLine") or "").split("—")[0].split())
    if not types & set(PERMANENT_TYPES):
        return []
    found = []
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") not in {"activatedAbility", "triggeredAbility"}:
            continue
        if _sacrifices_self(rule):
            continue
        decisions = _decisions(rule)
        for effect in _walk(rule.get("effects") or []):
            kind = effect.get("kind")
            if kind == "preventDamage" and (effect.get("recipientAlsoSource") or effect.get("combatOnly")):
                ref = effect.get("recipient")
            elif kind == "removeFromCombat":
                ref = effect.get("permanent") or effect.get("object")
            else:
                continue
            targeted, where = _candidates_where(ref, decisions)
            if targeted and _mentions(where, "isAttacking"):
                found.append(Tax(str(card["name"]), where))
                break
    return found


def land_matches(where: Any, card: Mapping[str, Any]) -> bool:
    """A land card against a land filter (types, supertypes and subtypes from its type line)."""
    if not isinstance(where, Mapping):
        return True
    type_line = str(card.get("typeLine") or "")
    head, _, tail = type_line.partition("—")
    kind = where.get("kind")
    if kind == "and":
        return all(land_matches(w, card) for w in where.get("operands") or [])
    if kind == "or":
        return any(land_matches(w, card) for w in where.get("operands") or [])
    if kind == "not":
        return not land_matches(where.get("operand"), card)
    if kind in {"cardTypeContains", "typeLineContains"}:
        return str(where.get("value")) in (head if kind == "cardTypeContains" else type_line)
    if kind == "subtypeContains":
        return str(where.get("value")) in tail.split()
    return True


# -- replaying the opponent's lines ------------------------------------------------------------------


def _minus(counts: Counter[str], cards: Iterable[str]) -> Counter[str]:
    out = Counter(counts)
    out.subtract(cards)
    return +out


def _plus(counts: Counter[str], cards: Iterable[str]) -> Counter[str]:
    out = Counter(counts)
    out.update(cards)
    return out


def _blank_first(order: Sequence[str], cards: Iterable[str], swap: Sequence[str] = ()) -> list[str]:
    out = list(order)
    for i, card in enumerate(cards):
        if card in out:
            out[out.index(card)] = swap[i] if i < len(swap) else "(blank)"
    return out


def _class_counts(model: LineModel, cards: Mapping[str, int], minus: Sequence[str], plus: Sequence[str]) -> list[int]:
    """`model.counts_of(cards - minus + plus)` without building the counters (`-` stops at zero per card)."""
    counts = model.counts_of(cards)
    removed: Counter[str] = Counter()
    for card in minus:
        if cards.get(card, 0) > removed[card]:
            removed[card] += 1
            k = model.class_of.get(card)
            if k is not None:
                counts[k] -= 1
    for card in plus:
        k = model.class_of.get(card)
        if k is not None:
            counts[k] += 1
    return counts


def curve_of(turns: Sequence[int | None], horizon: int) -> list[float]:
    if not turns:
        return [0.0] * horizon
    return [round(sum(1 for t in turns if t is not None and t <= h) / len(turns), 4) for h in range(1, horizon + 1)]


class Replay:
    """The opponent's lines on their sampled library orders, with a changed predicate."""

    def __init__(self, side: Side) -> None:
        from .matchup_report import blanked

        self.side = side
        odds = side.odds
        self.lines = odds.lines
        self.orders = odds.orders
        self.horizon = odds.horizon
        self.play = side.search.on_the_play
        self.base_turns = odds.turns
        self.base = odds.base
        self.base_online = odds.online
        deck = blanked(side.search.deck, ())
        self.conditions = {i: ConditionLine(side.search.graph, side.search.side, deck, line.groups, line.condition,
                                            line.goal[0]) for i, line in enumerate(self.lines) if line.condition}
        self.seen: list[list[tuple[Counter[str], Counter[str]]]] = []
        for order in self.orders:
            rows = []
            for turn in range(1, self.horizon + 1):
                n = seen_cards(turn, self.play)
                rows.append((Counter(order[:n - 1]), Counter(order[:n])))
            self.seen.append(rows)
        engine = side.search.land_engine()
        self.engine = engine if engine.active else None
        self.traces = [engine.trace(order) for order in self.orders] if self.engine else []

    def possible(self, model: LineModel, turn: int, prev: Counter[str], new: Counter[str]) -> bool:
        if turn < 1:
            return False
        return model.possible(turn, model.capped(model.counts_of(prev)), model.capped(model.counts_of(new)))

    def engine_possible(self, o: int, model: LineModel, turn: int, minus: Iterable[str] = (),
                        plus: Iterable[str] = (), lost: int = 0) -> bool:
        """The line on turn `turn` of order `o`'s land-engine trace, `minus` cards gone (`plus` back) and
        `lost` lands fewer in play."""
        if self.engine is None or turn < 1 or turn > len(self.traces[o].caps):
            return False
        trace = self.traces[o]
        minus, plus = list(minus), list(plus)
        new = _class_counts(model, trace.visible[turn - 1], minus, plus)
        prev = _class_counts(model, trace.visible[turn - 2], minus, plus) if turn > 1 else [0] * len(model.classes)
        caps = (max(0, trace.caps[turn - 2] - lost) if turn > 1 else 0, max(0, trace.caps[turn - 1] - lost))
        return model.possible(turn, model.capped(prev), model.capped(new), caps)

    def condition_by(self, i: int, order: Sequence[str], turn: int) -> bool:
        if self.engine is not None:
            trace = self.engine.trace(order, temporary=True)
            first = self.engine.names_first(trace, self.lines[i].goal[0], self.horizon)
        else:
            first = self.conditions[i].first_turn(order, self.horizon, self.play, 7)
        return first is not None and first <= turn

    def union(self, first: Callable[[int, int], int | None], lines: Iterable[int] | None = None) -> list[int | None]:
        """Per order, the turn their cumulative clock kills (`lethal.Clock`) with the changed online turns:
        `first(order index, line index)` for the changed lines, the base turn for the others."""
        return self.union_online(first, lines)[0]

    def union_online(self, first: Callable[[int, int], int | None],
                     lines: Iterable[int] | None = None) -> tuple[list[int | None], list[int | None]]:
        """`union`, and per order the first turn their plan is online (some line assembled)."""
        changed = set(range(len(self.lines)) if lines is None else lines)
        clock = self.side.odds.clock
        out = []
        online = []
        for o, row in enumerate(self.base_turns):
            turns = [first(o, i) if i in changed else row[i] for i in range(len(self.lines))]
            if turns == list(row):
                out.append(self.side.odds.lethal_turns[o])
            else:
                out.append(clock.lethal(turns, self.orders[o]).turn)
            online.append(min((t for t in turns if t is not None), default=None))
        return out, online


def at_least(copies: int, size: int, seen: int, n: int = 1) -> float:
    """P(at least `n` of `copies` among `seen` cards of a `size` deck)."""
    if copies < n or size <= 0:
        return 0.0
    seen = min(seen, size)
    miss = sum(comb(copies, k) * comb(size - copies, seen - k) for k in range(n))
    return 1.0 - miss / comb(size, seen)


def exactly(copies: int, size: int, seen: int, n: int) -> float:
    seen = min(seen, size)
    if n > copies or n > seen:
        return 0.0
    return comb(copies, n) * comb(size - copies, seen - n) / comb(size, seen)


def mine_seen(turn: int) -> int:
    """Cards I have seen at the opponent's turn `turn`: 7 + (turn - 1), on the play or on the draw."""
    return 6 + turn


def _pts(p: float) -> str:
    return f"{max(0, round(p * 100))} pt{'s' if round(p * 100) != 1 else ''}"


def _pct(p: float) -> str:
    return f"{round(p * 100)}%"


def _at(curve: Sequence[float], turn: int) -> float:
    return curve[min(turn, len(curve)) - 1] if curve else 0.0


@dataclass
class Result:
    kind: str
    curve: list[float]
    """The opponent's P(any line by T) with my copies of the answer, weighted by my odds of having it."""
    text: str
    base: list[float]
    pieces: dict[int, list[str]] = field(default_factory=dict)
    """Counter: the pieces it can counter, by line index."""
    early: list[float] | None = None
    """Their P(plan online by T) with the answer (same weighting as `curve`); None when it does not delay
    their lines (an attack tax only slows their damage)."""
    early_base: list[float] | None = None

    def drops(self) -> tuple[float, float]:
        """Points of their P(dead by MID_TURN) and P(dead by the horizon) removed."""
        return (round(max(0.0, _at(self.base, MID_TURN) - _at(self.curve, MID_TURN)), 4),
                round(max(0.0, self.base[-1] - self.curve[-1]), 4) if self.base else 0.0)

    def early_drops(self) -> list[float] | None:
        """Points of their P(plan online by T) removed, for T in `EARLY_TURNS`."""
        if self.early is None or self.early_base is None:
            return None
        return [round(max(0.0, _at(self.early_base, t) - _at(self.early, t)), 4) for t in EARLY_TURNS]

    def as_dict(self) -> dict[str, Any]:
        """`value`: their win chance removed (the most of by T6 and by T10); `dropEarly`: their early plan."""
        return {"kind": self.kind, "value": max(self.drops()), "dropEarly": self.early_drops(), "text": self.text}


def _mix(base: Sequence[float], curves: Sequence[tuple[Sequence[float], Sequence[float]]]) -> list[float]:
    """base - sum of weight(T) x (previous curve - curve) for successive curves (one copy, two copies...)."""
    out = list(base)
    prev = list(base)
    for weights, curve in curves:
        out = [o - w * (p - c) for o, w, p, c in zip(out, weights, prev, curve, strict=True)]
        prev = list(curve)
    return [round(max(0.0, v), 4) for v in out]


# -- denial -----------------------------------------------------------------------------------------------


def denial_value(replay: Replay, denial: Denial, copies: int, my_size: int, ready: Sequence[float]) -> Result:
    """`ready`: P(I can use it during their turn T) (`availability`)."""
    side = replay.side
    deck = side.search.deck
    lands = {name: card for name, card in deck.cards.items() if name in deck.lands}
    targets = {name for name, card in lands.items() if land_matches(denial.where, card)}
    basics = {name for name, card in lands.items() if denial.replacement is not None and land_matches(denial.replacement, card)}
    k = DENIAL_TURN if denial.free else max(DENIAL_TURN, first_ready(ready) or replay.horizon)
    land_total = sum(deck.copies[n] for n in lands)
    target_copies = sum(deck.copies[n] for n in targets)
    basic_copies = sum(deck.copies[n] for n in basics)

    def first(d: int) -> Callable[[int, int], int | None]:
        def go(o: int, i: int) -> int | None:
            line = replay.lines[i]
            for turn in range(1, replay.horizon + 1):
                n = min(d, max(0, turn - k + 1))
                prev, new = replay.seen[o][turn - 1]
                hit = [c for c in sorted(new) if c in targets]
                if n == 0 or not hit:
                    base = replay.base_turns[o][i]
                    ok = base is not None and base <= turn
                else:
                    ok = all(survives(o, i, line.model, turn, prev, new, combo)
                             for combo in _combos(hit, new, n))
                if ok:
                    return turn
            return None
        return go

    def survives(o: int, i: int, model: LineModel, turn: int, prev: Counter[str], new: Counter[str],
                 combo: tuple[str, ...]) -> bool:
        for fetched in _fetches(basics, deck.copies, new, len(combo)):
            lost = len(combo) - len(fetched)
            if i in replay.conditions:
                order = _blank_first(replay.orders[o], combo, fetched)
                if replay.condition_by(i, order, turn):
                    return True
                continue
            p2, n2 = _plus(_minus(prev, combo), fetched), _plus(_minus(new, combo), fetched)
            if replay.possible(model, turn - lost, p2, n2):
                return True
            if replay.engine_possible(o, model, turn, combo, fetched, lost):
                return True
        return False

    curves = []
    early_curves = []
    lethal1, online1 = replay.union_online(first(1))
    one, early1 = curve_of(lethal1, replay.horizon), curve_of(online1, replay.horizon)
    p1 = [_at(ready, k) if t >= k else 0.0 for t in range(1, replay.horizon + 1)]
    curves.append((p1, one))
    early_curves.append((p1, early1))
    two = early2 = None
    if copies >= 2:
        lethal2, online2 = replay.union_online(first(2))
        two, early2 = curve_of(lethal2, replay.horizon), curve_of(online2, replay.horizon)
        held = at_least(copies, my_size, mine_seen(k + 1))
        usable = _at(ready, k + 1) / held if held else 0.0
        p2 = [at_least(copies, my_size, mine_seen(k + 1), 2) * usable if t >= k + 1 else 0.0
              for t in range(1, replay.horizon + 1)]
        curves.append((p2, two))
        early_curves.append((p2, early2))
    base_early = curve_of(replay.base_online, replay.horizon)
    result = Result("denial", _mix(replay.base, curves), "", replay.base,
                    early=_mix(base_early, early_curves), early_base=base_early)
    available = at_least(target_copies, deck.size, seen_cards(k, replay.play))
    by = EARLY_TURNS[-1]
    parts = [f"{target_copies} of their {land_total} lands are legal targets"
             f" ({_pct(available)} they have one by T{k})"]
    loss = (f"losing one on T{k} drops their plan by T{by} by {_pts(_at(base_early, by) - _at(early1, by))}"
            f" and their P(lethal) by T{replay.horizon} by {_pts(replay.base[-1] - one[-1])}")
    if two is not None and early2 is not None:
        loss += (f" (two: {_pts(_at(base_early, by) - _at(early2, by))}"
                 f" / {_pts(replay.base[-1] - two[-1])})")
    parts.append(loss)
    if denial.replacement is not None:
        parts.append(f"they fetch a basic back ({basic_copies} in their deck): mostly deck thinning" if basic_copies
                     else "they have no basic to fetch back: real denial")
    result.text = "land denial: " + "; ".join(parts)
    return result


def _fetches(basics: set[str], copies: Mapping[str, int], new: Counter[str], n: int) -> list[tuple[str, ...]]:
    """The lands they can fetch back for `n` destroyed ones (as many as their library still holds)."""
    left = {b: copies[b] - new[b] for b in basics if copies[b] - new[b] > 0}
    for size in range(min(n, sum(left.values())), 0, -1):
        found = [f for f in itertools.combinations_with_replacement(sorted(left), size)
                 if all(Counter(f)[b] <= left[b] for b in set(f))]
        if found:
            return found
    return [()]


def _combos(hit: Sequence[str], new: Counter[str], n: int) -> list[tuple[str, ...]]:
    total = sum(new[c] for c in hit)
    size = min(n, total)
    return [combo for combo in itertools.combinations_with_replacement(hit, size)
            if all(Counter(combo)[c] <= new[c] for c in set(combo))]


# -- attack tax --------------------------------------------------------------------------------------------


def _creature_targets(side: Side, name: str) -> list[Target]:
    card = side.cards.get(name)
    if card is None:
        return []
    return [t for t in targets_of(card) if "Creature" in t.types]


def _repeats_tokens(card: Mapping[str, Any]) -> bool:
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        for node in _walk(rule.get("effects") or []):
            token = node.get("token")
            if node.get("kind") == "createTokens" and isinstance(token, Mapping) \
                    and "Legendary" not in (token.get("supertypes") or []) and "Creature" in (token.get("types") or []):
                return True
    return False


def _legendary_threat(card: Mapping[str, Any]) -> bool:
    if "Legendary" in str(card.get("typeLine") or "") and "Creature" in str(card.get("typeLine") or ""):
        return True
    tokens = [n.get("token") for n in _walk(card.get("rules") or []) if n.get("kind") == "createTokens"]
    return bool(tokens) and all(isinstance(t, Mapping) and "Legendary" in (t.get("supertypes") or []) for t in tokens)


def copies_in_play(mine: Side, card: str, top: int, horizon: int) -> list[list[float]] | None:
    """With my land engines: per their turn T, P(n copies of `card` drawn or dug by then), n = 0..top (top:
    `top` or more), over my sampled orders; None without engines."""
    engine = mine.search.land_engine()
    if not engine.active:
        return None
    play = mine.search.on_the_play
    out = []
    orders = mine.odds.orders
    traces = [engine.trace(order) for order in orders]
    for t in range(1, horizon + 1):
        mine_turn = t if play else t - 1
        counts = [0.0] * (top + 1)
        for order, trace in zip(orders, traces, strict=True):
            natural = order[:mine_seen(t)].count(card)
            dug = trace.after[mine_turn - 1][card] if 1 <= mine_turn <= len(trace.after) else 0
            counts[min(top, max(natural, dug))] += 1
        out.append([c / max(1, len(orders)) for c in counts])
    return out


def tax_value(replay: Replay, tax: Tax, copies: int, my_size: int, mine: Side | None = None,
              card: str | None = None) -> Result:
    """`mine`, `card`: my side and the tax card, for my land engines (more copies dug)."""
    side = replay.side
    taxed: dict[int, list[str]] = {}
    neutralised: set[str] = set()
    shielded: set[str] = set()
    for i, line in enumerate(replay.lines):
        if line.family in NON_COMBAT:
            continue
        goals = []
        for goal in line.goal:
            creatures = _creature_targets(side, goal)
            if not creatures:
                continue
            ok = [t for t in creatures if not (t.keywords & DENY) and matches(tax.where, t)]
            if ok:
                goals.append(goal)
                neutralised |= {t.describe() for t in ok
                                if "indestructible" in t.keywords or (t.toughness or 0) >= 10}
            else:
                shielded |= {t.describe() for t in creatures}
        if goals:
            taxed[i] = goals

    def taxed_union(n: int) -> list[float]:
        """Their lethal turns with `n` of my taxes in play from turn 1 (`lethal.Defense`: each neutralises
        their biggest attacker it can target)."""
        from .lethal import Defense

        clock = side.odds.clock
        turns = []
        for o, row in enumerate(replay.base_turns):
            defense = Defense(taxes=[(0, tax.where)] * n, me_on_the_play=side.search.on_the_play, seed=o)
            turns.append(clock.lethal(row, replay.orders[o], defense=defense).turn)
        return curve_of(turns, replay.horizon)

    top = min(copies, MAX_TAX)
    by_n = {n: taxed_union(n) for n in range(1, top + 1)} if taxed else {}
    dug = copies_in_play(mine, card, top, replay.horizon) if mine is not None and card else None
    curve = []
    for t in range(1, replay.horizon + 1):
        seen = mine_seen(t)
        if dug is not None:
            probs = dug[t - 1]
        else:
            probs = [0.0] + [exactly(copies, my_size, seen, n) + (at_least(copies, my_size, seen, top + 1) if n == top else 0.0)
                             for n in range(1, top + 1)]
            probs[0] = 1.0 - sum(probs[1:])
        value = probs[0] * replay.base[t - 1]
        for n in range(1, top + 1):
            value += probs[n] * by_n[n][t - 1] if by_n else probs[n] * replay.base[t - 1]
        curve.append(round(value, 4))
    result = Result("tax", curve, "", replay.base)
    if not taxed:
        result.text = "attack tax: none of their lines wins by attacking with a creature it can target" + (
            f" ({', '.join(sorted(shielded))} can't be targeted)" if shielded else "")
        return result
    one = by_n[1]
    parts = [f"attack tax: one in play neutralises their biggest attacker each turn — P(lethal by T{MID_TURN})"
             f" {_pct(_at(replay.base, MID_TURN))} → {_pct(_at(one, MID_TURN))}, by T{replay.horizon}"
             f" {_pct(replay.base[-1])} → {_pct(one[-1])}"]
    if 2 in by_n:
        parts.append(f"with two: {_pct(_at(by_n[2], MID_TURN))} by T{MID_TURN}")
    if neutralised:
        parts.append(f"neutralises {', '.join(sorted(neutralised))} without killing it")
    if shielded:
        parts.append(f"can't target {', '.join(sorted(shielded))}")
    result.text = "; ".join(parts)
    return result


# -- counters -------------------------------------------------------------------------------------------------


def _counterable(side: Side, name: str, where: Any) -> bool:
    card = side.cards.get(name)
    if card is None:
        return False
    own = targets_of(card)[0]
    return own.spell and not own.token and not own.uncounterable and matches(where, own)


def counter_value(replay: Replay, where: Any, soft: int, ready: Sequence[float]) -> Result:
    """`ready`: P(I can cast it during their turn T), with its mana or alternative cost (`availability`)."""
    side = replay.side
    stack: dict[int, list[tuple[str, ...]]] = {}
    free_lines: list[str] = []
    for i, line in enumerate(replay.lines):
        groups = []
        for group in line.groups:
            cast = group.role not in NOT_CAST or (group.role == "inHand" and line.family == "permission")
            if cast and all(_counterable(side, c, where) for c in group.cards()):
                groups.append(group.cards())
        if groups:
            stack[i] = groups
        else:
            free_lines.append(side.plans[i]["label"])

    def first(o: int, i: int) -> int | None:
        line = replay.lines[i]
        base = replay.base_turns[o][i]
        for turn in range(1, replay.horizon + 1):
            if base is None or base > turn:
                continue
            if soft and turn >= base + 1:
                return turn
            prev, new = replay.seen[o][turn - 1]
            ok = True
            for group in stack[i]:
                if not any(_survives(replay, o, i, line.model, turn, prev, new, a) for a in group if new[a] > 0):
                    ok = False
                    break
            if ok:
                return turn
        return None

    countered, delayed = replay.union_online(first, stack)
    hits = []
    for o, row in enumerate(replay.base_turns):
        u0 = min((t for t in row if t is not None), default=None)
        hits.append((u0, countered[o], delayed[o]))
    curve = []
    early = []
    for t in range(1, replay.horizon + 1):
        total = online = 0.0
        for u0, u1, d1 in hits:
            if u0 is None or u0 > t:
                continue
            w = _at(ready, u0)
            total += (1 - w) + w * (1.0 if u1 is not None and u1 <= t else 0.0)
            online += (1 - w) + w * (1.0 if d1 is not None and d1 <= t else 0.0)
        curve.append(round(total / len(hits), 4) if hits else 0.0)
        early.append(round(online / len(hits), 4) if hits else 0.0)
    base_early = curve_of(replay.base_online, replay.horizon)
    result = Result("counter", curve, "", replay.base,
                    {i: sorted({c for g in groups for c in g}) for i, groups in stack.items()},
                    early=early, early_base=base_early)
    full = curve_of(countered, replay.horizon)
    if stack:
        pieces = sorted({c for groups in stack.values() for g in groups for c in g})
        listed = ", ".join(pieces[:3]) + (f" and {len(pieces) - 3} more" if len(pieces) > 3 else "")
        by = EARLY_TURNS[-1]
        text = (f"counters {listed} in {len(stack)} of their {len(replay.lines)} lines — held in time, their"
                f" plan by T{by} {_pct(_at(base_early, by))} → {_pct(_at(curve_of(delayed, replay.horizon), by))},"
                f" their P(lethal by T{replay.horizon}) {_pct(replay.base[-1])} → {_pct(full[-1])}")
    else:
        text = "counters nothing their lines cast"
    parts = [text]
    if soft:
        parts.append(f"soft: they can pay {{{soft}}} (counted as a one-turn delay)")
    for label in free_lines[:2]:
        parts.append(f"can't stop {label}: lands, abilities and cards put onto the battlefield don't use the stack")
    result.text = "; ".join(parts)
    return result


def _survives(replay: Replay, o: int, i: int, model: LineModel, turn: int, prev: Counter[str], new: Counter[str],
              lost: str) -> bool:
    if i in replay.conditions:
        return replay.condition_by(i, _blank_first(replay.orders[o], [lost]), turn)
    return replay.possible(model, turn, _minus(prev, [lost]), _minus(new, [lost])) \
        or replay.engine_possible(o, model, turn, [lost])


def counters_of(card: Mapping[str, Any]) -> list[Any]:
    """The `where` of each counter effect of a card."""
    return [a.where for a in answers_of(card) if a.effect == "counter"]


# -- timing: when can I use the answer ------------------------------------------------------------------------

INTERACTING = {"dealDamage", "destroyPermanent", "exile", "exileCard", "exilePermanent", "modifyPowerToughness", "returnPermanentToOwnersHand",
               "returnToOwnersHand", "counterSpell", "counterStackObject", "preventDamage", "removeFromCombat"}


@dataclass(frozen=True)
class Use:
    """How an answer is used, from the IR of the rule that holds it and the card's cast profile."""

    card: str
    mana: Cost
    """The cheapest way: a free alternative cost when it has one (Force of Will: 0 mana)."""
    cards: float
    """Cards I spend: the answer itself (none when a permanent stays and repeats it), plus a pitched card."""
    alternatives: tuple[Alternative, ...]
    land: bool = False
    """The answer is a land in play (Wasteland, Karakas): it takes a land drop."""
    from_hand: bool = False
    """Activated from hand by discarding it (channel): that copy is no mana source."""
    pitch: Any = None
    """The filter of the card its free alternative cost exiles from hand (Force of Will: a blue card)."""

    @property
    def mana_total(self) -> int:
        return cost_total(self.mana)


def _rule_of(card: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for rule in card.get("rules") or []:
        if isinstance(rule, Mapping) and any(e.get("kind") in INTERACTING or from_their_hand(e)
                                             for e in _walk(rule.get("effects") or [])):
            return rule
    return None


def _activation(rule: Mapping[str, Any]) -> Cost:
    from .cast_profile import parse_cost

    total: Cost = ZERO
    for cost in rule.get("costs") or []:
        if isinstance(cost, Mapping) and cost.get("kind") == "payMana":
            total = add_costs([total, cost_key(parse_cost(cost.get("manaCost")))])
    return total


def use_of(card: Mapping[str, Any], profile: Mapping[str, Any]) -> Use | None:
    """The mana, cards and route of the card's interacting rule."""
    rule = _rule_of(card)
    if rule is None:
        return None
    name = str(card["name"])
    own = cost_key(profile.get("cost"))
    kind = rule.get("kind")
    if kind == "activatedAbility":
        activation = _activation(rule)
        costs = [c for c in rule.get("costs") or [] if isinstance(c, Mapping)]
        spends = any(c.get("kind") in {"discardCard", "sacrificePermanent"} for c in costs)
        if rule.get("activationZone") == "hand":
            return Use(name, activation, 1.0, (Alternative(name, activation),), from_hand=True)
        if profile.get("isLand"):
            return Use(name, activation, 1.0 if spends else 0.0, (Alternative(name, activation),), land=True)
        total = add_costs([own, activation])
        return Use(name, total, 1.0 if spends else 0.0, (Alternative(name, own, activation),))
    alternatives = [Alternative(name, own)]
    best, cards, pitch = own, 1.0, None
    for alt in profile.get("alternativeCosts") or []:
        mana = cost_key(alt.get("mana"))
        if cost_total(mana) == 0:
            best, cards = ZERO, 1.0 + (1.0 if alt.get("exileFromHand") else 0.0)
            if alt.get("exileFromHand"):
                pitch = alt["exileFromHand"]  # free only with another card to exile: see `availability`
            else:
                alternatives.append(Alternative(name, ZERO))
    if kind == "triggeredAbility" and profile.get("permanent") and cards == 1.0:
        cards = 0.0  # an enter trigger: the body stays
    return Use(name, best, cards, tuple(alternatives), pitch=pitch)


def pitch_fodder(cards: Mapping[str, Mapping[str, Any]], name: str, where: Any) -> int:
    """Copies the pitch cost of `name` can exile: every matching card of the deck but the copy being cast
    (its other copies count when they match: a blue Force of Will pitches another one)."""
    from .cast_profile import matches as card_matches

    total = sum(int(card.get("copies", 1)) for card in cards.values() if card_matches(card, where))
    own = cards.get(name)
    return max(0, total - (1 if own is not None and card_matches(own, where) else 0))


def pitch_odds(fodder: int, size: int, turn: int, on_the_play: bool) -> float:
    """P(another card the pitch cost accepts is in my hand on my turn `turn`), the pitch spell in hand.

    The hand besides it: the other cards seen by then (`seen_cards - 1`) minus the `spent_by(turn)` cast
    before (one a turn from T2, any of them): a hypergeometric over the `fodder` copies left in the
    `size - 1` other cards of the deck. Turn 0 is the opening hand on the draw (their turn 1)."""
    hand = seen_cards(turn, on_the_play) - 1 - spent_by(turn)
    return at_least(fodder, size - 1, max(0, hand))


def describe_filter(where: Any) -> str:
    """"blue", "red creature"...: the words of a card filter, for the reasons."""
    if not isinstance(where, Mapping):
        return ""
    kind = where.get("kind")
    if kind == "and":
        return " ".join(w for w in (describe_filter(o) for o in where.get("operands") or []) if w)
    if kind == "or":
        return " or ".join(w for w in (describe_filter(o) for o in where.get("operands") or []) if w)
    if kind == "not":
        inner = describe_filter(where.get("operand"))
        return f"non-{inner}" if inner else ""
    if kind in {"colorContains", "cardTypeContains", "subtypeContains"}:
        return str(where.get("value") or "").lower()
    return "" if kind == "any" else "matching"


def pitch_note(side: Side, use: Use, turn: int) -> str | None:
    """"Force of Will: 18 other blue cards, pitch available 93% of the time by T2" (their turn `turn`)."""
    if use.pitch is None:
        return None
    deck = side.search.deck
    play = side.search.on_the_play
    fodder = pitch_fodder(side.cards, use.card, use.pitch)
    p = pitch_odds(fodder, deck.size, turn if play else turn - 1, play)
    words = describe_filter(use.pitch)
    return (f"{use.card}: {fodder} other {words + ' ' if words else ''}card{'' if fodder == 1 else 's'},"
            f" pitch available {_pct(p)} of the time by T{turn}")


def availability(side: Side, use: Use, horizon: int) -> list[float]:
    """P(I can use the answer during the opponent's turn T), T = 1..horizon: drawn, and its mana paid.

    Their turn T comes after my turn T on the play, after my turn T - 1 on the draw. A pitch cost adds
    P(drawn, not castable with mana) x P(another matching card in hand) (`pitch_odds`, taken as
    independent of the mana); on the draw it is the only way on their turn 1."""
    from dataclasses import replace

    deck = side.search.deck
    play = side.search.on_the_play
    if use.from_hand:
        deck = replace(deck, lands={k: v for k, v in deck.lands.items() if k != use.card})

    engine = side.search.land_engine()

    def curve(alternatives: tuple[Alternative, ...]) -> list[float]:
        model = LineModel((Group("answer", use.card, alternatives, land=use.land),), deck, horizon)
        exact = exact_curve(model, horizon, on_the_play=play)
        if engine.active and not use.from_hand:
            # Drawn or dug, its mana from the lands the engine put in play: the engine's gain (`land_play`).
            return engine.curve(model, horizon, side.search.samples, exact=exact)
        return exact

    mine = curve(use.alternatives)
    if use.pitch is not None:
        fodder = pitch_fodder(side.cards, use.card, use.pitch)
        drawn = curve((Alternative(use.card, ZERO),))
        mine = [round(h + max(0.0, d - h) * pitch_odds(fodder, deck.size, t, play), 6)
                for t, (h, d) in enumerate(zip(mine, drawn, strict=True), start=1)]
    if play:
        return mine
    first = 0.0
    if use.pitch is not None:
        fodder = pitch_fodder(side.cards, use.card, use.pitch)
        first = round(at_least(deck.copies.get(use.card, 0), deck.size, 7) * pitch_odds(fodder, deck.size, 0, False), 6)
    return [first, *mine[:-1]]


def spare_drop(side: Side, card: str, turn: int) -> float | None:
    """With my land engines: P(this land drawn or dug by my turn `turn` with more lands in play than one a
    turn), i.e. playing it costs the plan no land drop; None without engines."""
    engine = side.search.land_engine()
    if not engine.active or card not in side.search.deck.lands:
        return None
    orders = engine.orders(side.search.samples)
    hits = 0
    for order in orders:
        trace = engine.trace(order)
        if trace.after[turn - 1][card] > 0 and trace.lands[turn - 1] >= turn + 1:
            hits += 1
    return round(hits / max(1, len(orders)), 4)


def first_ready(curve: Sequence[float], share: float = 0.5) -> int | None:
    """The first turn the answer is ready half of the times it will ever be (by the horizon)."""
    top = max(curve, default=0.0)
    return next((t for t, v in enumerate(curve, start=1) if top > 0 and v >= share * top), None)


# -- exchanges: cards and mana -------------------------------------------------------------------------------

EXCHANGE_WEIGHT = 0.1
"""A cut's value is scaled by 1 + 0.1 x (card delta + mana delta / 2), clamped to [0.5, 1.5]: an exchange up a
card and two mana is worth 20% more win chance removed; win chance stays the main metric."""
LOOK_SHARE = 0.5
"""A card chosen from cards looked at (Atraxa's ten) is counted half a card: not every choice hits."""


def _count(value: Any, default: float = 1.0) -> float:
    if isinstance(value, Mapping):
        if value.get("kind") == "integer":
            return float(value.get("value") or 0)
        if value.get("kind") == "minimum":
            known = [_count(v, 1e9) for v in value.get("operands") or []]
            return min(known) if known else default
        return default
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _controller(player: Any) -> bool:
    return isinstance(player, Mapping) and player.get("kind") == "controllerOf" \
        and (player.get("object") or {}).get("kind") == "self"


def banked(card: Mapping[str, Any]) -> float:
    """Cards of value the permanent already gave when it entered or was cast (draws, cards to hand, cards
    taken from me), minus the cards its leaving gives back to me: what a removal can no longer take away."""
    value = 0.0
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        events = [e for e in event.get("events") or [event] if isinstance(e, Mapping)]
        own = [e for e in events if (e.get("object") or {}).get("kind") == "self"]
        entering = any(e.get("kind") in {"enterBattlefield", "spellCast", "cast"} for e in own)
        leaving = any(e.get("kind") in {"permanentLeftBattlefield", "leavesBattlefield", "dies"} for e in own)
        if not (entering or leaving):
            continue
        choices = {str(n.get("id")): n for n in _walk(rule.get("effects") or []) if n.get("kind") == "chooseCards"}
        gained = 0.0
        for node in _walk(rule.get("effects") or []):
            kind = node.get("kind")
            if kind == "drawCards":
                n = _count(node.get("count"))
                gained += n if _controller(node.get("player")) or node.get("player") is None else -n
            elif kind == "moveCards":
                to = node.get("to") or {}
                source = choices.get(str((node.get("cards") or {}).get("decisionId")))
                if source is None:
                    continue
                n = _count(source.get("maximum") or source.get("count"))
                if to.get("kind") == "hand" and _controller(to.get("player")):
                    gained += n * (LOOK_SHARE if source.get("from") else 1.0)
                elif to.get("kind") in {"exile", "graveyard"} and source.get("from"):
                    gained += n  # cards taken from my hand (Thought-Knot Seer)
        value += gained if entering else -max(0.0, -gained)
    return value


@dataclass
class Exchange:
    cards: float
    mana: float
    against: str

    def text(self) -> str:
        def signed(v: float, unit: str) -> str:
            v = round(v, 1)
            return f"{'+' if v > 0 else '−' if v < 0 else '±'}{abs(v):g} {unit}{'' if abs(v) == 1 else 's'}"
        return f"{signed(self.cards, 'card')}, {signed(self.mana, 'mana').replace('manas', 'mana')} vs {self.against}"

    def factor(self) -> float:
        return min(1.5, max(0.5, 1.0 + EXCHANGE_WEIGHT * (self.cards + self.mana / 2)))


def _group_cost(group: Group) -> int:
    return min((cost_total(a.cost) + cost_total(a.then) for a in group.alternatives), default=0)


def invested(side: Side, line_index: int, piece: str, effect: str) -> tuple[float, float]:
    """(cards, mana) the opponent loses when `effect` removes `piece` from the line.

    The line's goal (or the token it makes) takes with it the pieces the line spent on it: its spells and
    its own copy; permanents that stay (Torpor Orb, lands) don't count. Another piece is just itself. A
    bounce gives the card back; a counter takes the spell only. The value the piece banked on entering
    (`banked`) is no longer theirs to lose."""
    line = side.lines[line_index]
    groups = [g for g in line.groups if piece in g.cards()]
    if effect == "counter":
        return 1.0, float(min((_group_cost(g) for g in groups), default=0))
    if effect == "discard":  # taken from the hand: the card, no mana spent on it yet
        return 1.0, 0.0
    if piece in line.goal:
        spent = [g for g in line.groups if piece in g.cards() or _spent(side, g)]
    else:
        spent = groups
    cards = float(len(spent))
    mana = float(sum(_group_cost(g) for g in spent))
    if effect == "bounce":
        cards -= 1.0
    card = side.cards.get(piece) or {}
    return cards - banked(card), mana


def _spent(side: Side, group: Group) -> bool:
    """Every alternative of the group is a spell that is gone once cast (instant or sorcery)."""
    for name in group.cards():
        type_line = str((side.cards.get(name) or {}).get("typeLine") or "")
        if not ("Instant" in type_line or "Sorcery" in type_line):
            return False
    return group.role not in NOT_CAST


def exchange(use: Use, side: Side, line_index: int, piece: str, effect: str) -> Exchange:
    cards, mana = invested(side, line_index, piece, effect)
    label = side.plans[line_index]["label"]
    return Exchange(cards - use.cards, mana - use.mana_total, label)
