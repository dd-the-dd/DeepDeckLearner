"""A static that prevents part of each damage to its controller, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import add_control_net, build_petri_net

SELF_BATTLEFIELD = {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}}
CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
JOLT: dict[str, Any] = {  # 3 damage to any target
    "name": "Jolt", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                            "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}],
}


def _life_arcs(t: Any) -> dict[str, float]:
    return {place: weight.value({}) for place, weight in t.outputs if place.startswith("lifeLost:")}


WARD: dict[str, Any] = {  # if a source an opponent controls would deal damage to you, prevent 1 of it
    "name": "Ward", "typeLine": "Enchantment", "manaCost": "{W}",
    "rules": [{"kind": "staticAbility", "activeWhile": SELF_BATTLEFIELD, "source": {"kind": "self"},
               "modifiers": [{"kind": "replaceDamage",
                              "replacement": {"kind": "prevent", "amount": {"kind": "integer", "value": 1}},
                              "event": {"damage": "any", "recipients": [{"kind": "player", "player": CONTROLLER}],
                                        "source": {"kind": "objects",
                                                   "controller": {"kind": "opponentsOf", "player": CONTROLLER}}}}]}],
}


def test_a_prevention_static_takes_its_amount_off_each_damage_from_opponents() -> None:
    net = build_petri_net([JOLT] * 5 + [BEAR] * 5, [WARD] * 5 + [BEAR] * 15)
    assert "modifier:replaceDamage" not in net.unclassified
    add_control_net(net)
    jolt = _life_arcs(net.transitions["cast:me:Jolt"])
    assert jolt == {"lifeLost:opponent": 3.0}  # no ward on the battlefield: all of it
    warded = {"prevent:opponent:me:Ward": 1}
    life = [w for p, w in net.transitions["cast:me:Jolt"].outputs if p == "lifeLost:opponent"][0]
    assert life.value(warded) == 2
    assert ("prevent:opponent:me:Ward", 1.0) in [(p, w.value({})) for p, w in net.transitions["cast:opponent:Ward"].outputs]
    hit = [w for p, w in net.transitions["hit:me:Bear:combatDamage"].outputs if p == "lifeLost:opponent"][0]
    assert hit.value({}) == 2 and hit.value(warded) == 1
    mine = [w for p, w in net.transitions["hit:opponent:Bear:combatDamage"].outputs if p == "lifeLost:me"][0]
    assert mine.value(warded) == 2  # it protects its controller only
