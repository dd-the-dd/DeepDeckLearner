"""Protection against a target, annihilator, and an indestructible token (rules as compiled)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "protection_annihilator_ir.json").read_text(encoding="utf-8"))["cards"]
PLAINS = {"name": "Plains", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}
EMRAKUL = "Emrakul, the Aeons Torn"


def built(mine: list[str], theirs: list[str]) -> PetriNet:
    return build_petri_net([*(CARDS[n] for n in mine for _ in range(4)), *[BEAR] * 4, *[PLAINS] * 12],
                           [*(CARDS[n] for n in theirs for _ in range(4)), *[BEAR] * 4, *[PLAINS] * 12])


def aims(net: PetriNet, card: str, target: str, side: str = "me") -> bool:
    """Whether `side`'s `card` has a move that takes the other player's `target`."""
    foe = "opponent" if side == "me" else "me"
    return any(t.side == side and t.card == card and t.provenance.get("target") == target
               and any(p.split(":", 2)[1:] == [foe, target] for p, _ in t.inputs) for t in net.transitions.values())


@pytest.mark.parametrize("side", ["me", "opponent"])
@pytest.mark.parametrize(("source", "target", "can"), [
    ("Swords to Plowshares", EMRAKUL, False),  # protection from coloured spells
    ("Scour from Existence", EMRAKUL, True),  # a colourless one
    ("Karakas", EMRAKUL, True),  # an ability
    ("Swords to Plowshares", "Progenitus", False),
    ("Scour from Existence", "Progenitus", False),  # from everything
    ("Karakas", "Progenitus", False),
    ("Swords to Plowshares", "Black Knight", False),  # from white
    ("Assassin's Trophy", "Black Knight", True),
])
def test_what_a_protected_creature_is_a_target_of(source: str, target: str, can: bool, side: str) -> None:
    net = built([source], [target]) if side == "me" else built([target], [source])
    assert aims(net, source, target, side) == can and (source == "Karakas" or aims(net, source, "Bear", side))


def test_an_effect_that_does_not_target_takes_it_all_the_same() -> None:
    net = built(["Time Wipe", "Black Knight"], ["Black Knight", EMRAKUL])
    # "return a creature you control to its owner's hand" chooses as it resolves, from white or not
    assert any(t.card == "Time Wipe" and t.provenance.get("target") == "Black Knight" for t in net.transitions.values())
    net = built(["Wrath of God", "Innocent Blood"], ["Black Knight", EMRAKUL])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking |= {"hand:me": 1, "hand:me:Wrath of God": 1, "mana:me": 4, "mana:me:W": 4, "creatures:opponent": 2, "perms:opponent": 2,
                "bf:opponent:Black Knight": 1, f"bf:opponent:{EMRAKUL}": 1}
    after = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.card == "Wrath of God")))
    assert not after.get("creatures:opponent")


def test_marit_lage_is_exiled_and_not_destroyed() -> None:
    mine = built(["Swords to Plowshares", "Assassin's Trophy"], ["Dark Depths"])
    theirs = built(["Dark Depths"], ["Swords to Plowshares", "Assassin's Trophy"])
    for net, side in ((mine, "me"), (theirs, "opponent")):
        assert aims(net, "Swords to Plowshares", "Marit Lage", side) and not aims(net, "Assassin's Trophy", "Marit Lage", side)


def test_marit_lage_outlives_a_sweep_that_destroys() -> None:
    net = built(["Wrath of God"], ["Dark Depths"])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking |= {"hand:me": 1, "hand:me:Wrath of God": 1, "mana:me": 4, "mana:me:W": 4, "creatures:opponent": 2, "perms:opponent": 2,
                "bf:opponent:Marit Lage": 1, "bf:opponent:Bear": 1}
    after = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.card == "Wrath of God")))
    assert after["bf:opponent:Marit Lage"] == 1 and not after.get("bf:opponent:Bear") and after["creatures:opponent"] == 1


def test_the_opponent_s_emrakul_takes_mine() -> None:
    net = built(["Black Knight"], [EMRAKUL])
    marking = initial_marking(net, active="opponent", step="declareAttackers", life=20)
    marking |= {f"bf:opponent:{EMRAKUL}": 1, "creatures:opponent": 1, "perms:opponent": 1, "attacks:opponent": 1,
                "bf:me:Plains": 7, "lands:me": 7, "perms:me": 7}
    marking = net.settle(net.fire(marking, f"attack:opponent:{EMRAKUL}"))
    for _ in range(6):
        moves = net.enabled_transitions(marking)
        assert all(t.kind in {"sacrifice", "attack"} for t in moves)
        marking = net.settle(net.fire(marking, next(t for t in moves if t.kind == "sacrifice")))
    assert marking["bf:me:Plains"] == marking["perms:me"] == 1 and marking["gy:me:Plains"] == 6


def attacked(theirs: dict[str, float]) -> tuple[PetriNet, dict[str, float]]:
    net = built([EMRAKUL], ["Black Knight"])
    marking = initial_marking(net, active="me", step="declareAttackers", life=20)
    marking |= {f"bf:me:{EMRAKUL}": 1, "creatures:me": 1, "perms:me": 1, "attacks:me": 1, **theirs}
    return net, net.settle(net.fire(marking, f"attack:me:{EMRAKUL}"))


def test_six_permanents_of_the_defending_player_s_choice() -> None:
    net, marking = attacked({"bf:opponent:Bear": 2, "creatures:opponent": 2, "bf:opponent:Plains": 3, "tapped:opponent:Plains": 3,
                             "lands:opponent": 6, "perms:opponent": 8})
    assert marking["annihilated:opponent"] == 6
    ends = set()
    states = [marking]
    while states:
        here = states.pop()
        moves = net.enabled_transitions(here)
        if not here.get("annihilated:opponent"):
            ends.add((here.get("bf:opponent:Bear", 0), here.get("bf:opponent:Plains", 0), here.get("tapped:opponent:Plains", 0)))
            assert here["perms:opponent"] == 2 and any(t.kind == "pass" for t in moves)
            assert not any(v for p, v in here.items() if p.startswith("annihilatedAt:"))
            continue
        assert moves and all(t.kind in {"sacrifice", "attack"} for t in moves)
        states += [net.settle(net.fire(here, t)) for t in moves if t.kind == "sacrifice"]
    # every pair of permanents may be what is left
    assert ends == {(a, b, c) for a in range(3) for b in range(4) for c in range(4) if a + b + c == 2}


def test_fewer_than_six_all_go_and_none_owes_nothing() -> None:
    net, marking = attacked({"bf:opponent:Plains": 2, "lands:opponent": 2, "perms:opponent": 2})
    while (move := next((t for t in net.enabled_transitions(marking) if t.kind == "sacrifice"), None)) is not None:
        marking = net.settle(net.fire(marking, move))
    assert not marking.get("perms:opponent") and marking["gy:opponent:Plains"] == 2 and not marking.get("annihilated:opponent")
    _, empty = attacked({})
    assert not empty.get("annihilated:opponent")


def test_a_protection_given_for_the_turn_closes_the_spells_of_that_colour_alone() -> None:
    net = built(["Swords to Plowshares", "Assassin's Trophy"], ["Mother of Runes"])
    white, blue = "Bear+protection:W", "Bear+protection:U"
    assert not aims(net, "Swords to Plowshares", white) and aims(net, "Swords to Plowshares", blue)
    assert aims(net, "Assassin's Trophy", white)
