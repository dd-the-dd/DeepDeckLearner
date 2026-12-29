"""My deck's winning lines read at a position: how likely each is to be assembled, and when.

Owns `DeckLines` (the lines of one deck, found once before the game) and `Potential` (their worth
at a marking of one net, the term `WinShare` adds to the damage dealt).

**The lines** are the ones the effect graph finds (`lines.LineSearch`: hard casts, reanimation,
"put from hand", permissions, loops, ...), found with the odds of the pieces alone, so a deck
takes a fraction of the full analysis. Each line is a list of needs (`Need`), each need any one of
several cards (`Way`), a card that finds one from the library included.

**The odds are exact, not sampled.** My library is my list less what I have seen, and the net's
marking holds its count per card, so "the missing pieces and enough lands are among the next n
cards" is a multivariate hypergeometric sum (`DeckLines.assembled`). A piece in play is there
now; one in hand waits for its mana; a card in play that finds one (a tutor) makes it certain at
the turn it can, as long as a copy is left. Turn 0 is the position itself, turn k my k-th turn
after it.

**The worth of a line** is its impact (`win.impact`: the share of the win it delivers, at most 1)
times the mean over the next `TURNS` turns of the probability that it is assembled by then: a
piece in play counts every turn, one still to cast misses the first, one to draw is worth its
odds. What a piece is worth is therefore not written anywhere: it is how much this drops without
it (`Potential.piece_value`).

**The board** is read the same way for both players: a creature in play is a line already
assembled, whose impact is its power against the life it attacks. The opponent's hidden cards count
for nothing here (no guess about its deck).

Worths combine as independent ways to win, `1 - product(1 - worth)`: never above 1.

Approximations: mana is a count (no colours), one land a turn, a drawn land is played at once; a
line with a condition on land names is left out; a need several cards meet costs the cheapest.

**A creature whose size depends on the game** ("gets -X/-X, where X is your life total") is worth its
size at the position, as the net reads its bonus (`PetriNet.count_unborn`); one that would have no
toughness there attacks for nothing. A bonus the net does not read leaves the printed size.
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import ceil, comb
from typing import Any

from .cast_profile import matches
from .cast_report import card_effect
from .lethal import keywords_of
from .line_odds import Group, cost_total
from .lines import LineSearch
from .petri import STEPS, PetriNet, phase_place, power_of
from .petri_zones import IN_PLAY_ZONES
from .resources import CARD, Resources
from .routes import RouteFinder
from .win import CLOCK_HITS, Push, WinTargets, combat_push, impact, toxic_of
from .win import share as win_share

TURNS = 4
"""The turns a line's odds are averaged over: now, then my next three."""
MAX_LINES = 12
MAX_NODES = 200
SEARCH_SECONDS = 5.0
"""The time the search for a deck's lines may take, once per deck, before the game."""
STAYING = frozenset({"loop", "landBurst", "copy", "pumpToDamage", "altWin", "fling", "powerToCards",
                     "deathTrigger"})
"""Line families of which the goal in play is one piece, never the whole (a loop; Dark Depths without what
copies it; a creature without its pump): the others are done once their goal is."""
BINS = frozenset({"binner", "outlet", "loopBinner", "loopOutlet"})
"""Roles that only put the goal (or a loop's piece) into the graveyard."""
CACHE = 50_000
HELD_ZONES = frozenset({"hand", "gy", "lib", "lore"})
PAIR = "blocked"
"""The zone `Potential._parts` gives a blocked attacker."""


@dataclass(frozen=True)
class Way:
    """One card that meets a need: the mana it costs from hand, and the turns it takes after."""

    card: str
    mana: int = 0
    delay: int = 0
    finds: bool = False
    """It is no piece itself: cast from hand, it finds one."""


@dataclass(frozen=True)
class Need:
    """One piece of a line: any one of `ways`."""

    ways: tuple[Way, ...]
    stays: bool = True
    """Met by a copy in play (a permanent); off: a card that has to be in hand (a spell, a card
    put into play from hand)."""
    binned: tuple[str, ...] = ()
    """Met too while one of these cards is in my graveyard."""


