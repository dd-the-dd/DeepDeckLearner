"""Ward, and a creature whose opponents discard to target it: the move that targets it pays (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "ward_ir.json").read_text(encoding="utf-8"))["cards"]
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "1", "toughness": "1", "rules": []}
BOLT = "cast:me:Lightning Bolt@{}"


def position(*theirs: str, mana: int, hand: int = 0, mine: str = "Lightning Bolt") -> tuple[PetriNet, dict[str, float]]:
    """My `mine` in hand with `hand` Mountains and red mana, and the opponent's creatures in play."""
    listed = {**CARDS, "Bear": BEAR}
    net = build_petri_net([CARDS[mine], MOUNTAIN] * 10, [listed[n] for n in theirs for _ in range(4)] + [MOUNTAIN] * 12)
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking |= {"mana:me": mana, "mana:me:R": mana, "hand:me": 1 + hand, f"hand:me:{mine}": 1, "hand:me:Mountain": hand}
    marking |= {"creatures:opponent": len(theirs), "perms:opponent": len(theirs), **{f"bf:opponent:{n}": 1 for n in theirs}}
    return net, {p: v for p, v in marking.items() if v}


def ways(net: PetriNet, marking: dict[str, float], target: str) -> list[str]:
    return sorted(t.id for t in net.enabled_transitions(marking) if t.kind == "cast" and t.provenance.get("target") == target)


@pytest.mark.parametrize(("mana", "can"), [(1, False), (4, False), (5, True)])
def test_a_ward_is_paid_with_the_spell(mana: int, can: bool) -> None:
    net, marking = position("Kappa Cannoneer", mana=mana)
    found = ways(net, marking, "Kappa Cannoneer")
    assert bool(found) == can
    if can:
        assert not net.fire(marking, found[0]).get("mana:me")


def test_life_paid_to_target_it_and_the_others_it_protects() -> None:
    net, marking = position("Hexing Squelcher", "Bear", mana=2)
    for target, life in (("Hexing Squelcher", 2), ("Bear", 2)):  # its own ward, and the one it gives
        assert net.fire(marking, ways(net, marking, target)[0]).get("lifeLost:me") == life
    alone = {p: v for p, v in marking.items() if p != "bf:opponent:Hexing Squelcher"}
    assert not net.fire(alone, ways(net, alone, "Bear")[0]).get("lifeLost:me")
    assert "modifier:grantWard" not in net.unclassified


def test_a_card_is_discarded_or_the_spell_is_not_there() -> None:
    net, marking = position("Reality Smasher", mana=1)
    assert not ways(net, marking, "Reality Smasher")  # nothing left to discard: it would be countered
    net, marking = position("Reality Smasher", mana=1, hand=1)
    after = net.settle(net.fire(marking, ways(net, marking, "Reality Smasher")[0]))
    if after.get("discardReq:me"):
        after = net.settle(net.fire(after, "discard:me:Mountain"))
    assert after["gy:me:Mountain"] == 1 and not after.get("hand:me")
    assert "edge:targets:stack" not in net.unclassified


def test_an_ability_does_not_pay_what_only_spells_pay() -> None:
    net, _ = position("Reality Smasher", mana=0, mine="Walking Ballista")
    aimed = [t for t in net.transitions.values() if t.kind == "activate" and t.provenance.get("target") == "Reality Smasher"]
    assert aimed and not [t for t in aimed if "warded" in t.provenance]
    net, _ = position("Kappa Cannoneer", mana=0, mine="Walking Ballista")
    aimed = [t for t in net.transitions.values() if t.kind == "activate" and t.provenance.get("target") == "Kappa Cannoneer"]
    assert aimed and all(t.provenance.get("warded") == "payMana" for t in aimed)


def test_its_controller_pays_nothing() -> None:
    net = build_petri_net([CARDS["Kappa Cannoneer"], CARDS["Lightning Bolt"], MOUNTAIN] * 6, [MOUNTAIN] * 20)
    aimed = [t for t in net.transitions.values() if t.side == "me" and t.provenance.get("target") == "Kappa Cannoneer"]
    assert not [t for t in aimed if "warded" in t.provenance]


def test_mana_and_life_together() -> None:
    net, marking = position("Gisa, the Hellraiser", mana=2)
    assert not ways(net, marking, "Gisa, the Hellraiser")
    net, marking = position("Gisa, the Hellraiser", mana=3)
    after = net.fire(marking, ways(net, marking, "Gisa, the Hellraiser")[0])
    assert after.get("lifeLost:me") == 2 and not after.get("mana:me")


def test_a_payment_the_net_does_not_read_is_never_free() -> None:
    net, marking = position("Vein Ripper", "Bear", mana=9)
    assert net.unclassified["ward:sacrificePermanent"] and not ways(net, marking, "Vein Ripper")
    assert ways(net, marking, "Bear")  # the other creature is still a target


def test_a_ward_given_by_an_aura_or_an_equipment() -> None:
    for name, link, kind, owed in (("Sheltered by Ghosts", "enchants:opponent:Sheltered by Ghosts:opponent:Bear+lifelink", "Bear+lifelink", 2),
                                   ("Paladin's Arms", "carry:opponent:Paladin's Arms:Bear", "Bear", 1)):
        for mana in (owed, owed + 1):
            listed = {**CARDS, "Bear": BEAR}
            net = build_petri_net([CARDS["Lightning Bolt"], MOUNTAIN] * 10, [listed[n] for n in (name, "Bear") for _ in range(4)] + [MOUNTAIN] * 12)
            marking = initial_marking(net, active="me", step="main1", life=20)
            marking |= {"mana:me": mana, "mana:me:R": mana, "hand:me": 1, "hand:me:Lightning Bolt": 1, "creatures:opponent": 1,
                        "perms:opponent": 2, f"bf:opponent:{name}": 1, f"bf:opponent:{kind}": 1, link: 1}
            assert bool(ways(net, marking, kind)) == (mana > owed)
            assert ways(net, marking | {link: 0}, kind)  # worn by nothing: no ward
        assert not any(k.startswith("ward:") for k in net.unclassified)
