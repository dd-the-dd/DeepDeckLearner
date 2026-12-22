"""The attackers are declared all at once, their costs paid, before a trigger of the attack resolves
(CR 508.1, 508.1m, 508.2): what such a trigger does helps no declaration."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
OPPONENT = {"kind": "opponentsOf", "player": YOU}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ONE = {"kind": "integer", "value": 1}


def creature(name: str, *effects: Any, power: int = 2, declaration: Any = None) -> dict[str, Any]:
    """A creature; with `effects`, "whenever it attacks, <effects>"."""
    rule = {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF},
            "effects": list(effects), **({"declaration": declaration} if declaration else {})}
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}{R}", "power": str(power),
            "toughness": "2", "rules": [rule] if effects else []}


OGRE = creature("Ogre")
KINDLER = creature("Kindler", {"kind": "addMana", "mana": "{R}{R}", "player": YOU})
PIPER = creature("Piper", {"kind": "loseLife", "amount": ONE, "player": OPPONENT})
CALLER = creature(  # whenever it attacks, return target creature card from your graveyard to the battlefield
    "Caller", {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "card"},
               "to": {"kind": "battlefield", "player": YOU}},
    declaration={"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "card", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": YOU}}}]})
SPARK: dict[str, Any] = {  # when it enters, add {R}{R}
    "name": "Spark", "typeLine": "Creature — Elemental", "manaCost": "{R}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "addMana", "mana": "{R}{R}", "player": YOU}]}]}
TOLL: dict[str, Any] = {  # creatures can't attack you unless their controller pays {1} for each of them
    "name": "Toll", "typeLine": "Enchantment", "manaCost": "{2}{W}", "rules": [
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "attackTax", "amount": ONE, "protectPlaneswalkers": True, "protectedPlayer": YOU}]}]}


def _attack(cards: list[dict[str, Any]], ready: dict[str, int], **more: float) -> tuple[Any, Mover, dict[str, float]]:
    net = build_petri_net([c for c in cards for _ in range(4)], [TOLL] * 20)
    marking = initial_marking(net, active="me", step="declareAttackers")
    n = sum(ready.values())
    marking.update({**{f"bf:me:{k}": v for k, v in ready.items()}, "creatures:me": n, "perms:me": n,
                    "attacks:me": n, "bf:opponent:Toll": 1, "perms:opponent": 1, **more})
    return net, Mover(net, "me", relevant=None, own_turn_moves=True), marking


def _moves(mover: Mover, marking: dict[str, float]) -> dict[str, dict[str, float]]:
    return {steps[-1].transition: child for steps, child in mover.moves(marking) if steps[-1].times == 1}


def _tax_is_read(net: Any) -> bool:
    return net.transitions["attack:me:Ogre"].generic is not None


def test_mana_of_an_attack_trigger_pays_for_no_attack() -> None:
    net, mover, marking = _attack([OGRE, KINDLER], {"Ogre": 2, "Kindler": 1}, **{"mana:me": 1, "mana:me:R": 1})
    assert _tax_is_read(net)
    attacked = _moves(mover, marking)["attack:me:Kindler"]
    # the trigger waits: its mana is not there, and no other attack can be paid
    assert not attacked.get("mana:me")
    after = _moves(mover, attacked)
    assert list(after) == ["trigger:me:Kindler:0~declared"]
    resolved = after["trigger:me:Kindler:0~declared"]
    assert resolved["mana:me"] == 2 and not resolved.get("attacks:me")
    assert not any(t.startswith("attack:") for t in _moves(mover, resolved))


def test_every_attacker_paid_for_is_declared_before_the_trigger_resolves() -> None:
    _, mover, marking = _attack([OGRE, KINDLER], {"Ogre": 2, "Kindler": 1}, **{"mana:me": 2, "mana:me:R": 2})
    attacked = _moves(mover, marking)["attack:me:Kindler"]
    both = _moves(mover, attacked)["attack:me:Ogre"]
    assert both["atk:me:Ogre"] == 1 and both["atk:me:Kindler"] == 1 and both["trig:me:Kindler:0"] == 1
    # with no creature left to declare, the declaration is over: the trigger resolves by itself
    _, mover, marking = _attack([OGRE, KINDLER], {"Ogre": 1, "Kindler": 1}, **{"mana:me": 2, "mana:me:R": 2})
    all_in = _moves(mover, _moves(mover, marking)["attack:me:Ogre"])["attack:me:Kindler"]
    assert all_in["mana:me"] == 2 and not all_in.get("trig:me:Kindler:0")


def test_a_creature_an_attack_trigger_returns_pays_for_no_attack() -> None:
    _, mover, marking = _attack([OGRE, CALLER, SPARK], {"Ogre": 2, "Caller": 1},
                                **{"mana:me": 1, "mana:me:R": 1, "gy:me": 1, "gy:me:Spark": 1})
    attacked = _moves(mover, marking)["attack:me:Caller"]
    returned = next(child for t, child in _moves(mover, attacked).items() if t.startswith("trigger:me:Caller"))
    assert returned["new:me:Spark"] == 1 and returned["mana:me"] == 2
    assert not any(t.startswith("attack:") for t in _moves(mover, returned))


def test_a_trigger_that_changes_no_declaration_resolves_at_once() -> None:
    net, mover, marking = _attack([OGRE, PIPER], {"Ogre": 1, "Piper": 1}, **{"mana:me": 2, "mana:me:R": 2})
    assert not any(t.endswith("~declared") for t in net.transitions)
    attacked = _moves(mover, marking)["attack:me:Piper"]
    assert attacked["lifeLost:opponent"] == 1 and "attack:me:Ogre" in _moves(mover, attacked)
