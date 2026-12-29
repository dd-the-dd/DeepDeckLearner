"""Cards put onto the battlefield from my graveyard, from the opponent's, or from none (rules as the Engine compiles them)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "graveyard_ir.json").read_text(encoding="utf-8"))["cards"]
SWAMP = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
BODY = "Griselbrand"


def the_net(*mine: str, theirs: tuple[str, ...] = ()) -> PetriNet:
    return build_petri_net([CARDS[n] for n in mine for _ in range(4)] + [SWAMP] * 8,
                           [CARDS[n] for n in theirs for _ in range(4)] + [SWAMP] * 8)


def the_marking(net: PetriNet, step: str = "main1", **places: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step=step, life=20)
    for name, count in places.items():
        side, zone, card = name.split("__")
        card = card.replace("_", " ")
        marking[f"{zone}:{side}:{card}"] = count
        marking[f"{'perms' if zone in {'bf', 'tapped'} else zone}:{side}"] = \
            marking.get(f"{'perms' if zone in {'bf', 'tapped'} else zone}:{side}", 0) + count
        if zone in {"bf", "tapped"}:
            kind = "creatures" if "Creature" in CARDS[card]["typeLine"] else "artifacts"
            marking[f"{kind}:{side}"] = marking.get(f"{kind}:{side}", 0) + count
    marking.update({"mana:me": 4, "mana:me:B": 2, "mana:me:W": 2})
    return marking


def moves(net: PetriNet, marking: dict[str, float], card: str) -> list[str]:
    return [t.id for t in net.enabled_transitions(marking) if t.card == card]


@pytest.mark.parametrize("spell", ["Reanimate", "Animate Dead"])
def test_a_creature_of_any_graveyard(spell: str) -> None:
    hand = {f"me__hand__{spell.replace(' ', '_')}": 1.0}
    net = the_net(spell, BODY)
    [cast] = moves(net, the_marking(net, **hand, me__gy__Griselbrand=1), spell)
    after = net.settle(net.fire(the_marking(net, **hand, me__gy__Griselbrand=1), cast))
    assert after[f"new:me:{BODY}"] == after["creatures:me"] == 1 and not after.get(f"gy:me:{BODY}")

    net = the_net(spell, theirs=(BODY,))
    [cast] = moves(net, the_marking(net, **hand, opponent__gy__Griselbrand=1), spell)
    after = net.settle(net.fire(the_marking(net, **hand, opponent__gy__Griselbrand=1), cast))
    assert after[f"new:me:stolen:{BODY}"] == after["creatures:me"] == 1 and not after.get("gy:opponent")


def test_the_same_card_in_both_graveyards_is_two_moves() -> None:
    net = the_net("Reanimate", BODY, theirs=(BODY,))
    marking = the_marking(net, me__hand__Reanimate=1, me__gy__Griselbrand=1, opponent__gy__Griselbrand=1)
    left = [net.fire(marking, move) for move in moves(net, marking, "Reanimate")]
    assert sorted((m.get(f"gy:me:{BODY}", 0), m.get(f"gy:opponent:{BODY}", 0)) for m in left) == [(0, 1), (1, 0)]
    assert all(m["lifeLost:me"] == 8 for m in left)


def test_the_aura_needs_a_card_in_a_graveyard_not_a_creature_in_play() -> None:
    net = the_net("Animate Dead", BODY)
    assert not moves(net, the_marking(net, me__hand__Animate_Dead=1), "Animate Dead")
    assert not moves(net, the_marking(net, me__hand__Animate_Dead=1, me__bf__Griselbrand=1), "Animate Dead")


@pytest.mark.parametrize("owner", ["me", "opponent"])
def test_the_creature_is_sacrificed_when_the_aura_leaves(owner: str) -> None:
    net = the_net("Animate Dead", "Disenchant", *([BODY] if owner == "me" else []), theirs=(BODY,) if owner == "opponent" else ())
    marking = the_marking(net, me__hand__Animate_Dead=1, me__hand__Disenchant=1, **{f"{owner}__gy__Griselbrand": 1.0})
    [cast] = moves(net, marking, "Animate Dead")
    marking = net.settle(net.fire(marking, cast))
    assert marking["creatures:me"] == 1
    after = net.settle(net.fire(marking, "cast:me:Disenchant@Animate Dead:mine"))
    assert after[f"gy:{owner}:{BODY}"] == after["gy:me:Animate Dead"] == 1 and not after.get("creatures:me")


def test_the_top_creature_card_of_my_graveyard_until_the_end_step() -> None:
    net = the_net("Shallow Grave", BODY, theirs=(BODY,))
    marking = the_marking(net, step="main2", me__hand__Shallow_Grave=1, me__gy__Griselbrand=1)
    [cast] = moves(net, marking, "Shallow Grave")
    marking = net.settle(net.fire(marking, cast))
    assert marking[f"bf:me:{BODY}"] == 1  # it has haste
    after = net.settle(net.fire(marking, "pass:me:main2"))
    assert not after.get("creatures:me") and after["exile:me"] == 1 and not after.get(f"gy:me:{BODY}")
    theirs = the_marking(net, me__hand__Shallow_Grave=1, opponent__gy__Griselbrand=1)
    assert not any(net.fire(theirs, move).get("creatures:me") for move in moves(net, theirs, "Shallow Grave"))


def test_an_artifact_for_one_of_its_controllers_graveyard() -> None:
    net = the_net("Goblin Welder", "Mox Diamond", "Batterskull", theirs=("Mox Diamond", "Batterskull"))
    ready = {"me__bf__Goblin_Welder": 1.0}
    both = the_marking(net, **ready, me__bf__Mox_Diamond=1, me__gy__Batterskull=1)
    [swap] = moves(net, both, "Goblin Welder")
    after = net.settle(net.fire(both, swap))
    assert after["tapped:me:Goblin Welder"] == after["bf:me:Batterskull"] == after["gy:me:Mox Diamond"] == 1
    assert not after.get("bf:me:Mox Diamond") and after["artifacts:me"] == 1

    theirs = the_marking(net, **ready, opponent__bf__Batterskull=1, opponent__gy__Mox_Diamond=1)
    [swap] = moves(net, theirs, "Goblin Welder")
    after = net.settle(net.fire(theirs, swap))
    assert after["bf:opponent:Mox Diamond"] == after["gy:opponent:Batterskull"] == 1

    for missing in ({"me__bf__Mox_Diamond": 1.0}, {"me__gy__Batterskull": 1.0},
                    {"opponent__bf__Mox_Diamond": 1.0, "me__gy__Batterskull": 1.0}):
        assert not moves(net, the_marking(net, **ready, **missing), "Goblin Welder")
