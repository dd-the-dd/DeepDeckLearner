"""A stolen creature's triggers, and "each opponent who controls no <permanent>", read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
GROVEKIN: dict[str, Any] = {"name": "Grovekin", "typeLine": "Creature — Elf Druid", "manaCost": "{G}", "power": "1",
                            "toughness": "1", "rules": []}
SENTRY: dict[str, Any] = {  # whenever this attacks, each opponent who controls no Elves loses 1 life
    "name": "Sentry", "typeLine": "Creature — Elf Archer", "manaCost": "{G}", "power": "1", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF},
               "effects": [{"kind": "forEachPlayer", "bind": "each", "players": {
                   "kind": "filterPlayers", "players": {"kind": "opponentsOf", "player": CONTROLLER},
                   "where": {"kind": "not", "operand": {
                       "kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1},
                       "left": {"kind": "countPermanents", "player": {"kind": "quantifiedPlayer"},
                                "excludeSource": False, "where": {"kind": "subtypeContains", "value": "Elf"}}}}},
                   "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                                "performer": {"kind": "boundValue", "id": "each"}, "player": CONTROLLER}]}]}]}
SEIZE: dict[str, Any] = {  # gain control of target creature until end of turn, untap it, it gains haste
    "name": "Seize", "typeLine": "Sorcery", "manaCost": "{2}{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "gainControlPermanent", "permanent": TARGET, "controller": CONTROLLER,
                            "duration": {"kind": "untilEndOfCurrentTurn"}},
                           {"kind": "untapPermanent", "permanent": TARGET},
                           {"kind": "grantKeyword", "keyword": "haste", "object": TARGET,
                            "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}


def _attack(net: Any, side: str, kind: str, **places: float) -> Any:
    marking = initial_marking(net, active=side, step="declareAttackers")
    marking.update({f"bf:{side}:{kind}": 1, f"creatures:{side}": 1, f"perms:{side}": 1, f"attacks:{side}": 1, **places})
    marking = net.settle(net.fire(marking, f"attack:{side}:{kind}"))
    card = kind.removeprefix("stolen:")
    if net.transitions[f"trigger:{side}:{card}:0"].urgent:  # an opponent's forced trigger resolves on its own
        return marking
    assert marking.get(f"trig:{side}:{card}:0") == 1  # its attack trigger, its controller's
    return net.settle(net.fire(marking, f"trigger:{side}:{card}:0"))


def test_each_opponent_who_controls_no_elf_loses_life() -> None:
    net = build_petri_net([BEAR] * 10 + [GROVEKIN] * 10, [SENTRY] * 20)
    assert _attack(net, "opponent", "Sentry").get("lifeLost:me") == 1
    assert not _attack(net, "opponent", "Sentry", **{"bf:me:Grovekin": 1}).get("lifeLost:me")


def test_a_stolen_creature_keeps_its_attack_trigger() -> None:
    net = build_petri_net([SEIZE] * 10 + [BEAR] * 10, [SENTRY] * 20)
    assert ("me", "Sentry") not in net.kinds  # walked as mine, with no kind of its own
    marking = _attack(net, "me", "stolen:Sentry")
    assert marking.get("lifeLost:opponent") == 1 and not marking.get("lifeLost:me")
    assert not _attack(net, "me", "stolen:Sentry", **{"bf:opponent:Sentry": 1}).get("lifeLost:opponent")


def test_a_stolen_earthbent_land_comes_back_to_its_owner() -> None:
    land = {"kind": "chosenTarget", "id": "earthbendLand"}
    island = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
    cub = {"name": "Cub", "typeLine": "Creature — Badger", "manaCost": "{G}", "power": "2", "toughness": "2", "rules": [{
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
        "effects": [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1}, "permanent": land},
                    {"kind": "emitAbilitySignal", "abilityId": "earthbend", "player": CONTROLLER}],
        "declaration": {"kind": "castingDeclaration", "decisions": [{
            "kind": "chooseTargets", "id": "earthbendLand", "minimum": 1, "maximum": 1,
            "candidates": {"kind": "permanents", "controller": CONTROLLER,
                           "where": {"kind": "cardTypeContains", "value": "Land"}}}]}}]}
    net = build_petri_net([SEIZE], [cub, island])  # (the land's card is the opponent's only)
    kind = "Island+earth"
    start = initial_marking(net, active="me", step="main1")
    start.update({f"bf:opponent:{kind}": 1, f"boost:opponent:{kind}": 1, f"tough:opponent:{kind}": 1,
                  "lands:opponent": 1, "creatures:opponent": 1, "perms:opponent": 1,
                  "hand:me": 1, "hand:me:Seize": 1, "mana:me": 3, "mana:me:R": 3})
    stolen = net.settle(net.fire(start, f"cast:me:Seize@{kind}"))
    assert (stolen[f"bf:me:stolen:{kind}"], stolen["lands:me"], stolen.get("lands:opponent", 0)) == (1, 1, 0)
    blocking = {**stolen, f"blocking:me:stolen:{kind}": 1, f"dmg:me:stolen:{kind}": 5}
    del blocking[f"bf:me:stolen:{kind}"]
    back = net.settle(blocking)
    assert (back["tapped:opponent:Island"], back["lands:opponent"], back["perms:opponent"]) == (1, 1, 1)
    assert not any(back.get(p) for p in ("lands:me", "creatures:me", "perms:me", "gy:me:Island", "gy:opponent:Island"))
