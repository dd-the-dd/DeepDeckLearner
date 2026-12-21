"""'Target player draws two cards and loses 2 life': both effects reach the one player chosen."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

TARGET = {"id": "targetPlayer", "kind": "chosenTarget"}
OMEN: dict[str, Any] = {
    "name": "Omen", "typeLine": "Sorcery", "manaCost": "{B}{B}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "targetPlayer", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players"}}]},
               "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 2}, "player": TARGET},
                           {"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": TARGET}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _arcs(net: Any, tid: str) -> set[str]:
    return {p for p, _ in net.transitions[tid].outputs if p.startswith(("drawReq:", "lifeLost:"))}


def test_the_chosen_player_draws_and_loses_life_and_only_them() -> None:
    net = build_petri_net([OMEN] * 20, [BEAR] * 20)
    assert _arcs(net, "cast:me:Omen") == {"drawReq:opponent", "lifeLost:opponent"}
    assert _arcs(net, "cast:me:Omen^self") == {"drawReq:me", "lifeLost:me"}
    assert not [t for t in net.transitions if t.startswith("cast:me:Omen^self^")]
