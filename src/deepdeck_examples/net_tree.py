"""Playbook v5: Playbook v3.2's moves, each followed over the next turns with a stack and answers.

At a decision of my main phases:

1. Every move has a score from the start: my lines are listed and weighed over two turns (`NetValueAgent`), in at
   most 30% of the time; a move no line starts with is worth what its card adds in play, less what it pays (`_unread`).
2. The most promising first moves (`CANDIDATES`) are played out over `TURNS` turns, on hands and draws dealt at
   random among the cards not seen, the same deals for every move. The next playout goes to the move that looks
   best so far or was tried least. It stops with the clock, once one move is clearly ahead,
   or, for an opponent's spell when `STAKE` is set, once little is left to win by going on.
3. Each turn of each playout refines the scores (`net_playouts`), the playouts the clock cut included; when the time
   is up the best score so far is played, however few they are. Those of the last decision still count when the game
   went as they had it (`_Tried`).
   Its line is the plan: it is followed until something unexpected happens.

Playbook v2 never picks the move. It says how a move is played when the Engine offers several ways (payment,
targets), and answers what the net does not read: a choice made as something resolves, or a net that failed.

The opening hand is weighed the same way (`net_mulligan`): keep, mulligan, and the cards put on the bottom.

An opponent's spell on the stack is weighed the same way (`_answered`): let it resolve, or counter it. Any other
stack resolves: the net has none, so nothing gains by being played over it. Elsewhere
(the opponent's steps, attacks and blocks) Playbook v3.2 decides, in a second at most.

The Engine lists nothing at a priority (`Decision.deferred`): the agent opens the card its best line plays, stating
the X and the modes the net chose (`_offered`), and the Engine checks it. Refused, the next line is tried; with none
left, it passes. `DEEPDECK_AGENT_PROPOSES=0` asks for every legal action again.

What is known of the opponent's deck (`knows`): its **list** ("known", never its hand), or only the cards seen
("discover"), from which the likeliest decks of the Learner's library are guessed.

An experiment: on 26 recorded positions finished in the Engine, it was level with Playbook v3.2.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import heapq
import itertools
import json
import math
import os
import random
import statistics
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from deepdeck_agent import Action, Agent, Decision, DecisionResponse, Game

from oracle_ai.decision_choices import LOOP_SHORTCUT_ITERATIONS, PROPOSE_LOOP_SHORTCUT

from .card_sets import admits
from .effect_graph.combat_search import CombatSearch
from .effect_graph.comparator import ON_BATTLEFIELD
from .effect_graph.holdings import Holdings
from .effect_graph.petri_ir import _dig, _mana_value, _wished
from .effect_graph.petri_marking import ONCE_PER_TURN_FLAGS, marking_from_decision
from .effect_graph.petri_net import NAMING, NetTooLarge, PetriNet, Transition
from .effect_graph.premove import Plan, Point
from .effect_graph.relevant import postponed
from .effect_graph.scenarios import OWN, PLAYS, Choice, Line, ScenarioSearch
from .effect_graph.search import Step, marking_key
from .effect_graph.turn_tree import Bras, Depense, Partie, Suivie, TurnTree
from .effect_graph.win_share import EPS, OutOfTime
from .loop_shortcut import LoopMeter, loop_shortcut_response
from .net_adversary import AdversarialPlannerAgent, _card_name, _mana_made
from .net_ahead import Job
from .net_mulligan import (
    HAND,
    SMALLEST,
    HandsAtHand,
    OpeningHands,
    cards_it_finds,
    clearly_worse,
    prepare_at_hand,
)
from .net_naming import (
    LOOKED,
    NONE,
    STATED,
    among,
    applied,
    entering,
    faces,
    meets,
    nameable,
    target_of,
    what_it_does,
    with_name,
)
from .net_planner import PASSES, _acting_card, _fold, _names, stacked_spells
from .net_playouts import PRIOR, Score, fitted, scores
from .net_stack import LEAST_GAIN, Act, nothing_new, play_out, read_stack, seen_on, weigh
from .net_store import NetStore, store_here
from .net_value import AT_HAND, NetValueAgent, _NoNet, _Ready, _Seat
from .pending_stack import until_resolved

V5 = "turn-tree-v5"
CANDIDATES = 8
TURNS = 4
LEAST = 3
"""The playouts per move aimed at before the most promising ones have the rest."""
TURN_SHARE = 1 / 3
"""The part of the time left that searches my turn as a whole; the playouts have the rest."""
ALL_IN_PRIOR = 8
"""The games what a move is worth otherwise counts for, beside the turns played to their end from it: one game won or
lost (a spread of about 0.45) says that much less than how the odds differ from a position to another (about 0.15)."""
ALL_IN_SHARE = 1 / 3
"""The part of the time left that plays this turn to its end, for the odds of winning in it. Twice that once a game is
won; else less with each game, as the chance left that one is, but for how near the nearest came to it."""
LAND_DROP = 0.005
"""What a land played adds to a score when the moves are ranked: enough to break a tie, no more."""
FIRST_SHARE, FIRST_SECONDS = 0.3, 3.0
ELSEWHERE_MS = 1000.0
DEALS = 400
UNSEEN = 1e-3
"""The chance given to a card seen that a deck's list does not have."""
PREPARE_SECONDS = 100.0
MULLIGAN_SECONDS = 15.0
"""Before the first game, for what a mulligan of my deck is worth."""
FREE_MULLIGANS = {"commander", "duelcommander"}
"""Formats whose first mulligan costs no card: Playbook v2 decides there."""
KEPT_NETS, KEPT_TRANSITIONS = 3, 15_000
"""The last nets kept, fewer when they are large; the last one and the one in use always are."""
LARGE = 14_000
"""The transitions a net has at most with cards that were not seen (an opponent's creature that only two can block
has a transition per pair of mine: 70,000 were met, 600 MB, against 7,000 for a usual net)."""
FULL = 100_000
"""The transitions a net of the cards seen has at most while it is built: a gigabyte. Beyond, the nets of the cards at
hand are played on instead (`NetValueAgent._at_hand`). Of 63 Legacy decks alone, 61 need less (86,000 for the largest,
25,000 for all but two of them) and two do not end by then."""
HAND_LARGE = 6_000
"""The transitions of the net of an opening hand and what it reaches, made in the seconds of a mulligan."""
GUESSES = 2
SURE = 0.25
"""A deck is guessed from this probability on (the decks that share its list counted with it)."""
NAMING_SHARE = 1 / 3
"""The part of the time left that finds the best name of a card about to be played; the moves' playouts have the rest."""
TRACE = "DEEPDECK_AGENT_TRACE"
PROPOSES = "DEEPDECK_AGENT_PROPOSES"
"""0: the agent receives every legal action. An Engine that does not know `prioritySubmissions` sends them anyway."""
STAKE = "DEEPDECK_STOP_AT_STAKE"
"""With an opponent's spell to answer, the playouts stop before the clock once doing so is expected to cost less than this chance of winning, in points
out of a hundred (`net_playouts.Fit.at_stake`); 0, or not set: they have all their time.
A main phase always has it: few of its decisions could stop, and most lack playouts."""
STAKE_PLAYOUTS = 5
"""The whole playouts each move has before that is asked: fewer say too little of how much they vary."""
ZONES = {"hand": "hand", "gy": "graveyard", "exile": "exile"}
READ_BY_TABLES = ("DEEPDECK_BLOCK_ORDER", "DEEPDECK_PROOF_MEMORY_MB", "DEEPDECK_LOOP_ACCELERATION")
"""The settings a net's tables are made with (`search_state`)."""
OPEN_STEPS = {"upkeep", "draw", "precombatMain", "postcombatMain", "end", "endStep"}
STACK_DEALS = 6
"""On how many deals of the cards not seen passing and acting are compared before their playouts."""


@dataclass
class _Tried:
    """The playouts of the last decision, for the next one if the game went as they had it."""

    net: PetriNet
    root: dict[str, float]
    moves: dict[str, tuple[tuple[Step, ...], dict[int, tuple[Any, Partie]]]]
    """By move: its line, and by number its deals and how each was played."""


def _front(name: str) -> str:
    return name.split(" // ")[0]


def _names_of(cards: Iterable[Any]) -> Counter[str]:
    return Counter(str(c.get("name")) for c in cards if isinstance(c, Mapping))


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    found = card.get("definition")
    return found if isinstance(found, Mapping) else card


@dataclass
class DeckList:
    """One list: how many copies of each card (main deck), and the cards with their rules once `load` ran."""

    id: str
    copies: Counter[str]
    load: Callable[[], Sequence[Mapping[str, Any]]]
    cards: list[Mapping[str, Any]] | None = None
    asked: bool = False
    partial: bool = False
    """Only the cards seen in the earlier games of a match, not a whole list."""

    def ready(self, wait: bool = False) -> bool:
        """Whether the cards are here; asks for them, beside the decisions unless `wait`."""
        if self.cards is None and not self.asked:
            self.asked = True

            def run() -> None:
                self.cards = list(self.load())

            if wait:
                run()
            else:
                threading.Thread(target=run, name="deck-rules", daemon=True).start()
        return self.cards is not None


def deck_list(deck_id: str, cards: Iterable[Mapping[str, Any]], *, counted: bool,
              load: Callable[[Sequence[Mapping[str, Any]]], Sequence[Mapping[str, Any]]] | None = None) -> DeckList:
    """`counted`: each entry has its `quantity`; off, there is an entry per copy."""
    main = [c for c in cards if not c.get("isSideboard") and c.get("section", "main") in ("main", "commander")
            and not c.get("isToken") and c.get("name")]
    copies: Counter[str] = Counter()
    for card in main:
        copies[str(card["name"])] += int(card.get("quantity") or 1) if counted else 1
    single = list({str(c["name"]): c for c in main}.values())
    return DeckList(deck_id, copies, (lambda: load(single)) if load is not None else (lambda: single))


def definitions_seen(raw: Mapping[str, Any], player_id: str) -> list[Mapping[str, Any]]:
    """The opponent's cards an observation shows, those on the stack among them."""
    seen: list[Mapping[str, Any]] = []
    zones = [c for p in raw.get("players") or [] for z in ("battlefield", "graveyard", "exile", "hand")
             for c in (p.get(z) or [] if isinstance(p.get(z), list) else [])]
    zones += [o["card"] for o in raw.get("stack") or [] if isinstance(o.get("card"), Mapping) and not o.get("abilityKind")]
    for card in zones:
        definition = _definition(card)
        name = str(definition.get("name") or "")
        if str(card.get("owner")) != player_id and name and name != "Hidden card" and \
                not definition.get("isToken") and not card.get("isToken"):
            seen.append(definition)
    return seen


def cards_seen(raw: Mapping[str, Any], player_id: str) -> Counter[str]:
    """How many of each the opponent's cards an observation shows are (front names)."""
    return Counter(_front(str(c["name"])) for c in definitions_seen(raw, player_id))


def likely(seen: Counter[str], decks: Sequence[DeckList]) -> list[tuple[float, DeckList]]:
    """P(deck | the cards seen), every deck as likely before: the ways each list has to show those cards."""
    weights = []
    drawn = sum(seen.values())
    for deck in decks:
        fronts = Counter[str]()
        for name, n in deck.copies.items():
            fronts[_front(name)] += n
        size = sum(fronts.values())
        p = 1.0
        for name, n in seen.items():
            p *= math.comb(fronts[name], n) if fronts[name] >= n else UNSEEN
        weights.append((p / math.comb(size, min(drawn, size)) if size else 0.0, deck))
    total = sum(w for w, _ in weights)
    return sorted(((w / total, d) for w, d in weights if w > 0), key=lambda x: (-x[0], x[1].id)) if total else []


