"""Playbook v3.1: AND-OR search (proof numbers, minimax), landmarks, targeted removal in the net."""

from __future__ import annotations

import asyncio
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, plan_landmarks, verified_landmarks
from deepdeck_examples.effect_graph.petri import Transition, build_petri_net, const, initial_marking
from deepdeck_examples.effect_graph.search import NetSearch
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_learner.play_settings import playbook_variant, with_playbook_suffix

ME, THEM = "seat-1", "seat-2"


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


def damage_spell(name: str, amount: int, candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": candidates, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2)
ZAP = damage_spell("Zap", 2, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})
BOLT = damage_spell("Bolt", 3, {"kind": "anyTarget"})


def position(mine: list[str], *, their_life: int = 5, hand: tuple[str, ...] = (), lands: int = 0,
             deck: tuple[dict[str, Any], ...] = (WURM, OX)) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([*deck, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": their_life})
    for name in hand:
        marking[f"hand:me:{name}"] = marking.get(f"hand:me:{name}", 0) + 1
        marking["hand:me"] = marking.get("hand:me", 0) + 1
    if lands:
        marking.update({"bf:me:Mountain": lands, "lands:me": lands})
    return net, marking


# -- the search -------------------------------------------------------------------------------------


def test_proof_numbers_prove_a_win_through_every_block() -> None:
    net, marking = position(["Wurm", "Ox"])
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert {"attack:me:Wurm", "attack:me:Ox"} <= set(mine) and mine[-1] == "claim:me"
    answered = {r["response"] for r in result.responses}
    assert {"opponent blocks Wurm with Bear", "opponent blocks Ox with Bear"} <= answered


def test_proof_numbers_disprove_the_attack_a_block_stops_that_a_star_calls_lethal() -> None:
    net, marking = position(["Wurm"])
    assert NetSearch(net, "me").search(marking, max_nodes=500, max_seconds=10).status == "found"  # passive opponent
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "disproven"


def test_a_removal_spell_read_from_the_ir_clears_the_blocker() -> None:
    net, marking = position(["Wurm"], hand=("Zap",), lands=1, deck=(WURM, ZAP))
    assert "cast:me:Zap@Bear" in net.transitions
    result = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    assert any(s.transition == "cast:me:Zap@Bear" for steps, side in result.line for s in steps)


def test_damage_to_any_target_hits_the_player_or_a_creature_not_both() -> None:
    net, marking = position([], their_life=3, hand=("Bolt",), lands=1, deck=(BOLT,))
    face, kill = net.transitions["cast:me:Bolt"], net.transitions["cast:me:Bolt@Bear"]
    assert any(p == "lifeLost:opponent" for p, _ in face.outputs)
    assert not any(p == "lifeLost:opponent" for p, _ in kill.outputs)
    assert any(p == "bf:opponent:Bear" for p, _ in kill.inputs)
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"


def test_minimax_values_each_move_after_the_best_reply() -> None:
    net, marking = position(["Wurm"], their_life=20)
    result = AndOrSearch(net, "me").minimax(marking, depth=2, max_seconds=10)
    assert result.moves and result.value is not None
    assert all(isinstance(m["value"], float) for m in result.moves)
    assert result.h_opp_ms  # the opponent's distance was read


# -- landmarks ------------------------------------------------------------------------------------


def test_plan_landmarks_hold_what_the_relaxed_plan_uses() -> None:
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    landmarks = plan_landmarks(search.me, search.h(marking))
    assert {"bf:me:Wurm", "atk:me:Wurm"} <= landmarks.places
    block = net.transitions["block:me:Wurm:opponent:Bear"]
    assert landmarks.touched_by(block)  # a block takes the attacker my plan uses
    idle = Transition("idle", "activate", "opponent", outputs=[("gy:opponent", const(1))])
    assert not landmarks.touched_by(idle)
    gain = Transition("gain", "activate", "opponent", outputs=[("lifeGained:opponent", const(3))])
    assert landmarks.touched_by(gain)  # it raises the threshold of my plan's loss


def test_a_verified_landmark_is_a_token_no_other_route_replaces() -> None:
    net, marking = position(["Wurm"])
    search = AndOrSearch(net, "me")
    assert "bf:me:Wurm" in verified_landmarks(search.me, marking, plan_landmarks(search.me, search.h(marking)).places)
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    strict = verified_landmarks(search.me, marking, plan_landmarks(search.me, search.h(marking)).places)
    assert "bf:me:Wurm" not in strict and "bf:me:Ox" not in strict  # either one wins alone
    assert not Landmarks().touched_by(net.transitions["block:me:Wurm:opponent:Bear"])


# -- the agent ------------------------------------------------------------------------------------


class Stub(Agent):
    """Playbook v2's place: the first legal action."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        self.calls += 1
        self.last_decision_explanation = {"kind": "priority", "reason": "stub"}
        return decision.actions[0]


def card(instance: str, definition: dict[str, Any], controller: str, tapped: bool = False) -> dict[str, Any]:
    return {"instanceId": instance, "controller": controller, "tapped": tapped, "summoningSick": False,
            "definition": {k: definition[k] for k in ("name", "typeLine", "power", "toughness", "rules")}}


def observation(step: str, mine: list[dict[str, Any]], attackers: list[str] = ()) -> dict[str, Any]:
    return {"turnNumber": 3, "step": step, "activePlayer": 0,
            "combat": {"attackers": [{"attackerId": a} for a in attackers]},
            "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": mine,
                         "graveyard": [], "landPlaysRemaining": 0},
                        {"id": THEM, "life": 5, "libraryCount": 40, "handCount": 0,
                         "battlefield": [card("b1", BEAR, THEM)], "graveyard": []}]}


def decision(kind: str, step: str, options: list[dict[str, Any]], mine: list[dict[str, Any]],
             attackers: list[str] = ()) -> Decision:
    raw = {"id": "d", "kind": kind, "options": options, "playerId": ME}
    return Decision("d", ME, raw, Game(observation(step, mine, attackers), ME))


def attack(instance: str, name: str) -> dict[str, Any]:
    return {"id": f"attack:{instance}", "kind": "declareAttacker", "label": f"Attack with {name}",
            "cardInstanceId": instance, "attackerId": instance, "targets": {"defender": {"player": {"playerId": THEM}}}}


FINISH = {"id": "finish", "kind": "finishAttackers", "label": "Finish declaring attackers"}


def test_v31_declares_a_proven_attack_and_says_which_responses_it_survives() -> None:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000)
    agent.use_deck([{**WURM, "quantity": 1}, {**OX, "quantity": 1}])
    mine = [card("w1", WURM, ME), card("o1", OX, ME)]
    first = asyncio.run(agent.make_decision(
        decision("attackers", "declareAttackers", [attack("w1", "Wurm"), attack("o1", "Ox"), FINISH], mine)))
    assert first.action_id in {"attack:w1", "attack:o1"}
    explanation = agent.last_decision_explanation or {}
    assert "against every response considered" in str(explanation["reason"])
    assert "if they blocks" in str(explanation["reason"]) or "Bear" in str(explanation["reason"])
    assert explanation["netPlan"]["proof"] == "proven"  # type: ignore[index]
    other = "attack:o1" if first.action_id == "attack:w1" else "attack:w1"
    second = asyncio.run(agent.make_decision(decision(
        "attackers", "declareAttackers", [attack(other[7:], "Ox" if other == "attack:o1" else "Wurm"), FINISH],
        mine, [first.action_id[7:]])))
    assert second.action_id == other
    assert agent.counters["pns.proven"] == 1 and agent.counters["fallback"] == 0


def test_v31_keeps_playbook_v2_when_nothing_is_proven_and_values_its_move() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=2000, pns_ms=2000, minimax_ms=2000)
    agent.use_deck([{**WURM, "quantity": 1}])
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    response = asyncio.run(agent.make_decision(decision("priority", "precombatMain", options, [card("w1", WURM, ME)])))
    assert response.action_id == "pass" and stub.calls == 1
    assert agent.counters["pns.disproven"] == 1 and agent.counters["veto.kept"] == 1
    plan = (agent.last_decision_explanation or {})["netPlan"]
    assert plan["fallback"] == "dead" and plan["minimax"]["mode"] == "minimax"  # type: ignore[index]
    assert "Playbook v2's choice stands" in plan["reason"]  # type: ignore[index]
    summary = agent.summary()
    assert summary["hOppMs"]["n"] > 0 and summary["model"] == "net-andor/v1"


def test_the_v31_seat_variant_is_named() -> None:
    assert playbook_variant("v3.1") == "v3.1"
    assert with_playbook_suffix("Tempo", "v3.1") == "Tempo · Playbook v3.1"
    assert with_playbook_suffix("Tempo · Playbook v3.1", "v3.1") == "Tempo · Playbook v3.1"
    assert with_playbook_suffix("Tempo · Playbook v3.1", "v3") == "Tempo · Playbook v3.1 · Playbook v3"
