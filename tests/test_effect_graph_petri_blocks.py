""""Can block only creatures with flying", on a creature or from an Aura, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
NON_FLYERS = {"kind": "permanents", "where": {"kind": "and", "operands": [
    {"kind": "cardTypeContains", "value": "Creature"},
    {"kind": "not", "operand": {"kind": "hasKeyword", "value": "flying"}}]}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
HAWK: dict[str, Any] = {"name": "Hawk", "typeLine": "Creature — Bird", "manaCost": "{1}{W}", "power": "1",
                        "toughness": "1", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                     "ability": {"kind": "flying"}}]}
SKY_GUARD: dict[str, Any] = {  # flying; can block only creatures with flying
    "name": "SkyGuard", "typeLine": "Creature — Drake", "manaCost": "{2}{U}", "power": "2", "toughness": "3",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flying"}},
              {"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
                  {"kind": "blockRestriction", "attackers": NON_FLYERS, "blockers": SELF}]}]}
SKY_AURA: dict[str, Any] = {  # Aura: enchanted creature has flying and can block only creatures with flying
    "name": "SkyAura", "typeLine": "Enchantment — Aura", "manaCost": "{1}{U}",
    "rules": [{"kind": "keywordAbility", "source": SELF,
               "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
              {"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
                  {"kind": "grantKeyword", "keyword": "flying",
                   "objects": {"kind": "attachedPermanent", "attachment": SELF}}]},
              {"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
                  {"kind": "blockRestriction", "attackers": NON_FLYERS,
                   "blockers": {"kind": "attachedPermanent", "attachment": SELF}}]}]}


def test_a_creature_that_blocks_only_flyers_does_not_block_a_ground_attacker() -> None:
    net = build_petri_net([BEAR] * 10 + [HAWK] * 10, [SKY_GUARD] * 20)
    assert "blocksOnlyFlyers" in net.kinds[("opponent", "SkyGuard")]["keywords"]
    assert "block:me:Hawk:opponent:SkyGuard" in net.transitions
    assert "block:me:Bear:opponent:SkyGuard" not in net.transitions


def test_an_aura_that_restricts_blocks_may_go_on_the_opponents_creature() -> None:
    net = build_petri_net([SKY_AURA] * 10 + [BEAR] * 10, [BEAR] * 20)
    enchanted = next(p.split(":", 2)[2] for t in net.transitions.values() if t.id.startswith("cast:me:SkyAura")
                     for p, _ in t.outputs if p.startswith("bf:opponent:Bear+"))
    assert {"flying", "blocksOnlyFlyers"} <= net.kinds[("opponent", enchanted)]["keywords"]
    assert f"block:me:Bear:opponent:{enchanted}" not in net.transitions
    assert "block:me:Bear:opponent:Bear" in net.transitions