class _TreePlanner(AdversarialPlannerAgent):
    """The bridge to the Engine, on a net that also has the cards the opponent's deck is taken to play."""

    def __init__(self, fallback: Agent) -> None:
        super().__init__(fallback, prune_dead=False)  # (a card it may hold is not dead)
        self.assumed: list[DeckList] = []
        self._limits: dict[tuple[str, ...], int] = {}
        """By assumed decks: how many of them the net has room for, once it was too large with more."""
        self._place: dict[int, int] = {}
        """By card (its id; the decks keep them): 0 it was seen, else the rank of the assumed deck it is from."""
        self._refused: list[tuple[frozenset[tuple[str, str]], int, int]] = []
        """The cards of the nets that were too large, the known depth and the size: with more cards they would be again."""

    def _built(self, deck: Sequence[Mapping[str, Any]], mine: Sequence[Mapping[str, Any]],
               seen: Sequence[Mapping[str, Any]], depth: int, most: int | None = None) -> Any:
        """The net; one too large to search is made again with the likeliest deck only, or the cards seen. The build
        stops at twice the size: finished, such a net took a gigabyte only to be refused. With the cards seen alone it
        stops at `FULL`, and `NetTooLarge` is raised."""
        decks = tuple(d.id for d in self.assumed)
        limit = self._limits.get(decks, len(decks))
        while True:
            cards = [c for c in seen if self._place.get(id(c), 0) <= limit]
            guessed = limit > 0 and any(self._place.get(id(c), 0) for c in cards)
            built = None
            there = frozenset((zone, str(c.get("name"))) for zone, part in (("deck", deck), ("mine", mine), ("seen", cards))
                              for c in part)
            if not guessed and any(
                    less <= there and known <= depth and (most or FULL) <= size for less, known, size in self._refused):
                raise NetTooLarge(most or FULL)
            with contextlib.suppress(NetTooLarge):
                built = super()._built(deck, mine, cards, depth, 2 * LARGE if guessed else most or FULL)
            if built is None and not guessed:
                self._refused.append((there, depth, most or FULL))
                gc.collect()
                raise NetTooLarge(most or FULL)  # (a new one: the first holds the unfinished net by its traceback)
            if built is not None and (not guessed or len(built[0].transitions) <= LARGE):
                return built
            limit = self._limits[decks] = min(limit - 1, 1) if built is not None else 0
            built = None
            gc.collect()  # (a net and its builder hold each other: they would stay until the next full collection)

    def _named(self, deck: Sequence[Mapping[str, Any]], mine: Sequence[Mapping[str, Any]],
               seen: Sequence[Mapping[str, Any]], depth: int) -> str:
        """What `_built` makes, for the store: all it reads."""
        decks = tuple(d.id for d in self.assumed)
        return NetStore.key([deck, mine, seen, self._wished], depth, self.light, LARGE,
                            [self._place.get(id(c), 0) for c in seen], self._limits.get(decks, len(decks)),
                            [os.environ.get(name) for name in READ_BY_TABLES])

    def _set_deck(self, cards: Sequence[Any]) -> None:
        main = [c for c in cards if not isinstance(c, Mapping)
                or not c.get("isSideboard") and c.get("section", "main") != "sideboard"]
        if self._deck and _names_of(main) == _names_of(self._deck):
            return  # (the next game of a match: the same cards, dealt again; their net stands)
        super()._set_deck(main)
        self._wished = _wished([c for c in cards if isinstance(c, Mapping)])

    def _listed(self, raw: Mapping[str, Any], player_id: str) -> tuple[
            frozenset[str], list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        key, mine, seen = super()._listed(raw, player_id)
        cards: dict[str, Mapping[str, Any]] = {}
        limit = self._limits.get(tuple(d.id for d in self.assumed), len(self.assumed))
        # the cards shown that a net cut to its size (`_built`) has only once they are: they make another net
        added: set[str] = set()
        shown = {_fold(_front(str(c.get("name") or ""))) for c in seen}
        for rank, deck in enumerate(self.assumed, 1):
            for card in deck.cards or []:
                if cards.setdefault(_fold(str(card["name"])), card) is card:
                    seen_now = _fold(_front(str(card["name"]))) in shown
                    self._place[id(card)] = 0 if seen_now else rank
                    if seen_now and rank > limit:
                        added.add(f"shown:{_fold(str(card['name']))}")
        if not cards:
            return key, mine, seen
        fronts = {_fold(_front(str(c["name"]))): c for c in cards.values()}
        for card in seen:
            name = str(card.get("name") or "")
            if _fold(name) not in cards and _fold(_front(name)) not in fronts:
                cards[_fold(name)] = card
        return key | frozenset(cards) | added, mine, list(cards.values())

    def _holdings(self, decision: Decision, net: Any, marking: Mapping[str, float]) -> Holdings | None:
        holdings = super()._holdings(decision, net, marking)
        if holdings is None or not self.assumed:
            return holdings
        seen = cards_seen(decision.game.raw, decision.player_id)
        lists = [d.copies for d in self.assumed if not d.partial]
        if not lists:
            return holdings  # (how many copies the deck has of the cards seen earlier is not known)
        copies = {name: float(max(0, round(sum(c.get(name, 0) for c in lists) / len(lists)) - seen[_front(name)]))
                  for name in holdings.copies}
        return replace(holdings, copies=copies)


def _state_of(card: Mapping[str, Any], raw: Mapping[str, Any]) -> str:
    """What sets a permanent apart from another copy of its card."""
    counters = card.get("counters") or {}
    parts = ["tapped" if card.get("tapped") else "untapped", *(["summoning sick"] if card.get("summoningSick") else []),
             *(f"{n} {name}" for name, n in sorted(counters.items()) if n),
             *([f"{card['damageMarked']} damage"] if card.get("damageMarked") else []),
             *(f"with {_front(str(c.get('name') or _definition(c).get('name')))}" for p in raw.get("players") or []
               for c in p.get("battlefield") or [] if c.get("attachedTo") and c.get("attachedTo") == card.get("instanceId")),
             *(["used this turn"] if any(f"{kind}:turn:{raw.get('turnNumber')}" in (card.get("flags") or ()) for kind in ONCE_PER_TURN_FLAGS)
               else [])]
    return ", ".join(parts)


@dataclass(frozen=True)
class _Played:
    """A turn of mine played to its end."""
    dealt: Mapping[str, float]
    """The hidden cards of its deal."""
    path: Sequence[tuple[Any, str, int]]
    """Each of its moves: the position it was made at (`marking_key`), its transition, and the steps before it."""
    ends: Sequence[Mapping[str, float]]
    """Where it ended, and where nothing more came (the last spells still in hand), if it did."""
    won: bool
    way: Bras
    """The way to play it followed."""
    steps: Sequence[Step] | None
    """All it did, when nothing in it was drawn: the same for any library."""


@dataclass(frozen=True)
class _AllIn:
    """Turns of mine played to their end (`TurnTreeAgent._all_in`), this one and my next: by way to play them (`Bras`), the
    score of each game and whether it was won. A first move is worth its best way: the ways tried are not a sample of
    what will be played."""
    now: Mapping[str, Mapping[Bras, list[tuple[float, bool]]]]
    later: Mapping[Bras, list[tuple[float, bool]]]
    firsts: Mapping[str, tuple[Sequence[Step], dict[str, float]]]
    sure: _Played | None
    """A game won with nothing drawn, whose steps can be read as a line."""

    def this_turn(self, first: str, value: float) -> tuple[float, float, int]:
        """(score, odds, games) of its best way. `value`: what the move is worth otherwise."""
        return self._best(self.now[first], [x for ways in self.now.values() for games in ways.values() for x in games], value)

    def next_turn(self, value: float) -> tuple[float, float, int]:
        return self._best(self.later, [x for games in self.later.values() for x in games], value) if self.later else (0.0, 0.0, 0)

    @staticmethod
    def _best(ways: Mapping[Bras, list[tuple[float, bool]]], every: list[tuple[float, bool]], value: float) -> tuple[float, float, int]:
        """A way with few games is read with the games of the others, and those with `value`: `ALL_IN_PRIOR` games each."""
        mean = (sum(s for s, _ in every) + ALL_IN_PRIOR * value) / (len(every) + ALL_IN_PRIOR)
        return max(((sum(s for s, _ in games) + ALL_IN_PRIOR * mean) / (len(games) + ALL_IN_PRIOR), sum(w for _, w in games) / len(games),
                    len(games)) for games in ways.values())


class TurnTreeAgent(NetValueAgent):
    """Playbook v5 (the module's docstring)."""

    def __init__(self, fallback: Agent, *, seconds: float = 10.0, knows: str = "known", turns: int = TURNS) -> None:
        super().__init__(fallback, max_ms=1000 * seconds, planner=_TreePlanner(fallback), ponder=False,
                         development=True)
        self.turn_ms = None  # (`DEEPDECK_NET_VALUE_TURN_MS` is for v3.2 and v4: this one has its own time)
        self.knows = knows
        self.turns = turns
        self.full_ms = 1000 * seconds
        self.decks: dict[str, DeckList] = {}
        """Each seat's list, by player id."""
        self.library: list[DeckList] = []
        self.guess: list[tuple[float, DeckList]] = []
        self._game: dict[str, tuple[int, Mapping[str, Any]]] = {}
        """The opponent's cards seen in this game: by front name, the most copies at once and the card."""
        self._earlier: dict[str, tuple[int, Mapping[str, Any]]] = {}
        """The same for the earlier games against this opponent ("discover")."""
        self._meter = LoopMeter()
        """What one cycle of the loop I play brings (the Engine may replay it)."""
        self.tree: dict[str, Any] | None = None
        """What the last decision's playouts said."""
        self._looked: tuple[int, str] | None = None
        """The last main phase weighed: its turn and step."""
        self._cost = 0.15
        """The seconds of a playout, from the last decision's."""
        self._tried: _Tried | None = None
        self._gone: tuple[int, int] = (0, 0)
        self._went: list[_Played] = []
        self._deal = 0
        """The turns played to their end from the turn's last decision (`_all_in`)."""
        self.store = store_here()
        """The nets kept on disk; None: none is."""
        self._ids: dict[str, set[str]] = {}
        """The ids of the cards each seat brought: which seat is mine, before the game says so."""
        self._at: tuple[Decision, _Seat, Mapping[str, float]] | None = None
        self._refused: str | None = None
        """Why the line asked for last was not offered (`_offered`)."""
        self._after: dict[str, tuple[PetriNet, tuple[Step, ...]]] = {}
        """By the Engine action that makes a line's mana first (`_offered`): the steps left once it is done."""
        self._owed: tuple[tuple[Any, ...], PetriNet, tuple[Step, ...]] | None = None
        """What the mana just made is for, and where the game was (`_paid_for`)."""
        self._makes: tuple[str, dict[str, list[dict[str, Any]]]] = "", {}
        """The mana abilities the Engine offers for each card opened at this decision (`_covered`)."""
        self._trees: dict[int, tuple[Any, TurnTree]] = {}
        self.hands: OpeningHands | HandsAtHand | None = None
        self.hands_first: OpeningHands | HandsAtHand | None = None
        """The same when I play first: no draw on my first turn."""
        self._hands_of: Counter[str] = Counter()
        """The deck `hands` was made for."""
        self.submits = os.environ.get(PROPOSES) != "0"
        self.stake = float(os.environ.get(STAKE) or 0) / 100
        """The chance of winning that is not worth more thinking (`STAKE`)."""
        """Whether to declare `prioritySubmissions` (`local_batch._runner`)."""
        self._bottom: list[str] = []
        """The cards to put on the bottom of the hand just kept."""
        self._naming: tuple[str, str] | None = None
        """The card of mine last weighed that chooses a name as it enters, and its best name."""

    def face(self, decks: Mapping[str, Sequence[Mapping[str, Any]]], library: Sequence[DeckList],
             again: bool = False) -> None:
        """The lists at the table, before a game, and the decks to guess from. In "discover" the list at the
        table is never read; what the last game showed is kept when it was against the same deck (`again`:
        the next game of a series)."""
        self._ids = {p: {str(c.get("id")) for c in cards} for p, cards in decks.items()}
        self.decks = {p: deck_list(p, cards, counted=False) for p, cards in decks.items()} if self.knows == "known" else {}
        self.library = list(library) if self.knows == "discover" else []
        if again:
            self._game_over()
            return
        self._game, self._earlier = {}, {}
        self.guess = []
        self._assume([])

    def _game_over(self) -> None:
        """The cards this game showed are known in the next ones."""
        for name, (n, card) in self._game.items():
            self._earlier[name] = (max(n, self._earlier.get(name, (0, card))[0]), card)
        self._game = {}

    def _seen_earlier(self) -> list[DeckList]:
        """The cards of the earlier games, for a deck that looks like none of the library's."""
        if not self._earlier:
            return []
        cards = [card for _, card in self._earlier.values()]
        copies = Counter({str(card["name"]): n for n, card in self._earlier.values()})
        return [DeckList("seen:" + "|".join(sorted(self._earlier)), copies, lambda: cards, cards, True, True)]

    def _assume(self, decks: list[DeckList]) -> None:
        planner = self.planner
        assert isinstance(planner, _TreePlanner)
        if [d.id for d in decks] != [d.id for d in planner.assumed]:
            planner.assumed = decks

    def _learn(self, raw: Mapping[str, Any], player_id: str) -> None:
        """What the opponent plays, as far as I may know."""
        if self.knows == "known":
            other = next((d for p, d in self.decks.items() if p != player_id), None)
            if other is not None and other.ready(wait=True):
                self.guess = [(1.0, other)]
                self._assume([other])
            return
        shown = {_front(str(c["name"])): c for c in definitions_seen(raw, player_id)}
        seen = cards_seen(raw, player_id)
        for name, n in seen.items():
            self._game[name] = (max(n, self._game.get(name, (0, None))[0]), shown[name])
        if not seen and self.guess:
            return  # (the next game of a match: it faces the deck it saw in the last one)
        seen |= Counter({name: n for name, (n, _) in self._earlier.items()})
        found = likely(seen, self.library) if seen else []
        best = found[:GUESSES]
        if not best or sum(w for w, d in found if _same(d, best[0][1])) < SURE:
            best = []
        best = [(w, d) for w, d in best if w >= best[0][0] / 5]
        if all([d.ready() for _, d in best]):  # (every one asked for)
            total = sum(w for w, _ in best)
            self.guess = [(w / total, d) for w, d in best]
            self._assume([d for _, d in best] or self._seen_earlier())

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        """The net of both decks and its tables, made before the game: it takes seconds."""
        await super().analyze_starting_situation(observation, known_deck)
        planner = self.planner
        if any(c.get("rules") for c in known_deck):
            deck = planner._deck
            planner._set_deck(known_deck)
            if planner._deck is not deck:
                self._forget_ahead()
            self._find_lines()
        ids = {str(c.get("id")) for c in known_deck}
        mine = next((p for p, cards in self._ids.items() if ids and ids <= cards), "")
        self._learn(observation, mine)
        job = self._asked(observation, mine)
        until = time.perf_counter() + PREPARE_SECONDS
        while job is not None and not job.done and time.perf_counter() < until:
            await asyncio.sleep(0.05)
        self._collect()
        try:
            self._open_hands()
        except Exception as error:  # noqa: BLE001 - Playbook v2 takes the mulligans then
            self._note(error)

    def _open_hands(self) -> None:
        """What a mulligan of my deck is worth, once per deck."""
        planner = self.planner
        assert isinstance(planner, _TreePlanner)
        deck = _names_of(planner._deck)
        if deck == self._hands_of or sum(deck.values()) < 2 * HAND:
            return
        self.hands = self.hands_first = None
        self._hands_of = deck
        rules = {str(c.get("name")): c for c in planner._deck}
        hidden = {"name": "Hidden card", "typeLine": ""}
        first = list(deck.elements())[:HAND]
        seats: list[dict[str, Any]] = [
                 {"id": seat, "life": 20, "hand": hand, "handCount": HAND, "libraryCount": sum(deck.values()) - HAND,
                  "library": [{**hidden, "instanceId": f"{seat}{i}"} for i in range(sum(deck.values()) - HAND)],
                  "battlefield": [], "graveyard": [], "exile": [], "manaPool": {}, "landPlaysRemaining": 1}
                 for seat, hand in (("me", [{"instanceId": f"h{i}", "owner": "me", "controller": "me", "definition": rules[n]}
                                            for i, n in enumerate(first)]),
                                    ("them", [{**hidden, "instanceId": f"o{i}"} for i in range(HAND)]))]
        raw = {"turnNumber": 1, "activePlayer": 0, "step": "untap", "stack": [], "players": seats,
               "combat": {"attackers": [], "blockers": []}}
        asked = Decision("opening", "me", {"id": "opening", "kind": "priority", "playerId": "me", "options": []}, Game(raw, "me"))
        self._started, self._budget = time.perf_counter(), 1000 * MULLIGAN_SECONDS
        assumed, planner.assumed = planner.assumed, []  # (the net of my deck alone)
        self.parts = False  # (and all of it: the draws are weighed)
        try:
            with self.ahead.held(), self.near.held():
                seat = self._seat(asked)
                mine = [c for c in planner._deck if c.get("name")]
                tree = TurnTree(self._search(seat.net, seat.andor).e, Counter(), mine, [])
                tree.combats = 0
                second, starter = (OpeningHands(tree, seat.marking, deck, first=starts) for starts in (False, True))
                for weighed in (second, starter):
                    weighed.prepare(MULLIGAN_SECONDS / 2)
                self.hands, self.hands_first = second, starter
        except _NoNet:
            self.value_counters["mulligan.noNet"] += 1
            with self.ahead.held(), self.near.held():
                made = self._hands_at_hand(raw)
                ways = [HandsAtHand(made, deck, first=starts) for starts in (False, True)]
                prepare_at_hand(ways, 2 * MULLIGAN_SECONDS)  # (each hand needs its net)
            self.hands, self.hands_first = ways
        finally:
            self.parts = True
            planner.assumed = assumed

    def _hands_at_hand(self, raw: Mapping[str, Any]) -> Callable[[frozenset[str]], tuple[TurnTree, dict[str, float]]]:
        """By the cards of a hand, the playouts on a net of what it can reach (`HandsAtHand`), and `raw` on that net.
        The last one is kept."""
        planner, lines = self.planner, self._lines
        cards = [c for c in planner._deck if c.get("name")]
        kept: list[Any] = [None, None]

        def made(hand: frozenset[str]) -> tuple[TurnTree, dict[str, float]]:
            if kept[0] != hand:
                reach = hand | {name for c in cards if str(c["name"]) in hand for name in cards_it_finds(c, cards)}
                lands = {str(c["name"]) for c in cards if "Land" in str(c.get("typeLine") or "")}
                mana = 1 + len(hand & lands)
                soon = {str(c["name"]) for c in cards if str(c["name"]) in hand and _mana_value(c) <= mana}
                sizes = [reach | lands, hand | lands, soon | lands, soon | hand & lands]  # (the first small enough)
                for there in sizes:
                    part = [c for c in cards if str(c["name"]) in there]
                    with contextlib.suppress(NetTooLarge):
                        built = planner._built(part, [], [], planner._known_depth, HAND_LARGE if there is not sizes[-1] else None)
                        break
                else:
                    raise _NoNet
                ready = _Ready(built, lines=lines)
                marking = marking_from_decision(ready.built[0], {"playerId": "me", "observation": raw}, decks={"me": cards})
                ready = self._fitted(ready, marking)
                assert ready.search is not None
                tree = TurnTree(ready.search.e, Counter(), cards, [])
                tree.combats = 0
                kept[:] = hand, (tree, marking)
                self.value_counters["mulligan.atHand"] += 1
            found: tuple[TurnTree, dict[str, float]] = kept[1]
            return found

        return made

    async def _answer(self, decision: Decision) -> DecisionResponse:
        if decision.deferred and not self.planner._deck:
            await decision.list_all()  # (Playbook v2 decides)
        if (decision.choice or {}).get("decisionId") == LOOP_SHORTCUT_ITERATIONS and self.planner._line is None:
            counted = loop_shortcut_response(decision, self._meter)
            if counted is not None:
                return counted
        planned = self.planner.counters["planned.spellColours"]
        response = await super()._answer(decision)
        if (decision.choice or {}).get("kind") == "cardSelection":
            try:
                return self._dug(decision) or response
            except Exception as error:  # noqa: BLE001 - Playbook v2's choice stands
                self._note(error)
                return response
        if decision.kind in ("replacementChoice", "resolutionChoice"):
            try:
                named = self._legend_kept(decision) or self._name_chosen(decision)
            except Exception as error:  # noqa: BLE001 - Playbook v2's choice stands
                self._note(error)
                named = None
            if named is not None:
                return named
            if decision.kind == "resolutionChoice" and planned == self.planner.counters["planned.spellColours"]:
                try:
                    return self._mana_chosen(decision) or response
                except Exception as error:  # noqa: BLE001 - Playbook v2's choice stands
                    self._note(error)
                    return response
        if decision.kind == "replacementChoice":
            return self._entered(decision) or response
        if decision.kind not in ("mulligan", "mulliganBottom") or self.hands is None:
            return response  # (Playbook v2 is asked first all the same: it follows the games)
        try:
            return (self._opening(decision, self.hands) if decision.kind == "mulligan" else self._sent_down(decision)) or response
        except Exception as error:  # noqa: BLE001 - Playbook v2's choice stands
            self._note(error)
            return response

    def _entered(self, decision: Decision) -> DecisionResponse | None:
        """"You may pay 2 life. If you don't, it enters tapped": as the line that put the land into play has it."""
        planned = self.planner._entry
        pay = next((a for a in decision.actions if a.kind == "payLife"), None)
        keep = next((a for a in decision.actions if a.kind != "payLife"), None)
        if planned is None or pay is None or keep is None or \
                _front(str(_card_name(decision, str(pay.card_instance_id)))) != _front(planned[0]):
            return None
        self.planner._entry = None
        self.value_counters["entry.paid" if planned[1] else "entry.tapped"] += 1
        said = f"{planned[0]} enters {'untapped, its life paid' if planned[1] else 'tapped'}: the line played has it so."
        self._explanation = {"kind": decision.kind, "choice": "pay" if planned[1] else "tapped", "reason": said,
                             "netPlan": {"model": "turn-tree-v5"}}
        return decision.choose(pay if planned[1] else keep)

    def _opening(self, decision: Decision, hands: OpeningHands | HandsAtHand) -> DecisionResponse | None:
        """Keep, or take a mulligan; None to leave it to Playbook v2."""
        if self.hands_first is not None and str(decision.game.raw.get("activePlayer")) in self._seat_names(decision):
            hands = self.hands_first
        self._bottom = []
        cards = [str(c.name) for c in decision.game.me.hand]
        taken = decision.request_id.rsplit(":", 1)[-1]
        size = HAND - int(taken) if taken.isdigit() else 0
        keep, again = decision.first("keepHand"), decision.first("takeMulligan")
        if keep is None or size < 1 or len(cards) != HAND or Counter(cards) - hands.deck or \
                str(decision.game.raw.get("gameMode", "")).casefold() in FREE_MULLIGANS:
            return None
        self._started, self._budget = time.perf_counter(), self._allowed()
        found = hands.weigh(cards, size, seconds=self._left())
        if found is None:  # (no time to play it out: kept, the cards for the bottom as the net reads them)
            self.value_counters["mulligan.short"] += 1
            self._bottom = hands.splits(cards, size, 1)[0][1]
            self._explanation = {"kind": decision.kind, "choice": "keepHand", "reason": "Keep: there was no time to play this hand out.",
                                 "netPlan": {"model": "turn-tree-v5", "bottom": self._bottom}}
            return decision.choose(keep)
        worth, bottom = found
        other = hands.after.get(size - 1)
        kept = again is None or size <= SMALLEST or other is None or not clearly_worse(worth, other)
        self.value_counters["mulligan.kept" if kept else "mulligan.taken"] += 1
        self._bottom = bottom if kept else []
        against = f"; a mulligan to {size - 1} is worth {other.mean:+.0%} (±{other.error:.0%})" if other is not None else ""
        said = f"{'Keep' if kept else 'Mulligan'}: these cards are worth {worth.mean:+.0%} (±{worth.error:.0%}, {worth.playouts} playouts){against}."
        self._explanation = {"kind": decision.kind, "choice": "keepHand" if kept else "takeMulligan", "reason": said,
                             "netPlan": {"model": "turn-tree-v5", "hand": round(worth.mean, 3), "playouts": worth.playouts,
                                         "mulligan": None if other is None else round(other.mean, 3), "bottom": self._bottom}}
        action = keep if kept or again is None else again
        return decision.choose(action)

    def _mana_chosen(self, decision: Decision) -> DecisionResponse | None:
        """The mana a spell of mine adds, in the colours its controller chooses as it resolves, when no plan cast it for
        some (a copy, a spell cast for free): each choice played out from the position with that mana."""
        offered = {"".join(map(str, made)): a for a in decision.actions
                   if isinstance(made := (a.raw.get("decisions") or {}).get("manaChoice"), list)}
        if len(offered) < 2 or len(offered) != len(decision.actions):
            return None
        self._started, self._budget = time.perf_counter(), self._allowed()
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**decision.game.raw, "stack": []}, decision.player_id))
        seat = self._seat(bare)
        tree, root = self._tree(seat, decision), dict(seat.marking)

        def holding(made: str, m: Mapping[str, float]) -> dict[str, float]:
            out = {**m, "mana:me": m.get("mana:me", 0.0) + len(made)}
            for colour in made:
                out[f"mana:me:{colour}"] = out.get(f"mana:me:{colour}", 0.0) + 1
            return out

        def play(made: str, deal: Any) -> Partie:
            def opened() -> tuple[Any, Any]:
                m, order = tree.melange(root, deal)
                return tree.net.settle(holding(made, m)), order
            return Partie(tree, root, opened, self.turns)

        prior = {made: float(tree.note(root, holding(made, root), "me")) for made in offered}
        self.value_counters["mana.weighed"] += 1
        found = self._explore(tree, prior, play, bare, root, {k: f"Add {k}" for k in offered}) or prior
        best = max(found, key=lambda k: found[k])
        self._explanation = {"kind": decision.kind, "choice": offered[best].label or best, "reason": f"Add {best}: " + ", ".join(
            f"{found[k]:+.3f} ({k})" for k in sorted(found, key=lambda k: -found[k])[:4]) + ".", "netPlan": {"model": V5}}
        return decision.choose(offered[best])

    def _legend_kept(self, decision: Decision) -> DecisionResponse | None:
        """The copy of a legendary permanent to keep (CR 704.5j): each one played out over the next turns, the others
        in their owners' graveyards. None for another choice."""
        offered = {str(kept): a for a in decision.actions
                   if (kept := (a.raw.get("decisions") or {}).get("legendRuleKeep")) is not None}
        if len(offered) < 2:
            return None
        self.max_ms = self.full_ms  # (as much as a play: what stays may be the reason of the play)
        self._started, self._budget = time.perf_counter(), self._allowed()
        left: dict[str, Decision] = {}
        said: dict[str, str] = {}
        for kept in offered:
            players: list[dict[str, Any]] = [{**p, "battlefield": list(p.get("battlefield") or []), "graveyard": list(p.get("graveyard") or [])}
                                             for p in decision.game.raw.get("players") or []]
            owners = {str(p.get("id")): p for p in players}
            for player in players:
                for card in [c for c in player["battlefield"] if str(c.get("instanceId")) in offered]:
                    if str(card.get("instanceId")) == kept:
                        said[kept] = _state_of(card, decision.game.raw)
                        continue
                    player["battlefield"].remove(card)
                    if not _definition(card).get("isToken"):
                        owners.get(str(card.get("owner") or card.get("ownerId")), player)["graveyard"].append(card)
            raw = {**decision.game.raw, "players": players, "stack": []}
            left[kept] = Decision(decision.request_id, decision.player_id, decision.raw, type(decision.game)(raw, decision.player_id))
        alike = {state: kept for kept, state in reversed(said.items())}  # (one of each state)
        if len(alike) < 2:
            return None
        first = next(iter(alike.values()))
        seat = self._seat(left[first])
        tree, root = self._tree(seat, left[first]), dict(seat.marking)
        roots = {kept: root if kept == first else self.planner._marking(seat.net, left[kept]) for kept in alike.values()}

        def play(key: str, deal: Any) -> Partie:
            return Partie(tree, root, lambda: tree.melange(roots[key], deal), self.turns)

        self.value_counters["legend.weighed"] += 1
        means = self._explore(tree, dict.fromkeys(roots, 0.0), play, left[first], root, said)
        if means is None:
            return None
        best = max(means, key=lambda k: (round(means[k], 6), not said[k].startswith("tapped")))  # (alike so far: the one ready to act)
        self._explanation = {"kind": decision.kind, "choice": best, "reason": f"Keep the copy that is {said[best]}: " + ", ".join(
            f"{means[k]:+.2f} ({said[k]})" for k in sorted(means, key=lambda k: -means[k])) + " over the next turns.",
                             "netPlan": {"model": V5}}
        return decision.choose(offered[best])

    def _name_chosen(self, decision: Decision) -> DecisionResponse | None:
        """The card name (or the creature type) a card of mine asks for: the one that adds the most to the net's score
        (`net_naming`). None for another choice."""
        ids = ("chosenCreatureType", "chosenCardName", "resolutionCardName")
        offered: dict[str, Action] = {}
        for action in decision.actions:
            said = next((v for i in ids if (v := (action.raw.get("decisions") or {}).get(i)) is not None), None)
            if said:
                offered[str(said[0] if isinstance(said, list) else said)] = action
        card = decision.raw.get("sourceCard") or {}
        source = _definition(card)
        does = what_it_does(source) if offered else None
        if does is None:
            return None
        self.max_ms = self.full_ms  # (as much as a play: it lasts as long as the card)
        self._started, self._budget = time.perf_counter(), self._allowed()
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**decision.game.raw, "stack": []}, decision.player_id))
        seat = self._seat(bare)
        tree, name = self._tree(seat, decision), str(source.get("name"))
        tree.noms = {}
        answers = {k: decision.choose(a) for k, a in offered.items()}
        if decision.raw.get("statedCardNames") is True and does != "shrinks":
            # any other card I know they may have (or, of my library, I): the Engine offers the names in sight only
            for k in nameable(source, {**tree.cartes["me"], **tree.cartes["opponent"]}):
                answers.setdefault(k, DecisionResponse(action_id=f"{STATED}{k}"))
        root = entering(seat.net, name, seat.marking) if decision.kind == "replacementChoice" else dict(seat.marking)
        target = target_of(decision.game.raw, decision.player_id, str(card.get("instanceId")))
        deals = self._deals(bare, root)

        def opened(key: str, deal: Any) -> tuple[Any, Any]:
            m, order = tree.melange(root, deal)
            m, order = applied(tree, m, order, does, name, key, target, source)
            return tree.net.settle(m), order

        found = self._gains(tree, root, answers, deals, lambda key, deal: Partie(tree, root, lambda: opened(key, deal), self.turns),
                            lambda key, deal: meets(tree, root, does, name, key, target, deal, self.turns), bare,
                            name if does == "keeps" else None)
        planned, self._naming = self._naming, None
        theirs = {f for _, deck in self.guess for c in deck.copies for f in faces(c)}

        def often(key: str) -> tuple[bool, int]:
            return key in theirs or does == "shrinks", sum(meets(tree, root, does, name, key, target, deals(i), self.turns)
                                                           for i in range(LOOKED))

        if found or planned is None or planned[0] != name or planned[1] not in answers:
            # between names the score does not tell apart, the opponent's card met the most often
            best = max(answers, key=lambda k: (round(found.get(k, 0.0), 6), planned == (name, k), *often(k), k))
            shown = sorted(found, key=lambda k: -found[k])[:4]
            said = f"{best}: {found.get(best, 0.0):+.3f} against no name. " + ", ".join(f"{k} {found[k]:+.3f}" for k in shown)
        else:
            best, said = planned[1], f"{planned[1]}: the name the play of {name} was made for."
        self.value_counters["name.weighed"] += 1
        self._explanation = {"kind": decision.kind, "choice": best, "reason": said, "netPlan": {"model": "turn-tree-v5"}}
        return answers[best]

    def _gains(self, tree: TurnTree, root: Mapping[str, float], names: Iterable[str], deals: Callable[[int], Any],
               play: Callable[[str, Any], Partie], met: Callable[[str, Any], bool], decision: Decision,
               kept: str | None = None) -> dict[str, float]:
        """What each name adds to the net's score, over what no name leaves, on the same deals; nothing when the time
        was too short to play them. In a deal with no card a name reaches, its game is the one with no name. `kept`: the
        card of mine that keeps the name, which then changes nothing until the card it names is played (`Suivie`)."""
        plain: dict[int, Partie] = {}

        def game(key: str, deal: Any) -> Partie:
            simple = plain.get(id(deal))
            if simple is None:
                simple = plain[id(deal)] = play(NONE, deal)
            if key == NONE or not met(key, deal):
                return simple
            return play(key, deal) if kept is None else Suivie(
                simple, partial(among, key), partial(with_name, tree.net, kept, key), play(key, deal).ouvre)

        names = list(names)
        reached = [n for n in names if any(met(n, deals(i)) for i in range(LOOKED))]
        if not reached:
            return dict.fromkeys(names, 0.0)
        means = self._explore(tree, dict.fromkeys([NONE, *reached], 0.0), game, decision, root, {NONE: "no name"}, deals=deals)
        return {} if means is None else {n: means.get(n, means[NONE]) - means[NONE] for n in names}

    def _best_naming(self, tree: TurnTree, seat: _Seat, decision: Decision, root: dict[str, float],
                     moves: dict[str, Line]) -> dict[str, Line]:
        """The moves, a card of mine that chooses a name as it enters choosing its best one: the card is worth what
        that name makes it worth, played now or later (`TurnTree.noms`)."""
        transitions = seat.net.transitions
        tree.noms = {}

        def naming(line: Line, name: str) -> Line:
            steps = tuple(replace(x, transition=f"{x.transition}{NAMING}{name}") if transitions[x.transition].card == card
                          and name in dict(transitions[x.transition].provenance.get("names") or ()) else x for x in line.steps)
            place = f"named:me:{card}:{name}"
            return line if steps == line.steps else replace(
                line, steps=steps, position={**line.position, place: line.position.get(place, 0.0) + 1})

        def followed(line: Line, name: str, deal: Any) -> Partie:
            return tree.suite(naming(line, name) if name else line, root, deal, self.turns)

        def met(card: str, name: str, deal: Any) -> bool:
            return meets(tree, root, "keeps", card, name, "opponent", deal, self.turns)

        asked = {str(t.card): (line, dict(t.provenance["names"])) for line in reversed(moves.values()) for x in line.steps
                 if (t := transitions[x.transition]).provenance.get("names")}
        for card, (line, places) in asked.items():
            names = [n for n in places if decision.raw.get("statedCardNames") is True or _in_sight(root, n)]
            budget = self._budget
            self._budget -= 1000 * (1 - NAMING_SHARE) * max(0.0, self._left())
            try:
                found = self._gains(tree, root, names, self._deals(decision, root), partial(followed, line),
                                    partial(met, card), decision, card)
            finally:
                self._budget = budget
            best = max(found, key=lambda k: found[k], default=NONE)
            if found and found[best] > 0:
                self._naming = (card, best)
                tree.noms["me", card] = places[best]
                moves = {k: naming(li, best) for k, li in moves.items()}
        return moves

    def _dug(self, decision: Decision) -> DecisionResponse | None:
        """The cards to take among those a dig shows ("look at the top five cards, put two of them into your hand"):
        each choice played out over the next turns, the others gone from the top of my library. None for another
        choice."""
        choice, source = decision.choice or {}, (decision.raw.get("sourceCard") or {}).get("definition") or {}
        asked = str(choice.get("decisionId") or "")
        found = next(((index, j, take) for index, rule in enumerate(source.get("rules") or []) if (dig := _dig(rule)) is not None
                      for j, take in enumerate(dig.takes) if asked == take.id or asked.endswith(f":{take.id}")), None)
        shown = [str(i) for i in choice.get("candidateCardInstanceIds") or []]
        if decision.kind != "resolutionChoice" or found is None or len(shown) < 2:
            return None
        index, j, _ = found
        self.max_ms = self.full_ms  # (as much as a play: what is taken is the play)
        self._started, self._budget = time.perf_counter(), self._allowed()
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**decision.game.raw, "stack": []}, decision.player_id))
        seat = self._seat(bare)
        tree, root = self._tree(seat, decision), dict(seat.marking)
        dug = f"me:{source.get('name')}:{index}"
        moves = tree.fouilles.get(dug, {}).get(j, {})
        named = {i: _front(str(_card_name(decision, i))) for i in shown}
        count = min(int(choice.get("maximum", 1)), len(shown))
        if count < 1 or any(named[i] not in moves for i in shown):
            return None
        options = {" + ".join(sorted(named[i] for i in ids)): ids for ids in itertools.combinations(shown, count)
                   if admits(choice, ids)}
        if len(options) < 2:
            return None

        def opened(key: str, deal: Any) -> tuple[Any, Any]:
            m, order = tree.melange(root, deal)
            # the cards shown are no longer the top ones: taken, or put away
            m = {p: v for p, v in m.items() if p != "known:me" and not p.startswith("top:me:")}
            m.update({f"digReq:{dug}:{j}": float(count), f"digLeft:{dug}": float(count)})
            for i in options[key] if moves[named[options[key][0]]].provenance.get("milled") else ():
                # milled already: the net takes them from the library as it mills
                for place, step in ((f"lib:me:{named[i]}", 1.0), ("lib:me", 1.0), (f"gy:me:{named[i]}", -1.0), ("gy:me", -1.0)):
                    m[place] = max(0.0, m.get(place, 0.0) + step)
            for i in options[key]:
                m = dict(tree.net.fire(m, moves[named[i]]))
            mine = list(order["me"])
            for name in named.values():
                if name in mine:
                    mine.remove(name)
            taken = Counter(named[i] for i in options[key])
            order["me"] = mine + list((Counter(named.values()) - taken).elements())
            return tree.net.settle(m), order

        def play(key: str, deal: Any) -> Partie:
            return Partie(tree, root, lambda: opened(key, deal), self.turns)

        self.value_counters["dig.weighed"] += 1
        means = self._explore(tree, dict.fromkeys(options, 0.0), play, bare, root, {k: f"Take {k}" for k in options})
        if means is None:
            return None
        best = max(means, key=lambda k: means[k])
        self._explanation = {"kind": decision.kind, "choice": best, "reason": f"Take {best}: " + ", ".join(
            f"{means[k]:+.2f} ({k})" for k in sorted(means, key=lambda k: -means[k])) + " over the next turns.",
                             "netPlan": {"model": V5}}
        return decision.choose_cards(*options[best])

    def _sent_down(self, decision: Decision) -> DecisionResponse | None:
        """The next card the hand was kept without."""
        for name in self._bottom:
            action = next((a for a in decision.actions_of("bottomCard")
                           if getattr(decision.card_for(a), "name", None) == name), None)
            if action is not None:
                self._bottom.remove(name)
                self._explanation = {"kind": decision.kind, "choice": action.label or action.id,
                                     "reason": f"{name} goes to the bottom: the hand was kept without it.",
                                     "netPlan": {"model": "turn-tree-v5"}}
                return decision.choose(action)
        return None

    def _asked(self, raw: Mapping[str, Any], player_id: str) -> Job | None:
        """As `NetValueAgent._asked`, tables included even before the game: they do not depend on the position
        (nothing is pruned)."""
        planner = self.planner
        key, mine, seen = planner._listed(raw, player_id)
        if key in planner._nets or key in self._failed:
            return None
        assert isinstance(planner, _TreePlanner)
        deck, lines, depth, store = planner._deck, self._lines, planner._known_depth, self.store
        named = planner._named(deck, mine, seen, depth) if store is not None else ""

        def make() -> _Ready:
            found = store.load(named) if store is not None else None
            if found is not None:
                self.value_counters["net.stored"] += 1
                built, andor = found
                return self._fitted(_Ready(built, andor=andor, lines=lines))
            ready = _Ready(planner._built(deck, mine, seen, depth), lines=lines)
            if store is not None:
                ready.andor = planner._tables(ready.built[0])
                store.save(named, (ready.built, ready.andor))  # (before the compiled net is attached: it stays out)
            return self._fitted(ready)

        return self.ahead.ask((id(deck), key, True), make)

    async def on_game_start(self, game: Any, known_deck: list[dict[str, object]]) -> None:
        self._trees.clear()
        self._tried = None
        self._game_over()
        self._learn(game.raw, game.player_id)
        await super().on_game_start(game, known_deck)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self.tree = self._at = None
        self._after = {}
        began = time.perf_counter()
        self._meter.observe(decision)
        try:
            self._learn(decision.game.raw, decision.player_id)
        except Exception as error:  # noqa: BLE001 - the cards seen are enough to play
            self._note(error)
        mine = str(decision.game.raw.get("activePlayer")) in self._seat_names(decision)
        main = decision.kind == "priority" and "Main" in str(decision.game.step)
        self.max_ms = self.full_ms if decision.kind == "mulligan" or \
            decision.kind == "priority" and (mine and main or decision.game.raw.get("stack")) \
            else min(self.full_ms, ELSEWHERE_MS)
        response = await super().make_decision(decision)
        rest = self._after.get(str(response.action_id))
        self._owed = None if rest is None else (_spot(decision), *rest)
        if self.tree is not None:
            base = self._explanation or {}
            plan = base.get("netPlan")
            self._explanation = {**base, "netPlan": {**(plan if isinstance(plan, dict) else {}), "tree": self.tree}}
        self._forget()
        self._trace(decision, response, time.perf_counter() - began)
        return response

    def _forget(self) -> None:
        """Drop the nets of the cards seen earlier, and their tables: each new card seen makes a net, and a long
        game kept them all, gigabytes. The last ones stay, and the one the decision was read on."""
        planner = self.planner
        used = self._at[1].net if self._at is not None else None
        size = dropped = 0
        whole = [k for k in reversed(planner._nets) if AT_HAND not in k]
        small = [k for k in reversed(planner._nets) if AT_HAND in k]
        # (a net of the cards at hand never takes the place of a whole one: the last is enough beside it)
        ranked = [*enumerate(whole), *((i if not whole or not i else KEPT_NETS, k) for i, k in enumerate(small))]
        for back, key in ranked:
            full = planner._nets[key][0]
            size += len(full.transitions)
            if not back or back < KEPT_NETS and size <= KEPT_TRANSITIONS:
                continue
            pruned = planner._pruned.get(id(full))
            nets = [full] if pruned is None else [full, pruned.net]
            if any(net is used for net in nets):
                continue
            del planner._nets[key]
            dropped += len(full.transitions)
            if self._tried is not None and self._tried.net in nets:
                self._tried = None
            planner._pruned.pop(id(full), None)
            for net in nets:
                for tables in (planner._andor, self._attached, self._searches, self._trees):
                    tables.pop(id(net), None)
        if dropped > LARGE:
            full = pruned = nets = None  # type: ignore[assignment]
            gc.collect()

    def _trace(self, decision: Decision, response: DecisionResponse, seconds: float) -> None:
        """One line per decision in the file `DEEPDECK_AGENT_TRACE` names, to follow a game as it is played."""
        path = os.environ.get(TRACE)
        if not path:
            return
        told = self._explanation or {}
        plan = told.get("netPlan")
        line = {"turn": decision.game.turn, "step": decision.game.step, "kind": decision.kind, "seconds": round(seconds, 2),
                "did": next((a.label or a.id for a in decision.actions if a.id == response.action_id), response.action_id),
                "reason": told.get("reason"), "fallback": plan.get("fallback") if isinstance(plan, dict) else None,
                "tree": self.tree, "errors": list(self.value_errors), "counters": dict(self.value_counters)}
        with contextlib.suppress(OSError), open(path, "a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")

    @staticmethod
    def _seat_names(decision: Decision) -> set[str]:
        players = decision.game.raw.get("players") or []
        at = next((i for i, p in enumerate(players) if str(p.get("id")) == decision.player_id), 0)
        return {str(at), decision.player_id}

    def decision_record(self) -> dict[str, Any] | None:
        out = super().decision_record()
        return {**out, "tree": self.tree} if out is not None and self.tree is not None else out

    # -- the Engine checks what is stated (`Decision.deferred`)

    async def _offered(self, decision: Decision, net: PetriNet, steps: Sequence[Step]) -> list[Action] | None:
        """The Engine's actions for a line's first move: its card is opened first when nothing is listed."""
        self._floated = None
        actions = await self._asked_for(decision, net, steps)
        self._refused = decision.refusal
        if actions:
            return actions
        # The Engine pays with what taps, or sacrifices itself, for mana. The mana the line makes any other way (a Spirit
        # Guide exiled from the hand) is made first, on its own; what it is for is played with it floating. A card the
        # Engine lets me play, but not with these targets or modes, lacks no mana: nothing is given up for it.
        step, given = self.planner._action_step(net, steps), given_mana(net, steps)
        if step is None or not given or not _short_of_mana(decision, net, step):
            return None
        if not await self._covered(decision, net, net.transitions[step.transition], given):
            self._refused = "lessMana"
            self.value_counters["mana.less"] += 1
            return None
        for made in given:
            t = net.transitions[made.transition]
            if decision.deferred:
                for card in _sources(decision, net, t):
                    if await decision.open(card.id):
                        break
            if found := self.planner._matching(decision, net, Step(made.transition)):
                self._floated = made.transition
                at = next(i for i, s in enumerate(steps) if s.transition == made.transition)
                again = (replace(steps[at], times=steps[at].times - 1),) if steps[at].times > 1 else ()
                self._after[str(found[0].id)] = net, (*steps[:at], *again, *steps[at + 1:])
                self.value_counters["mana.first"] += 1
                return found[:1]
        return None

    async def _covered(self, decision: Decision, net: PetriNet, move: Transition, given: Sequence[Step]) -> bool:
        """Whether the mana the Engine offers pays for the move: my pool, what each untapped permanent makes, and what the
        line gives up (`given`). What the net read wrong (a land that lost its abilities) would leave the move unpaid, and
        a card given up for nothing. An ability that costs mana is one the Engine may not offer yet: the net's is read."""
        async def offered(card: Any) -> Decision:
            if self._makes[0] != decision.request_id:
                self._makes = decision.request_id, {}
            if card.id not in self._makes[1]:  # (opened once a decision: the Engine counts the rounds)
                if decision.deferred:
                    await decision.open(card.id)
                self._makes[1][card.id] = [a.raw for a in decision.actions if a.card_instance_id == card.id and _mana_made(a)]
            return Decision(decision.request_id, decision.player_id,
                            {**decision.raw, "options": self._makes[1][card.id]}, decision.game)

        def matching(shown: Decision, t: Transition) -> list[Action]:
            return self.planner._matching(shown, net, Step(t.id))

        me, marking = decision.game.me, self._at[2] if self._at is not None else {}
        pool = [str(m.get("symbol") if isinstance(m, Mapping) else m) for m in me.raw.get("manaPool") or []]
        sources: list[list[ManaMade]] = [[((symbol,), {}, 0)] for symbol in pool]
        taken: set[str] = set()
        for step in given:
            t = net.transitions[step.transition]
            names = _names(_acting_card(net, t))
            copies = [c for zone in ("hand", "battlefield") for c in me.zone(zone) if _names(c.name) & names and c.id not in taken]
            if len(copies) < step.times:
                return False
            for card in copies[:step.times]:
                taken.add(card.id)
                sources.append([(tuple(_mana_made(a)), {}, 0) for a in matching(await offered(card), t)])
        abilities = [t for t in net.transitions.values() if t.kind == "mana" and t.side == move.side and not t.provenance.get("convoke")]
        rich = dict.fromkeys((f"mana:{move.side}", *(f"mana:{move.side}:{c}" for c in "WUBRGC")), 99.0)
        for card in me.zone("battlefield"):
            if card.tapped or card.id in taken:
                continue
            shown, names = await offered(card), _names(card.name)
            own = [(t, *_mana_cost(t, marking)) for t in abilities if _names(_acting_card(net, t)) & names]
            apart = {a.id for t, cost, generic in own if cost or generic or given_mana(net, [Step(t.id)]) for a in matching(shown, t)}
            sources.append([(tuple(_mana_made(a)), {}, 0) for a in shown.actions if a.id not in apart] + [
                (_symbols(t), cost, generic) for t, cost, generic in own
                if (cost or generic) and not given_mana(net, [Step(t.id)]) and net.enabled({**marking, **rich}, t)])
        return pays(*_mana_cost(move, marking), sources)

    async def _asked_for(self, decision: Decision, net: PetriNet, steps: Sequence[Step]) -> list[Action] | None:
        step = self.planner._action_step(net, steps) if decision.deferred else None
        if step is None or net.transitions[step.transition].kind in PASSES:
            return self.planner._action_for(decision, net, steps)
        move = net.transitions[step.transition]
        for card in _sources(decision, net, move):
            self.value_counters["stated"] += 1
            if await decision.open(card.id, _stated(move, card.raw)):
                actions = self.planner._action_for(decision, net, steps)
                if actions:
                    return actions
                self.value_counters["stated.otherwise"] += 1
            else:
                self.value_counters[f"stated.{decision.refusal}"] += 1
            if not decision.deferred:
                return self.planner._action_for(decision, net, steps)
        return None

    def _move(self, decision: Decision, net: PetriNet, line: Line) -> tuple[str, str] | None:
        """What the line's first move is to the Engine (a key: lines with the same one are one move) and its name;
        None when the Engine does not offer it. With nothing listed, the net's own move."""
        if not self._acts(net, line):
            return "pass", "Pass"
        step = self.planner._action_step(net, line.steps) if decision.deferred else None
        if step is not None:
            return self._key(net, line)
        actions = self.planner._action_for(decision, net, line.steps)
        if not actions and any(self.planner._matching(decision, net, Step(s.transition)) for s in given_mana(net, line.steps)):
            return self._key(net, line)  # (its mana is made first)
        return (str(actions[0].id), actions[0].label or str(actions[0].id)) if actions else None

    def _key(self, net: PetriNet, line: Line) -> tuple[str, str] | None:
        step = self.planner._action_step(net, line.steps)
        if step is None:
            return None
        move = net.transitions[step.transition]
        return move.id.split("~")[0], move.label or move.id

    def _unlined(self, decision: Decision, seat: _Seat, lines: Sequence[Line]) -> list[tuple[Any, str]]:
        """The cards of my hand that stay in play (with their kind) and that no line starts with, each name once; a
        card with an X the net pays is left to its lines."""
        started = {name for li in lines if (step := self.planner._action_step(seat.net, li.steps)) is not None
                   for name in _names(_acting_card(seat.net, seat.net.transitions[step.transition]))}
        cast = {name for t in seat.net.transitions.values() if t.side == "me" and "x" in t.provenance
                for name in _names(_acting_card(seat.net, t))}
        out: dict[str, tuple[Any, str]] = {}
        for card in decision.game.me.hand:
            kind = self._kind(seat.net, card.name)
            if kind is not None and not _names(card.name) & (started | cast):
                out.setdefault(card.name, (card, kind))
        return list(out.values())

    async def _unread_offered(self, decision: Decision, seat: _Seat, marking: Mapping[str, float], lines: Sequence[Line],
                              idle: float, floor: float) -> tuple[float, list[Action]] | None:
        """`_unread` when nothing is listed: only the cards that may be worth more than `floor` are opened."""
        bounds = [(idle + self._worth(seat, marking, kind), card) for card, kind in self._unlined(decision, seat, lines)]
        best: tuple[float, str, str] | None = None
        for bound, card in sorted(bounds, key=lambda b: -b[0]):
            if bound <= (best[0] if best is not None else floor) or not decision.deferred:
                break
            if not await decision.open(card.id):
                continue
            for action in decision.actions:
                if action.kind in ("castSpell", "playLand"):
                    value = bound - self._paid_loss(decision, seat, action, marking)
                    if value > (best[0] if best is not None else floor):
                        best = value, card.id, action.label or action.id
        if best is None:
            return None
        await decision.open(best[1])
        return best[0], [a for a in decision.actions if (a.label or a.id) == best[2]]

    # -- my moves

    def _scenarios_on(self, net: PetriNet, andor: Any, lines: Any) -> ScenarioSearch:
        found = super()._scenarios_on(net, andor, lines)
        found.own = OWN
        found.e.divides = True
        return found

    def _found(self, decision: Decision, seat: _Seat) -> Point | None:
        """The plan's point, but in a main phase of mine that was not weighed yet: a plan made at upkeep, at the
        draw or in their turn was read before the card drawn and in little time, so it does not choose what I play.
        Nor does it choose who attacks and who blocks: it was made for my plays, few declarations read each time."""
        here = (decision.game.turn, str(decision.game.step))
        if decision.kind in ("attackers", "blockers"):
            if self._plan is not None:
                self._lost("combat")
            return None
        if decision.kind == "priority" and "Main" in here[1] and decision.game.is_my_turn and self._looked != here:
            if self._plan is not None:
                self._lost("main")
            return None
        return super()._found(decision, seat)

    def _weigh(self, decision: Decision, seat: _Seat, going_on: Any = None, *,
               marking: Mapping[str, float] | None = None,
               prefer: Callable[[Line], bool] | None = None) -> Choice | None:
        self._at = (decision, seat, seat.marking)
        return super()._weigh(decision, seat, going_on, marking=marking, prefer=prefer)

    def _read_on(self, read: Callable[..., Choice], seconds: float, prefer: Callable[[Line], bool] | None) -> Choice:
        assert self._at is not None
        decision, seat, marking = self._at
        if decision.kind in ("attackers", "blockers"):
            holdings = self.planner._holdings(decision, seat.net, marking)
            return CombatSearch(self._search(seat.net, seat.andor)).choose(
                marking, holdings, blocks=decision.kind == "blockers", max_seconds=seconds)
        if "Main" in str(decision.game.step):
            self._looked = (decision.game.turn, str(decision.game.step))
        if self.max_ms < self.full_ms or decision.kind != "priority" or "Main" not in str(decision.game.step):
            return self._perished(read(seconds, prefer), decision, seat, marking)
        choice = self._perished(read(min(FIRST_SHARE * seconds, FIRST_SECONDS), prefer), decision, seat, marking)
        if choice.best is not None and choice.best.sure and choice.best.value >= 1.0 - EPS:
            return choice  # (won this turn whatever they may hold: nothing is better)

        def again(left: float, liked: Callable[[Line], bool] | None) -> Choice:
            more = read(left, liked) if left > 0 else choice
            return more if more.best is not None and more.passes >= choice.passes else choice

        try:
            return self._followed(choice, decision, seat, marking, prefer, again)
        except Exception as error:  # noqa: BLE001 - the two-turn values stand
            self._note(error)
            self.value_counters["tree.error"] += 1
            return choice

    def _perished(self, choice: Choice, decision: Decision, seat: _Seat, marking: Mapping[str, float]) -> Choice:
        """`choice` with the moves that leave nothing but cards spent, once this step is over, valued as the pass they are
        otherwise the same as: what they would have paid for later is lost, what the graveyard gains counts. In a main
        phase of mine what they make may still be used: the turn's own search and the playouts tell."""
        if decision.kind != "priority" or decision.game.is_my_turn and "Main" in str(decision.game.step) or not choice.lines:
            return choice
        try:
            tree = self._tree(seat, decision)
            root = dict(marking)
            tree.compte(root)
            held = [li for li in choice.lines if self._waits(seat.net, li)]
            lines = []
            for line in choice.lines:
                if line not in held and not any(seat.net.transitions[s.transition].kind == "attack" for s in line.steps):
                    for idle in held:
                        lost = tree.pour_rien(root, line.position, idle.position or root)
                        if lost is not None:
                            line = replace(line, value=idle.value + lost, weighed=idle.weighed, sure=idle.sure)
                            self.value_counters["perished"] += 1
                            break
                lines.append(line)
            return replace(choice, lines=lines, best=self._first(lines, root)) if lines != choice.lines else choice
        except OutOfTime:
            return choice

    @staticmethod
    def _first(lines: Sequence[Line], root: Mapping[str, float], drops: Collection[int] = ()) -> Line:
        """The line with the best score. Between equal ones the land is played: its drop is lost with the turn. And a card
        that changes nothing is kept: it may still be of use later."""
        return max(lines, key=lambda li: (round(li.value + (LAND_DROP if id(li) in drops else 0.0), 9), Choice.rank(li),
                                          (li.position or root).get("hand:me", 0.0)))

    def _followed(self, choice: Choice, decision: Decision, seat: _Seat, marking: Mapping[str, float],
                  prefer: Callable[[Line], bool] | None, again: Callable[..., Choice]) -> Choice:
        tree = self._tree(seat, decision)
        root = dict(marking)
        all_in = self._all_in(tree, decision, root)
        choice = self._every_move(choice, tree, seat, root)
        if all_in is not None and all_in.sure is not None:
            # what wins with nothing drawn is a line like another, its answers read by the playouts
            steps, game = tuple(all_in.sure.steps or ()), all_in.sure
            end = {p: v - game.dealt.get(p, 0) for p, v in game.ends[0].items() if v > game.dealt.get(p, 0)}
            choice = replace(choice, lines=[*choice.lines, Line(steps, end, tree.e.label(steps), value=1.0, plays=len(game.path), weighed=True)])
        moves: dict[str, Line] = {}
        names: dict[str, str] = {}
        own: str | None = None
        # v3.2 stops at the moves two turns cannot make better than its best one: over four turns they may be
        for line in sorted(choice.lines, key=lambda li: (li.weighed or li is choice.best, Choice.rank(li)), reverse=True):
            move = self._move(decision, seat.net, line)
            if move is None:
                continue  # (the Engine does not offer it)
            key, name = move
            if own is None and prefer is not None and prefer(line):
                own = key
            moves.setdefault(key, line)
            names.setdefault(key, name)
        moves = self._best_naming(tree, seat, decision, root, moves)
        # of a move's numbers (an X), those that change nothing in kind come after every other move
        later = self._postponed(tree, seat, list(moves.values()), root)
        moves = {k: moves[k] for k in sorted(moves, key=lambda k: id(moves[k]) in later)}
        most = max(2, min(CANDIDATES, int(self._left() / self._cost / LEAST)))
        kept = list(moves)[:most]
        if own is not None and own not in kept:
            # (with little time, one move more would leave too few playouts for any)
            kept = [*(kept if most == CANDIDATES else kept[:-1]), own]
        if len(kept) < 2:
            return again(self._left(), prefer) if choice.cut else choice

        idle: dict[int, Partie] = {}  # by deal, the game where nothing is played this turn

        def play(key: str, deal: Any) -> Partie:
            # (a pass is followed to the end of the turn: its cards are kept for a later one)
            if key == "pass" or "pass" in kept:
                if id(deal) not in idle:
                    idle[id(deal)] = tree.suite(moves["pass"], root, deal, self.turns, True)
                if key == "pass":
                    return idle[id(deal)]
            game = tree.suite(moves[key], root, deal, self.turns)
            return Depense(idle[id(deal)], game.ouvre) if "pass" in kept else game

        means = self._explore(tree, {k: moves[k].value for k in kept}, play, decision, marking, names,
                              {k: tuple(moves[k].steps) for k in kept})
        if means is None:
            self.value_counters["tree.short"] += 1
            return self._gone_for(replace(choice, best=self._first(choice.lines, root, self._drops(seat.net, choice.lines))),
                                  list(moves.values()), all_in, tree, root, decision)  # (the scores so far)
        # a move that was not followed keeps its first score, on the playouts' scale
        moved = statistics.mean(means.values()) - statistics.mean(moves[k].value for k in kept)
        lines = [replace(li, value=means[k], weighed=True) if k in means else replace(li, value=li.value + moved)
                 for k, li in moves.items()]
        return self._gone_for(replace(choice, lines=lines, best=self._first(lines, root, self._drops(seat.net, lines))),
                              lines, all_in, tree, root, decision)

    def _gone_for(self, choice: Choice, lines: list[Line], all_in: _AllIn | None, tree: TurnTree, root: dict[str, float],
                  decision: Decision) -> Choice:
        """`choice` with the moves worth more as the first of a turn played to its end (`_all_in`) than for what they do: only
        that move is planned, the turn is weighed again after it. Passing is worth going for it next turn, when more."""
        if all_in is None or not lines:
            return choice
        weighed: dict[int, Line] = {}
        begun = {next((s.transition for s in line.steps if tree.net.transitions[s.transition].kind in PLAYS), "") for line in lines}
        waits = [line.value for line in lines if self._waits(tree.net, line)] or [min(line.value for line in lines)]
        # (a first move no line starts with: worth no more than waiting, but for the turn it starts)
        more = [Line(tuple(steps), after, tree.e.label(tuple(steps)), value=waits[0], plays=1, weighed=True)
                for first, (steps, after) in all_in.firsts.items() if first not in begun]
        lines = [*lines, *(line for line in more if self._move(decision, tree.net, line) is not None)]
        for line in lines:
            first = next((s.transition for s in line.steps if tree.net.transitions[s.transition].kind in PLAYS), None)
            if self._waits(tree.net, line):
                value, odds, games = all_in.next_turn(line.value)
                steps, position = tuple(line.steps), line.position
            elif first is not None and first in all_in.firsts:
                value, odds, games = all_in.this_turn(first, line.value)
                steps, position = tuple(all_in.firsts[first][0]), all_in.firsts[first][1]
            else:
                continue
            if games and value > line.value:
                said = f"{tree.e.label(steps) if first else 'nothing now'}, then everything {'this' if first else 'next'} turn: won {odds:.0%} of {games} games"
                weighed[id(line)] = Line(steps, position, said, value=value, plays=1 if first else 0, weighed=True)
        if not weighed:
            return choice
        self.value_counters["allIn.scored"] += 1
        new = [weighed.get(id(li), li) for li in lines]
        return replace(choice, lines=new, best=self._first(new, root, self._drops(tree.net, new)))

    def _all_in(self, tree: TurnTree, decision: Decision, root: dict[str, float]) -> _AllIn | None:
        """This turn played to its end, everything played: the mana first, then what draws (`TurnTree.fougue`), each game
        on its own deal; and the same of my next turn, when nothing is played in this one. What a game won or lost
        teaches of the way to play it serves the next ones, and the next decisions of the turn. None when no game
        of this turn was won: the turn is worth what its moves are. A game of the last decision that came through this
        very position is one of this one's: only what it did from here counts."""
        if tree.e.where(root)[0] != "me" or not decision.game.is_my_turn:
            return None
        turn = (id(tree), decision.game.turn)
        if self._gone != turn:
            self._gone = turn
            tree.bras, self._deal, self._went = {False: [], True: []}, 0, []
        deals = self._deals(decision, root)
        now: dict[str, dict[Bras, list[tuple[float, bool]]]] = {}
        later: dict[Bras, list[tuple[float, bool]]] = {}
        began, left = time.perf_counter(), max(0.0, self._left())
        before = self._deal  # (other deals than those of the turn's last decisions)
        spent = {True: 0.0, False: 0.0}
        tree.compte(root)
        played, won, near, tree.presse = 0, 0, 0.0, True
        went = self._through(root)
        # (a way to play is judged on what it did from here)
        for way in (*tree.bras[False], *tree.bras[True]):
            way.parties = sum(game.way is way for game in went)
            way.gagnees = sum(game.won for game in went if game.way is way)
        for later_ways in tree.bras.values():
            later_ways[:] = [way for way in later_ways if way.parties]
        for game in went:
            now.setdefault(game.path[0][1], {}).setdefault(game.way, []).append((self._ended(tree, root, game), game.won))
            won += game.won
            near = 1.0 if game.won else max(near, tree.pres(game.ends[0]))
        self.value_counters["allIn.kept"] += len(went)
        try:
            while True:
                here = not won or spent[True] <= spent[False]  # (nothing to wait for as long as nothing wins)
                tree.e.deadline = began + left * ALL_IN_SHARE * 2 * max(near, 1 / (len(went) + 2))
                start = time.perf_counter()
                deal = deals(before + played)
                turns = Partie(tree, root, lambda deal=deal: tree.melange(root, deal), 1 if here else 3, not here)
                turns.fonce = 0 if here else 2
                while turns.avance():
                    pass
                played += 1
                spent[here] += time.perf_counter() - start
                end = turns.bouts[-1]
                win = bool(tree.e.result(end, "me") == 1)
                game = _Played(deal[0], tuple(tree.chemin), [m for m in (end, tree.arret) if m is not None], win, tree.bras_joue,
                               tuple(tree.suite_jouee) if win and not tree.hasard else None)
                score = self._ended(tree, root, game)
                if not here:
                    later.setdefault(game.way, []).append((score, win))
                elif not game.path:
                    break
                else:
                    went.append(game)
                    now.setdefault(game.path[0][1], {}).setdefault(game.way, []).append((score, win))
                    won += win
                    near = 1.0 if win else max(near, tree.pres(end))
        except OutOfTime:
            pass
        finally:
            tree.e.deadline = None
            tree.fonce = tree.presse = False
        self._went, self._deal = went, before + played
        self.value_counters["allIn.played"] += played
        self.value_counters["allIn.won"] += won
        if not won:
            return None
        sure = min((game for game in went if game.steps), key=lambda game: len(game.steps or ()), default=None)
        firsts = {t: (steps, after) for t, steps, after, *_ in tree.elans(tree.e.seat("me"), root, "me") if t in now}
        return _AllIn(now, later, firsts, sure)

    @staticmethod
    def _ended(tree: TurnTree, root: dict[str, float], game: _Played) -> float:
        return 1.0 if game.won else max(tree.acquis(root, m, "me") for m in game.ends)

    def _through(self, root: dict[str, float]) -> list[_Played]:
        """The last decision's turns that came through this position, from here on."""
        out = []
        for game in self._went:
            here = marking_key(_with(root, game.dealt))
            at = next((i for i, (key, *_) in enumerate(game.path) if key == here), None)
            if at is not None:
                skip = game.path[at][2]
                out.append(replace(game, path=[(key, move, n - skip) for key, move, n in game.path[at:]],
                                   steps=game.steps[skip:] if game.steps else None))
        return out

    @staticmethod
    def _drops(net: PetriNet, lines: Sequence[Line]) -> set[int]:
        """The ids of the lines that play a land."""
        return {id(li) for li in lines if any(net.transitions[x.transition].kind == "land" for x in li.steps)}

    def _postponed(self, tree: TurnTree, seat: _Seat, lines: list[Line], root: Mapping[str, float]) -> set[int]:
        """The ids of the lines whose chosen number only sits between two that matter (`relevant`)."""
        taxes = tree.demandes(tree.e.seat("me"), root)
        plays = [(tuple(s.transition for s in li.steps if seat.net.transitions[s.transition].kind in PLAYS), li.position)
                 for li in lines]
        found = postponed(tree.e.seat("me").all_my_moves, plays, taxes, [li.value for li in lines])
        self.value_counters["tree.postponed"] += len(found)
        return {id(lines[i]) for i in found}

    @staticmethod
    def _waits(net: PetriNet, line: Line) -> bool:
        """Whether the line plays nothing and does not attack."""
        return not any(net.transitions[s.transition].kind in (*PLAYS, "attack") for s in line.steps)

    def _every_move(self, choice: Choice, tree: TurnTree, seat: _Seat, root: dict[str, float]) -> Choice:
        """`choice` with the best way found to go on from each of my first moves: the turn is searched as a whole (a
        land, then the creature it pays for), the most promising position first, until its share of the clock is spent.
        A position is worth what it is once my turn is over: a land kept in hand and mana not spent are lost. The moves
        are scored one by one, so whatever is read when the time is up counts: one way to play each card first, however
        little time is left (a few milliseconds each: with none of them read, all there is to do is to pass and lose the
        turn's land), then the others. The playouts refine the scores."""
        net, e = seat.net, tree.e
        held = [li for li in choice.lines if self._waits(net, li)]
        began = time.perf_counter()
        until = began + self._left() * TURN_SHARE
        tree.compte(root)
        over = tree.acquis(root, root, "me")
        idle = max((li.value for li in held), default=over)

        def played(steps: Sequence[Step]) -> tuple[str, ...]:
            return tuple(s.transition for s in steps if net.transitions[s.transition].kind in PLAYS)

        # a line of plays read already keeps its value; a longer one is worth it, and what its other moves add
        read = {played(li.steps): li for li in sorted(choice.lines, key=lambda li: (li.weighed, li.value))
                if li.plays and not any(net.transitions[s.transition].kind == "attack" for s in li.steps)}
        found: dict[str, Line] = {}  # by first move
        seen = {marking_key(root)}
        count = itertools.count()
        ahead: list[tuple[float, int, Line, float]] = [(0.0, next(count), Line((), root, "", value=idle), over)]
        e.deadline = None
        try:
            while ahead:
                _, _, line, worth = heapq.heappop(ahead)
                for reached, new in tree.au_fur(e.seat("me"), line.position, "me", root):
                    e.deadline = None if new and not line.steps else until
                    for gain, _, steps, after, hope in reached:
                        moves = (*line.steps, *steps)
                        known = read.get(names := played(moves))
                        longer = Line(moves, after, e.label(moves), value=known.value if known else line.value + gain - worth,
                                      plays=line.plays + 1, weighed=known.weighed if known else line.weighed)
                        best = found.get(names[0]) or read.get(names[:1])
                        if known is None and (best is None or longer.value > best.value + EPS):
                            found[names[0]] = longer
                        key = marking_key(after)
                        if key not in seen and after.get("drawReq:me", 0.0) < 1:  # (else what follows depends on the draw)
                            seen.add(key)
                            heapq.heappush(ahead, (-hope, next(count), longer, gain))
                    e.check()
                e.deadline = until
        except OutOfTime:
            pass  # (what is read stands)
        finally:
            e.deadline = None
        added = list(found.values())
        if not added:
            return choice
        self.value_counters["turn.searched"] += len(seen)
        lines = [*choice.lines, *added]
        if not held:
            lines.append(Line((), root, "no attack", value=over, settled=True))
        return replace(choice, lines=lines, best=max(lines, key=Choice.rank))

    def _explore(self, tree: TurnTree, prior: dict[str, float], play: Callable[[str, Any], Partie],
                 decision: Decision, marking: Mapping[str, float], names: Mapping[str, str],
                 lines: Mapping[str, tuple[Step, ...]] | None = None,
                 deals: Callable[[int], Any] | None = None) -> dict[str, float] | None:
        """Each move's score, refined by its playouts until the clock stops them (`net_playouts.scores`); None when
        fewer than two moves were played at all. The moves go through the same deals, a turn each in turn, until each
        has `LEAST` whole playouts; then the most promising has the next one. `lines`: the moves' steps, for the
        playouts to count at the next decision too."""
        began = time.perf_counter()
        deals = deals or self._deals(decision, marking)
        root = dict(marking)
        tree.compte(root)
        tree.c = Counter()
        games = self._followed_on(tree, root, lines, deals) if lines is not None else {}
        games = {k: games.get(k, {}) for k in prior}
        again = sum(map(len, games.values()))
        self.value_counters["tree.reused"] += again
        centre = statistics.mean(prior.values())
        turns = 0
        tree.e.deadline = began + max(0.0, self._left())
        ends: dict[str, dict[int, list[float]]] = {k: {} for k in prior}
        over: dict[str, set[int]] = {k: set() for k in prior}
        got: dict[str, list[float]] = {k: [] for k in prior}
        far = {k: 0 for k in prior}
        ask = 0
        stake = self.stake if stacked_spells(decision.game.raw, decision.player_id) else 0.0
        least = max(LEAST, STAKE_PLAYOUTS) if stake else LEAST

        def read(key: str, n: int) -> None:
            game = games[key][n][1]
            far[key] += -len(ends[key].get(n, ()))
            ends[key][n] = game.valeurs()
            far[key] += len(ends[key][n])
            if game.finie:
                far[key] += self.turns - len(ends[key][n])  # (over before the last turn: as good as played)
                over[key].add(n)
                got[key].append(ends[key][n][-1])

        try:
            for key, played in games.items():
                for n in played:
                    read(key, n)
            while True:
                every = [x for v in got.values() for x in v]
                about = statistics.mean(every) if every else centre

                def interest(k: str, n: int = len(every) + 1, about: float = about) -> float:
                    tried = len(got[k])
                    return ((sum(got[k]) + PRIOR * (prior[k] - centre + about)) / (tried + PRIOR)
                            + 0.35 * math.sqrt(math.log(n + 1) / (tried + 1)))

                behind = min(far, key=lambda k: (far[k], -prior[k]))
                key = behind if far[behind] < least * self.turns else max(got, key=interest)
                if len(got[key]) >= DEALS or _settled(got):
                    break
                n = next(i for i in itertools.count() if i not in over[key])
                if n not in games[key]:
                    games[key][n] = (deals(n), play(key, deals(n)))
                games[key][n][1].avance()
                turns += 1
                read(key, n)
                if stake and (done := sum(map(len, over.values()))) >= ask and min(map(len, over.values())) >= STAKE_PLAYOUTS:
                    ask = max(done + 1, math.ceil(done * 1.1))  # (reading them all takes longer the more there are)
                    fit = fitted(ends, over, prior, self.turns)
                    if fit is not None and fit.varied and fit.at_stake() / 2 < stake:  # (values go from -1 to 1)
                        self.value_counters["tree.clear"] += 1
                        break
        except OutOfTime:
            pass
        finally:
            tree.e.deadline = None
        count = sum(map(len, ends.values()))
        self.tree = {"playouts": count, "cut": count - sum(map(len, over.values())), "kept": again,
                     "turns": max((len(v) for played in ends.values() for v in played.values()), default=0),
                     "ms": round(1000 * (time.perf_counter() - began)),
                     "opponent": [[d.id, round(w, 2)] for w, d in self.guess], "counts": dict(tree.c)}
        self.value_counters["tree.playouts"] += count
        if turns:
            self._cost = max(0.01, (time.perf_counter() - began) * self.turns / turns)
        if lines is not None:
            self._tried = _Tried(tree.net, root, {k: (lines[k], games[k]) for k in prior if k in lines})
        found: dict[str, Score] | None = scores(ends, over, prior, self.turns)
        if found is None:
            return None
        self.value_counters["tree.weighed"] += 1
        ranked = sorted(found, key=lambda k: -found[k].mean)
        self.tree["moves"] = [[names.get(k, k), round(found[k].mean, 3), found[k].playouts] for k in ranked]
        self.tree["errors"] = [round(found[k].error, 3) for k in ranked]
        return {k: x.mean for k, x in found.items()}

    def _followed_on(self, tree: TurnTree, root: dict[str, float], lines: Mapping[str, tuple[Step, ...]],
                     deals: Callable[[int], Any]) -> dict[str, dict[int, tuple[Any, Partie]]]:
        """The last decision's playouts that are playouts of this one's moves: from this very position, or from one
        before it that they led to by the moves that were made, on the same deal of the cards not seen; what is left
        of their line is the move. Their values are counted from here."""
        before, self._tried = self._tried, None
        if before is None or before.net is not tree.net:
            return {}
        here, whole = marking_key(root), {steps: key for key, steps in lines.items()}
        same = marking_key(before.root) == here
        out: dict[str, dict[int, tuple[Any, Partie]]] = {}
        for steps, played in before.moves.values():
            acts = [i for i, x in enumerate(steps) if tree.net.transitions[x.transition].kind not in ("draw", "trigger", "mana")]
            # (a line that goes on: where each of its moves left the game, `Partie.etapes`)
            for done in range(len(acts) + 1):
                key = whole.get(steps[acts[done - 1] + 1:] if done else steps)
                if key is None or not done and not same or done and key == "pass":
                    continue  # (a pass keeps my cards for later, which those playouts did not)
                kept = out.setdefault(key, {})
                for deal, game in played.values():
                    n = len(kept)
                    if deals(n) != deal:
                        break
                    if done:
                        stood = game.etapes[done - 1] if len(game.etapes) >= done else None
                        if stood is None or marking_key(stood) != marking_key(_with(root, deal[0])):
                            break
                        game.root, game.etapes = root, game.etapes[done:]
                    if not game.bouts:
                        break
                    kept[n] = (deal, game)
        return out

    def _tree(self, seat: _Seat, decision: Decision) -> TurnTree:
        kept = self._trees.get(id(seat.net))
        if kept is None or kept[0] is not seat.net:
            theirs = {str(c.get("name")): c for c in self.planner._listed(decision.game.raw, decision.player_id)[2]}
            mine = [c for c in self.planner._deck if c.get("name")]
            if len(self._trees) > 8:
                self._trees.clear()
            tree = TurnTree(self._search(seat.net, seat.andor).e, Counter(), mine, list(theirs.values()))
            tree.combats = 0
            kept = self._trees[id(seat.net)] = (seat.net, tree)
        return kept[1]

    def _deals(self, decision: Decision, marking: Mapping[str, float]) -> Callable[[int], Any]:
        """The n-th deal: the opponent's hidden hand and both libraries' order, among the cards not seen."""
        seen = cards_seen(decision.game.raw, decision.player_id)
        hidden = int(marking.get("hand:opponent", 0) - sum(v for p, v in marking.items() if p.startswith("hand:opponent:")))
        size = int(marking.get("lib:opponent", 0))
        mine = [p.split(":", 2)[2] for p, v in marking.items() if p.startswith("lib:me:") for _ in range(int(v))]
        pools = []
        for _, deck in self.guess:
            left = Counter(seen)
            pool = []
            for name, n in deck.copies.items():
                out = min(n, left[_front(name)])
                left[_front(name)] -= out
                pool += [name] * (n - out)
            pools.append(pool)
        rng = random.Random(5)
        dealt: list[Any] = []

        def deal(n: int) -> Any:
            while len(dealt) <= n:
                pool = list(rng.choices(pools, [w for w, _ in self.guess])[0]) if pools else []
                rng.shuffle(pool)
                own = mine[:]
                rng.shuffle(own)
                cards = Counter(f"hand:opponent:{c}" for c in pool[:hidden])
                library = pool[hidden:hidden + size]
                cards.update(f"lib:opponent:{c}" for c in library)
                dealt.append((cards, {"me": own, "opponent": library}))
            return dealt[n]

        return deal

    # -- an opponent's spell on the stack

    async def _priority(self, decision: Decision) -> DecisionResponse:
        stack = decision.game.raw.get("stack") or []
        offer = decision.first(PROPOSE_LOOP_SHORTCUT)
        if offer is not None and not stack and (cycles := self._meter.lethal(decision)):
            # the cycles just played, played on, take their last life: nothing is left to search
            self._plan = self.planner._line = None
            self.value_counters["loop.lethal"] += 1
            self._explanation = {"kind": decision.kind, "choice": offer.label,
                                 "reason": f"{offer.label}: {cycles} more cycles win.", "netPlan": {"model": V5}}
            return decision.choose(offer)
        if (paid := await self._paid_for(decision)) is not None:
            return paid
        if stack and str(stack[-1].get("controller")) != decision.player_id:
            answer = await self._answered(decision, stack)
            if answer is not None:
                self._plan = None
                return answer
        passing = decision.first("passPriority")
        mine = all(str(o.get("controller")) == decision.player_id for o in stack or [])
        if stack and passing is not None and (answer := await self._resolving(decision, passing)) is not None:
            return answer
        if stack and passing is not None and not (self._plan is not None and mine):
            if self._plan is not None:
                self._lost("stack")
            self.value_counters["stack.resolves"] += 1
            self._explanation = {"kind": decision.kind, "choice": passing.label,
                                 "reason": f"{passing.label}: nothing is worth more before the stack resolves.",
                                 "netPlan": {"model": V5, "resolving": True}}
            return decision.choose(passing)
        return await super()._priority(decision)

    async def _paid_for(self, decision: Decision) -> DecisionResponse | None:
        """The move the mana I just made is for. A card was given up for it and nobody could act since (CR 605.3), so there
        is nothing to weigh again: not when its plan could not be kept in time, nor when a larger net has come since.
        None when there is none, when something else happened, or when the Engine does not offer it."""
        owed, self._owed = self._owed, None
        if owed is None or owed[0] != _spot(decision):
            return None
        _, net, steps = owed
        actions = await self._offered(decision, net, steps)
        if not actions:
            self.value_counters["mana.stranded"] += 1
            return None
        self.value_counters["mana.used"] += 1
        if self._plan is not None:
            self._plan.played(self._floated)
        played = decision.choose(actions[0]) if len(actions) == 1 else \
            await self.planner._ask_fallback(self._narrowed(decision, actions))
        label = next((a.label for a in actions if a.id == played.action_id), None) or str(played.action_id)
        self._explanation = {"kind": decision.kind, "choice": label, "netPlan": {"model": V5, "premoved": True},
                             "reason": f"{label}: what the mana just made is for."}
        return played

    async def _plan_passes(self, decision: Decision, others: Sequence[Action], plan: Plan) -> DecisionResponse | None:
        return None  # (what else there was to do was weighed with the plan)

    async def _decide(self, decision: Decision, seat: _Seat, going_on: Plan | None, point: Point | None,
                      response: DecisionResponse | None) -> DecisionResponse:
        """The move with the best score when the time is up."""
        marking = point.marking if point is not None else seat.marking
        choice = self._weigh(decision, seat, going_on, marking=point.marking if point is not None else None) or self._choice
        lines = [] if choice is None else sorted(choice.lines, key=lambda li: (li.weighed, Choice.rank(li)), reverse=True)
        best = choice.best if choice is not None else None
        ranked = lines if best is None else [best, *(li for li in lines if li is not best)]
        passing = decision.first("passPriority")
        idle = max((li.value for li in lines if self._waits(seat.net, li)), default=choice.standing if choice else 0.0)
        unread = [] if decision.deferred else self._unread(decision, seat, marking, lines, idle)
        actions: list[Action] = []
        missed: list[dict[str, Any]] = []
        played: Line | None = None
        for line in ranked:
            if best is None and line.value < idle:
                break  # (one line read alone: it is only better than nothing done)
            found = await self._offered(decision, seat.net, line.steps) if self._acts(seat.net, line) else \
                [passing] if passing is not None else None
            if found:
                played, actions = line, list(found)
                break
            self.value_counters["score.unmapped"] += 1
            missed.append({"line": line.label, "value": round(line.value, 4), "why": self._refused})
        if decision.deferred:
            opened = decision.raw
            other = await self._unread_offered(decision, seat, marking, lines, idle, played.value if played is not None else idle)
            if other is not None and other[1]:
                unread = [other]
            elif played is not None and decision.raw is not opened and self._acts(seat.net, played):
                actions = await self._offered(decision, seat.net, played.steps) or []  # (another card was opened since)
        top = max(unread, key=lambda u: u[0], default=None)
        if top is not None and top[0] > (played.value if played is not None else idle):
            played, actions = None, top[1]
            self.value_counters["score.unread"] += 1
        if not actions:
            if passing is None:
                return await self._fall_back(decision, "noScore")
            actions, top = [passing], None
        if played is not None and choice is not None:
            self._keep(seat, choice, played, going_on.origin if going_on is not None else None,
                       set(going_on.refused) if going_on is not None else None)
        else:
            self._plan = None
        out = decision.choose(actions[0]) if len(actions) == 1 else \
            await self.planner._ask_fallback(self._narrowed(decision, actions))
        label = next((a.label for a in actions if a.id == out.action_id), None) or str(out.action_id)
        said = f"the best score is {self._said(played)}. {self._scenarios(played)}" if played is not None else \
            f"no line of the net plays it; worth {top[0]:+.0%} for what it adds in play" if top is not None else \
            "nothing has a better score"
        self._explanation = {"kind": decision.kind, "choice": label, "reason": f"{label}: {said}",
                             "netPlan": {"model": V5, **({"winShare": choice.explain()} if choice is not None else {}),
                                         "unread": [[round(v, 4), a[0].label] for v, a in unread],
                                         **({"notOffered": missed} if missed else {})}}
        return out

    def _unread(self, decision: Decision, seat: _Seat, marking: Mapping[str, float], lines: Sequence[Line],
                idle: float) -> list[tuple[float, list[Action]]]:
        """The Engine's moves no line starts with, scored: what my position is worth once the card is in play, less
        the permanents it pays. An ability, or a spell that stays nowhere, adds nothing the net can say."""
        net, potential = seat.net, self._search(seat.net, seat.andor).e.potential
        out: dict[str, tuple[float, list[Action]]] = {}
        for action in decision.actions:
            if action.kind not in ("castSpell", "playLand") or \
                    any(self._acts(net, li) and self.planner._same(net, li.steps, decision, action) for li in lines):
                continue
            kind = self._kind(net, str(getattr(decision.card_for(action), "name", None) or ""))
            if kind is None or potential is None:
                self.value_counters["score.unknownCard"] += 1
                continue
            value = idle + self._worth(seat, marking, kind) - self._paid_loss(decision, seat, action, marking)
            label = action.label or action.id
            out.setdefault(label, (value, []))[1].append(action)
        return list(out.values())

    @staticmethod
    def _kind(net: PetriNet, name: str) -> str | None:
        """The kind of permanent a card of mine is in the net."""
        return next((k for (side, k), info in net.kinds.items() if side == "me" and "+" not in k
                     and _front(str(info.get("card") or k)) == _front(name)), None)

    def _worth(self, seat: _Seat, marking: Mapping[str, float], kind: str) -> float:
        """What one more permanent of this kind adds to my position."""
        potential = self._search(seat.net, seat.andor).e.potential
        if potential is None:
            return -math.inf
        added = {**marking, (place := f"new:me:{kind}"): marking.get(place, 0.0) + 1}
        return float(potential.share(added, marking, potential.player) - potential.share(marking, marking, potential.player))

    async def _resolving(self, decision: Decision, passing: Action) -> DecisionResponse | None:
        """What to do while the stack waits: pass, and be where its objects leave the game one by one, or act before
        that (`net_stack.weigh`). None when nothing is worth more than passing, and nothing is to be said of it."""
        others = [a for a in decision.actions if a.kind != "passPriority" and not (a.raw.get("decisions") or {}).get("manaAbility")]
        if not others and not decision.deferred:
            return None
        raw = decision.game.raw
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**raw, "stack": [], "answered": raw["stack"] if _may_answer(decision) else []}, decision.player_id))
        try:
            seat = self._seat(bare)
            tree = self._tree(seat, decision)
        except (_NoNet, NetTooLarge):
            return None
        root = dict(seat.marking)
        stack = raw["stack"]
        turn = tree.e.where(root)[0]
        tree.compte(root)
        tree.c = Counter()
        tree.e.deadline = time.perf_counter() + max(0.0, self._left()) / 2
        try:
            objects = read_stack(tree, root, raw, decision.player_id)
            if objects is None:
                self.value_counters["stack.unread"] += 1
                return None
            acts = [Act(steps[-1].transition, f"{seat.net.transitions[steps[-1].transition].label}", tuple(steps))
                    for steps, _ in tree.coups_rapides("me", root)]
            if not decision.deferred:
                acts = [a for a in acts if await self._offered(decision, seat.net, a.steps)]
            if objects[0].side != "me" and not stack[-1].get("cantBeCountered"):
                acts += [Act(f"counter:{c}", f"Counter it with {c}", counter=c) for c in tree.contres["me"]
                         if tree.vise("me", c, objects[0].obj[1]) and tree.facon(root, "me", c, turn) is not None]
            if not acts:
                return None
            deals = self._deals(decision, seat.marking)
            found = weigh(tree, root, objects, acts, [deals(n) for n in range(STACK_DEALS)])
        except (OutOfTime, KeyError, ValueError) as error:
            self.value_counters["stack.late" if isinstance(error, OutOfTime) else "stack.failed"] += 1
            return None
        finally:
            tree.e.deadline = None
        self.value_counters["stack.read"] += 1
        what = seen_on(objects)
        if found.wins or not found.acts:
            why = f"the stack wins as it resolves ({what})" if found.wins else \
                f"nothing is worth more than what resolves ({what}, {found.passing:+.0%})"
            if self._plan is not None and not found.wins:
                return None  # (the plan's own words)
            self.value_counters["stack.wins" if found.wins else "stack.resolves"] += 1
            self._explanation = {"kind": decision.kind, "choice": passing.label, "reason": f"{passing.label}: {why}.",
                                 "netPlan": {"model": V5, "resolving": True}}
            whole = until_resolved(decision) if found.wins or found.after is None and nothing_new(objects) else None
            return decision.choose(whole or passing)
        choices = {a.key: a for _, a in found.acts[:3]}

        def play(key: str, deal: Any) -> Partie:
            act, later = (choices[key], 0) if key != "pass" else found.after or (None, 0)
            return Partie(tree, root, lambda: play_out(tree, root, deal, objects, act, later)
                          or play_out(tree, root, deal, objects, None), self.turns)

        prior = {"pass": found.passing, **{a.key: v for v, a in found.acts[:3]}}
        names = {"pass": f"Let {what} resolve", **{k: a.name for k, a in choices.items()}}
        means = self._explore(tree, prior, play, bare, root, names) or prior
        for key in sorted(choices, key=lambda k: -means.get(k, -2.0)):
            act = choices[key]
            if means.get(key, -2.0) <= means["pass"] + LEAST_GAIN:
                break
            actions = await self._counters(decision, tree, root, turn, act.counter, stack[-1]) if act.counter is not None \
                else await self._offered(decision, seat.net, act.steps)
            if not actions:
                self.value_counters["stack.unmapped"] += 1
                continue
            self._plan = None
            self.value_counters["stack.acted"] += 1
            often = f", {act.times} times in a row," if act.times > 1 else ""
            self._explanation = {"kind": decision.kind, "choice": names[key], "netPlan": {"model": V5}, "reason":
                                 f"{names[key]}{often} before {what} resolves: {means[key]:+.2f} against {means['pass']:+.2f}."}
            return decision.choose(actions[0]) if len(actions) == 1 else \
                await self.planner._ask_fallback(self._narrowed(decision, actions))
        return None

    async def _counters(self, decision: Decision, tree: TurnTree, root: Mapping[str, float], turn: int, card: str,
                        top: Mapping[str, Any]) -> list[Action]:
        """The Engine's casts of this counterspell on the stack's top object, for the X the search announces."""
        paid, _, cast = tree.contrer(root, "me", card, turn)
        said = _announced(cast) if cast is not None else {}
        if decision.deferred:
            held = next((c for c in decision.game.me.hand if _front(c.name) == _front(card)), None)
            if held is None or paid is None or \
                    not await decision.open(held.id, {"targetIds": [str(top.get("id"))],
                                                      **({"decisions": said} if said else {})}):
                return []
        found = [a for a in decision.actions if a.kind == "castSpell"
                and (a.label or "").startswith(f"Cast {_front(card)} from hand") and _aims(a, top)]
        return [a for a in found if said and all((a.raw.get("decisions") or {}).get(k, 0) == n for k, n in said.items())] or found

    async def _answered(self, decision: Decision, stack: Sequence[Mapping[str, Any]]) -> DecisionResponse | None:
        """Counter the spell on top, or not, by playouts; None when that is not the question (Playbook v2 has it)."""
        top, below = stack[-1], stack[-2] if len(stack) > 1 else None
        passing = decision.first("passPriority")
        if passing is None or len(stack) > 2 or top.get("abilityKind") or decision.game.step not in OPEN_STEPS or \
                below is not None and (str(below.get("controller")) != decision.player_id or below.get("abilityKind")):
            return None
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**decision.game.raw, "stack": [], "answered": stack if _may_answer(decision) else []},
                                            decision.player_id))
        seat = self._seat(bare)
        tree = self._tree(seat, decision)
        root = dict(seat.marking)
        turn = tree.e.where(root)[0]
        options: dict[str, list[Action]] = {}
        for card in tree.contres["me"]:
            actions = await self._counters(decision, tree, root, turn, card, top)
            if actions:
                options[card] = actions
        if not options:
            return None
        spell = self._spell(tree, root, top, "opponent")
        mine = self._spell(tree, root, below, "me") if below is not None else None
        if spell is None or below is not None and mine is None:
            return None
        options = {c: a for c, a in options.items() if tree.vise("me", c, spell[1]) and tree.facon(root, "me", c, turn) is not None}
        if not options:
            return None
        policy = await self.planner._ask_fallback(decision) if not decision.deferred else None
        wanted = next((a for a in decision.actions if policy is not None and a.id == policy.action_id), None)
        if wanted is not None and wanted.kind != "passPriority" and not any(wanted in a for a in options.values()):
            return None  # another answer than a counterspell: Playbook v2's own

        def opened(key: str, deal: Any) -> tuple[Any, Any]:
            m, order = tree.melange(root, deal)
            if key == "pass":
                m = tree.contre(m, mine) if mine is not None else tree.resout(m, spell)
            else:
                paid, tax, _ = tree.contrer(m, "me", key, turn)
                payer = tree.taxe(paid, "opponent", tax) if tax is not None else None
                if payer is not None:
                    m = tree.contre(payer, mine) if mine is not None else tree.resout(payer, spell)
                elif mine is not None:
                    m = tree.resout(tree.cimetiere(paid, spell[1]), mine)
                else:
                    m = tree.parole_contre("opponent", paid, tree.lance["me", key], spell, root, 1)
            return m, order

        def play(key: str, deal: Any) -> Partie:
            return Partie(tree, root, lambda: opened(key, deal), self.turns)

        prior = dict.fromkeys(["pass", *options], 0.0)
        names = {"pass": f"Let {top['card']['definition']['name']} resolve", **{c: f"Counter it with {c}" for c in options}}
        self.value_counters["stack.weighed"] += 1
        means = self._explore(tree, prior, play, bare, root, names)
        if means is None:
            return None
        best = max(means, key=lambda k: means[k])
        said = f"{names[best]}: {means[best]:+.2f} over the next turns, against " + ", ".join(
            f"{means[k]:+.2f} ({names[k]})" for k in means if k != best)
        if best != "pass" and decision.deferred:
            options[best] = await self._counters(decision, tree, root, turn, best, top) or options[best]
        response = decision.choose(passing) if best == "pass" else \
            await self.planner._ask_fallback(self._narrowed(decision, options[best]))
        if best != "pass":
            self.value_counters["stack.countered"] += 1
        self._explanation = {"kind": decision.kind, "choice": names[best], "reason": said + ".",
                             "netPlan": {"model": "turn-tree-v5"}}
        return response

    @staticmethod
    def _spell(tree: TurnTree, marking: Mapping[str, float], item: Mapping[str, Any], side: str) -> tuple[Any, ...] | None:
        """The spell of a stack item, as what is left to do when it resolves; the way its controller likes best."""
        name = str(_definition(item.get("card") or {}).get("name") or "")
        ways = [t for t in tree.net.transitions.values() if t.kind == "cast" and t.side == side
                and _front(str(t.card or "")) == _front(name)]
        ways += [t for (player, card), t in tree.lance.items() if player == side and card == name and t not in ways]
        found = []
        tree.root = marking
        for way in ways:
            obj = ("effet", way, tree.coupe(way)[1])
            try:
                found.append((tree.note(marking, tree.resout(marking, obj), way.side), way.id, obj))
            except (KeyError, ValueError):
                continue
        return max(found, key=lambda x: x[:2])[2] if found else None


