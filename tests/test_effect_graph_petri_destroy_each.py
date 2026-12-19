""""Destroy each permanent a filter accepts", alone or as one mode of a one-mode spell, reaches
every such permanent on both sides; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
WALL: dict[str, Any] = {"name": "Wall", "typeLine": "Enchantment", "types": ["Enchantment"], "manaCost": "{G}",
                        "rules": []}
GLYPH: dict[str, Any] = {"name": "Glyph", "typeLine": "Enchantment", "types": ["Enchantment"], "manaCost": "{W}",
                         "rules": []}


def _mode(value: str, where: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "conditional", "then": [{"kind": "destroyPermanent", "permanent": {"kind": "eachPermanent",
                                                                                      "where": where}}],
            "condition": {"kind": "selectionContains", "value": value,
                          "selection": {"kind": "decisionResult", "decisionId": "modes"}}}


NOVA: dict[str, Any] = {  # choose one: destroy all creatures; or destroy all enchantments
    "name": "Nova", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseModes", "id": "modes", "minimum": 1, "maximum": {"kind": "integer", "value": 1},
                    "options": ["mode1", "mode2"]}]},
               "effects": [_mode("mode1", {"kind": "cardTypeContains", "value": "Creature"}),
                           _mode("mode2", {"kind": "cardTypeContains", "value": "Enchantment"})]}],
}


def test_each_mode_of_a_one_mode_sweep_destroys_what_its_filter_accepts_on_both_sides() -> None:
    net = build_petri_net([NOVA] * 10 + [GLYPH] * 5 + [BEAR] * 5, [WALL] * 10 + [BEAR] * 10)
    assert "cast:me:Nova" not in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Nova": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:me:Glyph": 1, "bf:me:Bear": 1, "perms:me": 2, "creatures:me": 1,
                    "bf:opponent:Wall": 2, "tapped:opponent:Bear": 1, "perms:opponent": 3, "creatures:opponent": 1})
    after = net.fire(marking, "cast:me:Nova#mode2")
    assert after.get("bf:me:Glyph", 0) == 0 and after["gy:me:Glyph"] == 1 and after["bf:me:Bear"] == 1
    assert after.get("bf:opponent:Wall", 0) == 0 and after["gy:opponent:Wall"] == 2 and after["gy:opponent"] == 2
    assert after["perms:me"] == 1 and after["perms:opponent"] == 1 and after["tapped:opponent:Bear"] == 1
    after = net.fire(marking, "cast:me:Nova#mode1")
    assert after.get("bf:me:Bear", 0) == 0 and after.get("tapped:opponent:Bear", 0) == 0
    assert after["gy:opponent:Bear"] == 1 and after.get("creatures:opponent", 0) == 0 and after["bf:opponent:Wall"] == 2
    assert after["perms:me"] == 1 and after["perms:opponent"] == 2
