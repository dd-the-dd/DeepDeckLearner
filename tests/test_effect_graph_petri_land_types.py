""""Each land is a Swamp in addition to its other land types", in the Petri net (Rule IR as the Engine writes it)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

LANDS = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}}
TOMB: dict[str, Any] = {"name": "Tomb", "typeLine": "Legendary Land", "manaCost": "", "rules": [{
    "kind": "staticAbility", "source": {"kind": "self"},
    "modifiers": [{"kind": "addSubtype", "subtype": "Swamp", "objects": LANDS}]}]}
FIELD = {"name": "Field", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
BOG = {"name": "Bog", "typeLine": "Land — Swamp", "manaCost": "", "rules": []}


def test_every_land_taps_for_the_type_while_the_source_is_in_play() -> None:
    net = build_petri_net([TOMB, FIELD, BOG] * 4, [FIELD] * 12)

    def black(where: dict[str, float], side: str) -> list[str]:
        marking = initial_marking(net, active="me", step="main1")
        marking.update(where)
        return sorted(str(t.id).split(":")[2] for t in net.transitions.values()
                      if t.kind == "mana" and t.side == side and net.enabled(marking, t)
                      and any(place == f"mana:{side}:B" for place, _ in t.outputs))

    mine = {"bf:me:Field": 1.0, "bf:me:Bog": 1.0}
    assert black(mine, "me") == ["Bog"]
    assert black({**mine, "bf:me:Tomb": 1.0}, "me") == ["Bog", "Field", "Tomb"]  # (the Bog has it already, once)
    assert black({**mine, "tapped:me:Tomb": 1.0}, "me") == ["Bog", "Field"]
    assert black({"bf:opponent:Field": 1.0}, "opponent") == []
    assert black({"bf:opponent:Field": 1.0, "tapped:me:Tomb": 1.0}, "opponent") == ["Field"]
    assert not any("addSubtype" in kind for kind in net.unclassified)
