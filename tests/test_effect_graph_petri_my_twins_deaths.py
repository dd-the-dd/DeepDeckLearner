"""Combat damage dealt to two creatures of mine of one kind adds up, so one may die that is alive. When
its death may help me, such a death gives me nothing. Invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
THREE = {"kind": "integer", "value": 3}
GAIN = {"kind": "gainLife", "amount": THREE, "player": YOU}
LOSE = {"kind": "loseLife", "amount": THREE, "player": YOU}


def creature(name: str, power: int, toughness: int, *effects: dict[str, Any]) -> dict[str, Any]:
    """With `effects`: when it dies, they happen."""
    rules = [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
              "effects": list(effects)}] if effects else []
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(toughness), "rules": rules}


@pytest.fixture(scope="module")
def net() -> PetriNet:
    mine = [creature("Boon", 1, 2, GAIN), creature("Bane", 1, 2, LOSE), creature("Both", 1, 2, GAIN, LOSE), creature("Plain", 1, 2)]
    return build_petri_net([card for card in mine for _ in range(5)], [creature("Rat", 1, 1)] * 10 + [creature("Ogre", 4, 4)] * 10)


def _fight(net: PetriNet, mine: str, blockers: list[str], attackers: int) -> dict[str, float]:
    """`attackers` of my kind attack; each of `blockers` blocks one (`Rat#help`: joins the block made before)."""
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({f"atk:me:{mine}": attackers, "creatures:me": attackers, "perms:me": attackers,
                    "creatures:opponent": len(blockers), "perms:opponent": len(blockers)})
    for name in blockers:
        place = f"bf:opponent:{name.split('#')[0]}"
        marking[place] = marking.get(place, 0) + 1
    for name in blockers:
        marking = net.settle(net.fire(marking, f"block:me:{mine}:opponent:{name}"))
    for step in ("declareBlockers", "combatDamage"):
        marking = net.settle(net.fire(marking, f"pass:me:{step}"))
    return marking


def test_a_death_that_rests_on_added_damage_gives_me_nothing(net: PetriNet) -> None:
    after = _fight(net, "Boon", ["Rat", "Rat"], 2)
    assert after["creatures:me"] == 1  # still the worse case: one leaves
    assert not after.get("gy:me") and not after.get("lifeGained:me") and not after.get("approxDeath")


def test_a_trigger_that_is_bad_for_me_still_fires(net: PetriNet) -> None:
    assert _fight(net, "Bane", ["Rat", "Rat"], 2).get("lifeLost:me") == 3


def test_a_trigger_both_good_and_bad_says_it_is_approximate(net: PetriNet) -> None:
    assert _fight(net, "Both", ["Rat", "Rat"], 2).get("approxDeath") == 1


@pytest.mark.parametrize(("blockers", "attackers", "dead"), [
    (["Ogre"], 1, 1), (["Ogre", "Ogre"], 2, 2), (["Ogre", "Rat"], 2, 1),  # a strike lethal by itself
    (["Rat", "Rat#help"], 1, 1),  # both strikes are on the only one
])
def test_a_sure_death_sets_off_its_trigger(net: PetriNet, blockers: list[str], attackers: int, dead: int) -> None:
    after = _fight(net, "Boon", blockers, attackers)
    assert after.get("gy:me") == dead and after.get("lifeGained:me") == 3 * dead


def test_a_kind_whose_death_sets_off_nothing_is_as_before(net: PetriNet) -> None:
    assert not any(t.provenance.get("unsure") for t in net.transitions.values() if t.card == "Plain")