@dataclass(frozen=True)
class Body:
    """The attacker a line's `per_turn` push comes from, at its printed size."""

    card: str
    power: float
    keywords: frozenset[str] = frozenset()
    toxic: float = 0.0

    def resized(self, per_turn: Push, bonus: float) -> Push:
        """`per_turn` with its attack made at `bonus` more power."""
        was, now = (combat_push(p, self.keywords, self.toxic) for p in (self.power, self.power + bonus))
        return Push(per_turn.life - was.life + now.life, per_turn.poison - was.poison + now.poison, per_turn.mill)


@dataclass(frozen=True)
class DeckLine:
    """One winning line of a deck."""

    goal: tuple[str, ...]
    needs: tuple[Need, ...]
    impact: float
    family: str = "hardCast"
    once: Push | None = None
    per_turn: Push | None = None
    """What the goal does to the opponent's axes, when the impact comes from it: read against the
    life it has left."""
    body: Body | None = None

    def size(self, targets: WinTargets, hits: int = CLOCK_HITS, *, bonus: float = 0.0, dies: bool = False) -> float:
        """Its impact against `targets`; `bonus`: the power its body has there beyond the printed one,
        `dies`: the body has no toughness there, so nothing is left after the turn it lands."""
        if self.once is None or self.per_turn is None:
            return 0.0 if dies else self.impact
        per_turn = Push() if dies else self.per_turn
        if bonus and not dies and self.body is not None:
            per_turn = self.body.resized(per_turn, bonus)
        return impact(self.once, per_turn, targets, hits)


@dataclass(frozen=True)
class Tutor:
    """A card whose ability finds a card of the library: which ones, to where, and when."""

    card: str
    finds: frozenset[str]
    to_play: bool
    mana: int = 0
    """What the ability costs once the card is in play."""
    chapter: int | None = None
    """The Saga chapter that finds it."""
    waits: bool = False
    """The ability is used from play (activated, a chapter): a copy in play still finds a card. Off:
    it finds one only as it is cast or enters."""


@dataclass(frozen=True)
class Seen:
    """My cards at a position, by name, as the lines read them."""

    play: Mapping[str, int]
    hand: Mapping[str, int]
    graveyard: Mapping[str, int]
    library: Mapping[str, int]
    unseen: int = 0
    """The cards I cannot place: my library and the cards drawn since that nobody named."""
    unknown: int = 0
    """How many of them are in my hand."""
    mana: int = 0
    """The mana my permanents make in one turn."""
    lore: Mapping[str, int] = field(default_factory=dict)


class _PieceSearch(LineSearch):
    """The line search on the odds of the pieces alone (every cost waived): which lines the deck
    has and what they need, not how often they come up from an opening hand."""

    def curve(self, groups: Sequence[Group]) -> list[float]:
        return self.piece_curve(groups)

    def pieces(self, max_lines: int, seconds: float) -> list[DeckLine]:
        started = time.monotonic()
        order = itertools.count()
        heap = [n for n in self.starts() if not n.condition]
        for node in heap:
            node.order = next(order)
        heapq.heapify(heap)
        found: dict[Any, DeckLine] = {}
        for _ in range(MAX_NODES):
            if not heap or len(found) >= max_lines or time.monotonic() - started >= seconds:
                break
            node = heapq.heappop(heap)
            for child in self.expand(node) if node.open else ():
                child.order = next(order)
                heapq.heappush(heap, child)
            if not node.open:
                line = self._line(node.goal, node.family, node.groups, node.impact)
                found.setdefault((line.goal, line.needs), line)
        return list(found.values())

    def _line(self, goal: tuple[str, ...], family: str, groups: Sequence[Group], size: float) -> DeckLine:
        needs = []
        for group in groups:
            binned: tuple[str, ...] = ()
            if group.role in BINS or group.role == "inHand" and group.phase == "setup":
                binned = (group.label,) if group.label in self.cards else goal
            permanent = all(self.cards[c]["profile"]["permanent"] for c in group.cards() if c in self.cards)
            needs.append(Need(tuple(Way(a.card, cost_total(a.cost) + cost_total(a.then), group.delay)
                                    for a in group.alternatives),
                              permanent and group.role not in {"inHand", "pitch"}, binned))
        pushes = [(*self.push(g), g) for g in goal if g in self.cards]
        best = max(pushes, key=lambda p: impact(p[0], p[1], self.win), default=None)
        if best is None or abs(impact(best[0], best[1], self.win) - size) > 1e-6:
            return DeckLine(goal, tuple(needs), size, family)  # (its worth is not its body's)
        rules = (self.definitions.get(best[2]) or {}).get("rules") or []
        body = Body(best[2], card_effect(self.graph, self.nodes, f"{self.side}:{best[2]}")["power"], keywords_of(rules),
                    toxic_of(rules))
        return DeckLine(goal, tuple(needs), size, family, best[0], best[1], body)


