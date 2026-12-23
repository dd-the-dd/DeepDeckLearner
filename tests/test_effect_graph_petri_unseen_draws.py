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


def _asked(draws: int, library: int, theirs: list[dict[str, Any]]) -> tuple[Any, dict[str, float]]:
    """My main phase with nothing that wins but the opponent's `draws` from its library of `library`."""
    net = build_petri_net([{"name": "Rock", "typeLine": "Land", "rules": []}] * 20, theirs)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"drawReq:opponent": draws, "lib:opponent": library, "libSize:opponent": library})
    return net, marking


def test_the_relaxed_world_empties_an_unseen_library_draw_by_draw() -> None:
    from deepdeck_examples.effect_graph.relaxed import INF, Relaxation

    for theirs in ([BEAR] * 20, [BEAR] * 10 + [ELK] * 10):
        net, marking = _asked(3, 2, theirs)
        relaxation = Relaxation(net, "me")
        assert relaxation.evaluate(marking).h < INF  # two draws, and one from the empty library
        # the draws of the opponent's own turns do not count: that is no plan (two draws would read
        # as enough here: the relaxed world spends no request for good)
        assert relaxation.evaluate({**marking, "drawReq:opponent": 1}).h == INF
        assert relaxation.evaluate({**marking, "drawReq:opponent": 0}).h == INF


def test_no_unseen_card_is_chosen_in_the_relaxed_world() -> None:
    from deepdeck_examples.effect_graph.relaxed import Relaxation

    net, _ = _asked(1, 2, [BEAR] * 10 + [ELK] * 10)
    drawn = [c for tid, c in Relaxation(net, "me").compiled.items() if tid.endswith("@unseen")]
    assert len(drawn) == 1 and not any(p.startswith("hand:opponent:") for p, _ in drawn[0].outputs)


def test_the_search_wins_by_a_draw_from_an_unseen_library() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch

    net, marking = _asked(3, 2, [BEAR] * 10 + [ELK] * 10)
    result = AndOrSearch(net, "me").prove(marking, max_nodes=200, max_seconds=20)
    assert result.status == "proven" and result.verified is True


def test_the_relaxed_world_does_not_draw_the_opponents_unseen_cards() -> None:
    from deepdeck_examples.effect_graph.relaxed import Relaxation

    net = build_petri_net([BEAR] * 20, [BEAR] * 10 + [ELK] * 10)
    plan = Relaxation(net, "me").evaluate(_waiting(net)).plan
    assert not [t for t in plan if t.endswith("@unseen")]
