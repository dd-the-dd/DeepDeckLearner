"""Acting while my own trigger waits on the stack (`DEEPDECK_HOLD_PRIORITY`), read from hand-built
Engine IR: "whenever this attacks, you may pay {X}; when you do, return a creature card with mana
value X", and an instant that puts a creature in the graveyard in time."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
CHOSEN = {"kind": "decisionResult", "decisionId": "xValue"}
ONE = {"kind": "integer", "value": 1}


def _removal(name: str, type_line: str) -> dict[str, Any]:
    return {"name": name, "typeLine": type_line, "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}


def _creature(name: str, cost: str, *rules: dict[str, Any], size: str = "2") -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Spirit", "manaCost": cost, "power": size, "toughness": size,
            "rules": list(rules)}


GAIN = {"kind": "gainLife", "amount": ONE, "player": YOU}
SLAY = _removal("Slay", "Instant")
RITE = _removal("Rite", "Sorcery")
SIP = {"name": "Sip", "typeLine": "Instant", "manaCost": "{B}", "rules": [
    {"kind": "spellAbility", "source": SELF, "effects": [GAIN]}]}
WISP = _creature("Wisp", "{1}{B}", size="1")
MOURNED = _creature("Wisp", "{1}{B}", {  # when it dies, you may pay {1} to gain 1 life
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "optionalPayCostPerformEffects", "player": YOU, "declineEffects": [], "effects": [GAIN],
                 "cost": {"kind": "payMana", "manaCost": "{1}"}}]}, size="1")
OGRE = _creature("Ogre", "{2}{R}")
RETURN = {
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "reflexiveTriggerCreated", "object": SELF},
    "declaration": {"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
        "candidates": {"kind": "cards", "zone": {"kind": "graveyard", "player": YOU}, "where": {
            "kind": "and", "operands": [CREATURE, {
                "kind": "compare", "operator": "==", "right": CHOSEN,
                "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}}]}}}]},
    "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "target"},
                 "to": {"kind": "battlefield", "player": YOU, "tapped": False}}]}


def _raiser(**rule: Any) -> dict[str, Any]:
    return _creature("Raiser", "{1}{B}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF}, **rule,
        "effects": [
            {"kind": "chooseNumber", "id": "xValue", "player": YOU, "minimum": {"kind": "integer", "value": 0},
             "maximum": {"kind": "potentialMana", "player": YOU}},
            {"kind": "optionalPayCostPerformEffects", "player": YOU, "declineEffects": [],
             "cost": {"kind": "payMana", "genericAmount": CHOSEN},
             "effects": [{"kind": "createReflexiveTrigger", "source": SELF, "controller": YOU, "ability": RETURN}]}]})


def _waiting(raiser: dict[str, Any], wisp: dict[str, Any]) -> tuple[Any, dict[str, float]]:
    """I attack with the Raiser and its trigger waits; I have a Wisp, {B}{B}{B} and the three spells."""
    net = build_petri_net([c for c in (raiser, SLAY, RITE, SIP, wisp) for _ in range(4)], [OGRE] * 4)
    trigger = next(t for t in net.transitions.values() if t.card == "Raiser" and t.kind == "trigger")
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({trigger.inputs[0][0]: 1, "atk:me:Raiser": 1, "bf:me:Wisp": 1, "creatures:me": 2, "perms:me": 2,
                    "hand:me": 3, "hand:me:Slay": 1, "hand:me:Rite": 1, "hand:me:Sip": 1, "mana:me": 3,
                    "mana:me:B": 3})
    return net, marking


def _moves(net: Any, marking: dict[str, float]) -> dict[str, dict[str, float]]:
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    return {steps[-1].transition: child for steps, child in mover.moves(marking)}


def _slain(net: Any, marking: dict[str, float]) -> set[Any]:
    return {net.transitions[t].provenance.get("target") for t in _moves(net, marking)
            if net.transitions[t].card == "Slay"}


def test_an_instant_in_response_puts_the_card_the_trigger_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = _waiting(_raiser(), WISP)
    before = _moves(net, marking)
    assert before and all(net.transitions[t].kind == "trigger" for t in before)
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    held = _moves(net, marking)
    assert set(before) < set(held)  # it only adds moves
    # not the sorcery, nor the instant that changes nothing the trigger reads
    assert {net.transitions[t].card for t in set(held) - set(before)} == {"Slay"}
    died = next(child for t, child in held.items() if t not in before and child.get("gy:me:Wisp"))
    assert any(child.get("new:me:Wisp") and not child.get("gy:me:Wisp") for child in _moves(net, died).values())


def test_a_trigger_with_a_condition_is_not_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    condition = {"kind": "compare", "operator": ">=", "left": {"kind": "lifeTotal", "player": YOU}, "right": ONE}
    net, marking = _waiting(_raiser(condition=condition), WISP)
    assert not _slain(net, marking)


def test_a_move_that_leaves_another_trigger_waiting_is_not_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    assert "Wisp" in _slain(*_waiting(_raiser(), WISP))
    assert "Wisp" not in _slain(*_waiting(_raiser(), MOURNED))  # its own trigger would resolve first