def find_tutors(graph: Mapping[str, Any], definitions: Mapping[str, Mapping[str, Any]], side: str = "me") -> list[Tutor]:
    """The cards of `side` whose abilities search its library for a card (to hand or into play),
    read from the graph's edges."""
    routes = RouteFinder(graph)
    cards = [c for c in graph["cards"] if c["side"] == side]
    places = {f"res:{side}:{r}": r != "hand" for r in ("hand", "permanents", "artifacts", "creatures", "lands")}
    found: dict[tuple[str, str], Tutor] = {}
    for edge in graph["edges"]:
        if edge["type"] != "moves" or edge["side"] != side or edge["from"] != f"res:{side}:library" \
                or edge["to"] not in places or not (edge.get("chosen") or edge.get("filter")):
            continue
        ability = str(edge.get("via") or "")
        node = routes.ability(ability)
        name = str(node.get("card") or "")
        finds = frozenset(str(c["name"]) for c in cards if c["name"] != name and matches(c, edge.get("filter")))
        if not name or not finds:
            continue
        kind, index = node.get("abilityType"), node.get("index")
        rules = (definitions.get(name) or {}).get("rules") or []
        rule = rules[index] if isinstance(index, int) and 0 <= index < len(rules) else {}
        event = rule.get("event") or {}
        chapters = [int(c["value"]) for c in event.get("chapters") or []
                    if isinstance(c, Mapping) and isinstance(c.get("value"), int)]
        saga = event.get("kind") == "sagaChapterReached" and bool(chapters)
        used = kind == "activatedAbility"
        mana = int(routes.enabler_cost(ability)[0]["total"]) if used else 0
        tutor = Tutor(name, finds, places[edge["to"]], mana, min(chapters) if saga else None, used or saga)
        known = found.get((name, ability))
        if known is None or tutor.to_play and not known.to_play:
            found[(name, ability)] = tutor
    return list(found.values())