def _spot(decision: Decision) -> tuple[Any, ...]:
    """Where the game is: a mana ability changes none of it."""
    raw = decision.game.raw
    return (raw.get("turnNumber"), raw.get("step"), str(raw.get("activePlayer")),
            tuple(str(o.get("id") or o.get("instanceId")) for o in raw.get("stack") or []))


ManaMade = tuple[Sequence[str], Mapping[str, int], int]
"""The mana an ability makes, and what it costs: its colours, and any mana."""


def _mana_cost(t: Transition, marking: Mapping[str, float]) -> tuple[dict[str, int], int]:
    """The mana a move of the net costs from here: its colours, and any mana."""
    side = f"mana:{t.side}:"
    return ({p[len(side):]: n for p, w in t.inputs if p.startswith(side) and (n := round(w.value(marking))) > 0},
            max(round(t.generic[1].value(marking)), 0) if t.generic is not None else 0)


def _symbols(t: Transition) -> tuple[str, ...]:
    """The mana a move of the net makes, one symbol each."""
    side = f"mana:{t.side}:"
    return tuple(p[len(side):] for p, w in t.outputs if p.startswith(side) for _ in range(round(w.constant() or 0)))


def pays(cost: Mapping[str, int], generic: int, sources: Sequence[Sequence[ManaMade]]) -> bool:
    """Whether sources, each used once at most for one of the mana it lists, pay for a cost: its colours, then any mana for
    the rest (below zero: mana to spare). What a source costs in turn is owed with the rest: those that cost some come
    first, so that the others' colours pay for theirs."""
    left = {(tuple(sorted((c, n) for c, n in cost.items() if n > 0)), max(generic, 0))}
    for source in sorted(sources, key=lambda source: not any(asked or more for _, asked, more in source)):
        reached = set(left)
        for owed, rest in left:
            for symbols, asked, more in source:
                colours, extra = Counter(dict(owed)), 0
                for symbol in symbols:
                    if colours[symbol] > 0:
                        colours[symbol] -= 1
                    else:
                        extra += 1
                colours.update(asked)
                reached.add((tuple(sorted((c, n) for c, n in colours.items() if n > 0)), rest - extra + more))
        left = reached
    return any(not owed and rest <= 0 for owed, rest in left)


