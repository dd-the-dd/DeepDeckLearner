"""A creature whose type line says Token (as a token seen in play is read) ceases to exist when it
dies: nothing goes to a graveyard; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
PLANT: dict[str, Any] = {"name": "Plant", "typeLine": "Token Creature — Plant", "manaCost": "", "power": "0",
                         "toughness": "1", "rules": []}
KILL: dict[str, Any] = {  # destroy target creature
    "name": "Kill", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}


def test_a_token_read_from_its_type_line_goes_to_no_graveyard() -> None:
    net = build_petri_net([KILL] * 20, [PLANT] * 10 + [BEAR] * 10)
    assert net.kinds[("opponent", "Plant")]["token"] and not net.kinds[("opponent", "Plant")]["cardCopy"]
    plant = {p for p, _ in net.transitions["cast:me:Kill@Plant"].outputs}
    assert not {p for p in plant if p.startswith("gy:opponent")}
    bear = {p for p, _ in net.transitions["cast:me:Kill@Bear"].outputs}
    assert {"gy:opponent", "gy:opponent:Bear"} <= bear
