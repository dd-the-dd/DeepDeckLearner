"""Playbook v5: Playbook v3.2's moves, each followed over the next turns with a stack and answers.

At a decision of my main phases:

1. My lines are listed and weighed over two turns (`NetValueAgent`), in at most a tenth of the time.
2. The most promising first moves (`CANDIDATES`) are played out over `TURNS` turns, on hands and draws dealt at
   random among the cards not seen, the same deals for every move. The next playout goes to the move that looks
   best so far or was tried least. It stops with the clock, or once each move is clearly behind or level.
   A line that wins this turn whatever they answer is played at once, the shortest one (`_winning`).
3. The best average wins, and its line is the plan: it is followed until something unexpected happens.

It decides alone (`_decide`). Playbook v2 is asked only what the net does not say: how to pay for the move chosen
or whom it targets, when there are several ways; a card no line reads, when the best move is to pass; an answer
other than a counterspell to a spell on the stack; the choices made as an effect resolves; and any decision when
there is no net or no line.

The opening hand is weighed the same way (`net_mulligan`): keep, mulligan, and the cards put on the bottom.

An opponent's spell on the stack is weighed the same way (`_answered`): let it resolve, or counter it. Elsewhere
(the opponent's steps, attacks and blocks) the two-turn values decide, in a second at most; there a move must be
better than passing by the margin.

With `DEEPDECK_AGENT_PROPOSES=1` the Engine lists nothing at a priority (`Decision.deferred`): the best line's first
move names the card to open (`_offered`), and the Engine answers with that card's actions. It is refused: the next
line. Every action is listed only when the net cannot decide alone: something it could play on the stack, a card or
an ability it does not read (`_unsaid`), no line the Engine offers, or Playbook v2 deciding (`_fall_back`).

What is known of the opponent's deck (`knows`): its **list** ("known", never its hand), or only the cards seen
("discover"), from which the likeliest decks of the Learner's library are guessed.

An experiment: on 26 recorded positions finished in the Engine, it was level with Playbook v3.2, both with
Playbook v2's move kept when it was within the margin.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import itertools
import json
import math
import os
import random
import statistics
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from deepdeck_agent import Action, Agent, Decision, DecisionResponse, Game

from .effect_graph.holdings import Holdings
from .effect_graph.petri_net import NetTooLarge, PetriNet, Transition
from .effect_graph.premove import Plan, Point
from .effect_graph.scenarios import Choice, Line
from .effect_graph.search import Step
from .effect_graph.turn_tree import TurnTree
from .effect_graph.win_share import OutOfTime
from .net_adversary import AdversarialPlannerAgent
from .net_ahead import Job
from .net_mulligan import HAND, SMALLEST, OpeningHands, clearly_worse
from .net_planner import PASSES, _acting_card, _fold, _names
from .net_value import DEFAULT_MARGIN, NetValueAgent, _NoNet, _p, _Ready, _Seat

CANDIDATES = 8
TURNS = 4
LEAST = 3
"""The playouts per move below which they are not trusted."""
PRIOR = 2
"""The playouts the two-turn value counts for in a move's average."""
FIRST_SHARE, FIRST_SECONDS = 0.1, 1.0
LEVEL = 2 * DEFAULT_MARGIN
"""Two moves whose averages are surely closer than this are level: more playouts would not matter."""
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
GUESSES = 2
SURE = 0.25
"""A deck is guessed from this probability on (the decks that share its list counted with it)."""
TRACE = "DEEPDECK_AGENT_TRACE"
PROPOSES = "DEEPDECK_AGENT_PROPOSES"
"""1: the agent names the card it plays from instead of receiving every legal action. Off until whole games were
compared. The Engine must know `priorityProposals`; an older one ignores it."""
ZONES = {"hand": "hand", "gy": "graveyard", "exile": "exile"}
OPEN_STEPS = {"upkeep", "draw", "precombatMain", "postcombatMain", "end", "endStep"}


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