def _short_of_mana(decision: Decision, net: PetriNet, step: Step) -> bool:
    """Whether the lack of mana may be why the Engine does not offer this move. A card it offers for something else (a
    land on its other face, an ability) may still lack the mana for this."""
    if decision.deferred and decision.refusal is not None:
        return decision.refusal in {"noLegalAction", "illegalNumber"}
    move = net.transitions[step.transition]
    cards = {str(card.id) for card in _sources(decision, net, move)}
    return not any(str(a.card_instance_id) in cards for a in decision.actions_of("castSpell" if move.kind == "cast" else "activateAbility")
                   if not _mana_made(a))


def given_mana(net: PetriNet, steps: Sequence[Step]) -> list[Step]:
    """The mana a line makes before its first move with something else than the source itself: a card of the hand, other
    permanents tapped or given up, a counter put on the source. The Engine does not pay with it by itself. What a sacrifice names no place for (which
    creature goes) is not told by the net: it is left out."""
    out: list[Step] = []
    for step in steps:
        t = net.transitions[step.transition]
        if t.kind != "mana":
            break
        took = [(p.split(":", 2), w) for p, w in t.inputs if p.count(":") >= 2 and p.split(":")[0] in (*ON_BATTLEFIELD, "hand")]
        own = [zone in ON_BATTLEFIELD and w.constant() == 1 and _names(t.card) & _names(
            str((net.kinds.get((side, kind)) or {}).get("card") or kind)) for (zone, side, kind), w in took]
        counted = any(p.startswith("pctr:") for p, _ in t.outputs)
        if took and (len(took) > 1 or not all(own) or counted):
            out.append(step)
    return out


