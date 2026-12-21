"""The follower's loop cursor (`AdversarialPlannerAgent._follow_loop`): a proof's loop step is
played one body move per Engine decision, never past the proof's K, stopping early only where the
Engine already shows the position after the loop; an answer of the opponent inside the loop drops
the line. A proof whose loops the Engine cannot take is not played (`AndOrSearch.loops_fit`).
Hand-built nets: `crank` adds one to a counter and one mana, `finish` wins once the counter
reaches the goal. A fake Engine plays the follower's moves in the net."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import (
    LOOP,
    AndOrSearch,
    LoopBudget,
    Node,
    loop_id,
)
from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import (
    Guard,
    PetriNet,
    Transition,
    add_control_net,
    const,
    initial_marking,
    instant_window,
    rules_net,
)
from deepdeck_examples.effect_graph.search import SearchResult, Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_planner import NetPlannerAgent

ME, THEM = "seat-1", "seat-2"
BODY = ((Step("crank"),),)
PASS = {"id": "pass", "kind": "passPriority", "label": "Pass priority"}


class Stub(Agent):
    """Playbook v2's place: the first legal action."""

    def __init__(self) -> None:
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _net(goal: float) -> PetriNet:
    net = rules_net(("me", "you"))
    net.add(Transition("crank", "activate", "me", card="Crank", label="crank",
                       reads=[(instant_window("me"), const(1))],
                       outputs=[("count:me", const(1)), ("mana:me", const(1))]))
    net.add(Transition("finish", "activate", "me", card="Finish", label="finish",
                       guards=[Guard("count:me", ">=", const(goal))], outputs=[("lifeLost:you", const(20))]))
    add_control_net(net)
    return net


def _decision(stack: list[dict[str, Any]] | None = None, raw: dict[str, Any] | None = None) -> Decision:
    game = {"turnNumber": 3, "step": "precombatMain", "players": [], **({"stack": stack} if stack else {})}
    return Decision("d", ME, raw or {"id": "d", "kind": "priority", "options": [PASS], "playerId": ME},
                    Game(game, ME))


def _proof(k: int) -> tuple[PetriNet, AndOrSearch, Node, Node]:
    """A proven line: the loop step `crank` x K, then `finish` (the opponent passing)."""
    net = _net(goal=k)
    search = AndOrSearch(net, "me")
    root = Node(net.settle(initial_marking(net, active="me", step="main1")), mine=True, pn=0.0, evaluated=True)
    made = search._macro(root.marking, loop_id(BODY), BODY, True, k)
    assert made is not None and made[0][0].times == k
    steps, after = made
    after.pn, after.evaluated = 0.0, True
    won = net.settle(net.fire(after.marking, net.transitions["finish"]))
    end = Node(won, mine=True, pn=0.0, evaluated=True, terminal="win")
    answer = Node(dict(won), mine=False, pn=0.0, evaluated=True, children=[((), end)])
    after.children = [((Step("finish"),), answer)]
    root.children = [(steps, after)]
    return net, search, root, after


def _follower(net: PetriNet, search: AndOrSearch, root: Node, engine: dict[str, Any]) -> AdversarialPlannerAgent:
    """The agent following the line from `root`, the Engine's position being `engine["marking"]`;
    a search from the Engine's position is recorded in `engine["searched"]` (no proof)."""
    agent = AdversarialPlannerAgent(Stub())
    agent._line = {"net": net, "andor": search, "root": root, "node": root, "verified": True,
                   "baseline": (view(net, root.marking), view(net, root.marking))}
    agent._searcher = lambda decision_: (net, search)  # type: ignore[method-assign]
    agent._marking = lambda net_, decision_: dict(engine["marking"])  # type: ignore[method-assign]
    agent._prepare = lambda *args: None  # type: ignore[method-assign]
    agent._observed = lambda net_, decision_, marking_: view(net_, marking_)  # type: ignore[method-assign]

    def search_here(*args: Any) -> tuple[PetriNet, SearchResult]:
        engine.setdefault("searched", []).append(dict(engine["marking"]))
        return net, SearchResult("budget")

    agent._prove_here = search_here  # type: ignore[method-assign]
    engine["marking"] = dict(root.marking)
    return agent


def _play(agent: AdversarialPlannerAgent, net: PetriNet, search: AndOrSearch, engine: dict[str, Any],
          engine_move: Any = None, limit: int = 60) -> list[str]:
    """The moves the follower sends, one decision at a time, each played by the fake Engine (in
    the net, or by `engine_move(marking, move_count)`), until it plays `finish` or stops following."""
    played: list[str] = []
    for _ in range(limit):
        _, result = agent._search_plan(_decision())
        if result.status != "found":
            break
        assert not any(s.transition.startswith(LOOP) for s in result.plan)  # a plan never holds a loop step
        step = NetPlannerAgent._first_action(net, result.plan)
        assert step is not None
        played.append(step.transition)
        if step.transition == "finish":
            break
        replayed = search._replay(engine["marking"], (step,), True)
        assert replayed is not None
        engine["marking"] = replayed[0] if engine_move is None else engine_move(replayed[0], len(played))
    return played


