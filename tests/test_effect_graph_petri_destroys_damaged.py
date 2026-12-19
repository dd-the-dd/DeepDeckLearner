"""A creature that destroys what it damages in combat, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _imp(extra: list[dict[str, Any]]) -> dict[str, Any]:
    """Whenever it deals combat damage to a creature, destroy that creature."""
    return {"name": "Imp", "typeLine": "Creature — Imp", "manaCost": "{B}", "power": "1", "toughness": "1",
            "rules": [*extra, {"kind": "triggeredAbility", "source": {"kind": "self"},
                               "event": {"kind": "damageDealtBySource", "combatOnly": True, "source": {"kind": "self"},
                                         "recipient": {"kind": "permanent",
                                                       "where": {"kind": "cardTypeContains", "value": "Creature"}}},
                               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "triggeringPermanent"}}]}]}


def test_destroying_the_creature_it_damages_in_combat_is_deathtouch() -> None:
    net = build_petri_net([_imp([])] * 5, [BEAR] * 20)
    assert "deathtouch" in net.kinds[("me", "Imp")]["keywords"]
    assert not any(t.kind == "trigger" and t.card == "Imp" for t in net.transitions.values())
    assert not net.unclassified
    trampler = _imp([{"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "trample"}}])
    assert "deathtouch" not in build_petri_net([trampler] * 5, [BEAR] * 20).kinds[("me", "Imp")]["keywords"]
