"""What a trigger untaps (rules as compiled): itself, everything its controller has, a target."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "triggered_untap_ir.json").read_text(encoding="utf-8"))["cards"]
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def position(*mine: str, **places: float) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([*(CARDS[n] for n in mine for _ in range(4)), *[FOREST] * 12], [FOREST] * 20)
    marking = initial_marking(net, active="me", step="main1", life=20) | {"mana:me": 6, "mana:me:G": 6}
    return net, {**marking, **{k.replace("__", ":").replace("_", " "): v for k, v in places.items()}}


def cast(net: PetriNet, marking: dict[str, float], card: str) -> dict[str, float]:
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.card == card)
    return net.settle(net.fire(marking, move))


def answers(net: PetriNet, marking: dict[str, float], card: str) -> list[dict[str, float]]:
    """Every way the open trigger of `card` may resolve (the marking itself when it is done already)."""
    moves = [t for t in net.enabled_transitions(marking) if t.kind == "trigger" and t.card == card]
    return [net.settle(net.fire(marking, t)) for t in moves] or [marking]


def test_a_green_spell_untaps_the_sentinel() -> None:
    net, marking = position("Nettle Sentinel", "Llanowar Elves", hand__me=1, hand__me__Llanowar_Elves=1,
                            tapped__me__Nettle_Sentinel=1, creatures__me=1, perms__me=1)
    ends = answers(net, cast(net, marking, "Llanowar Elves"), "Nettle Sentinel")
    assert any(m.get("bf:me:Nettle Sentinel") == 1 and not m.get("tapped:me:Nettle Sentinel") for m in ends)


def test_a_colourless_spell_does_not() -> None:
    net, marking = position("Nettle Sentinel", "Sol Ring", hand__me=1, hand__me__Sol_Ring=1,
                            tapped__me__Nettle_Sentinel=1, creatures__me=1, perms__me=1)
    ends = answers(net, cast(net, marking, "Sol Ring"), "Nettle Sentinel")
    assert all(m.get("tapped:me:Nettle Sentinel") == 1 for m in ends)


def test_a_land_untaps_the_hierophant_and_an_untapped_one_stays() -> None:
    for zone in ("tapped", "bf"):
        net, marking = position("Stone-Seeder Hierophant", hand__me=1, hand__me__Forest=1, landDrop__me=1, creatures__me=1, perms__me=1)
        marking[f"{zone}:me:Stone-Seeder Hierophant"] = 1
        move = next(t for t in net.enabled_transitions(marking) if t.kind == "land")
        after = net.settle(net.fire(marking, move))  # forced: it resolves by itself
        assert after.get("bf:me:Stone-Seeder Hierophant") == 1 and not after.get("tapped:me:Stone-Seeder Hierophant")
        assert not any(v for p, v in after.items() if p.startswith("trig:me:Stone-Seeder"))


def test_every_nonland_permanent_untaps() -> None:
    net, marking = position("Paradox Engine", "Sol Ring", "Llanowar Elves", hand__me=1, hand__me__Llanowar_Elves=1,
                            bf__me__Paradox_Engine=1, tapped__me__Sol_Ring=2, tapped__me__Llanowar_Elves=1,
                            tapped__me__Forest=1, artifacts__me=3, creatures__me=1, perms__me=5)
    after = cast(net, marking, "Llanowar Elves")
    assert after["bf:me:Sol Ring"] == 2 and not after.get("tapped:me:Sol Ring")
    assert after["bf:me:Llanowar Elves"] == 1 and after["tapped:me:Forest"] == 1


def test_entering_untaps_up_to_five_lands() -> None:
    net, marking = position("Peregrine Drake", hand__me=1, hand__me__Peregrine_Drake=1, tapped__me__Forest=6, perms__me=6, lands__me=6)
    marking |= {"mana:me:U": 6}
    after = cast(net, marking, "Peregrine Drake")
    while (move := next((t for t in net.enabled_transitions(after) if t.id == "untapLand:me:Forest"), None)) is not None:
        after = net.settle(net.fire(after, move))
    assert after["bf:me:Forest"] == 5 and after["tapped:me:Forest"] == 1 and after["new:me:Peregrine Drake"] == 1


def test_entering_untaps_a_target() -> None:
    net, marking = position("Corridor Monitor", "Sol Ring", hand__me=1, hand__me__Corridor_Monitor=1, tapped__me__Sol_Ring=1,
                            tapped__me__Forest=1, artifacts__me=1, perms__me=2)
    marking |= {"mana:me:U": 6}
    ends = answers(net, cast(net, marking, "Corridor Monitor"), "Corridor Monitor")
    assert any(m.get("bf:me:Sol Ring") == 1 for m in ends) and all(m["tapped:me:Forest"] == 1 for m in ends)


def test_only_a_cast_untaps_when_the_card_asks_for_it() -> None:
    net, _ = position("Zacama, Primal Calamity")
    fed = [t for t in net.transitions.values() if any(p == "trig:me:Zacama, Primal Calamity:0" or p.startswith("trig:me:Zacama")
                                                      for p, _ in t.outputs)]
    assert fed and all(t.kind == "cast" for t in fed)
