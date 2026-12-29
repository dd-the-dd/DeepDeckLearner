"""Casts from the graveyard: flashback an effect gives, and a flashback that sacrifices several (rules as compiled)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet
from deepdeck_examples.net_adversary import _given_up, _plan_offers

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "graveyard_cast_ir.json").read_text(encoding="utf-8"))["cards"]
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
RETURN = "cast:me:Dread Return@flashback:Griselbrand"


def the_net(*mine: str) -> PetriNet:
    return build_petri_net([CARDS[n] for n in mine for _ in range(4)] + [MOUNTAIN] * 8, [MOUNTAIN] * 20)


def the_marking(net: PetriNet, mana: float = 9, step: str = "main1", **places: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step=step, life=20)
    for name, count in places.items():
        zone, card = name.split("__")
        whole = zone if zone in {"hand", "gy"} else "perms"
        marking[f"{zone}:me:{card.replace('_', ' ')}"] = count
        for total in (whole, *(["creatures"] if whole == "perms" else [])):
            marking[f"{total}:me"] = marking.get(f"{total}:me", 0) + count
    marking.update({"mana:me": mana, "mana:me:U": min(mana, 4), "mana:me:R": max(0, mana - 4)})
    return marking


def moves(net: PetriNet, marking: dict[str, float], *kinds: str) -> set[str]:
    return {t.id for t in net.enabled_transitions(marking) if t.kind in (kinds or ("cast",))}


def test_the_card_named_gains_flashback() -> None:
    net = the_net("Snapcaster Mage", "Lightning Bolt", "Lava Spike")
    marking = the_marking(net, hand__Snapcaster_Mage=1, gy__Lightning_Bolt=1, gy__Lava_Spike=1)
    assert moves(net, marking) == {"cast:me:Snapcaster Mage>Lightning Bolt", "cast:me:Snapcaster Mage>Lava Spike"}
    marking = net.settle(net.fire(marking, "cast:me:Snapcaster Mage>Lightning Bolt"))
    casts = moves(net, marking)
    assert "cast:me:Lightning Bolt@flashback:granted" in casts and not any("Lava Spike" in c for c in casts)
    after = net.settle(net.fire(marking, "cast:me:Lightning Bolt@flashback:granted"))
    assert after["lifeLost:opponent"] == 3 and after["exile:me"] == 1 and not after.get("gy:me:Lightning Bolt")
    assert not any("flashback" in c for c in moves(net, after))


def test_the_flashback_given_costs_the_card_and_ends_with_the_turn() -> None:
    net = the_net("Snapcaster Mage", "Lightning Bolt")
    marking = the_marking(net, step="cleanup", gy__Lightning_Bolt=1) | {"flash:me:Lightning Bolt": 1}
    assert not net.fire(marking, "pass:me:cleanup").get("flash:me:Lightning Bolt")
    poor = the_marking(net, mana=4, gy__Lightning_Bolt=1) | {"flash:me:Lightning Bolt": 1}
    assert not moves(net, poor)  # four blue mana, no red


def test_no_card_to_name_the_creature_is_cast_all_the_same() -> None:
    net = the_net("Snapcaster Mage", "Lightning Bolt")
    assert moves(net, the_marking(net, hand__Snapcaster_Mage=1)) == {"cast:me:Snapcaster Mage"}


def test_every_card_of_the_graveyard_gains_flashback() -> None:
    net = the_net("Past in Flames", "Lightning Bolt", "Lava Spike")
    marking = the_marking(net, hand__Past_in_Flames=1, gy__Lightning_Bolt=1, gy__Lava_Spike=2)
    marking = net.settle(net.fire(marking, "cast:me:Past in Flames"))
    assert (marking["flash:me:Lightning Bolt"], marking["flash:me:Lava Spike"]) == (1, 2)
    assert not marking.get("flash:me:Past in Flames")  # in the graveyard only once it has resolved
    assert {"cast:me:Lightning Bolt@flashback:granted", "cast:me:Lava Spike@flashback:granted"} <= moves(net, marking)


def test_three_creatures_are_given_up_before_the_cast() -> None:
    net = the_net("Dread Return", "Griselbrand", "Narcomoeba", "Blood Artist")
    marking = the_marking(net, mana=0, gy__Dread_Return=1, gy__Griselbrand=1, bf__Narcomoeba=2, new__Blood_Artist=1)
    given = ["offer:me:Dread Return:Narcomoeba", "offer:me:Dread Return:Narcomoeba", "offer:me:Dread Return:Blood Artist@new"]
    for move in given:
        assert moves(net, marking, "offer", "cast") == {move}  # nothing else until it is paid; the one that watches is last
        marking = net.fire(marking, move)
    assert marking["trig:me:Blood Artist:0"] == 3
    assert moves(net, marking, "offer", "cast") == {RETURN}  # none of the creatures just sacrificed
    after = net.settle(net.fire(marking, RETURN))
    assert after["new:me:Griselbrand"] == after["creatures:me"] == after["exile:me"] == 1
    assert after["gy:me"] == 3 and not after.get("offered:me:Dread Return")


def test_no_sacrifice_without_three_creatures_a_target_and_the_time() -> None:
    net = the_net("Dread Return", "Griselbrand", "Narcomoeba", "Blood Artist")
    full = dict(gy__Dread_Return=1.0, gy__Griselbrand=1.0, bf__Narcomoeba=3.0)
    assert moves(net, the_marking(net, 0, **full), "offer")
    for change in ({"bf__Narcomoeba": 2.0}, {"gy__Griselbrand": 0.0}, {"gy__Dread_Return": 0.0}):
        assert not moves(net, the_marking(net, 0, **(full | change)), "offer")
    assert not moves(net, the_marking(net, 0, "upkeep", **full), "offer")


def test_the_agent_names_the_creatures_the_plan_gives_up() -> None:
    net = the_net("Dread Return", "Griselbrand", "Narcomoeba", "Blood Artist")
    steps: list[Any] = [SimpleNamespace(transition=t, times=n) for t, n in (
        ("offer:me:Dread Return:Narcomoeba", 2), ("offer:me:Dread Return:Blood Artist", 1), (RETURN, 1))]
    assert sum(_plan_offers(net, steps, steps[2]).values()) == 3 and len(_plan_offers(net, steps, steps[2])) == 2
    assert _plan_offers(net, steps, None) == Counter()
    option: Any = SimpleNamespace(raw={"targets": {f"flashbackCost{i}": {"kind": "permanent", "instanceId": f"c{i}"}
                                                   for i in range(3)}})
    assert _given_up(option, set()) == {"c0", "c1", "c2"}
