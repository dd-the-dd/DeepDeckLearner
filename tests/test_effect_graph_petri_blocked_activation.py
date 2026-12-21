"""An ability with no {T} in its cost, activated by a creature in combat: a blocked attacker (held
by its block pair) or one between the two hits of double strike; the pump reaches the damage its
strike deals; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.relaxed import Relaxation

SELF = {"kind": "self"}
ROCK: dict[str, Any] = {"name": "Rock", "typeLine": "Artifact", "types": ["Artifact"], "manaCost": "{1}", "rules": []}
WALL: dict[str, Any] = {"name": "Wall", "typeLine": "Creature — Wall", "types": ["Creature"], "manaCost": "{1}{W}",
                        "power": "0", "toughness": "5", "rules": []}
EATER: dict[str, Any] = {  # sacrifice an artifact: this creature gets +2/+2 until end of turn
    "name": "Eater", "typeLine": "Creature — Gremlin", "types": ["Creature"], "manaCost": "{1}{R}",
    "power": "1", "toughness": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseObjects", "id": "cost0", "quantity": {"kind": "exactly",
                                                                        "value": {"kind": "integer", "value": 1}},
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                                   "controller": {"kind": "controllerOf", "object": SELF}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}],
}


def _net() -> Any:
    return build_petri_net([EATER] * 8 + [ROCK] * 12, [WALL] * 20)


def test_a_blocked_attacker_activates_after_blocks_and_strikes_for_more() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Eater": 1, "bf:me:Rock": 1, "creatures:me": 1, "artifacts:me": 1, "perms:me": 2,
                    "bf:opponent:Wall": 1, "creatures:opponent": 1, "perms:opponent": 1, "attacks:me": 1})
    marking = net.fire(marking, "attack:me:Eater")
    marking = net.fire(marking, "pass:me:declareAttackers")
    marking = net.fire(marking, "block:me:Eater:opponent:Wall")
    assert marking["blockedKind:me:Eater"] == 1 and marking.get("atk:me:Eater", 0) == 0
    pumps = [t for t in net.enabled_transitions(marking) if t.card == "Eater" and t.kind == "activate"]
    assert pumps and all(t.provenance.get("source") == "blockedKind" for t in pumps)
    marking = net.fire(marking, pumps[0])
    assert marking.get("bf:me:Rock", 0) == 0 and marking["boostEot:me:Eater"] == 2
    marking = net.fire(marking, "pass:me:declareBlockers")  # no first strike: straight to combat damage
    marking = net.fire(marking, "strike:me:Eater:opponent:Wall:combatDamage")
    assert marking["dmg:opponent:Wall"] == 3  # its power 1, pumped by 2


def test_the_blocked_and_struck_activations_are_kept_by_the_relaxation() -> None:
    net = _net()
    sources = {t.provenance.get("source") for t in net.transitions.values() if t.card == "Eater" and t.kind == "activate"}
    assert {"blockedKind", "struck", "blocking", "atk"} <= sources
    compiled = Relaxation(net).compiled
    kept = {c.t.provenance.get("source") for c in compiled.values() if c.t.card == "Eater" and c.t.kind == "activate"}
    assert {"blockedKind", "struck"} <= kept
