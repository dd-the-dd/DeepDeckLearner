"""Statics whose worth is counted from the game, read from hand-built Engine IR: "as long as you
control a Mountain", a power equal to a count, a bonus for every seven cards, tokens doubled; and an
Aura that enchants only its controller's creatures."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _static(modifiers: list[Any], **more: Any) -> dict[str, Any]:
    return {"kind": "staticAbility", "source": SELF, "modifiers": modifiers, **more}


def _creature(name: str, rules: list[Any], power: str = "1", toughness: str = "1", types: str = "Creature — Cat",
              cost: str = "{G}") -> dict[str, Any]:
    return {"name": name, "typeLine": types, "manaCost": cost, "power": power, "toughness": toughness, "rules": rules}


def _land(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Basic Land — {name}", "rules": []}


def _marking(net: Any, places: dict[str, float]) -> dict[str, float]:
    return net.settle({**initial_marking(net, active="me", step="main1"), "lib:me": 10, "lib:opponent": 10, **places})


def test_a_bonus_while_you_control_a_land_of_a_type_comes_and_goes_with_it() -> None:
    def growing(subtype: str) -> dict[str, Any]:
        return _static([{"kind": "modifyPowerToughness", "objects": SELF, "power": _n(1), "toughness": _n(1)}],
                       condition={"kind": "compare", "operator": ">=", "right": _n(1), "left": {
                           "kind": "countPermanents", "player": CONTROLLER,
                           "where": {"kind": "subtypeContains", "value": subtype}}})

    nacatl = _creature("Wildcat", [growing("Mountain"), growing("Plains")])
    net = build_petri_net([nacatl] * 10 + [_land("Mountain")] * 5 + [_land("Plains")] * 5, [])
    cat = {"creatures:me": 1.0, "perms:me": 1.0, "hand:me": 1.0, "hand:me:Wildcat": 1.0, "mana:me": 1.0, "mana:me:G": 1.0}
    cast = next(t.id for t in net.transitions.values() if t.kind == "cast" and t.card == "Wildcat" and t.side == "me")

    def power(lands: dict[str, float]) -> float:
        after = net.settle(net.fire(_marking(net, {**cat, **lands}), cast))
        return float(after.get("boost:me:Wildcat", 0))

    assert power({}) == 0
    assert power({"tapped:me:Mountain": 1}) == 1  # a tapped Mountain is one
    assert power({"bf:me:Mountain": 2}) == 1
    after = net.settle(net.fire(_marking(net, {**cat, "bf:me:Mountain": 1, "bf:me:Plains": 1}), cast))
    assert after.get("boost:me:Wildcat") == 2 and after.get("tough:me:Wildcat") == 2
    after = net.settle({**after, "bf:me:Plains": 0})  # the Plains left
    assert after.get("boost:me:Wildcat") == 1


def test_a_power_equal_to_the_legendary_creatures_you_control() -> None:
    adaptoid = _creature("Mimic", [_static(
        [{"kind": "setPower", "layer": "7a", "objects": SELF, "power": {
            "kind": "countPermanents", "player": CONTROLLER, "where": {"kind": "and", "operands": [
                {"kind": "isLegendary"}, {"kind": "cardTypeContains", "value": "Creature"}]}}}],
        characteristicDefining=True)], "*", "2", "Legendary Artifact Creature — Robot", "{2}")
    hero = _creature("Hero", [], types="Legendary Creature — Human")
    bear = _creature("Bear", [], types="Creature — Bear")
    net = build_petri_net([adaptoid] * 5 + [hero] * 10 + [bear] * 5, [])
    assert "modifier:setPower" not in net.unclassified
    marking = _marking(net, {"bf:me:Mimic": 1, "bf:me:Hero": 1, "tapped:me:Bear": 1, "creatures:me": 3, "perms:me": 3})
    assert marking.get("boost:me:Mimic") == 2 and not marking.get("tough:me:Mimic")  # itself and the Hero


def test_a_bonus_for_every_seven_cards_is_rounded_down() -> None:
    grown = {"kind": "multiply", "left": _n(2), "right": {
        "kind": "divide", "round": "down", "right": _n(7),
        "left": {"kind": "countCards", "where": None, "zone": {"kind": "graveyard", "player": CONTROLLER}}}}
    net = build_petri_net([_creature("Warlock", [_static(
        [{"kind": "modifyPowerToughness", "objects": SELF, "power": grown, "toughness": _n(0)}])])] * 20, [])
    assert not any(k.startswith("modifier:") for k in net.unclassified)
    board = {"bf:me:Warlock": 1.0, "creatures:me": 1.0, "perms:me": 1.0}
    for cards, bonus in ((0, 0), (6, 0), (7, 2), (13, 2), (14, 4), (21, 6), (49, 14)):
        marking = _marking(net, {**board, "gy:me": cards})
        assert marking.get("boost:me:Warlock", 0) == bonus, cards
        marking = net.settle({**marking, "gy:me": 0})
        assert not marking.get("boost:me:Warlock"), cards


DOUBLER: dict[str, Any] = {
    "name": "Procession", "typeLine": "Enchantment", "manaCost": "{3}{W}", "rules": [_static([
        {"kind": "replaceEventQuantity",
         "event": {"kind": "tokenCreation", "origin": "effect", "player": CONTROLLER},
         "quantity": {"kind": "multiply", "left": _n(2), "right": {"kind": "eventQuantity"}}}])]}
CATS: dict[str, Any] = {
    "name": "Cats", "typeLine": "Sorcery", "manaCost": "{W}", "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "createTokens", "controller": CONTROLLER, "quantity": _n(2),
         "token": {"types": ["Creature"], "subtypes": ["Cat"], "colors": ["White"], "abilities": [],
                   "power": _n(1), "toughness": _n(1)}}]}]}


def test_tokens_are_doubled_once_per_copy_of_the_doubler() -> None:
    net = build_petri_net([DOUBLER] * 10 + [CATS] * 10, [CATS] * 20)
    assert not any(k.startswith("modifier:") for k in net.unclassified)
    presence = dict(net.cards["me:Procession"]["presence"])
    for copies, made in ((0, 2), (1, 4), (2, 8)):
        marking = {**initial_marking(net, active="me", step="main1"), "hand:me": 1, "hand:me:Cats": 1, "mana:me": 1,
                   "mana:me:W": 1, "lib:me": 10, "bf:me:Procession": copies, "perms:me": copies,
                   **{place: copies for place in presence}}
        after = net.settle(net.fire(marking, "cast:me:Cats"))
        assert after.get("creatures:me") == made and after.get("perms:me") == made + copies
        assert sum(n for p, n in after.items() if p.startswith("new:me:")) == made
    # the opponent's tokens are not doubled
    theirs = net.transitions["cast:opponent:Cats"].outputs
    assert sum(w.value({p: 1 for p in presence}) for p, w in theirs if p == "creatures:opponent") == 2


def test_an_aura_on_a_creature_you_control_never_goes_on_theirs() -> None:
    aura = {"name": "Ward", "typeLine": "Enchantment — Aura", "manaCost": "{W}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {
            "kind": "enchant", "controller": CONTROLLER, "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        _static([{"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
                  "power": _n(1), "toughness": _n(1)}])]}
    net = build_petri_net([aura] * 10 + [_creature("Bear", [])] * 10, [_creature("Ogre", [])] * 20)
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Ward"]
    assert casts and not any(":opponent:" in p for t in casts for p, _ in [*t.inputs, *t.reads])
