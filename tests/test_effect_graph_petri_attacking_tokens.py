"""Tokens an attack trigger creates tapped and attacking hit in that combat, with no attack of
their own (CR 508.4); read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _captain(event: str) -> dict[str, Any]:
    return {"name": "Captain", "typeLine": "Creature — Elf Soldier", "manaCost": "{2}{W}{W}", "power": "4",
            "toughness": "4", "rules": [
                {"kind": "triggeredAbility", "source": SELF, "event": {"kind": event, "object": SELF},
                 "effects": [{"kind": "createTokens", "attacking": True, "tapped": True, "controller": YOU,
                              "quantity": {"kind": "integer", "value": 2},
                              "token": {"types": ["Creature"], "subtypes": ["Elf"], "colors": ["White"],
                                        "power": {"kind": "integer", "value": 1},
                                        "toughness": {"kind": "integer", "value": 1},
                                        "abilities": [{"kind": "lifelink"}]}}]}]}


def test_tokens_created_attacking_hit_without_an_attack_of_their_own() -> None:
    net = build_petri_net([_captain("declaredAttacker")] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Captain": 1, "creatures:me": 1, "perms:me": 1, "attacks:me": 1})
    marking = net.fire(marking, "attack:me:Captain")
    assert marking["trig:me:Captain:0"] == 1
    marking = net.fire(marking, "trigger:me:Captain:0")
    token = next(kind for side, kind in net.kinds if side == "me" and net.kinds[(side, kind)].get("token"))
    assert marking[f"atk:me:{token}"] == 2 and marking.get(f"new:me:{token}", 0) == 0
    assert marking["creatures:me"] == 3 and marking["attacked:me"] == 1
    marking.update({"phase:me:declareAttackers": 0, "phase:me:combatDamage": 1})
    for _ in range(2):
        marking = net.fire(marking, f"hit:me:{token}:combatDamage")
    assert marking["lifeLost:opponent"] == 2 and marking["lifeGained:me"] == 2


def test_tokens_attacking_outside_an_attack_trigger_are_not_read() -> None:
    net = build_petri_net([_captain("enterBattlefield")] * 20, [BEAR] * 20)
    assert net.unclassified["createTokens:attacking"]
    assert not any(p.startswith("atk:me:") for p, _ in net.transitions["cast:me:Captain"].outputs)