def cards_seen(raw: Mapping[str, Any], player_id: str) -> Counter[str]:
    """The opponent's cards an observation shows (front names), those on the stack among them."""
    seen: Counter[str] = Counter()
    zones = [c for p in raw.get("players") or [] for z in ("battlefield", "graveyard", "exile", "hand")
             for c in (p.get(z) or [] if isinstance(p.get(z), list) else [])]
    zones += [o["card"] for o in raw.get("stack") or [] if isinstance(o.get("card"), Mapping) and not o.get("abilityKind")]
    for card in zones:
        definition = _definition(card)
        name = str(definition.get("name") or "")
        if str(card.get("owner")) != player_id and name and name != "Hidden card" and \
                not definition.get("isToken") and not card.get("isToken"):
            seen[_front(name)] += 1
    return seen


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

    def _built(self, deck: Sequence[Mapping[str, Any]], mine: Sequence[Mapping[str, Any]],
               seen: Sequence[Mapping[str, Any]], depth: int, most: int | None = None) -> Any:
        """The net; one too large to search is made again with the likeliest deck only, or the cards seen. The build
        stops at twice the size: finished, such a net took a gigabyte only to be refused."""
        decks = tuple(d.id for d in self.assumed)
        limit = self._limits.get(decks, len(decks))
        while True:
            cards = [c for c in seen if self._place.get(id(c), 0) <= limit]
            guessed = limit > 0 and any(self._place.get(id(c), 0) for c in cards)
            built = None
            with contextlib.suppress(NetTooLarge):
                built = super()._built(deck, mine, cards, depth, 2 * LARGE if guessed else most)
            if built is not None and (not guessed or len(built[0].transitions) <= LARGE):
                return built
            limit = self._limits[decks] = min(limit - 1, 1) if built is not None else 0
            built = None
            gc.collect()  # (a net and its builder hold each other: they would stay until the next full collection)

    def _set_deck(self, cards: Sequence[Any]) -> None:
        main = [c for c in cards if not isinstance(c, Mapping)
                or not c.get("isSideboard") and c.get("section", "main") != "sideboard"]
        if self._deck and _names_of(main) == _names_of(self._deck):
            return  # (the next game of a match: the same cards, dealt again; their net stands)
        super()._set_deck(main)

    def _listed(self, raw: Mapping[str, Any], player_id: str) -> tuple[
            frozenset[str], list[Mapping[str, Any]], list[Mapping[str, Any]]]:
        key, mine, seen = super()._listed(raw, player_id)
        cards: dict[str, Mapping[str, Any]] = {}
        shown = {_fold(_front(str(c.get("name") or ""))) for c in seen}
        for rank, deck in enumerate(self.assumed, 1):
            for card in deck.cards or []:
                if cards.setdefault(_fold(str(card["name"])), card) is card:
                    self._place[id(card)] = 0 if _fold(_front(str(card["name"]))) in shown else rank
        if not cards:
            return key, mine, seen
        fronts = {_fold(_front(str(c["name"]))): c for c in cards.values()}
        for card in seen:
            name = str(card.get("name") or "")
            if _fold(name) not in cards and _fold(_front(name)) not in fronts:
                cards[_fold(name)] = card
        return key | frozenset(cards), mine, list(cards.values())

    def _holdings(self, decision: Decision, net: Any, marking: Mapping[str, float]) -> Holdings | None:
        holdings = super()._holdings(decision, net, marking)
        if holdings is None or not self.assumed:
            return holdings
        seen = cards_seen(decision.game.raw, decision.player_id)
        lists = [d.copies for d in self.assumed]
        copies = {name: float(max(0, round(sum(c.get(name, 0) for c in lists) / len(lists)) - seen[_front(name)]))
                  for name in holdings.copies}
        return replace(holdings, copies=copies)


