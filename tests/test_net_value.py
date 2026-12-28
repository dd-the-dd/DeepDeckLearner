"""Playbook v3.2 (`net_value.py`): the line with the best expected win share, mapped to the
Engine's decisions through the v3.1 planner."""

from __future__ import annotations

import asyncio
import gc
import json
import time
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_effect_graph_deck_lines import GROVE
from test_net_adversary import (
    BEAR,
    FINISH,
    ME,
    MOUNTAIN,
    OX,
    THEM,
    WURM,
    Stub,
    attack,
    card,
    creature,
    decision,
)

from deepdeck_examples import local_batch
from deepdeck_examples.effect_graph.scenarios import ScenarioSearch
from deepdeck_examples.effect_graph.win_share import LATER, OutOfTime
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_value import MODEL, OPTIONS, NetValueAgent
from deepdeck_examples.programmatic import enable_net_planner
from deepdeck_examples.run import LEAGUE_PLAYBOOK_VARIANTS
from deepdeck_learner.play_settings import playbook_variant, with_playbook_suffix

LAND = {"id": "land", "kind": "playLand", "cardInstanceId": "h1", "label": "Play Mountain"}
PASS = {"id": "pass", "kind": "passPriority", "label": "Pass priority"}
LOST_LATER = -1.0 + LATER
"""A loss on their next turn: a turn better than one now."""


def agent_with(*cards: dict[str, Any], stub: Stub | None = None, line_values: bool = False,
               **options: Any) -> NetValueAgent:
    """The agent with time to read everything, on the damage scale alone unless told otherwise."""
    agent = NetValueAgent(stub or Stub(), line_values=line_values, **{"max_ms": 60000, **options})
    agent.use_deck([{**c, "quantity": 1} for c in cards])
    return agent


def plan(agent: NetValueAgent) -> dict[str, Any]:
    found = (agent.last_decision_explanation or {})["netPlan"]
    assert isinstance(found, dict)
    return found


def test_it_declares_the_attack_that_wins_in_every_scenario_and_says_what_it_weighed() -> None:
    # two 5/5s into a 2/2 at 5 life: one of them gets through whatever is blocked
    agent = agent_with(WURM, OX)
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    first = asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert first.action_id in {"attack:w1", "attack:o1"}
    told = agent.explain()
    assert told is not None and told["sure"] is True and told["value"] == 1.0
    assert told["scenarios"][0]["name"] == "no intervention" and told["scenarios"][0]["probability"] == 1.0
    assert told["myLine"] and "theirLine" in told
    json.dumps(told)
    assert plan(agent)["model"] == MODEL and plan(agent)["winShare"]["move"] == told["move"]
    assert "the best line is" in str((agent.last_decision_explanation or {})["reason"])
    other = "attack:o1" if first.action_id == "attack:w1" else "attack:w1"
    second = asyncio.run(agent.make_decision(decision(
        "attackers", "declareAttackers", [attack(other[7:], "Ox" if other == "attack:o1" else "Wurm"), FINISH],
        mine, [first.action_id[7:]])))
    assert second.action_id == other
    last = asyncio.run(agent.make_decision(decision("attackers", "declareAttackers", [FINISH], mine, ["w1", "o1"])))
    assert last.action_id == "finish"
    assert agent.value_counters["combat"] == 1  # decided once, declared one creature at a time
    assert agent.planner.counters["pns.proven"] == 0  # the planner's own search did not run


def race(kind: str, options: list[dict[str, Any]], step: str = "declareAttackers") -> Decision:
    """Two 2/2s of mine at 4 life against an untapped 5/5, the opponent at 20."""
    mine = [card("b1", BEAR, ME), card("b2", BEAR, ME)]
    observation = {"turnNumber": 3, "step": step, "activePlayer": 0, "combat": {"attackers": []},
                   "players": [{"id": ME, "life": 4, "libraryCount": 40, "hand": [], "battlefield": mine,
                                "graveyard": [], "landPlaysRemaining": 0},
                               {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 0,
                                "battlefield": [card("x1", WURM, THEM)], "graveyard": []}]}
    raw = {"id": "d", "kind": kind, "options": options, "playerId": ME}
    return Decision("d", ME, raw, Game(observation, ME))


