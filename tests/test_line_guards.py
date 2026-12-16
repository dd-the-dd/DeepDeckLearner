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
