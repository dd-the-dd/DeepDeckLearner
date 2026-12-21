"""A trigger that works from its card's graveyard (`triggerZone: graveyard`), read from hand-built
Engine IR: "whenever a creature with power 4 or more enters, you may return this Aura from your
graveyard to the battlefield attached to it". The trigger fires once per copy in the graveyard,
only for a creature its filter accepts, and its resolution moves the card from the graveyard onto
that creature."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
ATTACHED = {"kind": "attachedPermanent", "attachment": SELF}
RELIC: dict[str, Any] = {  # an Aura: +1/+1 and trample; returns from the graveyard onto a big creature
    "name": "Relic", "typeLine": "Enchantment — Aura", "manaCost": "{1}{G}",
    "rules": [
        {"kind": "keywordAbility", "source": SELF,
         "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": SELF,
         "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
         "modifiers": [{"kind": "modifyPowerToughness", "objects": ATTACHED,
                        "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}},
                       {"kind": "grantKeyword", "keyword": "trample", "objects": ATTACHED}]},
        {"kind": "triggeredAbility", "source": SELF, "triggerZone": "graveyard",
         "event": {"kind": "permanentEntered", "anyController": True,
                   "where": {"kind": "and", "operands": [
                       {"kind": "cardTypeContains", "value": "Creature"},
                       {"kind": "compare", "operator": ">=", "left": {"kind": "powerOf", "object": {"kind": "candidate"}},
                        "right": {"kind": "integer", "value": 4}}]}},
         "effects": [{"kind": "optionalEffects", "player": CONTROLLER, "effects": [
             {"kind": "moveCards", "cards": SELF, "bind": "returned",
              "from": {"kind": "graveyard", "player": CONTROLLER},
              "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}},
             {"kind": "attachPermanent", "attachment": {"kind": "boundObjects", "binding": "returned"},
              "to": {"kind": "observedEventObject", "event": "permanentEntered"}}]}]},
    ],
}
BRUTE: dict[str, Any] = {"name": "Brute", "typeLine": "Creature — Beast", "manaCost": "{4}{G}",
                         "power": "5", "toughness": "5", "rules": []}
PUP: dict[str, Any] = {"name": "Pup", "typeLine": "Creature — Dog", "manaCost": "{G}",
                       "power": "1", "toughness": "1", "rules": []}
GROVE: dict[str, Any] = {"name": "Grove", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}


def _cast(net: Any, marking: dict[str, float], card: str) -> dict[str, float]:
    move = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.card == card)
    return net.settle(net.fire(marking, move))


def test_a_graveyard_trigger_fires_only_for_a_creature_its_filter_accepts() -> None:
    net = build_petri_net([RELIC] * 4 + [BRUTE] * 4 + [PUP] * 4 + [GROVE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Brute": 1, "hand:me:Pup": 1, "gy:me": 1, "gy:me:Relic": 1,
                    "mana:me": 6, "mana:me:G": 6})
    small = _cast(net, marking, "Pup")
    assert not any(v for p, v in small.items() if p.startswith("trig:me:Relic"))  # power 1: no trigger
    big = _cast(net, small, "Brute")
    assert big["trig:me:Relic:2@Brute"] == 1  # one per copy in the graveyard, for this creature
    returns = {t.id for t in net.enabled_transitions(big) if t.card == "Relic" and t.provenance.get("returns")}
    assert returns == {"trigger:me:Relic:2@Brute^Brute@new"}  # onto the creature that entered
    after = net.settle(net.fire(big, "trigger:me:Relic:2@Brute^Brute@new"))
    assert after["bf:me:Relic"] == 1 and not after.get("gy:me:Relic") and not after.get("gy:me")
    assert after["new:me:Brute+trample"] == 1 and not after.get("new:me:Brute")  # the Aura's keyword, still sick
    declined = net.settle(net.fire(big, "trigger:me:Relic:2@Brute:declined"))  # "you may"
    assert declined["gy:me:Relic"] == 1 and declined["new:me:Brute"] == 1


def test_a_graveyard_trigger_does_not_fire_from_the_battlefield_or_hand() -> None:
    net = build_petri_net([RELIC] * 4 + [BRUTE] * 4 + [GROVE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Brute": 1, "hand:me:Relic": 1, "mana:me": 5, "mana:me:G": 5})
    after = _cast(net, marking, "Brute")
    assert not any(v for p, v in after.items() if p.startswith("trig:me:Relic"))
