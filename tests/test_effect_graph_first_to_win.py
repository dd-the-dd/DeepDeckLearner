"""The race that values Playbook v4's lines (`effect_graph/first_to_win.py`), on invented cards."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from test_effect_graph_petri_combat import creature, setup
from test_search_golden import MOUNTAIN

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.cuts import Target
from deepdeck_examples.effect_graph.deck_lines import DeckLines
from deepdeck_examples.effect_graph.first_to_win import (
    HORIZON,
    DeckAnswers,
    FirstToWin,
    FirstToWinPotential,
    Reply,
    Threat,
    _known,
    race,
    won_by,
)
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.win import Push, WinTargets
from deepdeck_examples.net_value import FirstToWinAgent
from deepdeck_examples.programmatic import enable_net_planner
from deepdeck_examples.run import LEAGUE_PLAYBOOK_VARIANTS
from deepdeck_learner.play_settings import playbook_variant

BEAR, OGRE, WALL = creature("Bear", 2, 2), creature("Ogre", 3, 3), creature("Wall", 0, 6)
KILL: dict[str, Any] = {"name": "Kill", "typeLine": "Instant", "manaCost": "{1}", "rules": [
    {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
        {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}]}
DECK = [*[BEAR] * 16, *[KILL] * 8, *[MOUNTAIN] * 16]


def in_play(per: float) -> Threat:
    return Threat((1.0,), Push(life=per))


def test_a_threat_in_play_wins_on_the_turn_its_damage_reaches_the_life_left() -> None:
    curve = won_by([in_play(3)], [], WinTargets(9, 10, 50), True)
    assert curve == (0.0, 0.0, *(1.0,) * (HORIZON - 2))


def test_an_answer_ends_the_threat_it_can_hit() -> None:
    targets = WinTargets(9, 10, 50)
    assert won_by([in_play(3)], [Reply(2, 1.0)], targets, True)[-1] == 0.0
    assert won_by([in_play(3)], [Reply(2, 0.25)], targets, True)[2] == pytest.approx(0.75)
    # it comes too late when the threat has already won
    assert won_by([in_play(9)], [Reply(2, 1.0)], targets, True)[0] == 1.0


def test_at_equal_speed_the_one_who_plays_next_wins() -> None:
    curve = won_by([in_play(5)], [], WinTargets(20, 10, 50), True)
    assert race(curve, curve, True) == 1.0 and race(curve, curve, False) == -1.0
    assert race((0.0,) * 8, (0.0,) * 8, True) == 0.0  # nobody wins: nobody is ahead


def potential(net: Any) -> FirstToWinPotential:
    lines = DeckLines.of_deck(DECK)
    return FirstToWinPotential(net, lines, land_finders=True, answers=DeckAnswers.of_deck(DECK, lines))


def position(**given: float) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([BEAR, KILL, MOUNTAIN], [OGRE])
    marking = initial_marking(net, active="opponent", step="upkeep", life=20)
    marking.update({"lib:me": 40, "lib:me:Bear": 14, "lib:me:Kill": 7, "lib:me:Mountain": 14, "lib:opponent": 45,
                    "lands:opponent": 2, "hand:opponent": 3, "bf:me:Mountain": 2, "lands:me": 2})
    for place, count in given.items():
        marking[place.replace("__", ":")] = count
    return net, marking


def note(**given: float) -> float:
    net, marking = position(**given)
    return potential(net).note(marking, "me")


def test_a_card_taken_from_the_opponents_hand_is_worth_something() -> None:
    assert note(hand__opponent=2) > note(hand__opponent=3) > note(hand__opponent=5)


def test_mana_nothing_pays_for_adds_almost_nothing_and_the_land_that_unlocks_adds_more() -> None:
    held = {"hand__me": 2, "hand__me__Bear": 2}
    lands = [note(**held, bf__me__Mountain=n, lands__me=n) for n in (0, 1, 2, 19, 20)]
    assert lands[1] - lands[0] > 0.01 and lands[4] - lands[3] < 1e-6
    assert lands == sorted(lands)


def test_an_answer_in_hand_is_worth_something_and_only_against_what_it_can_hit() -> None:
    held, facing = {"hand__me": 1, "hand__me__Kill": 1}, {"bf__opponent__Ogre": 1, "creatures__opponent": 1}
    assert note(**held, **facing) > note(**facing)
    kill = DeckAnswers.of_deck(DECK, DeckLines([])).answers["Kill"]
    body = Target("Ogre", "Ogre", frozenset({"Creature"}), 3.0, frozenset(), spell=True)
    rock = replace(body, keywords=frozenset({"indestructible"}))
    assert Reply(1, 1.0, kill).hits(replace(in_play(3), target=body))
    assert not Reply(1, 1.0, kill).hits(replace(in_play(3), target=rock))
    counter = tuple(replace(a, effect="counter") for a in kill)  # it takes what is cast, not what is in play
    assert not Reply(1, 1.0, counter).hits(replace(in_play(3), target=body))
    assert Reply(1, 1.0, counter).hits(Threat((0.0, 1.0), Push(life=3), target=body))


def test_the_part_of_a_filter_nobody_reads_does_not_refuse_everything() -> None:
    color = {"kind": "colorContains", "value": "B"}
    creature_only = {"kind": "cardTypeContains", "value": "Creature"}
    assert _known({"kind": "and", "operands": [creature_only, {"kind": "not", "operand": color}]}) == {
        "kind": "and", "operands": [creature_only]}
    assert _known({"kind": "or", "operands": [creature_only, color]}) is None


def test_a_slow_deck_draws_more_than_one_copy_of_its_creature() -> None:
    lines = DeckLines.of_deck(DECK)
    net, marking = position()
    coming, _ = potential(net)._ahead(marking, potential(net).seen(marking), True)
    assert len(lines.lines) == 1 and len(coming) == 3
    assert [sum(t.arrives) for t in coming] == sorted((sum(t.arrives) for t in coming), reverse=True)


def test_the_note_of_one_side_is_the_opposite_of_the_other_and_a_game_over_is_whole() -> None:
    net, marking = position(bf__me__Bear=2, creatures__me=2, bf__opponent__Ogre=1, creatures__opponent=1)
    value = potential(net)
    assert value.note(marking, "me") == pytest.approx(-value.note(marking, "opponent"))
    evaluator = FirstToWin(AndOrSearch(net, "me"), value)
    assert evaluator.signed(marking, {**marking, "Lost:opponent": 1.0}, "me") == 1.0


def test_a_wall_that_stops_the_only_attacker_slows_the_race() -> None:
    net, marking = setup({"Bear": (BEAR, 1)}, {"Wall": (WALL, 1)})
    marking = net.settle(marking)
    without = {**marking, "bf:opponent:Wall": 0.0, "creatures:opponent": 0.0}
    value = FirstToWinPotential(net, DeckLines([]))
    low = {"startLife:opponent": 6.0}
    assert value.note({**without, **low}, "me") == 1.0
    assert value.note({**marking, **low}, "me") == 0.0


def test_v4_is_a_variant_of_its_own() -> None:
    class Stub:
        pass

    agent = enable_net_planner(Stub(), "v4")  # type: ignore[arg-type]
    assert isinstance(agent, FirstToWinAgent) and agent.evaluator == "first-to-win-v1"
    assert playbook_variant("v4") == "v4" and "v4" in LEAGUE_PLAYBOOK_VARIANTS