def test_it_holds_back_when_the_attack_leaves_it_dead_on_the_swing_back() -> None:
    agent = agent_with(BEAR)
    response = asyncio.run(agent.make_decision(
        race("attackers", [attack("b1", "Bear"), attack("b2", "Bear"), FINISH])))
    assert response.action_id == "finish"
    told = agent.explain()
    assert told is not None and told["move"] == "no attack" and told["value"] == 0.0
    worst = told["lines"][-1]
    assert worst["value"] == LOST_LATER and worst["line"].count("attacks with Bear") == 2


def test_it_declares_the_block_that_keeps_it_alive() -> None:
    # their 5/5 attacks my 4 life: a 2/2 in its way, read from the line's first combat
    agent = agent_with(BEAR)
    blocks = [{"id": f"block:{b}", "kind": "declareBlocker", "label": "Block Wurm with Bear", "cardInstanceId": b,
               "blockerId": b, "attackerId": "x1"} for b in ("b1", "b2")]
    finish = {"id": "finish", "kind": "finishBlockers", "label": "Finish declaring blockers"}
    asked = race("blockers", [*blocks, finish], "declareBlockers")
    asked.game.raw.update({"activePlayer": 1, "combat": {"attackers": [{"attackerId": "x1"}]}})
    asked.game.raw["players"][1]["battlefield"][0]["tapped"] = True
    response = asyncio.run(agent.make_decision(asked))
    assert response.action_id in {"block:b1", "block:b2"}
    told = agent.explain()
    assert told is not None and told["value"] > -1.0 and "blocks Wurm with Bear" in told["myLine"][1]


def test_at_priority_playbook_v2_stands_while_its_line_is_as_good() -> None:
    stub = Stub()
    agent = agent_with(BEAR, MOUNTAIN, stub=stub)
    asked = race("priority", [PASS, LAND], "precombatMain")
    asked.game.raw["players"][0].update({"landPlaysRemaining": 1, "hand": [
        {"instanceId": "h1", "definition": {**MOUNTAIN}}]})
    response = asyncio.run(agent.make_decision(asked))
    assert response.action_id == "pass" and stub.calls == 1
    assert agent.value_counters["kept"] == 1 and agent.value_counters["override"] == 0
    assert plan(agent)["override"] is False and plan(agent)["policyValue"] == 0.0
    assert "Playbook v2's action stands" in str((agent.last_decision_explanation or {})["reason"])
    assert agent.summary()["model"] == MODEL and agent.summary()["netValue"]["decisions"] == 1


def test_at_priority_a_better_line_replaces_playbook_v2s_action() -> None:
    # at 4 life with nothing in play against a 5/5: the pass is dead on the swing back, the 2/2
    # cast now blocks it. Playbook v2 (the stub: the first action) passes
    stub = Stub()
    agent = agent_with(BEAR, MOUNTAIN, stub=stub)
    asked = race("priority", [PASS, {"id": "cast", "kind": "castSpell", "cardInstanceId": "h1",
                                     "label": "Cast Bear from hand"}], "precombatMain")
    me = asked.game.raw["players"][0]
    me["battlefield"] = [{"instanceId": "m1", "controller": ME, "tapped": False, "definition": {**MOUNTAIN}}]
    me["hand"] = [{"instanceId": "h1", "definition": {**BEAR}}]
    response = asyncio.run(agent.make_decision(asked))
    assert response.action_id == "cast" and stub.calls == 2  # (asked again among the line's actions)
    assert agent.value_counters["override"] == 1
    assert plan(agent)["override"] is True and plan(agent)["policyValue"] == LOST_LATER
    told = agent.explain()
    assert told is not None and told["value"] == 0.0 and "casts Bear" in told["move"]
    assert told["theirLine"] and "Playbook v2's Pass priority leads to" in str(
        (agent.last_decision_explanation or {})["reason"])


# -- the plan


