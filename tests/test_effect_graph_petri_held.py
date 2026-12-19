"""A targeted move the other player can answer at instant speed waits on the stack: it is cast,
the answer comes, then it resolves on its target or fizzles when the target is gone."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
MARTYR: dict[str, Any] = {  # sacrifice it: its controller gains 1 life (instant speed)
    "name": "Martyr", "typeLine": "Creature — Cleric", "manaCost": "{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "controllerOf", "object": SELF}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
EXILE = {"name": "Banish", "typeLine": "Sorcery", "manaCost": "{1}{W}",
         "rules": [{"kind": "spellAbility", "source": SELF,
                    "declaration": {"kind": "castingDeclaration", "decisions": [
                        {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                         "candidates": {"kind": "permanents", "where": CREATURE}}]},
                    "effects": [{"kind": "exilePermanent", "permanent": TARGET}]}]}


def _start(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Martyr": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "hand:me:Banish": 1, "hand:me": 1, "mana:me": 2, "mana:me:W": 1})
    return net.settle(marking)


def test_a_target_the_opponent_can_sacrifice_waits_on_the_stack() -> None:
    net = build_petri_net([EXILE] * 20, [MARTYR] * 20)
    assert "cast:me:Banish@Martyr" not in net.transitions  # no atomic exile it could not answer
    cast = "cast:me:Banish@Martyr~cast"
    held = net.settle(net.fire(_start(net), cast))
    assert any(p.startswith("held:me:") for p, v in held.items() if v)
    assert held.get("bf:opponent:Martyr") == 1  # still there while the spell waits

    resolved = net.resolve_held(held)  # no answer: it is exiled
    assert not resolved.get("bf:opponent:Martyr") and resolved.get("exile:opponent") == 1
    assert resolved.get("gy:me:Banish") == 1 and not any(p.startswith("held:") for p in resolved)

    answered = net.settle(net.fire(held, "act:opponent:Martyr:0"))  # sacrificed in response
    fizzled = net.resolve_held(answered)
    assert not fizzled.get("exile:opponent") and fizzled.get("gy:opponent:Martyr") == 1
    assert fizzled.get("gy:me:Banish") == 1  # the spell still goes to the graveyard
    assert not any(p.startswith(("held:", "stack:")) for p, v in fizzled.items() if v)


def test_a_target_nobody_can_answer_for_stays_atomic() -> None:
    net = build_petri_net([EXILE] * 20, [BEAR] * 20)
    assert "cast:me:Banish@Bear" in net.transitions
    assert not net.resolvers


def test_the_search_answers_a_waiting_move_then_resolves_it_when_they_pass() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node

    net = build_petri_net([EXILE] * 20, [MARTYR] * 20)
    search = AndOrSearch(net, "me")
    assert not any(t.kind == "resolve" for t in search.my_moves.forced)  # never a move of mine
    sacrifice = next(i for i, t in enumerate(search.their_moves.choices) if t.id == "act:opponent:Martyr:0")
    assert sacrifice in search._against_held  # it takes the waiting spell's target

    held = net.settle(net.fire(_start(net), "cast:me:Banish@Martyr~cast"))
    node = Node(held, mine=False, blocks_ok=True)
    children = search.their_children(node, Landmarks(), frozenset())
    (_, passed), *answers = children
    assert passed.mine and passed.marking.get("exile:opponent") == 1  # they pass: it resolves
    assert not any(v and p.startswith("held:") for p, v in passed.marking.items())
    answered = next(child for steps, child in answers if steps[-1].transition == "act:opponent:Martyr:0")
    assert not answered.mine and any(v and p.startswith("held:") for p, v in answered.marking.items())
    (_, fizzled), *_ = search.their_children(answered, Landmarks(), frozenset())
    assert fizzled.marking.get("gy:opponent:Martyr") == 1 and not fizzled.marking.get("exile:opponent")
