"""Playbook v3.2: play the line with the best expected win share (probability x value).

At each priority, attack or block decision the agent reads the marking of the decision in the
Petri net, lists its lines to a small horizon (the rest of its turn, then the opponent's next
combat), and weighs each over the opponent's scenarios (`effect_graph/scenarios.py`): no
intervention, an instant-speed answer, an answer on the opponent's turn, each with the
probability that the opponent can make it. A line's value is the sum of probability x value on
one signed scale (`effect_graph/win_share.py`): my share of the win, positive, less the
opponent's, negative. The line with the best value is played; one worth +1 in every scenario
wins whatever they do.

- **Attackers, blockers:** the declaration of the best line, decided once per combat and
  declared one creature at a time.
- **Priority:** Playbook v2 names its action first. It stands while the best line that starts
  with it is within `margin` (in P(win), `components.VetoMarginArbiter`) of the best line of
  all: the horizon is short, so a land or a creature that changes neither combat is worth the
  same as a pass here, and Playbook v2 knows better. Otherwise the best line's first move is
  played. An action of Playbook v2 the net cannot map stands too.
- **A stack that is not empty, no deck, an error:** Playbook v2 decides.

The agent holds a `net_adversary.AdversarialPlannerAgent` and uses it as its bridge to the
Engine (composition): the net of the decision, its marking, the opponent's holdings, the
Engine action of a net step, the declarations of a combat, and the choices a played step asks
as it resolves. The planner's own proof search never runs for a decision this agent plans.

Every decision says what it weighed: `explain()` (a plain dict), also under
`netPlan["winShare"]` of the decision's explanation.
"""

from __future__ import annotations

import traceback
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from deepdeck_agent import Agent, Decision, DecisionResponse, Game
from deepdeck_agent.decisions import Action
from deepdeck_agent.protocol import DecisionResolvedRequest

from .effect_graph.adversarial import AndOrSearch, block_parts
from .effect_graph.components import ARBITERS, EVALUATORS
from .effect_graph.petri import PetriNet
from .effect_graph.scenarios import Choice, Line, ScenarioSearch
from .effect_graph.search import SearchResult, Step
from .effect_graph.win_share import WinShare
from .net_adversary import AdversarialPlannerAgent
from .net_planner import PLANNED, _names

MODEL = "net-value/v1"
EVALUATOR = "win-share-v1"
DEFAULT_MARGIN = 0.01
"""In P(win): one point, two points of win share (less than one damage on twenty life)."""