def _sources(decision: Decision, net: PetriNet, move: Transition) -> list[Any]:
    """My objects that may be what this move is played from, the likeliest first: in the zone the net takes the card
    from (else the battlefield for an ability, the hand for the rest), an untapped one before a tapped one. Copies in
    another zone than the battlefield are one, but for those an effect lets me play: they go first, the soonest lost first."""
    names = _names(_acting_card(net, move))
    allowed = {str(p.get("cardInstanceId")): p.get("expiresAfterTurn") for p in decision.game.raw.get("permissions") or []
               if isinstance(p, Mapping) and p.get("action") in {"play", "cast"}}
    taken = [ZONES[p.split(":")[0]] for p, _ in move.inputs if p.count(":") >= 2 and p.split(":")[0] in ZONES
             and p.split(":")[1] == "me" and _names(p.split(":", 2)[2]) & names]
    first = [*taken, "battlefield" if move.kind in ("activate", "mana") else "hand"]
    found: dict[str, Any] = {}
    for zone in dict.fromkeys([*first, "hand", "battlefield", "graveyard", "exile", "commandZone"]):
        for card in sorted(decision.game.me.zone(zone), key=lambda c: (c.tapped, c.id not in allowed, allowed.get(c.id) or 1e9)):
            if _names(card.name) & names:
                found.setdefault(card.id if zone == "battlefield" or card.id in allowed else zone, card)
    return list(found.values())


