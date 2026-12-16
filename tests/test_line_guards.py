"""Guards read from the effect graph's rider lines (`line_guards`), on the real IR of Dune Bullies."""

from __future__ import annotations

import json
from pathlib import Path

from deepdeck_examples.line_guards import read_guards, ready

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def copies(name, n):
    return [{"name": name, **{k: v for k, v in IR[name].items() if v is not None}} for _ in range(n)]


def test_dreadnought_waits_for_a_stopper_or_a_fling():
    deck = (copies("Karn, Argent Defender", 4) + copies("Torpor Orb", 2) + copies("Phyrexian Dreadnought", 4)
            + copies("Self-Destruct", 3) + copies("Ancient Tomb", 4) + copies("Swamp", 20))
    guards = read_guards(deck)
    assert set(guards) == {"Phyrexian Dreadnought"}
    guard = guards["Phyrexian Dreadnought"]
    assert guard.unlockers == {"Karn, Argent Defender", "Torpor Orb"}
    assert dict(guard.helpers) == {"Self-Destruct": 2} and guard.cost == 1
    assert not ready(guard, ["Swamp"], ["Phyrexian Dreadnought"], 1)
    assert ready(guard, ["Swamp", "Torpor Orb"], [], 1)
    assert not ready(guard, [], ["Self-Destruct"], 2)  # Self-Destruct must follow with the mana left
    assert ready(guard, [], ["Self-Destruct"], 3)


def test_a_deck_without_riders_has_no_guards():
    assert read_guards(copies("Torpor Orb", 4) + copies("Swamp", 20)) == {}


def test_urzas_saga_is_a_guarded_tutor_of_dreadnought():
    deck = (copies("Karn, Argent Defender", 4) + copies("Phyrexian Dreadnought", 4) + copies("Urza's Saga", 2)
            + copies("Ancient Tomb", 4) + copies("Swamp", 46))
    assert read_guards(deck)["Phyrexian Dreadnought"].tutors == {"Urza's Saga"}


def test_the_land_drop_follows_the_land_model():
    from deepdeck_examples.line_guards import pick_land, read_land_play

    deck = (copies("Mystic Sanctuary", 3) + copies("Breeding Pool", 4) + copies("Forest", 6)
            + copies("Field of the Dead", 4) + copies("Treasure Hunt", 4) + copies("Wasteland", 4)
            + copies("Island", 6) + copies("Swamp", 29))
    play = read_land_play(deck)
    assert play is not None and "Mystic Sanctuary" in play.rebuyers
    # two Islands in play: Sanctuary would enter tapped, its rebuy lost
    assert pick_land(play, ["Mystic Sanctuary", "Forest"], ["Island", "Breeding Pool"], ["Treasure Hunt"]) == "Forest"
    three = ["Island", "Breeding Pool", "Breeding Pool"]
    assert pick_land(play, ["Mystic Sanctuary", "Forest"], three, ["Treasure Hunt"]) == "Mystic Sanctuary"


def test_the_scamp_line_waits_for_blockers():
    from deepdeck_agent import Game

    from deepdeck_examples.line_guards import read_combat_lines, unblocked_attackers

    deck = (copies("Cacophony Scamp", 4) + copies("Heartfire Hero", 4) + copies("Blazing Shoal", 4)
            + copies("Volcanic Salvo", 3) + copies("Blood for the Blood God!", 3) + copies("Mountain", 42))
    [line] = read_combat_lines(deck)
    assert line.attackers == {"Cacophony Scamp"} and line.pump == "Blazing Shoal"
    assert line.fodder == {"Volcanic Salvo", "Blood for the Blood God!"}
    combat = {"attackers": [{"attackerId": "a"}, {"attackerId": "b"}], "blockers": [{"blockerId": "x", "attackerId": "a"}]}
    assert unblocked_attackers(Game({"combat": combat}, "me")) == {"b"}