SPARE = {"id": "spare", "kind": "castSpell", "cardInstanceId": "h2", "label": "Cast Bear from hand"}
CAST = {"id": "cast", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Bear from hand"}


def facing_the_wurm(*, resolved: bool, step: str = "precombatMain", kind: str = "priority",
                    options: list[dict[str, Any]] | None = None, theirs: int = 1) -> Decision:
    """At 4 life against a 5/5, two 2/2s in hand and one Mountain; `resolved`: one of them was cast."""
    asked = race(kind, options or [PASS, SPARE if resolved else CAST], step)
    me, them = asked.game.raw["players"]
    me["battlefield"] = [{"instanceId": "m1", "controller": ME, "tapped": resolved, "definition": {**MOUNTAIN}}]
    if resolved:
        me["battlefield"].append({**card("h1", BEAR, ME), "summoningSick": True})
    me["hand"] = [{"instanceId": i, "definition": {**BEAR}} for i in (("h2",) if resolved else ("h1", "h2"))]
    them["battlefield"] = [card(f"x{i + 1}", WURM, THEM) for i in range(theirs)]
    return asked


def planned(stub: Stub, **options: Any) -> NetValueAgent:
    """The agent once it has cast the blocker it needs, the rest of the line its plan."""
    agent = agent_with(BEAR, MOUNTAIN, stub=stub, **options)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    assert agent.value_counters["planned"] == 1 and agent._plan is not None
    return agent


def swing_back() -> Decision:
    """Their turn: the 5/5 attacks, I declare blocks."""
    blocks = [{"id": "block", "kind": "declareBlocker", "label": "Block Wurm with Bear", "cardInstanceId": "h1",
               "blockerId": "h1", "attackerId": "x1"},
              {"id": "finish", "kind": "finishBlockers", "label": "Finish declaring blockers"}]
    asked = facing_the_wurm(resolved=True, step="declareBlockers", kind="blockers", options=blocks)
    asked.game.raw.update({"activePlayer": 1, "turnNumber": 4, "combat": {"attackers": [{"attackerId": "x1"}]}})
    them = asked.game.raw["players"][1]
    them["battlefield"][0]["tapped"] = True
    them.update({"libraryCount": 39, "handCount": 1})  # its draw
    return asked


def test_the_plans_next_moves_are_played_without_a_search(monkeypatch: Any) -> None:
    agent = planned(Stub(), line_values=True)  # (the attack costs me a creature: they make it)
    monkeypatch.setattr(ScenarioSearch, "choose", lambda *_, **__: pytest.fail("searched"))
    # my spell on the stack: it resolves
    waiting = facing_the_wurm(resolved=False)
    waiting.game.raw["stack"] = [{"id": "s1", "controller": ME, "sourceCardId": "h1"}]
    assert asyncio.run(agent.make_decision(waiting)).action_id == "pass"
    # it resolved as planned: the plan passes, though another card is castable
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=True))).action_id == "pass"
    assert plan(agent)["premoved"] is True and "nothing unexpected" in str(
        (agent.last_decision_explanation or {})["reason"])
    # their attack is the one the plan expected: so is my block
    assert asyncio.run(agent.make_decision(swing_back())).action_id == "block"
    assert agent.value_counters["planned"] == 1 and agent.value_counters["premoved"] == 2
    told = agent.summary()
    assert told["netValue"]["resolving"] == 1 and told["valueMs"]["premoved"]["decisions"] == 3
    json.dumps(told)


def test_new_information_has_the_position_weighed_again() -> None:
    agent = planned(Stub())
    # a second 5/5 the plan did not expect
    asyncio.run(agent.make_decision(facing_the_wurm(resolved=True, theirs=2)))
    assert agent.value_counters["replan.opponent"] == 1 and agent.value_counters["planned"] == 2
    # a card in my hand it did not expect
    agent = planned(Stub())
    drawn = facing_the_wurm(resolved=True)
    drawn.game.raw["players"][0]["hand"].append({"instanceId": "h3", "definition": {**MOUNTAIN}})
    asyncio.run(agent.make_decision(drawn))
    assert agent.value_counters["replan.cards"] == 1 and agent.value_counters["planned"] == 2
    # the spell did not do what the net said (no blocker came)
    agent = planned(Stub())
    failed = facing_the_wurm(resolved=True)
    failed.game.raw["players"][0]["battlefield"].pop()
    asyncio.run(agent.make_decision(failed))
    assert agent.value_counters["replan.result"] == 1 and agent.value_counters["planned"] == 2


