"""A permanent that triggers when it is targeted, a repeated process, a card discarded to enter (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "targeted_ir.json").read_text(encoding="utf-8"))["cards"]
ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
MILLS = "trig:me:Cephalid Illusionist:0"
SHIELD = "act:me:Nomads en-Kor:0@Cephalid Illusionist:targeted:mine"


def the_net(*mine: str, theirs: tuple[str, ...] = ()) -> PetriNet:
    return build_petri_net([CARDS[n] for n in mine for _ in range(4)] + [ISLAND] * 12,
                           [CARDS[n] for n in theirs for _ in range(4)] + [ISLAND] * 20)


def the_marking(net: PetriNet, active: str = "me", **places: float) -> dict[str, float]:
    marking = initial_marking(net, active=active, step="main1", life=20)
    for name, count in places.items():
        side, zone, card = name.split("__")
        card = card.replace("_", " ")
        marking[f"{zone}:{side}:{card}"] = count
        totals = [zone] if zone in {"hand", "gy"} else \
            ["perms", "creatures" if "Creature" in CARDS[card]["typeLine"] else "artifacts"]
        for total in totals:
            marking[f"{total}:{side}"] = marking.get(f"{total}:{side}", 0) + count
    for side in ("me", "opponent"):
        marking.update({f"mana:{side}": 5, f"mana:{side}:R": 3, f"mana:{side}:U": 2})
    return marking


def moves(net: PetriNet, marking: dict[str, float], card: str) -> set[str]:
    return {t.id for t in net.enabled_transitions(marking) if t.card == card}


def test_each_ability_that_targets_it_mills() -> None:
    net = the_net("Cephalid Illusionist", "Nomads en-Kor")
    marking = the_marking(net, me__bf__Cephalid_Illusionist=1)
    marking |= {"bf:me:Nomads en-Kor": 1, "creatures:me": 2, "perms:me": 2}
    for milled in (3, 6, 9):  # {0}, as often as wanted
        marking = net.settle(net.fire(marking, SHIELD))
        assert marking["gy:me"] == milled
    alone = {k: v for k, v in marking.items() if k != "bf:me:Cephalid Illusionist"}
    assert SHIELD not in moves(net, alone, "Nomads en-Kor")


def test_an_equipment_targets_the_creature_it_goes_to_or_stays_on() -> None:
    net = the_net("Cephalid Illusionist", "Shuko")
    marking = the_marking(net, me__bf__Cephalid_Illusionist=1, me__bf__Shuko=1) | {"loose:me:Shuko": 1}
    marking = net.settle(net.fire(marking, "equip:me:Shuko"))
    marking = net.settle(net.fire(marking, "attach:me:Shuko:loose>Cephalid Illusionist"))
    assert marking["gy:me"] == 3
    marking = net.settle(net.fire(marking, "equip:me:Shuko"))
    marking = net.settle(net.fire(marking, "attach:me:Shuko:stays>Cephalid Illusionist"))
    assert marking["gy:me"] == 6


def test_a_spell_of_either_player_targets_it() -> None:
    net = the_net("Cephalid Illusionist", "Lightning Bolt", theirs=("Lightning Bolt",))
    for side in ("me", "opponent"):
        aimed = [t for t in net.transitions.values() if t.kind == "cast" and t.side == side and t.card == "Lightning Bolt"]
        assert {any(p == MILLS for p, _ in t.outputs) for t in aimed if t.provenance.get("target") == "Cephalid Illusionist"} == {True}
        assert not any(p == MILLS for t in aimed if t.provenance.get("target") != "Cephalid Illusionist" for p, _ in t.outputs)


def test_only_the_first_time_each_turn_and_only_by_its_controller() -> None:
    net = the_net("Heartfire Hero", "Nomads en-Kor", theirs=("Lightning Bolt",))
    marking = the_marking(net, me__bf__Heartfire_Hero=1) | {"bf:me:Nomads en-Kor": 1, "creatures:me": 2, "perms:me": 2}
    for _ in range(2):
        marking = net.settle(net.fire(marking, "act:me:Nomads en-Kor:0@Heartfire Hero:targeted:mine"))
        assert marking["boost:me:Heartfire Hero"] == 1
    trigger = next(p for p in net.places if p.startswith("trig:me:Heartfire Hero:") and any(
        p in {q for q, _ in t.outputs} for t in net.transitions.values() if t.card == "Nomads en-Kor"))
    assert not any(p == trigger for t in net.transitions.values() if t.side == "opponent" for p, _ in t.outputs)


def test_the_first_time_comes_back_with_the_next_turn() -> None:
    net = the_net("Heartfire Hero", "Nomads en-Kor")
    [once] = [p for p in net.places if p.startswith("targetedOnce:")]
    assert any(once in t.resets for t in net.transitions.values() if t.kind == "pass")


def test_a_repeated_process_is_done_once_then_asks() -> None:
    net = the_net("Grindstone")
    marking = the_marking(net, me__bf__Grindstone=1)
    after = net.settle(net.fire(marking, "act:me:Grindstone:0"))
    assert after["gy:opponent"] == 2 and after["tapped:me:Grindstone"] == 1
    assert net.settle(net.fire(marking, "act:me:Grindstone:0^self"))["gy:me"] == 2
    assert after["againReq:me:Grindstone:0:opponent"] == 1 and "repeatProcess" not in net.unclassified


def test_a_land_is_discarded_or_the_permanent_never_enters() -> None:
    net = the_net("Mox Diamond", "Lightning Bolt")
    hand = the_marking(net, me__hand__Mox_Diamond=1, me__hand__Lightning_Bolt=1)
    assert moves(net, hand, "Mox Diamond") == {"cast:me:Mox Diamond+discard:none"}  # no land in hand
    after = net.fire(hand, "cast:me:Mox Diamond+discard:none")
    assert after["gy:me:Mox Diamond"] == 1 and not after.get("bf:me:Mox Diamond") and not after.get("artifacts:me")
    hand |= {"hand:me:Island": 1, "hand:me": 3}
    after = net.fire(hand, "cast:me:Mox Diamond+discard:Island")
    assert after["bf:me:Mox Diamond"] == after["gy:me"] == after["hand:me"] == 1 and not after.get("hand:me:Island")


def test_a_countered_spell_discards_no_land() -> None:
    from deepdeck_examples.effect_graph.turn_tree import TurnTree

    net = the_net("Mox Diamond")
    tree = TurnTree.__new__(TurnTree)
    tree.coupes = {}
    cost, effect = tree.coupe(net.transitions["cast:me:Mox Diamond+discard:Island"])
    assert [p for p, _ in cost.inputs if p.startswith("hand:")] == ["hand:me:Mox Diamond", "hand:me"]
    assert [p for p, _ in effect.inputs] == ["hand:me", "hand:me:Island"]
