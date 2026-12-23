"""What counts the copies of a card on the battlefield counts them whatever their state (tapped,
arrived this turn, attacking, blocked) and their kind (a creature an Aura gave a keyword): the
"at the beginning of <step>" triggers, the triggers that listen to a cast or a death, and the
bonuses that follow a count. Invented cards, hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _one(value: int = 1) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _creature(name: str, *rules: dict[str, Any], power: int = 2, toughness: int = 2) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}{R}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


def _drains(event: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": event,
            "effects": [{"kind": "gainLife", "player": YOU, "amount": _one()}]}


DRUMMER = _creature("Drummer", _drains({"kind": "stepBegan", "player": YOU, "step": "beginCombat"}))
GARDENER = _creature("Gardener", _drains({"kind": "stepBegan", "player": YOU, "step": "upkeep"}))
MOURNER = _creature("Mourner", _drains({"kind": "permanentDied", "excludeSource": True, "where": CREATURE}))
SCHOLAR = _creature("Scholar", _drains({"kind": "spellCast", "player": YOU,
                                        "where": {"kind": "cardTypeContains", "value": "Instant"}}))
OX = _creature("Ox", toughness=4)
SPARK: dict[str, Any] = {"name": "Spark", "typeLine": "Instant", "manaCost": "{R}", "rules": [
    {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "gainLife", "player": YOU, "amount": _one()}]}]}
DREAD: dict[str, Any] = {
    "name": "Dread", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "grantKeyword", "keyword": "menace",
             "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}


def _net(card: dict[str, Any]) -> Any:
    return build_petri_net([card] * 8 + [DREAD] * 4 + [SPARK] * 4, [card] * 8 + [OX] * 8 + [DREAD] * 4)


def _weight(net: Any, tid: str, place: str, marking: dict[str, float]) -> float:
    return float(sum(w.value(marking) for p, w in net.transitions[tid].outputs if p == place))


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_a_step_trigger_fires_for_every_copy_whatever_its_state_and_kind(side: str) -> None:
    net = _net(DRUMMER)
    trigger, into = f"trig:{side}:Drummer:0", f"pass:{side}:main1"
    enchanted = "Drummer+menace"
    assert (side, enchanted) in net.kinds
    for place in (f"bf:{side}:Drummer", f"tapped:{side}:Drummer", f"new:{side}:Drummer",
                  f"bf:{side}:{enchanted}", f"new:{side}:{enchanted}"):
        assert _weight(net, into, trigger, {place: 1}) == 1, place
    assert _weight(net, into, trigger, {f"bf:{side}:Drummer": 1, f"tapped:{side}:{enchanted}": 1}) == 2
    assert _weight(net, into, trigger, {}) == 0
    # the other player's step is not its controller's
    other = "opponent" if side == "me" else "me"
    assert _weight(net, f"pass:{other}:main1", trigger, {f"bf:{side}:Drummer": 1}) == 0


def test_an_enchanted_creature_still_has_its_combat_trigger_in_the_game() -> None:
    net = _net(DRUMMER)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Drummer+menace": 1, "creatures:me": 1, "perms:me": 2,
                    "enchants:me:Dread:me:Drummer+menace": 1, "bf:me:Dread": 1})
    after = net.settle(net.fire(marking, "pass:me:main1"))
    after = net.resolve_held(after) if net.waiting(after) else after
    assert after.get("lifeGained:me", 0) + after.get("trig:me:Drummer:0", 0) == 1


def test_an_upkeep_trigger_of_a_tapped_creature_fires() -> None:
    net = _net(GARDENER)
    assert _weight(net, "pass:opponent:untap", "trig:opponent:Gardener:0", {"tapped:opponent:Gardener": 1}) == 1


def test_a_cast_and_a_death_are_heard_by_a_blocked_or_enchanted_creature() -> None:
    net = _net(SCHOLAR)
    cast = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Spark" and t.side == "me")
    heard = [t.id for t in (cast, *net.transitions.values()) if any(p == "trig:me:Scholar:0" for p, _ in t.outputs)]
    pair = next(p for p, held in sorted(net.pairs.items()) if held == ("me", "Scholar"))
    for place in ("atk:me:Scholar", "struck:me:Scholar", "done:me:Scholar", pair, "bf:me:Scholar+menace"):
        assert heard and all(_weight(net, tid, "trig:me:Scholar:0", {place: 1}) == 1 for tid in heard), place

    net = _net(MOURNER)
    dies = next(t.id for t in net.transitions.values() if t.kind == "die" and t.side == "opponent" and t.card == "Ox"
                and any(p == "trig:me:Mourner:0" for p, _ in t.outputs))
    pair = next(p for p, held in sorted(net.pairs.items()) if held == ("me", "Mourner"))
    assert _weight(net, dies, "trig:me:Mourner:0", {pair: 1}) == 1  # blocked, it still sees the death
    assert _weight(net, dies, "trig:me:Mourner:0", {"done:me:Mourner": 1}) == 1


def test_a_count_does_not_drop_when_a_permanent_taps_or_is_blocked() -> None:
    count = {"kind": "countPermanents", "controller": YOU, "where": {"kind": "subtypeContains", "value": "Test"}}
    giant = _creature("Giant", {"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "modifyPowerToughness", "objects": SELF, "power": count, "toughness": count}]})
    net = _net(giant)
    pair = next(p for p, held in sorted(net.pairs.items()) if held == ("me", "Giant"))
    counted = [w for w in net.counted.values() if w.value({"bf:me:Giant": 1}) == 1]
    assert counted
    for place in ("tapped:me:Giant", "done:me:Giant", pair, "new:me:Giant+menace"):
        assert all(w.value({place: 1}) == 1 for w in counted), place
