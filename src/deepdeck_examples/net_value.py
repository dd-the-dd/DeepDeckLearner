"""Playbook v3.2: plan the line with the best expected win share (probability x value), then play it.

When it has no plan for the position, the agent reads the marking of the decision in the Petri
net, lists its lines to a small horizon (the rest of its turn, then the opponent's next
combat), and weighs each over the opponent's scenarios (`effect_graph/scenarios.py`): no
intervention, an instant-speed answer, an answer on the opponent's turn, each with the
probability that the opponent can make it. A line's value is the sum of probability x value on
one signed scale (`effect_graph/win_share.py`): my share of the win, positive, less the
opponent's, negative. The line with the best value is played; one worth +1 in every scenario
wins whatever they do.

**The plan** (`effect_graph/premove.py`, `premove`). The line chosen is kept as the moves I make up
to my next draw and the position each expects. At the next decisions, while the Engine's position
is the one expected, the plan's next move is played and nothing is searched. It is weighed again
when something the plan did not expect shows (`_lost`, counted by reason): a card in my hand, an
opponent's card or declaration, a move that did not do what the net said. What was read stays in
the evaluator's tables, so a plan taken up again goes on in the same tree.

**The deck's lines** (`effect_graph/deck_lines.py`, `line_values`): what each side still has coming
counts beside the damage dealt.

**The budget** (`max_ms`) is the whole decision's, and a line that cannot be read in time is left out.
With nothing read in time, Playbook v2 decides.

**Beside the decisions** (`net_ahead.Ahead`, one thread). A net and its search tables take longer than a
decision has, so they are made as soon as the cards they need show (`background`): before the game, and
when a card of the opponent's is still on the stack. A decision that comes first waits for them if they
are about to be ready, else is weighed on the last net, where the new card is one it does not know
(`stale`). When nothing is being built, the last reading the clock cut goes on (`ponder`): the positions
it reads are found in the tables by the decisions after.

**What each part is worth alone.** `investment`, `clock`, `development`, `premove`, `line_values`, `fast`,
`background`, `stale`, `ponder` and `early` are constructor options; one left at None takes `DEEPDECK_NET_VALUE_<NAME>` (0 or 1), else its
default (`OPTIONS`). `decision_record()` says what the last decision did, for a bench to keep.

- **Attackers, blockers:** the declaration of the best line, decided once per combat and
  declared one creature at a time.
- **Priority, no plan:** Playbook v2 names its action first. It stands while the best line that starts
  with it is within `margin` (in P(win), `components.VetoMarginArbiter`) of the best line of
  all: the horizon is short, so a land or a creature that changes neither combat is worth the
  same as a pass here, and Playbook v2 knows better. Otherwise the best line's first move is
  played. An action of Playbook v2 the net cannot map stands too.
- **Priority, a planned pass:** Playbook v2 is asked too (it searches nothing). A move it wants and
  the plan was not weighed against has the position weighed again, once per move and per play of the
  plan: a move put off for another play is weighed again once that play has resolved.
- **Nothing but a pass to choose:** it passes.
- **My own move on the stack, a plan under way:** it passes, the move resolves.
- **Any other stack, no deck, an error:** Playbook v2 decides.

The agent holds a `net_adversary.AdversarialPlannerAgent` and uses it as its bridge to the
Engine (composition): the net of the decision, its marking, the opponent's holdings, the
Engine action of a net step, the declarations of a combat, and the choices a played step asks
as it resolves. The planner's own proof search never runs for a decision this agent plans.

Every decision says what it weighed: `explain()` (a plain dict), also under
`netPlan["winShare"]` of the decision's explanation.
"""

from __future__ import annotations

import json
import math
import os
import time
import traceback
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from deepdeck_agent import Agent, Decision, DecisionResponse, Game
from deepdeck_agent.decisions import Action
from deepdeck_agent.protocol import DecisionResolvedRequest

from .effect_graph import netkernel
from .effect_graph.adversarial import AndOrSearch
from .effect_graph.comparator import hidden_keys
from .effect_graph.components import ARBITERS, EVALUATORS
from .effect_graph.deck_lines import DeckLines, Potential
from .effect_graph.first_to_win import DeckAnswers, FirstToWinPotential
from .effect_graph.pace import paced
from .effect_graph.petri import PetriNet, marking_from_decision
from .effect_graph.petri_ir import _mana_value
from .effect_graph.petri_kinds import UNKNOWN_KIND, UNKNOWN_TOKEN
from .effect_graph.premove import END, PASS, Plan, Point, make_plan
from .effect_graph.prune import Pruned, prune
from .effect_graph.scenarios import Choice, Line, ScenarioSearch
from .effect_graph.search import NetSearch, SearchResult, Step, marking_key
from .effect_graph.win_share import OutOfTime, WinShare
from .forge_reference import sacrificed_as_cost
from .net_adversary import AdversarialPlannerAgent
from .net_ahead import Ahead, Job
from .net_planner import PLANNED, _acting_card, _names, _same_card, stacked_spells

MODEL = "net-value/v1"
EVALUATOR = "win-share-v1"
DEFAULT_MARGIN = 0.01
"""In P(win): one point, two points of win share (less than one damage on twenty life)."""
RESERVE = 0.1
"""The share of the budget kept for what follows the search: Playbook v2's say in how to play the
move, and the plan."""
OPTIONS = {"premove": True, "line_values": True, "investment": True, "clock": True, "development": False,
           "fast": True, "background": True, "stale": True, "ponder": True, "early": True}
"""The agent's switches and their defaults (`NetValueAgent.__init__`, `_option`)."""
WAITING = 0.5
"""The share of the time left that a decision waits for a net being built, before it does without."""
EARLY_MS = 100.0
"""With `early`, a reading has this long (a quarter of the budget at most) whatever was spent before it."""
DEADLINE_MARGIN_MS = 100.0
"""The answer is ready this long before the Engine stops waiting for it: what the default budget leaves
of the Engine's shortest time control (500 ms)."""
PONDER_SECONDS = 2.0
"""How long the thread goes on with one position, over all the pauses."""
COUNTED = ("perms", "creatures", "lands", "artifacts")
"""The places that count a side's permanents (`marking_from_decision`)."""
PERMANENTS = ("Creature", "Artifact", "Enchantment", "Land", "Planeswalker", "Battle")
_DECK_LINES: dict[str, DeckLines] = {}
"""The lines of the decks played in this process, found once per list (`_lines_of`)."""
_DECK_ANSWERS: dict[int, tuple[DeckLines, DeckAnswers]] = {}
"""The answers of the same decks, by their lines (`_answers_of`)."""
AT_HAND = "atHand"
"""In the key of a net of the cards that are there only (`_at_hand`): no other position's net."""
_MY_ZONES = ("hand", "battlefield", "graveyard", "exile", "command")


BASIC_LAND_TYPES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
_NOW, _NEAR, _WIDE = range(3)
"""The sizes of a net of the cards at hand (`NetValueAgent._there`)."""


@dataclass
class _There:
    """The cards of a net of the cards at hand."""

    key: frozenset[str]
    cards: frozenset[str]
    """The part of the key that names my cards."""
    deck: list[Mapping[str, Any]]
    mine: Sequence[Mapping[str, Any]]
    seen: list[Mapping[str, Any]]
    depth: int


@dataclass
class _Seat:
    """A decision's position on the net."""

    net: PetriNet
    andor: AndOrSearch
    marking: dict[str, float]
    observed: dict[str, float]
    skip: frozenset[str]
    """The view quantities this decision does not show."""


@dataclass
class _Ready:
    """A net made beside the decisions, with what reading a position on it needs."""

    built: tuple[PetriNet, NetSearch]
    pruned: Pruned | None = None
    andor: AndOrSearch | None = None
    search: ScenarioSearch | None = None
    lines: DeckLines | None = None
    """The deck's lines `search` counts."""


