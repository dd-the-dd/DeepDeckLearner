""""At the beginning of combat, make a 3/1 haste token for each Aura attached to this creature;
exile them at the beginning of the next end step", from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
KEEPER: dict[str, Any] = {
    "name": "Keeper", "typeLine": "Legendary Creature — Human Shaman", "manaCost": "{2}{R}", "power": "3",
    "toughness": "2", "rules": [{
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "stepBegan", "player": YOU, "step": "beginCombat"},
        "effects": [
            {"kind": "createTokens", "bind": "createdTokens", "controller": YOU,
             "quantity": {"kind": "countPermanents", "allPlayers": True, "where": {"kind": "and", "operands": [
                 {"kind": "or", "operands": [{"kind": "subtypeContains", "value": "Aura"},
                                             {"kind": "subtypeContains", "value": "Equipment"}]},
                 {"kind": "attachedTo", "object": SELF}]}},
             "token": {"types": ["Creature"], "subtypes": ["Elemental"], "colors": ["Red"],
                       "power": {"kind": "integer", "value": 3}, "toughness": {"kind": "integer", "value": 1},
                       "abilities": [{"kind": "trample"}, {"kind": "haste"}]}},
            {"kind": "installDelayedStepTrigger", "step": "endStep", "controller": YOU,
             "captureBindings": ["createdTokens"], "effects": [
                 {"kind": "moveCards", "bind": "exiledObject", "cards": {"kind": "boundObjects", "binding": "createdTokens"},
                  "to": {"kind": "exile", "faceDown": False, "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}]}]}]}
RAGE: dict[str, Any] = {
    "name": "Rage", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF,
         "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 0}}]}]}


def _trigger(net: Any) -> Any:
    return next(t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Keeper")


def test_a_token_per_attached_aura_ready_to_attack_and_exiled_at_the_end_step() -> None:
    net = build_petri_net([KEEPER] * 10 + [RAGE] * 10, [KEEPER] * 20)
    link = next(p for p in net.places if p.startswith("enchants:me:Rage:me:Keeper"))
    marking = initial_marking(net, active="me", step="beginCombat")
    trigger = _trigger(net)
    marking.update({"bf:me:Keeper": 1, "creatures:me": 1, "perms:me": 2, link: 2, trigger.inputs[0][0]: 1})
    made = net.fire(marking, trigger.id)
    token = next(p.split(":")[2] for p, w in made.items() if p.startswith("bf:me:") and "Keeper" not in p and w)
    assert made[f"bf:me:{token}"] == 2 and made["creatures:me"] == 3  # two Auras: two tokens, hasty
    owed = f"delayed:me:{token}:end"
    assert made[owed] == 2
    # one of them dies in combat; the other is exiled when the end step begins
    made.update({f"bf:me:{token}": 1, "creatures:me": 2, "perms:me": 3, "phase:me:beginCombat": 0, "phase:me:end": 1})
    end = net.settle(made)
    assert not end.get(f"bf:me:{token}") and end["creatures:me"] == 1 and not end.get(owed)


def test_no_aura_attached_no_token() -> None:
    net = build_petri_net([KEEPER] * 10 + [RAGE] * 10, [KEEPER] * 20)
    marking = initial_marking(net, active="me", step="beginCombat")
    trigger = _trigger(net)
    marking.update({"bf:me:Keeper": 1, "creatures:me": 1, "perms:me": 1, trigger.inputs[0][0]: 1})
    assert net.fire(marking, trigger.id)["creatures:me"] == 1
