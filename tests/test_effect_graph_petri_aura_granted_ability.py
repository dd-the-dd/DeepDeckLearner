"""An activated ability an Aura grants the creature it enchants, read from hand-built Engine IR: the
creature's controller activates it; "sacrifice this creature" takes the creature, "this creature
gains flying until end of turn" moves it to its flying kind with the Aura."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ATTACHED = {"kind": "attachedPermanent", "attachment": SELF}
ON_FIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
ENCHANT = {"kind": "keywordAbility", "source": SELF,
           "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}}


def _aura(name: str, ability: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Enchantment — Aura", "manaCost": "{1}{W}", "rules": [
        ENCHANT, {"kind": "staticAbility", "source": SELF, "activeWhile": ON_FIELD, "modifiers": [
            {"kind": "grantActivatedAbility", "objects": ATTACHED, "ability": ability}]}]}


WINGS = _aura("Wings", {  # {1}, sacrifice a permanent: this creature gains flying until end of turn
    "kind": "activatedAbility", "source": SELF,
    "costs": [{"kind": "payMana", "manaCost": "{1}"},
              {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder"}}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseObjects", "id": "fodder", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
         "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF}, "where": None}}]},
    "effects": [{"kind": "grantKeyword", "keyword": "flying", "object": SELF,
                 "duration": {"kind": "untilEndOfCurrentTurn"}}]})
REST = _aura("Rest", {  # {2}, sacrifice this creature: you gain 2 life
    "kind": "activatedAbility", "source": SELF,
    "costs": [{"kind": "payMana", "manaCost": "{2}"}, {"kind": "sacrificePermanent", "permanent": SELF}],
    "declaration": {"kind": "castingDeclaration", "decisions": []},
    "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 2},
                 "player": {"kind": "controllerOf", "object": SELF}}]})
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def test_a_granted_ability_sacrifices_another_and_gives_the_creature_flying() -> None:
    net = build_petri_net([WINGS] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 2, "creatures:me": 2, "perms:me": 3, "bf:me:Wings": 1,
                    "enchants:me:Wings:me:Bear": 1, "mana:me": 1, "mana:me:C": 1})
    move = next(t for t in net.transitions.values() if t.side == "me" and t.kind == "activate"
                and t.provenance.get("grantedBy") == "Wings" and any(p == "bf:me:Bear+flying" for p, _ in t.outputs)
                and sum(1 for p, _ in t.inputs if p == "bf:me:Bear") == 2)
    after = net.settle(net.fire(marking, move.id))
    assert after["bf:me:Bear+flying"] == 1 and after["gy:me:Bear"] == 1 and after["bf:me:Wings"] == 1
    assert after["enchants:me:Wings:me:Bear+flying"] == 1 and not after.get("enchants:me:Wings:me:Bear")


def test_the_enchanted_creature_s_controller_sacrifices_it_for_life() -> None:
    net = build_petri_net([REST] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1, "bf:me:Rest": 1,
                    "perms:me": 1, "enchants:me:Rest:opponent:Bear": 1, "mana:opponent": 2, "mana:opponent:C": 2})
    move = next(t for t in net.transitions.values() if t.side == "opponent" and t.provenance.get("grantedBy") == "Rest"
                and any(p == "bf:opponent:Bear" for p, _ in t.inputs))
    after = net.settle(net.fire(marking, move.id))
    assert after["lifeGained:opponent"] == 2 and not after.get("bf:opponent:Bear") and not after.get("bf:me:Rest")
