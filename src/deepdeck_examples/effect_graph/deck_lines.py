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
"""

from __future__ import annotations

import heapq
import itertools
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import comb
from typing import Any

from .cast_profile import matches
from .line_odds import Group, cost_total
from .lines import LineSearch
from .petri import PetriNet, power_of
from .petri_zones import IN_PLAY_ZONES
from .routes import RouteFinder
from .win import Push, WinTargets, combat_push, impact

TURNS = 4
"""The turns a line's odds are averaged over: now, then my next three."""
MAX_LINES = 12
MAX_NODES = 200
SEARCH_SECONDS = 5.0
"""The time the search for a deck's lines may take, once per deck, before the game."""
STAYING = frozenset({"loop"})
"""Line families whose pieces all have to stay in play: the others are done once their goal is."""
BINS = frozenset({"binner", "outlet", "loopBinner", "loopOutlet"})
"""Roles that only put the goal (or a loop's piece) into the graveyard."""
CACHE = 50_000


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

    def size(self, targets: WinTargets) -> float:
        if self.once is None or self.per_turn is None:
            return self.impact
        return impact(self.once, self.per_turn, targets)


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
        pushes = [self.push(g) for g in goal if g in self.cards]
        best = max(pushes, key=lambda p: impact(p[0], p[1], self.win), default=None)
        if best is None or abs(impact(best[0], best[1], self.win) - size) > 1e-6:
            return DeckLine(goal, tuple(needs), size, family)  # (its worth is not its body's)
        return DeckLine(goal, tuple(needs), size, family, best[0], best[1])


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
                 costs: Mapping[str, int] | None = None, turns: int = TURNS) -> None:
        self.lines = list(lines)
        self.lands = frozenset(lands)
        self.tutors = list(tutors)
        self.costs = dict(costs or {})
        """Each card's mana value as cast (what a card found into my hand still costs)."""
        self.turns = turns
        self.seconds = 0.0
        """How long the lines took to find."""
        self._needs = {line: tuple(self._widened(n) for n in line.needs) for line in self.lines}
        self._relevant = {line: self._cards(line) for line in self.lines}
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
        out = cls(search.pieces(max_lines, seconds), lands=[n for n, c in cards.items() if c["profile"]["isLand"]],
                  tutors=find_tutors(graph, search.definitions),
                  costs={n: int(c["profile"]["cost"]["total"]) for n, c in cards.items()})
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

    def _by(self, line: DeckLine, seen: Seen, turn: int) -> float:
        play, hand = Counter(seen.play), Counter(seen.hand)
        if line.family not in STAYING:
            for card in line.goal:
                play.pop(card, None)  # the copies in play are counted already: this is the next one
        fixed: list[int] = []  # the mana of each piece at hand
        missing: list[Need] = []
        for need in self._needs[line]:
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
                 weight: float = 0.5) -> None:
        self.net = net
        self.lines = lines or DeckLines([])
        self.player = player
        self.weight = weight
        """Damage dealt is certain, what a permanent will do is not: it can be blocked, removed or come too
        late. The share of a line's worth that counts."""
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

    def card(self, side: str, kind: str) -> str:
        """The card a permanent's kind is of (a kind with a keyword or an Aura is its card's)."""
        info = self.net.kinds.get((side, kind))
        return str((info or {}).get("card") or kind.split("+", 1)[0])

    def in_play(self, marking: Mapping[str, float], side: str) -> Counter[str]:
        """`side`'s permanents by kind (blocked attackers included)."""
        out: Counter[str] = Counter()
        for place, count in marking.items():
            pair = self.net.pairs.get(place)
            if pair is not None:
                if pair[0] == side:
                    out[pair[1]] += int(count)
                continue
            parts = place.split(":", 2)
            if len(parts) == 3 and parts[0] in IN_PLAY_ZONES and parts[1] == side and count >= 1:
                out[parts[2]] += int(count)
        return out

    def seen(self, marking: Mapping[str, float]) -> Seen:
        me = self.player
        zones: dict[str, Counter[str]] = {z: Counter() for z in ("hand", "gy", "lib")}
        lore: dict[str, int] = {}
        for place, count in marking.items():
            parts = place.split(":", 2)
            if len(parts) != 3 or parts[1] != me or count < 1:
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
        return Seen(play, zones["hand"], zones["gy"], zones["lib"], library + unknown, unknown,
                    int(sum(self._makes.get(kind, 0.0) * count for kind, count in kinds.items())), lore)

    def _targets(self, root: Mapping[str, float], loser: str) -> WinTargets:
        """What `loser` has left to lose at `root`: its life, its poison counters to ten, its library."""
        def get(place: str) -> float:
            return root.get(f"{place}:{loser}", 0.0)

        life = get("startLife") + get("lifeGained") - get("lifeLost")
        return WinTargets(max(1.0, life), max(1.0, 10 - get("poison")), max(1.0, get("lib")))

    def worths(self, marking: Mapping[str, float], root: Mapping[str, float], player: str) -> list[tuple[str, float]]:
        """Each thing `player` has coming, and the share of the win it is worth (unweighted): the
        permanents in play, one entry a copy, then (mine only) the next assembly of each line."""
        loser = next(p for p in self.net.players if p != player)
        targets = self._targets(root, loser)
        mine = player == self.player
        kinds = self.in_play(marking, player)
        goals: dict[str, float] = {}
        if mine:
            for line in self.lines.lines:
                if line.family not in STAYING:
                    for card in line.goal:
                        goals[card] = max(goals.get(card, 0.0), line.size(targets))
        out: list[tuple[str, float]] = []
        for kind, count in kinds.items():
            size = 0.0
            if (body := self._bodies.get((player, kind))) is not None:
                size = impact(Push(), combat_push(body[0].value(marking), body[1]), targets)
            card = self.card(player, kind)
            size = max(size, goals.get(card, 0.0))
            if size > 0:
                out += [(card, size)] * count
        if mine and self.lines.lines:
            seen = self.seen(marking)
            best: dict[tuple[str, ...], float] = {}
            for line in self.lines.lines:
                odds = self.lines.assembled(line, seen)
                worth = line.size(targets) * sum(odds) / len(odds)
                best[line.goal] = max(best.get(line.goal, 0.0), worth)
            out += [(" + ".join(goal), worth) for goal, worth in best.items() if worth > 0]
        return out

    def share(self, marking: Mapping[str, float], root: Mapping[str, float], player: str) -> float:
        """The share of the win `player` has coming at `marking`, in [0, `weight`]."""
        left = 1.0
        for _, worth in self.worths(marking, root, player):
            left *= 1.0 - worth
        return self.weight * (1.0 - left)

    def piece_value(self, marking: Mapping[str, float], root: Mapping[str, float], kind: str) -> float:
        """What losing one permanent of mine of `kind` takes off my share (it goes to my graveyard)."""
        without = dict(marking)
        place = next(p for z in IN_PLAY_ZONES if without.get(p := f"{z}:{self.player}:{kind}", 0.0) >= 1)
        without[place] -= 1
        yard = f"gy:{self.player}:{self.card(self.player, kind)}"
        without[yard] = without.get(yard, 0.0) + 1
        return self.share(marking, root, self.player) - self.share(without, root, self.player)
