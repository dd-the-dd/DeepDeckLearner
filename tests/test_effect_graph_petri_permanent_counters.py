"""Counters on a permanent (a charge counter), read from hand-built Engine IR: they are the
permanent's own (`pctr:side:card:counter`), not its controller's. A cost that removes them takes
them from there, a proliferate adds one to them (CR 701.27a), and they leave with the permanent."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
BATTERY: dict[str, Any] = {  # remove three charge counters: draw two cards; {T}: put a charge counter on it
    "name": "Battery", "typeLine": "Artifact", "manaCost": "{2}", "rules": [
        {"kind": "activatedAbility", "source": SELF,
         "costs": [{"kind": "removeCounters", "counter": "charge", "count": {"kind": "integer", "value": 3},
                    "permanent": SELF}],
         "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 2}, "player": YOU}]},
        {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tap", "permanent": SELF}],
         "effects": [{"kind": "putCounters", "counter": "charge", "count": {"kind": "integer", "value": 1},
                      "permanent": SELF}]}]}
SPREAD: dict[str, Any] = {"name": "Spread", "typeLine": "Sorcery", "manaCost": "{U}", "rules": [
    {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "proliferate", "player": YOU}]}]}
PLACE = "pctr:me:Battery:charge"


def _net() -> Any:
    return build_petri_net([BATTERY] * 4 + [SPREAD] * 4, [])


def _observation(counters: dict[str, int]) -> dict[str, Any]:
    battery = {"instanceId": "b1", "controller": "p1", "owner": "p1", "definition": BATTERY, "tapped": True,
               "counters": counters}
    spread = {"instanceId": "s1", "definition": SPREAD}
    return {"players": [{"id": "p1", "life": 20, "hand": [spread], "library": [{}] * 20, "graveyard": [],
                         "battlefield": [battery], "counters": {}},
                        {"id": "p2", "life": 20, "hand": [], "library": [{}] * 20, "graveyard": [],
                         "battlefield": []}],
            "activePlayer": 0, "step": "precombatMain"}


def test_the_ability_is_enabled_only_once_a_proliferate_adds_the_third_counter() -> None:
    net = _net()
    marking = marking_from_decision(net, {"playerId": "p1", "observation": _observation({"charge": 2})})
    assert marking[PLACE] == 2 and not marking.get("counters:me")
    remove = net.transitions["act:me:Battery:0@source:tapped"]
    assert not net.enabled(marking, remove)
    marking.update({"mana:me": 1, "mana:me:U": 1})
    after = net.settle(net.fire(marking, "cast:me:Spread"))
    assert after[PLACE] == 3
    assert net.enabled(after, remove)
    drawn = net.fire(after, remove)
    assert not drawn.get(PLACE) and drawn["drawReq:me"] == 2


def test_its_own_ability_puts_its_counters_and_they_leave_with_it() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Battery": 1, "perms:me": 1, "artifacts:me": 1, PLACE: 1})
    charged = net.fire(marking, "act:me:Battery:1")
    assert charged[PLACE] == 2 and not charged.get("counters:me")
    gone = net.settle({**charged, "tapped:me:Battery": 0})  # the permanent left
    assert not gone.get(PLACE)
