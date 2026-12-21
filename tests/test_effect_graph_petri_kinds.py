"""The creature kind lattice: every kind derived from a card's kind is a target its filter accepts,
whatever order the net made them in, and an effect on the target follows that creature."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    derive_kind,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
OX: dict[str, Any] = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{1}{W}", "power": "1",
                      "toughness": "3", "rules": []}
WEB: dict[str, Any] = {  # Aura: enchanted creature gets +1/+3 and has reach
    "name": "Web", "typeLine": "Enchantment — Aura", "manaCost": "{G}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
              {"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness", "power": {"kind": "integer", "value": 1},
                              "toughness": {"kind": "integer", "value": 3},
                              "objects": {"kind": "attachedPermanent", "attachment": SELF}},
                             {"kind": "grantKeyword", "keyword": "reach",
                              "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}


def _spell(name: str, where: Any, effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{2}{R}",
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                            "candidates": {"kind": "permanents", "where": where}}]},
                       "effects": effects}]}


SEIZE = _spell("Seize", CREATURE, [  # gain control of target creature until end of turn, untap it, haste
    {"kind": "gainControlPermanent", "permanent": TARGET, "controller": CONTROLLER,
     "duration": {"kind": "untilEndOfCurrentTurn"}},
    {"kind": "untapPermanent", "permanent": TARGET},
    {"kind": "grantKeyword", "keyword": "haste", "object": TARGET, "duration": {"kind": "untilEndOfCurrentTurn"}}])
GROUND_KILL = _spell("Ground Kill", {"kind": "and", "operands": [  # destroy target creature without reach
    CREATURE, {"kind": "not", "operand": {"kind": "hasKeyword", "value": "reach"}}]},
    [{"kind": "destroyPermanent", "permanent": TARGET}])


def test_a_target_accepts_a_kind_derived_after_the_spell_was_read() -> None:
    # my spell is read before the opponent's Aura makes `Bear+reach`: it targets that kind too
    net = build_petri_net([SEIZE] * 20, [BEAR] * 10 + [WEB] * 10)
    assert ("opponent", "Bear+reach") in net.kinds
    assert "cast:me:Seize@Bear+reach" in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Bear+reach": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "hand:me:Seize": 1, "hand:me": 1, "mana:me": 3, "mana:me:R": 1})
    after = net.settle(net.fire(marking, "cast:me:Seize@Bear+reach"))
    stolen = next(p.split(":", 2)[2] for p, v in after.items() if v and p.startswith("bf:me:stolen:"))
    info = net.kinds[("me", stolen)]
    assert "reach" in info["keywords"]  # it comes over with its Aura's keyword
    assert info.get("parents", ())[-1:] == ("stolen:Bear",)  # read as derived from the stolen card


def test_a_keyword_given_to_the_target_follows_it_and_nothing_else() -> None:
    net = build_petri_net([SEIZE] * 10 + [OX] * 10, [BEAR] * 20)
    seize = [t for t in net.transitions if t.startswith("cast:me:Seize")]
    assert seize and not any("+haste@" in t for t in seize)  # no haste for each creature of mine


def test_a_keyword_filter_reads_the_kind_s_own_keywords() -> None:
    net = build_petri_net([GROUND_KILL] * 20, [BEAR] * 10 + [WEB] * 10)
    assert "cast:me:Ground Kill@Bear" in net.transitions
    assert not any(t.startswith("cast:me:Ground Kill@Bear+reach") for t in net.transitions)


def test_one_kind_per_card_keywords_and_body_whatever_the_order() -> None:
    net = build_petri_net([OX] * 20, [BEAR] * 20)
    flying = derive_kind(net, "me", "Ox", ["flying"], power=1, toughness=3)
    both = derive_kind(net, "me", flying, ["reach"], power=1, toughness=3)
    reach = derive_kind(net, "me", "Ox", ["reach"], power=1, toughness=3)
    assert derive_kind(net, "me", reach, ["flying"], power=1, toughness=3) == both
    assert net.kinds[("me", both)]["parents"][-1] == "Ox"  # the card's kind stays the root


def test_a_pump_until_end_of_turn_stays_on_a_creature_moved_to_a_derived_kind() -> None:
    from deepdeck_examples.effect_graph.petri import power_of, toughness_of

    net = build_petri_net([BEAR] * 20, [OX] * 20)
    strong = derive_kind(net, "me", "Bear", ["firstStrike"], power=2, toughness=2)
    marking = {"boostEot:me:Bear": 1.0, "toughEot:me:Bear": 1.0, "boostEot:me:" + strong: 2.0}
    info = net.kinds[("me", strong)]
    assert power_of("me", strong, info).value(marking) == 5  # 2, the pump before the grant, the one after
    assert toughness_of("me", strong, info).value(marking) == 3


def test_the_reader_puts_a_stolen_creature_wearing_its_owners_aura_in_its_derived_kind() -> None:
    net = build_petri_net([SEIZE] * 20, [BEAR] * 10 + [WEB] * 10)
    stolen = net.kinds[("me", "stolen:Bear+reach")]
    assert "reach" in stolen["keywords"]

    def card(instance: str, definition: dict[str, Any], **more: Any) -> dict[str, Any]:
        return {"instanceId": instance, "owner": "p2", "controller": "p2", "definition": definition, **more}

    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "exile": [],
                                "battlefield": [card("b1", BEAR, controller="p1", tapped=True)]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "exile": [],
                                "battlefield": [card("w1", WEB, attachedTo="b1")]}],
                   "activePlayerId": "p1", "step": "declareAttackers"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("tapped:me:stolen:Bear+reach") == 1 and not marking.get("tapped:me:stolen:Bear")
