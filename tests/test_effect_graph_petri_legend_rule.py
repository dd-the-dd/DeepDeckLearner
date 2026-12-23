"""The legend rule (CR 704.5j): of two legendary permanents of one name under one controller, one goes
to its owner's graveyard. Read from hand-built Engine IR."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game
from test_effect_graph_petri_borrowed_returns import SEIZE
from test_effect_graph_petri_event_card import MOURNER

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.net_planner import NetPlannerAgent

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
FOE = {"kind": "opponentsOf", "player": YOU}
FLAG = "approxLegend"
DIES = {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
        "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": FOE}]}
STURDY = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "indestructible"}}


def _creature(name: str, *rules: dict[str, Any], types: str = "Legendary Creature — Test") -> dict[str, Any]:
    return {"name": name, "typeLine": types, "types": ["Creature"], "manaCost": "{W}", "power": "2", "toughness": "2",
            "rules": list(rules)}


BEAR = _creature("Bear", types="Creature — Test")
CHIEF = _creature("Chief", DIES)  # when this dies, each opponent loses 2 life
IDOL = _creature("Idol", STURDY, DIES)
TOWER: dict[str, Any] = {"name": "Tower", "typeLine": "Legendary Land", "types": ["Land"], "manaCost": "", "rules": []}
SAGE: dict[str, Any] = {  # +1: you gain 1 life
    "name": "Sage", "typeLine": "Legendary Planeswalker — Test", "types": ["Planeswalker"], "manaCost": "{W}", "loyalty": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}],
               "activationCondition": {"kind": "sorceryTiming"},
               "activationLimit": {"kind": "oncePerTurn", "id": "loyaltyAbility"},
               "costs": [{"kind": "payLoyalty", "object": SELF, "amount": {"kind": "integer", "value": 1}}]}]}


def _net(mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> Any:
    return build_petri_net([c for c in mine for _ in range(20 // len(mine))],
                           [c for c in theirs for _ in range(20 // len(theirs))])


def _settled(net: Any, side: str, **there: Any) -> dict[str, float]:
    """The settled position with the permanents `there` (`zone__name`) on `side`'s battlefield."""
    marking = initial_marking(net, active="me", step="main1")
    count = sum(there.values())
    marking.update({f"perms:{side}": count, f"creatures:{side}": count})
    marking.update({f"{at.split('__')[0]}:{side}:{at.split('__')[1]}": n for at, n in there.items()})
    return net.settle(marking)


@pytest.mark.parametrize("card", [CHIEF, IDOL])
@pytest.mark.parametrize(("stays", "goes"), [("bf", "tapped"), ("bf", "new"), ("new", "tapped")])
def test_one_of_mine_goes_and_its_death_is_seen(card: dict[str, Any], stays: str, goes: str) -> None:
    name = card["name"]
    after = _settled(_net([card], [BEAR]), "me", **{f"{stays}__{name}": 1, f"{goes}__{name}": 1})
    assert after[f"{stays}:me:{name}"] == 1 and not after.get(f"{goes}:me:{name}")
    assert after[f"gy:me:{name}"] == 1 and after["perms:me"] == 1 and after["creatures:me"] == 1
    assert after["lifeLost:opponent"] == 2 and not after.get(FLAG)


def test_the_second_copy_i_cast_does_not_stay_with_the_first() -> None:
    net = _net([CHIEF], [BEAR])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Chief": 1, "perms:me": 1, "creatures:me": 1, "hand:me": 1, "hand:me:Chief": 1,
                    "mana:me": 1, "mana:me:W": 1})
    after = net.settle(net.fire(marking, "cast:me:Chief"))
    assert after["bf:me:Chief"] == 1 and not after.get("new:me:Chief") and after["gy:me:Chief"] == 1
    assert after["creatures:me"] == 1 and after["lifeLost:opponent"] == 2 and not after.get(FLAG)


def test_the_opponents_choice_is_read_when_both_are_alike_and_flagged_when_not() -> None:
    net = _net([BEAR], [CHIEF])
    after = _settled(net, "opponent", bf__Chief=2)
    assert after["bf:opponent:Chief"] == 1 and after["gy:opponent:Chief"] == 1 and after["lifeLost:me"] == 2
    assert not after.get(FLAG)
    for unlike in ({"bf__Chief": 1, "tapped__Chief": 1}, {"bf__Chief": 3}):
        assert _settled(net, "opponent", **unlike)[FLAG] == 1
    hurt = initial_marking(net, active="me", step="main1")
    hurt.update({"bf:opponent:Chief": 2, "perms:opponent": 2, "creatures:opponent": 2, "dmg:opponent:Chief": 1})
    assert net.settle(hurt)[FLAG] == 1  # one of them is damaged: theirs to choose


def test_a_bonus_the_two_share_is_flagged() -> None:
    net = _net([CHIEF], [BEAR])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Chief": 1, "tapped:me:Chief": 1, "perms:me": 2, "creatures:me": 2, "boost:me:Chief": 1})
    after = net.settle(marking)
    assert after[FLAG] == 1 and after["perms:me"] == 1


def test_a_stolen_one_goes_to_its_owners_graveyard() -> None:
    net = _net([SEIZE, CHIEF], [CHIEF])
    after = _settled(net, "me", **{"bf__Chief": 1, "new__stolen:Chief": 1})
    assert after["bf:me:Chief"] == 1 and not after.get("new:me:stolen:Chief") and after["perms:me"] == 1
    assert after["gy:opponent:Chief"] == 1 and not after.get("gy:me:Chief") and not after.get(FLAG)


