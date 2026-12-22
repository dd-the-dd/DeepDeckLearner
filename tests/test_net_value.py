"""Playbook v3.2 (`net_value.py`): the line with the best expected win share, mapped to the
Engine's decisions through the v3.1 planner."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from deepdeck_agent import Decision, Game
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
    decision,
)

from deepdeck_examples import local_batch
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_value import MODEL, NetValueAgent
from deepdeck_examples.programmatic import enable_net_planner
from deepdeck_examples.run import LEAGUE_PLAYBOOK_VARIANTS
from deepdeck_learner.play_settings import playbook_variant, with_playbook_suffix

PASS = {"id": "pass", "kind": "passPriority", "label": "Pass priority"}


def agent_with(*cards: dict[str, Any], stub: Stub | None = None) -> NetValueAgent:
    agent = NetValueAgent(stub or Stub(), max_ms=60000)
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
    assert worst["value"] == -1.0 and worst["line"].count("attacks with Bear") == 2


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
    agent = agent_with(BEAR, stub=stub)
    response = asyncio.run(agent.make_decision(race("priority", [PASS], "precombatMain")))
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
    assert plan(agent)["override"] is True and plan(agent)["policyValue"] == -1.0
    told = agent.explain()
    assert told is not None and told["value"] == 0.0 and "casts Bear" in told["move"]
    assert told["theirLine"] and "Playbook v2's Pass priority leads to" in str(
        (agent.last_decision_explanation or {})["reason"])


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
