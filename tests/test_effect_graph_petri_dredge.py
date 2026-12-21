"""Dredge, read from hand-built Engine IR: a draw may be replaced by milling N cards (the known
top cards reach the graveyard as themselves) and returning the dredge card to hand."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
DIGGER: dict[str, Any] = {"name": "Digger", "typeLine": "Creature — Zombie", "manaCost": "{2}{B}", "power": "2",
                          "toughness": "2", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                       "ability": {"kind": "dredge", "count": {"kind": "integer", "value": 2}}}]}
ISLAND: dict[str, Any] = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _marking(net: Any, library: int) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"drawReq:me": 1, "gy:me": 1, "gy:me:Digger": 1, "lib:me": library, "libSize:me": library,
                    "lib:me:Island": library - 1, "lib:me:Bear": 1, "known:me": 2,
                    "top:me:1:Bear": 1, "top:me:2:Island": 1})
    return marking


def test_a_draw_is_replaced_by_dredging_the_card_back() -> None:
    net = build_petri_net([DIGGER] * 10 + [ISLAND] * 9 + [BEAR], [ISLAND] * 20)
    after = net.fire(_marking(net, 5), "dredge:me:Digger")
    assert after["hand:me:Digger"] == 1 and not after.get("gy:me:Digger") and not after.get("drawReq:me")
    assert after["lib:me"] == 3 and after["gy:me"] == 2
    assert after["gy:me:Bear"] == 1 and after["gy:me:Island"] == 1  # the two known top cards, by name
    assert not after.get("lib:me:Bear") and after["lib:me:Island"] == 3


def test_no_dredge_with_fewer_cards_in_the_library() -> None:
    net = build_petri_net([DIGGER] * 10 + [ISLAND] * 9 + [BEAR], [ISLAND] * 20)
    assert not net.enabled(_marking(net, 1), net.transitions["dredge:me:Digger"])