@dataclass
class _Rest:
    """A reading the clock cut: `go` takes it up again for so many seconds."""

    go: Callable[[float, Callable[[], bool]], None]
    left: float = PONDER_SECONDS


class NetValueAgent(Agent):
    """Playbook v3.2 around a fallback agent (Playbook v2)."""

    evaluator = EVALUATOR

    def __init__(self, fallback: Agent, *, max_ms: float = 400.0, turn_ms: float | None = None, moves: int = 2,
                 margin: float = DEFAULT_MARGIN, premove: bool | None = None, line_values: bool | None = None,
                 investment: bool | None = None, clock: bool | None = None, development: bool | None = None,
                 fast: bool | None = None, background: bool | None = None, stale: bool | None = None,
                 ponder: bool | None = None, early: bool | None = None, planner: AdversarialPlannerAgent | None = None) -> None:
        self.planner = planner or AdversarialPlannerAgent(fallback)
        """The bridge to the Engine (the module's docstring)."""
        self.fallback = fallback
        self.max_ms = max_ms
        """The time of one decision; the lines not read when it runs out are left out (`truncated`)."""
        self.turn_ms = _turn_ms(turn_ms)
        """The time of all the decisions of one turn (`_share`); None: `max_ms` each."""
        self._turn: tuple[int, float] = (0, 0.0)
        """The turn the decisions are in, and the milliseconds they have taken."""
        self._quick: dict[str, Any] | None = None
        """With `turn_ms`, what the decision was worth after the time it has without (`_weigh`)."""
        self.moves = moves
        """Plays of mine a line may make before its attack (`ScenarioSearch.moves`)."""
        self.margin = margin
        self.arbiter = ARBITERS["veto-margin"](margin)
        self.premove = _option("premove", premove)
        """Play the plan's next move while nothing unexpected shows; off: weigh at every decision."""
        self.line_values = _option("line_values", line_values)
        """Count what each side still has coming (`deck_lines.Potential`); off: damage alone."""
        self.investment = _option("investment", investment)
        """My own payments are not the opponent's progress (`ScenarioSearch.investment`), and a land that
        finds a land counts as its mana (`Potential.land_finders`)."""
        self.clock = _option("clock", clock)
        """What is coming is read against the life left at the end of the line, over the attacks each side
        has left (`Potential.clock`); off: the fixed three attacks and four turns."""
        self.development = _option("development", development)
        """Cards in hand and the mana to use them have a worth, on both sides (`Potential.development`)."""
        self.fast = _option("fast", fast)
        """Build no table of the relaxed heuristic (this agent never asks for it), read each position once,
        and use the compiled net kernel when it is built. The values are the same either way."""
        self.planner.light = self.fast
        self.background = _option("background", background)
        """Make the nets and their tables beside the decisions (`net_ahead.Ahead`); off: on the clock of the
        decision that needs them. The nets are the same either way."""
        self.stale = _option("stale", stale)
        """While the net of the position is being made, weigh the lines on the last one, or on one of the cards at
        hand (`_at_hand`); off: Playbook v2 decides. Never with time enough to wait."""
        self.ponder = _option("ponder", ponder)
        """Go on, beside the decisions, with a reading the clock cut."""
        self.early = _option("early", early)
        """Read Playbook v2's line and its simplest rivals before all the lines are listed
        (`ScenarioSearch._early`), and always leave a reading `EARLY_MS`."""
        self.ahead = Ahead()
        self.near = Ahead()
        """The same for the nets of the cards at hand, that cannot wait for the deck's (`_at_hand`)."""
        self._near_wide: tuple[int, frozenset[str]] | None = None
        """The last job asked of `near`, when it was one of the larger nets: a smaller one takes its place."""
        self._near_failed: set[tuple[int, frozenset[str]]] = set()
        self.parts = True
        """Whether a decision with no net made yet reads the net of the cards there (`_at_hand`)."""
        self._bare: tuple[tuple[int, frozenset[str]], tuple[PetriNet, NetSearch]] | None = None
        """The net made before the game (the thread's own: `_asked`)."""
        self._rest: _Rest | None = None
        self._failed: set[frozenset[str]] = set()
        """The keys of the nets the thread could not make."""
        self._policy: Line | None = None
        self._before: Counter[str] = Counter()
        self._recorded: dict[str, Any] | None = None
        self._plan: Plan | None = None
        self._floated: str | None = None
        """The move that is being played when it is only the mana for the line's first one (`TurnTreeAgent._offered`)."""
        self._lines: DeckLines | None = None
        self._started = 0.0
        self._answer_by: float | None = None
        """When the Engine stops waiting for the decision to come, on this process's clock (`answer_by`)."""
        self._budget = max_ms
        """The milliseconds the decision has from `_started`: `max_ms` or its share of the turn's, less when
        the Engine's deadline is nearer (`_allowed`)."""
        self.planner.refit = self._refit
        self.decision_ms: dict[str, list[float]] = {"planned": [], "premoved": []}
        self._searches: dict[int, tuple[PetriNet, ScenarioSearch]] = {}
        self._attached: dict[int, PetriNet] = {}
        """The nets a kernel was asked for (one it cannot express is asked once)."""
        self._explanation: dict[str, object] | None = None
        self._choice: Choice | None = None
        self.value_counters: Counter[str] = Counter()
        self.value_errors: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if name in {"planner", "fallback"}:
            raise AttributeError(name)
        return getattr(self.planner, name)

    # -- the planner's hooks (it passes them on to Playbook v2) ---------------------------------

    def use_deck(self, cards: Sequence[Mapping[str, Any]]) -> None:
        self._forget_ahead()
        self.planner.use_deck(cards)
        self._find_lines()
        self._foresee({}, "")

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        await self.planner.analyze_starting_situation(observation, known_deck)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        self._plan = self._rest = None
        self._turn = (0, 0.0)
        self.ahead.pause()
        deck = self.planner._deck
        await self.planner.on_game_start(game, known_deck)
        if self.planner._deck is not deck:
            self._forget_ahead()
        self._find_lines()
        self._foresee(game.raw, game.player_id)

    def _forget_ahead(self) -> None:
        """Another deck: nothing made or being made beside the decisions is of use."""
        self.ahead.clear()
        self.near.clear()
        self._failed.clear()
        self._near_failed.clear()

    def _find_lines(self) -> None:
        """My deck's lines, found before the game (never on a decision's time)."""
        if not self.line_values or not self.planner._deck:
            return
        try:
            lines = _lines_of(self.planner._deck)
        except Exception as error:  # noqa: BLE001 - the board alone is valued
            self.value_counters["linesFailed"] += 1
            self._note(error)
            lines = DeckLines([])
        if lines is not self._lines:
            self._lines = lines
            self._searches.clear()

    async def on_observation(self, game: Game) -> None:
        await self.planner.on_observation(game)

    async def on_event(self, event: Any, game: Game) -> None:
        await self.planner.on_event(event, game)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        await self.planner.on_decision_resolved(result)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        self._rest = None
        self.ahead.pause()
        await self.planner.on_game_end(outcome)

    @property
    def last_decision_explanation(self) -> dict[str, object] | None:
        return self._explanation if self._explanation is not None else self.planner.last_decision_explanation

    def explain(self) -> dict[str, Any] | None:
        """What the last planned decision weighed (`Choice.explain`): the move, its expected
        value, each scenario with its probability, value and line, my best line and the
        opponent's. None when Playbook v2 decided alone."""
        return self._choice.explain() if self._choice is not None else None

    def answer_by(self, deadline_unix_ms: float) -> None:
        """The next decision's deadline, as the Engine's request gives it (`deadlines.pass_deadlines`): one
        that waited behind another has less than `max_ms` left, or nothing."""
        self._answer_by = time.perf_counter() + deadline_unix_ms / 1000 - time.time()

    # -- decisions -----------------------------------------------------------------------------

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self._explanation = None
        self._choice = None
        self._policy = None
        self._recorded = None
        self._quick = None
        came = time.perf_counter()
        if self._turn[0] != decision.game.turn:
            self._turn = (decision.game.turn, 0.0)
        self.ahead.pause()  # (from here on the nets and their tables are this thread's)
        try:
            with self.ahead.held(), self.near.held():
                return await self._answer(decision)
        finally:
            self._answer_by = None
            self._turn = (self._turn[0], self._turn[1] + 1000 * (time.perf_counter() - came))
            self._foresee(decision.game.raw, decision.player_id)
            self._think_on()

    async def _answer(self, decision: Decision) -> DecisionResponse:
        planner = self.planner
        if decision.kind not in PLANNED or not planner._deck:
            # a choice a played step asks as it resolves, or anything Playbook v2 owns
            return await planner.make_decision(decision)
        planner.clock.start()
        self._started = time.perf_counter()
        self._budget = self._allowed()
        self._before = Counter(self.value_counters)
        self.value_counters["decisions"] += 1
        before = self.value_counters["planned"]
        try:
            if self._budget <= 0:
                self._plan = None
                return await self._fall_back(decision, "late")
            if decision.kind == "priority":
                return await self._priority(decision)
            return await self._combat(decision)
        except _NoNet:
            self._plan = None
            return await self._fall_back(decision, "noNet")
        except Exception as error:  # noqa: BLE001 - the agent never stops the game
            self._note(error)
            planner._combat = {}
            self._plan = None
            return await self._fall_back(decision, "error")
        finally:
            ms = 1000 * (time.perf_counter() - self._started)
            self.decision_ms["planned" if self.value_counters["planned"] > before else "premoved"].append(ms)
            if ms > self._budget:
                self.value_counters["overBudget"] += 1
            self._recorded = {"turn": decision.game.turn, "step": decision.game.step, "kind": decision.kind,
                              "ms": round(ms, 1), "budget": round(self._budget, 1)}

    def decision_record(self) -> dict[str, Any] | None:
        """What the last decision did, as a small dict (None when it was not this agent's to weigh): the
        counters it moved (`did`: "premoved", "override", "kept", "replan.<why>", "fallback.<why>",
        "noTime", ...), the two best lines and Playbook v2's with their values, how much was read, and
        the time by phase."""
        if self._recorded is None:
            return None
        out = dict(self._recorded)
        out["did"] = sorted(k for k, n in self.value_counters.items() if n > self._before[k] and k != "decisions")
        out["phases"] = {k: round(ms, 1) for k, ms in self.planner.clock.ms.items() if ms >= 0.1}
        if (choice := self._choice) is not None:
            ranked = sorted(choice.lines, key=Choice.rank, reverse=True)
            out.update({"best": [[line.label, round(line.value, 4)] for line in ranked[:2]],
                        "lines": len(ranked), "readings": choice.readings, "width": choice.width,
                        "standing": round(choice.standing, 4), "moves": self.moves, "limits": sorted(choice.limits),
                        "passes": choice.passes, "reach": dict(choice.reach)})
            if self._quick is not None:
                out["quick"] = self._quick
            if self._policy is not None:
                out["policy"] = [self._policy.label, round(self._policy.value, 4)]
        return out

    def _note(self, error: Exception) -> None:
        if len(self.value_errors) < 5:
            self.value_errors.append("".join(traceback.format_exception_only(type(error), error)).strip()
                                     + " @ " + traceback.extract_tb(error.__traceback__)[-1].name)

    async def _fall_back(self, decision: Decision, reason: str) -> DecisionResponse:
        """Playbook v2 decides alone (the planner's plain fallback: no search, no veto)."""
        self.value_counters[f"fallback.{reason}"] += 1
        response = await self.planner._plain_fallback(decision, reason, None)
        base = self.planner.last_decision_explanation or {}
        self._explanation = {**base, "netPlan": {"model": MODEL, "fallback": reason}}
        return response

    def _seat(self, decision: Decision) -> _Seat:
        """The decision's position on the net."""
        planner = self.planner
        net, andor = planner._searcher(decision, self._net_of(decision) if self.background else None)
        if self.fast and net.kernel is None and id(net) not in self._attached:
            with planner.clock.phase("kernel"):
                if len(self._attached) > 64:
                    self._attached.clear()
                self._attached[id(net)] = net
                netkernel.attach(net, wanted=True)
        if self.early:
            with planner.clock.phase("searchObject"):
                self._search(net, andor).e.warm()  # (nothing in it can be stopped: not in a reading's time)
        marking = planner._marking(net, decision)
        return _Seat(net, andor, marking, planner._observed(net, decision, marking),
                     frozenset(hidden_keys(decision.game.raw, decision.player_id) | {"triggers:"}))

    def _weigh(self, decision: Decision, seat: _Seat, going_on: Plan | None = None, *,
               marking: Mapping[str, float] | None = None,
               prefer: Callable[[Line], bool] | None = None) -> Choice | None:
        """The lines of the decision's position, weighed in the time that is left; None when none
        could be. `going_on`: the plan the position (`marking`, its own) is still on, whose values
        and tree carry on."""
        planner = self.planner
        self.value_counters["planned"] += 1
        left = self._left()
        if self.early:
            left = max(left, min(EARLY_MS / 1000, self._budget / 4000, self._remaining()))
        priority = decision.kind == "priority"
        root = seat.marking if marking is None else marking
        search = self._search(seat.net, seat.andor)
        holdings = planner._holdings(decision, seat.net, root)

        def read(seconds: float, liked: Callable[[Line], bool] | None, widen: bool = False) -> Choice:
            return search.choose(root, holdings, settled=priority, moves=self.moves if priority else 0,
                                 replies=priority, max_seconds=seconds,
                                 origin=going_on.origin if going_on is not None else None, prefer=liked,
                                 lone=decision.kind == "blockers", early=self.early, widen=widen)

        def go_on(seconds: float, halted: Callable[[], bool]) -> None:
            search.e.halted = halted
            try:
                read(seconds, None, self.turn_ms is not None)
            finally:
                search.e.halted = None

        self._rest = _Rest(go_on)
        if left <= 0:
            self.value_counters["noTime"] += 1  # (the net took it all; the next decision has it)
            return None
        with planner.clock.phase("winShare"):
            choice = self._read_on(read, left, prefer)
        if not choice.cut:
            self._rest = None
        self._choice = choice
        if choice.truncated:
            self.value_counters["truncated"] += 1
        if choice.out_of_time:
            self.value_counters["outOfTime"] += 1
        if choice.at_cap:
            self.value_counters["atCap"] += 1
        if choice.best is None and choice.lines:
            self.value_counters["lone"] += 1  # (one line read, its rivals not: no choice was made)
        return choice if choice.best is not None else None

    def _read_on(self, read: Callable[..., Choice], seconds: float,
                 prefer: Callable[[Line], bool] | None) -> Choice:
        """The reading a decision of `max_ms` has time for, then, with more time (`turn_ms`), the same one
        begun again with all of it: what was read is in the tables, and once all is read the caps are raised
        (`ScenarioSearch._widen`). The first is kept (`_quick`), so a game says which choices the time
        changed; it stands when the second had fewer complete passes."""
        spent = time.perf_counter() - self._started
        short = max(self.max_ms * (1 - RESERVE) / 1000 - spent, min(EARLY_MS, self.max_ms / 4) / 1000)
        if self.turn_ms is None or seconds <= short:
            return read(seconds, prefer)
        began = time.perf_counter()
        first = choice = read(short, prefer)
        ms = 1000 * (time.perf_counter() - began)
        left = self._left()
        if first.open and left > 0:
            more = read(left, prefer, True)
            more.readings += first.readings
            more.seconds = time.perf_counter() - began
            if first.best is None or more.best is not None and more.passes >= first.passes:
                choice = more
        self._quick = {**self._outcome(first, prefer), "ms": round(ms, 1), "lines": len(first.lines),
                       "readings": first.readings, "width": first.width, "limits": sorted(first.limits),
                       "passes": first.passes, "reach": dict(first.reach)}
        self._quick["changed"] = self._quick["plays"] != self._outcome(choice, prefer)["plays"]
        return choice

    def _outcome(self, choice: Choice, prefer: Callable[[Line], bool] | None) -> dict[str, Any]:
        """The best line of a choice, Playbook v2's best one, and the line that is played: the best one
        when it is above the margin, or when no move of Playbook v2's was asked for; None is its action."""
        best = choice.best
        policy = choice.best_of(prefer) if prefer is not None else None
        plays = best
        if prefer is not None and best is not None and \
                (policy is None or not self.arbiter.overrides(_p(best.value), _p(policy.value))):
            plays = None
        return {"best": [best.label, round(best.value, 4)] if best is not None else None,
                "policy": [policy.label, round(policy.value, 4)] if policy is not None else None,
                "plays": plays.label if plays is not None else None}

    def _search(self, net: PetriNet, andor: AndOrSearch) -> ScenarioSearch:
        cached = self._searches.get(id(net))
        if cached is None or cached[0] is not net:
            if len(self._searches) > 16:
                self._searches.clear()
            cached = self._searches[id(net)] = (net, self._scenarios_on(net, andor, self._lines))
        return cached[1]

    def _scenarios_on(self, net: PetriNet, andor: AndOrSearch, lines: DeckLines | None) -> ScenarioSearch:
        evaluator = EVALUATORS[self.evaluator](andor)
        assert isinstance(evaluator, WinShare)
        if self.line_values:
            evaluator.potential = self._potential(net, lines)
        return ScenarioSearch(evaluator, moves=self.moves, investment=self.investment)

    def _potential(self, net: PetriNet, lines: DeckLines | None) -> Potential:
        return Potential(net, lines, land_finders=self.investment, clock=self.clock, development=self.development)

    def _left(self) -> float:
        """The seconds the decision still has for its search."""
        return self._remaining() - min(self._budget, self.max_ms) * RESERVE / 1000

    def _remaining(self) -> float:
        """The seconds until the answer must be ready."""
        return self._budget / 1000 - (time.perf_counter() - self._started)

    def _allowed(self) -> float:
        """The decision's milliseconds: `max_ms` (or `_share`), or what is left until `DEADLINE_MARGIN_MS`
        before the Engine's deadline when that is less."""
        most = self._share()
        if self._answer_by is None:
            return most
        return max(0.0, min(most, 1000 * (self._answer_by - self._started) - DEADLINE_MARGIN_MS))

    def _share(self) -> float:
        """What a decision may take of its turn's time: half of what is left, and `max_ms` at least. How many
        decisions of the turn will bring something new (a card drawn, an answer, blocks) is not known, and
        none is known to matter more than the others: as much is kept for them as this one may take. A
        decision that follows the plan takes next to nothing, so its share stays for the others."""
        if self.turn_ms is None:
            return self.max_ms
        return max(self.max_ms, (self.turn_ms - self._turn[1]) / 2)

    # -- beside the decisions

    def _net_of(self, decision: Decision) -> PetriNet:
        """The full net to read the decision on: its own, made ahead or waited for; the last one while its
        own is being made (`stale`). `_NoNet` when there is none to use."""
        planner = self.planner
        self._collect()
        key, _, _ = planner._listed(decision.game.raw, decision.player_id)
        job = self._asked(decision.game.raw, decision.player_id)
        if job is not None:
            left = WAITING * self._left()
            known = self._closest(key) if self.stale else None
            # (one that has taken longer than that already is no closer to its end: the cards at hand are read)
            if self.ahead.remaining(job) <= left if known is not None else self.ahead.spent(job) <= left or not self.stale:
                with planner.clock.phase("waitNet"):
                    self.ahead.wait(job, left)
                self.value_counters["net.waited"] += 1
                self._collect()
                known = self._closest(key) if self.stale else None
            if key not in planner._nets and key not in self._failed:
                if known is None and self.stale:
                    known = self._at_hand(decision)
                if known is None:
                    raise _NoNet
                self.value_counters["net.stale"] += 1
                return self._with_stack(known, decision)
        if key not in planner._nets:  # (it could not be made: failing again here would only take time)
            known = (self._closest(key) or self._at_hand(decision)) if self.stale else None
            if known is None:
                raise _NoNet
            return self._with_stack(known, decision)
        return self._with_stack(planner._net(decision)[0], decision)

    def _with_stack(self, known: PetriNet, decision: Decision) -> PetriNet:
        """`known`, a net made for other cards, when it plays the opponent's spells on the stack; else the net of the cards
        at hand, which is made with them: a spell the net does not have cannot be weighed, nor can its answers."""
        names = {str(c.get("name")) for c in stacked_spells(decision.game.raw, decision.player_id)}
        if not names or names <= {str(t.card) for t in known.transitions.values() if t.side == "opponent" and t.kind == "cast"}:
            return known
        return self._at_hand(decision, wide=False) or known

    def _at_hand(self, decision: Decision, wide: bool = True) -> PetriNet | None:
        """While no net of my deck is made yet (it may take minutes): a net of cards that are there. A play made on
        it is weighed as on the whole one, which only adds the moves of cards still to come; with no net at all the
        turn was passed, its land drop lost.

        Three sizes (`_There`), each kept once made. The two larger ones are made beside the decisions, by a thread
        of their own (`near`): they can take longer than a decision has, and what one began the next goes on with.
        The smallest, what I could play now, is made here when no net made so far has all of it, **however long it
        takes** (a tenth of a second, as a rule; the Engine's deadline is the only limit): a decision always has its
        own cards to play from. None only when they cannot be read. `wide`: the largest is wanted too."""
        if not self.parts:
            return None
        planner = self.planner
        raw, player_id = decision.game.raw, decision.player_id
        now, near = (self._there(raw, player_id, size) for size in (_NOW, _NEAR))
        most = self._there(raw, player_id, _WIDE) if wide else near
        if most.key not in planner._nets:
            job = self._ask_near(near, most, raw, player_id)
            if job is not None and near.key not in planner._nets and self.near.spent(job) <= (left := WAITING * self._left()):
                with planner.clock.phase("waitNet"):
                    self.near.wait(job, left)
            self._collect_near()
        key = next((size.key for size in (most, near) if size.key in planner._nets), None)
        if key is None:
            made = [k for k in planner._nets if AT_HAND in k]
            key = max(made, key=lambda k: (len(k & now.cards), len(k & near.key), -len(k - near.key)), default=None)
            if key is None or not {k for k in now.key if k in now.cards or k.startswith("seen:")} <= key:
                key = self._made_now(now, raw, player_id, key)
            if key is None:
                return None
        self.value_counters["net.atHand"] += 1
        return planner._nets[key][0]

    def _made_now(self, there: _There, raw: Mapping[str, Any], player_id: str,
                  other: frozenset[str] | None) -> frozenset[str] | None:
        """The key of the net of `there`, made on the decision's time; `other`, one that lacks some of its cards,
        when there is one and that time runs out. What it takes over its share is given back to the reading."""
        planner = self.planner
        began, left = time.perf_counter(), WAITING * self._left()
        last = self._answer_by - DEADLINE_MARGIN_MS / 1000 if self._answer_by is not None else None
        until = began + max(0.0, left) if other is not None else last

        def in_time() -> None:
            if until is not None and time.perf_counter() > until:
                raise OutOfTime

        try:
            with planner.clock.phase("netAtHand"), paced(in_time):
                self._adopt(there.key, self._made(there, raw, player_id))
        except OutOfTime:
            self.value_counters["net.atHandLate"] += 1
            return other
        except Exception as error:  # noqa: BLE001 - as with no net
            self._note(error)
            return other
        finally:
            over = time.perf_counter() - began - max(0.0, left)
            if over > 0:
                most = float("inf") if last is None else 1000 * (last - self._started)
                self._budget = max(self._budget, min(self._budget + 1000 * over, most))
        return there.key

    def _there(self, raw: Mapping[str, Any], player_id: str, size: int) -> _There:
        """The cards that are there, by `size`. `_NOW`: mine in play, and in hand the lands and what the mana in
        sight could cast (all my hand, to answer with, when the opponent has a spell on the stack). `_NEAR`:
        all my hand, the opponent's cards in play, and my deck's lands of a basic land type (what a fetch finds). `_WIDE`: every zone I see, and all my deck's lands."""
        planner = self.planner
        me: Mapping[str, Any] = next((p for p in raw.get("players") or [] if str(p.get("id")) == player_id), {})

        def names(player: Mapping[str, Any], *zones: str) -> set[str]:
            return {face for zone in zones for c in player.get(zone) or [] for face in _faces(c.get("definition"))}

        rows = [c.get("definition") or {} for c in me.get("hand") or []]
        stacked = stacked_spells(raw, player_id)
        if size == _NOW:
            mana = 1 + len(me.get("battlefield") or []) + sum(
                "Land" not in str(c.get("typeLine") or "") and _mana_value(c) == 0 for c in rows)
            there = names(me, "battlefield", "command") | {
                face for c in rows if stacked or "Land" in str(c.get("typeLine") or "") or _mana_value(c) <= mana
                for face in _faces(c)}
            shown: set[str] = set()
        else:
            zones = _MY_ZONES if size == _WIDE else ("hand", "battlefield", "command")
            there = names(me, *zones)
            shown = {face for p in raw.get("players") or [] for face in names(p, *(set(zones) - {"hand"}))}
        deck = [c for c in planner._deck if there & _faces(c)
                or size == _WIDE and "Land" in str(c.get("typeLine") or "")
                or size == _NEAR and "Land" in str(c.get("typeLine") or "")
                and any(kind in str(c.get("typeLine")) for kind in BASIC_LAND_TYPES)]
        _, mine, seen = planner._listed(raw, player_id)
        shown |= {face for c in stacked for face in _faces(c)}
        seen = [c for c in seen if shown & _faces(c)]
        cards = frozenset(str(c.get("name")) for c in deck) | {f"token:{c.get('name')}" for c in mine}
        return _There(cards | {AT_HAND, *(f"seen:{c.get('name')}" for c in seen), f"knownDepth:{planner._known_depth}"}
                      | ({f"{AT_HAND}:now"} if size == _NOW else set()), cards, deck, mine, seen, planner._known_depth)

    def _made(self, there: _There, raw: Mapping[str, Any], player_id: str,
              deck: Sequence[Mapping[str, Any]] | None = None, lines: DeckLines | None = None) -> _Ready:
        """The net of `there` and its tables, in whichever thread asks."""
        ready = _Ready(self.planner._built(there.deck, there.mine, there.seen, there.depth), lines=lines or self._lines)
        marking = marking_from_decision(ready.built[0], {"playerId": player_id, "observation": raw},
                                        decks={"me": self.planner._deck if deck is None else deck})
        return self._fitted(ready, marking)

    def _ask_near(self, near: _There, wide: _There, raw: Mapping[str, Any], player_id: str) -> Job | None:
        """The job of the smaller of the two nets that is not made yet. The larger never makes the smaller wait."""
        self._collect_near()
        deck, lines = self.planner._deck, self._lines
        for there, now in ((near, True), (wide, False)):
            name = (id(deck), there.key)
            if there.key not in self.planner._nets and name not in self._near_failed:
                cut = now and self._near_wide is not None and self.near.busy(name)
                self._near_wide = None if now else name
                return self.near.ask(name, partial(self._made, there, raw, player_id, deck, lines), cut)
        return None

    def _collect_near(self) -> None:
        for job in self.near.finished():
            if job.key[0] != id(self.planner._deck):
                continue
            if isinstance(job.value, _Ready):
                self._adopt(job.key[1], job.value)
            elif job.error is not None:
                self._near_failed.add(job.key)
                self._note(job.error)

    def _refit(self, net: PetriNet, marking: dict[str, float]) -> Pruned:
        """`net` pruned again for `marking`, with its tables: made by the thread and waited for like a net
        (`_net_of`), since it takes as long. `_NoNet` when it is not ready in time."""
        planner = self.planner
        key = next((k for k, built in planner._nets.items() if built[0] is net), None)
        if not self.background or key is None or AT_HAND in key:  # (a net of a few cards takes little)
            found = planner._pruned[id(net)] = prune(net, [marking])
            return found
        built, lines = planner._nets[key], self._lines
        name = (id(planner._deck), key, marking_key(marking))
        if self.ahead.busy(name):  # (a net is on its way: it comes first)
            self.value_counters["net.unfit"] += 1
            raise _NoNet
        job = self.ahead.ask(name, lambda: self._fitted(_Ready(built, lines=lines), marking))
        left = WAITING * self._left()
        if self.ahead.remaining(job) <= left:
            with planner.clock.phase("waitNet"):
                self.ahead.wait(job, left)
            self.value_counters["net.waited"] += 1
        self._collect()
        fitted = planner._pruned.get(id(net))
        if fitted is None or not fitted.covers(marking):
            self.value_counters["net.unfit"] += 1
            raise _NoNet
        return fitted

    def _fitted(self, ready: _Ready, *markings: Mapping[str, float]) -> _Ready:
        """`ready` with its net pruned for these positions, and the tables of the pruned net."""
        net = ready.built[0]
        if self.planner.prune_dead:
            ready.pruned = prune(net, markings, strangers=True)
            net = ready.pruned.net
        if self.fast:
            netkernel.attach(net, wanted=True)
        if ready.andor is None or ready.andor.net is not net:
            ready.andor = self.planner._tables(net)
        ready.search = self._scenarios_on(net, ready.andor, ready.lines)
        ready.search.e.warm()
        return ready

    def _closest(self, key: frozenset[str]) -> PetriNet | None:
        """The net made so far that knows the most of what `key` names, and the least besides."""
        nets = [k for k in self.planner._nets if AT_HAND not in k]
        best = max(nets, key=lambda k: len(k & key) - len(k - key), default=None)
        return self.planner._nets[best][0] if best is not None else None

    def _asked(self, raw: Mapping[str, Any], player_id: str) -> Job | None:
        """The job that makes the net of an observation and its tables (None: the net is known already).
        It reads nothing the decisions write."""
        planner = self.planner
        key, mine, seen = planner._listed(raw, player_id)
        if key in planner._nets or key in self._failed:
            return None
        deck, lines, depth = planner._deck, self._lines, planner._known_depth

        placed = bool(raw.get("players"))
        name = (id(deck), key, placed)  # (the deck lives as long as the job does: its id stays its own)

        def make() -> _Ready | None:
            bare, self._bare = self._bare, None
            built = bare[1] if bare is not None and bare[0] == (id(deck), key) else \
                planner._built(deck, mine, seen, depth)
            if not placed:  # before the game: the net alone, for the job that has a position
                self._bare = ((id(deck), key), built)
                return None
            # and for a permanent it does not know on either side: it may stand in for the next net
            position = marking_from_decision(built[0], {"playerId": player_id, "observation": raw}, decks={"me": deck})
            return self._fitted(_Ready(built, lines=lines), position, _strangers(built[0]))

        return self.ahead.ask(name, make)

    def _collect(self) -> None:
        """Take every net made since the last decision, the ones whose position is past too: they may
        stand in for the next. One that failed is left to the decision, whose own attempt says why."""
        for job in self.ahead.finished():
            deck, key, _ = job.key
            if deck != id(self.planner._deck):
                continue
            if isinstance(job.value, _Ready):
                self._adopt(key, job.value)
            elif job.error is not None:
                if key not in self.planner._nets:  # (else only new tables for it could not be made)
                    self._failed.add(key)
                self.value_counters["net.failed"] += 1
                self._note(job.error)

    def _adopt(self, key: frozenset[str], ready: _Ready) -> None:
        """Put what the thread made where the decisions look for it."""
        planner = self.planner
        self.value_counters["net.ahead"] += 1
        full = ready.built[0]
        planner._nets[key] = ready.built
        if ready.pruned is not None:
            planner._pruned[id(full)] = ready.pruned
        if ready.andor is not None:
            net = ready.andor.net
            planner._andor[id(net)] = (net, ready.andor)
            if self.fast:
                self._attached[id(net)] = net
            if ready.search is not None and ready.lines is self._lines:
                self._searches[id(net)] = (net, ready.search)

    def _foresee(self, raw: Mapping[str, Any], player_id: str) -> None:
        """Have the net made that the next decisions will need: the position's, with the opponent's cards
        still on the stack where they are going."""
        if not self.background or not self.planner._deck:
            return
        try:
            coming = _resolved(raw, player_id)
            if self._asked(coming, player_id) is not None and self.stale and self.parts and raw.get("players") \
                    and not any(AT_HAND not in k for k in self.planner._nets):
                self._ask_near(self._there(coming, player_id, _NEAR), self._there(coming, player_id, _WIDE), coming, player_id)
        except Exception as error:  # noqa: BLE001 - the decision that needs it makes it
            self._note(error)

    def _think_on(self) -> None:
        rest = self._rest
        if not self.ponder or rest is None or rest.left <= 0:
            return

        def thought(halted: Callable[[], bool]) -> None:
            began = time.perf_counter()
            try:
                rest.go(rest.left, halted)
            finally:
                rest.left = rest.left - (time.perf_counter() - began) if halted() else 0.0

        self.ahead.think(thought)

    # -- the plan

    def _found(self, decision: Decision, seat: _Seat) -> Point | None:
        """The point of the plan this decision is; None (the plan dropped, the reason counted) when
        there is none."""
        if not self.premove:
            return None
        plan = self._plan
        if plan is None:
            self._lost("noPlan")
        elif plan.net is not seat.net:
            self._lost("net")
        elif (point := plan.find(decision.kind, seat.observed, seat.skip)) is None:
            self._lost(plan.surprise(decision.kind, seat.observed, seat.skip))
        else:
            return point
        return None

    def _lost(self, reason: str) -> None:
        """The plan no longer stands: `cards`, `opponent` and `result` (`Plan.surprise`), `ended` (it
        went to my next draw), `horizon` (its line looked no further), `net` (a card the net did not
        have), `policy` (a move of Playbook v2 it was not weighed against), `unmapped`, `stack`."""
        self._plan = None
        self.value_counters[f"replan.{reason}"] += 1

    def _keep(self, seat: _Seat, choice: Choice, line: Line | None, origin: Mapping[str, float] | None = None,
              refused: set[str] | None = None) -> None:
        """`line` is the plan from here on: its first move is the one being played."""
        self._plan = None
        if not self.premove or line is None or line.base is None and not line.plays:
            return  # (a line of plays not read further is followed to its last play)
        evaluator = self._search(seat.net, seat.andor).e
        evaluator.deadline = self._started + self._budget / 1000
        try:
            plan = make_plan(evaluator, line, choice.root, origin=origin if line.start is None else line.start,
                             cap=self.moves if line.base is not None else line.plays, observed=seat.observed)
        except OutOfTime:
            return  # (the next decision is weighed)
        finally:
            evaluator.deadline = None
        plan.refused |= refused or set()
        plan.played(self._floated)
        self._plan = plan

    def _premoved(self, decision: Decision, plan: Plan, response: DecisionResponse,
                  base: Mapping[str, object] | None = None) -> DecisionResponse:
        plan.played(self._floated)
        self.value_counters["premoved"] += 1
        label = next((a.label for a in decision.actions if a.id == response.action_id), str(response.action_id))
        self._explanation = {
            **(base or {}), "kind": decision.kind, "choice": label,
            "reason": f"{label}: the next move of the plan ({plan.label}, {plan.value:+.0%}); nothing unexpected.",
            "netPlan": {"model": MODEL, "premoved": True, "line": plan.label, "value": round(plan.value, 4)}}
        return response

    async def _priority(self, decision: Decision) -> DecisionResponse:
        planner = self.planner
        passing = decision.first("passPriority")
        if stack := decision.game.raw.get("stack"):
            if self._plan is not None and passing is not None and \
                    all(str(o.get("controller")) == decision.player_id for o in stack):
                self.value_counters["resolving"] += 1
                self._explanation = {"kind": decision.kind, "choice": passing.label,
                                     "reason": f"{passing.label}: the plan's move resolves.",
                                     "netPlan": {"model": MODEL, "resolving": True}}
                return decision.choose(passing)
            if self._plan is not None:
                self._lost("stack")
            return await self._fall_back(decision, "stack")  # the net has no stack
        others = [a for a in decision.actions if a.kind != "passPriority"
                  and not (a.raw.get("decisions") or {}).get("manaAbility")]
        if passing is not None and not others and not decision.deferred:
            self.value_counters["forced"] += 1
            self._explanation = {"kind": decision.kind, "choice": passing.label,
                                 "reason": f"{passing.label}: nothing else to play.",
                                 "netPlan": {"model": MODEL, "forced": True}}
            return decision.choose(passing)
        seat = self._seat(decision)
        point = self._found(decision, seat)
        plan = self._plan if point is not None else None
        response: DecisionResponse | None = None
        if plan is not None and point is not None:
            if point.kind == END:
                self._lost("horizon")
            elif point.kind == PASS and passing is not None:
                self._floated = None
                response = await self._plan_passes(decision, others, plan)
                if response is None:
                    return self._premoved(decision, plan, decision.choose(passing))
                self._lost("policy")
            else:
                actions = await self._offered(decision, seat.net, point.steps)
                if actions:
                    base: Mapping[str, object] = {}
                    played = decision.choose(actions[0])
                    if len(actions) > 1:
                        played = await planner._ask_fallback(self._narrowed(decision, actions))
                        base = getattr(self.fallback, "last_decision_explanation", None) or {}
                    return self._premoved(decision, plan, played, base)
                self._lost("unmapped")
                plan = None  # the Engine is not where the plan thinks
        return await self._decide(decision, seat, plan, point if plan is not None else None, response)

    async def _offered(self, decision: Decision, net: PetriNet, steps: Sequence[Step]) -> list[Action] | None:
        """The Engine's actions for a line's first move."""
        return self.planner._action_for(decision, net, steps)

    async def _plan_passes(self, decision: Decision, others: Sequence[Action], plan: Plan) -> DecisionResponse | None:
        """The plan passes: Playbook v2's action when it has another one, not refused yet; None to pass."""
        response = await self.planner._ask_fallback(decision)
        wanted = next((a for a in others if a.id == response.action_id), None)
        return None if wanted is None or wanted.label in plan.refused else response

    @staticmethod
    def _narrowed(decision: Decision, actions: Sequence[Action]) -> Decision:
        """The decision with `actions` alone to choose from: the line picks the card, Playbook v2 picks
        how (payment, targets)."""
        return Decision(decision.request_id, decision.player_id,
                        {**decision.raw, "options": [a.raw for a in actions]}, decision.game)

    async def _decide(self, decision: Decision, seat: _Seat, going_on: Plan | None, point: Point | None,
                      response: DecisionResponse | None) -> DecisionResponse:
        """A priority decision weighed (`going_on`, `point`: the plan the position is still on)."""
        planner, net = self.planner, seat.net
        if response is None:
            response = await planner._ask_fallback(decision)
        base = getattr(self.fallback, "last_decision_explanation", None) or {}
        chosen = next((a for a in decision.actions if a.id == response.action_id), None)
        was = (chosen.label or chosen.id) if chosen is not None else str(response.action_id)

        def starts(line: Line) -> bool:
            return chosen is not None and self._starts(net, line, decision, chosen)

        choice = self._weigh(decision, seat, going_on, marking=point.marking if point is not None else None,
                             prefer=starts)
        origin = going_on.origin if going_on is not None else None
        refused = set(going_on.refused) if going_on is not None else set()
        if choice is None or choice.best is None:
            self._plan = None
            self.value_counters["kept.unread"] += 1
            self._explanation = {**base, "netPlan": {"model": MODEL, "fallback": "noLine"}}
            return response
        best = choice.best
        instead = False
        policy = self._policy = choice.best_of(starts)
        if policy is None and chosen is not None and chosen.kind == "castSpell":
            # its card cast another way (another player, another card exiled to pay): no value of a line is that
            # action's, so what stands is the line, played as it was read
            card = getattr(decision.card_for(chosen), "name", None)
            other = choice.best_of(lambda line: self._casts(net, line, card))
            if other is not None:
                policy = self._policy = other
                if not self.arbiter.overrides(_p(best.value), _p(other.value)) and planner._action_for(decision, net, other.steps):
                    best, policy = other, None
                    instead = True
        lost = self._paid_loss(decision, seat, chosen, point.marking if point is not None else seat.marking) \
            if policy is None and chosen is not None else 0.0
        refusing = instead or policy is None and self.arbiter.overrides(_p(best.value), _p(best.value - lost))
        if refusing and not instead:
            # no line says what the action gives, but what it pays is known: more than the margin
            self.value_counters["unvalued.paid"] += 1
        if policy is None and not refusing:
            self._plan = None
            self.value_counters["kept.unvalued"] += 1
            self._explain(decision, base, was, choice, None, f"{was}: Playbook v2's action, which no line of the "
                          f"net starts with; the best line weighed is {self._said(best)}.")
            return response
        if policy is not None and not self.arbiter.overrides(_p(best.value), _p(policy.value)):
            self.value_counters["kept"] += 1
            planner._action_for(decision, net, policy.steps)  # (what the spell asks as it resolves follows this line)
            self._keep(seat, choice, policy, origin, refused)
            self._explain(decision, base, was, choice, policy, f"{was}: Playbook v2's action stands, its best line "
                          f"({self._said(policy)}) is within the margin of the best one ({self._said(best)}).")
            return response
        passing = decision.first("passPriority")
        actions = planner._action_for(decision, net, best.steps) if self._acts(net, best) else \
            [passing] if passing is not None else None
        if not actions:
            self._plan = None
            self.value_counters["kept.unmapped"] += 1
            self._explain(decision, base, was, choice, policy, f"{was}: Playbook v2's action; the best line "
                          f"({self._said(best)}) starts with a move the Engine does not offer.")
            return response
        if self._remaining() <= 0:
            # no time to ask how to play it: the answer already in hand goes out
            self._plan = None
            self.value_counters["kept.late"] += 1
            self._explain(decision, base, was, choice, policy, f"{was}: Playbook v2's action, the time was up; the "
                          f"best line weighed is {self._said(best)}.")
            return response
        self.value_counters["override"] += 1
        self._keep(seat, choice, best, origin, refused | {was})
        override = await planner._ask_fallback(self._narrowed(decision, actions))
        label = next((a.label for a in actions if a.id == override.action_id), None) or str(override.action_id)
        self._explain(decision, getattr(self.fallback, "last_decision_explanation", None) or {}, label, choice,
                      policy, f"{label}: the best line is {self._said(best)}; Playbook v2's {was} " + (
                          f"leads to {self._said(policy)}" if policy is not None else
                          "is another way to cast it, which no line was read for" if instead else
                          f"pays a permanent worth {lost:.0%} for something no line of the net shows"
                      ) + f". {self._scenarios(best)}", override=True)
        return override

    def _paid_loss(self, decision: Decision, seat: _Seat, chosen: Action, marking: Mapping[str, float]) -> float:
        """What the permanents an action sacrifices as its cost are worth to my plan, their mana
        included (`Potential.pieces_value`); 0 when it pays none."""
        paid = [card.name for card in sacrificed_as_cost(decision, chosen)]
        potential = self._search(seat.net, seat.andor).e.potential
        if not paid or potential is None:
            return 0.0
        return potential.pieces_value(marking, marking, paid)

    async def _combat(self, decision: Decision) -> DecisionResponse:
        """The plan's declaration, or the best line's when there is no plan, settled at the combat's
        first decision and declared one creature at a time by the planner
        (`NetPlannerAgent._combat_step`)."""
        planner = self.planner
        key = f"{decision.kind}:{decision.game.turn}"
        combat = planner._combat
        if combat.get("key") != key or combat.get("model") != MODEL:
            seat = self._seat(decision)
            point, plan = self._found(decision, seat), self._plan
            choice: Choice | None = None
            if point is not None and plan is not None:
                steps = point.steps
                plan.played()
                self.value_counters["premoved"] += 1
                reason = f"the next move of the plan ({plan.label}, {plan.value:+.0%}); nothing unexpected."
                sure = plan.sure
            else:
                choice = self._weigh(decision, seat)
                if choice is None or choice.best is None:
                    self._plan = None
                    return await self._fall_back(decision, "noLine")
                best = choice.best
                steps = self._declaration(decision, seat.net, best)
                self._keep(seat, choice, best)
                reason = f"the best line is {self._said(best)}. {self._scenarios(best)}"
                sure = best.sure
            planner._combat = {**self._declarations(key, seat.net, steps, choice, reason), "sure": sure}
            self.value_counters["combat"] += 1
            combat = planner._combat
        response = await planner._combat_step(decision)
        base = planner.last_decision_explanation or {}
        label = str(base.get("choice") or response.action_id)
        self._choice = combat["choice"]
        if self._choice is not None:
            self._explain(decision, base, label, self._choice, None, f"{label}: {combat['reason']}")
        else:
            self._explanation = {**base, "kind": decision.kind, "choice": label, "reason": f"{label}: {combat['reason']}",
                                 "netPlan": {"model": MODEL, "premoved": True}}
        return response

    def _declarations(self, key: str, net: PetriNet, steps: Sequence[Step], choice: Choice | None,
                      reason: str) -> dict[str, Any]:
        """The combat the planner declares, from the net's attack or block steps."""
        planner = self.planner
        todo: list[tuple[str | None, str | None, int]] = []
        blocks: list[Step] = []
        for step in steps:
            t = net.transitions[step.transition]
            if t.kind == "attack":
                todo += [(planner._kind_card(net, "me", t.id.split(":", 2)[2]), None, 0)] * step.times
            elif t.kind == "block":
                blocks.append(step)
        todo += planner.block_declarations(net, blocks)
        listed = {face for info in net.kinds.values() if info.get("cardCopy") for face in _names(str(info["card"]))}
        return {"key": key, "model": MODEL, "net": net, "todo": todo, "listed": listed,
                "result": SearchResult("found", list(steps)), "choice": choice, "reason": reason}

    def _acts(self, net: PetriNet, line: Line) -> bool:
        """Whether the line has a step the Engine plays as an action (a pass is one); a line with
        none is the pass."""
        return self.planner._action_step(net, line.steps) is not None

    def _starts(self, net: PetriNet, line: Line, decision: Decision, chosen: Action) -> bool:
        """Does the line start with the Engine action Playbook v2 chose?"""
        if not self._acts(net, line):
            return chosen.kind == "passPriority"
        return self.planner._same(net, line.steps, decision, chosen)

    def _casts(self, net: PetriNet, line: Line, card: str | None) -> bool:
        """Does the line start by casting this card, one way or another?"""
        step = self.planner._action_step(net, line.steps)
        t = net.transitions[step.transition] if step is not None else None
        return t is not None and t.kind == "cast" and _same_card(_acting_card(net, t), card)

    @staticmethod
    def _declaration(decision: Decision, net: PetriNet, best: Line) -> tuple[Step, ...]:
        """The steps of the best line that this decision declares: my attacks before the pass, or
        my blocks in the line's reading with no intervention."""
        if decision.kind == "attackers":
            return tuple(s for s in best.steps if net.transitions[s.transition].kind == "attack")
        reading = best.base
        events = reading.events if reading is not None else []
        block = next((e for e in events if e.what == "block"), None)
        return block.steps if block is not None and block.side == "me" else ()  # ("me": the planner's net)

    # -- what a decision says

    @staticmethod
    def _said(line: Line) -> str:
        return f"{line.label} ({line.value:+.0%}{', sure' if line.sure else ''})"

    @staticmethod
    def _scenarios(line: Line) -> str:
        said = [f"{s.to_dict()['name']}{' (' + s.answer + ')' if s.answer else ''}: "
                f"{s.probability:.0%} x {s.value:+.0%}" for s in line.scenarios]
        return "Scenarios: " + "; ".join(said) + "."

    def _explain(self, decision: Decision, base: Mapping[str, object], label: str, choice: Choice,
                 policy: Line | None, reason: str, *, override: bool = False) -> None:
        plan: dict[str, Any] = {"model": MODEL, "winShare": choice.explain(), "override": override}
        if policy is not None:
            plan["policyValue"] = round(policy.value, 4)
        self._explanation = {**base, "kind": decision.kind, "choice": label, "reason": reason, "netPlan": plan}

    # -- report

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.planner.summary())
        out.update({"model": MODEL, "evaluator": self.evaluator, "margin": self.margin,
                    "premove": self.premove, "lineValues": self.line_values, "investment": self.investment,
                    "clock": self.clock, "development": self.development, "fast": self.fast,
                    "background": self.background, "stale": self.stale, "ponder": self.ponder,
                    "early": self.early, "aheadMs": _spread(self.ahead.job_ms),
                    "ponderMs": round(self.ahead.thought_ms, 1),
                    "kernel": bool(self._attached) and all(n.kernel is not None for n in self._attached.values()),
                    "deckLines": len(self._lines.lines) if self._lines is not None else 0,
                    "valueMs": {how: _spread(ms) for how, ms in self.decision_ms.items()},
                    "netValue": dict(self.value_counters), "netValueErrors": list(self.value_errors)})
        return out


