"""A spell whose caster chooses one or more modes: one move per mode, with that mode's effects
only; damage to each creature a chosen opponent controls reaches that player's creatures only;
read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _when(mode: str, effect: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "conditional", "then": [effect], "condition": {
        "kind": "selectionContains", "value": mode, "selection": {"kind": "decisionResult", "decisionId": "modes"}}}


ALLIANCE: dict[str, Any] = {  # choose one or more: 2 damage to target creature; 1 damage to each creature target opponent controls
    "name": "Alliance", "typeLine": "Instant", "manaCost": "{2}{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseModes", "id": "modes", "minimum": 1, "maximum": {"kind": "integer", "value": 2},
                    "options": ["mode1", "mode2"]},
                   {"kind": "chooseTargets", "id": "creature", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE},
                    "condition": {"kind": "selectionContains", "value": "mode1",
                                  "selection": {"kind": "decisionResult", "decisionId": "modes"}}},
                   {"kind": "chooseTargets", "id": "foe", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players", "where": {
                        "kind": "isOpponentOf", "player": {"kind": "controllerOf", "object": SELF}}},
                    "condition": {"kind": "selectionContains", "value": "mode2",
                                  "selection": {"kind": "decisionResult", "decisionId": "modes"}}}]},
               "effects": [
                   _when("mode1", {"kind": "dealDamage", "amount": {"kind": "integer", "value": 2}, "source": SELF,
                                   "recipient": {"kind": "chosenTarget", "id": "creature"}}),
                   _when("mode2", {"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                                   "recipient": {"kind": "eachPermanent", "where": CREATURE,
                                                 "player": {"kind": "chosenTarget", "id": "foe"}}})]}],
}


def test_each_mode_is_its_own_move_and_the_sweep_reaches_the_chosen_opponent_only() -> None:
    net = build_petri_net([ALLIANCE] * 10 + [BEAR] * 10, [BEAR] * 20)
    moves = {t.id: t for t in net.transitions.values() if t.card == "Alliance" and t.kind == "cast"}
    assert moves and all("#mode1" in m or "#mode2" in m for m in moves)
    sweep = {p for p, _ in moves["cast:me:Alliance#mode2"].outputs}
    assert "swept:opponent:Bear" in sweep and "swept:me:Bear" not in sweep
    aimed = {p for p, _ in moves["cast:me:Alliance#mode1@Bear"].outputs}
    assert not {p for p in aimed if p.startswith("swept:")}
