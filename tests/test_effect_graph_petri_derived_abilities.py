"""A creature that gained a keyword (moved to its derived kind `kind+keyword`) keeps its activated
abilities: {T}: tap target creature is there to activate from the derived kind; read from
hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TAPPER: dict[str, Any] = {  # {1}{W}, {T}: tap target creature
    "name": "Tapper", "typeLine": "Creature — Human", "manaCost": "{2}{W}", "power": "2", "toughness": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "payMana", "manaCost": "{1}{W}"}, {"kind": "tap", "object": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "t", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "tapPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}
WINGS: dict[str, Any] = {  # target creature gains flying until end of turn
    "name": "Wings", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "t", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "grantKeyword", "keyword": "flying", "duration": {"kind": "untilEndOfCurrentTurn"},
                            "object": {"kind": "chosenTarget", "id": "t"}}]}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_a_creature_that_gained_a_keyword_keeps_its_tap_ability() -> None:
    net = build_petri_net([TAPPER] * 10 + [WINGS] * 10, [BEAR] * 20)
    assert ("me", "Tapper+flying") in net.kinds
    move = net.transitions["act:me:Tapper:0@Bear^Tapper+flying"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Tapper+flying": 1, "creatures:me": 1, "perms:me": 1, "mana:me": 2, "mana:me:W": 2,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert net.enabled(marking, move)
    marking = net.fire(marking, move)
    assert marking["tapped:me:Tapper+flying"] == 1 and marking["tapped:opponent:Bear"] == 1
