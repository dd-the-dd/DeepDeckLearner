"""The cards known on top of a library, in order: a draw takes the known top card as itself."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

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
