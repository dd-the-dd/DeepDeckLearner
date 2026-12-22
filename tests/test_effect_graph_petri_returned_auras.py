"""An Aura put onto the battlefield without being cast enters attached to a creature, an attacking
one too; read from hand-built Engine IR."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, power_of

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ATTACHED = {"kind": "attachedPermanent", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _creature(name: str, power: int, rules: list[dict[str, Any]], cost: str = "{1}{G}") -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Elf", "manaCost": cost, "power": str(power),
            "toughness": str(power), "rules": rules}


def _returns(event: str, where: dict[str, Any], condition: dict[str, Any] | None = None) -> dict[str, Any]:
    """"When this <event>, return target <where> card from your graveyard to the battlefield"."""
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": event, "object": SELF},
            **({"condition": condition} if condition else {}),
            "declaration": {"kind": "castingDeclaration", "decisions": [
                {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "cards", "where": where, "zone": {"kind": "graveyard", "player": YOU}}}]},
            "effects": [{"kind": "moveCards", "bind": "moved", "cards": {"kind": "chosenTargets", "id": "t"},
                         "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]}


def _mana_value_at_most(value: int) -> dict[str, Any]:
    return {"kind": "compare", "operator": "<=", "right": {"kind": "integer", "value": value},
            "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}}


LEFT = {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1},
        "left": {"kind": "countEventsThisTurn", "event": "permanentLeftBattlefield", "player": YOU, "where": None}}
WINGS: dict[str, Any] = {
    "name": "Wings", "typeLine": "Enchantment — Aura", "manaCost": "{1}{U}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
              {"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness", "objects": ATTACHED,
                              "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}},
                             {"kind": "grantKeyword", "keyword": "flying", "objects": ATTACHED}]}]}
SCOUT = _creature("Scout", 3, [_returns("enterBattlefield", {"kind": "and", "operands": [
    {"kind": "isPermanentCard"}, _mana_value_at_most(2)]}, LEFT)], "{1}{G}{W}")
CHIEF = _creature("Chief", 4, [_returns("declaredAttacker", {"kind": "and", "operands": [
    CREATURE, _mana_value_at_most(3)]})], "{3}{W}")
OAF = _creature("Oaf", 4, [])


@lru_cache(maxsize=1)
def _net() -> Any:
    return build_petri_net([SCOUT] * 5 + [CHIEF] * 5 + [WINGS] * 5 + [OAF] * 5, [OAF] * 20)


def _attack() -> dict[str, float]:
    """The Chief and the Oaf attack; a Scout and Wings are in the graveyard, a permanent left."""
    net = _net()
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"atk:me:Chief": 1, "atk:me:Oaf": 1, "creatures:me": 2, "perms:me": 2, "gy:me": 2,
                    "gy:me:Scout": 1, "gy:me:Wings": 1, "leftThisTurn:me": 1, "trig:me:Chief:0": 1})
    return net.fire(marking, "trigger:me:Chief:0:Scout")


def test_an_aura_returned_by_a_returned_creature_goes_on_an_attacker() -> None:
    net, marking = _net(), _attack()
    assert marking["new:me:Scout"] == 1 and marking["trig:me:Scout:enterif0"] == 1
    move = net.transitions["trigger:me:Scout:enterif0:Wings^Oaf@atk"]
    assert net.enabled(marking, move)
    after = net.fire(marking, move)
    assert after["atk:me:Oaf+flying"] == 1 and after.get("atk:me:Oaf", 0) == 0
    assert after["bf:me:Wings"] == 1 and after.get("gy:me:Wings", 0) == 0
    assert after["enchants:me:Wings:me:Oaf+flying"] == 1
    assert power_of("me", "Oaf+flying", net.kinds[("me", "Oaf+flying")]).value(after) == 6
    # on the creature whose trigger returns it, which just arrived, too; never on nothing
    assert net.enabled(marking, net.transitions["trigger:me:Scout:enterif0:Wings^Scout@new"])
    assert "trigger:me:Scout:enterif0:Wings" not in net.transitions
    assert not net.enabled(marking, net.transitions["trigger:me:Scout:enterif0:Wings^none"])


def test_an_aura_with_no_creature_to_enchant_stays_in_the_graveyard() -> None:
    net, marking = _net(), _attack()
    marking.update({"atk:me:Chief": 0, "atk:me:Oaf": 0, "new:me:Scout": 0, "creatures:me": 0, "perms:me": 0})
    none = net.transitions["trigger:me:Scout:enterif0:Wings^none"]
    assert net.enabled(marking, none)
    after = net.fire(marking, none)
    assert after["gy:me:Wings"] == 1 and after.get("bf:me:Wings", 0) == 0 and after.get("trig:me:Scout:enterif0", 0) == 0
    marking.update({"bf:opponent:Oaf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert not net.enabled(marking, none)  # it must go on the opponent's creature


def test_a_creature_a_waiting_enter_trigger_returns_has_its_own_enter_trigger() -> None:
    small = {**SCOUT, "manaCost": "{G}"}
    chained = build_petri_net([small] * 10 + [CHIEF] * 10, [OAF] * 20)
    move = chained.transitions["trigger:me:Scout:enterif0:Scout"]
    assert "trig:me:Scout:enterif0" in {p for p, _ in move.outputs}
