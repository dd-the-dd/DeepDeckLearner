"""A spell that gives a target creature "when this creature dies, return it to the battlefield
tapped" until end of turn, read from hand-built Engine IR: a flag on the creature's kind, which its
death spends to bring it back tapped, a new object with its enter triggers."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
WARD: dict[str, Any] = {
    "name": "Ward", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "grantAbility", "object": {"kind": "chosenTarget", "id": "targetPermanent"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "ability": {"kind": "triggeredAbility", "source": SELF,
                                        "event": {"kind": "permanentDied", "object": SELF},
                                        "effects": [{"kind": "moveCards", "cards": {"kind": "eventObject"},
                                                     "to": {"kind": "battlefield", "tapped": True,
                                                            "player": {"kind": "ownerOf", "object": SELF}}}]}}]}]}
CLERIC: dict[str, Any] = {  # when it enters, you gain 2 life
    "name": "Cleric", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 2}}]}]}
ALTAR: dict[str, Any] = {  # sacrifice a creature: draw a card
    "name": "Altar", "typeLine": "Artifact", "manaCost": "{1}",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "sacrificed", "kind": "chooseObjects", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}}]},
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "sacrificed"}}],
               "effects": [{"kind": "drawCards", "player": CONTROLLER, "count": {"kind": "integer", "value": 1}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _position() -> tuple[Any, dict[str, float]]:
    net = build_petri_net([WARD] * 10 + [CLERIC] * 10 + [ALTAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Cleric": 1, "bf:me:Altar": 1, "creatures:me": 1, "artifacts:me": 1, "perms:me": 2,
                    "hand:me:Ward": 1, "hand:me": 1, "mana:me": 1, "mana:me:B": 1, "lib:me": 10})
    return net, marking


def test_the_spell_flags_the_target_kind() -> None:
    net, marking = _position()
    cast = net.transitions["cast:me:Ward@diesReturnTapped:Cleric"]
    assert ("granted:me:diesReturnTapped:Cleric", 1.0) in [(p, w.constant()) for p, w in cast.outputs]
    assert "cast:me:Ward" not in net.transitions  # its target is not optional
    after = net.settle(net.fire(marking, cast))
    assert after["granted:me:diesReturnTapped:Cleric"] == 1


def test_a_flagged_creature_sacrificed_returns_tapped_with_its_enter_trigger() -> None:
    net, marking = _position()
    marking = net.settle(net.fire(marking, "cast:me:Ward@diesReturnTapped:Cleric"))
    ready = [t for t in net.transitions.values() if t.card == "Altar" and net.enabled(marking, t)]
    assert ready and all(t.provenance.get("returns") == "Cleric" for t in ready)  # it must return
    after = net.settle(net.fire(marking, ready[0]))
    assert after.get("tapped:me:Cleric") == 1 and not after.get("bf:me:Cleric")
    assert not after.get("gy:me:Cleric") and not after.get("granted:me:diesReturnTapped:Cleric")
    assert after.get("lifeGained:me") == 2  # its enter trigger
    assert after.get("drawReq:me", 0) + after.get("hand:me", 0) >= 1  # the sacrifice's effect too
    # the new object has no trigger: sacrificed again, it stays in the graveyard
    again = next(t for t in net.transitions.values() if t.card == "Altar" and net.enabled(after, t))
    assert not again.provenance.get("returns")
    gone = net.settle(net.fire(after, again))
    assert gone.get("gy:me:Cleric") == 1 and not gone.get("tapped:me:Cleric")


def test_without_the_flag_it_just_dies() -> None:
    net, marking = _position()
    ready = [t for t in net.transitions.values() if t.card == "Altar" and net.enabled(marking, t)]
    assert ready and not any(t.provenance.get("returns") for t in ready)


PYRE: dict[str, Any] = {  # sacrifice a creature: destroy target creature
    "name": "Pyre", "typeLine": "Artifact", "manaCost": "{1}",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   *ALTAR["rules"][0]["declaration"]["decisions"],
                   {"id": "target", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "costs": ALTAR["rules"][0]["costs"],
               "effects": [{"kind": "destroyPermanent", "object": {"kind": "chosenTarget", "id": "target"}}]}]}


def _pyre(ward: bool, **more: float) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([WARD] * 10 + [CLERIC] * 10 + [PYRE] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Cleric": 1, "bf:me:Pyre": 1, "creatures:me": 1, "artifacts:me": 1, "perms:me": 2,
                    "hand:me:Ward": 1, "hand:me": 1, "mana:me": 1, "mana:me:B": 1, "lib:me": 10,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1, **more})
    if ward:
        marking = net.settle(net.fire(marking, "cast:me:Ward@diesReturnTapped:Cleric"))
    return net, marking


def test_a_flagged_creature_returns_when_the_move_it_is_sacrificed_for_kills_another() -> None:
    net, marking = _pyre(ward=True)
    kills = [t for t in net.transitions.values()
             if t.card == "Pyre" and t.provenance.get("target") == "Bear" and net.enabled(marking, t)]
    assert kills and all(t.provenance.get("returns") == "Cleric" for t in kills)  # it must return
    after = net.settle(net.fire(marking, kills[0]))
    assert after.get("tapped:me:Cleric") == 1 and after.get("creatures:me") == 1
    assert not after.get("gy:me:Cleric") and not after.get("granted:me:diesReturnTapped:Cleric")
    assert after.get("lifeGained:me") == 2  # its enter trigger
    assert after.get("gy:opponent:Bear") == 1 and not after.get("bf:opponent:Bear")


def test_without_the_flag_both_creatures_stay_dead() -> None:
    net, marking = _pyre(ward=False)
    kills = [t for t in net.transitions.values()
             if t.card == "Pyre" and t.provenance.get("target") == "Bear" and net.enabled(marking, t)]
    assert kills and not any(t.provenance.get("returns") for t in kills)
    after = net.settle(net.fire(marking, kills[0]))
    assert after.get("gy:me:Cleric") == 1 and after.get("gy:opponent:Bear") == 1


def test_a_spell_that_also_pumps_its_target_makes_each_returning_move_once() -> None:
    # its target is one cast per zone the creature may be in, all of them the same flag
    ability = WARD["rules"][0]
    pump = {"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "targetPermanent"},
            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 0},
            "duration": {"kind": "untilEndOfCurrentTurn"}}
    boon = {**WARD, "name": "Boon", "rules": [{**ability, "effects": [pump, *ability["effects"]]}]}
    net = build_petri_net([boon] * 10 + [CLERIC] * 10 + [ALTAR] * 10, [BEAR] * 20)
    pumped = ("me", "Cleric+pump+2+0")
    assert sum(t.card == "Boon" and t.provenance.get("targetKind") == pumped for t in net.transitions.values()) > 1
    back = [t for t in net.transitions.values() if t.card == "Altar" and t.provenance.get("returns") == pumped[1]]
    assert back and not any("#" in t.id or ":granted:" in t.id for t in back)