def _faces(card: Mapping[str, Any] | None) -> set[str]:
    return {name.casefold() for name in str((card or {}).get("name") or "").split(" // ") if name}


class _NoNet(Exception):
    """The decision's net is still being made, and there is no other to read it on."""


def _strangers(net: PetriNet) -> dict[str, float]:
    """A marking with a permanent the net does not know on either side."""
    unknown = {f"{side}:{kind}" for side in net.players for kind in (UNKNOWN_KIND, UNKNOWN_TOKEN)}
    counts = {f"{what}:{side}" for side in net.players for what in COUNTED}
    return {place: 1.0 for place in net.places if place in counts or place.partition(":")[2] in unknown}


def _resolved(raw: Mapping[str, Any], player_id: str) -> Mapping[str, Any]:
    """The observation once the stack resolves, as far as the cards in play go: each card of the opponent's
    on it, last in its player's battlefield or graveyard (what it does as it resolves is not guessed)."""
    coming = [(str(o.get("controller")), card) for o in reversed(raw.get("stack") or [])
              if isinstance(o, Mapping) and str(o.get("controller")) != player_id
              and isinstance(card := o.get("card"), Mapping) and isinstance(card.get("definition"), Mapping)]
    if not coming:
        return raw
    players = []
    for player in raw.get("players") or []:
        if isinstance(player, Mapping):
            shown = {str(c.get("instanceId")) for zone in ("battlefield", "graveyard", "exile")
                     for c in player.get(zone) or [] if isinstance(c, Mapping)}
            for owner, card in coming:
                if owner == str(player.get("id")) and str(card.get("instanceId")) not in shown:
                    kinds = str(card["definition"].get("typeLine") or "")
                    zone = "battlefield" if any(kind in kinds for kind in PERMANENTS) else "graveyard"
                    player = {**player, zone: [*(player.get(zone) or []), card]}
        players.append(player)
    return {**raw, "players": players, "stack": []}


