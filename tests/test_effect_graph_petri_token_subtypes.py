""""Whenever an <subtype> enters" reads the subtypes of a created token, also when a card of the net
makes token copies with a subtype of their own. Invented cards."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ONE = {"kind": "integer", "value": 1}


def creature(name: str, subtype: str, *rules: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {subtype}", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
            "rules": list(rules)}


def subtype(value: str) -> dict[str, Any]:
    return {"kind": "subtypeContains", "value": value}


def warden(value: str) -> dict[str, Any]:
    """Whenever a <value> enters under your control, you gain 4 life; whenever one dies, a 1/1 Sprite."""
    return creature("Warden", "Cleric", {
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "permanentEntered", "player": YOU, "where": subtype(value)},
        "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 4}, "player": YOU}]}, {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "player": YOU, "where": subtype(value)},
        "effects": [{"kind": "createTokens", "controller": YOU, "quantity": ONE, "token": {
            "types": ["Creature"], "subtypes": ["Sprite"], "colors": ["White"], "abilities": [],
            "power": ONE, "toughness": ONE}}]})


MIMIC = creature("Mimic", "Shade", {  # whenever another nontoken creature you control dies, a copy that is also an Ooze
    "kind": "triggeredAbility", "source": SELF,
    "event": {"kind": "permanentDied", "player": YOU, "excludeSource": True, "where": {"kind": "and", "operands": [
        {"kind": "cardTypeContains", "value": "Creature"}, {"kind": "not", "operand": {"kind": "isToken"}}]}},
    "effects": [{"kind": "optionalAction", "player": YOU,
                 "action": {"kind": "moveCards", "cards": {"kind": "triggeringCard"}, "to": {"kind": "exile"}},
                 "onPerformed": [{"kind": "createTokens", "controller": YOU, "quantity": ONE, "token": {
                     "kind": "copyOf", "object": {"kind": "triggeringPermanent"}, "except": [
                         {"kind": "addSubtypes", "subtypes": ["Ooze"]},
                         {"kind": "setBasePowerToughness", "power": ONE, "toughness": ONE}]}}]}]})
GIANT, BEAR = creature("Giant", "Giant"), creature("Bear", "Bear")


def _fires(net: Any, transition: str) -> bool:
    """Whether `transition` sets off the Warden's enter trigger."""
    return any(p == "trig:me:Warden:0" for p, _ in net.transitions[transition].outputs)


def test_a_token_of_another_subtype_does_not_set_it_off() -> None:
    net = build_petri_net([warden("Giant")] * 5 + [GIANT] * 5 + [MIMIC] * 5, [MIMIC] * 5 + [BEAR] * 15)
    assert not _fires(net, "trigger:me:Warden:1")  # it makes a Sprite
    assert _fires(net, "cast:me:Giant") and not _fires(net, "cast:me:Mimic")


def test_a_token_copy_has_its_card_s_subtypes_and_the_added_one() -> None:
    def copies(value: str, card: str) -> bool:
        net = build_petri_net([warden(value)] * 5 + [GIANT] * 5 + [MIMIC] * 5, [BEAR] * 20)
        return _fires(net, f"trigger:me:Mimic:0@{card}")

    assert copies("Giant", "Giant") and copies("Ooze", "Giant")
    assert not copies("Giant", "Warden") and not copies("Sprite", "Giant")