@pytest.mark.parametrize("freed", [False, True])
def test_a_token_copy_counts_unless_it_is_not_legendary(freed: bool) -> None:
    maker = copy.deepcopy(MOURNER)
    if freed:
        maker["rules"][0]["effects"][0]["onPerformed"][0]["token"]["except"].append(
            {"kind": "removeSupertype", "supertype": "Legendary"})
    token = "token:Chief:copy:1x1" + (":nonlegendary" if freed else "")
    after = _settled(_net([maker, CHIEF], [BEAR]), "me", **{"bf__Chief": 1, f"new__{token}": 1})
    assert after["bf:me:Chief"] == 1 and after.get(f"new:me:{token}", 0) == freed
    assert after["perms:me"] == 1 + freed and not after.get("gy:me:Chief") and not after.get(FLAG)


def test_a_land_and_a_planeswalker_follow_it_too() -> None:
    net = _net([TOWER, SAGE], [SAGE])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Tower": 1, "tapped:me:Tower": 1, "lands:me": 2, "perms:me": 2})
    after = net.settle(marking)
    assert after["bf:me:Tower"] == 1 and not after.get("tapped:me:Tower") and after["gy:me:Tower"] == 1
    assert after["lands:me"] == 1 and after["perms:me"] == 1 and not after.get(FLAG)
    # the old one, used this turn, has 1 loyalty left; the new one enters with 3
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Sage": 2, "perms:me": 2, "loyalty:me:Sage": 4, "loyaltyKnown:me:Sage": 2, "once:me:Sage": 0})
    after = net.settle(marking)
    assert after["bf:me:Sage"] == 1 and after["loyalty:me:Sage"] == 3 and after["once:me:Sage"] == 1
    assert after["loyaltyKnown:me:Sage"] == 1 and after["gy:me:Sage"] == 1 and not after.get(FLAG)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Sage": 2, "perms:opponent": 2, "loyalty:opponent:Sage": 4})
    assert net.settle(marking)[FLAG] == 1


def test_a_permanent_that_lifts_the_rule_keeps_both() -> None:
    mirror = {"name": "Mirror", "typeLine": "Artifact", "manaCost": "{2}", "rules": [
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "legendRuleDoesNotApply", "objects": {"kind": "permanents"}}]}]}
    net = _net([mirror, CHIEF], [BEAR])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Chief": 1, "tapped:me:Chief": 1, "creatures:me": 2, "perms:me": 2})
    assert net.settle(marking)["perms:me"] == 1
    marking.update({"bf:me:Mirror": 1, "perms:me": 3, "artifacts:me": 1})
    both = net.settle(marking)
    assert both["perms:me"] == 3 and not both.get("gy:me:Chief") and not both.get(FLAG)


def test_a_net_where_no_second_one_can_come_does_not_grow() -> None:
    net = build_petri_net([CHIEF] + [BEAR] * 19, [BEAR] * 20)
    assert not any(t.startswith("legend:") for t in net.transitions)
    assert not any(p.startswith(("legend:", "unlegend:")) or p == FLAG for p in net.places)


def _permanent(ident: str, definition: dict[str, Any], **state: Any) -> dict[str, Any]:
    return {"instanceId": ident, "controller": "p1", "owner": "p1", "definition": definition, **state}


def test_a_copy_shown_as_not_legendary_is_flagged_not_taken() -> None:
    net = _net([CHIEF], [BEAR])
    freed = {**CHIEF, "typeLine": "Creature — Test"}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [],
                                "battlefield": [_permanent("a", CHIEF), _permanent("b", freed)]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    after = net.settle(marking)
    assert after["unlegend:me:Chief"] == 1 and after["perms:me"] == 2 and after[FLAG] == 1


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


@pytest.mark.parametrize(("first", "second", "kept"), [
    ({"tapped": True}, {"summoningSick": True}, "b"), ({}, {"summoningSick": True}, "a"), ({"tapped": True}, {}, "b"),
    ({}, {}, "b")])
def test_the_follower_keeps_the_one_the_net_keeps(first: dict[str, Any], second: dict[str, Any], kept: str) -> None:
    game = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": "p1", "life": 20, "library": [], "hand": [], "graveyard": [],
         "battlefield": [_permanent("a", CHIEF, **first), _permanent("b", CHIEF, **second)]},
        {"id": "p2", "life": 20, "library": [], "hand": [], "graveyard": [], "battlefield": []}]}
    options = [{"id": f"legend-rule:p1:{ident}", "kind": "chooseResolution", "label": "Keep Chief",
                "cardInstanceId": ident, "decisions": {"legendRuleKeep": ident}} for ident in ("a", "b")]
    decision = Decision("legend-rule:p1:7", "p1", {
        "id": "legend-rule:p1:7", "kind": "resolutionChoice", "playerId": "p1", "options": options,
        "choice": {"kind": "optionSelection", "decisionId": "legendRuleKeep", "options": ["a", "b"]}}, Game(game, "p1"))
    response = NetPlannerAgent(_Stub())._planned_legend(decision)
    assert response is not None and f"legend-rule:p1:{kept}" in str(response)
