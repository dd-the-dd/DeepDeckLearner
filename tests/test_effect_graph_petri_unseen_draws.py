"""The opponent draws from a library I have not seen: any card of its list, one draw each."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking


def _creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}", "power": "2", "toughness": "2",
            "rules": []}


BEAR, ELK = _creature("Bear"), _creature("Elk")


def _waiting(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"drawReq:opponent": 1, "lib:opponent": 30, "libSeen:opponent": 0})
    return marking


def test_an_unseen_draw_may_be_any_card_of_the_list() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 10 + [ELK] * 10)
    enabled = {t.id for t in net.enabled_transitions(_waiting(net))}
    assert {"draw:opponent:Bear@unseen", "draw:opponent:Elk@unseen"} <= enabled
    after = net.fire(_waiting(net), "draw:opponent:Elk@unseen")
    assert after.get("hand:opponent:Elk") == 1 and not after.get("drawReq:opponent") and after["lib:opponent"] == 29


def test_a_seen_library_draws_its_known_cards_only() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 10 + [ELK] * 10)
    marking = {**_waiting(net), "lib:opponent": 2, "libSeen:opponent": 2}
    assert not [t.id for t in net.enabled_transitions(marking) if t.id.endswith("@unseen")]


def test_my_own_draws_are_unchanged() -> None:
    net = build_petri_net([BEAR] * 10 + [ELK] * 10, [BEAR] * 20)
    assert not [t for t in net.transitions if t.startswith("draw:me:") and t.endswith("@unseen")]


def test_the_relaxed_world_does_not_draw_the_opponents_unseen_cards() -> None:
    from deepdeck_examples.effect_graph.relaxed import Relaxation

    net = build_petri_net([BEAR] * 20, [BEAR] * 10 + [ELK] * 10)
    plan = Relaxation(net, "me").evaluate(_waiting(net)).plan
    assert not [t for t in plan if t.endswith("@unseen")]
