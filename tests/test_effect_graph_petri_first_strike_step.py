"""The combat damage step an Engine observation names `combatDamage`, read by `marking_from_decision`:
when only the first strikers have dealt damage since the attack, it is the first-strike step, and
the other attackers still have their damage to deal."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

SELF = {"kind": "self"}
DUELIST: dict[str, Any] = {"name": "Duelist", "typeLine": "Creature — Knight", "manaCost": "{1}{W}", "power": "1",
                           "toughness": "1", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                        "ability": {"kind": "firstStrike"}}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _observation(dealt_by: list[str]) -> dict[str, Any]:
    def card(i: str, definition: dict[str, Any]) -> dict[str, Any]:
        return {"instanceId": i, "owner": "p1", "controller": "p1", "tapped": True, "definition": definition}

    events = [{"kind": "attackDeclared", "sequence": 1}] + \
        [{"kind": "damageDealt", "sequence": 2 + n, "detail": {"amount": 1, "source": s}} for n, s in enumerate(dealt_by)]
    return {"step": "combatDamage", "activePlayer": 0, "turnNumber": 3, "events": events,
            "combat": {"attackers": [{"attackerId": "d1"}, {"attackerId": "b1"}], "blockers": []},
            "players": [{"id": "p1", "life": 20, "battlefield": [card("d1", DUELIST), card("b1", BEAR)], "hand": [],
                         "graveyard": [], "exile": [], "libraryCount": 10},
                        {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [], "exile": [],
                         "libraryCount": 10}]}


def test_combat_damage_with_only_first_strikes_dealt_is_the_first_strike_step() -> None:
    net = build_petri_net([DUELIST] * 10 + [BEAR] * 10)
    first = marking_from_decision(net, {"playerId": "p1", "observation": _observation(["d1"])})
    assert first.get("phase:me:firstStrikeDamage") == 1 and not first.get("phase:me:combatDamage")
    assert first.get("atk:me:Bear") == 1 and first.get("done:me:Duelist") == 1
    regular = marking_from_decision(net, {"playerId": "p1", "observation": _observation(["d1", "b1"])})
    assert regular.get("phase:me:combatDamage") == 1 and regular.get("done:me:Bear") == 1