class TurnTreeAgent(NetValueAgent):
    """Playbook v5 (the module's docstring)."""

    def __init__(self, fallback: Agent, *, seconds: float = 10.0, knows: str = "known", turns: int = TURNS) -> None:
        super().__init__(fallback, max_ms=1000 * seconds, planner=_TreePlanner(fallback), ponder=False)
        self.turn_ms = None  # (`DEEPDECK_NET_VALUE_TURN_MS` is for v3.2 and v4: this one has its own time)
        self.knows = knows
        self.turns = turns
        self.full_ms = 1000 * seconds
        self.decks: dict[str, DeckList] = {}
        """Each seat's list, by player id."""
        self.library: list[DeckList] = []
        self.guess: list[tuple[float, DeckList]] = []
        self.tree: dict[str, Any] | None = None
        """What the last decision's playouts said."""
        self._cost = 0.15
        """The seconds of a playout, from the last decision's."""
        self._ids: dict[str, set[str]] = {}
        """The ids of the cards each seat brought: which seat is mine, before the game says so."""
        self._at: tuple[Decision, _Seat, Mapping[str, float]] | None = None
        self._trees: dict[int, tuple[Any, TurnTree]] = {}
        self.hands: OpeningHands | None = None
        self._hands_of: Counter[str] = Counter()
        """The deck `hands` was made for."""
        self._again: tuple[int, set[str]] = (0, set())
        """The turn, and the permanents whose ability Playbook v2 used in it (`_about`)."""
        self.proposes = os.environ.get(PROPOSES) == "1"
        """Whether to declare `priorityProposals` (`local_batch._runner`)."""
        self._bottom: list[str] = []
        """The cards to put on the bottom of the hand just kept."""

    def face(self, decks: Mapping[str, Sequence[Mapping[str, Any]]], library: Sequence[DeckList]) -> None:
        """The lists at the table, before a game, and the decks to guess from. In "discover" the list at the
        table is never read."""
        self._ids = {p: {str(c.get("id")) for c in cards} for p, cards in decks.items()}
        self.decks = {p: deck_list(p, cards, counted=False) for p, cards in decks.items()} if self.knows == "known" else {}
        self.library = list(library) if self.knows == "discover" else []
        self.guess = []
        self._assume([])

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
        seen = cards_seen(raw, player_id)
        if not seen and self.guess:
            return  # (the next game of a match: it faces the deck it saw in the last one)
        found = likely(seen, self.library) if seen else []
        best = found[:GUESSES]
        if not best or sum(w for w, d in found if _same(d, best[0][1])) < SURE:
            best = []
        best = [(w, d) for w, d in best if w >= best[0][0] / 5]
        if all([d.ready() for _, d in best]):  # (every one asked for)
            total = sum(w for w, _ in best)
            self.guess = [(w / total, d) for w, d in best]
            self._assume([d for _, d in best])

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        """The net of both decks and its tables, made before the game: it takes seconds."""
        await super().analyze_starting_situation(observation, known_deck)
        planner = self.planner
        if any(c.get("rules") for c in known_deck):
            deck = planner._deck
            planner._set_deck(known_deck)
            if planner._deck is not deck:
                self.ahead.clear()
                self._failed.clear()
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
        self.hands, self._hands_of = None, deck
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
        try:
            with self.ahead.held():
                seat = self._seat(asked)
                mine = [c for c in planner._deck if c.get("name")]
                tree = TurnTree(self._search(seat.net, seat.andor).e, Counter(), mine, [])
                tree.combats = 0
                hands = OpeningHands(tree, seat.marking, deck)
                hands.prepare(MULLIGAN_SECONDS)
                self.hands = hands
        except _NoNet:
            self.value_counters["mulligan.noNet"] += 1
        finally:
            planner.assumed = assumed

    async def _answer(self, decision: Decision) -> DecisionResponse:
        if not self.planner._deck:
            await decision.list_all()  # (Playbook v2 decides)
        response = await super()._answer(decision)
        if decision.kind not in ("mulligan", "mulliganBottom") or self.hands is None:
            return response  # (Playbook v2 is asked first all the same: it follows the games)
        try:
            return (self._opening(decision, self.hands) if decision.kind == "mulligan" else self._sent_down(decision)) or response
        except Exception as error:  # noqa: BLE001 - Playbook v2's choice stands
            self._note(error)
            return response

    def _opening(self, decision: Decision, hands: OpeningHands) -> DecisionResponse | None:
        """Keep, or take a mulligan; None to leave it to Playbook v2."""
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
        if found is None:
            self.value_counters["mulligan.short"] += 1
            return None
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
        deck, lines, depth = planner._deck, self._lines, planner._known_depth
        return self.ahead.ask((id(deck), key, True), lambda: self._fitted(
            _Ready(planner._built(deck, mine, seen, depth), lines=lines)))

    async def on_game_start(self, game: Any, known_deck: list[dict[str, object]]) -> None:
        self._trees.clear()
        self._learn(game.raw, game.player_id)
        await super().on_game_start(game, known_deck)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self.tree = self._at = None
        began = time.perf_counter()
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
        for back, key in enumerate(reversed(list(planner._nets))):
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

    # -- the Engine lists what is asked for (`Decision.deferred`)

    async def _fall_back(self, decision: Decision, reason: str) -> DecisionResponse:
        await decision.list_all()
        return await super()._fall_back(decision, reason)

    async def _offered(self, decision: Decision, net: PetriNet, steps: Sequence[Step]) -> list[Action] | None:
        """The Engine's actions for a line's first move, its card opened first when nothing is listed."""
        step = self.planner._action_step(net, steps) if decision.deferred else None
        if step is not None and net.transitions[step.transition].kind not in PASSES:
            for card in _sources(decision, net, net.transitions[step.transition]):
                if not decision.deferred:
                    break
                self.value_counters["proposed"] += 1
                if await decision.open(card):
                    actions = self.planner._action_for(decision, net, steps)
                    if actions:
                        return actions
                self.value_counters["proposed.refused"] += 1
            if decision.deferred:
                return None
        return self.planner._action_for(decision, net, steps)

    async def _first_offered(self, decision: Decision, net: PetriNet, ranked: Sequence[Line]) -> tuple[Line, list[Action]] | None:
        """The first of these lines the Engine offers, and its actions."""
        while True:
            for line in ranked:
                passing = decision.first("passPriority")
                actions = await self._offered(decision, net, line.steps) if self._acts(net, line) else \
                    [passing] if passing is not None else None
                if actions:
                    return line, actions
            if not decision.deferred:
                return None
            await decision.list_all()

    def _move(self, decision: Decision, net: PetriNet, line: Line) -> tuple[str, str] | None:
        """What the line's first move is to the Engine (a key: lines with the same one are one move) and its name;
        None when the Engine does not offer it. With nothing listed, the net's own move."""
        if not self._acts(net, line):
            return "pass", "Pass"
        step = self.planner._action_step(net, line.steps) if decision.deferred else None
        if step is not None:
            t = net.transitions[step.transition]
            return t.id.split("~")[0], t.label or t.id
        actions = self.planner._action_for(decision, net, line.steps)
        return (str(actions[0].id), actions[0].label or str(actions[0].id)) if actions else None

    @staticmethod
    def _unsaid(decision: Decision, net: PetriNet) -> bool:
        """Whether I have a card in hand, or an ability on the battlefield, that the net has no move for."""
        read: dict[str, set[Any]] = {}
        for t in net.transitions.values():
            if t.side == "me" and t.card:
                for name in _names(_acting_card(net, t)) | _names(t.card):
                    read.setdefault(name, set()).add(t.provenance.get("ability"))
        me = decision.game.me
        for card, held in [*((c, True) for c in me.hand), *((c, False) for c in me.battlefield)]:
            moves: set[Any] = set().union(*(read.get(n, set()) for n in _names(card.name)))
            rules = _definition(card.raw).get("rules")
            if held and not moves or not held and any(
                    isinstance(r, Mapping) and r.get("kind") == "activatedAbility" and i not in moves
                    for i, r in enumerate(rules if isinstance(rules, list) else [])):
                return True
        return False

    def _idle(self, decision: Decision) -> bool:
        """Whether I have nothing to play outside my main phases, or on the stack: the Engine asks all the same."""
        stack = decision.game.raw.get("stack")
        bare = decision if not stack else Decision(decision.request_id, decision.player_id, decision.raw,
                                                   type(decision.game)({**decision.game.raw, "stack": []}, decision.player_id))
        try:
            seat = self._seat(bare)
            if self._unsaid(decision, seat.net):
                return False
            tree, marking = self._tree(seat, decision), dict(seat.marking)
            if tree.coups_rapides("me", marking):
                return False
            turn = tree.e.where(marking)[0]
            return not stack or not any(marking.get(f"hand:me:{card}", 0) >= 1 and tree.facon(marking, "me", card, turn) is not None
                                        for card in tree.contres["me"])
        except _NoNet:
            return False

    # -- my moves

    async def _instead_of_passing(self, decision: Decision, seat: _Seat, others: Sequence[Action]) -> DecisionResponse | None:
        """The plan passes: Playbook v2 is asked about the cards the net has no move for, and those alone; about
        none when the plan wins."""
        if self._plan is not None and self._plan.value >= 1.0 - 1e-9:
            return None
        if decision.deferred:
            if not self._unsaid(decision, seat.net):
                return None
            await decision.list_all()
            others = self._playable(decision)
        known = {_acting_card(seat.net, t) for t in seat.net.transitions.values() if t.side == "me" and t.card}
        faces = {_fold(face) for card in known if card for face in (card, *card.split(" // "))}
        unread = [a for a in others if _fold(str(getattr(decision.card_for(a), "name", None) or "")) not in faces]
        return await self._about(decision, unread)

    async def _about(self, decision: Decision, unread: Sequence[Action]) -> DecisionResponse | None:
        """What Playbook v2 plays among these actions, which the net does not read; None when it passes. Once a turn
        for each permanent: nothing says what more of it is worth, and a free ability would never end."""
        passing = decision.first("passPriority")
        if self._again[0] != decision.game.turn:
            self._again = (decision.game.turn, set())
        unread = [a for a in unread if a.kind != "activateAbility" or str(a.raw.get("cardInstanceId")) not in self._again[1]]
        if not unread or passing is None:
            return None
        self.value_counters["unread.asked"] += 1
        response = await self.planner._ask_fallback(self._narrowed(decision, [*unread, passing]))
        played = next((a for a in unread if a.id == response.action_id), None)
        if played is None:
            return None
        self._again[1].add(str(played.raw.get("cardInstanceId")))
        return response

    async def _decide(self, decision: Decision, seat: _Seat, going_on: Plan | None, point: Point | None,
                      response: DecisionResponse | None) -> DecisionResponse:
        """The best line's move, whatever Playbook v2 would play (the module's docstring says when it is asked)."""
        if response is not None:
            return self._unread(decision, response)
        planner, net = self.planner, seat.net
        choice = self._weigh(decision, seat, going_on, marking=point.marking if point is not None else None)
        if choice is None or choice.best is None:
            self._plan = None
            return await self._fall_back(decision, "noLine")
        ranked = sorted((li for li in choice.lines if li.weighed or li is choice.best), key=Choice.rank, reverse=True)
        idle = next((li for li in ranked if not self._acts(net, li)), None)
        if idle is not None and "Main" not in str(decision.game.step) and \
                not self.arbiter.overrides(_p(ranked[0].value), _p(idle.value)):
            ranked.insert(0, idle)
        found = await self._first_offered(decision, net, ranked)
        if found is None:
            self._plan = None
            return await self._fall_back(decision, "unmapped")
        best, actions = found
        if not self._acts(net, best) and (not decision.deferred or self._unsaid(decision, net)):
            await decision.list_all()
            actions = [decision.first("passPriority") or actions[0]]
            lines = [li for li in choice.lines if self._acts(net, li)]
            unread = [a for a in decision.actions if a.kind != "passPriority" and not (a.raw.get("decisions") or {}).get("manaAbility")
                      and not any(self._starts(net, li, decision, a) for li in lines)]
            asked = await self._about(decision, unread)
            if asked is not None:
                return self._unread(decision, asked)
        self.value_counters["alone"] += 1
        self._keep(seat, choice, best, going_on.origin if going_on is not None else None)
        played = decision.choose(actions[0]) if len(actions) == 1 or self._remaining() <= 0 else \
            await planner._ask_fallback(self._narrowed(decision, actions))
        label = next((a.label for a in actions if a.id == played.action_id), None) or str(played.action_id)
        self._explain(decision, {}, label, choice, None, f"{label}: the best line is {self._said(best)}. {self._scenarios(best)}")
        return played

    def _unread(self, decision: Decision, response: DecisionResponse) -> DecisionResponse:
        """Playbook v2's action on a card the net does not read."""
        self._plan = None
        self.value_counters["unread.played"] += 1
        label = next((a.label for a in decision.actions if a.id == response.action_id), None) or str(response.action_id)
        self._explanation = {"kind": decision.kind, "choice": label, "netPlan": {"model": "turn-tree-v5", "fallback": "unread"},
                             "reason": f"{label}: Playbook v2's action; no line of the net has it, and the best line passes."}
        return response

    def _weigh(self, decision: Decision, seat: _Seat, going_on: Any = None, *,
               marking: Mapping[str, float] | None = None,
               prefer: Callable[[Line], bool] | None = None) -> Choice | None:
        self._at = (decision, seat, seat.marking)
        return super()._weigh(decision, seat, going_on, marking=marking, prefer=prefer)

    def _read_on(self, read: Callable[..., Choice], seconds: float, prefer: Callable[[Line], bool] | None) -> Choice:
        assert self._at is not None
        decision, seat, marking = self._at
        if self.max_ms < self.full_ms or decision.kind != "priority" or "Main" not in str(decision.game.step):
            return read(seconds, prefer)
        choice = read(min(FIRST_SHARE * seconds, FIRST_SECONDS), prefer)
        while choice.best is None and self._left() > 0.5 * seconds:  # (what was read is in the tables)
            choice = read(max(0.05, FIRST_SHARE * seconds), prefer)
        if choice.best is None:
            return read(self._left(), prefer) if self._left() > 0 else choice

        won = self._winning(choice, decision, seat, marking)
        if won is not None:
            self.value_counters["won"] += 1
            return replace(choice, lines=[won], best=won)

        def again(left: float, liked: Callable[[Line], bool] | None) -> Choice:
            more = read(left, liked) if left > 0 else choice
            return more if more.best is not None and more.passes >= choice.passes else choice

        try:
            return self._followed(choice, decision, seat, marking, prefer, again)
        except Exception as error:  # noqa: BLE001 - the two-turn values stand
            self._note(error)
            self.value_counters["tree.error"] += 1
            return choice

    def _winning(self, choice: Choice, decision: Decision, seat: _Seat, marking: Mapping[str, float]) -> Line | None:
        """The shortest line that wins this turn whatever they answer, None when there is none: there is nothing to
        compare it with. A `sure` line is read against one answer at a time and no counterspell (`ScenarioSearch`);
        so each of its spells must also be one that no deck they may play can counter. With cards of theirs I do not
        see it is as sure as the guess of their deck."""
        if not choice.limits.isdisjoint({"answers", "blocks"}):
            return None
        lines = [li for li in choice.lines if li.weighed and li.sure and li.taken >= 1.0 - 1e-9]
        if not lines or marking.get("hand:opponent", 0) and not self.guess:
            return None
        tree, deals = self._tree(seat, decision), self._deals(decision, marking)
        lists = [tree.melange(marking, deals(n))[0] for n in range(4 * len(self.guess) or 1)]
        for line in sorted(lines, key=lambda li: (li.plays, sum(s.times for s in li.steps))):
            casts = [t for s in line.steps if (t := seat.net.transitions[s.transition]).kind == "cast"]
            if any(tree.risque("me", m, t) > 0 for m in lists for t in casts):
                continue
            if self._move(decision, seat.net, line) is not None:
                return line
        return None

    def _followed(self, choice: Choice, decision: Decision, seat: _Seat, marking: Mapping[str, float],
                  prefer: Callable[[Line], bool] | None, again: Callable[..., Choice]) -> Choice:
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
        kept = list(moves)[:max(2, min(CANDIDATES, int(self._left() / self._cost / LEAST)))]
        if own is not None and own not in kept:
            kept.append(own)
        if len(kept) < 2:
            return again(self._left(), prefer) if choice.cut else choice
        if self._left() < LEAST * len(kept) * self._cost:
            self.value_counters["tree.short"] += 1
            return again(self._left(), prefer)  # (too few playouts to say anything: v3.2 has the time)
        tree = self._tree(seat, decision)
        root = dict(marking)
        empty = not decision.game.raw.get("stack")

        def play(key: str, deal: Any) -> tuple[float, int]:
            return tree.suite(moves[key], root, deal, self.turns, empty)

        means = self._explore(tree, {k: moves[k].value for k in kept}, play, decision, marking, names)
        if means is None:
            self.value_counters["tree.short"] += 1
            return again(self._left(), prefer)
        lines = [replace(moves[k], value=means[k], weighed=True) for k in kept]
        return replace(choice, lines=lines, best=max(lines, key=Choice.rank))

    def _explore(self, tree: TurnTree, prior: dict[str, float], play: Callable[[str, Any], tuple[float, int]],
                 decision: Decision, marking: Mapping[str, float], names: Mapping[str, str]) -> dict[str, float] | None:
        """Each move's average, the playouts given to the most promising; None when not every move had one."""
        began = time.perf_counter()
        deals = self._deals(decision, marking)
        got: dict[str, list[float]] = {k: [] for k in prior}
        centre = statistics.mean(prior.values())
        deepest = 0
        tree.notes.clear()
        tree.coups.clear()
        tree.c = Counter()
        tree.e.deadline = began + max(0.0, self._left())
        try:
            while True:
                every = [x for v in got.values() for x in v]
                about = statistics.mean(every) if every else centre

                def interest(k: str, n: int = len(every) + 1, about: float = about) -> float:
                    tried = len(got[k])
                    return ((sum(got[k]) + PRIOR * (prior[k] - centre + about)) / (tried + PRIOR)
                            + 0.35 * math.sqrt(math.log(n + 1) / (tried + 1)))

                key = next((k for k in got if not got[k]), None) or max(got, key=interest)
                if len(got[key]) >= DEALS or _settled(got):
                    break
                value, turns = play(key, deals(len(got[key])))
                got[key].append(value)
                deepest = max(deepest, turns)
        except OutOfTime:
            pass
        finally:
            tree.e.deadline = None
        count = sum(map(len, got.values()))
        self.tree = {"playouts": count, "turns": deepest, "ms": round(1000 * (time.perf_counter() - began)),
                     "opponent": [[d.id, round(w, 2)] for w, d in self.guess], "counts": dict(tree.c)}
        self.value_counters["tree.playouts"] += count
        if count:
            self._cost = max(0.01, (time.perf_counter() - began) / count)
        if not all(got.values()) or count < LEAST * len(got):
            return None
        about = statistics.mean(x for v in got.values() for x in v)
        means = {k: (sum(v) + PRIOR * (prior[k] - centre + about)) / (len(v) + PRIOR) for k, v in got.items()}
        self.value_counters["tree.weighed"] += 1
        self.tree["moves"] = [[names.get(k, k), round(means[k], 3), len(got[k])] for k in sorted(means, key=lambda k: -means[k])]
        return means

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
        resolving = self._plan is not None and stack and all(str(o.get("controller")) == decision.player_id for o in stack)
        if decision.deferred and not resolving:
            mine = str(decision.game.raw.get("activePlayer")) in self._seat_names(decision)
            passing = decision.first("passPriority")
            if passing is not None and (stack or not mine or "Main" not in str(decision.game.step)) and self._idle(decision):
                self.value_counters["idle"] += 1
                self._explanation = {"kind": decision.kind, "choice": passing.label, "reason": f"{passing.label}: nothing to play.",
                                     "netPlan": {"model": "turn-tree-v5", "forced": True}}
                return decision.choose(passing)
            if stack:
                await decision.list_all()
        passing = decision.first("passPriority")
        # an ability that waits on the stack resolves before the same permanent's is used again, or it may never
        # (`repeat_guard` has the rule for Playbook v2); above an opponent's object it may be used again
        above = list(itertools.takewhile(lambda o: str(o.get("controller")) == decision.player_id, reversed(stack)))
        waiting = {str((o.get("card") or {}).get("instanceId")) for o in above if o.get("abilityKind") == "activatedAbility"}
        free = [a for a in decision.actions if a.kind != "activateAbility" or (a.raw.get("decisions") or {}).get("manaAbility")
                or str(a.raw.get("cardInstanceId")) not in waiting]
        if passing is not None and len(free) < len(decision.actions):
            decision = self._narrowed(decision, free)
        if stack and passing is not None and all(a.kind == "passPriority" or (a.raw.get("decisions") or {}).get("manaAbility")
                                                 for a in decision.actions):
            self.value_counters["forced"] += 1
            self._explanation = {"kind": decision.kind, "choice": passing.label, "netPlan": {"model": "turn-tree-v5", "forced": True},
                                 "reason": f"{passing.label}: nothing else to play."}
            return decision.choose(passing)
        if stack and str(stack[-1].get("controller")) != decision.player_id:
            answer = await self._answered(decision, stack)
            if answer is not None:
                self._plan = None
                return answer
        return await super()._priority(decision)

    async def _answered(self, decision: Decision, stack: Sequence[Mapping[str, Any]]) -> DecisionResponse | None:
        """Counter the spell on top, or not, by playouts; None when that is not the question (Playbook v2 has it)."""
        top, below = stack[-1], stack[-2] if len(stack) > 1 else None
        passing = decision.first("passPriority")
        if passing is None or len(stack) > 2 or top.get("abilityKind") or decision.game.step not in OPEN_STEPS or \
                below is not None and (str(below.get("controller")) != decision.player_id or below.get("abilityKind")):
            return None
        bare = Decision(decision.request_id, decision.player_id, decision.raw,
                        type(decision.game)({**decision.game.raw, "stack": []}, decision.player_id))
        seat = self._seat(bare)
        tree = self._tree(seat, decision)
        root = dict(seat.marking)
        turn = tree.e.where(root)[0]
        options: dict[str, list[Action]] = {}
        for card in tree.contres["me"]:
            actions = [a for a in decision.actions if a.kind == "castSpell"
                       and (a.label or "").startswith(f"Cast {_front(card)} from hand") and _aims(a, top)]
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

        def play(key: str, deal: Any) -> tuple[float, int]:
            m, order = tree.melange(root, deal)
            tree.root = root
            if key == "pass":
                m = tree.contre(m, mine) if mine is not None else tree.resout(m, spell)
            else:
                paid = tree.facon(m, "me", key, turn)
                tax = tree.contres["me"][key]["taxe"]
                payer = tree.taxe(paid, "opponent", tax) if tax else None
                if payer is not None:
                    m = tree.contre(payer, mine) if mine is not None else tree.resout(payer, spell)
                elif mine is not None:
                    m = tree.resout(tree.cimetiere(paid, spell[1]), mine)
                else:
                    m = tree.parole_contre("opponent", paid, tree.lance["me", key], spell, root, 1)
            return tree.tours(m, root, order, self.turns)

        prior = dict.fromkeys(["pass", *options], 0.0)
        names = {"pass": f"Let {top['card']['definition']['name']} resolve", **{c: f"Counter it with {c}" for c in options}}
        self.value_counters["stack.weighed"] += 1
        means = self._explore(tree, prior, play, bare, root, names)
        if means is None:
            return None
        best = max(means, key=lambda k: means[k])
        if best == "pass":
            other = await self._about(decision, [a for a in decision.actions if a.kind != "passPriority"
                                                 and not (a.raw.get("decisions") or {}).get("manaAbility")
                                                 and not any(a in way for way in options.values())])
            if other is not None:
                return self._unread(decision, other)
        said = f"{names[best]}: {means[best]:+.2f} over the next turns, against " + ", ".join(
            f"{means[k]:+.2f} ({names[k]})" for k in means if k != best)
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