def test_without_premove_every_decision_is_weighed() -> None:
    agent = agent_with(BEAR, MOUNTAIN, premove=False)
    for resolved in (False, True):
        asyncio.run(agent.make_decision(facing_the_wurm(resolved=resolved)))
    assert agent.value_counters["planned"] == 2 and agent.value_counters["premoved"] == 0


def test_a_move_of_playbook_v2_the_plan_did_not_weigh_has_it_weighed_once() -> None:
    class Eager(Stub):
        async def choose_priority(self, decision: Decision) -> Any:
            await super().choose_priority(decision)
            return decision.actions[-1]

    agent = agent_with(BEAR, MOUNTAIN, stub=Eager())
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    asked = facing_the_wurm(resolved=True, options=[PASS, {**LAND, "cardInstanceId": "h2"}])
    asked.game.raw["players"][0]["hand"] = [{"instanceId": "h2", "definition": {**BEAR}}]
    asyncio.run(agent.make_decision(asked))
    assert agent.value_counters["replan.policy"] == 1 and agent.value_counters["planned"] == 2


def test_a_land_put_off_for_a_creature_is_still_played(monkeypatch: Any) -> None:
    # at 4 life against a 5/5 the 2/2 comes first; the lines of two plays are not listed (as when the
    # clock cuts them), so the land alone looks worse than the creature alone
    listed = NetValueAgent._scenarios_on

    def short(self: NetValueAgent, *args: Any) -> ScenarioSearch:
        search = listed(self, *args)
        search.max_lines = 3
        return search

    monkeypatch.setattr(NetValueAgent, "_scenarios_on", short)
    land = {**LAND, "cardInstanceId": "l1"}
    held = {"instanceId": "l1", "definition": {**MOUNTAIN}}
    agent = agent_with(BEAR, MOUNTAIN, stub=Last())
    asked = facing_the_wurm(resolved=False, options=[PASS, CAST, land])
    asked.game.raw["players"][0].update({"landPlaysRemaining": 1, "hand": [
        {"instanceId": "h1", "definition": {**BEAR}}, held]})
    assert asyncio.run(agent.make_decision(asked)).action_id == "cast"
    assert agent.value_counters["override"] == 1
    # the creature is in play: the land takes nothing from it any more
    after = facing_the_wurm(resolved=True, options=[PASS, land])
    after.game.raw["players"][0].update({"landPlaysRemaining": 1, "hand": [held]})
    assert asyncio.run(agent.make_decision(after)).action_id == "land"
    assert agent.value_counters["override"] == 1 and agent.value_counters["kept"] == 1


