"""Two trigger shapes read from hand-built Engine IR: a spell-cast trigger whose event says "a
player" with its own flag (`anyPlayer: true`), and "whenever this becomes blocked, defending
player loses N life" (`permanentBecameBlocked`)."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
INSTANT_OR_SORCERY = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                 {"kind": "cardTypeContains", "value": "Sorcery"}]}
# "Whenever a player casts an instant or sorcery spell that targets only this creature, that
# player copies that spell for each other creature you control": the Engine's shape, the player
# as the event's `anyPlayer` flag
MIRROR: dict[str, Any] = {
    "name": "Mirror", "typeLine": "Creature — Beast", "manaCost": "{3}{R}", "power": "4", "toughness": "5",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "spellCast", "anyPlayer": True, "where": INSTANT_OR_SORCERY,
                         "targets": {"only": True, "anyOf": [SELF]}},
               "effects": [{"kind": "copyStackItem", "object": {"kind": "triggeringStackObject"},
                            "performer": {"kind": "triggeringPlayer"}, "controller": CONTROLLER,
                            "mayChooseNewTargets": False,
                            "forEachOtherTarget": {"anyOf": [
                                {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}]}}]}]}
STEAL: dict[str, Any] = {
    "name": "Steal", "typeLine": "Sorcery", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "gainControlPermanent", "permanent": TARGET, "controller": CONTROLLER}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_a_spell_of_mine_aimed_at_their_creature_triggers_their_copy_for_each_trigger() -> None:
    net = build_petri_net([STEAL] * 20, [MIRROR] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Steal": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1,
                    "bf:opponent:Mirror": 1, "bf:opponent:Bear": 2, "creatures:opponent": 3, "perms:opponent": 3})
    move = next(t for t in net.transitions.values() if t.card == "Steal" and t.provenance.get("copiesForEach")
                and net.enabled(marking, t) and any(p == "bf:opponent:Mirror" for p, _ in t.inputs))
    after = net.settle(net.fire(marking, move))
    # my spell fires their trigger ("a player"); its copies go to my own creatures (the caster's, as
    # the Engine aims them), so only the targeted creature changes control
    assert move.provenance.get("copiesForEach") == "Mirror"
    assert after.get("creatures:me") == 1 and after.get("creatures:opponent") == 2 and after.get("bf:opponent:Bear") == 2
    assert not net.unclassified.get("trigger:spellCast:targets")


ATTACKER: dict[str, Any] = {
    "name": "Raider", "typeLine": "Creature — Minotaur", "manaCost": "{2}{R}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentBecameBlocked", "object": SELF},
               "effects": [{"kind": "loseLife", "player": {"kind": "triggeringPlayer"},
                            "amount": {"kind": "integer", "value": 2}}]}]}
WALL: dict[str, Any] = {"name": "Wall", "typeLine": "Creature — Wall", "manaCost": "{1}", "power": "0",
                        "toughness": "5", "rules": []}


def _to_step(net: Any, marking: dict[str, float], step: str) -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:me:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def test_becoming_blocked_makes_the_defending_player_lose_life_once() -> None:
    net = build_petri_net([ATTACKER], [WALL])
    assert not net.unclassified.get("trigger:permanentBecameBlocked")
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Raider": 1, "creatures:me": 1, "perms:me": 1, "attacks:me": 1,
                    "bf:opponent:Wall": 2, "creatures:opponent": 2, "perms:opponent": 2})
    marking = _to_step(net, net.fire(marking, "attack:me:Raider"), "declareBlockers")
    trigger = next(t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Raider")
    assert not net.enabled(marking, trigger)  # unblocked so far: nothing to resolve
    marking = net.fire(marking, "block:me:Raider:opponent:Wall")
    marking = net.fire(marking, "block:me:Raider:opponent:Wall#help")
    assert marking.get(trigger.inputs[0][0]) == 1  # once, however many creatures block it
    marking = net.fire(marking, trigger.id)
    assert marking.get("lifeLost:opponent") == 2 and not marking.get("lifeLost:me")


THAT_PLAYER = {"kind": "triggeringPlayer"}


def _punisher(event: dict[str, Any], effect: str = "dealDamage", who: str = "recipient") -> dict[str, Any]:
    return {"name": "Punisher", "typeLine": "Enchantment", "manaCost": "{R}", "rules": [
        {"kind": "triggeredAbility", "source": SELF, "event": event,
         "effects": [{"kind": effect, who: THAT_PLAYER, "amount": {"kind": "integer", "value": 2}}]}]}


@pytest.mark.parametrize(("caster", "effect", "who"), [
    ("me", "dealDamage", "recipient"), ("opponent", "dealDamage", "recipient"), ("me", "loseLife", "player"),
    ("opponent", "loseLife", "player")])
def test_whenever_a_player_casts_a_spell_that_player_is_hurt(caster: str, effect: str, who: str) -> None:
    # "deals 2 damage to that player": the one who cast it, its own controller included
    net = build_petri_net([_punisher({"kind": "spellCast", "anyPlayer": True}, effect, who), BEAR], [BEAR])
    marking = initial_marking(net, active=caster, step="main1")
    marking.update({"bf:me:Punisher": 2, "perms:me": 2, f"hand:{caster}:Bear": 1, f"hand:{caster}": 1,
                    f"mana:{caster}": 2, f"mana:{caster}:G": 2})
    after = net.settle(net.fire(marking, f"cast:{caster}:Bear"))
    other = "opponent" if caster == "me" else "me"
    assert after.get(f"lifeLost:{caster}") == 4 and not after.get(f"lifeLost:{other}")


def test_at_each_players_upkeep_that_player_is_hurt() -> None:
    net = build_petri_net([_punisher({"kind": "stepBegan", "player": {"kind": "eachPlayer"}, "step": "upkeep"})], [BEAR])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Punisher": 1, "perms:me": 1, "lib:me": 9, "lib:opponent": 9})
    lost = []
    for _ in range(300):
        marking = net.settle(marking)
        lost.append((marking.get("lifeLost:me", 0), marking.get("lifeLost:opponent", 0)))
        moves = [t for t in net.enabled_transitions(marking) if t.kind in ("pass", "draw")]
        if not moves or lost[-1][0]:
            break
        marking = net.fire(marking, moves[0])
    assert (0, 2) in lost and lost[-1] == (2, 2)  # theirs first, then mine


def test_an_opponent_who_draws_is_the_one_hurt() -> None:
    drains = _punisher({"kind": "cardDrawn", "opponentOfSourceController": True}, "loseLife", "player")
    net = build_petri_net([drains], [BEAR] * 3)
    edges = [t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Punisher"]
    assert edges and all({p for p, _ in t.outputs if p.startswith("lifeLost")} == {"lifeLost:opponent"} for t in edges)


def test_damage_to_each_player_counts_their_own_nonbasic_lands() -> None:
    nonbasic = {"kind": "and", "operands": [{"kind": "not", "operand": {"kind": "typeLineContains", "value": "Basic"}},
                                            {"kind": "cardTypeContains", "value": "Land"}]}
    player = {"kind": "boundValue", "id": "actingPlayer"}
    price = {"name": "Price", "typeLine": "Instant", "manaCost": "{1}{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "forEachPlayer", "bind": "actingPlayer", "players": {"kind": "eachPlayer"}, "effects": [
                {"kind": "dealDamage", "recipient": player, "source": SELF, "amount": {
                    "kind": "multiply", "left": {"kind": "integer", "value": 2},
                    "right": {"kind": "countPermanents", "player": player, "where": nonbasic}}}]}]}]}
    land = {"name": "Pit", "typeLine": "Land", "rules": []}
    swamp = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "rules": []}
    net = build_petri_net([price, land], [land, swamp])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Price": 1, "hand:me": 1, "mana:me": 2, "mana:me:R": 2, "lands:opponent": 3, "perms:opponent": 3,
                    "bf:opponent:Pit": 2, "bf:opponent:Swamp": 1})
    after = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.card == "Price")))
    assert after.get("lifeLost:opponent") == 4 and not after.get("lifeLost:me")
