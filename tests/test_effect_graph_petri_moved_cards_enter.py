"""Creatures a spell returns from its controller's graveyard (one, or each of the X it picks)
have their enter triggers, a target they choose read on their own rules; hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
CHEER: dict[str, Any] = {  # when it enters, target creature gets +1/+1 until end of turn
    "name": "Cheer", "typeLine": "Creature — Soldier", "types": ["Creature"], "manaCost": "{1}{W}",
    "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "t"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]}],
}
RANKS: dict[str, Any] = {  # return X target creature cards from your graveyard to the battlefield
    "name": "Ranks", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{X}{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "cards",
                    "minimum": {"kind": "decisionResult", "decisionId": "xValue"},
                    "maximum": {"kind": "decisionResult", "decisionId": "xValue"},
                    "candidates": {"kind": "cards", "where": CREATURE,
                                   "zone": {"kind": "graveyard", "player": CONTROLLER}}}]},
               "effects": [{"kind": "moveCards", "bind": "moved", "cards": {"kind": "chosenTargets", "id": "cards"},
                            "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}}]}],
}


def test_each_returned_creature_has_its_enter_trigger_on_a_creature_it_targets() -> None:
    net = build_petri_net([RANKS] * 6 + [CHEER] * 7 + [BEAR] * 7, [BEAR] * 20)
    moves = {t.id: t for t in net.transitions.values() if t.card == "Ranks" and t.kind == "cast"}
    pairs = [m for m in moves.values() if m.provenance.get("picks") == "Bear+Cheer"]
    assert pairs and all(m.provenance.get("entered") for m in pairs)
    on_bear = next(m for m in pairs if m.id.endswith("@Bear:mine"))
    outputs = {p: w.value({}) for p, w in on_bear.outputs}
    assert outputs["boostEot:me:Bear"] == 1 and outputs["toughEot:me:Bear"] == 1 and "powerEot:me" not in outputs
    alone = [m for m in moves.values() if m.provenance.get("picks") == "Cheer"]
    assert alone and all("powerEot:me" not in {p for p, _ in m.outputs} for m in alone)
