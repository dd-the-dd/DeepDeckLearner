"""Exact odds of a line: a multivariate hypergeometric over piece and mana classes.

A line needs piece groups (any one alternative of each: "a reanimation
spell" is Reanimate or Goryo's Vengeance) and mana on schedule. The deck is
split into classes: one per piece card, one per kind of land (the colours it
gives the line, tapped or not), one per kind of fast mana, and "other".

`exact_curve` computes P(line possible by turn T) by summing, over every
capped count vector of the cards seen by T, the multivariate hypergeometric
weight times a predicate. The weights come from a dynamic programme over the
classes, so the cost grows with the number of classes, not the deck size.
Lines with a setup turn (bin the creature on T-1, reanimate on T) also need
which card was the last one seen: by exchangeability it is uniform among
the n seen cards, so P(first n-1 = a, n-th = j) = P(n seen = a + e_j) * (a_j + 1) / n.

Land drops: with L lands seen by T, min(T, L) lands are in play (one drop a
turn, and at most one new card a turn), so the land count only depends on
the cards seen by T. Mana on turn T is the best set of min(T, L) seen lands
plus the fast mana seen (one-shots, rituals). `monte_carlo_curve` samples the
same predicate and is the cross-check.

The number of capped count vectors is the product of the classes' caps: a Legacy list (four-ofs, a
few kinds of land) stays in the tens of thousands, but a three-colour Commander singleton list splits
its lands into many kinds and reaches millions (and as many predicate calls). Past `MAX_STATES`
vectors `exact_curve` samples the same predicate instead (`monte_carlo_curve`, fixed seed).
"""

from __future__ import annotations

import itertools
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import comb
from typing import Any

from .castability import ANY, can_pay, fetch_colors

Cost = tuple[int, tuple[tuple[str, int], ...]]
ZERO: Cost = (0, ())
SEED = 20261211
MAX_STATES = 100_000
"""Most capped count vectors `exact_curve` enumerates; a larger line is sampled (`monte_carlo_curve`)."""
FALLBACK_SAMPLES = 4000
MAX_STAGED_WORK = 200_000
"""Count vectors times (classes + 1) above which a staged line's curve is sampled, not summed."""


class StateSpaceTooLarge(Exception):
    """The exact enumeration of a line would exceed `MAX_STATES` count vectors."""


def cost_key(cost: Mapping[str, Any] | None) -> Cost:
    if not cost:
        return ZERO
    return int(cost.get("generic", 0)), tuple(sorted((str(k), int(v)) for k, v in (cost.get("pips") or {}).items() if v))


def add_costs(costs: Iterable[Cost]) -> Cost:
    generic = 0
    pips: Counter[str] = Counter()
    for g, p in costs:
        generic += g
        pips.update(dict(p))
    return generic, tuple(sorted(pips.items()))


def cost_total(cost: Cost) -> int:
    return cost[0] + sum(n for _, n in cost[1])


def cost_text(cost: Cost) -> str:
    """`{2}{B}{B}`; zero is `{0}`."""
    if cost_total(cost) == 0:
        return "{0}"
    return (f"{{{cost[0]}}}" if cost[0] else "") + "".join(f"{{{c}}}" * n for c, n in cost[1])


def _as_dict(cost: Cost) -> dict[str, Any]:
    return {"generic": cost[0], "pips": dict(cost[1]), "total": cost_total(cost)}


@dataclass(frozen=True)
class Alternative:
    card: str
    cost: Cost = ZERO
    then: Cost = ZERO
    """Paid on the deploy turn when the group is set up earlier (an activation)."""


@dataclass(frozen=True)
class Group:
    """One piece of a line: any one of `alternatives` (and its cost)."""

    role: str
    label: str
    alternatives: tuple[Alternative, ...]
    phase: str = "deploy"
    """"setup": needed (and paid) on the turn before the deploy turn, or the same turn."""
    land: bool = False
    """The piece is a land that has to be played (it takes a land drop)."""
    delay: int = 0
    """Turns between deploying the line and its threat being a clock (stun counters it enters with)."""

    def cards(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(a.card for a in self.alternatives))


