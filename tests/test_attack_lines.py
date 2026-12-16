"""Gold cases of the line search, found from the Engine IR with no card-specific code.

- Bullies A: a stopper (Karn, Argent Defender / Torpor Orb) keeps Phyrexian Dreadnought's
  entering sacrifice off; Urza's Saga searches it onto the battlefield two turns after it enters.
- Bullies C: Cacophony Scamp attacks, Blazing Shoal pitches an 11-12 mana value red card for +X,
  Scamp's own trigger sacrifices it on the hit and it deals its power again as it dies.
"""

from __future__ import annotations

import json
from pathlib import Path

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.lines import analyze_lines, run_lines

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def copies(name, n):
    return [{"name": name, **{k: v for k, v in IR[name].items() if v is not None}} for _ in range(n)]


def filler(n, cost="{1}{B}", type_line="Sorcery"):
    return [{"name": f"Filler {i}", "typeLine": type_line, "manaCost": cost, "rules": []} for i in range(n)]


def lines_of(deck):
    graph = build_effect_graph(deck)
    return analyze_lines(found=run_lines(graph, "me", definitions=deck, samples=400))["lines"]


def test_bullies_a_stopper_line_and_the_saga_route():
    deck = (copies("Karn, Argent Defender", 4) + copies("Torpor Orb", 2) + copies("Phyrexian Dreadnought", 4)
            + copies("Ancient Tomb", 4) + copies("Lotus Petal", 3) + copies("City of Traitors", 2)
            + copies("Urza's Saga", 2) + copies("Swamp", 14) + filler(25))
    found = [line for line in lines_of(deck) if line["family"] == "stopper"]
    hand = next(line for line in found if not any("Urza's Saga" in n for n in line["notes"]))
    # the fixture entry has no toughness; power and trample come from the IR
    assert hand["earliestTurn"] == 1 and hand["lethal"]["bodies"][0].startswith("Phyrexian Dreadnought 12/")
    assert "(trample)" in hand["lethal"]["bodies"][0]
    saga = next(line for line in found if any("Urza's Saga" in n for n in line["notes"]))
    assert any("2 turns after it enters" in note for note in saga["notes"])
    assert saga["curve"][1] == 0.0 < saga["curve"][3]  # chapter III: never before the Saga's third turn


def test_bullies_c_scamp_attacks_then_dies_for_its_pumped_power_twice():
    deck = (copies("Cacophony Scamp", 4) + copies("Heartfire Hero", 4) + copies("Blazing Shoal", 4)
            + copies("Volcanic Salvo", 3) + copies("Blood for the Blood God!", 3) + copies("Mountain", 20)
            + filler(22, "{1}{R}"))
    pumps = [line for line in lines_of(deck) if line["family"] == "pumpToDamage"]
    attack = next(line for line in pumps if line["goal"] == ["Cacophony Scamp"])
    assert attack["lethal"]["burn"] >= 20 and attack["lethal"]["kind"] == "kill"
    assert attack["curve"][0] == 0.0 < attack["curve"][1]  # cast on turn 1, attacks on turn 2
    assert "Needs the attack unblocked" in attack["notes"][0]
    death_only = next(line for line in pumps if "Heartfire Hero" in line["goal"])
    assert death_only["lethal"]["burn"] < 20  # without a way to die in combat it is 12 damage once