def test_a_move_that_is_worse_stays_refused_and_is_not_weighed_for_ever() -> None:
    # Playbook v2 always wants the land that pays life, which counts against me here
    find = {"id": "find", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Activate Grove"}
    grove = {"instanceId": "g1", "controller": ME, "tapped": False, "definition": {**GROVE}}

    def asked(*, resolved: bool, step: str = "precombatMain") -> Decision:
        out = facing_the_wurm(resolved=resolved, step=step, options=[PASS, find] if resolved else [PASS, CAST, find])
        me = out.game.raw["players"][0]
        me["battlefield"].append(grove)
        me["hand"] = [] if resolved else me["hand"][:1]
        return out

    agent = agent_with(GROVE, BEAR, MOUNTAIN, stub=Last(), investment=False)
    agent.use_deck([{**GROVE, "quantity": 1}, {**BEAR, "quantity": 1}, {**MOUNTAIN, "quantity": 4}])
    assert asyncio.run(agent.make_decision(asked(resolved=False))).action_id == "cast"
    # the creature resolved: weighed once more, against the pass this time, and refused for good
    assert asyncio.run(agent.make_decision(asked(resolved=True))).action_id == "pass"
    assert agent.value_counters["planned"] == 2 and agent._plan is not None
    assert agent._plan.refused == {"Activate Grove"}
    assert asyncio.run(agent.make_decision(asked(resolved=True, step="postcombatMain"))).action_id == "pass"
    assert agent.value_counters["planned"] == 2


def test_with_only_a_pass_to_choose_it_passes_at_once() -> None:
    stub = Stub()
    agent = agent_with(BEAR, stub=stub)
    assert asyncio.run(agent.make_decision(race("priority", [PASS], "precombatMain"))).action_id == "pass"
    assert stub.calls == 0 and agent.value_counters["forced"] == 1 and agent.value_counters["planned"] == 0


def test_a_decision_out_of_time_is_playbook_v2s_and_is_counted() -> None:
    stub = Stub()
    agent = agent_with(BEAR, MOUNTAIN, stub=stub, max_ms=0.001, background=False, early=False, ponder=False)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "pass"
    assert stub.calls == 1 and plan(agent)["fallback"] == "noLine"
    assert agent.value_counters["noTime"] == 1 and agent.value_counters["overBudget"] == 1


def test_an_attack_the_clock_left_unread_is_playbook_v2s_to_declare(monkeypatch: Any) -> None:
    # only holding back was read: that is no reason to hold back
    read = ScenarioSearch._read_alone
    done: list[str] = []

    def once(self: ScenarioSearch, line: Any, *rest: Any) -> None:
        if done:
            raise OutOfTime
        done.append(line.label)
        read(self, line, *rest)

    class Attacker(Stub):
        async def choose_attackers(self, decision: Decision) -> Any:
            return decision.actions[0]

    monkeypatch.setattr(ScenarioSearch, "_read_alone", once)
    agent = agent_with(WURM, OX, stub=Attacker())
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    response = asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert done == ["no attack"] and response.action_id == "attack:w1"
    assert agent.value_counters["lone"] == 1 and agent.value_counters["fallback.noLine"] == 1


def test_a_wide_board_stops_at_its_budget_and_still_compares_attacks(request: pytest.FixtureRequest) -> None:
    # six kinds of creatures a side: far more declarations than the time allows
    bodies = [creature(f"Body{i}", 1 + i % 4, 1 + (i * 3) % 5) for i in range(6)]
    agent = agent_with(*bodies, premove=False, line_values=True, max_ms=300, background=False, ponder=False)
    options = [*(attack(f"m{i}", b["name"]) for i, b in enumerate(bodies)), FINISH]
    took = []
    # a full collection reads all that thousands of earlier tests left: its pause is the suite's, not the agent's
    gc.collect()
    gc.freeze()
    pauses: list[float] = []

    def paused(phase: str, info: dict[str, int]) -> None:
        pauses.append(-time.perf_counter() if phase == "start" else pauses.pop() + time.perf_counter())

    gc.callbacks.append(paused)
    request.addfinalizer(gc.unfreeze)
    request.addfinalizer(lambda: gc.callbacks.remove(paused))
    for turn in (3, 5, 7):  # the net, then the search's own tables, are built on the first ones' time
        asked = race("attackers", options)
        asked.game.raw["turnNumber"] = turn
        me, them = asked.game.raw["players"]
        me.update({"life": 20, "battlefield": [card(f"m{i}", b, ME) for i, b in enumerate(bodies)]})
        them["battlefield"] = [card(f"t{i}", b, THEM) for i, b in enumerate(bodies)]
        asyncio.run(agent.make_decision(asked))
        took.append(agent.decision_ms["planned"][-1])
    assert not agent.value_counters["fallback.error"]
    assert took[-1] < 1000, (took, f"longest pause {max(pauses, default=0):.3f} s")  # (300 asked for; the rest is a busy machine's slack)
    told = agent.explain()
    assert told is not None and told["truncated"] is True and told["width"] < 256
    assert {"no attack"} < {line["line"] for line in told["lines"]}, (took, told)


def test_what_is_still_coming_counts_beside_the_damage() -> None:
    # the same swing back, with the term on: the position before anything is done has a value too
    agent = agent_with(BEAR, line_values=True)
    asyncio.run(agent.make_decision(race("attackers", [attack("b1", "Bear"), attack("b2", "Bear"), FINISH])))
    told = agent.explain()
    assert told is not None and told["move"] == "no attack" and told["lines"][-1]["value"] == LOST_LATER
    assert told["value"] < 0 and agent.summary()["lineValues"] is True


def test_with_a_stack_or_no_deck_playbook_v2_decides() -> None:
    stub = Stub()
    agent = agent_with(BEAR, stub=stub)
    asked = race("priority", [PASS], "precombatMain")
    asked.game.raw["stack"] = [{"id": "s1", "kind": "ability", "controller": THEM, "sourceCardId": "x1"}]
    assert asyncio.run(agent.make_decision(asked)).action_id == "pass" and stub.calls == 1
    assert plan(agent) == {"model": MODEL, "fallback": "stack"} and agent.explain() is None
    bare = NetValueAgent(Stub())
    assert asyncio.run(bare.make_decision(race("priority", [PASS], "precombatMain"))).action_id == "pass"
    assert bare.value_counters["decisions"] == 0 and bare.planner.counters["fallback.noDeck"] == 1


def test_the_v32_seat_variant_is_named_and_no_default_changes() -> None:
    assert playbook_variant("v3.2") == "v3.2" and "v3.2" in LEAGUE_PLAYBOOK_VARIANTS
    assert with_playbook_suffix("Tempo", "v3.2") == "Tempo · Playbook v3.2"
    assert local_batch.seat_variant({"playbook": "v3.2"}) == "playbook-v3.2"
    assert local_batch.seat_variant({}) is None and playbook_variant(None) is None
    stub = Stub()
    agent = enable_net_planner(stub, "v3.2")
    assert isinstance(agent, NetValueAgent) and agent.fallback is stub
    assert isinstance(agent.planner, AdversarialPlannerAgent) and agent.planner.fallback is stub
    assert type(enable_net_planner(stub, "v3.1")) is AdversarialPlannerAgent
    assert enable_net_planner(stub, False) is stub


# -- the switches


def a_land_that_pays(life: int = 20, theirs: int = 0) -> Decision:
    """My main phase, a land in play that pays 1 life to find a Mountain, and `theirs` 5/5s against me."""
    options = [PASS, {"id": "find", "kind": "activateAbility", "cardInstanceId": "g1", "label": "Activate Grove"}]
    asked = race("priority", options, "precombatMain")
    me, them = asked.game.raw["players"]
    me.update({"life": life, "battlefield": [
        {"instanceId": "g1", "controller": ME, "tapped": False, "definition": {**GROVE}}]})
    them["battlefield"] = [card(f"x{i}", WURM, THEM) for i in range(theirs)]
    return asked


class Last(Stub):
    """Playbook v2's place: the last legal action."""

    async def choose_priority(self, decision: Decision) -> Any:
        await super().choose_priority(decision)
        return decision.actions[-1]


def test_a_life_i_pay_is_no_damage_of_theirs() -> None:
    # finding the land costs 1 of 20 life: five points of their share when it counts as their damage
    for investment, played in ((True, "find"), (False, "pass")):
        agent = agent_with(GROVE, MOUNTAIN, BEAR, stub=Last(), investment=investment)
        assert asyncio.run(agent.make_decision(a_land_that_pays())).action_id == played
        assert agent.value_counters["override"] == (0 if investment else 1)
    # it still has a price where they can use it: at 6 life against a 5/5, the last life is not paid
    agent = agent_with(GROVE, MOUNTAIN, BEAR, stub=Last(), investment=True)
    assert asyncio.run(agent.make_decision(a_land_that_pays(6, theirs=1))).action_id == "pass"


def test_a_card_i_draw_is_no_damage_of_theirs() -> None:
    glance = {"name": "Glance", "typeLine": "Instant", "manaCost": "{0}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1},
                     "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    for step in ("precombatMain", "postcombatMain"):
        agent = agent_with(glance, MOUNTAIN, BEAR, stub=Last())
        asked = race("priority", [PASS, {"id": "draw", "kind": "castSpell", "cardInstanceId": "h1",
                                         "label": "Cast Glance from hand"}], step)
        me, them = asked.game.raw["players"]
        me.update({"life": 20, "battlefield": [], "hand": [{"instanceId": "h1", "definition": glance}]})
        them["battlefield"] = []
        assert asyncio.run(agent.make_decision(asked)).action_id == "draw"
        assert agent.value_counters["kept"] == 1 and agent.value_counters["override"] == 0


def test_the_record_says_what_a_decision_did() -> None:
    agent = agent_with(GROVE, MOUNTAIN, BEAR, stub=Last(), investment=False)
    assert agent.decision_record() is None
    asyncio.run(agent.make_decision(a_land_that_pays()))
    told = agent.decision_record()
    assert told is not None and {"override", "planned", "replan.noPlan"} <= set(told["did"])
    assert told["kind"] == "priority" and told["ms"] > 0 and told["readings"] > 0
    assert told["policy"][1] == pytest.approx(-0.05) and told["best"][0][1] == 0.0
    json.dumps(told)
    asyncio.run(agent.make_decision(race("priority", [PASS], "precombatMain")))
    forced = agent.decision_record()
    assert forced is not None and forced["did"] == ["forced"] and "best" not in forced


def test_the_fast_tables_change_no_value() -> None:
    told = []
    for fast in (True, False):
        agent = agent_with(BEAR, MOUNTAIN, line_values=True, fast=fast, max_ms=600000)
        asyncio.run(agent.make_decision(facing_the_wurm(resolved=False)))
        found = agent.explain()
        assert found is not None and found["truncated"] is False
        told.append((found["move"], found["value"], found["lines"], found["scenarios"]))
        assert agent.planner.light is fast
    assert told[0] == told[1]


def test_a_switch_is_the_callers_else_the_environments_else_its_default(monkeypatch: Any) -> None:
    for name, default in OPTIONS.items():
        monkeypatch.delenv(f"DEEPDECK_NET_VALUE_{name.upper()}", raising=False)
        assert getattr(NetValueAgent(Stub()), name) is default
        monkeypatch.setenv(f"DEEPDECK_NET_VALUE_{name.upper()}", "0" if default else "1")
        assert getattr(NetValueAgent(Stub()), name) is not default
        assert getattr(NetValueAgent(Stub(), **{name: default}), name) is default


ALTAR: dict[str, Any] = {"name": "Altar", "typeLine": "Artifact", "types": ["Artifact"], "manaCost": "{1}", "rules": [{
    "kind": "activatedAbility", "source": {"kind": "self"},
    "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
    "declaration": {"decisions": [{"kind": "chooseObjects", "id": "cost0",
                                   "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
                                   "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains",
                                                                                  "value": "Creature"}}}]},
    "effects": []}]}


