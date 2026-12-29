"""The legend rule (`petri_build_legends.py`): two legendary permanents with one name, one stays, their controller's
choice; what v5 then thinks of a second copy, and which one it keeps."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from test_net_adversary import BEAR, ME, MOUNTAIN, WURM, Stub
from test_net_tree import tree_agent
from test_net_value import CAST, PASS, card, facing_the_wurm

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.deck_lines import DeckLines, Potential
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.win_share import WinShare

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
TAP = {"kind": "tap", "object": SELF}


def integer(n: int) -> dict[str, Any]:
    return {"kind": "integer", "value": n}


def mana(symbol: str = "{C}") -> dict[str, Any]:
    return {"kind": "manaAbility", "source": SELF, "costs": [TAP], "effects": [{"kind": "addMana", "mana": symbol, "player": YOU}]}


def legend(name: str, types: str, cost: str = "{1}", rules: Any = (), **more: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Legendary {types}", "manaCost": cost, "rules": list(rules), **more}


QUEEN = legend("Queen", "Creature — Human", power="3", toughness="3")
KNIGHT = legend("Knight", "Creature — Human", power="1", toughness="1", rules=[
    {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [
        {"kind": "putCounters", "permanent": SELF, "counter": "+1/+1", "count": integer(1)}]}])
GEM = legend("Gem", "Artifact", "{0}", [mana()])
RUIN = legend("Ruin", "Land", "", [mana("{G}")])
CROWN = legend("Crown", "Artifact", "{2}", [
    {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
     "effects": [{"kind": "gainLife", "amount": integer(4), "player": YOU}]},
    {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [
        {"kind": "putCounters", "permanent": SELF, "counter": "burden", "count": integer(1)}]}])
VAULT = legend("Vault", "Land", "", [
    {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF}, "replacement": [
        {"kind": "putEnteringCounters", "counter": "ice", "count": integer(10)}]},
    {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{3}"}], "effects": [
        {"kind": "removeCounters", "permanent": SELF, "counter": "ice", "count": integer(1)}]}])
SAGE = legend("Sage", "Planeswalker — Sage", loyalty="3", rules=[
    {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payLoyalty", "amount": integer(1)}],
     "effects": [{"kind": "gainLife", "amount": integer(1), "player": YOU}]}])
GALLERY = {"name": "Gallery", "typeLine": "Artifact", "manaCost": "{3}", "rules": [
    {"kind": "staticAbility", "source": SELF, "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
     "modifiers": [{"kind": "legendRuleDoesNotApply", "objects": {"kind": "permanents"}}]}]}
CARDS = [QUEEN, KNIGHT, GEM, RUIN, CROWN, VAULT, SAGE, GALLERY, BEAR, MOUNTAIN]


@pytest.fixture(scope="module")
def net() -> Any:
    return build_petri_net(CARDS * 4, CARDS * 4)


def put(net: Any, name: str, side: str = "me", **there: float) -> dict[str, float]:
    """`name` played by `side`, with `there` on the battlefield."""
    marking = {**initial_marking(net, active=side, step="main1"), f"hand:{side}:{name}": 1.0, f"hand:{side}": 1.0,
               f"mana:{side}": 5.0, f"mana:{side}:C": 5.0, f"landDrops:{side}": 1.0, **there}
    move = net.transitions.get(f"cast:{side}:{name}") or net.transitions[f"play:{side}:{name}"]
    return dict(net.settle(net.fire(marking, move)))


def choices(net: Any, marking: Mapping[str, float]) -> dict[str, dict[str, float]]:
    """The positions the choice of the copy to keep leads to: "new" when the newcomer leaves, "old" when it stays."""
    return {t.id.split("@")[1].split(":")[1]: dict(net.settle(net.fire(marking, t))) for t in net.transitions.values()
            if t.provenance.get("legend") and not t.urgent and net.enabled(marking, t)}


@pytest.mark.parametrize("name,count", [("Queen", "creatures"), ("Gem", "artifacts"), ("Ruin", "lands")])
def test_a_second_copy_leaves_one_permanent(net: Any, name: str, count: str) -> None:
    after = put(net, name, **{f"bf:me:{name}": 1, "perms:me": 1, f"{count}:me": 1})
    assert after[f"bf:me:{name}"] == after["perms:me"] == after[f"{count}:me"] == 1
    assert after[f"gy:me:{name}"] == after["gy:me"] == 1 and not after.get(f"new:me:{name}") and not choices(net, after)
    assert not any(p.startswith(("legend", "owed:legend")) for p in after)
    assert (after.get("creaturesDied:me") == 1) == (count == "creatures")


def test_the_better_placed_copy_stays(net: Any) -> None:
    gem = put(net, "Gem", **{"tapped:me:Gem": 1, "perms:me": 1, "artifacts:me": 1})
    assert gem["bf:me:Gem"] == 1 and not gem.get("tapped:me:Gem")  # one more mana, the first tapped before
    queen = put(net, "Queen", **{"tapped:me:Queen": 1, "perms:me": 1, "creatures:me": 1})
    assert queen["new:me:Queen"] == 1 and not queen.get("tapped:me:Queen")


def test_the_rule_asks_one_name_and_one_player(net: Any) -> None:
    after = put(net, "Queen", **{"bf:opponent:Queen": 1, "perms:opponent": 1, "creatures:opponent": 1, "bf:me:Gem": 1, "perms:me": 1})
    assert after["bf:opponent:Queen"] == after["new:me:Queen"] == after["bf:me:Gem"] == 1 and not after.get("gy:me")
    bears = put(net, "Bear", **{"bf:me:Bear": 1, "perms:me": 1, "creatures:me": 1})
    assert bears["perms:me"] == 2


def test_a_permission_to_keep_several_lasts_as_long_as_its_source(net: Any) -> None:
    after = put(net, "Gem", **{"bf:me:Gem": 1, "bf:opponent:Gallery": 1, "perms:me": 1, "artifacts:me": 1, "perms:opponent": 1})
    assert after["bf:me:Gem"] == 2 and not after.get("owed:legend:me")
    del after["bf:opponent:Gallery"]
    assert net.settle(after)["bf:me:Gem"] == 1


def test_the_enter_trigger_is_kept_and_the_counters_are_a_choice(net: Any) -> None:
    after = put(net, "Crown", **{"bf:me:Crown": 1, "perms:me": 1, "artifacts:me": 1, "pctr:me:Crown:burden": 3})
    found = choices(net, after)
    assert set(found) == {"new", "old"}
    assert found["new"]["pctr:me:Crown:burden"] == 3 and not found["old"].get("pctr:me:Crown:burden")
    for end in found.values():
        assert end["bf:me:Crown"] == end["gy:me:Crown"] == 1
        assert not any(p.startswith(("legend", "owed:legend")) for p in end)
    # nobody has priority before the choice
    assert not [t.id for t in net.enabled_transitions(after) if t.kind in {"pass", "cast", "activate", "land", "mana"}]


def test_each_copy_has_the_counters_it_entered_with(net: Any) -> None:
    after = put(net, "Vault", **{"bf:me:Vault": 1, "perms:me": 1, "lands:me": 1, "pctr:me:Vault:ice": 3})
    assert {k: v["pctr:me:Vault:ice"] for k, v in choices(net, after).items()} == {"new": 3, "old": 10}
    first = put(net, "Vault")
    assert first["pctr:me:Vault:ice"] == 10 and not any(p.startswith("legend") for p in first)


def test_a_planeswalker_used_this_turn_may_be_replaced_by_a_new_one(net: Any) -> None:
    after = put(net, "Sage", **{"bf:me:Sage": 1, "perms:me": 1, "loyalty:me:Sage": 1, "loyaltyKnown:me:Sage": 1, "once:me:Sage": 0})
    found = choices(net, after)
    assert found["new"]["loyalty:me:Sage"] == 1 and not found["new"].get("once:me:Sage")
    assert found["old"]["loyalty:me:Sage"] == 3 and found["old"]["once:me:Sage"] == 1
    assert all(end["loyaltyKnown:me:Sage"] == end["bf:me:Sage"] == 1 for end in found.values())


def test_a_grown_creature_and_a_new_one_are_a_choice(net: Any) -> None:
    after = put(net, "Knight", **{"tapped:me:Knight": 1, "perms:me": 1, "creatures:me": 1, "ctr:me:Knight": 2, "boost:me:Knight": 2,
                                 "tough:me:Knight": 2})
    found = choices(net, after)
    assert found["new"]["tapped:me:Knight"] == 1 and found["new"]["boost:me:Knight"] == 2
    assert found["old"]["new:me:Knight"] == 1 and not found["old"].get("boost:me:Knight") and not found["old"].get("ctr:me:Knight")


def test_a_deck_with_no_legendary_has_the_same_net() -> None:
    net = build_petri_net([BEAR, MOUNTAIN] * 10, [WURM, MOUNTAIN] * 10)
    assert not any("legend" in name for name in (*net.places, *net.transitions))


def decide(first: Mapping[str, Any], hand: Mapping[str, Any], **state: Any) -> str:
    """What v5 does with a second copy in hand and one on the battlefield."""
    asked = facing_the_wurm(resolved=False, options=[PASS, {**CAST, "label": f"Cast {hand['name']} from hand"}])
    me, them = asked.game.raw["players"]
    me["hand"] = [{"instanceId": "h1", "definition": {**hand}}]
    me["battlefield"].append({**card("q1", dict(first), ME), **state})
    them["battlefield"] = []
    return str(asyncio.run(tree_agent(Stub(), QUEEN, QUEEN, BEAR, MOUNTAIN, MOUNTAIN).make_decision(asked)).action_id)


def test_v5_keeps_a_second_copy_in_hand() -> None:
    assert decide(QUEEN, QUEEN) == "pass"
    assert decide(QUEEN, BEAR) == "cast"


def test_the_copy_kept_in_a_reading_is_the_one_worth_the_most(net: Any) -> None:
    after = put(net, "Knight", **{"bf:me:Knight": 1, "perms:me": 1, "creatures:me": 1, "ctr:me:Knight": 4, "boost:me:Knight": 4,
                                  "tough:me:Knight": 4, "life:me": 20, "life:opponent": 20})
    assert len(choices(net, after)) == 2
    evaluator = WinShare(AndOrSearch(net, "me"), Potential(net, DeckLines([]), development=True))
    kept = evaluator.legend_kept(after, after)
    assert kept["boost:me:Knight"] == 4 and not kept.get("owed:legend:me")
    assert evaluator.legend_kept(kept, kept) is kept


def test_v5_keeps_the_copy_worth_the_most() -> None:
    asked = facing_the_wurm(resolved=False)
    me, them = asked.game.raw["players"]
    me["hand"], them["battlefield"] = [], []
    me["battlefield"] += [{**card("q1", QUEEN, ME), "tapped": True, "owner": ME, "summoningSick": False},
                          {**card("q2", QUEEN, ME), "owner": ME, "summoningSick": True, "counters": {"+1/+1": 3}}]
    options = [{"id": f"keep-{i}", "kind": "chooseResolution", "label": "Keep Queen", "cardInstanceId": i,
                "decisions": {"legendRuleKeep": i}} for i in ("q1", "q2")]
    asked = type(asked)("r", ME, {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": options}, asked.game)
    agent = tree_agent(Stub(), QUEEN, QUEEN, BEAR, MOUNTAIN, MOUNTAIN)
    assert asyncio.run(agent.make_decision(asked)).action_id == "keep-q2"
    assert agent.value_counters["legend.weighed"] == 1 and "3 +1/+1" in str((agent.last_decision_explanation or {})["reason"])
