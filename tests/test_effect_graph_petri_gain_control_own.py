"""A spell that gains control of a creature, untaps it, gives it haste and puts a +1/+1 counter on
it, on a creature its controller already has: control does not change, the rest is done, also by
each copy of the spell on each of the caster's creatures. Hand-built Engine IR; the counters sit in
another paragraph of the spell that names the same target decision ("up to two target creatures")."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
UNTIL_END = {"kind": "untilEndOfCurrentTurn"}


def _declares(least: int, most: int) -> dict[str, Any]:
    return {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPermanent", "minimum": least, "maximum": most,
         "candidates": {"kind": "permanents", "where": CREATURE}}]}


def _rule(least: int, most: int, *effects: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "spellAbility", "source": SELF, "declaration": _declares(least, most), "effects": list(effects)}


SUPPORT = _rule(0, 2, {"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1},
                       "permanent": {"kind": "chosenTargets", "id": "targetPermanent"}})
STEAL = {"kind": "gainControlPermanent", "permanent": TARGET, "controller": YOU, "duration": UNTIL_END}
UNTAP = {"kind": "untapPermanent", "permanent": TARGET}
HASTE = {"kind": "grantKeyword", "keyword": "haste", "object": TARGET, "duration": UNTIL_END}
ENLIST = {"name": "Enlist", "typeLine": "Sorcery", "manaCost": "{U}",
          "rules": [SUPPORT, _rule(1, 1, STEAL, UNTAP, HASTE)]}
SEIZE = {"name": "Seize", "typeLine": "Sorcery", "manaCost": "{U}", "rules": [
    _rule(1, 1, STEAL, UNTAP, HASTE, {"kind": "sacrificePermanent", "permanent": TARGET})]}
MIRROR: dict[str, Any] = {
    "name": "Mirror", "typeLine": "Creature — Beast", "manaCost": "{3}{U}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "spellCast", "anyPlayer": True, "where": {"kind": "cardTypeContains", "value": "Sorcery"},
                         "targets": {"only": True, "anyOf": [SELF]}},
               "effects": [{"kind": "copyStackItem", "object": {"kind": "triggeringStackObject"},
                            "performer": {"kind": "triggeringPlayer"}, "controller": YOU, "mayChooseNewTargets": False,
                            "forEachOtherTarget": {"anyOf": [
                                {"kind": "permanents", "controller": YOU, "where": CREATURE}]}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{3}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def _marking(net: PetriNet, card: str, **places: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({f"hand:me:{card}": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1})
    marking.update({place.replace("__", ":"): n for place, n in places.items()})
    return marking


def test_each_copy_untaps_and_strengthens_a_creature_of_the_caster() -> None:
    net = build_petri_net([ENLIST] * 10 + [ELK] * 5 + [BEAR] * 5, [MIRROR] * 10 + [BEAR] * 10)
    marking = _marking(net, "Enlist", tapped__me__Elk=2, new__me__Bear=1, creatures__me=3, perms__me=3,
                       bf__opponent__Mirror=1, bf__opponent__Bear=1, creatures__opponent=2, perms__opponent=2)
    move = next(t for t in net.transitions.values() if t.provenance.get("copiesForEach") and t.card == "Enlist"
                and net.enabled(marking, t) and any(p == "bf:opponent:Mirror" for p, _ in t.inputs))
    after = net.settle(net.fire(marking, move))
    assert after.get("bf:me:Elk") == 2 and not after.get("tapped:me:Elk")  # untapped
    assert after.get("bf:me:Bear") == 1 and not after.get("new:me:Bear")  # haste
    stolen = next(p.split(":", 2)[2] for p, n in after.items() if n and p.startswith("bf:me:stolen:"))
    for kind, creatures in (("Elk", 2), ("Bear", 1), (stolen, 1)):
        assert after.get(f"boost:me:{kind}") == 1 and after.get(f"tough:me:{kind}") == 1, kind
        assert after.get(f"ctr:me:{kind}") == creatures, kind
    assert after.get("creatures:me") == 4 and after.get("creatures:opponent") == 1
    assert after.get("bf:opponent:Bear") == 1 and not after.get("boost:opponent:Bear")
    assert not after.get("counters:me")  # the counters are the creatures', not the player's (energy)


def test_a_counter_on_the_target_is_never_a_counter_of_the_player_s() -> None:
    single = {"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1}, "permanent": TARGET}
    recruit = {"name": "Recruit", "typeLine": "Sorcery", "manaCost": "{U}",
               "rules": [_rule(1, 1, STEAL, UNTAP, HASTE, single)]}
    net = build_petri_net([recruit] * 10 + [ELK] * 10, [MIRROR] * 20)
    marking = _marking(net, "Recruit", tapped__me__Elk=2, creatures__me=2, perms__me=2,
                       bf__opponent__Mirror=1, creatures__opponent=1, perms__opponent=1)
    move = next(t for t in net.transitions.values() if t.provenance.get("copiesForEach") and net.enabled(marking, t))
    after = net.settle(net.fire(marking, move))
    assert after.get("bf:me:Elk") == 2 and after.get("ctr:me:Elk") == 2 and after.get("boost:me:Elk") == 1
    assert not after.get("counters:me")


def test_aimed_at_my_own_creature_it_untaps_it_and_control_stays() -> None:
    net = build_petri_net([ENLIST] * 10 + [ELK] * 10, [BEAR] * 20)
    marking = _marking(net, "Enlist", tapped__me__Elk=1, creatures__me=1, perms__me=1)
    move = net.transitions["cast:me:Enlist@Elk@tapped:mine"]
    after = net.fire(marking, move)
    assert after.get("bf:me:Elk") == 1 and not after.get("tapped:me:Elk")
    assert after.get("boost:me:Elk") == 1 and after.get("creatures:me") == 1 and not after.get("counters:me")
    # one creature gets the counter: with a second one of its kind, the kind's bonus would be wrong
    assert not net.enabled({**marking, "bf:me:Elk": 1, "creatures:me": 2, "perms:me": 2}, move)


def test_a_spell_that_does_something_else_to_its_target_is_left_out_on_mine() -> None:
    net = build_petri_net([SEIZE] * 10 + [ELK] * 10, [BEAR] * 20)
    assert not any(t.id.endswith(":mine") for t in net.transitions.values() if t.card == "Seize")
    assert net.unclassified.get("gainControl:otherEffects")
