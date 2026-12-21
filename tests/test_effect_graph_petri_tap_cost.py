"""A cost that taps permanents its controller chooses, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
TRINKET: dict[str, Any] = {"name": "Trinket", "typeLine": "Artifact", "manaCost": "{1}", "rules": []}
LATTICE: dict[str, Any] = {  # tap two untapped artifacts you control: 1 damage to any target
    "name": "Lattice", "typeLine": "Enchantment", "manaCost": "{2}{R}",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "tap", "object": {"kind": "chosenTarget", "id": "tapCost:0"}},
                         {"kind": "tap", "object": {"kind": "chosenTarget", "id": "tapCost:1"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseObjects", "id": "tapCost", "quantity": {"kind": "exactly", "value": {
                       "kind": "integer", "value": 2}},
                    "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                                   "where": {"kind": "cardTypeContains", "value": "Artifact"}}},
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "chosenTarget", "id": "target"}}]}]}


def test_tapping_two_chosen_artifacts_is_the_cost() -> None:
    net = build_petri_net([LATTICE] * 4 + [TRINKET] * 8 + [BEAR] * 8, [BEAR] * 20)
    pings = [t for t in net.transitions.values() if t.id.startswith("act:me:Lattice:0")]
    assert pings and all(("bf:me:Trinket", 2.0) in [(p, w.constant()) for p, w in t.inputs] for t in pings)
    assert not any("Bear" in str(t.provenance.get("tapped")) for t in pings)  # not an artifact
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Lattice": 1, "bf:me:Trinket": 2, "perms:me": 3, "artifacts:me": 2})
    face = next(t for t in pings if not t.provenance.get("target") and "source" not in t.provenance)
    assert net.enabled(marking, face)
    marking = net.settle(net.fire(marking, face.id))
    assert marking["tapped:me:Trinket"] == 2 and not marking.get("bf:me:Trinket")
    assert not net.enabled(marking, face)  # no free second ping
