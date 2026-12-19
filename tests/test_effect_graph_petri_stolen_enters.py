"""A creature put onto the battlefield from the opponent's graveyard under my control has its enter
triggers, seen from my side; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
BOUNCER: dict[str, Any] = {  # when it enters, return target creature an opponent controls to its owner's hand
    "name": "Bouncer", "typeLine": "Creature — Wizard", "manaCost": "{2}{U}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "enterBattlefield", "object": {"kind": "self"}},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "opponentsOf", "player": CONTROLLER},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "returnToOwnersHand", "object": {"kind": "chosenTarget", "id": "targetPermanent"}}]}],
}
MOCKERY: dict[str, Any] = {  # put target creature card from an opponent's graveyard onto the battlefield under your control;
    # sacrifice it at the beginning of the next end step
    "name": "Mockery", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "card", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "cards", "owner": {"kind": "opponentsOf", "player": CONTROLLER},
                                   "zone": {"kind": "anyGraveyard"},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "moveCards", "bind": "moved", "cards": {"kind": "chosenTargets", "id": "card"},
                            "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}},
                           {"kind": "installDelayedStepTrigger", "step": "endStep", "controller": CONTROLLER,
                            "captureBindings": ["moved"], "effects": [{"kind": "sacrificePermanent", "permanent": {
                                "kind": "singleBoundObject", "binding": "moved"}}]}]}],
}


def test_a_stolen_creatures_enter_trigger_is_aimed_from_its_new_controllers_side() -> None:
    net = build_petri_net([MOCKERY] * 10 + [BEAR] * 10, [BOUNCER] * 10 + [BEAR] * 10)
    bounce = net.transitions["cast:me:Mockery:Bouncer@Bear"]
    assert ("hand:opponent:Bear", 1.0) in [(p, w.value({})) for p, w in bounce.outputs]  # the opponent's Bear
    assert not [t for t in net.transitions if t.startswith("cast:me:Mockery:Bouncer@") and "hand:me:Bear" in
                {p for p, _ in net.transitions[t].outputs}]  # never one of mine
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Mockery": 1, "mana:me": 1, "mana:me:B": 1, "gy:opponent": 1,
                    "gy:opponent:Bouncer": 1, "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    marking = net.fire(marking, bounce)
    assert marking.get("bf:opponent:Bear", 0) == 0 and marking["hand:opponent:Bear"] == 1
    assert marking["new:me:stolen:Bouncer"] == 1


def test_a_delayed_sacrifice_is_not_made_as_the_spell_resolves() -> None:
    net = build_petri_net([MOCKERY] * 10 + [BEAR] * 10, [BOUNCER] * 10 + [BEAR] * 10)
    for t in net.transitions.values():
        if t.card == "Mockery" and t.kind == "cast":
            assert "perms:me" not in {p for p, _ in t.inputs}, t.id