class FirstToWinAgent(NetValueAgent):
    """Playbook v4: Playbook v3.2 with its lines valued by the race, my chance to win first less the
    opponent's (`effect_graph/first_to_win.py`)."""

    evaluator = "first-to-win-v1"

    def _potential(self, net: PetriNet, lines: DeckLines | None) -> Potential:
        answers = _answers_of(self.planner._deck, lines) if lines is not None and self.planner._deck else None
        return FirstToWinPotential(net, lines, land_finders=self.investment, answers=answers)


def _option(name: str, given: bool | None) -> bool:
    """A switch as the caller set it, else as `DEEPDECK_NET_VALUE_<NAME>` says, else its default."""
    if given is not None:
        return given
    said = os.environ.get(f"DEEPDECK_NET_VALUE_{name.upper()}", "").strip().lower()
    return OPTIONS[name] if not said else said not in {"0", "false", "off", "no"}


def _turn_ms(given: float | None) -> float | None:
    """The time of a turn as the caller set it, else as `DEEPDECK_NET_VALUE_TURN_MS` says; none by default, and
    for 0 or what is not a number."""
    if given is None:
        try:
            given = float(os.environ.get("DEEPDECK_NET_VALUE_TURN_MS", "").strip() or 0)
        except ValueError:
            given = 0.0
    return given if math.isfinite(given) and given > 0 else None


def _p(value: float) -> float:
    """A signed win share in [-1, +1] as P(win) in [0, 1] (the arbiter's unit)."""
    return (1.0 + value) / 2.0


def _spread(ms: Sequence[float]) -> dict[str, float]:
    ordered = sorted(ms)
    if not ordered:
        return {"decisions": 0}
    return {"decisions": len(ordered), "mean": round(sum(ordered) / len(ordered), 2),
            "median": round(ordered[len(ordered) // 2], 2), "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 2),
            "max": round(ordered[-1], 2)}


def _lines_of(deck: Sequence[Mapping[str, Any]]) -> DeckLines:
    key = json.dumps(deck, sort_keys=True, default=str)
    if key not in _DECK_LINES:
        _DECK_LINES[key] = DeckLines.of_deck(deck)
    return _DECK_LINES[key]


def _answers_of(deck: Sequence[Mapping[str, Any]], lines: DeckLines) -> DeckAnswers:
    if id(lines) not in _DECK_ANSWERS:
        _DECK_ANSWERS[id(lines)] = (lines, DeckAnswers.of_deck(deck, lines))
    return _DECK_ANSWERS[id(lines)][1]
