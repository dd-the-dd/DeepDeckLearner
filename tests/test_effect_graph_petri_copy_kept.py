"""A spell of mine kept on the stack while I go on acting, and an enter trigger "copy target
instant or sorcery spell you control, you may choose new targets" that copies it, read from
hand-built Engine IR: the copy takes a new target, the original resolves later."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BLINK: dict[str, Any] = {  # exile target creature you control, then return it
    "name": "Blink", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}}]},
               "effects": [{"kind": "exilePermanent", "bind": "exiledObject",
                            "permanent": {"kind": "chosenTargets", "id": "targetPermanent"}},
                           {"kind": "moveCards", "bind": "movedOntoBattlefield",
                            "cards": {"kind": "boundObjects", "binding": "exiledObject"},
                            "to": {"kind": "battlefield", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}},
                                   "tapped": False}}]}]}
COPIER: dict[str, Any] = {  # flash; when it enters, copy target instant or sorcery spell you control
    "name": "Copier", "typeLine": "Creature — Wizard", "manaCost": "{U}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flash"}},
              {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetSpell", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "spells", "controller": CONTROLLER, "where": {"kind": "or", "operands": [
                        {"kind": "cardTypeContains", "value": "Instant"},
                        {"kind": "cardTypeContains", "value": "Sorcery"}]}}}]},
               "effects": [{"kind": "copyStackItem", "controller": CONTROLLER, "mayChooseNewTargets": True,
                            "object": {"kind": "chosenTarget", "id": "targetSpell"}}]}]}
DRAINER: dict[str, Any] = {  # when it enters, each opponent loses 1 life
    "name": "Drainer", "typeLine": "Creature — Cleric", "manaCost": "{1}{B}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "opponentsOf", "player": CONTROLLER}}]}]}
HEALER: dict[str, Any] = {  # when it enters, you gain 3 life
    "name": "Healer", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 3}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _net() -> Any:
    return build_petri_net([BLINK] * 5 + [COPIER] * 5 + [DRAINER] * 5 + [HEALER] * 5, [BEAR] * 20)


def _position(net: Any, **extra: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Drainer": 1, "bf:me:Healer": 1, "creatures:me": 2, "perms:me": 2,
                    "hand:me:Blink": 1, "hand:me:Copier": 1, "hand:me": 2, "mana:me": 2, "mana:me:U": 2,
                    "lib:me": 10, "startLife:opponent": 20, **extra})
    return marking


def test_the_copy_trigger_is_read() -> None:
    net = _net()
    assert not net.unclassified.get("edge:produces:stack")
    assert "cast:me:Blink@Drainer~keep" in net.transitions
    assert "cast:me:Blink@Drainer~release" in net.transitions


def test_a_kept_blink_is_copied_on_a_new_target_then_resolves() -> None:
    net = _net()
    marking = net.settle(net.fire(_position(net), "cast:me:Blink@Drainer~keep"))
    assert marking.get("kept:me:cast:me:Blink@me:Drainer") == 1 and not marking.get("hand:me:Blink")
    assert marking.get("bf:me:Drainer") == 1 and not marking.get("lifeLost:opponent")  # not resolved yet
    passes = [t for t in net.transitions.values() if t.kind == "pass" and t.side == "me"]
    assert not any(net.enabled(marking, t) for t in passes)  # no step ends while it is kept
    copier = next(t for t in net.transitions.values() if t.card == "Copier" and t.kind == "cast"
                  and net.enabled(marking, t))
    marking = net.settle(net.fire(marking, copier))
    copies = [t for t in net.transitions.values() if t.provenance.get("copies") and net.enabled(marking, t)]
    assert {t.provenance.get("target") for t in copies} >= {"Drainer", "Healer"}  # a new target
    healed = next(t for t in copies if t.provenance.get("target") == "Healer")
    marking = net.settle(net.fire(marking, healed))
    assert marking.get("lifeGained:me") == 3 and marking.get("new:me:Healer") == 1  # the copy blinked it
    assert marking.get("kept:me:cast:me:Blink@me:Drainer") == 1  # the original still waits
    assert not marking.get("gy:me:Blink")  # a copy goes to no zone
    released = net.settle(net.fire(marking, "cast:me:Blink@Drainer~release"))
    resolved = net.resolve_held(released)  # the opponent passes
    assert resolved.get("lifeLost:opponent") == 1 and resolved.get("new:me:Drainer") == 1
    assert resolved.get("gy:me:Blink") == 1


def test_with_nothing_kept_the_copy_trigger_does_nothing() -> None:
    net = _net()
    marking = _position(net)
    copier = next(t for t in net.transitions.values() if t.card == "Copier" and t.kind == "cast"
                  and net.enabled(marking, t))
    after = net.settle(net.fire(marking, copier))
    ready = [t for t in net.transitions.values() if t.card == "Copier" and t.kind == "trigger"
             and net.enabled(after, t)]
    assert [t.provenance.get("declined") for t in ready] == [True]


def test_only_keeping_the_blink_for_the_copy_wins() -> None:
    # two of the same creature (tapped: no attack), the opponent at 2: the blink drains 1; the copy
    # on the other one drains 1 more, but only while the blink waits on the stack
    net = _net()
    marking = _position(net, **{"bf:me:Drainer": 0, "tapped:me:Drainer": 2, "bf:me:Healer": 0,
                                "startLife:opponent": 2})
    result = AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=30)
    assert result.status == "proven"
    assert any("~keep" in s.transition for s in result.line[0][0])  # the first move keeps it
    for t in [t for t in net.transitions if "~keep" in t or "~release" in t]:
        del net.transitions[t]  # no keeping: the blink resolves before the copy can see it
    assert AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=30).status == "unproven"  # (no win this turn)
