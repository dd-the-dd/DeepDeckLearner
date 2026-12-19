"""A cost that sacrifices an artifact of its controller's takes one: no artifact, no activation;
read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ROCK: dict[str, Any] = {"name": "Rock", "typeLine": "Artifact", "types": ["Artifact"], "manaCost": "{1}", "rules": []}
LAND: dict[str, Any] = {"name": "Field", "typeLine": "Land", "types": ["Land"], "manaCost": "", "rules": []}
EATER: dict[str, Any] = {  # sacrifice an artifact: this creature gets +2/+2 until end of turn
    "name": "Eater", "typeLine": "Creature — Gremlin", "types": ["Creature"], "manaCost": "{1}{R}",
    "power": "1", "toughness": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseObjects", "id": "cost0", "quantity": {"kind": "exactly",
                                                                        "value": {"kind": "integer", "value": 1}},
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                                   "controller": {"kind": "controllerOf", "object": SELF}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}],
}


def test_sacrificing_an_artifact_takes_one_and_stops_when_none_is_left() -> None:
    net = build_petri_net([EATER] * 8 + [ROCK] * 6 + [LAND] * 6, [LAND] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Eater": 1, "bf:me:Rock": 1, "bf:me:Field": 3, "creatures:me": 1, "artifacts:me": 1,
                    "lands:me": 3, "perms:me": 5})
    ready = [t for t in net.enabled_transitions(marking) if t.card == "Eater" and t.kind == "activate"]
    assert ready and all(t.provenance.get("sacrifices") == "Rock" for t in ready)
    after = net.fire(marking, ready[0])
    assert after.get("bf:me:Rock", 0) == 0 and after["gy:me:Rock"] == 1 and after["perms:me"] == 4
    assert after.get("artifacts:me", 0) == 0 and after["bf:me:Field"] == 3
    assert not [t for t in net.enabled_transitions(after) if t.card == "Eater" and t.kind == "activate"]
