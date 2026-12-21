"""The reachability prune (`effect_graph/reachable.py`): sound on random playouts, same search."""

from __future__ import annotations

import random
from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Lin,
    PetriNet,
    Transition,
    Unless,
    build_petri_net,
    carried,
    const,
    initial_marking,
    tokens,
)
from deepdeck_examples.effect_graph.reachable import pruned, reachable


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


def damage_spell(name: str, amount: int, candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": candidates, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2)
ZAP = damage_spell("Zap", 2, {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}})
BOLT = damage_spell("Bolt", 3, {"kind": "anyTarget"})


def position(mine: list[str], *, hand: tuple[str, ...] = (), lands: int = 0, their_life: int = 5,
             deck: tuple[dict[str, Any], ...] = (WURM, OX)) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([*deck, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": their_life})
    for name in hand:
        marking[f"hand:me:{name}"] = marking.get(f"hand:me:{name}", 0) + 1
        marking["hand:me"] = marking.get("hand:me", 0) + 1
    if lands:
        marking.update({"bf:me:Mountain": lands, "lands:me": lands})
    return net, marking


def toy() -> PetriNet:
    net = PetriNet(["me", "opponent"])
    net.add(Transition("make", "cast", inputs=[("a", const(1))], outputs=[("b", const(1))]))
    net.add(Transition("orphan", "cast", inputs=[("c", const(1))], outputs=[("b", const(1))]))
    net.add(Transition("capped", "cast", reads=[("b", const(1))], guards=[Guard("b", "<=", const(0))],
                       outputs=[("x", const(1))]))
    net.add(Transition("two", "cast", inputs=[("a", const(2))], outputs=[("y", const(1))]))
    # a need lowered by a place that only grows later (the watch on the weight's places)
    net.add(Transition("cheap", "cast", reads=[("e", Lin(1.0, ((-1.0, "d", False),)))], outputs=[("z", const(1))]))
    net.add(Transition("grow", "cast", reads=[("x", const(1))], outputs=[("d", const(1))]))
    # a transfer moves what its source holds; a weight with a negative floor may take tokens away
    net.add(Transition("move", "cast", reads=[("b", const(1))], transfers=[("f", "g")]))
    net.add(Transition("onG", "cast", inputs=[("g", const(1))], outputs=[("w", carried("b"))]))
    net.add(Transition("onW", "cast", guards=[Guard("w", ">=", const(1))], outputs=[("v", const(1))]))
    # an Unless weight is 0 while its place holds a token: nothing needed
    net.add(Transition("free", "cast", inputs=[("h", Unless("block", const(1)))], outputs=[("u", const(1))]))
    net.add(Transition("blocked", "cast", inputs=[("h", const(1))], outputs=[("u", const(1))]))
    return net


def test_the_closure_keeps_what_can_fire_and_drops_the_rest() -> None:
    net = toy()
    reach = reachable(net, {"a": 1, "f": 1, "block": 1})
    assert reach.transitions == ["make", "capped", "cheap", "grow", "move", "onG", "onW", "free"]
    view = pruned(net, reach, {"a": 1, "f": 1, "block": 1})
    assert list(view.transitions) == reach.transitions
    assert "c" not in view.places and "y" not in view.places and "a" in view.places
    assert net.transitions.keys() >= view.transitions.keys() and len(net.transitions) == 11


def test_a_later_marking_outside_the_intervals_needs_a_wider_view() -> None:
    net = toy()
    first = reachable(net, {"a": 1, "f": 1, "block": 1})
    assert first.covers({"a": 0, "b": 5, "f": 1, "block": 1})
    later = {"a": 2, "f": 1, "block": 1}
    assert not first.covers(later)
    joined = reachable(net, later, start=first)
    assert joined.covers(later) and joined.covers({"a": 1, "f": 1, "block": 1})
    assert "two" in joined.transitions
    assert not first.covers({"a": 1}, unbounded=["c"])
    assert "orphan" in reachable(net, {"a": 1}, unbounded=["c"]).transitions


def _playouts(net: PetriNet, marking: dict[str, float], runs: int, steps: int, seed: int = 7) -> set[str]:
    reach = reachable(net, marking)
    allowed = set(reach.transitions)
    rng = random.Random(seed)
    fired: set[str] = set()
    for _ in range(runs):
        current = dict(marking)
        for _ in range(steps):
            ready = net.enabled_transitions(current)
            if not ready:
                break
            t = rng.choice(ready)
            assert t.id in allowed, t.id
            fired.add(t.id)
            current = net.fire(current, t)
            assert reach.covers(current)
    return fired


def test_every_transition_a_random_playout_fires_is_reachable() -> None:
    net = toy()
    assert _playouts(net, {"a": 1, "f": 1, "block": 1}, 40, 20) >= {"make", "move", "onG", "onW", "free"}
    for mine, hand, lands, deck in ((["Wurm", "Ox"], (), 0, (WURM, OX)),
                                    (["Wurm"], ("Zap",), 1, (WURM, ZAP)),
                                    ([], ("Bolt",), 1, (BOLT,))):
        net, marking = position(mine, hand=hand, lands=lands, deck=deck)
        net.kernel = None
        fired = _playouts(net, marking, 30, 80)
        assert len(fired) > 10
        assert len(reachable(net, marking).transitions) < len(net.transitions)


def test_the_proof_search_is_the_same_on_the_pruned_net() -> None:
    for mine, hand, lands, deck, life in ((["Wurm", "Ox"], (), 0, (WURM, OX), 5),
                                          (["Wurm"], (), 0, (WURM, OX), 5),
                                          (["Wurm"], ("Zap",), 1, (WURM, ZAP), 5),
                                          ([], ("Bolt",), 1, (BOLT,), 3)):
        net, marking = position(mine, hand=hand, lands=lands, deck=deck, their_life=life)
        view = pruned(net, reachable(net, marking), marking)
        assert len(view.transitions) < len(net.transitions)
        searches = AndOrSearch(net, "me"), AndOrSearch(view, "me")
        # the view keeps the whole net's goal relevance: the same relaxation and moves
        assert set(searches[1].me.compiled) == set(searches[0].me.compiled) & set(view.transitions)
        assert set(searches[1].them.compiled) == set(searches[0].them.compiled) & set(view.transitions)
        whole, cut = (s.prove(marking, max_nodes=2000, max_seconds=30) for s in searches)
        assert (cut.status, cut.nodes, cut.evaluations) == (whole.status, whole.nodes, whole.evaluations)
        assert [[s.transition for s in steps] for steps, _ in cut.line] == \
            [[s.transition for s in steps] for steps, _ in whole.line]


def test_a_place_nothing_takes_from_keeps_its_tokens_in_the_need() -> None:
    net = PetriNet(["me", "opponent"])
    net.add(Transition("pay", "cast", inputs=[("mana", tokens("cost"))], outputs=[("done", const(1))]))
    assert reachable(net, {"cost": 2}).transitions == []  # the need stays 2, no mana ever comes
    net.add(Transition("spend", "cast", inputs=[("cost", const(1))], outputs=[("other", const(1))]))
    assert reachable(net, {"cost": 2}).transitions == ["pay", "spend"]  # cost may be spent to 0


def test_a_place_two_inputs_take_may_go_below_zero() -> None:
    net = PetriNet(["me", "opponent"])
    # `enabled` tests each arc alone: 2 cards in hand pass both, the firing leaves -1
    net.add(Transition("discard", "cast", inputs=[("hand", const(1)), ("hand", const(2))]))
    net.add(Transition("debt", "cast", guards=[Guard("x", ">=", Lin(1.0, ((1.0, "hand", False),)))]))  # hand < 0
    marking = {"hand": 2.0}
    after = net.fire(marking, "discard")
    assert after["hand"] == -1.0
    reach = reachable(net, marking)
    assert reach.covers(after) and reach.transitions == ["discard", "debt"]
    net.transitions["discard"].inputs = [("hand", const(3))]
    assert reachable(net, marking).transitions == []
