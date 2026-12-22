"""A creature whose own static bonus depends on the game ("gets -X/-X, where X is your life
total"): its size in the net, its death with no toughness, its worth in the deck's lines, and the
agent's say on casting it. Invented cards, hand-built Engine IR."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from test_net_adversary import ME
from test_net_value import CAST, PASS, Last, race

from deepdeck_examples.effect_graph.deck_lines import DeckLines, Potential
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, power_of
from deepdeck_examples.net_value import NetValueAgent

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
LIFE = {"kind": "lifeTotal", "player": YOU}
MOUNTAIN: dict[str, Any] = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}


def integer(n: int) -> dict[str, Any]:
    return {"kind": "integer", "value": n}


def minus(quantity: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "subtract", "left": integer(0), "right": quantity}


def sized(name: str, body: int, power: dict[str, Any], toughness: dict[str, Any] | None = None,
          **rule: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(body), "toughness": str(body),
            "rules": [{"kind": "staticAbility", "source": SELF, **rule, "modifiers": [
                {"kind": "modifyPowerToughness", "objects": SELF, "power": power,
                 "toughness": power if toughness is None else toughness}]}]}


BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Test", "manaCost": "{1}", "power": "2",
                        "toughness": "2", "rules": []}
WANE = sized("Wane", 13, minus(LIFE))
"""A 13/13 that gets -X/-X, where X is its controller's life total."""


def in_hand(card: dict[str, Any], life: int, **more: float) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([card, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=life)
    marking.update({"hand:me": 1, f"hand:me:{card['name']}": 1, "mana:me": 1, "mana:me:R": 1, **more})
    return net, net.settle(marking)


def cast(net: Any, marking: dict[str, float], name: str) -> dict[str, float]:
    after: dict[str, float] = net.settle(net.fire(marking, f"cast:me:{name}"))
    return net.resolve_held(after) if net.waiting(after) else after


def there(marking: dict[str, float], name: str) -> bool:
    return any(marking.get(f"{zone}:me:{name}") for zone in ("bf", "new", "tapped"))


@pytest.mark.parametrize("form", [
    minus(LIFE), {"kind": "negate", "operand": LIFE},
    {"kind": "multiply", "left": integer(-1), "right": LIFE}, {"kind": "multiply", "left": LIFE, "right": integer(-1)}])
def test_its_size_follows_its_controllers_life_both_ways(form: dict[str, Any]) -> None:
    net, marking = in_hand(sized("Wane", 13, form), 12)
    marking = cast(net, marking, "Wane")
    power = power_of("me", "Wane", net.kinds[("me", "Wane")])
    assert there(marking, "Wane") and power.value(marking) == 1
    hurt = net.settle({**marking, "lifeLost:me": 7})
    assert power.value(hurt) == 8 and there(hurt, "Wane")
    healed = net.settle({**hurt, "lifeGained:me": 3})
    assert power.value(healed) == 5 and there(healed, "Wane")
    # at 13 life it has no toughness left
    dead = net.settle({**healed, "lifeGained:me": 8})
    assert not there(dead, "Wane") and dead["gy:me:Wane"] == 1
    # the opponent's life does nothing
    assert power.value(net.settle({**marking, "lifeLost:opponent": 7})) == 1


def test_at_high_life_it_dies_as_it_enters() -> None:
    net, marking = in_hand(WANE, 20)
    after = cast(net, marking, "Wane")
    assert not there(after, "Wane") and after["gy:me:Wane"] == 1 and not after.get("creatures:me")


def test_a_count_of_cards_and_a_count_of_permanents_are_read_too() -> None:
    hand = {"kind": "countCards", "zone": {"kind": "hand", "player": YOU}}
    net, marking = in_hand(sized("Scholar", 1, hand), 20, **{"hand:me": 4})
    marking = cast(net, marking, "Scholar")
    power = power_of("me", "Scholar", net.kinds[("me", "Scholar")])
    assert power.value(marking) == 4  # three cards left
    assert power.value(net.settle({**marking, "hand:me": 1})) == 2
    lands = {"kind": "countPermanents", "player": YOU, "where": {"kind": "cardTypeContains", "value": "Land"}}
    net, marking = in_hand(sized("Hermit", 3, minus(lands)), 20)
    assert there(cast(net, marking, "Hermit"), "Hermit")
    crowded = net.settle({**marking, "bf:me:Mountain": 3})
    assert not there(cast(net, crowded, "Hermit"), "Hermit")


@pytest.mark.parametrize("card", [
    sized("Riddle", 4, {"kind": "somethingElse"}),
    sized("Riddle", 4, {"kind": "subtract", "left": integer(2), "right": LIFE}),
    sized("Riddle", 4, minus(LIFE), condition={"kind": "somethingElse"})])
def test_a_bonus_it_cannot_read_leaves_the_printed_size_and_is_counted(card: dict[str, Any]) -> None:
    net, marking = in_hand(card, 20)
    after = cast(net, marking, "Riddle")
    assert there(after, "Riddle") and power_of("me", "Riddle", net.kinds[("me", "Riddle")]).value(after) == 4
    assert net.unclassified["modifier:modifyPowerToughness:self"] == 1


def test_a_line_is_worth_its_creatures_size_at_the_position() -> None:
    lines = DeckLines.of_deck([*[WANE] * 4, *[MOUNTAIN] * 20])
    assert any(line.goal == ("Wane",) for line in lines.lines)
    net = build_petri_net([WANE, MOUNTAIN], [BEAR])

    def worth(life: int) -> float:
        marking = initial_marking(net, active="me", step="main1", life=20)
        marking.update({"startLife:me": life, "hand:me": 1, "hand:me:Wane": 1, "bf:me:Mountain": 2, "lands:me": 2})
        root = net.settle(marking)
        return max((w for name, w in Potential(net, lines).worths(root, root, "me") if name == "Wane"), default=0.0)

    assert worth(20) == worth(13) == 0.0  # it would not survive
    assert 0.0 < worth(12) < worth(10) < worth(5)


def asked(life: int) -> Any:
    out = race("priority", [PASS, {**CAST, "label": "Cast Wane from hand"}], "precombatMain")
    me, them = out.game.raw["players"]
    me.update({"life": life, "hand": [{"instanceId": "h1", "definition": WANE}], "battlefield": [
        {"instanceId": "m1", "controller": ME, "tapped": False, "definition": MOUNTAIN}]})
    them["battlefield"] = []
    return out


def test_the_agent_does_not_cast_a_creature_that_dies_as_it_enters() -> None:
    for life, played in ((20, "pass"), (13, "pass"), (5, "cast")):
        agent = NetValueAgent(Last(), max_ms=60000, line_values=True)
        agent.use_deck([{**WANE, "quantity": 4}, {**BEAR, "quantity": 4}, {**MOUNTAIN, "quantity": 12}])
        assert asyncio.run(agent.make_decision(asked(life))).action_id == played, life
        assert agent.value_counters["override"] == (1 if played == "pass" else 0)
        assert agent.value_counters["kept.unvalued"] == 0