def _sources(decision: Decision, net: PetriNet, move: Transition) -> list[str]:
    """My objects that may be what this move is played from, the likeliest first: in the zone the net takes the card
    from (else the battlefield for an ability, the hand for the rest), an untapped one before a tapped one. Copies
    that look the same are one; two at most, the Engine stops asking after three refusals."""
    names = _names(_acting_card(net, move))
    taken = [ZONES[p.split(":")[0]] for p, _ in move.inputs if p.count(":") >= 2 and p.split(":")[0] in ZONES
             and p.split(":")[1] == "me" and _names(p.split(":", 2)[2]) & names]
    first = [*taken, "battlefield" if move.kind in ("activate", "mana") else "hand"]
    me = decision.game.me
    found: dict[tuple[Any, ...], str] = {}
    for zone in dict.fromkeys([*first, "hand", "battlefield", "graveyard", "exile", "commandZone"]):
        for card in sorted(me.zone(zone), key=lambda c: c.tapped):
            if _names(card.name) & names:
                found.setdefault((zone, card.tapped), card.id)
    return list(found.values())[:2]


def _aims(action: Action, item: Mapping[str, Any]) -> bool:
    """Whether the option targets that stack item, when it names one."""
    said = str(action.raw.get("targets") or "") + str(action.raw.get("decisions") or "")
    return "stackId" not in said or f"'{item.get('id')}'" in said


def _same(a: DeckList, b: DeckList) -> bool:
    return sum((a.copies & b.copies).values()) >= 45


def _settled(got: Mapping[str, list[float]]) -> bool:
    """Each other move is behind the best one by three standard errors, or level with it (`LEVEL`, two of them
    counted), with eight playouts each at least. The n-th playout of every move is on the same deal: what counts is
    the difference on each deal."""
    if any(len(v) < 8 for v in got.values()):
        return False
    best = max(got, key=lambda k: statistics.mean(got[k]))
    for key, values in got.items():
        apart = [a - b for a, b in zip(got[best], values, strict=False)]  # (as many as the one tried least)
        mean, error = statistics.mean(apart), math.sqrt(statistics.variance(apart) / len(apart))
        if key != best and mean <= 3 * error + 1e-6 and abs(mean) + 2 * error > LEVEL:
            return False
    return True
