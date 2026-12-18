"""Ability parameters that choose the target (`parameter_targets`): counters on a sweep's source."""

from __future__ import annotations

import pytest
from test_forge_reference import card, decision, game

from deepdeck_examples import ForgeReferenceAgent

# Blast Zone's rules as the Engine compiles them (IR): enters with a charge counter; {X}{X}, {T}: put
# X charge counters; {3}, {T}, sacrifice: destroy each nonland permanent with mana value equal to the
# charge counters.
CHARGE = {"counter": "charge", "kind": "countCounters", "object": {"kind": "self"}}
COUNTER_LAND_RULES = [
    {"kind": "replacementEffect", "event": {"kind": "wouldEnterBattlefield", "object": {"kind": "self"}},
     "replacement": [{"count": {"kind": "integer", "value": 1}, "counter": "charge", "kind": "putEnteringCounters"}],
     "source": {"kind": "self"}},
    {"kind": "manaAbility", "costs": [{"kind": "tap", "object": {"kind": "self"}}],
     "effects": [{"kind": "addMana", "mana": "{C}"}], "source": {"kind": "self"}},
    {"kind": "activatedAbility",
     "costs": [{"kind": "payMana", "manaCost": "{X}{X}"}, {"kind": "tap", "object": {"kind": "self"}}],
     "declaration": {"decisions": [{"id": "xValue", "kind": "chooseNumber", "minimum": 0}], "kind": "castingDeclaration"},
     "effects": [{"count": {"decisionId": "xValue", "kind": "decisionResult"}, "counter": "charge",
                  "kind": "putCounters", "permanent": {"kind": "self"}}],
     "source": {"kind": "self"}},
    {"kind": "activatedAbility",
     "costs": [{"kind": "payMana", "manaCost": "{3}"}, {"kind": "tap", "object": {"kind": "self"}},
               {"kind": "sacrificePermanent", "permanent": {"kind": "self"}}],
     "declaration": {"decisions": [], "kind": "castingDeclaration"},
     "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "eachPermanent", "where": {
         "kind": "and", "operands": [
             {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}},
             {"kind": "compare", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}},
              "operator": "==", "right": CHARGE}]}}}],
     "source": {"kind": "self"}},
]
SETTER, SWEEP = 2, 3


def counter_land(counters: int) -> dict:
    land = card("zone", "Counter Land", "Land", rules=COUNTER_LAND_RULES)
    land["counters"] = {"charge": counters}
    return land


def creature(i: str, cost: str, controller: str, power: int = 2) -> dict:
    return card(i, f"Creature {i}", "Creature", controller=controller, mana_cost=cost, power=power, toughness=2)


def options(max_x: int, *, sweep: bool = True) -> list[dict]:
    activations = [{"id": f"add-{x}", "kind": "activateAbility", "cardInstanceId": "zone",
                    "paymentSources": [f"land-{i}" for i in range(2 * x)],
                    "decisions": {"abilityRuleIndex": SETTER, "xValue": x, "tapSource": True}}
                   for x in range(1, max_x + 1)]
    if sweep:
        activations.append({"id": "sweep", "kind": "activateAbility", "cardInstanceId": "zone",
                            "paymentSources": ["land-0", "land-1", "land-2"],
                            "decisions": {"abilityRuleIndex": SWEEP, "tapSource": True}})
    return [*activations, {"id": "pass", "kind": "passPriority"}]


def small_cards_board() -> list[dict]:
    """The opponent's deck of 1-, 2- and 3-drops: three 1s, two 2s, one 3."""
    return [creature("o1a", "{W}", "p2"), creature("o1b", "{W}", "p2"), creature("o1c", "{G}", "p2"),
            creature("o2a", "{1}{W}", "p2"), creature("o2b", "{1}{G}", "p2"), creature("o3", "{2}{W}", "p2")]


async def choose(counters: int, mine: list[dict], theirs: list[dict], **kwargs) -> str:
    lands = [card(f"land-{i}", "Forest", "Basic Land — Forest") for i in range(12)]
    board = game(battlefield=[counter_land(counters), *lands, *mine], opponent_battlefield=theirs)
    return (await ForgeReferenceAgent().make_decision(decision("priority", options(6, **kwargs), board))).action_id


@pytest.mark.asyncio
async def test_thirteen_counters_hit_nothing_so_the_land_neither_fires_nor_grows() -> None:
    # The real game: 13 counters against a deck of 1-, 2- and 3-drops.
    assert await choose(13, [], small_cards_board()) == "pass"


@pytest.mark.asyncio
async def test_fires_at_one_counter_when_their_one_drops_are_the_best_hit() -> None:
    assert await choose(1, [creature("m3", "{2}{G}", "p1")], small_cards_board()) == "sweep"


@pytest.mark.asyncio
async def test_adds_exactly_the_counters_that_reach_the_best_count() -> None:
    # Our own 1-drops make 1 a bad count; their three 2-drops make 2 the best: add one counter.
    mine = [creature("m1a", "{G}", "p1"), creature("m1b", "{G}", "p1")]
    theirs = [creature("o2a", "{1}{W}", "p2"), creature("o2b", "{1}{W}", "p2"), creature("o2c", "{1}{G}", "p2")]
    assert await choose(1, mine, theirs, sweep=False) == "add-1"
