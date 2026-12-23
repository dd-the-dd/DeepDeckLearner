"""What I choose when I proliferate, read from hand-built Engine IR (CR 701.27a): one more -1/-1
counter on my creature that came back with one, no more +1/+1 counters on mine, and what the
follower takes from the plan's move. Invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import _plan_spread

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ONE = {"kind": "payMana", "manaCost": "{1}"}
GHOST: dict[str, Any] = {
    "name": "Ghost", "typeLine": "Creature — Spirit", "manaCost": "{1}{B}", "power": "2", "toughness": "2",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "persist"}, "source": SELF}]}
SPREAD: dict[str, Any] = {"name": "Spread", "typeLine": "Instant", "manaCost": "{B}", "rules": [
    {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "proliferate", "player": YOU}]}]}
GROW: dict[str, Any] = {  # put a +1/+1 counter on target creature
    "name": "Grow", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1},
                            "permanent": {"kind": "chosenTarget", "id": "target"}}]}]}
WARDER: dict[str, Any] = {  # {1}: prevent the next damage a source of your choice would deal to you this turn
    "name": "Warder", "typeLine": "Enchantment", "manaCost": "{1}", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": [ONE], "effects": [
            {"kind": "preventDamage", "amount": {"kind": "all"}, "nextTimeOnly": True, "combatOnly": False,
             "duration": {"kind": "untilEndOfCurrentTurn"}, "recipient": YOU, "sourceChoice": {"where": None}}]}]}
BACK = "Ghost [-1]"
SHRINK, SPARE = f"cast:me:Spread~shrink:{BACK}", "cast:me:Spread~spare"


def _net(theirs: dict[str, Any] = GHOST) -> Any:
    return build_petri_net([GHOST] * 4 + [SPREAD] * 4 + [GROW] * 4, [theirs] * 4)


def _marking(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Spread": 1, "mana:me": 1, "mana:me:B": 1, **tokens})
    return marking


def test_i_may_kill_my_returned_creature_by_proliferating() -> None:
    net = _net()
    marking = _marking(net, **{f"new:me:{BACK}": 1, "creatures:me": 1, "perms:me": 1})
    kept = net.settle(net.fire(marking, "cast:me:Spread"))
    assert kept[f"new:me:{BACK}"] == 1 and not kept.get(f"mctr:me:{BACK}")  # the move itself leaves it alone
    dead = net.settle(net.fire(marking, SHRINK))
    assert dead["gy:me:Ghost"] == 1 and not dead.get(f"new:me:{BACK}") and dead["creaturesDied:me"] == 1
    # the counter left with it: another one that returns is a new object
    assert not any(dead.get(f"{zone}:me:{BACK}") for zone in ("mctr", "boost", "tough"))
    assert net.settle({**dead, f"new:me:{BACK}": 1})[f"new:me:{BACK}"] == 1
    # none there: no such choice
    assert not net.enabled(_marking(net), net.transitions[SHRINK])


def test_i_may_leave_my_grown_creature_as_it_is() -> None:
    net = _net()
    grown = {"bf:me:Ghost": 1, "creatures:me": 1, "perms:me": 1, "ctr:me:Ghost": 1, "boost:me:Ghost": 1, "tough:me:Ghost": 1}
    marking = _marking(net, **grown)
    for move, counters in (("cast:me:Spread", 2), (SPARE, 1)):
        after = net.settle(net.fire(marking, move))
        assert (after["ctr:me:Ghost"], after["tough:me:Ghost"]) == (counters, counters), move
        assert not any(v for p, v in after.items() if p.startswith("prolif:")), move
    assert not net.enabled(_marking(net), net.transitions[SPARE])


def test_the_opponents_returned_creature_gets_one_more() -> None:
    net = _net()
    marking = _marking(net, **{f"bf:opponent:{BACK}": 1, "creatures:opponent": 1, "perms:opponent": 1})
    after = net.settle(net.fire(marking, "cast:me:Spread"))
    assert after["gy:opponent:Ghost"] == 1 and not after.get(f"bf:opponent:{BACK}")


def test_a_proliferate_is_no_damage_for_a_ward() -> None:
    net = _net(WARDER)
    assert "burnt:opponent" in net.places
    assert not net.settle(net.fire(_marking(net), "cast:me:Spread")).get("burnt:opponent")


@pytest.mark.parametrize(("move", "told"), [
    ("cast:me:Spread", (frozenset(), False)), (SHRINK, (frozenset({"Ghost"}), False)),
    (SPARE, (frozenset(), True)), (f"{SHRINK}~spare", (frozenset({"Ghost"}), True))])
def test_the_follower_knows_what_the_plan_proliferates(move: str, told: tuple[frozenset[str], bool]) -> None:
    net = _net()
    assert _plan_spread(net, Step(move, 1), []) == told
    # the proliferate of a later move of mine is not this one's
    assert _plan_spread(net, Step("cast:me:Grow#me:Ghost", 1), [Step(move, 1)]) == (frozenset(), False)
