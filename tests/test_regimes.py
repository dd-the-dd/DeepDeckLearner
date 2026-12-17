"""Annotated positions for the regime detector (`deepdeck_examples.regimes`).

Each position is built by hand and labelled with the regime a player would name. The KPI in
`docs/science-journal.md` is the share of these positions the detector classifies correctly.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from deepdeck_agent import Card, Game

from deepdeck_examples.regimes import (
    REGIMES,
    combo_pieces_of,
    damage_to_deal,
    detect_regime,
    engine_of,
)

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))[
    "cards"
]
TALRAND = {
    "name": "Talrand, Sky Summoner", "typeLine": "Legendary Creature — Merfolk Wizard",
    "manaCost": "{2}{U}{U}", "power": 2, "toughness": 2,
    "rules": [{
        "kind": "triggeredAbility", "source": {"kind": "self"},
        "event": {"kind": "spellCast", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                  "where": {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                         {"kind": "cardTypeContains", "value": "Sorcery"}]}},
        "effects": [{"kind": "createTokens", "quantity": {"kind": "integer", "value": 1},
                     "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                     "token": {"types": ["Creature"], "power": {"kind": "integer", "value": 2},
                               "toughness": {"kind": "integer", "value": 2}}}],
    }],
}


def ir(name, owner, n=0):
    definition = {k: v for k, v in IR[name].items() if v is not None}
    return {"instanceId": f"{owner}-{name}-{n}", "owner": owner, "controller": owner,
            "definition": {"id": name, **definition}}


def bear(owner, n, power=2, toughness=2, text=""):
    """A vanilla creature; `text` adds a keyword line ("Flying", "Can't be blocked")."""
    rules = [{"text": text}] if text else []
    return {"instanceId": f"{owner}-bear-{n}", "owner": owner, "controller": owner,
            "definition": {"id": f"bear{power}{toughness}", "name": f"Bear {power}/{toughness}{' ' + text if text else ''}",
                           "typeLine": "Creature — Bear", "power": power, "toughness": toughness,
                           "rules": rules}}


def custom(definition, owner, n=0):
    return {"instanceId": f"{owner}-{definition['name']}-{n}", "owner": owner, "controller": owner,
            "definition": {"id": definition["name"], **definition}}


GUTTERSNIPE = {
    "name": "Guttersnipe", "typeLine": "Creature — Goblin Shaman", "manaCost": "{2}{R}",
    "power": 2, "toughness": 2,
    "rules": [{
        "kind": "triggeredAbility", "source": {"kind": "self"},
        "event": {"kind": "spellCast", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                  "where": {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                         {"kind": "cardTypeContains", "value": "Sorcery"}]}},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2}, "source": {"kind": "self"},
                     "recipient": {"kind": "opponentsOf",
                                   "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}],
    }],
}


def game(ours=(), theirs=(), *, turn=8, life=20, their_life=20, opponents=1, hand=(), active=1):
    """`active` is the index of the player whose turn it is: 0 is us, 1 the first opponent."""
    players = [{"id": "p1", "life": life, "hand": list(hand), "battlefield": list(ours),
                "library": [], "graveyard": [], "exile": []}]
    for index in range(opponents):
        pid = f"p{index + 2}"
        battlefield = [dict(c, owner=pid, controller=pid) for c in theirs] if index == 0 or opponents > 1 else []
        players.append({"id": pid, "life": their_life, "hand": [], "battlefield": battlefield,
                        "library": [], "graveyard": [], "exile": []})
    return Game({"turnNumber": turn, "activePlayer": active, "step": "precombatMain", "players": players,
                 "stack": [], "combat": {"attackers": [], "blockers": []}}, "p1")


TWIN = combo_pieces_of({n: IR[n] for n in ("Splinter Twin", "Pestermite")},
                       {"Splinter Twin": 4, "Pestermite": 4})

POSITIONS = [
    # (label, game, expected regime, expected side, combo pieces)
    ("first turn, empty boards", game(turn=1), "development", "both", None),
    ("turn 3, lands only", game(turn=3), "development", "both", None),
    ("our flier against their unblockable bear, both racing",
     game([ir("Murktide Regent", "p1")], [bear("p2", 1, 2, 2, "Can't be blocked")], life=12, their_life=12),
     "open_race", "both", None),
    ("our lone flier into an empty board at 12 life",
     game([ir("Murktide Regent", "p1")], [], their_life=12), "open_race", "us", None),
    ("our bears held by their 3/3s, our flier and their spare 3/3 get through",
     game([ir("Murktide Regent", "p1"), bear("p1", 1), bear("p1", 2)],
          [bear("p2", 3, 3, 3), bear("p2", 4, 3, 3), bear("p2", 5, 1, 1, "Flying")], their_life=10),
     "contested_race", "both", None),
    ("their two 3/3s over our two bears: our bears can only chump",
     game([bear("p1", 1), bear("p1", 2)], [bear("p2", 3, 3, 3), bear("p2", 4, 3, 3)]),
     "open_race", "them", None),
    ("two 3/3s against two 3/3s: every attack is a trade",
     game([bear("p1", 1, 3, 3), bear("p1", 2, 3, 3)], [bear("p2", 3, 3, 3), bear("p2", 4, 3, 3)]),
     "ground_stall", "both", None),
    ("Commander table: three opponents at 40, everyone walled",
     game([bear("p1", 1, 3, 3), bear("p1", 2, 3, 3), bear("p1", 3, 3, 3)], [bear("p2", 4, 3, 3)],
          life=40, their_life=40, opponents=3),
     "ground_stall", "both", None),
    ("their Griselbrand over our bears at 12 life",
     game([bear("p1", 1), bear("p1", 2)], [ir("Griselbrand", "p2")], life=12),
     "awaiting_answer", "us", None),
    ("our Griselbrand over their bears at 10 life",
     game([ir("Griselbrand", "p1")], [bear("p2", 1), bear("p2", 2)], their_life=10),
     "awaiting_answer", "them", None),
    ("Pestermite in play, Splinter Twin in hand",
     game([ir("Pestermite", "p1")], [bear("p2", 1)], hand=[ir("Splinter Twin", "p1")]),
     "combo_imminent", "us", TWIN),
    ("their Splinter Twin on Pestermite",
     game([bear("p1", 1)], [ir("Pestermite", "p2"), ir("Splinter Twin", "p2")]),
     "combo_imminent", "them", TWIN),
    ("our Witherbloom Apprentice walled by their bear",
     game([ir("Witherbloom Apprentice", "p1")], [bear("p2", 1)]), "value_engine", "us", None),
    ("their One Ring on an empty board",
     game([], [ir("The One Ring", "p2")]), "value_engine", "them", None),
    ("Zaffai table: our Talrand, three opponents at 40 with a bear each",
     game([custom(TALRAND, "p1")], [bear("p2", 1)], life=40, their_life=40, opponents=3),
     "value_engine", "us", None),
    ("turn 12, both boards swept", game(turn=12), "attrition", "both", None),
    # Forced defense: we win every exchange, but the counterattack kills us if we attack.
    ("our three 3/3s at 4 life against four bears: attacking lets two bears through",
     game([bear("p1", i, 3, 3) for i in range(3)], [bear("p2", i) for i in range(4)], life=4),
     "forced_defense", "us", None),
    ("their three 3/3s at 4 life against our four bears",
     game([bear("p1", i) for i in range(4)], [bear("p2", i, 3, 3) for i in range(3)], their_life=4),
     "forced_defense", "them", None),
    # Locks: one permanent stops every attack while the other side does not need to attack.
    ("our 3/3 against their 0/5 wall",
     game([bear("p1", 1, 3, 3)], [bear("p2", 1, 0, 5, "Defender")]), "lock", "us", None),
    ("their 3/3 against our 0/5 wall",
     game([bear("p1", 1, 0, 5, "Defender")], [bear("p2", 1, 3, 3)]), "lock", "them", None),
    # Initiative: equal clocks, the side whose turn it is hits first and wins the race.
    ("unblockable bears both at 4 life, our turn",
     game([bear("p1", 1, 2, 2, "Can't be blocked")], [bear("p2", 1, 2, 2, "Can't be blocked")],
          life=4, their_life=4, active=0),
     "awaiting_answer", "them", None),
    ("unblockable bears both at 4 life, their turn",
     game([bear("p1", 1, 2, 2, "Can't be blocked")], [bear("p2", 1, 2, 2, "Can't be blocked")],
          life=4, their_life=4, active=1),
     "awaiting_answer", "us", None),
    # Several ways to win: their Guttersnipe is walled, but its triggers kill us anyway.
    ("their walled Guttersnipe burns us at 4 life",
     game([bear("p1", 1, 3, 3)], [custom(GUTTERSNIPE, "p2")], life=4),
     "awaiting_answer", "us", None),
    ("their Griselbrand against our Murktide: we must answer it",
     game([ir("Murktide Regent", "p1")], [ir("Griselbrand", "p2")], life=7),
     "awaiting_answer", "us", None),
]


@pytest.mark.parametrize(("label", "position", "regime", "side", "pieces"), POSITIONS,
                         ids=[p[0] for p in POSITIONS])
def test_annotated_position(label, position, regime, side, pieces):
    found = detect_regime(position, combo_pieces=pieces)
    assert (found.name, found.side) == (regime, side), found.sentence
    assert found.sentence and found.sentence.endswith(".")


def test_every_regime_has_a_tested_position():
    assert {p[2] for p in POSITIONS} == set(REGIMES)


def test_damage_to_deal_counts_every_opponent():
    assert damage_to_deal(game(their_life=40, opponents=3)) == 120
    assert damage_to_deal(game()) == 20


def test_engines_are_read_from_the_ir():
    assert engine_of(Card(custom(TALRAND, "p1"))) == "makes tokens on each spell cast"
    assert engine_of(Card(ir("The One Ring", "p1"))) == "draws cards every turn"
    # Griselbrand pays life to draw seven: an engine. Thought-Knot Seer is only a body.
    assert engine_of(Card(ir("Griselbrand", "p1"))) == "draws cards every turn"
    assert engine_of(Card(ir("Thought-Knot Seer", "p1"))) is None
    assert TWIN, "the effect graph finds the Splinter Twin loop"


def test_combat_reads_keyword_groups():
    from deepdeck_examples.strategic_graph import combat_keywords

    assert {"flying", "lifelink"} <= combat_keywords(Card(ir("Griselbrand", "p1")))
    assert {"trample", "haste"} <= combat_keywords(Card(ir("Reality Smasher", "p1")))


def test_lock_gives_the_chance_to_draw_an_answer():
    position = game([bear("p1", 1, 3, 3)], [bear("p2", 1, 0, 5, "Defender"), bear("p2", 2, 1, 1, "Flying")])
    found = detect_regime(position, answers=4, library=40)
    assert (found.name, found.side) == ("lock", "us"), found.sentence
    # Their 1/1 flier needs 20 turns: 19 draws to find one of 4 answers in 40 cards.
    assert found.signals["theirClock"] == 20
    assert found.signals["pAnswer"] == pytest.approx(1 - math.comb(36, 19) / math.comb(40, 19), abs=1e-3)
    assert "answers" in found.sentence


def test_repeated_damage_counts_every_opponent():
    from deepdeck_examples.combat_game import repeated_damage

    damage, reason = repeated_damage(Card(custom(GUTTERSNIPE, "p1")), 3)
    assert damage == 6 and "each opponent" in reason
    found = detect_regime(game([bear("p1", 1, 3, 3)], [custom(GUTTERSNIPE, "p2")], life=4))
    assert found.signals["theirFastestPath"] == "repeated damage"