def _stated(move: Transition, card: Mapping[str, Any]) -> dict[str, Any]:
    """What the net chose for this move, as the Engine names it: the X it pays and the modes."""
    definition, x, modes = _definition(card), move.provenance.get("x"), move.provenance.get("modes")
    index = move.provenance.get("ability")
    rules = definition.get("rules")
    rule = rules[index] if isinstance(rules, list) and isinstance(index, int) and index < len(rules) else {}
    paid = str(definition.get("manaCost") if move.kind == "cast" else (rule if isinstance(rule, Mapping) else {}).get("costs"))
    out: dict[str, Any] = {}
    if isinstance(x, int | float) and float(x).is_integer() and ("{X}" in paid or "xValue" in paid):
        out["decisions"] = {"xValue": int(x)}
    if move.kind == "cast" and isinstance(modes, list) and modes:
        out["modes"] = [str(mode) for mode in modes]
    return out


def _announced(cast: Transition) -> dict[str, int]:
    """The numbers this cast of a counterspell was read with, as the Engine names them: X, the copies replicate pays for."""
    named = {"xValue": cast.provenance.get("x"), "replicateCount:0": cast.provenance.get("replicate")}
    return {name: int(n) for name, n in named.items() if isinstance(n, int | float)}


def _in_sight(marking: Mapping[str, float], name: str) -> bool:
    """Whether a card of the position bears this name: an Engine without `statedCardNames` takes no other name."""
    return any(v > 0 and p.endswith(f":{name}") and not p.startswith(("lib:", "named:")) for p, v in marking.items())


