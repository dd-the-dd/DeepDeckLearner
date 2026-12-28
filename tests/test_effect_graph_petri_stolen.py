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


def _earthbender() -> tuple[dict[str, Any], dict[str, Any]]:
    """A creature that earthbends a land when it enters, and a land."""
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
    return cub, island


def test_a_stolen_earthbent_land_comes_back_to_its_owner() -> None:
    net = build_petri_net([SEIZE], [*_earthbender()])  # (the land's card is the opponent's only)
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


SHOOT: dict[str, Any] = {  # destroy target creature
    "name": "Shoot", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [{"kind": "destroyPermanent", "permanent": TARGET}],
               "declaration": SEIZE["rules"][0]["declaration"]}]}


def _taken(net: Any, kind: str, land: bool = False) -> dict[str, float]:
    """`kind` of the opponent's under my control, the opponent holding Shoot and its mana."""
    marking = initial_marking(net, active="me", step="main1")
    marking.update({f"bf:me:stolen:{kind}": 1, f"boost:me:stolen:{kind}": 1, f"tough:me:stolen:{kind}": 1, "creatures:me": 1,
                    "perms:me": 1, "lands:me": int(land), "hand:opponent": 1, "hand:opponent:Shoot": 1, "mana:opponent": 1,
                    "mana:opponent:R": 1})
    return marking


def _shot(net: Any, marking: dict[str, float], kind: str) -> dict[str, float]:
    shots = [t.id for t in net.transitions.values() if t.card == "Shoot" and t.side == "opponent" and t.kind == "cast"
             and t.provenance.get("target") == f"stolen:{kind}" and net.enabled(marking, t)]
    assert shots, "no shot at it"
    out: dict[str, float] = net.resolve_held(net.settle(net.fire(marking, shots[0])))
    return out


def test_a_stolen_creature_dies_in_its_owners_graveyard() -> None:
    net = build_petri_net([SEIZE], [BEAR, SHOOT])
    after = _shot(net, _taken(net, "Bear"), "Bear")
    assert (after["gy:opponent:Bear"], after["gy:opponent"]) == (1, 2)  # and the spell
    assert not any(after.get(p) for p in ("gy:me", "gy:me:Bear", "creatures:me", "perms:me"))


def test_its_owner_can_target_a_stolen_earthbent_land() -> None:
    net = build_petri_net([SEIZE], [*_earthbender(), SHOOT])
    after = _shot(net, _taken(net, "Island+earth", land=True), "Island+earth")
    assert (after["tapped:opponent:Island"], after["lands:opponent"], after["gy:opponent"]) == (1, 1, 1)
    assert not any(after.get(p) for p in ("lands:me", "creatures:me", "perms:me", "gy:opponent:Island"))


def test_a_sweep_puts_each_creature_in_its_owners_graveyard() -> None:
    wrath = {"name": "Wrath", "typeLine": "Sorcery", "manaCost": "{W}", "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "destroyPermanent", "permanent": {"kind": "eachPermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}]}
    net = build_petri_net([SEIZE, wrath, GROVEKIN], [BEAR])
    marking = {**_taken(net, "Bear"), "bf:me:Grovekin": 1, "creatures:me": 2, "perms:me": 2,
               "hand:me": 1, "hand:me:Wrath": 1, "mana:me": 1, "mana:me:W": 1}
    after = net.resolve_held(net.settle(net.fire(marking, next(
        t.id for t in net.transitions.values() if t.card == "Wrath" and t.kind == "cast" and net.enabled(marking, t)))))
    assert (after["gy:opponent:Bear"], after["gy:opponent"], after["gy:me:Grovekin"], after["gy:me"]) == (1, 1, 1, 2)
    assert not after.get("creatures:me")
