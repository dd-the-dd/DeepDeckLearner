"""Attackers are declared before anyone gets priority in the declare-attackers step (CR 508.1)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
MOUNTAIN: dict[str, Any] = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
HOUND: dict[str, Any] = {  # {1}: +1/+0 until end of turn
    "name": "Hound", "typeLine": "Creature — Dog", "manaCost": "{1}{R}", "power": "2", "toughness": "2",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{1}"}],
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "power": {"kind": "integer", "value": 1},
                            "toughness": {"kind": "integer", "value": 0},
                            "duration": {"kind": "untilEndOfCurrentTurn"}}]}],
}


def test_a_move_in_the_declare_attackers_step_comes_after_the_attacks() -> None:
    net = build_petri_net([HOUND, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="declareAttackers", life=20)
    marking.update({"bf:me:Hound": 1, "creatures:me": 1, "attacks:me": 1, "mana:me": 1, "mana:me:R": 1})
    assert net.enabled(marking, net.transitions["attack:me:Hound"])
    pumped = net.fire(marking, "act:me:Hound:0")
    assert pumped.get("attacks:me", 0) == 0 and not net.enabled(pumped, net.transitions["attack:me:Hound"])
    # attacking first, then pumping the attacker, is the order the Engine allows
    attacked = net.fire(marking, "attack:me:Hound")
    assert net.enabled(attacked, net.transitions["act:me:Hound:0@source:atk"])


def test_no_attack_is_left_once_the_engine_shows_the_declaration_done() -> None:
    net = build_petri_net([HOUND] * 20, [BEAR] * 20)
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": HOUND, "instanceId": f"h{i}", "tapped": i == 1} for i in (1, 2)]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "graveyard": [], "battlefield": []}
    observation = {"players": [me, them], "activePlayer": 0, "step": "declareAttackers", "turnNumber": 3,
                   "combat": {"attackers": [{"attackerId": "h1"}]}}
    open_ = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert open_["attacks:me"] == 1  # the second Hound may still be declared
    done = marking_from_decision(net, {"playerId": "p1", "observation": {
        **observation, "events": [{"kind": "attackDeclared", "turnNumber": 3}]}})
    assert done.get("attacks:me", 0) == 0


def test_the_engines_beginning_of_combat_is_read_as_that_step() -> None:
    net = build_petri_net([HOUND] * 20, [BEAR] * 20)
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": HOUND, "instanceId": "h1"}]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "graveyard": [], "battlefield": []}
    observation = {"players": [me, them], "activePlayer": 0, "step": "beginningOfCombat", "turnNumber": 3}
    read = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert read.get("phase:me:beginCombat") == 1 and not read.get("phase:me:main1")
