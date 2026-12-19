"""Dies / leaves-the-battlefield triggers in the Petri net, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def drain(amount: int) -> list[dict[str, Any]]:
    return [{"kind": "loseLife", "amount": {"kind": "integer", "value": amount},
             "player": {"kind": "opponentsOf", "player": CONTROLLER}}]


def creature(name: str, power: int, toughness: int, *rules: dict[str, Any], subtype: str = "Test") -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {subtype}", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


def on(event: dict[str, Any], amount: int) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": {"kind": "self"}, "event": event, "effects": drain(amount)}


def spell(name: str, effect: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [effect]}]}


TARGET = {"kind": "chosenTarget", "id": "target"}
ZAP = spell("Zap", {"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "recipient": TARGET,
                    "source": {"kind": "self"}})
BOUNCE = spell("Bounce", {"kind": "returnToOwnersHand", "object": TARGET})
MARTYR = creature("Martyr", 2, 2, on({"kind": "permanentDied", "object": {"kind": "self"}}, 2))
MOURNER = creature("Mourner", 1, 3, on({"kind": "permanentDied", "excludeSource": True, "player": CONTROLLER,
                                        "where": CREATURE}, 1))
GLOATER = creature("Gloater", 1, 3, on({"kind": "permanentDied", "where": CREATURE,
                                        "player": {"kind": "opponentsOf", "player": CONTROLLER}}, 1))
DRIFTER = creature("Drifter", 2, 2, on({"kind": "permanentLeftBattlefield", "object": {"kind": "self"}}, 3))
ZOMBIE_LORD = creature("Lord", 1, 1, on({"kind": "permanentDied", "player": CONTROLLER,
                                         "where": {"kind": "subtypeContains", "value": "Zombie"}}, 1))
BEAR = creature("Bear", 2, 2)


def move(net: Any, transition: str) -> Any:
    # a move the other player can answer waits on the stack: its effects are its resolution's
    return net.transitions.get(transition) or net.transitions[f"{transition}~resolve"]


def fires(net: Any, transition: str) -> set[str]:
    return {p for p, _ in move(net, transition).outputs if p.startswith("trig:")}


def test_its_own_dies_trigger_fires_on_removal_and_in_combat() -> None:
    net = build_petri_net([MARTYR, BEAR], [ZAP, BEAR])
    assert "trig:me:Martyr:0" in fires(net, "cast:opponent:Zap@Martyr")
    assert any("trig:me:Martyr:0" in fires(net, t) for t in net.transitions if t.startswith("die:me:Martyr:"))
    assert "trig:me:Martyr:0" not in fires(net, "cast:opponent:Zap@Bear")  # another creature died
    assert "trigger:Martyr" not in str(dict(net.unclassified))


def test_the_trigger_resolves_into_its_effect() -> None:
    net = build_petri_net([MARTYR], [ZAP, {"name": "Mountain", "typeLine": "Basic Land — Mountain",
                                            "manaCost": "", "rules": []}])
    marking = initial_marking(net, active="opponent", step="main1", life=20)
    marking.update({"bf:me:Martyr": 1, "creatures:me": 1, "perms:me": 1, "hand:opponent:Zap": 1, "hand:opponent": 1,
                    "mana:opponent:R": 1, "mana:opponent": 1, "window:instant:opponent": 1})
    after = net.fire(marking, "cast:opponent:Zap@Martyr")
    assert after.get("trig:me:Martyr:0") == 1 and after.get("gy:me", 0) == 1
    resolved = net.fire(after, "trigger:me:Martyr:0")
    assert resolved.get("lifeLost:opponent", 0) - marking.get("lifeLost:opponent", 0) == 2


def test_a_watcher_reads_controller_filter_and_another() -> None:
    net = build_petri_net([MOURNER, BEAR, ZAP], [ZAP, BEAR])
    assert "trig:me:Mourner:0" in fires(net, "cast:opponent:Zap@Bear")  # my Bear dies
    assert "trig:me:Mourner:0" not in fires(net, "cast:me:Zap@Bear")  # their Bear dies
    marking = {"bf:me:Mourner": 1, "bf:me:Bear": 1}
    weight = dict(move(net, "cast:opponent:Zap@Mourner").outputs)["trig:me:Mourner:0"]
    assert weight.value(marking) == 0  # "another": its own death does not count
    weight = dict(move(net, "cast:opponent:Zap@Bear").outputs)["trig:me:Mourner:0"]
    assert weight.value(marking) == 1 and weight.value({"bf:me:Mourner": 2, "bf:me:Bear": 1}) == 2


def test_a_watcher_of_the_opponents_creatures() -> None:
    net = build_petri_net([GLOATER, ZAP], [BEAR, ZAP])
    assert "trig:me:Gloater:0" in fires(net, "cast:me:Zap@Bear")
    assert "trig:me:Gloater:0" not in fires(net, "cast:opponent:Zap@Gloater")


def test_leaving_is_not_dying() -> None:
    net = build_petri_net([DRIFTER, MARTYR], [BOUNCE, ZAP])
    assert "trig:me:Drifter:0" in fires(net, "cast:opponent:Bounce@Drifter")  # leaves to hand
    assert "trig:me:Drifter:0" in fires(net, "cast:opponent:Zap@Drifter")  # dying is leaving too
    assert "trig:me:Martyr:0" not in fires(net, "cast:opponent:Bounce@Martyr")  # bounced: it did not die


def test_a_filter_that_does_not_match_does_not_fire() -> None:
    zombie = creature("Ghoul", 2, 2, subtype="Zombie")
    net = build_petri_net([ZOMBIE_LORD, BEAR, zombie], [ZAP])
    assert "trig:me:Lord:0" in fires(net, "cast:opponent:Zap@Ghoul")
    assert "trig:me:Lord:0" not in fires(net, "cast:opponent:Zap@Bear")


def test_a_stolen_creature_does_not_leave_the_battlefield() -> None:
    # a change of control is not leaving the battlefield: no dies trigger (CR 603.6c)
    steal = spell("Borrow", {"kind": "gainControlPermanent", "permanent": TARGET,
                             "duration": {"kind": "untilEndOfCurrentTurn"}})
    net = build_petri_net([steal] * 10 + [ZAP] * 10, [MARTYR] * 20)
    stealing = [t for t in net.transitions.values() if t.id.startswith("cast:me:Borrow@Martyr")]
    assert stealing and not any(place.startswith("trig:") for t in stealing for place, _ in t.outputs)
    assert any(place.startswith("trig:opponent:Martyr") for place, _ in net.transitions["cast:me:Zap@Martyr"].outputs)
