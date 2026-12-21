""""Destroy target creature. Its controller draws two cards", read from hand-built Engine IR: only
the chosen creature's controller draws, not both players."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
CHOSEN = {"id": "targetPermanent", "kind": "chosenTarget"}
RUIN: dict[str, Any] = {
    "name": "Ruin", "typeLine": "Sorcery", "manaCost": "{1}{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": CHOSEN},
                           {"kind": "drawCards", "count": {"kind": "integer", "value": 2},
                            "player": {"kind": "controllerOf", "object": CHOSEN}}]}],
}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def test_only_the_target_s_controller_draws() -> None:
    net = build_petri_net([RUIN] * 10 + [WOLF] * 10, [WOLF] * 20)
    for move in (t for t in net.transitions.values() if t.id.startswith("cast:me:Ruin@")):
        aimed = move.provenance["targetKind"][0]
        draws = {p for p, _ in move.outputs if p.startswith("drawReq:")}
        assert draws == {f"drawReq:{aimed}"}, (move.id, draws)
    assert any(t.startswith("cast:me:Ruin@") for t in net.transitions)