def test_an_action_no_line_starts_with_is_checked_by_what_it_sacrifices(monkeypatch: Any) -> None:
    monkeypatch.setattr(NetValueAgent, "_starts", lambda self, net, line, decision, chosen: False)
    paying = {"id": "pay", "kind": "activateAbility", "cardInstanceId": "a1", "label": "Activate Altar",
              "decisions": {"abilityRuleIndex": 0, "cost0": [{"permanent": {"instanceId": "w1"}}]}}

    def played(margin: float) -> tuple[str, NetValueAgent]:
        agent = agent_with(WURM, ALTAR, line_values=True, margin=margin)
        asked = race("priority", [paying, PASS], "precombatMain")
        asked.game.raw["players"][0]["battlefield"] = [
            {"instanceId": i, "controller": ME, "owner": ME, "tapped": False, "summoningSick": False,
             "definition": {**definition}} for i, definition in (("a1", ALTAR), ("w1", WURM))]
        return asyncio.run(agent.make_decision(asked)).action_id, agent

    action, agent = played(0.01)
    assert action == "pass" and agent.value_counters["unvalued.paid"] == 1
    action, agent = played(1.0)  # what it pays is within the margin: Playbook v2's action stands
    assert action == "pay" and agent.value_counters["kept.unvalued"] == 1
