"""Hexproof keeps another player's target moves off a creature, printed or granted by a static
("other creatures you control have hexproof"); read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
VEILED: dict[str, Any] = {"name": "Veiled", "typeLine": "Creature — Elf", "types": ["Creature"], "manaCost": "{G}",
                          "power": "1", "toughness": "1",
                          "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "hexproof"}}]}
WARDEN: dict[str, Any] = {  # other creatures you control have hexproof
    "name": "Warden", "typeLine": "Creature — Angel", "types": ["Creature"], "manaCost": "{3}{G}",
    "power": "3", "toughness": "4",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "grantKeyword", "keyword": "hexproof", "objects": {"kind": "union", "selectors": [
                   {"kind": "permanents", "controller": CONTROLLER, "excludeSource": True, "where": CREATURE}]}}]}],
}
SHOCK: dict[str, Any] = {  # destroy target creature
    "name": "Shock", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}


def test_hexproof_printed_or_granted_keeps_target_moves_off_a_creature() -> None:
    net = build_petri_net([SHOCK] * 20, [VEILED] * 5 + [WARDEN] * 5 + [BEAR] * 10)
    moves = {t.id: t for t in net.transitions.values() if t.id.startswith("cast:me:Shock@")}
    assert not [m for m in moves if m.startswith("cast:me:Shock@Veiled")]  # printed: never
    bear = moves["cast:me:Shock@Bear"]  # granted: while the source stays
    assert ("untargetable:opponent:Warden:0", "<=") in [(g.place, g.op) for g in bear.guards]
    warden = moves["cast:me:Shock@Warden"]  # the source itself is left out
    assert not [g for g in warden.guards if g.place.startswith("untargetable:")]
