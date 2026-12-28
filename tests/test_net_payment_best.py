"""The payment a search tries first is the best of every payment there is, found without listing them
(`Mover.best_payment`): checked against the full list on random boards of hand-built lands."""

from __future__ import annotations

import random
from typing import Any

import pytest

from deepdeck_examples.effect_graph import mover as mover_module
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.landmarks import expr_places
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import Least, Lin, Unless, tokens

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}


def _land(name: str, *makes: str, pay: str = "", harm: int = 0) -> dict[str, Any]:
    costs = [{"kind": "tap", "object": SELF}, *([{"kind": "payMana", "manaCost": pay}] if pay else [])]
    hurt = [{"kind": "loseLife", "amount": {"kind": "integer", "value": harm}, "player": ME}] if harm else []
    return {"name": name, "typeLine": "Land", "manaCost": "", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": costs,
         "effects": [{"kind": "addMana", "mana": mana, "player": ME}, *hurt]} for mana in makes]}


def _draw(name: str, cost: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost, "rules": [{
        "kind": "spellAbility", "source": SELF,
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME}]}]}


LANDS = [_land("Lake", "{U}"), _land("Pond", "{U}"), _land("Peak", "{R}"), _land("Shore", "{U}", "{R}"),
         _land("Mine", "{C}{C}"), _land("Waste", "{C}"), _land("Vent", "{R}", "{C}", harm=1),
         _land("Mill", "{U}{R}", pay="{1}")]
SPELLS = [_draw("Small", "{1}{U}"), _draw("Double", "{2}{U}{U}"), _draw("Red", "{1}{R}"), _draw("Large", "{4}{R}"),
          _draw("Plain", "{3}")]


def _net() -> Any:
    return build_petri_net([*LANDS, *SPELLS], [LANDS[0]])


def _board(net: Any, lands: list[str], hand: list[str]) -> dict[str, float]:
    marking: dict[str, float] = initial_marking(net, active="me", step="main1", life=20)
    for name in lands:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({f"hand:me:{name}": 1 for name in hand})
    marking.update({"hand:me": len(hand), "lands:me": len(lands), "perms:me": len(lands)})
    return marking


@pytest.mark.parametrize("seed", range(4))
def test_the_payment_found_is_the_best_of_all_of_them(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mover_module, "PAYMENTS", 10**9)
    net, rng = _net(), random.Random(seed)
    mover = AndOrSearch(net, "me").all_my_moves
    paid = 0
    for _ in range(25):
        marking = _board(net, [str(c["name"]) for c in rng.choices(LANDS, k=rng.randint(1, 6))],
                         [str(c["name"]) for c in rng.sample(SPELLS, 3)])
        mover._sources_now = None  # (`moves` does it for each position it lists)
        for t in mover.choices:
            if t.kind != "cast" or marking.get(f"hand:me:{t.card}", 0) <= 0:
                continue
            best, others = mover.best_payment(marking, t)
            every = mover.payments(marking, t)
            assert (best is None) == (not every)
            if best is None:
                continue
            paid += 1
            after = dict(marking)
            for step in best:
                after = net.fire(after, step.transition)
            assert net.enabled(after, t)
            demand = mover._demand(marking, t)
            assert mover._slack(marking, best, demand) >= max(mover._slack(marking, p, demand) for p in every)
            assert others or len(every) == 1  # a payment held back is said
    assert paid > 20


def test_moves_of_one_cost_are_paid_once_and_again_from_memory() -> None:
    net = _net()
    mover = AndOrSearch(net, "me").all_my_moves
    marking = _board(net, [str(c["name"]) for c in LANDS] * 3, ["Small", "Large", "Plain"])
    first = mover.moves(marking, greedy_only=True)
    ways = len(mover._ways)
    assert {steps[-1].transition for steps, _ in first} >= {"cast:me:Small", "cast:me:Large", "cast:me:Plain"}
    assert ways == 3 and mover.held_back
    # another life total: the same lands, the same payments
    assert [steps for steps, _ in mover.moves({**marking, "lifeLost:opponent": 3}, greedy_only=True)] == \
        [steps for steps, _ in first]
    assert len(mover._ways) == ways
    # a land less: paid anew
    mover.moves({**marking, "bf:me:Lake": 2}, greedy_only=True)
    assert len(mover._ways) > ways


def _toll(name: str, kind: str, **modifier: Any) -> dict[str, Any]:
    """A creature that changes what spells cost while it is in play."""
    return {"name": name, "typeLine": "Creature — Human", "manaCost": "{W}", "power": "1", "toughness": "1", "rules": [{
        "kind": "staticAbility", "source": SELF, "modifiers": [{"kind": kind, **modifier}],
        "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}}]}


EVERYONE = {"players": {"kind": "eachPlayer"}, "where": None}
WARDEN = _toll("Warden", "additionalCastingCost", cost={"kind": "payMana", "manaCost": "{1}"}, **EVERYONE)
FLOOR = _toll("Floor", "minimumCastingMana", amount={"kind": "integer", "value": 3}, **EVERYONE)
HELPER = _toll("Helper", "reduceCastingCost", amount={"kind": "integer", "value": 1}, player=ME, where=None)


@pytest.mark.parametrize("seed", range(3))
def test_what_changes_a_cost_changes_the_payment_remembered(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same lands and hand with and without a tax, a least cost and a reduction, one memory for all."""
    monkeypatch.setattr(mover_module, "PAYMENTS", 10**9)
    net, rng = build_petri_net([*LANDS, *SPELLS, HELPER], [LANDS[0], WARDEN, FLOOR]), random.Random(seed)
    mover = AndOrSearch(net, "me").all_my_moves
    tolls = ["bf:opponent:Warden", "bf:opponent:Floor", "bf:me:Helper"]
    changed: set[str] = set()
    for _ in range(12):
        plain = _board(net, [str(c["name"]) for c in rng.choices(LANDS, k=rng.randint(2, 5))],
                       [str(c["name"]) for c in rng.sample(SPELLS, 3)])
        taps: dict[str, int | None] = {}
        for toll in (None, *tolls, None):
            marking = plain if toll is None else {**plain, toll: 1}
            mover._sources_now = None  # (`moves` does it for each position it lists)
            for t in mover.choices:
                if t.kind != "cast" or marking.get(f"hand:me:{t.card}", 0) <= 0:
                    continue
                best, _ = mover.best_payment(marking, t)
                every = mover.payments(marking, t)
                assert (best is None) == (not every)
                after = dict(marking)
                for step in best or ():
                    after = net.fire(after, step.transition)
                assert best is None or net.enabled(after, t)
                n = None if best is None else len(best)
                if taps.setdefault(t.id, n) != n and toll is not None:
                    changed.add(toll)
    assert changed == set(tolls)  # each of them changed some payment


def test_every_place_a_weight_reads_is_told() -> None:
    taxed = Lin(1.0, ((1.0, "bf:opponent:Warden", True), (-1.0, "bf:me:Helper", False)))
    assert expr_places(Unless("off", Least(taxed, tokens("pool")))) == {"off", "bf:opponent:Warden", "bf:me:Helper", "pool"}
