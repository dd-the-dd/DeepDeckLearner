"""My deck's lines read at a position (`effect_graph/deck_lines.py`) and the value of a stable
position (`win_share.py`), on invented cards."""

from __future__ import annotations

from collections import Counter
from math import comb
from typing import Any

import pytest
from test_effect_graph_petri_combat import creature, setup
from test_search_golden import MOUNTAIN

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.deck_lines import (
    DeckLine,
    DeckLines,
    Need,
    Potential,
    Seen,
    Tutor,
    Way,
    find_tutors,
)
from deepdeck_examples.effect_graph.graph import build_effect_graph
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.win_share import ATTACKS, WinShare

BEAR, OGRE, IDOL = creature("Bear", 2, 2), creature("Ogre", 2, 2), creature("Idol", 0, 1)
YOU = {"kind": "controllerOf", "object": {"kind": "self"}}
SEEKER: dict[str, Any] = {"name": "Seeker", "typeLine": "Artifact", "manaCost": "{2}", "rules": [
    {"kind": "activatedAbility", "source": {"kind": "self"},
     "costs": [{"kind": "payMana", "manaCost": "{3}"}, {"kind": "tap", "object": {"kind": "self"}}],
     "effects": [{"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": YOU,
                  "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Creature"},
                                 "zone": {"kind": "library", "player": YOU}}},
                 {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "found"},
                  "to": {"kind": "hand", "player": YOU}}]}]}


def need(card: str, mana: int = 0) -> Need:
    return Need((Way(card, mana),))


def seen(**given: Any) -> Seen:
    empty: dict[str, int] = {}
    return Seen(**{"play": empty, "hand": empty, "graveyard": empty, "library": empty, **given})


def test_the_odds_of_drawing_a_piece_are_the_hypergeometric_ones() -> None:
    line = DeckLine(("Key",), (need("Key", 2),), 1.0)
    lines = DeckLines([line])
    # three copies among ten unseen cards, the mana there: at least one in the next t draws
    odds = lines.assembled(line, seen(library={"Key": 3}, unseen=10, mana=2))
    assert odds == pytest.approx([0.0, *(1 - comb(7, t) / comb(10, t) for t in (1, 2, 3))])
    # every copy seen elsewhere: never
    assert lines.assembled(line, seen(library={}, unseen=10, mana=2)) == (0.0, 0.0, 0.0, 0.0)
    # in hand: certain from my next turn, and not before its mana
    assert lines.assembled(line, seen(hand={"Key": 1}, unseen=10, mana=2)) == (0.0, 1.0, 1.0, 1.0)
    assert lines.assembled(line, seen(hand={"Key": 1}, unseen=10, mana=1)) == (0.0, 0.0, 0.0, 0.0)


def test_two_pieces_are_drawn_together_not_independently() -> None:
    line = DeckLine(("Key", "Lock"), (need("Key"), need("Lock")), 1.0, "loop")
    odds = DeckLines([line]).assembled(line, seen(library={"Key": 2, "Lock": 1}, unseen=6))
    # two of the six cards: one of the two keys and the lock
    assert odds[2] == pytest.approx(2 * 1 / comb(6, 2))
    # one piece in play: only the other is missing
    held = DeckLines([line]).assembled(line, seen(play={"Lock": 1}, library={"Key": 2}, unseen=6))
    assert held[1] == pytest.approx(2 / 6)


def test_a_tutor_in_play_makes_the_piece_certain_at_the_turn_it_finds_it() -> None:
    line = DeckLine(("Key",), (need("Key"),), 1.0)
    saga = Tutor("Tale", frozenset({"Key"}), True, chapter=3, waits=True)
    lines = DeckLines([line], tutors=[saga])
    library = {"Key": 1}
    drawn = DeckLines([line]).assembled(line, seen(library=library, unseen=40))
    odds = lines.assembled(line, seen(play={"Tale": 1}, library=library, unseen=40, lore={"Tale": 1}))
    assert odds[1] == pytest.approx(drawn[1]) and odds[1] < 0.05  # chapter two: only the draw
    assert odds[2] == odds[3] == 1.0  # chapter three
    # no copy left to find: the tutor finds nothing
    assert lines.assembled(line, seen(play={"Tale": 1}, unseen=40, lore={"Tale": 1})) == (0.0, 0.0, 0.0, 0.0)


def test_a_tutor_is_read_from_the_rules_and_the_lines_from_the_graph() -> None:
    deck = [*[SEEKER] * 4, *[BEAR] * 16, *[MOUNTAIN] * 20]
    found = find_tutors(build_effect_graph(deck), {str(c["name"]): c for c in deck})
    assert [(t.card, t.finds, t.to_play, t.mana, t.waits) for t in found] == [
        ("Seeker", frozenset({"Bear"}), False, 3, True)]
    lines = DeckLines.of_deck(deck)
    assert ("Bear",) in {line.goal for line in lines.lines} and lines.lands == {"Mountain"}


def potential(net: Any, *lines: DeckLine) -> Potential:
    return Potential(net, DeckLines(lines))