@dataclass
class DeckView:
    """What the odds need from a decklist: copies and the mana each card gives."""

    copies: dict[str, int]
    lands: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tapped: set[str] = field(default_factory=set)
    oneshot: dict[str, tuple[str, ...]] = field(default_factory=dict)
    rituals: set[str] = field(default_factory=set)
    cards: dict[str, Mapping[str, Any]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        return sum(self.copies.values())

    @classmethod
    def from_graph_cards(cls, cards: Sequence[Mapping[str, Any]]) -> DeckView:
        """`cards`: one side's `graph["cards"]` entries (name, copies, typeLine, profile)."""
        fetches = fetch_colors(cards)
        view = cls(copies={str(c["name"]): int(c.get("copies", 1)) for c in cards},
                   cards={str(c["name"]): c for c in cards})
        for card in cards:
            name, profile = str(card["name"]), card["profile"]
            mana = profile.get("mana") or {}
            if profile["isLand"]:
                view.lands[name] = (fetches[name] or "C",) if name in fetches else tuple(mana.get("units") or ())
                if mana.get("tapped"):
                    view.tapped.add(name)
            elif mana.get("kind") == "oneShot":
                view.oneshot[name] = tuple(ANY if u == "*" else u for u in mana.get("units") or ())
            elif mana.get("kind") == "ritual":
                view.rituals.add(name)
        return view


@dataclass(frozen=True)
class DrawClass:
    label: str
    cards: tuple[str, ...]
    copies: int
    cap: int
    land: tuple[str, ...] | None = None
    tapped: bool = False
    oneshot: tuple[str, ...] = ()
    ritual: bool = False
    piece: bool = False


def _restrict(unit: str, colors: set[str]) -> str:
    kept = "".join(c for c in unit if c in colors)
    return kept or "C"


class LineModel:
    """The classes and the predicate of one line, for one decklist."""

    def __init__(self, groups: Sequence[Group], deck: DeckView, horizon: int, *, mana: bool = True) -> None:
        """`mana=False`: only the pieces count (no mana classes, no setup turn)."""
        self.groups = tuple(groups)
        self.deck = deck
        self.horizon = horizon
        self.delay = max((g.delay for g in self.groups), default=0)
        """The line is online `delay` turns after it is possible: its curves are shifted by it."""
        self.staged = mana and any(g.phase == "setup" for g in self.groups)
        colors = {c for g in self.groups for a in g.alternatives for cost in (a.cost, a.then) for c, _ in cost[1]}
        # More sources of one kind than the line's whole mana never help: cap the counts there.
        need = max(1, sum(max(cost_total(a.cost) + cost_total(a.then) for a in g.alternatives) for g in self.groups))
        land_cap = min(horizon, need)
        fast_cap = min(3, need)
        ritual_cap = min(2, need)
        if deck.rituals:
            colors.add("B")
        uses: Counter[str] = Counter(card for g in self.groups for card in g.cards())
        classes: list[DrawClass] = []
        buckets: dict[tuple[Any, ...], list[str]] = defaultdict(list)
        for name, copies in deck.copies.items():
            land = tuple(sorted(_restrict(u, colors) for u in deck.lands[name])) if name in deck.lands else None
            oneshot = tuple(_restrict(u, colors) for u in deck.oneshot.get(name, ()))
            ritual = name in deck.rituals
            if not mana:
                if name in uses:
                    classes.append(DrawClass(name, (name,), copies, min(copies, uses[name]), piece=True))
                continue
            if name in uses and uses[name] == 1 and land is None and not oneshot and not ritual:
                # Interchangeable alternatives of one group (same cost) share a class.
                gi, alt = next((gi, a) for gi, g in enumerate(self.groups) for a in g.alternatives if a.card == name)
                buckets[("piece", gi, alt.cost, alt.then)].append(name)
            elif name in uses:
                cap = uses[name] + (land_cap if land is not None else 0) + (fast_cap if oneshot else 0) + (ritual_cap if ritual else 0)
                classes.append(DrawClass(name, (name,), copies, min(copies, cap), land, name in deck.tapped,
                                         oneshot, ritual, piece=True))
            elif land is not None:
                buckets[("land", land, name in deck.tapped)].append(name)
            elif oneshot:
                buckets[("oneshot", oneshot)].append(name)
            elif ritual:
                buckets[("ritual",)].append(name)
        for key, names in sorted(buckets.items(), key=lambda kv: str(kv[0])):
            copies = sum(deck.copies[n] for n in names)
            label = " / ".join(sorted(names))
            if key[0] == "piece":
                classes.append(DrawClass(label, tuple(names), copies, 1, piece=True))
            elif key[0] == "land":
                classes.append(DrawClass(label, tuple(names), copies, min(copies, land_cap), key[1], key[2]))
            elif key[0] == "oneshot":
                classes.append(DrawClass(label, tuple(names), copies, min(copies, fast_cap), oneshot=key[1]))
            else:
                classes.append(DrawClass(label, tuple(names), copies, min(copies, ritual_cap), ritual=True))
        self.classes = classes
        self._caps = tuple(c.cap for c in classes)
        self.class_of = {card: i for i, c in enumerate(classes) for card in c.cards}
        self.options = [
            [(self.class_of[a.card], a) for a in g.alternatives if a.card in self.class_of] for g in self.groups
        ]
        self.land_pieces = {
            i for i, c in enumerate(classes) if c.piece and any(g.land and c.cards[0] in g.cards() for g in self.groups)
        }
        self.ignore_mana = False
        self._memo: dict[tuple[Any, ...], bool] = {}
        self._staged_memo: dict[tuple[Any, ...], bool] = {}
        self._mana_memo: dict[tuple[Any, ...], tuple[list[list[str]], list[str], int]] = {}
        self._land_memo: dict[tuple[Any, ...], list[list[str]]] = {}

    def pieces_only(self) -> LineModel:
        """The same line with every cost waived: the odds of assembling the pieces."""
        free = LineModel(self.groups, self.deck, self.horizon, mana=False)
        free.ignore_mana = True
        return free

    # -- the predicate ---------------------------------------------------------------

    def possible(self, turn: int, prev: tuple[int, ...], new: tuple[int, ...],
                 lands: tuple[int, int] | None = None) -> bool:
        """`lands`: how many lands can be in play on turn - 1 and on turn (default: one drop a turn,
        `(turn - 1, turn)`); a land engine (extra drops, lands put from hand) raises them."""
        caps = lands if lands is not None else (turn - 1, turn)
        key = (caps[1], new)
        single = self._memo.get(key)
        if single is None:
            single = self._memo[key] = self._single(caps[1], new)
        if single or not self.staged or turn == 1:
            return single
        staged_key = (caps, prev, new)
        found = self._staged_memo.get(staged_key)
        if found is None:
            found = self._staged_memo[staged_key] = self._staged(caps, prev, new)
        return found

    def _choices(self, counts: tuple[int, ...], phases: set[str]) -> Iterable[tuple[tuple[int, Alternative], ...]]:
        pools = []
        for group, options in zip(self.groups, self.options, strict=True):
            if group.phase not in phases:
                continue
            held = list({(i, a.cost, a.then): (i, a) for i, a in options if counts[i] > 0}.values())
            if not held:
                return
            pools.append(held)
        for choice in itertools.product(*pools):
            used = Counter(i for i, _ in choice)
            if all(counts[i] >= n for i, n in used.items()):
                yield choice

    def _single(self, cap: int, counts: tuple[int, ...]) -> bool:
        for choice in self._choices(counts, {"setup", "deploy"}):
            if self.ignore_mana:
                return True
            used = Counter(i for i, _ in choice)
            cost = add_costs([a.cost for _, a in choice] + [a.then for _, a in choice])
            lands, oneshots, rituals = self._mana(counts, used, cap)
            if any(can_pay(_as_dict(cost), units + oneshots, rituals) for units in lands):
                return True
        return False

    def _staged(self, caps: tuple[int, int], prev: tuple[int, ...], new: tuple[int, ...]) -> bool:
        setups = list(self._choices(prev, {"setup"}))
        if not setups:
            return False
        deploys = list(self._choices(new, {"deploy"}))
        for setup, deploy in itertools.product(setups, deploys):
            used = Counter(i for i, _ in (*setup, *deploy))
            if any(new[i] < n for i, n in used.items()):
                continue
            if self.ignore_mana:
                return True
            first = add_costs(a.cost for _, a in setup)
            second = add_costs([a.cost for _, a in deploy] + [a.then for _, a in setup])
            if self._pays_both(caps, prev, new, used, first, second):
                return True
        return False

    def _pays_both(self, caps: tuple[int, int], prev: tuple[int, ...], new: tuple[int, ...], used: Counter[int],
                   first: Cost, second: Cost) -> bool:
        before, fast_before, rituals_before = self._mana(prev, used, caps[0])
        after, fast_after, rituals_after = self._mana(new, used, caps[1])
        fast_before = sorted(fast_before, key=lambda u: -len(u))
        for k in range(len(fast_before) + 1):
            spent = Counter(fast_before[:k])
            left = list((Counter(fast_after) - spent).elements())
            for r in range(rituals_before + 1):
                if not any(can_pay(_as_dict(first), units + fast_before[:k], r) for units in before):
                    continue
                if any(can_pay(_as_dict(second), units + left, rituals_after - r) for units in after):
                    return True
        return False

    def _mana(self, counts: tuple[int, ...], used: Counter[int], cap: int) -> tuple[list[list[str]], list[str], int]:
        """(possible land units in play this turn, one-shot units, rituals); at most `cap` lands in play."""
        key = (counts, tuple(sorted(used.items())), cap)
        if key not in self._mana_memo:
            self._mana_memo[key] = self._compute_mana(counts, used, cap)
        return self._mana_memo[key]

    def _compute_mana(self, counts: tuple[int, ...], used: Counter[int], cap: int) -> tuple[list[list[str]], list[str], int]:
        lands = []
        for i, c in enumerate(self.classes):
            if c.land is not None and counts[i]:
                forced = used[i] if self.groups and self._is_land_piece(i) else 0
                lands.append((i, counts[i], forced))
        oneshots: list[str] = []
        rituals = 0
        for i, c in enumerate(self.classes):
            spare = counts[i] - (used[i] if c.piece and not self._is_land_piece(i) else 0)
            if spare <= 0:
                continue
            if c.oneshot:
                oneshots += list(c.oneshot) * spare
            if c.ritual:
                rituals += spare
        played = min(max(0, cap), sum(n for _, n, _ in lands))
        if sum(f for _, _, f in lands) > played:
            return [], oneshots, rituals
        # The land options only depend on the lands seen, and no kind gives more than `played` of them:
        # shared by every count vector with those lands.
        seen = tuple((i, min(n, played), f) for i, n, f in lands)
        key = (seen, played)
        if key not in self._land_memo:
            self._land_memo[key] = self._land_options(seen, played)
        return self._land_memo[key], oneshots, rituals

    def _land_options(self, lands: Sequence[tuple[int, int, int]], played: int) -> list[list[str]]:
        """Every multiset of land units that `played` of the seen lands give (`lands`: class, seen, forced);
        when all of them enter tapped, one of the first such kind was played this turn and gives nothing.
        Built kind by kind, keeping the distinct partial picks only (units counted per unit): a Commander
        list has many kinds of land, and walking every pick of every kind is exponential in them."""
        alphabet = sorted({u for i, _, _ in lands for u in self.classes[i].land or ()})
        index = {u: j for j, u in enumerate(alphabet)}

        def vector(land: tuple[str, ...]) -> tuple[int, ...]:
            out = [0] * len(alphabet)
            for unit in land:
                out[index[unit]] += 1
            return tuple(out)

        # (lands picked, units per unit, the first tapped kind picked, whether an untapped one is).
        empty = (0,) * len(alphabet)
        states: set[tuple[int, tuple[int, ...], tuple[int, ...] | None, bool]] = {(0, empty, None, False)}
        room = sum(n for _, n, _ in lands)
        for i, seen, forced in lands:
            c = self.classes[i]
            step = vector(c.land or ())
            room -= seen
            grown: set[tuple[int, tuple[int, ...], tuple[int, ...] | None, bool]] = set()
            for picked, units, first_tapped, untapped in states:
                for k in range(forced, min(seen, played - picked) + 1):
                    if picked + k + room < played:
                        continue  # the kinds left cannot fill the land drops any more
                    if not k:
                        grown.add((picked, units, first_tapped, untapped))
                        continue
                    grown.add((picked + k, tuple(a + k * b for a, b in zip(units, step, strict=True)),
                               first_tapped if first_tapped is not None or not c.tapped else step,
                               untapped or not c.tapped))
            states = grown
        options: set[tuple[str, ...]] = set()
        for picked, units, first_tapped, untapped in states:
            if picked != played:
                continue
            if first_tapped is not None and not untapped:
                # One of them was played this turn.
                units = tuple(a - b for a, b in zip(units, first_tapped, strict=True))
            options.add(tuple(u for u, n in zip(alphabet, units, strict=True) for _ in range(n)))
        return [list(o) for o in options] or [[]]

    def _is_land_piece(self, i: int) -> bool:
        return i in self.land_pieces

    # -- counts ----------------------------------------------------------------------------

    def capped(self, counts: Sequence[int]) -> tuple[int, ...]:
        return tuple(map(min, counts, self._caps))

    def counts_of(self, cards: Mapping[str, int]) -> list[int]:
        counts = [0] * len(self.classes)
        for card, n in cards.items():
            if card in self.class_of:
                counts[self.class_of[card]] += n
        return counts


def seen_cards(turn: int, on_the_play: bool, hand_size: int = 7) -> int:
    """Cards seen by `turn`: the opening hand plus one draw a turn (none on turn 1 on the play)."""
    return hand_size + turn - (1 if on_the_play else 0)


def first_possible(model: LineModel, order: Sequence[str], until: int, on_the_play: bool,
                   hand_size: int = 7) -> int | None:
    """First turn the line is online (its stun delay included) for this library order, one land a turn."""
    delay = model.delay
    class_of = model.class_of
    counts = [0] * len(model.classes)
    seen = 0
    for turn in range(1, until - delay + 1):
        n = min(seen_cards(turn, on_the_play, hand_size), len(order))
        while seen < n - 1:
            k = class_of.get(order[seen])
            if k is not None:
                counts[k] += 1
            seen += 1
        prev = model.capped(counts)
        if seen < n:
            k = class_of.get(order[seen])
            if k is not None:
                counts[k] += 1
            seen += 1
        if model.possible(turn, prev, model.capped(counts)):
            return turn + delay
    return None


def _states(model: LineModel, remaining: Sequence[int], known: Sequence[int], max_draw: int,
            designated: int | None) -> dict[tuple[int, tuple[int, ...]], float]:
    limit = MAX_STATES
    states: dict[tuple[int, tuple[int, ...]], float] = {(0, ()): 1.0}
    for i, cls in enumerate(model.classes):
        nxt: dict[tuple[int, tuple[int, ...]], float] = defaultdict(float)
        for (drawn, vec), weight in states.items():
            for a in range(min(remaining[i], max_draw - drawn) + 1):
                w = weight * comb(remaining[i], a)
                count = known[i] + a
                if designated == i:
                    if a == 0:
                        continue
                    w *= a
                    count -= 1
                nxt[(drawn + a, (*vec, min(count, cls.cap)))] += w
            if len(nxt) > limit:
                raise StateSpaceTooLarge(f"{model.classes[i].label}: over {limit} count vectors")
        states = nxt
    return states


def _delayed(curve: list[float], delay: int, horizon: int) -> list[float]:
    """Online `delay` turns after possible: P(online by T) = P(possible by T - delay), exactly."""
    return ([0.0] * delay + curve)[:horizon]


def exact_curve(model: LineModel, horizon: int, *, on_the_play: bool = True,
                known: Mapping[str, int] | None = None, hand_size: int = 7) -> list[float]:
    """P(line online by turn T), T = 1..horizon; `known` cards are already in hand. Exact, unless the line
    has more than `MAX_STATES` count vectors: then sampled with the same predicate (`monte_carlo_curve`)."""
    try:
        return _exact_curve(model, horizon, on_the_play=on_the_play, known=known, hand_size=hand_size)
    except StateSpaceTooLarge:
        return monte_carlo_curve(model, horizon, on_the_play=on_the_play, samples=FALLBACK_SAMPLES,
                                 known=known, hand_size=hand_size)


def _exact_curve(model: LineModel, horizon: int, *, on_the_play: bool, known: Mapping[str, int] | None,
                 hand_size: int) -> list[float]:
    if model.delay:
        inner = _possible_curve(model, horizon - model.delay, on_the_play, known, hand_size) \
            if horizon > model.delay else []
        return _delayed(inner, model.delay, horizon)
    return _possible_curve(model, horizon, on_the_play, known, hand_size)


def _possible_curve(model: LineModel, horizon: int, on_the_play: bool, known: Mapping[str, int] | None,
                    hand_size: int) -> list[float]:
    """P(line possible by turn T), T = 1..horizon. A deck smaller than the cards seen by then is
    seen whole, as in `first_possible`: from the turn after its last card, nothing new is drawn."""
    known_counts = model.counts_of(known or {})
    known_total = sum((known or {}).values())
    remaining = [c.copies - k for c, k in zip(model.classes, known_counts, strict=True)]
    library = model.deck.size - known_total
    other = library - sum(remaining)
    wanted = [seen_cards(t, on_the_play, hand_size) - known_total for t in range(1, horizon + 1)]
    draws = [min(n, library) for n in wanted]
    top = max(0, max(draws))
    plain = _states(model, remaining, known_counts, top, None)
    if model.staged and len(plain) * (1 + len(model.classes)) > MAX_STAGED_WORK:
        # a staged line checks (previous, new) pairs once per designated class: past this the
        # exact sum costs more than sampling the same predicate
        raise StateSpaceTooLarge(f"staged line: {len(plain)} count vectors x {len(model.classes)} classes")
    designated: dict[int, dict[tuple[int, tuple[int, ...]], float]] = {}
    curve = []
    for turn, n in enumerate(draws, start=1):
        # Weights summed per capped vector first: the predicate runs once per vector.
        weights: dict[tuple[tuple[int, ...], tuple[int, ...]], float] = defaultdict(float)
        if not model.staged or turn == 1 or n == 0 or wanted[turn - 1] > library:
            # no card is new this turn: the cards of the turn before are the same
            for (drawn, vec), w in plain.items():
                if 0 <= n - drawn <= other:
                    weights[(vec, vec)] += w * comb(other, n - drawn)
        else:
            for (drawn, vec), w in plain.items():
                rest = n - drawn
                if 0 < rest <= other:
                    weights[(vec, vec)] += w * comb(other, rest) * rest / n
            for j, cls in enumerate(model.classes):
                if remaining[j] <= 0:
                    continue
                if j not in designated:
                    designated[j] = _states(model, remaining, known_counts, top, j)
                for (drawn, vec), w in designated[j].items():
                    rest = n - drawn
                    if 0 <= rest <= other:
                        bumped = (*vec[:j], min(vec[j] + 1, cls.cap), *vec[j + 1:])
                        weights[(vec, bumped)] += w * comb(other, rest) / n
        p = sum(w for (prev, new), w in weights.items() if model.possible(turn, prev, new))
        curve.append(min(1.0, p / comb(library, n)))
    return [round(p, 6) for p in curve]


def monte_carlo_curve(model: LineModel, horizon: int, *, on_the_play: bool = True, samples: int = 4000,
                      seed: int = SEED, known: Mapping[str, int] | None = None, hand_size: int = 7) -> list[float]:
    """The same predicate, sampled: the cross-check of `exact_curve`."""
    rng = random.Random(seed)
    known = Counter(known or {})
    library = [card for card, n in model.deck.copies.items() for _ in range(n - known[card])]
    base = model.counts_of(known)
    hits = [0] * horizon
    for _ in range(samples):
        rng.shuffle(library)
        counts = list(base)
        drawn = 0
        for turn in range(1, horizon + 1):
            target = min(seen_cards(turn, on_the_play, hand_size) - sum(known.values()), len(library))
            prev = model.capped(counts)
            while drawn < target:
                prev = model.capped(counts)
                i = model.class_of.get(library[drawn])
                if i is not None:
                    counts[i] += 1
                drawn += 1
            if model.possible(turn, prev, model.capped(counts)):
                hits[turn - 1] += 1
    return _delayed([round(h / samples, 4) for h in hits], model.delay, horizon)
