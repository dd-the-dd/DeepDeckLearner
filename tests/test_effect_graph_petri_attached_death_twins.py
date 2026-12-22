""""When enchanted creature dies" with two creatures of the kind: the net does not know which one
wears the Aura, and takes the case that is worse for me. Invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}
WAKE: dict[str, Any] = {  # Aura: when enchanted creature dies, you gain 3 life
    "name": "Wake", "typeLine": "Enchantment — Aura", "manaCost": "{1}{B}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "attachedPermanentDied"},
         "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 3}, "player": YOU}]}]}
SMITE: dict[str, Any] = {  # destroy target creature
    "name": "Smite", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}


@pytest.mark.parametrize(("side", "bears", "auras", "life"), [
    ("me", 1, 1, 3), ("me", 2, 1, 0), ("me", 2, 2, 3),  # both wear one: the one that dies does
    ("opponent", 2, 1, 3),
])
def test_whose_aura_was_on_the_twin_that_died(side: str, bears: int, auras: int, life: int) -> None:
    deck = [WAKE] * 5 + [BEAR] * 5 + [SMITE] * 5
    net = build_petri_net(deck, deck)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({f"bf:{side}:Bear": bears, f"creatures:{side}": bears, f"perms:{side}": bears + auras,
                    f"bf:{side}:Wake": auras, f"enchants:{side}:Wake:{side}:Bear": auras,
                    "hand:me": 1, "hand:me:Smite": 1, "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(marking)
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Smite" and net.enabled(marking, t)]
    after = net.resolve_held(net.fire(marking, casts[0]))
    assert after.get(f"gy:{side}:Bear") == 1 and after.get(f"lifeGained:{side}", 0) == life