LOCK = DeckLine(("Idol", "Bear"), (need("Idol"), need("Bear")), 1.0, "loop")
"""Idol wins as long as Bear stays beside it."""


def test_a_piece_is_worth_what_its_line_loses_without_it() -> None:
    net, marking = setup({"Bear": (BEAR, 1), "Ogre": (OGRE, 1), "Idol": (IDOL, 1)}, {"Ogre": (OGRE, 1)})
    root = net.settle(marking)
    root = {p: c for p, c in root.items() if not p.startswith("lib:me:")}  # (no copy left to draw)
    plain, planned = potential(net), potential(net, LOCK)
    assert plain.piece_value(root, root, "Bear") == plain.piece_value(root, root, "Ogre") > 0
    assert planned.piece_value(root, root, "Bear") > 2 * planned.piece_value(root, root, "Ogre")


def test_a_plan_piece_is_not_traded_when_the_combat_table_alone_says_trade() -> None:
    # their 2/2 attacks, my 2/2 could trade with it: the table says block (two damage saved, one
    # for one); with Bear a piece of the line in play, the two damage are taken
    net, marking = setup({"Bear": (BEAR, 1), "Idol": (IDOL, 1)}, {"Ogre": (OGRE, 1)})
    search = AndOrSearch(net, "me")
    at = net.settle(marking)
    while WinShare(search).where(at) != ("opponent", ATTACKS):
        stepped = WinShare(search).advance(at)
        assert stepped is not None
        at = stepped[1]
    declared = net.settle(net.fire(at, "attack:opponent:Ogre"))

    def blocks(evaluator: WinShare) -> list[str]:
        reading = evaluator.read(declared, settled=True)
        return [e.label for e in reading.events if e.what == "block" and e.side == "me" and "Bear" in e.label]

    assert blocks(WinShare(search))
    assert not blocks(WinShare(search, potential(net, LOCK)))


def test_damage_is_worth_less_when_the_deck_wins_sooner_another_way() -> None:
    net, marking = setup({"Bear": (BEAR, 1), "Idol": (IDOL, 1)}, {})
    root = net.settle(marking)
    hit = {**root, "lifeLost:opponent": 3}

    def gain(evaluator: WinShare) -> float:
        return evaluator.signed(root, hit, "me") - evaluator.signed(root, root, "me")

    search = AndOrSearch(net, "me")
    assert gain(WinShare(search)) == pytest.approx(0.15)
    assert gain(WinShare(search, potential(net, LOCK))) < 0.6 * gain(WinShare(search))


def test_mana_made_and_not_used_is_worth_nothing_after_cleanup() -> None:
    net = build_petri_net([BEAR, MOUNTAIN], [OGRE])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Mountain": 1, "lands:me": 1, "perms:me": 1})
    root = net.settle(marking)
    evaluator = WinShare(AndOrSearch(net, "me"), potential(net))
    made = net.fire(root, next(t for t in net.enabled_transitions(root) if t.kind == "mana"))
    assert made["mana:me"] == 1
    end, _ = evaluator.stable(made, root)
    assert not end.get("mana:me") and evaluator.where(end)[0] == "opponent"
    assert evaluator.read(made, root).value == evaluator.read(root, root).value


def test_a_line_is_valued_once_the_turn_is_over_not_in_the_middle_of_it() -> None:
    # +3/+3 until end of turn: a bigger body for the board's worth now, none after cleanup
    net, marking = setup({"Bear": (BEAR, 1)}, {"Ogre": (OGRE, 1)})
    root = net.settle(marking)
    grown = {**root, "boostEot:me:Bear": 3.0, "toughEot:me:Bear": 3.0}
    evaluator = WinShare(AndOrSearch(net, "me"), potential(net))
    assert evaluator.standing(grown) > evaluator.standing(root)  # read as it stands
    end, _ = evaluator.stable(grown, root)
    calm, _ = evaluator.stable(root, root)
    assert evaluator.signed(root, end, "me") == evaluator.signed(root, calm, "me")


def test_a_card_drawn_in_a_reading_stays_unknown() -> None:
    net = build_petri_net([{**BEAR, "quantity": 1}, MOUNTAIN], [OGRE])
    marking = initial_marking(net, active="me", step="upkeep", life=20)
    marking.update({"lib:me": 2, "libSize:me": 2, "lib:me:Bear": 1, "lib:me:Mountain": 1})
    evaluator = WinShare(AndOrSearch(net, "me"))
    current = net.settle(marking)
    for _ in range(4):
        stepped = evaluator.advance(current)
        assert stepped is not None
        current = stepped[1]
        if evaluator.where(current)[1] >= 3:
            break
    hand = Counter({p: c for p, c in current.items() if p.startswith("hand:me")})
    assert hand == {"hand:me": 1} and current["lib:me:Bear"] == current["lib:me:Mountain"] == 1


# -- what each reading of "still coming" adds


