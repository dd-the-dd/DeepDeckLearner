"""A defender's undying blocker, against a search for lethal: an ability that deals X damage to each
creature and each player kills it, it returns with a +1/+1 counter and blocks; a second activation
kills it for good (CR 702.93a). The search proves the line that kills it twice, and no line that
kills it once."""

from __future__ import annotations

from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
X = {"kind": "decisionResult", "decisionId": "xValue"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
FURNACE: dict[str, Any] = {  # {X}: X damage to each creature and each player, as often as it is paid for
    "name": "Furnace", "typeLine": "Artifact", "manaCost": "{3}",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{X}"}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseNumber", "id": "xValue", "minimum": 0}]},
               "effects": [{"kind": "dealDamage", "amount": X, "source": SELF,
                            "recipient": {"kind": "eachPermanent", "where": CREATURE}},
                           {"kind": "dealDamage", "amount": X, "source": SELF,
                            "recipient": {"kind": "eachPlayer"}}]}],
}
GIANT: dict[str, Any] = {"name": "Giant", "typeLine": "Creature — Giant", "manaCost": "{4}", "power": "5",
                         "toughness": "6", "rules": []}
PUP: dict[str, Any] = {
    "name": "Pup", "typeLine": "Creature — Dog", "manaCost": "{1}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "undying"}, "source": SELF}],
}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}


def _position() -> tuple[Any, dict[str, float]]:
    """Giant (5/6) and Furnace with three lands against Pup (1/1 undying) at 8 life: the Giant's 5
    and 3 from the Furnace, once the Pup is gone for good."""
    net = build_petri_net([FURNACE, GIANT, MOUNTAIN], [PUP])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Giant": 1, "bf:me:Furnace": 1, "creatures:me": 1, "perms:me": 5,
                    "bf:me:Mountain": 3, "lands:me": 3, "bf:opponent:Pup": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 8})
    return net, marking


def test_the_proof_kills_the_undying_blocker_twice() -> None:
    net, marking = _position()
    result = AndOrSearch(net, "me").prove(marking, max_nodes=20000, max_seconds=30)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert [t for t in mine if t.startswith("act:me:Furnace")] == ["act:me:Furnace:0:n1", "act:me:Furnace:0:n2"]
    assert "attack:me:Giant" in mine


def test_one_activation_leaves_a_returned_blocker_and_proves_nothing() -> None:
    net, marking = _position()
    for x in (1, 2, 3):
        # all the mana goes into one activation: the Pup returns with its counter and blocks
        paid = {**marking, "bf:me:Mountain": 0, "tapped:me:Mountain": 3, "mana:me": x, "mana:me:R": x}
        once = net.settle(net.fire(paid, f"act:me:Furnace:0:n{x}"))
        assert once.get("gy:opponent:Pup", 0) == 0 and once["new:opponent:Pup [1]"] == 1
        result = AndOrSearch(net, "me").prove(once, max_nodes=20000, max_seconds=30)
        assert result.status == "unproven", x  # (no win this turn: a later one may)


SPARK: dict[str, Any] = {  # Furnace's ability on a 1/1 creature: its first activation kills it
    **FURNACE, "name": "Spark", "typeLine": "Creature — Elemental", "manaCost": "{2}", "power": "1",
    "toughness": "1",
}


def _creature_position() -> tuple[Any, dict[str, float]]:
    """As `_position`, the sweeping source a 1/1 creature: X = 1 kills it with the Pup, so the
    second activation must go on the stack before the first resolves (CR 117.3c, 113.7a)."""
    net = build_petri_net([SPARK, GIANT, MOUNTAIN], [PUP])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Giant": 1, "bf:me:Spark": 1, "creatures:me": 2, "perms:me": 5,
                    "bf:me:Mountain": 3, "lands:me": 3, "bf:opponent:Pup": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 8})
    return net, marking


def test_a_source_that_dies_to_its_own_sweep_holds_both_activations() -> None:
    net, marking = _creature_position()
    result = AndOrSearch(net, "me").prove(marking, max_nodes=20000, max_seconds=30)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    spark = [t for t in mine if t.startswith("act:me:Spark")]
    # the activation each hold is of, with neither its `~hold` nor its variant tags (`@kind`): a
    # variant built twice with the plain move's arcs is one move (`merge_duplicates`)
    holds = [t.removesuffix("~hold").split("@", 1)[0] for t in spark if t.endswith("~hold")]
    assert holds == ["act:me:Spark:0:n2", "act:me:Spark:0:n1"]
    first = next(i for i, t in enumerate(spark) if t.endswith("~resolve"))
    assert all(t.endswith("~hold") for t in spark[:first]) and len(spark[:first]) == 2
    assert "attack:me:Giant" in mine


def test_without_holding_the_dying_source_proves_nothing() -> None:
    net, marking = _creature_position()
    for tid in [tid for tid in net.transitions if tid.endswith(("~hold", "~resolve"))]:
        del net.transitions[tid]
    result = AndOrSearch(net, "me").prove(marking, max_nodes=20000, max_seconds=30)
    assert result.status == "unproven"  # (no win this turn: a later one may)


def test_the_follower_activates_to_hold_and_passes_priority_to_resolve() -> None:
    net, _ = _creature_position()
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    decision = Decision("d", "p1", {"id": "d", "kind": "priority", "options": options, "playerId": "p1"},
                        Game({"players": []}, "p1"))
    agent = AdversarialPlannerAgent(Agent())
    assert net.transitions["act:me:Spark:0:n2~hold"].kind == "activate"  # the Engine's activation
    resolve = [action.id for action in agent._action_for(decision, net, [Step("act:me:Spark:0:n2~resolve")]) or []]
    assert resolve == ["pass"]
