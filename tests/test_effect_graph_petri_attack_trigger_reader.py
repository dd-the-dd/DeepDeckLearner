"""Attack triggers of a declaration read mid-way, from hand-built Engine observations."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


RAIDER: dict[str, Any] = {  # whenever it attacks, each opponent loses 1 life
    "name": "Raider", "typeLine": "Creature — Elf", "manaCost": "{B}", "power": "1", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "declaredAttacker", "object": {"kind": "self"}},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "opponentsOf", "player": CONTROLLER}}]}],
}


def test_attack_triggers_wait_until_the_declaration_is_finished() -> None:
    net = build_petri_net([RAIDER] * 20, [BEAR] * 20)
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": RAIDER, "instanceId": "r1", "tapped": True}]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "graveyard": [], "battlefield": []}
    observation = {"players": [me, them], "activePlayer": 0, "step": "declareAttackers", "turnNumber": 3,
                   "combat": {"attackers": [{"attackerId": "r1"}]}}
    pending = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert pending["trig:me:Raider:0"] == 1  # declared, the declaration still open
    done = marking_from_decision(net, {"playerId": "p1", "observation": {
        **observation, "events": [{"kind": "attackDeclared", "turnNumber": 3}]}})
    assert done.get("trig:me:Raider:0", 0) == 0  # finished: the Engine shows its trigger itself
