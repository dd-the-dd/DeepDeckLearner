"""Infect from an Equipment or a poison-conditioned static, and proliferate."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}


def _creature(name: str, power: int, toughness: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Horror", "manaCost": "{2}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


SPIKE: dict[str, Any] = {  # equipped creature gets +1/+1 and has infect; equip {2}
    "name": "Spike", "typeLine": "Artifact — Equipment", "manaCost": "{1}",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD, "modifiers": [
                  {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
                   "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}},
                  {"kind": "grantKeyword", "keyword": "infect",
                   "objects": {"kind": "attachedPermanent", "attachment": SELF}}]},
              {"kind": "keywordAbility", "source": SELF,
               "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{2}"}]}}],
}
BEAR = _creature("Bear", 2, 2)
TRAITOR = _creature("Traitor", 2, 2, {  # has infect while an opponent has a poison counter
    "kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
    "condition": {"kind": "playerQuantifier", "quantifier": "some",
                  "players": {"kind": "opponentsOf", "player": YOU},
                  "condition": {"kind": "compare", "operator": ">=",
                                "left": {"kind": "countPlayerCounters", "counter": "poison",
                                         "player": {"kind": "quantifiedPlayer"}},
                                "right": {"kind": "integer", "value": 1}}},
    "modifiers": [{"kind": "grantKeyword", "keyword": "infect", "objects": SELF}]})
SPREADER = _creature("Spreader", 1, 1, {  # when it dies, proliferate
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "proliferate", "player": YOU}]})


def test_an_equipment_gives_its_keywords_to_the_creature_it_is_on() -> None:
    net = build_petri_net([SPIKE] * 5 + [BEAR] * 15, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Spike": 1, "loose:me:Spike": 1, "bf:me:Bear": 1, "bf:me:Bear+infect": 0,
                    "creatures:me": 1, "perms:me": 2, "equipReq:me:Spike": 1})
    moved = net.settle(net.fire(marking, "attach:me:Spike:loose>Bear"))
    assert moved.get("bf:me:Bear+infect") == 1 and not moved.get("bf:me:Bear")
    assert moved.get("carry:me:Spike:Bear") == 1 and moved.get("boost:me:Bear") == 1


def test_a_poison_counter_gives_the_keyword_and_its_loss_takes_it_back() -> None:
    net = build_petri_net([TRAITOR] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Traitor": 1, "creatures:me": 1, "perms:me": 1})
    assert net.settle(dict(marking)).get("bf:me:Traitor") == 1
    poisoned = net.settle({**marking, "poison:opponent": 1})
    assert poisoned.get("bf:me:Traitor+infect") == 1 and not poisoned.get("bf:me:Traitor")
    cured = net.settle({**poisoned, "poison:opponent": 0})
    assert cured.get("bf:me:Traitor") == 1


def test_proliferate_adds_a_poison_counter_to_a_poisoned_opponent() -> None:
    net = build_petri_net([SPREADER] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"prolif:me": 1, "poison:opponent": 3, "ctr:me:Spreader": 1, "boost:me:Spreader": 1,
                    "tough:me:Spreader": 1})
    after = net.settle(marking)
    assert after.get("poison:opponent") == 4
    if "ctr:me:Spreader" in net.places:  # a kind nothing puts counters on has no counter place
        assert after.get("ctr:me:Spreader") == 2 and after.get("boost:me:Spreader") == 2


def test_proliferate_gives_nothing_new() -> None:
    net = build_petri_net([SPREADER] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking["prolif:me"] = 1
    assert not net.settle(marking).get("poison:opponent")


def test_a_dying_creature_asks_to_proliferate() -> None:
    net = build_petri_net([SPREADER] * 20, [BEAR] * 20)
    assert any(p == "prolif:me" for t in net.transitions.values() for p, _ in t.outputs)


def test_an_unblocked_attacker_gains_the_keyword_when_the_first_poison_lands() -> None:
    net = build_petri_net([TRAITOR] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"atk:me:Traitor": 1, "creatures:me": 1, "perms:me": 1})
    assert net.settle(dict(marking)).get("atk:me:Traitor") == 1
    poisoned = net.settle({**marking, "poison:opponent": 1})
    assert poisoned.get("atk:me:Traitor+infect") == 1 and not poisoned.get("atk:me:Traitor")
