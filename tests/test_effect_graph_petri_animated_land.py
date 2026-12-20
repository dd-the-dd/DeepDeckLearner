"""A land that becomes a creature until end of turn, read from hand-built Engine IR: a creature kind
of its own while animated (it attacks, it is a creature to count), the land again in cleanup, and
the reader places it there when the Engine shows it with a power."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
EOT = {"kind": "untilEndOfCurrentTurn"}
HAVEN: dict[str, Any] = {  # {3}: it becomes a 4/3 creature with vigilance until end of turn; still a land
    "name": "Haven", "typeLine": "Land", "manaCost": "",
    "rules": [{"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
               "effects": [{"kind": "addMana", "mana": "{C}", "player": {"kind": "controllerOf", "object": SELF}}]},
              {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{3}"}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "addCardType", "cardType": "Creature", "object": SELF, "duration": EOT,
                            "retainExistingTypes": True},
                           {"kind": "modifySubtypeSet", "mode": "all", "object": SELF, "subtypeClass": "creature",
                            "duration": EOT},
                           {"kind": "grantKeyword", "keyword": "vigilance", "object": SELF, "duration": EOT},
                           {"kind": "setBasePowerToughness", "object": SELF, "duration": EOT,
                            "power": {"kind": "integer", "value": 4}, "toughness": {"kind": "integer", "value": 3}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def _pass_to(net: Any, marking: dict[str, float], place: str) -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(place):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking)
                                         if t.kind == "pass" and t.side == "me"))
    raise AssertionError(place)


def test_an_animated_land_is_a_creature_until_end_of_turn() -> None:
    net = build_petri_net([HAVEN] * 10 + [BEAR] * 10, [BEAR] * 20)
    info = net.kinds[("me", "Haven+creature")]
    assert (info["power"], info["toughness"], "vigilance" in info["keywords"]) == (4.0, 3.0, True)
    animate = next(t for t in net.transitions.values() if t.kind == "activate" and t.card == "Haven")
    assert ("bf:me:Haven+creature", 1) in [(p, w.constant()) for p, w in animate.outputs]
    assert not any(p.startswith("powerEot:") for p, _ in animate.outputs)  # a body, not a bonus

    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Haven": 1, "lands:me": 1, "perms:me": 1, "mana:me": 3})
    animated = net.settle(net.fire(net.settle(marking), animate))
    assert animated.get("bf:me:Haven+creature") == 1 and animated.get("creatures:me") == 1
    assert not animated.get("bf:me:Haven")
    attacking = _pass_to(net, animated, "phase:me:declareAttackers")
    assert net.enabled(attacking, net.transitions["attack:me:Haven+creature"])

    ended = _pass_to(net, attacking, "phase:opponent:untap")
    assert ended.get("bf:me:Haven") == 1 and not ended.get("creatures:me")  # the land again
    assert not any(v and p.endswith(":Haven+creature") for p, v in ended.items())


def test_a_tapped_land_cannot_become_an_attacker() -> None:
    net = build_petri_net([HAVEN] * 10 + [BEAR] * 10, [BEAR] * 20)
    animate = next(t for t in net.transitions.values() if t.kind == "activate" and t.card == "Haven")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"tapped:me:Haven": 1, "lands:me": 1, "perms:me": 1, "mana:me": 3})
    assert not net.enabled(net.settle(marking), animate)  # its token is not untapped


def test_the_reader_places_a_land_the_engine_shows_with_a_power_in_its_creature_kind() -> None:
    net = build_petri_net([HAVEN] * 10 + [BEAR] * 10, [BEAR] * 20)
    haven = {"instanceId": "h1", "owner": "p1", "controller": "p1", "definition": HAVEN, "tapped": False}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "exile": [], "battlefield": [haven]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "exile": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "beginningOfCombat",
                   "calculatedStats": {"h1": {"currentPower": 4, "currentToughness": 3, "keywords": ["vigilance"]}}}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("bf:me:Haven+creature") == 1 and not marking.get("bf:me:Haven")
    assert marking.get("creatures:me") == 1 and marking.get("lands:me") == 1
    observation["calculatedStats"] = {"h1": {}}
    plain = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert plain.get("bf:me:Haven") == 1 and not plain.get("creatures:me")
