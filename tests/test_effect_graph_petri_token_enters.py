"""Creature tokens an effect makes enter the battlefield, read from hand-built Engine IR: a
"whenever another creature you control enters, gain 1 life" trigger fires once per token, and an
artifact creature token counts as an artifact."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
KEEPER: dict[str, Any] = {
    "name": "Keeper", "typeLine": "Creature — Cleric", "manaCost": "{2}{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentEntered", "excludeSource": True, "player": YOU,
                         "where": {"kind": "cardTypeContains", "value": "Creature"}},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}],
}
CALL: dict[str, Any] = {
    "name": "Call", "typeLine": "Sorcery", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "createTokens", "controller": YOU, "quantity": {"kind": "integer", "value": 2},
         "token": {"types": ["Artifact", "Creature"], "subtypes": ["Construct"], "colors": [], "abilities": [],
                   "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}}]}],
}


def test_each_token_fires_the_enter_trigger_and_counts_as_an_artifact() -> None:
    net = build_petri_net([KEEPER] * 10 + [CALL] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Call": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:me:Keeper": 1, "creatures:me": 1, "perms:me": 1})
    after = net.settle(net.fire(marking, "cast:me:Call"))
    assert after["creatures:me"] == 3 and after["artifacts:me"] == 2
    assert after["lifeGained:me"] == 2
