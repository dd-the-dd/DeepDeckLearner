"""A land whose enter trigger returns a land you control to its owner's hand (a bounce land): its
play returns one, another land or itself; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
BOUNCE: dict[str, Any] = {
    "name": "Bounce", "typeLine": "Land", "manaCost": "",
    "rules": [{"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
               "replacement": [{"kind": "setEnteringState", "object": SELF, "tapped": True}]},
              {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "choosePermanents", "id": "land", "player": YOU,
                            "minimum": {"kind": "integer", "value": 1}, "maximum": {"kind": "integer", "value": 1},
                            "candidates": {"kind": "permanents", "controller": YOU,
                                           "where": {"kind": "cardTypeContains", "value": "Land"}}},
                           {"kind": "returnToOwnersHand", "object": {"kind": "decisionResult", "decisionId": "land"}}]},
              {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "effects": [{"kind": "addMana", "mana": "{U}{R}", "player": YOU}]}],
}
ISLAND: dict[str, Any] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}


def test_a_bounce_land_returns_a_land_it_finds_or_itself() -> None:
    net = build_petri_net([BOUNCE] * 10 + [ISLAND] * 10, [ISLAND] * 20)
    plays = {t.id for t in net.transitions.values() if t.card == "Bounce" and t.kind == "land"}
    assert "play:me:Bounce" not in plays  # it must return one
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bounce": 1, "bf:me:Island": 1, "lands:me": 1, "perms:me": 1})
    after = net.fire(marking, "play:me:Bounce^Island")
    assert after["tapped:me:Bounce"] == 1 and after["hand:me:Island"] == 1 and after["lands:me"] == 1
    alone = net.fire(marking, "play:me:Bounce^itself")
    assert alone["hand:me:Bounce"] == 1 and alone.get("tapped:me:Bounce", 0) == 0 and alone["lands:me"] == 1