class NetValueAgent(Agent):
    """Playbook v3.2 around a fallback agent (Playbook v2)."""

    def __init__(self, fallback: Agent, *, max_ms: float = 400.0, moves: int = 2,
                 margin: float = DEFAULT_MARGIN, planner: AdversarialPlannerAgent | None = None) -> None:
        self.planner = planner or AdversarialPlannerAgent(fallback)
        """The bridge to the Engine (the module's docstring)."""
        self.fallback = fallback
        self.max_ms = max_ms
        """The time one decision may spend weighing lines; past it the lines not yet weighed are
        left out (`truncated`)."""
        self.moves = moves
        """Plays of mine a line may make before its attack (`ScenarioSearch.moves`)."""
        self.margin = margin
        self.arbiter = ARBITERS["veto-margin"](margin)
        self._searches: dict[int, tuple[PetriNet, ScenarioSearch]] = {}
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
        self.planner.use_deck(cards)

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        await self.planner.analyze_starting_situation(observation, known_deck)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await self.planner.on_game_start(game, known_deck)

    async def on_observation(self, game: Game) -> None:
        await self.planner.on_observation(game)

    async def on_event(self, event: Any, game: Game) -> None:
        await self.planner.on_event(event, game)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        await self.planner.on_decision_resolved(result)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        await self.planner.on_game_end(outcome)

    @property
    def last_decision_explanation(self) -> dict[str, object] | None:
        return self._explanation if self._explanation is not None else self.planner.last_decision_explanation

    def explain(self) -> dict[str, Any] | None:
        """What the last planned decision weighed (`Choice.explain`): the move, its expected
        value, each scenario with its probability, value and line, my best line and the
        opponent's. None when Playbook v2 decided alone."""
        return self._choice.explain() if self._choice is not None else None

    # -- decisions -----------------------------------------------------------------------------

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self._explanation = None
        self._choice = None
        planner = self.planner
        if decision.kind not in PLANNED or not planner._deck:
            # a choice a played step asks as it resolves, or anything Playbook v2 owns
            return await planner.make_decision(decision)
        planner.clock.start()
        self.value_counters["decisions"] += 1
        try:
            if decision.kind == "priority":
                return await self._priority(decision)
            return await self._combat(decision)
        except Exception as error:  # noqa: BLE001 - the agent never stops the game
            if len(self.value_errors) < 5:
                self.value_errors.append("".join(traceback.format_exception_only(type(error), error)).strip()
                                         + " @ " + traceback.extract_tb(error.__traceback__)[-1].name)
            planner._combat = {}
            return await self._fall_back(decision, "error")

    async def _fall_back(self, decision: Decision, reason: str) -> DecisionResponse:
        """Playbook v2 decides alone (the planner's plain fallback: no search, no veto)."""
        self.value_counters[f"fallback.{reason}"] += 1
        response = await self.planner._plain_fallback(decision, reason, None)
        base = self.planner.last_decision_explanation or {}
        self._explanation = {**base, "netPlan": {"model": MODEL, "fallback": reason}}
        return response

    def _weigh(self, decision: Decision) -> tuple[PetriNet, Choice]:
        """The lines of the decision's position, weighed."""
        planner = self.planner
        net, andor = planner._searcher(decision)
        marking = planner._marking(net, decision)
        search = self._search(net, andor)
        with planner.clock.phase("winShare"):
            choice = search.choose(
                marking, planner._holdings(decision, net, marking),
                declare=decision.kind == "attackers", moves=self.moves if decision.kind == "priority" else 0,
                replies=decision.kind == "priority", max_seconds=self.max_ms / 1000)
        self._choice = choice
        if choice.truncated:
            self.value_counters["truncated"] += 1
        return net, choice

    def _search(self, net: PetriNet, andor: AndOrSearch) -> ScenarioSearch:
        cached = self._searches.get(id(net))
        if cached is None or cached[0] is not net:
            if len(self._searches) > 16:
                self._searches.clear()
            evaluator = EVALUATORS[EVALUATOR](andor)
            assert isinstance(evaluator, WinShare)
            cached = self._searches[id(net)] = (net, ScenarioSearch(evaluator, moves=self.moves))
        return cached[1]

    async def _priority(self, decision: Decision) -> DecisionResponse:
        planner = self.planner
        if decision.game.raw.get("stack"):
            return await self._fall_back(decision, "stack")  # the net has no stack
        net, choice = self._weigh(decision)
        best = choice.best
        if best is None:
            return await self._fall_back(decision, "noLine")
        response = await planner._ask_fallback(decision)
        base = getattr(self.fallback, "last_decision_explanation", None) or {}
        chosen = next((a for a in decision.actions if a.id == response.action_id), None)
        same = [line for line in choice.lines if chosen is not None and self._starts(net, line, decision, chosen)]
        policy = max(same, key=lambda line: line.value) if same else None
        was = (chosen.label or chosen.id) if chosen is not None else str(response.action_id)
        if policy is None:
            self.value_counters["kept.unvalued"] += 1
            self._explain(decision, base, was, choice, None, f"{was}: Playbook v2's action, which no line of the "
                          f"net starts with; the best line weighed is {self._said(best)}.")
            return response
        if not self.arbiter.overrides(_p(best.value), _p(policy.value)):
            self.value_counters["kept"] += 1
            self._explain(decision, base, was, choice, policy, f"{was}: Playbook v2's action stands, its best line "
                          f"({self._said(policy)}) is within the margin of the best one ({self._said(best)}).")
            return response
        passing = decision.first("passPriority")
        actions = planner._action_for(decision, net, best.steps) if self._acts(net, best) else \
            [passing] if passing is not None else None
        if not actions:
            self.value_counters["kept.unmapped"] += 1
            self._explain(decision, base, was, choice, policy, f"{was}: Playbook v2's action; the best line "
                          f"({self._said(best)}) starts with a move the Engine does not offer.")
            return response
        self.value_counters["override"] += 1
        # the line picks the card; Playbook v2 picks how (payment, targets) among its actions
        narrowed = Decision(decision.request_id, decision.player_id,
                            {**decision.raw, "options": [a.raw for a in actions]}, decision.game)
        override = await planner._ask_fallback(narrowed)
        label = next((a.label for a in actions if a.id == override.action_id), None) or str(override.action_id)
        self._explain(decision, getattr(self.fallback, "last_decision_explanation", None) or {}, label, choice,
                      policy, f"{label}: the best line is {self._said(best)}; Playbook v2's {was} leads to "
                      f"{self._said(policy)}. {self._scenarios(best)}", override=True)
        return override

    async def _combat(self, decision: Decision) -> DecisionResponse:
        """The best line's declaration, decided at the combat's first decision and declared one
        creature at a time by the planner (`NetPlannerAgent._combat_step`)."""
        planner = self.planner
        key = f"{decision.kind}:{decision.game.turn}"
        plan = planner._combat
        if plan.get("key") != key or plan.get("model") != MODEL:
            net, choice = self._weigh(decision)
            best = choice.best
            if best is None:
                return await self._fall_back(decision, "noLine")
            steps = self._declaration(decision, net, best)
            todo: list[tuple[str | None, str | None]] = []
            for step in steps:
                t = net.transitions[step.transition]
                if t.kind == "attack":
                    todo += [(planner._kind_card(net, "me", t.id.split(":", 2)[2]), None)] * step.times
                elif t.kind == "block":
                    p, a, _, names = block_parts(t)
                    todo += [(planner._kind_card(net, p, a), planner._kind_card(net, "me", b))
                             for b in names] * step.times
            listed = {face for info in net.kinds.values() if info.get("cardCopy")
                      for face in _names(str(info["card"]))}
            plan = planner._combat = {
                "key": key, "model": MODEL, "net": net, "todo": todo, "listed": listed,
                "result": SearchResult("found", list(steps)), "choice": choice,
                "reason": f"the best line is {self._said(best)}. {self._scenarios(best)}"}
            self.value_counters["combat"] += 1
        response = await planner._combat_step(decision)
        choice = plan["choice"]
        self._choice = choice
        base = planner.last_decision_explanation or {}
        label = str(base.get("choice") or response.action_id)
        self._explain(decision, base, label, choice, None, f"{label}: {plan['reason']}")
        return response

    def _acts(self, net: PetriNet, line: Line) -> bool:
        """Whether the line has a step the Engine plays as an action (a pass is one); a line with
        none is the pass."""
        return self.planner._action_step(net, line.steps) is not None

    def _starts(self, net: PetriNet, line: Line, decision: Decision, chosen: Action) -> bool:
        """Does the line start with the Engine action Playbook v2 chose?"""
        if not self._acts(net, line):
            return chosen.kind == "passPriority"
        return self.planner._same(net, line.steps, decision, chosen)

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
        out.update({"model": MODEL, "evaluator": EVALUATOR, "margin": self.margin,
                    "netValue": dict(self.value_counters), "netValueErrors": list(self.value_errors)})
        return out


def _p(value: float) -> float:
    """A signed win share in [-1, +1] as P(win) in [0, 1] (the arbiter's unit)."""
    return (1.0 + value) / 2.0