GROVE: dict[str, Any] = {"name": "Grove", "typeLine": "Land", "manaCost": "", "rules": [
    {"kind": "activatedAbility", "source": {"kind": "self"},
     "costs": [{"kind": "tap", "object": {"kind": "self"}},
               {"kind": "payLife", "amount": {"kind": "integer", "value": 1}, "player": YOU},
               {"kind": "sacrificePermanent", "permanent": {"kind": "self"}}],
     "effects": [{"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": YOU,
                  "candidates": {"kind": "cards", "where": {"kind": "subtypeContains", "value": "Mountain"},
                                 "zone": {"kind": "library", "player": YOU}}},
                 {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "found"},
                  "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]}]}
"""A land that makes no mana: it pays 1 life and leaves to put a Mountain into play."""


def test_a_land_that_finds_a_land_counts_as_the_mana_it_finds() -> None:
    lines = DeckLines.of_deck([*[GROVE] * 4, *[BEAR] * 16, *[MOUNTAIN] * 20])
    assert lines.finders == {"Grove": frozenset({"Mountain"})}
    net = build_petri_net([GROVE, BEAR, MOUNTAIN], [OGRE])
    marking = {**initial_marking(net, active="me", step="main1", life=20), "bf:me:Grove": 1, "lib:me:Mountain": 3}
    assert Potential(net, lines).seen(marking).mana == 0
    counted = Potential(net, lines, land_finders=True)
    assert counted.seen(marking).mana == 1
    del marking["lib:me:Mountain"]
    assert counted.seen(marking).mana == 0  # nothing left to find


def test_with_the_clock_damage_brings_the_rest_closer_and_a_short_race_counts_fewer_attacks() -> None:
    net, marking = setup({"Bear": (BEAR, 1)}, {"Ogre": (OGRE, 1)})
    root = net.settle(marking)
    plain, clocked = Potential(net), Potential(net, clock=True)
    hit = {**root, "lifeLost:opponent": 14}
    # three attacks of two on twenty life; on the six it has left they are the whole of it
    assert plain.worths(hit, root, "me") == [("Bear", pytest.approx(0.3))]
    assert clocked.worths(hit, root, "me") == [("Bear", pytest.approx(1.0))]
    assert clocked.worths(root, root, "me") == plain.worths(root, root, "me")  # nobody is close
    # at 4 life their 2/2 kills me in two attacks: I attack first, so I have two and it has three
    close = {**root, "startLife:me": 4}
    assert clocked.attacks_left(close, "me") == 2 and clocked.attacks_left(close, "opponent") == 3
    assert clocked.worths(close, close, "me") == [("Bear", pytest.approx(0.2))]
    # and when mine kills first, its attacks are one fewer
    mine = {**root, "startLife:opponent": 4}
    assert clocked.attacks_left(mine, "opponent") == 1


def test_cards_and_the_mana_to_use_them_are_worth_something_with_development_on() -> None:
    net = build_petri_net([BEAR, MOUNTAIN], [OGRE])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"lands:opponent": 1, "hand:opponent": 1})
    lines = DeckLines([])  # (a deck no winning line was found for still has cards to play)

    def theirs(**changed: float) -> float:
        given = {**marking, **{k.replace("_", ":"): v for k, v in changed.items()}}
        return Potential(net, lines, development=True).share(given, given, "opponent")

    assert Potential(net, lines).share(marking, marking, "opponent") == 0.0
    assert theirs() > theirs(hand_opponent=0)  # a card discarded is gone
    assert theirs(hand_opponent=3) > theirs()
    assert theirs(hand_opponent=3, lands_opponent=3) > theirs(hand_opponent=3)  # so a land is worth something


def test_beside_a_board_that_wins_alone_another_threat_still_counts() -> None:
    # each may be removed: the doubt is on each of them, not on the whole
    def worth(bears: int, development: bool) -> float:
        net, marking = setup({"Bear": (BEAR, bears)}, {"Ogre": (OGRE, 1)})
        root = {**net.settle(marking), "startLife:opponent": 2}
        return Potential(net, DeckLines([]), development=development).share(root, root, "me")

    # half for one, three quarters for two, and a little for having paid for them
    assert 0.5 < worth(1, True) < 0.55 and 0.75 < worth(2, True) < 0.8
    assert worth(1, False) == worth(2, False) == pytest.approx(0.5)  # (Playbook v3.2)


def test_a_combo_piece_alone_in_play_is_not_the_combo() -> None:
    # Dark Depths without what copies it: counted as won, no other play could add anything
    net, marking = setup({"Idol": (IDOL, 1)}, {"Ogre": (OGRE, 1)})
    root = {p: c for p, c in net.settle(marking).items() if not p.startswith("lib:me:")}
    needs = (need("Idol"), need("Bear"))
    payoff, piece = (potential(net, DeckLine(("Idol",), needs, 1.0, family)) for family in ("fromHand", "copy"))
    assert payoff.share(root, root, "me") == payoff.weight
    assert piece.share(root, root, "me") == potential(net).share(root, root, "me") < 0.1
    both = {**root, "bf:me:Bear": 1}
    assert piece.share(both, both, "me") > 0.3