class DeckLines:
    """The lines of one deck, and the exact odds of assembling each from a position."""

    def __init__(self, lines: Iterable[DeckLine], *, lands: Iterable[str] = (), tutors: Iterable[Tutor] = (),
                 costs: Mapping[str, int] | None = None, turns: int = TURNS, card_cost: float = 0.0) -> None:
        self.lines = list(lines)
        self.lands = frozenset(lands)
        self.tutors = list(tutors)
        self._finds: defaultdict[str, frozenset[str]] = defaultdict(frozenset)
        for tutor in self.tutors:
            self._finds[tutor.card] |= tutor.finds
        self.costs = dict(costs or {})
        """Each card's mana value as cast (what a card found into my hand still costs)."""
        self.turns = turns
        self.card_cost = card_cost
        """The mean mana value of its nonland cards (`Potential.development`)."""
        sizes: dict[tuple[str, ...], float] = {}
        for line in self.lines:
            sizes[line.goal] = max(sizes.get(line.goal, 0.0), line.impact)
        self.card_worth = sum(sizes.values()) / len(sizes) if sizes else 0.0
        """The mean impact of its threats: what one card is worth when nothing says which it is (an
        answer is worth the threat it trades with)."""
        self.finders = {t.card: t.finds & self.lands for t in self.tutors
                        if t.card in self.lands and t.to_play and t.waits and t.finds & self.lands}
        """My lands that find a land and put it into play, and which: each is the land it finds."""
        self.seconds = 0.0
        """How long the lines took to find."""
        self._needs = {line: tuple(self._widened(n) for n in line.needs) for line in self.lines}
        self._relevant = {line: self._cards(line) for line in self.lines}
        self.pieces = frozenset(w.card for needs in self._needs.values() for n in needs for w in n.ways)
        """The cards a line needs, or that find one."""
        self._odds: dict[Any, tuple[float, ...]] = {}

    @classmethod
    def of_deck(cls, deck: Sequence[Mapping[str, Any]], *, max_lines: int = MAX_LINES,
                seconds: float = SEARCH_SECONDS) -> DeckLines:
        """The lines of a compiled deck list (cards with their Engine `rules`)."""
        from .graph import _main_deck, build_effect_graph

        started = time.monotonic()
        graph = build_effect_graph(deck)
        search = _PieceSearch(graph, "me", definitions=_main_deck(deck))
        if not search.cards:
            return cls([])
        cards = search.cards
        from .line_combos import freed_copies, land_bursts

        freed = list(freed_copies(search))
        free = {line.goal for line in freed}
        # (a free cost with a condition is no line by itself: its own lines say what meets the condition)
        found = [line for line in search.pieces(max_lines, seconds)
                 if line.family != "alternativeCost" or line.goal not in free]
        out = cls([*found, *freed, *land_bursts(search)], lands=[n for n, c in cards.items() if c["profile"]["isLand"]],
                  tutors=find_tutors(graph, search.definitions),
                  costs={n: int(c["profile"]["cost"]["total"]) for n, c in cards.items()})
        spells = [int(cards[n]["profile"]["cost"]["total"]) for c in _main_deck(deck)
                  if (n := str(c.get("name"))) in cards and not cards[n]["profile"]["isLand"]]
        out.card_cost = sum(spells) / len(spells) if spells else 0.0
        out.seconds = time.monotonic() - started
        return out

    def _widened(self, need: Need) -> Need:
        """The need with the cards that find one of its cards among its ways: cast from hand."""
        ways = list(need.ways)
        for way in need.ways:
            for tutor in self.tutors:
                if way.card not in tutor.finds or tutor.to_play and not need.stays:
                    continue
                mana = self.costs.get(tutor.card, 0) + tutor.mana + (0 if tutor.to_play else way.mana)
                ways.append(Way(tutor.card, mana, way.delay + (max(0, tutor.chapter - 1) if tutor.chapter else 0),
                                finds=True))
        best: dict[str, Way] = {}
        for way in ways:
            if way.card not in best or (way.delay, way.mana) < (best[way.card].delay, best[way.card].mana):
                best[way.card] = way
        return Need(tuple(best.values()), need.stays, need.binned)

    def _cards(self, line: DeckLine) -> frozenset[str]:
        out = {w.card for n in self._needs[line] for w in n.ways} | set(line.goal) | self.lands
        return frozenset(out | {c for n in line.needs for c in n.binned})

    # -- the odds

    def assembled(self, line: DeckLine, seen: Seen) -> tuple[float, ...]:
        """P(the line is assembled by turn t) for t = 0 (the position) to `turns` - 1. A line whose
        goal is in play is asked for the next copy (`Potential` counts the ones in play)."""
        cards = self._relevant[line]

        def kept(counts: Mapping[str, int]) -> tuple[tuple[str, int], ...]:
            return tuple(sorted((c, n) for c, n in counts.items() if c in cards and n > 0))

        key = (line, kept(seen.play), kept(seen.hand), kept(seen.graveyard), kept(seen.library), seen.unseen,
               seen.unknown, seen.mana, tuple(sorted(seen.lore.items())))
        odds = self._odds.get(key)
        if odds is None:
            if len(self._odds) >= CACHE:
                self._odds.clear()
            curve: list[float] = []
            for turn in range(self.turns):
                curve.append(max([self._by(line, seen, turn), *curve]))
            odds = self._odds[key] = tuple(curve)
        return odds

    def _findable(self, need: Need, library: Mapping[str, int]) -> Need:
        """The need without the cards that would search the library for a copy it no longer holds."""
        own = {w.card for w in need.ways if not w.finds and library.get(w.card, 0) > 0}
        ways = tuple(w for w in need.ways if not w.finds or self._finds[w.card] & own)
        return need if len(ways) == len(need.ways) else Need(ways, need.stays, need.binned)

    def _by(self, line: DeckLine, seen: Seen, turn: int) -> float:
        play, hand = Counter(seen.play), Counter(seen.hand)
        if line.family not in STAYING:
            for card in line.goal:
                play.pop(card, None)  # the copies in play are counted already: this is the next one
        fixed: list[int] = []  # the mana of each piece at hand
        missing: list[Need] = []
        for need in (self._findable(n, seen.library) for n in self._needs[line]):
            if any(seen.graveyard.get(c, 0) > 0 for c in need.binned):
                continue
            there = next((w for w in need.ways if need.stays and not w.finds and play[w.card] > 0), None)
            if there is not None:
                play[there.card] -= 1
                continue
            held = [w for w in need.ways if hand[w.card] > 0 and turn >= 1 + w.delay]
            if held:
                way = min(held, key=lambda w: (w.mana, w.card))
                hand[way.card] -= 1
                fixed.append(way.mana)
                continue
            missing.append(need)
        if turn == 0:
            return 0.0 if fixed or missing else 1.0
        library = {c: n for c, n in seen.library.items() if n > 0}
        for tutor in self.tutors:  # one in play finds a piece for certain, at a known turn
            if not tutor.waits or play[tutor.card] <= 0:
                continue
            ready = 1 if tutor.chapter is None else max(1, tutor.chapter - seen.lore.get(tutor.card, 0))
            if tutor.chapter is not None and seen.lore.get(tutor.card, 0) >= tutor.chapter or turn < ready:
                continue
            for need in sorted(missing, key=lambda n: sum(library.get(w.card, 0) for w in n.ways)):
                own = [w for w in need.ways if w.card in tutor.finds and library.get(w.card, 0) > 0
                       and turn >= ready + w.delay and (need.stays or not tutor.to_play)]
                if own:
                    way = min(own, key=lambda w: (w.mana, w.card))
                    library[way.card] -= 1
                    missing.remove(need)
                    fixed.append(tutor.mana + (0 if tutor.to_play else way.mana))
                    play[tutor.card] -= 1
                    break
        return self._drawn(missing, fixed, library, hand, seen, turn)

    def _drawn(self, missing: Sequence[Need], fixed: Sequence[int], library: Mapping[str, int],
               hand: Mapping[str, int], seen: Seen, turn: int) -> float:
        """P(the cards seen by `turn` hold every missing need, and the lands that pay for all of
        it): the sum of the multivariate hypergeometric weights of the hands that do."""
        lands_held = sum(n for c, n in hand.items() if c in self.lands)

        def pays(costs: Sequence[int], drawn: int) -> bool:
            made = [seen.mana + min(t, lands_held + drawn) for t in range(1, turn + 1)]
            return max(costs, default=0) <= made[-1] and sum(costs) <= sum(made)

        meets: dict[str, dict[int, int]] = defaultdict(dict)  # a card -> the needs it meets, each at its mana
        for i, need in enumerate(missing):
            for way in need.ways:
                if library.get(way.card, 0) > 0 and turn >= 1 + way.delay:
                    meets[way.card][i] = way.mana
        classes: Counter[tuple[tuple[int, int], ...]] = Counter()
        for card, needs in meets.items():
            classes[tuple(sorted(needs.items()))] += library[card]
        lands = sum(n for c, n in library.items() if c in self.lands and c not in meets)
        n = min(seen.unseen, seen.unknown + turn)
        total = max(seen.unseen, sum(classes.values()) + lands)
        rest = total - sum(classes.values()) - lands
        if not missing and pays(fixed, 0):
            return 1.0
        kinds = list(classes)

        def cheapest(drawn: Sequence[int]) -> list[list[int]]:
            """The costs of every way to give each missing need a card of its own."""
            out: list[list[int]] = []

            def give(i: int, left: list[int], costs: list[int]) -> None:
                if i == len(missing):
                    out.append(costs)
                    return
                for k, kind in enumerate(kinds):
                    cost = dict(kind).get(i)
                    if cost is not None and left[k] > 0:
                        give(i + 1, [*left[:k], left[k] - 1, *left[k + 1:]], [*costs, cost])

            give(0, list(drawn), [])
            return out

        good = 0
        for drawn in itertools.product(*(range(min(classes[k], n) + 1) for k in kinds)):
            left = n - sum(drawn)
            if left < 0:
                continue
            options = cheapest(drawn)
            if not options:
                continue
            ways = 1
            for k, a in zip(kinds, drawn, strict=True):
                ways *= comb(classes[k], a)
            for a in range(min(lands, left) + 1):
                if left - a <= rest and any(pays([*fixed, *costs], a) for costs in options):
                    good += ways * comb(lands, a) * comb(rest, left - a)
        return good / comb(total, n)


