"""The cards known on top of a library, in order: a draw takes the known top card as itself, and
the net keeps as many known as the decision shows, with room for one put on top of them."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_graveyard_to_top import THUG

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    known_library_depth,
    marking_from_decision,
)

BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
ELK: dict[str, Any] = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{2}{G}", "power": "3",
                       "toughness": "3", "rules": []}


def _card(name: str, i: int) -> dict[str, Any]:
    return {"instanceId": f"p1:{name.lower()}:{i}", "definition": {"name": name}, "owner": "p1"}


def _marking(net: Any, library: list[Any]) -> dict[str, float]:
    observation = {"turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "events": [],
                   "players": [{"id": "p1", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": library},
                               {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": []}]}
    marking = net.settle(marking_from_decision(net, {"playerId": "p1", "observation": observation}))
    marking.update({"drawReq:me": 1, "lib:me:Bear": 1, "lib:me:Elk": 1})  # one of each left
    return marking


def _draws(net: Any, marking: dict[str, float]) -> list[str]:
    return sorted(t.id for t in net.enabled_transitions(marking) if t.kind == "draw")


def test_a_draw_takes_the_known_top_card_then_the_next() -> None:
    net = build_petri_net([BEAR] * 10 + [ELK] * 10, [BEAR] * 20)
    marking = _marking(net, [_card("Elk", 2), _card("Bear", 1)])  # the top last: Bear on top
    assert marking["known:me"] == 2 and marking["top:me:1:Bear"] == 1
    assert _draws(net, marking) == ["draw:me:Bear@top"]
    after = net.fire(marking, "draw:me:Bear@top")
    assert after["hand:me:Bear"] == 1 and after["top:me:1:Elk"] == 1 and after["known:me"] == 1
    after["drawReq:me"] = 1
    assert _draws(net, after) == ["draw:me:Elk@top"]


def test_with_nothing_known_a_draw_is_any_card() -> None:
    net = build_petri_net([BEAR] * 10 + [ELK] * 10, [BEAR] * 20)
    hidden = {"instanceId": "hidden:1", "owner": "p1"}
    marking = _marking(net, [hidden, hidden])
    assert not marking.get("known:me")
    assert _draws(net, marking) == ["draw:me:Bear", "draw:me:Elk"]


def test_the_opponent_draws_the_top_card_of_a_library_known_to_me() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 10 + [ELK] * 10)

    def theirs(name: str, i: int) -> dict[str, Any]:
        return {"instanceId": f"p2:{name.lower()}:{i}", "definition": {"name": name}, "owner": "p2"}

    observation = {"turnNumber": 3, "activePlayer": 1, "step": "precombatMain", "events": [],
                   "players": [{"id": "p1", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": []},
                               {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": [theirs("Elk", 3), theirs("Bear", 2), theirs("Elk", 1)]}]}
    marking = net.settle(marking_from_decision(net, {"playerId": "p1", "observation": observation}))
    # the whole library is seen, top first: Elk, Bear, Elk
    assert marking["lib:opponent:Elk"] == 2 and marking["lib:opponent:Bear"] == 1
    assert marking["libSeen:opponent"] == 3 and marking["top:opponent:1:Elk"] == 1
    marking["drawReq:opponent"] = 1
    assert _draws(net, marking) == ["draw:opponent:Elk@top"]
    after = net.fire(marking, "draw:opponent:Elk@top")
    assert after["hand:opponent:Elk"] == 1 and after["lib:opponent:Elk"] == 1 and after["lib:opponent"] == 2
    assert after["top:opponent:1:Bear"] == 1 and after["known:opponent"] == 2


def test_a_shown_card_the_net_does_not_have_is_drawn_as_an_unseen_one() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 10)
    shown = [{"instanceId": f"p2:{i}", "definition": {"name": name}, "owner": "p2"}
             for i, name in enumerate(["Bear", "Elk", "Bear"])]  # the top last
    observation = {"turnNumber": 3, "activePlayer": 1, "step": "precombatMain", "events": [],
                   "players": [{"id": "p1", "life": 20, "battlefield": [], "hand": [], "graveyard": [], "library": []},
                               {"id": "p2", "life": 20, "battlefield": [], "hand": [], "graveyard": [],
                                "library": shown}]}
    marking = net.settle(marking_from_decision(net, {"playerId": "p1", "observation": observation}))
    assert marking["lib:opponent"] == 3 and marking["libSeen:opponent"] == 1  # down to the Elk
    marking["drawReq:opponent"] = 2
    assert _draws(net, marking) == ["draw:opponent:Bear@top"]
    after = net.fire(marking, "draw:opponent:Bear@top")
    assert "draw:opponent@unseen" in _draws(net, after)  # the player can still draw


def test_a_card_put_on_top_of_four_known_cards_keeps_all_five_known() -> None:
    hidden = {"instanceId": "hidden:1", "owner": "p1"}
    library = [hidden] * 6 + [_card("Elk", 4), _card("Bear", 3), _card("Elk", 2), _card("Bear", 1)]  # the top last
    observation = {"players": [{"id": "p1", "library": library}, {"id": "p2", "library": []}]}
    depth = known_library_depth(observation)
    assert depth == 5  # the four shown, and one more for a card put on top of them
    net = build_petri_net([THUG] * 4 + [BEAR] * 8 + [ELK] * 8, [BEAR] * 20, known_depth=depth)
    marking = _marking(net, library)
    assert marking["known:me"] == 4 and marking["top:me:4:Elk"] == 1
    marking.update({"trig:me:Thug:0": 1, "gy:me": 1, "gy:me:Thug": 1, "lib:me:Bear": 4, "lib:me:Elk": 4,
                    "lib:me:Thug": 3})
    marking = net.fire(marking, "trigger:me:Thug:0:Thug")  # the Thug on top: five known
    drawn = []
    for _ in range(5):
        marking["drawReq:me"] = 1
        draws = _draws(net, marking)
        assert len(draws) == 1 and draws[0].endswith("@top"), draws
        drawn.append(draws[0])
        marking = net.fire(marking, draws[0])
    assert drawn == ["draw:me:Thug@top", "draw:me:Bear@top", "draw:me:Elk@top", "draw:me:Bear@top", "draw:me:Elk@top"]
