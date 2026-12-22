"""Combat damage on two creatures of one kind: the opponent's twins damaged by one each both live,
and which of them carries earlier damage is not mine to choose. Invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking


def creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": str(power), "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "keyword": keyword} for keyword in keywords]}


RAT, OGRE, BEAR = creature("Rat", 1, 1), creature("Ogre", 4, 4), creature("Bear", 2, 2)
TWICE = creature("Twice", 2, 2, "doubleStrike")


@pytest.fixture(scope="module")
def net() -> PetriNet:
    return build_petri_net([RAT] * 5 + [OGRE] * 5 + [TWICE] * 5 + [BEAR] * 5, [BEAR] * 20)


def _combat(net: PetriNet, blocks: list[str], attacker: str = "me", **zones: float) -> dict[str, float]:
    """The combat's damage once `blocks` are declared; `zones`: `attackers__Rat=2`, `blockers__Bear=2`, `hurt=1`."""
    defender = "opponent" if attacker == "me" else "me"
    marking = initial_marking(net, active=attacker, step="declareBlockers")
    for name, count in zones.items():
        role, _, kind = name.partition("__")
        side = attacker if role == "attackers" else defender
        if role == "hurt":
            marking["dmg:opponent:Bear"] = count
            continue
        marking[f"{'atk' if role == 'attackers' else 'bf'}:{side}:{kind}"] = count
        for total in (f"creatures:{side}", f"perms:{side}"):
            marking[total] = marking.get(total, 0) + count
    for block in blocks:
        marking = net.settle(net.fire(marking, f"block:{attacker}:{block}"))
    for step in ("declareBlockers", "declareBlockers#firstStrike", "firstStrikeDamage", "combatDamage"):
        t = net.transitions.get(f"pass:{attacker}:{step}")
        if t is not None and net.enabled(marking, t):
            marking = net.settle(net.fire(marking, t.id))
    return marking


def _dead(marking: dict[str, float], side: str = "opponent") -> float:
    return marking.get(f"gy:{side}:Bear", 0)


def test_twins_damaged_by_one_each_live(net: PetriNet) -> None:
    after = _combat(net, ["Rat:opponent:Bear"] * 2, attackers__Rat=2, blockers__Bear=2)
    assert _dead(after) == 0 and after.get("dmg:opponent:Bear", 0) == 0


def test_a_lethal_strike_kills_one_and_its_excess_no_twin(net: PetriNet) -> None:
    blocks = ["Ogre:opponent:Bear", "Rat:opponent:Bear"]
    assert _dead(_combat(net, blocks, attackers__Ogre=1, attackers__Rat=1, blockers__Bear=2)) == 1
    assert _dead(_combat(net, blocks[:1] * 2, attackers__Ogre=2, blockers__Bear=2)) == 2


def test_a_double_striker_kills_only_the_creature_it_fights(net: PetriNet) -> None:
    after = _combat(net, ["Twice:opponent:Bear", "Rat:opponent:Bear"], attackers__Twice=1, attackers__Rat=1, blockers__Bear=2)
    assert _dead(after) == 1


def test_one_strike_on_two_blockers_is_on_one_of_them(net: PetriNet) -> None:
    after = _combat(net, ["Rat:opponent:Bear", "Rat:opponent:Bear#help"], attackers__Rat=1, blockers__Bear=2)
    assert _dead(after) == 0 and after["dmg:opponent:Bear"] == 1
    # one of them had damage already: it may be the other
    after = _combat(net, ["Rat:opponent:Bear"] * 2, attackers__Rat=2, blockers__Bear=2, hurt=1)
    assert _dead(after) == 0 and not after.get("dmg:opponent:Bear")


def test_a_damaged_twin_may_stay_out_of_the_fight(net: PetriNet) -> None:
    block = ["Rat:opponent:Bear"]
    assert _dead(_combat(net, block, attackers__Rat=1, blockers__Bear=2, hurt=1)) == 0
    assert _dead(_combat(net, block, attackers__Rat=1, blockers__Bear=1, hurt=1)) == 1  # it is the only one


def test_attacking_twins_of_the_opponent_blocked_by_one_each_live(net: PetriNet) -> None:
    after = _combat(net, ["Bear:me:Rat"] * 2, attacker="opponent", attackers__Bear=2, blockers__Rat=2)
    assert _dead(after) == 0
    # two blockers on the only attacker: their damage is on one creature
    joined = ["Bear:me:Rat", "Bear:me:Rat#help"]
    assert _dead(_combat(net, joined, attacker="opponent", attackers__Bear=1, blockers__Rat=2)) == 1


def test_my_own_twins_keep_the_reading_that_is_worse_for_me(net: PetriNet) -> None:
    after = _combat(net, ["Bear:opponent:Bear"] * 2, attackers__Bear=2, blockers__Bear=2)
    assert _dead(after, "me") == 2 and _dead(after) == 2