class Potential:
    """What each player still has coming at a marking of one net, in [0, 1] (the module's
    docstring): my deck's lines and the board, `weight` of it counted against damage already dealt."""

    def __init__(self, net: PetriNet, lines: DeckLines | None = None, *, player: str = "me",
                 weight: float = 0.5, land_finders: bool = False, clock: bool = False,
                 development: bool = False) -> None:
        self.net = net
        self.lines = lines or DeckLines([])
        self.player = player
        self.weight = weight
        """Damage dealt is certain, what a permanent will do is not: it can be blocked, removed or come too
        late. The share of a line's worth that counts."""
        self.land_finders = land_finders
        """A land of mine that finds a land counts as that land's mana; off: it makes none, so playing one
        looks like losing a land drop."""
        self.clock = clock
        """What is coming is read against what is left to take at the end of the line (not at its start),
        over the attacks its side still has before the other's board kills it (`attacks_left`); off:
        `CLOCK_HITS` attacks and `TURNS` turns, whatever the position."""
        self.tick: Callable[[], None] | None = None
        """Called for each line whose odds are counted: it may raise to stop."""
        self.development = development
        """Both sides' cards, mana and permanents count, as the net holds them (`resources.py`); off: a card no
        line needs is worth 0."""
        self.resources = Resources(net) if development else None
        self._split: dict[str, tuple[str, str, str] | None] = {}
        self._line_worths: dict[Any, list[tuple[str, float]]] = {}
        self._makes: dict[str, float] = {}
        for t in net.transitions.values():
            if t.kind != "mana" or t.side != player:
                continue
            for place, _ in t.inputs:
                zone, _, rest = place.partition(":")
                side, _, kind = rest.partition(":")
                if zone == "bf" and side == player and any(p == f"tapped:{rest}" for p, _ in t.outputs):
                    made = sum(w.constant() or 1.0 for p, w in t.outputs if p == f"mana:{player}")
                    self._makes[kind] = max(self._makes.get(kind, 0.0), made)
        self._bodies = {(side, kind): (power_of(side, kind, info), frozenset(info.get("keywords") or ()))
                        for (side, kind), info in net.kinds.items()}
        grows: dict[str, list[tuple[str, float, float]]] = defaultdict(list)
        for counted, holder, place, unit in net.count_unborn:
            side, _, kind = holder.partition(":")
            if side == player:
                power = place.startswith("boost:")
                grows[kind].append((counted, unit if power else 0.0, 0.0 if power else unit))
        self._sized = [(line, float(net.kinds[(player, line.body.card)]["toughness"]), grows[line.body.card])
                       for line in self.lines.lines if line.body is not None and line.body.card in grows]
        """The lines whose creature has a bonus of its own that the net follows: its printed toughness,
        and (the amount's place, power, toughness per unit of it)."""

    def card(self, side: str, kind: str) -> str:
        """The card a permanent's kind is of (a kind with a keyword or an Aura is its card's)."""
        info = self.net.kinds.get((side, kind))
        return str((info or {}).get("card") or kind.split("+", 1)[0])

    def in_play(self, marking: Mapping[str, float], side: str) -> Counter[str]:
        """`side`'s permanents by kind (blocked attackers included)."""
        out: Counter[str] = Counter()
        for place, count in marking.items():
            parts = self._parts(place)
            if parts is None or parts[1] != side:
                continue
            if parts[0] == PAIR or parts[0] in IN_PLAY_ZONES and count >= 1:
                out[parts[2]] += int(count)
        return out

    def _parts(self, place: str) -> tuple[str, str, str] | None:
        """(zone, side, kind) of a place that holds a card or a permanent (a blocked attacker's zone is
        `PAIR`), None for any other: split once per net, since every reading asks for every place."""
        try:
            return self._split[place]
        except KeyError:
            pass
        found: tuple[str, str, str] | None = None
        if (pair := self.net.pairs.get(place)) is not None:
            found = (PAIR, *pair)
        else:
            parts = place.split(":", 2)
            if len(parts) == 3 and (parts[0] in IN_PLAY_ZONES or parts[0] in HELD_ZONES):
                found = (parts[0], parts[1], parts[2])
        self._split[place] = found
        return found

    def seen(self, marking: Mapping[str, float]) -> Seen:
        me = self.player
        zones: dict[str, Counter[str]] = {z: Counter() for z in ("hand", "gy", "lib")}
        lore: dict[str, int] = {}
        for place, count in marking.items():
            parts = self._parts(place)
            if parts is None or parts[1] != me or count < 1:
                continue
            if parts[0] in zones:
                zones[parts[0]][parts[2]] += int(count)
            elif parts[0] == "lore":
                name, _, chapter = parts[2].rpartition(":")
                if name and chapter.isdigit():
                    lore[name] = max(lore.get(name, 0), int(chapter))
        kinds = self.in_play(marking, me)
        play: Counter[str] = Counter()
        for kind, count in kinds.items():
            play[self.card(me, kind)] += count
        unknown = max(0, int(marking.get(f"hand:{me}", 0.0)) - sum(zones["hand"].values()))
        library = int(marking.get(f"lib:{me}", 0.0))
        mana = sum(self._makes.get(kind, 0.0) * count for kind, count in kinds.items())
        if self.land_finders:
            mana += sum(play[card] for card, finds in self.lines.finders.items()
                        if any(zones["lib"][land] > 0 for land in finds))
        return Seen(play, zones["hand"], zones["gy"], zones["lib"], library + unknown, unknown, int(mana), lore)

    def _targets(self, root: Mapping[str, float], loser: str) -> WinTargets:
        """What `loser` has left to lose at `root`: its life, its poison counters to ten, its library."""
        def get(place: str) -> float:
            return root.get(f"{place}:{loser}", 0.0)

        life = get("startLife") + get("lifeGained") - get("lifeLost")
        return WinTargets(max(1.0, life), max(1.0, 10 - get("poison")), max(1.0, get("lib")))

    def attacks_left(self, marking: Mapping[str, float], player: str) -> int:
        """The attacks `player` still makes before the other side's board, unblocked, kills it: the one
        whose turn it is attacks first. At least one, at most `CLOCK_HITS`."""
        other = next(p for p in self.net.players if p != player)
        pushed = Push()
        for kind, count in self.in_play(marking, other).items():
            if (body := self._bodies.get((other, kind))) is not None:
                pushed += combat_push(body[0].value(marking), body[1]).scaled(count)
        taken = win_share(pushed, self._targets(marking, player))
        if taken <= 0:
            return CLOCK_HITS
        first = any(marking.get(phase_place(player, step), 0.0) >= 1 for step in STEPS)
        return min(CLOCK_HITS, max(1, ceil(1 / taken - 1e-9) - (0 if first else 1)))

    def worths(self, marking: Mapping[str, float], root: Mapping[str, float], player: str) -> list[tuple[str, float]]:
        """Each thing `player` has coming, and the share of the win it is worth (unweighted): the
        permanents in play, one entry a copy, then (mine only) the next assembly of each line."""
        loser = next(p for p in self.net.players if p != player)
        targets = self._targets(marking if self.clock else root, loser)
        hits = self.attacks_left(marking, player) if self.clock else CLOCK_HITS
        mine = player == self.player
        kinds = self.in_play(marking, player)
        goals: dict[str, float] = {}
        sizes = self._sizes(marking, targets, hits) if mine else {}
        if mine:
            for line in self.lines.lines:
                if line.family not in STAYING:
                    for card in line.goal:
                        goals[card] = max(goals.get(card, 0.0), sizes[line] if line in sizes else line.size(targets, hits))
        out: list[tuple[str, float]] = []
        for kind, count in kinds.items():
            size = 0.0
            if (body := self._bodies.get((player, kind))) is not None:
                size = impact(Push(), combat_push(body[0].value(marking), body[1]), targets, hits)
            card = self.card(player, kind)
            size = max(size, goals.get(card, 0.0))
            if size > 0:
                out += [(card, size)] * count
        seen = self.seen(marking) if mine and self.lines.lines else None
        if seen is not None:
            out += self._lines_ahead(seen, targets, hits, sizes)
        if self.resources is not None and (cards := self.resources.cards(marking, player)) > 0:
            out.append(("cards and mana", 1.0 - (1.0 - CARD) ** cards))
        return out

    def _sizes(self, marking: Mapping[str, float], targets: WinTargets, hits: int) -> dict[DeckLine, float]:
        """The impact of each line whose creature's own bonus depends on the game (`_sized`), at the size
        it would have at `marking`."""
        out: dict[DeckLine, float] = {}
        for line, toughness, grows in self._sized:
            power = sum(per * marking.get(place, 0.0) for place, per, _ in grows)
            left = toughness + sum(per * marking.get(place, 0.0) for place, _, per in grows)
            out[line] = line.size(targets, hits, bonus=power, dies=left <= 0)
        return out

    def card_lost(self) -> float:
        """What a card of mine spent for nothing costs: the mean worth of a threat of my deck. With the cards
        themselves counted (`resources`), the position after it says so already."""
        if self.resources is not None:
            return 0.0
        return self.weight * self.lines.card_worth

    def _lines_ahead(self, seen: Seen, targets: WinTargets, hits: int,
                     sizes: Mapping[DeckLine, float]) -> list[tuple[str, float]]:
        """The next assembly of each line of mine, once per hand, board and library: most readings of a
        decision end with the same ones."""
        key = (*(tuple(sorted(zone.items())) for zone in (seen.play, seen.hand, seen.graveyard, seen.library, seen.lore)),
               seen.unseen, seen.unknown, seen.mana, targets.life, targets.poison, targets.library, hits,
               tuple(sizes.values()))
        found = self._line_worths.get(key)
        if found is None:
            best: dict[tuple[str, ...], float] = {}
            for line in self.lines.lines:
                if self.tick is not None:
                    self.tick()
                odds = self.lines.assembled(line, seen)
                if self.clock:
                    odds = odds[:hits + 1]
                worth = (sizes[line] if line in sizes else line.size(targets, hits)) * sum(odds) / len(odds)
                best[line.goal] = max(best.get(line.goal, 0.0), worth)
            if len(self._line_worths) >= CACHE:
                self._line_worths.clear()
            found = self._line_worths[key] = [(" + ".join(goal), worth) for goal, worth in best.items() if worth > 0]
        return found

    def share(self, marking: Mapping[str, float], root: Mapping[str, float], player: str) -> float:
        """The share of the win `player` has coming at `marking`. Each thing on its own may be blocked, removed or
        come too late (`weight`), so with one threat ready a second one still counts. Without `development` (Playbook
        v3.2) the doubt is on the whole, in [0, `weight`]: nothing counts any more beside a board that wins alone."""
        left = 1.0
        if self.development:
            for _, worth in self.worths(marking, root, player):
                left *= 1.0 - self.weight * worth
            return 1.0 - left
        for _, worth in self.worths(marking, root, player):
            left *= 1.0 - worth
        return self.weight * (1.0 - left)

    def piece_value(self, marking: Mapping[str, float], root: Mapping[str, float], kind: str) -> float:
        """What losing one permanent of mine of `kind` takes off my share (it goes to my graveyard)."""
        return self.pieces_value(marking, root, [kind])

    def pieces_value(self, marking: Mapping[str, float], root: Mapping[str, float], cards: Sequence[str]) -> float:
        """What losing these permanents of mine together, each a kind or a card, takes off my share: its
        attacks, its mana, and the lines that need it."""
        without = dict(marking)
        for card in cards:
            found = [(parts[2] != card, p) for p, n in without.items() if n >= 1
                     and (parts := self._parts(p)) is not None and parts[0] in IN_PLAY_ZONES
                     and parts[1] == self.player and card in (parts[2], self.card(self.player, parts[2]))]
            place = min(found)[1] if found else None  # (the kind of that name before the card's others)
            if place is None:
                continue
            without[place] -= 1
            yard = f"gy:{self.player}:{self.card(self.player, place.split(':', 2)[2])}"
            without[yard] = without.get(yard, 0.0) + 1
        return self.share(marking, root, self.player) - self.share(without, root, self.player)
