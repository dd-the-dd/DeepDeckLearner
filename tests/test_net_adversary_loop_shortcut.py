"""The follower plays a long loop through the Engine's loop shortcut (CR 732.2a,
`AdversarialPlannerAgent._loop_shortcut`): once the Engine offers it, the cursor proposes the
loop's remaining cycles in one go; an opponent who shortens the count leaves the rest to the
cursor (which proposes again), one who refuses it sends the line back to the search; with no
offer the cursor plays every iteration it can, and a loop the hand cannot finish goes back to
the search. The cap on a loop step is the shortcut's from the first search
(`LoopBudget.shortcut`), unless the shortcut is turned off.

The fake Engine follows the protocol's decision shapes: it offers the shortcut once the last
cycle repeated the one before (two body moves by hand), asks the count, lets the opponent accept
`accepts[i]` cycles of it, replays them in the net and records `loopShortcutCompleted`."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Decision, Game
from test_net_adversary_loop_cursor import BODY, ME, PASS, Stub, _follower, _net, _proof

from deepdeck_examples.effect_graph.adversarial import (
    ENGINE_SHORTCUT_CYCLES,
    LOOP,
    AndOrSearch,
    LoopBudget,
    loop_id,
)
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_planner import NetPlannerAgent

PROPOSAL = {"id": "loop-shortcut:propose:3:seat-1:7", "kind": "proposeLoopShortcut", "playerId": ME,
            "label": "Shortcut the loop: crank",
            "decisions": {"loopBody": ["crank"], "loopBodyDecisionCount": 3, "loopPeriod": 1,
                          "maximumIterations": ENGINE_SHORTCUT_CYCLES}}


def _priority(options: list[dict[str, Any]], events: list[dict[str, Any]], player: str = ME) -> Decision:
    game = {"turnNumber": 3, "step": "precombatMain", "players": [], "events": list(events)}
    return Decision("d", player, {"id": "d", "kind": "priority", "playerId": player, "options": options},
                    Game(game, player))


def _number(decision_id: str, minimum: int, maximum: int, player: str = ME) -> Decision:
    return Decision(f"{decision_id}-1", player, {
        "id": f"{decision_id}-1", "kind": "resolutionChoice", "playerId": player,
        "choice": {"kind": "numberSelection", "decisionId": decision_id, "minimum": minimum, "maximum": maximum},
        "options": [{"id": f"choose-number:{decision_id}", "kind": "chooseResolution", "playerId": player}]},
        Game({"turnNumber": 3, "players": [], "events": []}, player))


def _run(agent: AdversarialPlannerAgent, search: AndOrSearch, engine: dict[str, Any], *, offers: bool = True,
         accepts: list[int | None] | None = None, limit: int = 40) -> tuple[list[str], list[tuple[int, int]]]:
    """The follower against the fake Engine: the moves it plays by hand and the shortcuts it
    proposes (count proposed, count accepted), until it plays `finish` or stops following."""
    net = search.net
    accepts = list(accepts or [])
    events: list[dict[str, Any]] = []
    recorded = 0  # body moves recorded since the Engine (re)started its loop recording
    played: list[str] = []
    proposals: list[tuple[int, int]] = []
    for _ in range(limit):
        options = [PASS, PROPOSAL] if offers and recorded >= 2 else [PASS]
        decision = _priority(options, events)
        agent._note_shortcut(decision)
        _, result = agent._search_plan(decision)
        response = agent._loop_shortcut(decision)
        if response is not None:
            assert response.action_id == PROPOSAL["id"]
            count = asyncio.run(agent.make_decision(_number("loopShortcutIterations", 1, ENGINE_SHORTCUT_CYCLES)))
            assert count.number_value is not None
            accepted = accepts.pop(0) if accepts else None
            accepted = count.number_value if accepted is None else min(accepted, count.number_value)
            for _ in range(accepted):
                replayed = search._replay(engine["marking"], (BODY[0][0],), True)
                assert replayed is not None
                engine["marking"] = replayed[0]
            events.append({"sequence": len(events) + 1, "kind": "loopShortcutCompleted", "playerId": ME,
                           "detail": {"loopingPlayerId": ME, "requestedIterations": accepted,
                                      "performedIterations": accepted, "loopPeriod": 1,
                                      "stopReason": "completed" if accepted else "shortened"}})
            proposals.append((count.number_value, accepted))
            recorded = 0
            continue
        if agent._line is None or result.status != "found":
            break
        assert not any(s.transition.startswith(LOOP) for s in result.plan)
        step = NetPlannerAgent._first_action(net, result.plan)
        assert step is not None
        played.append(step.transition)
        if step.transition == "finish":
            break
        replayed = search._replay(engine["marking"], (step,), True)
        assert replayed is not None
        engine["marking"] = replayed[0]
        recorded += 1
    return played, proposals


def test_a_300_iteration_loop_is_two_moves_by_hand_and_one_shortcut() -> None:
    net, search, root, after = _proof(300)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)
    played, proposals = _run(agent, search, engine)
    # the Engine offers once the second iteration repeated the first: the 298 left in one go
    assert played == ["crank", "crank", "finish"]
    assert proposals == [(298, 298)]
    assert engine["marking"]["count:me"] == after.marking["count:me"] == 300
    assert agent.counters["loop.shortcutProposed"] == 1 and agent.counters["loop.shortcutCycles"] == 298
    assert agent.counters["loop.played"] == 1 and agent.counters["loop.iterations"] == 300
    assert not engine.get("searched")


def test_an_opponent_who_shortens_the_count_leaves_the_rest_to_the_cursor() -> None:
    net, search, root, _ = _proof(300)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)
    played, proposals = _run(agent, search, engine, accepts=[100])
    # 100 replayed, two more by hand until the Engine offers again, then the 196 left
    assert proposals == [(298, 100), (196, 196)]
    assert played == ["crank"] * 4 + ["finish"]
    assert engine["marking"]["count:me"] == 300
    assert agent.counters["loop.shortcutShortened"] == 1 and not engine.get("searched")

    # refused (0): the hand cannot play the 298 left, so the line goes back to the search,
    # which no longer counts on the shortcut for this loop
    net, search, root, _ = _proof(300)
    engine = {}
    agent = _follower(net, search, root, engine)
    played, proposals = _run(agent, search, engine, accepts=[0])
    assert proposals == [(298, 0)] and played == ["crank", "crank"]
    assert agent.counters["loop.shortcutRefused"] == 1 and agent._unoffered == {loop_id(BODY)}
    assert agent._line is None and len(engine["searched"]) == 1
    assert loop_id(BODY) in agent._loop_budget(_priority([PASS], [])).unoffered


def test_with_no_shortcut_offered_the_cursor_plays_every_iteration() -> None:
    net, search, root, _ = _proof(20)
    engine: dict[str, Any] = {}
    agent = _follower(net, search, root, engine)
    played, proposals = _run(agent, search, engine, offers=False)
    assert played == ["crank"] * 20 + ["finish"] and proposals == []
    assert agent.counters["loop.played"] == 1 and not agent.counters["loop.shortcutProposed"]

    # a loop the cap gave the shortcut from the first search, which the Engine never offers: once
    # it had the cycles to offer it, the hand cannot finish it, so the line is dropped and searched
    # again without its shortcut
    net, search, root, _ = _proof(300)
    engine = {}
    agent = _follower(net, search, root, engine)
    assert not agent._shortcut_offered
    played, proposals = _run(agent, search, engine, offers=False)
    assert played == ["crank"] * 8 and proposals == []
    assert agent.counters["loop.unoffered"] == 1 and agent._unoffered == {loop_id(BODY)}
    assert agent._line is None
    # the next search keeps the shortcut's cap, but plays this loop by hand
    budget = agent._loop_budget(_priority([PASS], []))
    assert budget.shortcut == ENGINE_SHORTCUT_CYCLES and loop_id(BODY) in budget.unoffered


def test_the_cap_is_the_shortcuts_from_the_first_search_unless_it_is_off() -> None:
    assert LoopBudget().cap(10) == 48  # by hand: the window's 512 priority actions
    assert LoopBudget(shortcut=ENGINE_SHORTCUT_CYCLES).cap(10, period=1) == 2 + ENGINE_SHORTCUT_CYCLES
    assert LoopBudget(shortcut=ENGINE_SHORTCUT_CYCLES).cap(10, period=5) == 48  # a cycle it does not detect
    # the time left: the two iterations by hand, then replayed actions at a twentieth of a decision
    assert LoopBudget(decisions=100, shortcut=ENGINE_SHORTCUT_CYCLES).cap(3, period=1) == 2 + 626
    # what the proof's line may take: two iterations by hand in the window, the rest replayed
    assert LoopBudget(shortcut=ENGINE_SHORTCUT_CYCLES).charge(3, 1, 300, period=1) == (6, 2, 6 + 3 * 298 * 0.05)
    assert LoopBudget().charge(3, 1, 30, period=1) == (90, 30, 90)

    agent = AdversarialPlannerAgent(Stub())
    search = AndOrSearch(_net(goal=300), "me")
    plain = _priority([PASS], [])
    # before any offer: the bench Engine ships the protocol, so a long loop is provable at once
    budget = search.loop_budget = agent._loop_budget(plain)
    assert not agent._shortcut_offered
    assert budget.shortcut == ENGINE_SHORTCUT_CYCLES and search.loop_limit(BODY) == 2 + ENGINE_SHORTCUT_CYCLES
    offered = _priority([PASS, PROPOSAL], [])
    assert agent._loop_budget(offered).shortcut == ENGINE_SHORTCUT_CYCLES and agent._shortcut_offered
    assert agent._loop_budget(plain).shortcut == ENGINE_SHORTCUT_CYCLES
    # turned off: by hand only, offered or not
    off = AdversarialPlannerAgent(Stub(), loop_shortcut=False)
    budget = search.loop_budget = off._loop_budget(plain)
    assert budget.shortcut == 0 and search.loop_limit(BODY) == 101  # the repeat allowance
    assert off._loop_budget(offered).shortcut == 0


def test_the_opponents_shortcut_is_accepted_with_every_breakpoint() -> None:
    agent = AdversarialPlannerAgent(Stub())
    them = "seat-2"
    accepted = asyncio.run(agent.make_decision(_number("loopShortcutAcceptedIterations", 0, 6, them)))
    assert accepted.number_value == 6 and accepted.action_id == "choose-number:loopShortcutAcceptedIterations"
    subsets = [["newLegalAction", "cardToGraveyard", "draw", "lifeChange"], ["draw"], []]
    breakpoints = Decision("b", them, {
        "id": "b", "kind": "resolutionChoice", "playerId": them,
        "choice": {"kind": "optionSelection", "decisionId": "loopShortcutBreakpoints",
                   "options": subsets[0]},
        "options": [{"id": f"loop-shortcut:breakpoints:{them}:{i}", "kind": "chooseResolution",
                     "decisions": {"loopShortcutBreakpoints": subset}} for i, subset in enumerate(subsets)]},
        Game({"turnNumber": 3, "players": [], "events": []}, them))
    kept = asyncio.run(agent.make_decision(breakpoints))
    assert kept.action_id == f"loop-shortcut:breakpoints:{them}:0"
    assert agent.counters["loop.shortcutAnswered"] == 2 and agent._shortcut_offered