def _with(marking: Mapping[str, float], cards: Mapping[str, float]) -> dict[str, float]:
    """The position with the hidden cards of a deal."""
    out = dict(marking)
    for place, n in cards.items():
        out[place] = out.get(place, 0.0) + n
    return out


def _aims(action: Action, item: Mapping[str, Any]) -> bool:
    """Whether the option targets that stack item, when it names one."""
    said = str(action.raw.get("targets") or "") + str(action.raw.get("decisions") or "")
    return "stackId" not in said or f"'{item.get('id')}'" in said


def _may_answer(decision: Decision) -> bool:
    """Whether I may have something to answer a spell with; with nothing, it is not worth a net. A card of my hand at
    instant speed, with an untapped source of mana or another cost to pay, or an ability of a permanent (a land's answers no
    spell). Generous: what is really legal is asked later."""
    if not decision.deferred:
        return any(a.kind != "passPriority" and not (a.raw.get("decisions") or {}).get("manaAbility") for a in decision.actions)
    raw = decision.game.raw
    me: Mapping[str, Any] = next((p for p in raw.get("players") or [] if str(p.get("id")) == decision.player_id), {})
    mana = False
    for held in me.get("battlefield") or []:
        card = _definition(held)
        kinds, line = {r.get("kind") for r in card.get("rules") or []}, str(card.get("typeLine") or "")
        if "activatedAbility" in kinds and "Land" not in line and "Planeswalker" not in line:
            return True
        mana = mana or not held.get("tapped") and ("Land" in line or "manaAbility" in kinds)
    for held in me.get("hand") or []:
        card = _definition(held)
        abilities = {(r.get("ability") or {}).get("kind") for r in card.get("rules") or []}
        if ("Instant" in str(card.get("typeLine") or "") or "flash" in abilities) and \
                (mana or "alternativeCost" in abilities or (card.get("manaCost") or "{0}") == "{0}"):
            return True
    return False


def _same(a: DeckList, b: DeckList) -> bool:
    """Three quarters of the smaller list in common, 45 cards at most (a draft deck has 40 in all)."""
    size = min(sum(a.copies.values()), sum(b.copies.values()))
    return size > 0 and sum((a.copies & b.copies).values()) >= min(45, 0.75 * size)


def _settled(got: Mapping[str, list[float]]) -> bool:
    """One move is ahead of each other by three standard errors, with eight playouts each at least."""
    if any(len(v) < 8 for v in got.values()):
        return False
    stats = sorted(((statistics.mean(v), statistics.variance(v) / len(v)) for v in got.values()), reverse=True)
    best, spread = stats[0]
    return all(best - mean > 3 * math.sqrt(spread + other) + 1e-6 for mean, other in stats[1:])
