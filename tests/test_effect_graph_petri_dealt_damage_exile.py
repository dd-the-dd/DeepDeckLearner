"""A creature whose trigger fires when it is dealt damage, and an exile that lasts until its source
leaves the battlefield, read from hand-built Engine IR: every move that deals the creature damage
fires the trigger; the exiled creature returns, its enter trigger firing, once the source is gone;
a trigger that resolves after its source left exiles nothing (CR 610.3c)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
KEEPER: dict[str, Any] = {  # whenever it is dealt damage, exile an opposing creature until it leaves
    "name": "Keeper", "typeLine": "Creature — Spirit", "manaCost": "{2}{W}", "power": "1", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentDealtDamage", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE,
                                   "controller": {"kind": "opponentsOf",
                                                  "player": {"kind": "controllerOf", "object": SELF}}}}]},
               "effects": [{"kind": "exilePermanent", "permanent": TARGET,
                            "until": {"kind": "sourceLeavesBattlefield"}}]}],
}
SPARK: dict[str, Any] = {  # 1 damage to any target
    "name": "Spark", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "chosenTarget", "id": "target"}}]}],
}
BLAST: dict[str, Any] = {**SPARK, "name": "Blast", "manaCost": "{2}{R}", "rules": [
    {**SPARK["rules"][0], "effects": [{**SPARK["rules"][0]["effects"][0], "amount": {"kind": "integer", "value": 5}}]}]}
HEALER: dict[str, Any] = {  # when it enters, its controller gains 2 life
    "name": "Healer", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 2},
                            "player": {"kind": "controllerOf", "object": SELF}}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "3", "toughness": "3", "rules": []}


def _net() -> Any:
    return build_petri_net([KEEPER] * 8 + [SPARK] * 4 + [BLAST] * 4 + [BEAR] * 4, [HEALER] * 10 + [BEAR] * 10)


def _board(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Keeper": 1, "creatures:me": 1, "perms:me": 1,
                    "bf:opponent:Healer": 1, "creatures:opponent": 1, "perms:opponent": 1})
    return marking


def test_damage_from_a_ping_fires_the_trigger_and_its_exile_waits_on_the_source() -> None:
    net = _net()
    marking = _board(net)
    marking.update({"hand:me": 1, "hand:me:Spark": 1, "mana:me": 1, "mana:me:R": 1})
    ping = next(t for t in net.transitions if t.startswith("cast:me:Spark@Keeper:marked:mine") and "~" not in t)
    marking = net.resolve_held(net.fire(marking, ping))
    assert marking["dmg:me:Keeper"] == 1 and marking["trig:me:Keeper:0"] == 1
    exile = next(t for t in net.transitions.values() if t.id.startswith("trigger:me:Keeper:0@Healer")
                 and not t.provenance.get("sourceGone") and net.enabled(marking, t))
    marking = net.resolve_held(net.fire(marking, exile))
    assert marking["held:me:Keeper:opponent:Healer"] == 1 and not marking.get("bf:opponent:Healer")
    assert not marking.get("creatures:opponent")
    # the source leaves (any way: here it is sacrificed): the creature comes back at once, as a new
    # object, and its enter trigger gives its controller 2 life
    marking.update({"bf:me:Keeper": 0, "creatures:me": 0, "perms:me": 0, "gy:me": 1, "gy:me:Keeper": 1})
    back = net.settle(marking)
    assert not back.get("held:me:Keeper:opponent:Healer")
    assert back["new:opponent:Healer"] == 1 and back["creatures:opponent"] == 1
    assert back.get("lifeGained:opponent", 0) == 2


def test_combat_damage_and_lethal_burn_fire_the_trigger() -> None:
    net = _net()
    strikes = [t for t in net.transitions.values() if t.kind == "strike"
               and any(p == "dmg:me:Keeper" for p, _ in t.outputs)]
    assert strikes and all(any(p == "trig:me:Keeper:0" for p, _ in t.outputs) for t in strikes)
    lethal = [t for t in net.transitions.values() if t.id.startswith("cast:me:Blast@Keeper")]
    assert lethal and all(any(p == "trig:me:Keeper:0" for p, _ in t.outputs) for t in lethal)
    untouched = [t for t in net.transitions.values() if t.id.startswith("cast:me:Blast@Bear")]
    assert untouched and not any(p == "trig:me:Keeper:0" for t in untouched for p, _ in t.outputs)


def test_a_trigger_resolving_once_its_source_is_gone_exiles_nothing() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Keeper:0": 1, "gy:me:Keeper": 1, "gy:me": 1,
                    "bf:opponent:Healer": 1, "creatures:opponent": 1, "perms:opponent": 1})
    ready = [t for t in net.enabled_transitions(marking) if t.id.startswith("trigger:me:Keeper:0")]
    assert ready and all(t.provenance.get("sourceGone") for t in ready)
    after = net.settle(net.fire(marking, ready[0]))
    assert after["bf:opponent:Healer"] == 1 and not any(p.startswith("held:") for p in after)
