"""An Aura that enchants a land and grants it a mana ability, read from hand-built Engine IR: it is cast
on a land of its controller's, by name, and that land then taps for a mana of any colour."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
BLOOM: dict[str, Any] = {"name": "Bloom", "typeLine": "Enchantment — Aura", "manaCost": "{G}", "rules": [
    {"kind": "keywordAbility", "source": SELF,
     "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Land"}}},
    {"kind": "staticAbility", "source": SELF,
     "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
     "modifiers": [{"kind": "grantActivatedAbility", "objects": {"kind": "attachedPermanent", "attachment": SELF},
                    "ability": {"kind": "manaAbility", "source": SELF,
                                "costs": [{"kind": "tap", "object": SELF}],
                                "effects": [{"kind": "addMana", "mana": {"kind": "chooseColor", "amount": 1},
                                             "player": {"kind": "controllerOf", "object": SELF}}]}}]}]}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def _net() -> Any:
    return build_petri_net([BLOOM] * 10 + [FOREST] * 10, [FOREST] * 20)


def _black_from(net: Any, land: str) -> Any:
    return next(t for t in net.transitions.values() if t.side == "me" and t.kind == "mana"
                and t.provenance.get("grantedBy") == "Bloom" and t.provenance.get("grantedTo") == land
                and any(p == "mana:me:B" for p, _ in t.outputs))


def test_the_aura_is_cast_on_a_land_and_links_to_it() -> None:
    net = _net()
    cast = net.transitions["cast:me:Bloom@Forest"]
    outputs = [(p, w.constant()) for p, w in cast.outputs]
    assert ("enchants:me:Bloom:me:Forest+Bloom", 1.0) in outputs and ("bf:me:Forest+Bloom", 1.0) in outputs
    assert ("bf:me:Forest", 1.0) in [(p, w.constant()) for p, w in cast.inputs]
    tapped = net.transitions["cast:me:Bloom@Forest:tapped"]  # on a Forest already tapped: it stays so
    assert ("tapped:me:Forest", 1.0) in [(p, w.constant()) for p, w in tapped.inputs]
    assert ("tapped:me:Forest+Bloom", 1.0) in [(p, w.constant()) for p, w in tapped.outputs]
    assert "cast:me:Bloom" not in net.transitions  # an Aura is cast on something


def _enchanted(**extra: float) -> dict[str, float]:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"lands:me": 2, "perms:me": 3, "bf:me:Bloom": 1, "enchants:me:Bloom:me:Forest+Bloom": 1, **extra})
    return marking


def test_the_enchanted_land_taps_for_any_colour() -> None:
    net = _net()
    marking = _enchanted(**{"bf:me:Forest+Bloom": 1})
    move = _black_from(net, "Forest+Bloom")
    assert net.enabled(marking, move)
    after = net.fire(marking, move.id)
    assert after["mana:me:B"] == 1 and after["tapped:me:Forest+Bloom"] == 1 and not after.get("bf:me:Forest+Bloom")
    # and green, as the Forest it is
    green = net.transitions["mana:me:Forest:type:G@Forest+Bloom"]
    assert net.enabled(marking, green)


def test_one_aura_lends_its_ability_to_one_land_only() -> None:
    net = _net()
    move = _black_from(net, "Forest+Bloom")
    # one Bloom, a Forest besides the enchanted one: one black, not two
    marking = net.fire(_enchanted(**{"bf:me:Forest+Bloom": 1, "bf:me:Forest": 1}), move.id)
    assert not net.enabled(marking, move)
    # the enchanted Forest already tapped: no black from the untapped one
    assert not net.enabled(_enchanted(**{"tapped:me:Forest+Bloom": 1, "bf:me:Forest": 1}), move)
    assert not [t for t in net.transitions.values() if t.provenance.get("grantedBy") == "Bloom"
                and t.provenance.get("grantedTo") == "Forest"]


def test_the_enchanted_land_untaps_with_the_others() -> None:
    net = _net()
    untap = next(t for t in net.transitions.values() if ("tapped:me:Forest+Bloom", "bf:me:Forest+Bloom") in t.transfers)
    assert ("tapped:me:Forest", "bf:me:Forest") in untap.transfers


def test_the_reader_links_an_aura_to_the_land_it_is_on() -> None:
    net = _net()
    mine = {"controller": "p1", "owner": "p1"}
    battlefield = [{**mine, "instanceId": "f1", "definition": FOREST},
                   {**mine, "instanceId": "f2", "tapped": True, "definition": FOREST},
                   {**mine, "instanceId": "b1", "attachedTo": "f2", "definition": BLOOM}]
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": battlefield},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["enchants:me:Bloom:me:Forest+Bloom"] == 1
    # the enchanted Forest is the tapped one; the other is a plain untapped Forest
    assert marking["tapped:me:Forest+Bloom"] == 1 and not marking.get("tapped:me:Forest")
    assert marking["bf:me:Forest"] == 1 and not marking.get("bf:me:Forest+Bloom")


def test_a_land_without_the_aura_does_not() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Forest": 1, "lands:me": 1, "perms:me": 1})
    assert not net.enabled(marking, _black_from(net, "Forest+Bloom"))
