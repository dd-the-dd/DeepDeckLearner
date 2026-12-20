""""Tap N untapped <subtype> you control" as a cost, read from hand-built Engine IR: a creature no
list names may be one of those tapped; an artifact filter never takes one."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}


def chief(where: dict[str, Any]) -> dict[str, Any]:  # tap two untapped <where> you control: draw a card
    return {"name": "Chief", "typeLine": "Creature — Merfolk", "manaCost": "{1}{U}", "power": "2", "toughness": "2",
            "rules": [{"kind": "activatedAbility", "source": SELF,
                       "costs": [{"kind": "tap", "object": {"id": f"pick:{i}", "kind": "chosenTarget"}} for i in range(2)],
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"id": "pick", "kind": "chooseObjects", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 2}},
                            "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                                           "where": where}}]},
                       "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1},
                                    "player": {"kind": "controllerOf", "object": SELF}}]}]}


def test_a_creature_no_list_names_may_pay_a_tap_cost() -> None:
    net = build_petri_net([chief({"kind": "subtypeContains", "value": "Merfolk"})] * 20)
    taps = [t for t in net.transitions if t.startswith("act:me:Chief") and "@tap:" in t]
    assert any(t.endswith("@tap:unlisted+unlisted") for t in taps)
    assert any("Chief+unlisted" in t for t in taps)
    assert any(t.endswith("@tap:unlistedToken+unlistedToken") for t in taps)  # a token no deck makes
    artifacts = build_petri_net([chief({"kind": "cardTypeContains", "value": "Artifact"})] * 20)
    assert not any("unlisted" in t for t in artifacts.transitions if t.startswith("act:me:Chief"))
