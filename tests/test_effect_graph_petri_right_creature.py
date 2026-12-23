"""What an effect does to its target it does to that creature, and to no other: the untap of a
creature an ability gains control of, a bonus whose target must be of a kind and in a place (CR 115.1,
601.2c), and the owner of a creature stolen back (CR 108.3, 400.3). Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
FOE = {"kind": "opponentsOf", "player": YOU}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
TURN = {"kind": "untilEndOfCurrentTurn"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ATTACKING_SAILOR = {"kind": "and", "operands": [{"kind": "isAttacking"}, {"kind": "subtypeContains", "value": "Sailor"}]}
PUMP = {"kind": "modifyPowerToughness", "object": TARGET, "power": {"kind": "integer", "value": 1},
        "toughness": {"kind": "integer", "value": 1}, "duration": TURN}
VENOM = [PUMP, {"kind": "grantKeyword", "keyword": "deathtouch", "object": TARGET, "duration": TURN}]
STEAL = [{"kind": "gainControlPermanent", "permanent": TARGET, "controller": YOU, "duration": TURN},
         {"kind": "untapPermanent", "permanent": TARGET},
         {"kind": "grantKeyword", "keyword": "haste", "object": TARGET, "duration": TURN}]


def _creature(name: str, *rules: dict[str, Any], subtype: str = "Test") -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {subtype}", "types": ["Creature"], "manaCost": "{R}", "power": "2",
            "toughness": "2", "rules": list(rules)}


def _target(where: dict[str, Any], controller: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    candidates = {"kind": "permanents", "where": where, **({"controller": controller} if controller else {}), **more}
    return {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1, "candidates": candidates}]}


def _spell(name: str, declaration: dict[str, Any], effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "types": ["Instant"], "manaCost": "{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": declaration, "effects": effects}]}


def _ability(declaration: dict[str, Any], effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{R}"}],
            "declaration": declaration, "effects": effects}


def _enters(declaration: dict[str, Any], effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
            "declaration": declaration, "effects": effects}


BEAR = _creature("Bear")
MATE = _creature("Mate", subtype="Human Sailor")
RAIDER = _creature("Raider", _ability(_target(CREATURE, FOE), STEAL))
SEIZE = _spell("Seize", _target(CREATURE), STEAL)
LIFT = _spell("Lift", _target(CREATURE), [{"kind": "grantKeyword", "keyword": "flying", "object": TARGET, "duration": TURN}])


def _marking(net: Any, step: str = "main1", active: str = "me", **places: float) -> dict[str, float]:
    marking = initial_marking(net, active=active, step=step)
    marking.update({"mana:me": 1, "mana:me:R": 1})
    for name, n in places.items():
        place = name.replace("__", ":").replace("_", " ")
        marking[place] = n
        zone, side = place.split(":")[:2]
        if zone in {"bf", "tapped", "new", "atk"}:
            for count in (f"creatures:{side}", f"perms:{side}"):
                marking[count] = marking.get(count, 0) + n
        if zone == "hand":
            marking[f"hand:{side}"] = marking.get(f"hand:{side}", 0) + n
    return net.settle(marking)


def _playable(net: Any, marking: dict[str, float], card: str) -> list[Any]:
    return [t for t in net.transitions.values() if t.card == card and t.side == "me" and t.kind in {"cast", "activate"}
            and net.enabled(marking, t)]


def _after(net: Any, marking: dict[str, float], move: Any) -> dict[str, float]:
    return net.resolve_held(net.fire(marking, move))


def test_a_stolen_creature_is_the_one_that_untaps() -> None:
    net = build_petri_net([RAIDER, MATE], [BEAR])
    marking = _marking(net, bf__me__Raider=1, tapped__me__Mate=1, tapped__opponent__Bear=1, bf__opponent__Bear=1)
    moves = _playable(net, marking, "Raider")
    assert moves
    for move in moves:
        after = _after(net, marking, move)
        assert after["bf:me:stolen:Bear"] == 1 and after["tapped:me:Mate"] == 1 and not after.get("bf:me:Mate"), move.id
    # no creature of mine needs to be tapped for it
    assert _playable(net, _marking(net, bf__me__Raider=1, bf__opponent__Bear=1), "Raider")


def test_an_ability_that_untaps_its_source_untaps_nothing_else() -> None:
    ox = _creature("Ox", {**_ability({}, [{"kind": "untapPermanent", "permanent": SELF}]), "declaration": None})
    net = build_petri_net([ox, MATE], [BEAR])
    marking = _marking(net, tapped__me__Ox=1, tapped__me__Mate=1)
    assert all(_after(net, marking, move)["tapped:me:Mate"] == 1 for move in _playable(net, marking, "Ox"))


@pytest.mark.parametrize("card", [
    _spell("Venom", _target(ATTACKING_SAILOR, YOU), VENOM), _spell("Snack", _target(ATTACKING_SAILOR, YOU), [PUMP]),
    _creature("Cox", _ability(_target(ATTACKING_SAILOR, YOU), VENOM)),
    _creature("Bosun", {"kind": "keywordAbility", "ability": {"kind": "flash"}, "source": SELF},
              _enters(_target(ATTACKING_SAILOR, YOU), VENOM))], ids=lambda c: c["name"])
def test_a_bonus_goes_to_a_target_its_filter_accepts_where_it_must_be(card: dict[str, Any]) -> None:
    net = build_petri_net([card, MATE, BEAR], [BEAR])
    own = {f"{'bf' if card['name'] == 'Cox' else 'hand'}__me__{card['name']}": 1}
    enters = card["name"] == "Bosun"  # it enters with or without a target for its trigger
    for places in ({"bf__me__Mate": 1}, {"tapped__me__Mate": 1}, {"new__me__Mate": 1}, {"bf__me__Bear": 1}):
        marking = _marking(net, **own, **places)
        moves = _playable(net, marking, card["name"])
        assert bool(moves) == enters, places
        for move in moves:
            assert not any(p.startswith(("boostEot:", "powerEot:")) or "deathtouch" in p for p, _ in move.outputs), move.id
    marking = _marking(net, "declareAttackers", **own, atk__me__Mate=1, atk__me__Bear=1)
    given = [m for m in _playable(net, marking, card["name"]) if any(p.startswith("boostEot:") for p, _ in m.outputs)]
    assert given and all("Mate" in m.id and "Bear" not in m.id for m in given)


def test_a_bonus_that_may_not_go_to_its_source_or_to_my_side_does_not() -> None:
    cox = _creature("Cox", _ability(_target(CREATURE, YOU, excludeSource=True), VENOM))
    hex_ = _spell("Hex", _target(CREATURE, FOE), [VENOM[1]])
    net = build_petri_net([cox, hex_, MATE], [BEAR])
    grants = {(t.card, t.provenance["kind"]) for t in net.transitions.values() if t.side == "me" and "grant" in t.provenance}
    assert ("Cox", "Mate") in grants and not {("Cox", "Cox"), ("Hex", "Mate"), ("Hex", "Cox")} & grants


def test_a_creature_stolen_back_is_its_owners_own_again() -> None:
    net = build_petri_net([SEIZE, LIFT, MATE], [SEIZE, LIFT, BEAR])
    assert not [kind for _, kind in net.kinds if "stolen:stolen:" in kind]
    marking = _marking(net, active="opponent", bf__me__stolen__Bear=1, hand__opponent__Seize=1)
    marking.update({"mana:opponent": 1, "mana:opponent:R": 1})
    back = net.transitions["cast:opponent:Seize@stolen:Bear"]
    after = _after(net, marking, back)
    assert after["bf:opponent:Bear"] == 1 and after["perms:opponent"] == 1 and not after.get("perms:me")
    dead = net.settle({**after, "bf:opponent:Bear": 0, "blocking:opponent:Bear": 1, "dmg:opponent:Bear": 2})
    died = net.settle(net.fire(dead, "die:opponent:Bear:blocking")) if dead.get("blocking:opponent:Bear") else dead
    assert died["gy:opponent:Bear"] == 1 and not died.get("gy:me") and not died.get("gy:me:Bear")


def test_a_keyword_until_end_of_turn_ends_on_a_creature_stolen_back() -> None:
    net = build_petri_net([SEIZE, LIFT, MATE], [SEIZE, BEAR])  # only my Lift makes a flying Bear
    flying = [kind for q, kind in net.kinds if q == "opponent" and "Bear" in kind and "flying" in net.kinds[(q, kind)]["keywords"]]
    assert flying and all(net.kinds[("opponent", kind)].get("base") == "Bear" for kind in flying)


def test_a_bonus_until_end_of_turn_ends_on_a_stolen_creature() -> None:
    mine = _spell("Boon", _target(CREATURE), VENOM)
    net = build_petri_net([SEIZE, MATE], [mine, BEAR, BEAR])
    given = {kind: info for (q, kind), info in net.kinds.items() if q == "me" and kind.startswith("stolen:Bear+")}
    assert given and all(info.get("base") == "stolen:Bear" for info in given.values())
