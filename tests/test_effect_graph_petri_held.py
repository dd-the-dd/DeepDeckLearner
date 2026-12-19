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


WARD_RING: dict[str, Any] = {  # when it enters, exile another target creature
    "name": "Ward Ring", "typeLine": "Enchantment", "manaCost": "{1}{W}",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "excludeSource": True, "where": CREATURE}}]},
               "effects": [{"kind": "exilePermanent", "permanent": TARGET}]}]}


def test_an_enter_trigger_whose_target_left_takes_another() -> None:
    net = build_petri_net([WARD_RING] * 20, [MARTYR] * 10 + [BEAR] * 10)
    cast = next(t for t in net.transitions if t.startswith("cast:me:Ward Ring") and t.endswith("Martyr~cast"))
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Martyr": 1, "bf:opponent:Bear": 1, "creatures:opponent": 2, "perms:opponent": 2,
                    "hand:me:Ward Ring": 1, "hand:me": 1, "mana:me": 2, "mana:me:W": 1})
    held = net.settle(net.fire(net.settle(marking), cast))
    answered = net.resolve_held(net.settle(net.fire(held, "act:opponent:Martyr:0")))
    assert answered.get("bf:me:Ward Ring") == 1  # the permanent enters all the same
    assert not answered.get("exile:opponent")
    enabled = {t.id for t in net.enabled_transitions(answered)}
    assert any(t.endswith("@Bear~retarget") for t in enabled)  # its trigger takes the Bear
    assert not any(net.transitions[t].kind == "pass" and net.transitions[t].side == "me" for t in enabled)
    retarget = next(t for t in enabled if t.endswith("@Bear~retarget"))
    after = net.settle(net.fire(answered, retarget))
    assert not after.get("bf:opponent:Bear") and after.get("exile:opponent") == 1


HEALER: dict[str, Any] = {  # tap it: its controller gains 1 life (instant speed)
    "name": "Healer", "typeLine": "Creature — Cleric", "manaCost": "{W}", "power": "0", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tap", "permanent": SELF}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "controllerOf", "object": SELF}}]}]}


def test_an_answer_that_cannot_meet_the_waiting_move_comes_after_it_resolves() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node

    net = build_petri_net([EXILE] * 20, [MARTYR] * 10 + [HEALER] * 10)
    search = AndOrSearch(net, "me")
    on_martyr = "held:me:cast:me:Banish@opponent:Martyr"
    # tapping the other creature for life commutes with the exile and with the sacrifice
    assert search._deferred.get(on_martyr) == frozenset({"act:opponent:Healer:0"})
    # not past a spell aimed at the creature it taps
    assert "act:opponent:Healer:0" not in search._deferred.get("held:me:cast:me:Banish@opponent:Healer", frozenset())

    start = _start(net)
    start.update({"bf:opponent:Healer": 1, "creatures:opponent": 2, "perms:opponent": 2})
    held = net.settle(net.fire(net.settle(start), "cast:me:Banish@Martyr~cast"))
    (_, after), *answers = search.their_children(Node(held, mine=False), Landmarks(), frozenset())
    played = {steps[-1].transition for steps, _ in answers}
    assert "act:opponent:Martyr:0" in played and "act:opponent:Healer:0" not in played
    # they pass: the exile resolves, then they may still tap it before I act
    assert not after.mine and after.resolved == (on_martyr,) and after.marking.get("exile:opponent") == 1
    (_, mine), *later = search.their_children(after, Landmarks(), frozenset())
    assert mine.mine and mine.marking.get("exile:opponent") == 1
    tapped = next(child for steps, child in later if steps[-1].transition == "act:opponent:Healer:0")
    assert tapped.marking.get("tapped:opponent:Healer") == 1 and tapped.marking.get("exile:opponent") == 1
