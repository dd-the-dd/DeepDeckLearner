"""The follower plays a move only on what the plan aims at: an Aura whose enchanted creature no
option offers is not cast elsewhere (the move is unmapped), and a token the Engine names
`X Token` is the net's `X` when the plan sacrifices it."""

from __future__ import annotations

from typing import Any

from test_net_adversary import (
    BEAR,
    ME,
    THEM,
    WURM,
    Stub,
    _priority,
    _with,
    card,
    creature,
    position,
)

from deepdeck_examples.effect_graph.petri import Transition, const
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_planner import _names

AURA = {**creature("Hex", 0, 0), "typeLine": "Enchantment - Aura"}


def _aura_net() -> Any:
    net, _ = position(["Wurm"])
    return _with(net, Transition("cast:me:Hex@Bear", "cast", "me", "Hex", "Hex on their Bear",
                                 inputs=[("hand:me:Hex", const(1))], reads=[("bf:opponent:Bear", const(1))],
                                 outputs=[("enchants:me:Hex:opponent:Bear", const(1))],
                                 provenance={"card": "Hex", "enchants": "Bear"}))


def _aura_decision(options: list[dict[str, Any]]) -> Any:
    decision = _priority([{"instanceId": "h1", "controller": ME, "owner": ME, "definition": AURA}],
                         [card("w1", WURM, ME)], [], options)
    decision.game.raw["players"][1]["battlefield"] = [card("b2", BEAR, THEM)]
    return decision


def test_an_aura_whose_planned_creature_is_not_offered_is_not_cast() -> None:
    # their Bear cannot be enchanted (the Engine offers only my Wurm): no option is the plan's move
    offered = [{"id": "cast-w1", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Hex",
                "decisions": {"castSourceZone": "hand", "enchantTarget": {"instanceId": "w1"}}}]
    agent = AdversarialPlannerAgent(Stub())
    assert agent._matching(_aura_decision(offered), _aura_net(), Step("cast:me:Hex@Bear")) == []
    assert agent.counters["follower.enchantMismatch"] == 1
    # offered, it is the one cast
    both = [*offered, {"id": "cast-b2", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Hex",
                       "decisions": {"castSourceZone": "hand", "enchantTarget": {"instanceId": "b2"}}}]
    assert [a.id for a in agent._matching(_aura_decision(both), _aura_net(), Step("cast:me:Hex@Bear"))] == ["cast-b2"]


def test_an_aura_whose_options_name_no_aim_is_still_cast() -> None:
    # the Engine asks for the enchanted creature once the cast is chosen: nothing to tell apart yet
    later = [{"id": "cast", "kind": "castSpell", "cardInstanceId": "h1", "label": "Cast Hex",
              "decisions": {"castSourceZone": "hand"}}]
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(_aura_decision(later), _aura_net(), Step("cast:me:Hex@Bear"))] == ["cast"]


def test_a_token_named_with_its_suffix_is_the_nets_kind() -> None:
    assert "mite" in _names("Mite Token") and "mite token" in _names("Mite Token")
    assert _names("Mite") == {"mite"} and _names("Token") == {"token"}


def test_a_sacrifice_cost_pays_with_the_token_kind_the_plan_names() -> None:
    feast = {"name": "Feast", "typeLine": "Instant", "manaCost": "{B}", "power": "", "toughness": "", "rules": [
        {"kind": "spellAbility", "source": {"kind": "self"},
         "declaration": {"kind": "castingDeclaration", "additionalCosts": [
             {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder"}}]},
         "effects": []}]}
    mite, spark = creature("Mite Token", 1, 1), creature("Spark Token", 1, 1)
    net, _ = position(["Wurm"])
    _with(net, Transition("cast:me:Feast#sac:Mite", "cast", "me", "Feast", "Feast, sacrificing a Mite",
                          inputs=[("hand:me:Feast", const(1)), ("bf:me:Mite", const(1))],
                          outputs=[("feasted", const(1))], provenance={"card": "Feast", "sacrifices": "Mite"}))
    options = [{"id": f"cast-{i}", "kind": "castSpell", "cardInstanceId": "f1", "label": "Cast Feast",
                "decisions": {"castSourceZone": "hand", "fodder": {"instanceId": i}}} for i in ("s1", "m1")]
    decision = _priority([{"instanceId": "f1", "controller": ME, "owner": ME, "definition": feast}],
                         [card("w1", WURM, ME), card("s1", spark, ME), card("m1", mite, ME)], [], options)
    agent = AdversarialPlannerAgent(Stub())
    assert [a.id for a in agent._matching(decision, net, Step("cast:me:Feast#sac:Mite"))] == ["cast-m1"]
    assert agent.counters["line.sacrificeMismatch"] == 0
