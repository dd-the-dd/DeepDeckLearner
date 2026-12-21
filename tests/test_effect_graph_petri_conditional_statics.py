"""Statics whose condition the net reads, from hand-built Engine IR: a creature's own keywords
while its controller has lost life this turn, its own +N/+N and keyword while its graveyard holds
four card types (delirium), and an anthem on every creature its controller has, an unlisted
token included."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}


def integer(n: int) -> dict[str, Any]:
    return {"kind": "integer", "value": n}


def at_least(left: dict[str, Any], n: int) -> dict[str, Any]:
    return {"kind": "compare", "left": left, "operator": ">=", "right": integer(n)}


BAT: dict[str, Any] = {  # has flying and vigilance as long as you've lost life this turn
    "name": "Bat", "typeLine": "Creature — Bat", "manaCost": "{1}{B}", "power": "2", "toughness": "1",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
               "condition": at_least({"kind": "lifeLostThisTurn", "player": CONTROLLER}, 1),
               "modifiers": [{"kind": "grantKeyword", "keyword": "flying", "objects": SELF},
                             {"kind": "grantKeyword", "keyword": "vigilance", "objects": SELF}]}]}
ALTAR: dict[str, Any] = {  # pay 1 life: draw a card
    "name": "Altar", "typeLine": "Artifact", "manaCost": "{1}",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "payLife", "amount": integer(1), "player": CONTROLLER}],
               "effects": [{"kind": "drawCards", "count": integer(1), "player": CONTROLLER}]}]}


def test_a_keyword_while_its_controller_has_lost_life_this_turn_comes_with_the_loss() -> None:
    net = build_petri_net([BAT] * 5 + [ALTAR] * 5, [BAT] * 10)
    assert not net.unclassified.get("modifier:grantKeyword")
    winged = next(kind for (side, kind), info in net.kinds.items()
                  if side == "me" and info.get("card") == "Bat" and {"flying", "vigilance"} <= info["keywords"])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bat": 1, "bf:me:Altar": 1, "creatures:me": 1, "perms:me": 2, "artifacts:me": 1})
    marking = net.settle(marking)
    assert marking.get("bf:me:Bat") == 1 and not marking.get(f"bf:me:{winged}")
    paid = next(t for t in net.transitions.values() if t.kind == "activate" and t.card == "Altar")
    after = net.settle(net.fire(marking, paid))  # pays the life
    assert after.get(f"bf:me:{winged}") == 1 and not after.get("bf:me:Bat")
    hit = net.settle({**marking, "lifeLost:me": 3})  # damage taken
    assert hit.get(f"bf:me:{winged}") == 1
    # a new turn: the loss so far is the turn's start (`lostAtTurn`), none lost since
    assert net.settle({**hit, "lostAtTurn:me": 3}).get("bf:me:Bat") == 1


DOG: dict[str, Any] = {  # +1/+1 and menace as long as there are four or more card types among cards in your graveyard
    "name": "Dog", "typeLine": "Creature — Zombie Dog", "manaCost": "{1}{B}", "power": "3", "toughness": "2",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
               "condition": at_least({"kind": "countDistinctCardTypes",
                                      "zone": {"kind": "graveyard", "player": CONTROLLER}}, 4),
               "modifiers": [{"kind": "modifyPowerToughness", "objects": SELF, "power": integer(1),
                              "toughness": integer(1)},
                             {"kind": "grantKeyword", "keyword": "menace", "objects": SELF}]}]}
RELIC: dict[str, Any] = {  # cycling {1}
    "name": "Relic", "typeLine": "Artifact", "manaCost": "{3}",
    "rules": [{"kind": "keywordAbility", "source": SELF,
               "ability": {"kind": "cycling", "activationZone": "hand", "cost": {"kind": "payMana", "manaCost": "{1}"},
                           "costs": [{"kind": "discardCard", "card": SELF}],
                           "effects": [{"kind": "drawCards", "count": integer(1), "player": CONTROLLER}]}}]}
GRIND: dict[str, Any] = {  # mill a card
    "name": "Grind", "typeLine": "Sorcery", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "effects": [{"kind": "mill", "count": integer(1), "player": CONTROLLER}]}]}
BOLT: dict[str, Any] = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": []}
WASTES: dict[str, Any] = {"name": "Wastes", "typeLine": "Basic Land", "manaCost": "", "rules": []}


def test_delirium_turns_on_once_a_discard_and_a_mill_bring_the_fourth_card_type() -> None:
    net = build_petri_net([DOG, RELIC, GRIND, GRIND, BOLT, WASTES], [BOLT] * 10)
    assert not net.unclassified.get("modifier:grantKeyword")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Dog": 1, "creatures:me": 1, "perms:me": 1,
                    "gy:me": 2, "gy:me:Bolt": 1, "gy:me:Grind": 1,  # instant, sorcery
                    "hand:me": 2, "hand:me:Relic": 1, "hand:me:Grind": 1,
                    "lib:me": 1, "lib:me:Wastes": 1, "mana:me": 2, "mana:me:B": 2})
    # the static's presence, which the Dog's entering puts there (`_gated_static`)
    marking.update({p: 1 for p in net.places if p.startswith("static:me:Dog:")})
    marking = net.settle(marking)
    assert marking.get("gyTypes:me") == 2 and marking.get("bf:me:Dog") == 1
    cycle = next(t for t in net.transitions.values() if t.kind == "activate" and t.card == "Relic"
                 and net.enabled(marking, t))
    marking = net.settle(net.fire(marking, cycle))
    assert marking.get("gy:me:Relic") == 1 and marking.get("gyTypes:me") == 3  # an artifact
    assert marking.get("bf:me:Dog") == 1 and not marking.get("boost:me:Dog")
    marking = {**marking, "drawReq:me": 0}  # the cycling's draw: not this test's
    grind = next(t for t in net.transitions.values() if t.kind == "cast" and t.card == "Grind"
                 and net.enabled(marking, t))
    marking = net.settle(net.fire(marking, grind))
    for t in [t for t in net.transitions.values() if t.kind == "resolve" and t.card == "Grind"]:
        if net.enabled(marking, t):
            marking = net.settle(net.fire(marking, t))
    assert marking.get("gy:me:Wastes") == 1 and marking.get("gyTypes:me") == 4  # milled: a land
    assert marking.get("bf:me:Dog+menace") == 1 and not marking.get("bf:me:Dog")
    assert marking.get("boost:me:Dog") == 1 and marking.get("tough:me:Dog") == 1


HOPE: dict[str, Any] = {  # as long as you have at least 7 life more than your starting total, creatures you control get +2/+2
    "name": "Hope", "typeLine": "Enchantment", "manaCost": "{W}",
    "rules": [{"kind": "staticAbility", "activeWhile": ON_BATTLEFIELD, "source": SELF,
               "condition": at_least({"kind": "subtract", "left": {"kind": "lifeTotal", "player": CONTROLLER},
                                      "right": {"kind": "startingLifeTotal", "player": CONTROLLER}}, 7),
               "modifiers": [{"kind": "modifyPowerToughness", "power": integer(2), "toughness": integer(2),
                              "objects": {"kind": "permanents", "controller": CONTROLLER,
                                          "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_a_creature_anthem_pumps_an_unlisted_token_made_this_turn_while_its_condition_holds() -> None:
    net = build_petri_net([HOPE] * 5 + [BEAR] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Hope": 1, "mana:me": 1, "mana:me:W": 1,
                    "new:me:unlistedToken": 1, "creatures:me": 1, "perms:me": 1})
    marking = net.settle(net.fire(marking, net.transitions["cast:me:Hope"]))
    assert not marking.get("boost:me:unlistedToken")  # 20 life: no bonus
    marking = net.settle({**marking, "lifeGained:me": 7})
    assert marking.get("boost:me:unlistedToken") == 2 and marking.get("tough:me:unlistedToken") == 2
    assert not marking.get("boost:opponent:unlistedToken")  # its controller's creatures only
