"""Tokens already in play, given with the lists, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WISP: dict[str, Any] = {"name": "Wisp", "typeLine": "Token Enchantment Creature — Wisp", "manaCost": "",
                        "power": "1", "toughness": "1", "rules": [], "isToken": True}


def test_a_token_in_play_is_a_kind_of_its_own_and_in_no_library() -> None:
    net = build_petri_net([BEAR] * 20 + [WISP], [BEAR] * 20)
    assert ("me", "Wisp") in net.kinds and "attack:me:Wisp" in net.transitions
    assert not initial_marking(net, active="me", step="main1").get("lib:me:Wisp")
    assert not any(t.id.startswith("cast:me:Wisp") for t in net.transitions.values())
    token = {"instanceId": "w1", "controller": "p1", "owner": "p1", "isToken": True, "definition": WISP}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [token]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("bf:me:Wisp") == 1 and not marking.get("bf:me:unlisted")
