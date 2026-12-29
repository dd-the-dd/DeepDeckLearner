"""What a permanent has or forbids "as long as ..." (rules as compiled): its size, a keyword, the other player's spells."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "static_conditions_ir.json").read_text(encoding="utf-8"))["cards"]
CARDS |= {n: {"name": n, "typeLine": f"Basic Land — {n}", "manaCost": "", "rules": []} for n in ("Forest", "Island", "Mountain")}


def built(mine: list[str], theirs: list[str]) -> PetriNet:
    return build_petri_net([CARDS[n] for n in [*mine, "Forest"] for _ in range(4)], [CARDS[n] for n in [*theirs, "Mountain"] for _ in range(4)])


def settled(net: PetriNet, active: str = "me", step: str = "main1", **places: float) -> dict[str, float]:
    marking = initial_marking(net, active=active, step=step, life=20)
    return net.settle(marking | {k.replace("__", ":").replace("_", " "): v for k, v in places.items()})


def test_the_reclaimer_grows_with_the_third_land_in_the_graveyard_and_shrinks_without() -> None:
    net = built(["Elvish Reclaimer"], [])
    there = {"bf__me__Elvish_Reclaimer": 1, "creatures__me": 1, "perms__me": 1}
    two = settled(net, gy__me=2, gy__me__Forest=2, **there)
    three = settled(net, gy__me=3, gy__me__Forest=3, **there)
    assert not two.get("tough:me:Elvish Reclaimer") and three["tough:me:Elvish Reclaimer"] == three["boost:me:Elvish Reclaimer"] == 2
    assert not net.settle(three | {"gy:me": 0, "gy:me:Forest": 0}).get("tough:me:Elvish Reclaimer")
    other = settled(net, gy__me=3, gy__me__Elvish_Reclaimer=3, **there)  # three cards, no land
    assert not other.get("tough:me:Elvish Reclaimer")


def test_two_copies_have_the_bonus_once_each() -> None:
    net = built(["Wild Nacatl"], [])
    after = settled(net, bf__me__Wild_Nacatl=2, creatures__me=2, perms__me=3, lands__me=1, bf__me__Mountain=1)
    assert after.get("tough:me:Wild Nacatl", 0) == 0  # (no Mountain in my list: nothing of mine is one)
    net = built(["Wild Nacatl", "Mountain"], [])
    after = settled(net, bf__me__Wild_Nacatl=2, creatures__me=2, perms__me=3, lands__me=1, bf__me__Mountain=1)
    assert after["tough:me:Wild Nacatl"] == after["boost:me:Wild Nacatl"] == 1


@pytest.mark.parametrize(("life", "hasty"), [(10, True), (11, False)])
def test_bloodghast_has_haste_while_the_opponent_is_at_ten(life: int, hasty: bool) -> None:
    net = built(["Bloodghast"], [])
    after = settled(net, new__me__Bloodghast=1, creatures__me=1, perms__me=1, startLife__opponent=life)
    kind = next(k for p, v in after.items() if v and p.startswith("new:me:Bloodghast") for k in [p.split(":", 2)[2]])
    assert ("haste" in net.kinds[("me", kind)]["keywords"]) == hasty


def test_what_the_opponent_has_counts_for_them_alone() -> None:
    net = built(["Tide Shaper", "Island"], ["Island"])
    there = {"bf__me__Tide_Shaper": 1, "creatures__me": 1, "perms__me": 2, "lands__me": 1}
    assert not settled(net, bf__me__Island=1, **there).get("tough:me:Tide Shaper")
    assert settled(net, bf__opponent__Island=1, lands__opponent=1, perms__opponent=1, **there)["tough:me:Tide Shaper"] == 1


@pytest.mark.parametrize("active", ["me", "opponent"])
def test_the_abolisher_stops_the_opponent_on_its_controller_s_turn_alone(active: str) -> None:
    net = built(["Grand Abolisher"], ["Lightning Bolt"])
    marking = initial_marking(net, active=active, step="main1", life=20)
    marking |= {"hand:me": 1, "hand:me:Grand Abolisher": 1, "mana:me": 2, "mana:me:W": 2, "hand:opponent": 1,
                "hand:opponent:Lightning Bolt": 1, "mana:opponent": 1, "mana:opponent:R": 1}
    if active == "me":
        marking = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.card == "Grand Abolisher")))
    else:  # it is there already
        marking |= {"bf:me:Grand Abolisher": 1, "static:me:Grand Abolisher:0": 1, "creatures:me": 1, "perms:me": 1}
        marking = net.settle(marking)
    assert any(t.card == "Lightning Bolt" for t in net.enabled_transitions(marking)) == (active == "opponent")


def test_a_condition_the_net_does_not_read_is_reported() -> None:
    assert not built(["Trinisphere"], []).unclassified["staticCondition:not"]  # (its untapped copies are counted)
    assert built(["Fireblade Charger"], []).unclassified["staticCondition:objectMatchesFilter"] == 1
    assert not any(k.startswith("staticCondition") for k in built(["Elvish Reclaimer", "Bloodghast"], ["Grand Abolisher"]).unclassified)
