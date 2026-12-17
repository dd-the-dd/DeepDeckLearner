"""Cuts read from the IR and a line against the opponent's answers turn by turn (`cuts`, `versus`).

Fixture: the Engine IR of a few real cards (no Oracle text). The tests name cards; the code does not.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from deepdeck_examples.effect_graph.cuts import (
    answers_of,
    draw_sources,
    feasible,
    mana_value,
    targets_of,
)
from deepdeck_examples.effect_graph.line_odds import ZERO, Alternative, Group
from deepdeck_examples.effect_graph.versus import versus

CARDS = json.loads((Path(__file__).parent / "fixtures" / "cut_ir.json").read_text(encoding="utf-8"))["cards"]
KARN, ORB, DREAD = "Karn, Argent Defender", "Torpor Orb", "Phyrexian Dreadnought"


def target(name):
    return targets_of(CARDS[name])[0]


def test_every_fatal_push_mode_keeps_its_creature_filter_and_mana_value_cap():
    modes = [a for a in answers_of(CARDS["Fatal Push"]) if a.effect == "destroy"]
    assert len(modes) == 2 and all(a.instant for a in modes)
    assert not any(feasible(a, target(ORB))[0] for a in modes)  # an artifact, not a creature
    assert all(feasible(a, target(KARN))[0] for a in modes)
    big = {**CARDS[KARN], "manaValue": 3}
    assert [feasible(a, targets_of(big)[0])[0] for a in modes] == [False, True]  # 3: only with revolt


def test_an_extra_draw_counts_only_when_its_source_is_castable():
    sources = draw_sources([{**CARDS[n], "copies": 1} for n in ("Mishra's Bauble", "Blood for the Blood God!")])
    assert sources.burst == 8
    early = sources.castable(3)
    assert set(early.cards) == {"Mishra's Bauble"} and early.burst == 1
    ping = answers_of(CARDS["Orcish Bowmasters"])[0]
    assert not feasible(ping, target(KARN), burst=early.burst)[0]  # 2 damage, toughness 3
    assert mana_value({"manaCost": "{8}{B}{B}{R}"}) == 11


def _side(key, cards, copies, lines=(), plans=(), on_the_play=True):
    deck = SimpleNamespace(copies=copies, size=60)
    return SimpleNamespace(key=key, cards={n: {**CARDS[n], "copies": copies.get(n, 1)} for n in cards},
                           lines=list(lines), plans=list(plans), search=SimpleNamespace(deck=deck, on_the_play=on_the_play))


def _alt(card):
    return Alternative(card, ZERO)


def test_a_stopper_line_lists_response_and_after_cuts_and_drops_bowmasters():
    line = SimpleNamespace(goal=(DREAD,), groups=[
        Group("stopper", "stopper", (_alt(KARN), _alt(ORB)), phase="setup"),
        Group("threat", "threat", (_alt(DREAD),)),
    ])
    plan = {"curve": [0.026, 0.146, 0.246, 0.316, 0.383, 0.447], "typicalTurn": 3,
            "lethal": {"offset": 2, "text": "Phyrexian Dreadnought, 12 dmg/turn"}}
    victim = _side("me", [KARN, ORB, DREAD, "Mishra's Bauble", "Blood for the Blood God!"],
                   {KARN: 4, ORB: 4, DREAD: 4, "Mishra's Bauble": 1, "Blood for the Blood God!": 3}, [line], [plan])
    actor = _side("opponent", ["Fatal Push", "Bitter Triumph", "Orcish Bowmasters"],
                  {"Fatal Push": 4, "Bitter Triumph": 4, "Orcish Bowmasters": 4}, on_the_play=False)
    ready = [0.3, 0.45, 0.55, 0.6, 0.65, 0.7]
    answering = {n: SimpleNamespace(ready=ready) for n in ("Fatal Push", "Bitter Triumph", "Orcish Bowmasters")}
    out = versus(actor, victim, 0, answering)
    rows = {(r["card"], r["timing"]): r for r in out["cuts"]}
    assert rows[("Fatal Push", "response")]["outcome"] == "big"
    assert rows[("Fatal Push", "response")]["target"] == KARN
    assert rows[("Bitter Triumph", "after")]["target"] == DREAD
    assert not any(card == "Orcish Bowmasters" for card, _ in rows)
    assert any(m["card"] == "Orcish Bowmasters" for m in out["misses"])
    # Each turn: fatal + cut never exceed the chance the line is in play; big cuts are part of the cuts.
    for t in range(5):
        assert out["fatal"][t] + out["cut"][t] <= out["drop"][t] + 1e-9
        assert out["bigCut"][t] <= out["cut"][t] + 1e-9
    assert out["fatal"][:2] == [0.0, 0.0] and out["fatal"][2] > 0  # in play T1, fatal two turns later
    assert {p["converts"] for p in out["protections"]} == {"big>none", "small>slow"}
