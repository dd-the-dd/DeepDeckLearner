"""Permanents that stay tapped, and cards that are not drawn, while a static says so (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "untap_draw_locks_ir.json").read_text(encoding="utf-8"))["cards"]
ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}
GIANT = {**BEAR, "name": "Giant", "power": "3", "toughness": "3"}
SIDES = ["me", "opponent"]


def across(side: str) -> str:
    return "opponent" if side == "me" else "me"


def table(lock: str, keeper: str, *others: dict[str, Any], copies: int = 1, zone: str = "bf") -> tuple[PetriNet, dict[str, float]]:
    """`lock` in play under `keeper`, at the end of a turn of `me`'s; both decks hold the other cards."""
    decks = {q: [c for c in (*others, ISLAND, FOREST) for _ in range(4)] for q in SIDES}
    decks[keeper] += [CARDS[lock]] * 4
    net = build_petri_net(decks["me"], decks["opponent"])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for q in SIDES:
        marking.update({f"lib:{q}:Island": 53})
    marking[f"{zone}:{keeper}:{lock}"] = copies
    for place, weight in net.cards[f"{keeper}:{lock}"]["presence"]:
        marking[place] = marking.get(place, 0) + copies * weight.value(marking)
    return net, marking


def next_untap(net: PetriNet, marking: dict[str, float], side: str, **tapped: int) -> dict[str, float]:
    """The position after the untap step of `side`, these cards of `side`'s tapped before it."""
    m = {p: n for p, n in marking.items() if not p.startswith(("phase:", "window:"))}
    m |= {f"tapped:{side}:{c.replace('_', ' ')}": n for c, n in tapped.items()}
    m[f"phase:{across(side)}:cleanup"] = 1
    [step] = [t for t in net.enabled_transitions(m) if t.kind == "pass"]
    return dict(net.settle(net.fire(m, step)))


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("keeper", SIDES)
def test_what_a_static_names_stays_tapped(keeper: str, side: str) -> None:
    for lock, stays, untaps in (("Choke", "Island", "Forest"), ("Back to Basics", "Underground Sea", "Island"), ("Meekstone", "Giant", "Bear")):
        net, marking = table(lock, keeper, CARDS["Underground Sea"], BEAR, GIANT)
        held = {stays.replace(" ", "_"): 2, untaps: 2}
        after = next_untap(net, marking, side, **held)
        assert after[f"tapped:{side}:{stays}"] == 2 and not after.get(f"bf:{side}:{stays}"), lock
        assert after[f"bf:{side}:{untaps}"] == 2 and not after.get(f"tapped:{side}:{untaps}"), lock
        gone = {p: n for p, n in marking.items() if p != f"bf:{keeper}:{lock}"}
        assert next_untap(net, gone, side, **held)[f"bf:{side}:{stays}"] == 2
        assert not any(p.startswith("prohibition:") for p in net.unclassified)


@pytest.mark.parametrize("side", SIDES)
def test_one_land_untaps_and_its_controller_chooses_it(side: str) -> None:
    for copies in (1, 2):
        net, marking = table("Winter Orb", "me", BEAR, copies=copies)
        after = next_untap(net, marking, side, Island=2, Forest=1, Bear=1)
        assert after[f"bf:{side}:Bear"] == 1 and not after.get(f"bf:{side}:Island") and after[f"untapOwed:{side}:Winter Orb"] == 1
        choices = net.enabled_transitions(after)
        assert {t.id.rsplit(":", 1)[1] for t in choices} == {"Island", "Forest"} and {t.side for t in choices} == {side}
        done = net.settle(net.fire(after, f"untapOwed:{side}:Winter Orb:Island"))
        assert done[f"bf:{side}:Island"] == 1 and done[f"tapped:{side}:Island"] == 1 and done[f"tapped:{side}:Forest"] == 1
        assert any(t.kind == "pass" for t in net.enabled_transitions(done))
    # no land is tapped: nothing to choose
    assert not next_untap(net, marking, side, Bear=1).get(f"untapOwed:{side}:Winter Orb")