def test_a_loop_step_is_played_exactly_k_times_then_the_rest_of_the_line() -> None:
    net, search, root, _ = _proof(20)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)
    played = _play(agent, net, search, engine)
    assert played == ["crank"] * 20 + ["finish"]
    assert agent.counters["loop.started"] == 1 and agent.counters["loop.played"] == 1
    assert agent.counters["loop.iterations"] == 20 and not agent.counters["loop.mismatch"]
    assert not engine.get("searched")  # no search inside the loop


def test_the_engines_repeat_count_is_the_moves_the_loop_has_left() -> None:
    net, search, root, _ = _proof(20)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)
    _play(agent, net, search, engine, limit=5)
    assert agent._line is not None and agent._line["loop"]["done"] == 4
    ask = {"id": "n", "kind": "resolutionChoice", "playerId": ME,
           "choice": {"kind": "numberSelection", "decisionId": "loopIterations", "minimum": 0, "maximum": 100},
           "options": [{"id": "choose-number:loopIterations", "kind": "chooseResolution"}]}
    response = asyncio.run(agent.make_decision(_decision(raw=ask)))
    assert response.number_value == 16  # moves left: the fifth one sent, not yet seen


def test_an_answer_of_the_opponent_inside_the_loop_drops_the_line_and_searches_again() -> None:
    net, search, root, _ = _proof(20)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)

    def answered(marking: dict[str, float], moves: int) -> dict[str, float]:
        # in the third iteration the opponent gains life: a reply the proof had them not make
        return {**marking, "lifeGained:you": 3.0} if moves == 3 else marking

    played = _play(agent, net, search, engine, answered)
    assert played == ["crank"] * 3
    assert agent._line is None and agent.counters["loop.mismatch"] == 1
    assert len(engine["searched"]) == 1 and engine["searched"][0]["lifeGained:you"] == 3

    # an answer they put on the stack: the line is dropped at once, the search runs once it resolves
    net, search, root, _ = _proof(20)
    engine = {}
    agent = _follower(net, search, root, engine)
    _play(agent, net, search, engine, limit=2)
    asyncio.run(agent._priority(_decision(stack=[{"controller": THEM, "abilityKind": "activatedAbility"}])))
    assert agent._line is None and agent.counters["loop.answered"] == 1
    agent._search_plan(_decision())
    assert len(engine["searched"]) == 1


def test_the_follower_stops_early_where_the_engine_already_shows_the_end_of_the_loop() -> None:
    net, search, root, after = _proof(20)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)

    def doubled(marking: dict[str, float], moves: int) -> dict[str, float]:
        # the Engine's crank makes twice what the net reads
        return {**marking, "count:me": 2.0 * moves, "mana:me": 2.0 * moves}

    played = _play(agent, net, search, engine, doubled)
    assert played == ["crank"] * 10 + ["finish"]  # at 10 iterations the Engine shows the loop's end
    assert agent.counters["loop.earlyStop"] == 1 and agent.counters["loop.iterations"] == 10
    assert engine["marking"]["mana:me"] == after.marking["mana:me"]


def test_a_proof_whose_loops_the_engine_cannot_take_is_not_played() -> None:
    assert LoopBudget().cap(3) == 101  # the Engine's repeat allowance: one play, then 100 more
    assert LoopBudget().cap(10) == 48  # its 512 priority actions a window, less a reserve of 32
    assert LoopBudget(decisions=100).cap(3) == 33  # the time left

    net = _net(goal=50)
    marking = net.settle(initial_marking(net, active="me", step="main1"))

    def agent(seconds: float) -> tuple[AdversarialPlannerAgent, AndOrSearch]:
        search = AndOrSearch(net, "me")
        # by hand only: the Engine's loop shortcut (on by default) would replay the loop past these caps
        follower = AdversarialPlannerAgent(Stub(), loop_seconds=seconds, loop_shortcut=False)
        assert follower.loop_acceleration  # on by default
        follower._ban_refused = lambda *args: None  # type: ignore[method-assign]
        follower._observed = lambda net_, decision_, marking_: view(net_, marking_)  # type: ignore[method-assign]
        return follower, search

    # 10 s of game time: 100 Engine decisions, 33 iterations of 3 priority actions each
    short, search = agent(10.0)
    _, result = short._prove_here(_decision(), net, search, marking, 0.0)
    assert short.counters["pns.proven"] == 1  # the search proves it through loop steps of 33 at most ...
    assert all(child.marking.get("count:me", 0) - node.marking.get("count:me", 0) <= 33
               for node in search._table.values() for steps, child in node.children or []
               if steps and steps[0].transition.startswith(LOOP))
    assert result.status == "budget" and short.counters["loop.overCap"] == 1  # ... which do not fit

    enough, search = agent(600.0)
    _, result = enough._prove_here(_decision(), net, search, marking, 0.0)
    assert result.status == "found" and not enough.counters["loop.overCap"]
    assert not any(s.transition.startswith(LOOP) for s in result.plan)

    off = AdversarialPlannerAgent(Stub(), loop_acceleration=False)
    assert not off.loop_acceleration
