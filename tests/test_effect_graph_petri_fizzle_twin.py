"""A spell of mine whose target the opponent removes in response does nothing (CR 608.2b), also when
another creature of the same kind is still there. Invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
FODDER = {"kind": "chooseObjects", "id": "fodder", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
          "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU}}
OFFER = {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder"}}


def smite(name: str, type_line: str, *more: dict[str, Any], costs: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    """Destroy target creature, and `more`."""
    return {"name": name, "typeLine": type_line, "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF, "declaration": {
            "kind": "castingDeclaration", "additionalCosts": list(costs), "decisions": [
                {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "where": CREATURE}}, *([FODDER] if costs else [])]},
        "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}, *more]}]}


GAIN = {"kind": "gainLife", "amount": {"kind": "integer", "value": 2}, "player": YOU}
HARVEST = smite("Harvest", "Sorcery", GAIN)
BARGAIN = smite("Bargain", "Sorcery", GAIN, costs=(OFFER,))
SNUFF = smite("Snuff", "Instant")  # the opponent's answer
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}


def _after(spell: dict[str, Any], theirs: int, answered: bool, mine: int = 0) -> dict[str, float]:
    name = spell["name"]
    net = build_petri_net([spell] * 10 + [BEAR] * 10, [BEAR] * 10 + [SNUFF] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Bear": theirs, "creatures:opponent": theirs, "perms:opponent": theirs,
                    "bf:me:Bear": mine, "creatures:me": mine, "perms:me": mine, "hand:me": 1, f"hand:me:{name}": 1,
                    "mana:me": 1, "mana:me:B": 1, "hand:opponent": 1, "hand:opponent:Snuff": 1,
                    "mana:opponent": 1, "mana:opponent:B": 1})

    def first(side: str, card: str) -> str:
        return next(t.id for t in net.transitions.values() if t.kind == "cast" and t.side == side and t.card == card
                    and t.provenance.get("held", "@opponent:").find("@opponent:") >= 0 and net.enabled(marking, t)
                    and any(p == "bf:opponent:Bear" for p, _ in (*t.inputs, *t.reads)))

    marking = net.settle(net.fire(marking, first("me", name)))
    if answered:
        marking = net.settle(net.fire(marking, first("opponent", "Snuff")))
    return net.resolve_held(marking)


@pytest.mark.parametrize("theirs", [1, 2])
def test_the_target_removed_in_response_makes_it_fizzle(theirs: int) -> None:
    after = _after(HARVEST, theirs, answered=True)
    assert after["gy:opponent:Bear"] == 1 and not after.get("lifeGained:me") and after["gy:me:Harvest"] == 1
    assert not after.get("stack:me") and not after.get("paid:me:aimed")


def test_unanswered_it_resolves_on_one_of_them() -> None:
    after = _after(HARVEST, 2, answered=False)
    assert after["gy:opponent:Bear"] == 1 and after["bf:opponent:Bear"] == 1 and after["lifeGained:me"] == 2
    assert not after.get("paid:me:aimed")


def test_the_creature_sacrificed_for_it_is_not_its_target() -> None:
    after = _after(BARGAIN, 1, answered=False, mine=1)
    assert after["gy:me:Bear"] == 1 and after["gy:opponent:Bear"] == 1 and after["lifeGained:me"] == 2