def test_a_tapped_orb_holds_nothing() -> None:
    net, marking = table("Winter Orb", "opponent", zone="tapped")
    assert next_untap(net, marking, "me", Island=3)["bf:me:Island"] == 3


def draws(net: PetriNet, marking: dict[str, float]) -> dict[str, float]:
    """The position once every card asked for is drawn."""
    m = dict(net.settle(marking))
    while moves := [t for t in net.enabled_transitions(m) if t.kind == "draw"]:
        m = dict(net.settle(net.fire(m, moves[0])))
    return m


def divination(net: PetriNet, marking: dict[str, float], side: str, times: int = 1) -> dict[str, float]:
    """`side` casts Divination (draw two cards) that many times in its main phase."""
    m = {p: n for p, n in marking.items() if not p.startswith(("phase:", "window:"))}
    m |= {f"phase:{side}:main1": 1, f"window:sorcery:{side}": 1, **{f"window:instant:{q}": 1 for q in SIDES}}
    for _ in range(times):
        m |= {f"hand:{side}:Divination": 1, f"hand:{side}": m.get(f"hand:{side}", 0) + 1, f"mana:{side}": 3, f"mana:{side}:U": 3}
        m = dict(net.settle(net.fire(m, f"cast:{side}:Divination")))
        m = draws(net, net.resolve_held(m) if net.waiting(m) else m)
    return m


@pytest.mark.parametrize("side", SIDES)
def test_one_card_each_turn(side: str) -> None:
    for lock, own in (("Narset, Parter of Veils", False), ("Spirit of the Labyrinth", True)):
        for copies in (1, 2):
            net, marking = table(lock, across(side), CARDS["Divination"], copies=copies)
            assert divination(net, marking, side, times=2)[f"hand:{side}"] == 1
        assert divination(net, {p: n for p, n in marking.items() if p != f"bf:{across(side)}:{lock}"}, side)[f"hand:{side}"] == 2
        net, marking = table(lock, side, CARDS["Divination"])
        assert divination(net, marking, side)[f"hand:{side}"] == (1 if own else 2)


@pytest.mark.parametrize("side", SIDES)
def test_each_draw_but_the_first_of_the_draw_step_is_a_treasure(side: str) -> None:
    keeper = across(side)
    net, marking = table("Hullbreacher", keeper, CARDS["Divination"])
    after = divination(net, marking, side)
    assert not after.get(f"hand:{side}") and after[f"bf:{keeper}:Treasure"] == 2
    m = {p: n for p, n in marking.items() if not p.startswith(("phase:", "window:"))} | {f"phase:{side}:upkeep": 1, **{f"window:instant:{q}": 1 for q in SIDES}}
    [step] = [t for t in net.enabled_transitions(m) if t.kind == "pass"]
    assert draws(net, net.fire(m, step))[f"hand:{side}"] == 1
    own = divination(net, marking, keeper)
    assert own[f"hand:{keeper}"] == 2 and not own.get(f"bf:{keeper}:Treasure")


def test_no_card_is_drawn() -> None:
    for side in SIDES:
        net, marking = table("Possessed Portal", "me", CARDS["Divination"])
        assert not divination(net, marking, side).get(f"hand:{side}")


def test_an_empty_library_wins() -> None:
    jace = "Jace, Wielder of Mysteries"
    net, marking = table(jace, "me", CARDS["Divination"])
    empty = {**{p: n for p, n in marking.items() if not p.startswith("lib:me")}, "libOut:me": 53}
    won = divination(net, empty, "me")
    assert won.get("Lost:opponent") and not won.get("Lost:me")
    gone = {p: n for p, n in empty.items() if p != f"bf:me:{jace}"}
    assert divination(net, gone, "me").get("Lost:me")
