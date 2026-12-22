"""A {C} cost is paid by colourless mana only, and colourless mana pays generic costs too (CR
107.4c), read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.cast_profile import cast_profile, parse_cost
from deepdeck_examples.effect_graph.hypothesis_verifier import Verifier, victory
from deepdeck_examples.effect_graph.line_odds import (
    Alternative,
    DeckView,
    Group,
    LineModel,
    cost_key,
    exact_curve,
)
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def lens(cost: str) -> dict[str, Any]:
    """An artifact: pay `cost`, 1 damage to each player."""
    return {"name": "Lens", "typeLine": "Artifact", "manaCost": "{3}", "rules": [{
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": cost}],
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                     "recipient": {"kind": "eachPlayer"}}]}]}


def land(mana: Any) -> dict[str, Any]:
    return {"name": "Field", "typeLine": "Land", "manaCost": "", "rules": [{
        "kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
        "effects": [{"kind": "addMana", "mana": mana, "player": YOU}]}]}


ANY_COLOR = {"kind": "chooseColor", "amount": 1}
MY_COLORS = {"kind": "chooseCommanderColor", "amount": 1}  # a kind the net reads no colour of


def position(cost: str, mana: Any, lands: int = 1, **pool: int) -> tuple[Any, dict[str, float]]:
    """My Lens and `lands` Fields, the opponent at 1 life."""
    net = build_petri_net([lens(cost), land(mana)], [land("{R}")])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Lens": 1, "bf:me:Field": lands, "lands:me": lands, "perms:me": 1 + lands,
                    "startLife:opponent": 1})
    marking.update({f"mana:me:{c}": n for c, n in pool.items()})
    if pool:
        marking["mana:me"] = sum(pool.values())
    return net, marking


@pytest.mark.parametrize(("cost", "mana", "lands", "wins"), [
    ("{C}", "{C}", 1, True),
    ("{C}", "{R}", 1, False),
    ("{C}", ANY_COLOR, 1, False),  # any colour is never colourless
    ("{C}", MY_COLORS, 1, False),
    ("{C}", {"kind": "fixedMana", "symbol": "R", "amount": 1}, 1, False),
    ("{C}", {"kind": "fixedMana", "symbol": "C", "amount": 1}, 1, True),
    ("{1}", "{C}", 1, True),  # colourless pays generic
    ("{1}", MY_COLORS, 1, True),
    ("{1}{C}", "{C}", 2, True),
    ("{1}{C}", "{R}", 2, False),
    ("{R}", "{C}", 1, False),
])
def test_what_pays_a_colourless_cost(cost: str, mana: Any, lands: int, wins: bool) -> None:
    net, marking = position(cost, mana, lands)
    result = AndOrSearch(net, "me").prove(marking, max_nodes=500, max_seconds=2)
    assert (result.status == "proven") == wins


def test_floating_mana_pays_a_colourless_cost_only_when_colourless() -> None:
    for pool, wins in (({"C": 1}, True), ({"R": 1}, False), ({"R": 3}, False)):
        net, marking = position("{C}", "{R}", 0, **pool)
        assert net.enabled(marking, net.transitions["act:me:Lens:0"]) == wins
    # the generic part leaves the colourless mana to {C}
    net, marking = position("{1}{C}", "{R}", 0, C=1, R=1)
    after = net.fire(marking, "act:me:Lens:0")
    assert not any(after.get(p) for p in ("mana:me", "mana:me:C", "mana:me:R"))


def test_the_verifier_does_not_refute_a_win_paid_with_mana_of_an_unknown_type() -> None:
    net, marking = position("{1}", MY_COLORS)
    assert Verifier(net, marking).verify(victory()).feasible


def test_the_symbols_of_a_colourless_cost() -> None:
    assert parse_cost("{2}{C}{C}") == {"generic": 2, "pips": {"C": 2}, "total": 4}
    assert parse_cost("{C/W}")["pips"] == {"W": 1}  # its colour always pays it
    assert cast_profile({"name": "Husk", "typeLine": "Artifact", "manaCost": "{1}{C}"})["colors"] == []


def test_a_line_s_odds_need_a_colourless_source() -> None:
    def odds(mana: str) -> list[float]:
        deck = DeckView({"Husk": 20, "Field": 20}, lands={"Field": (mana,)})
        group = Group("payoff", "Husk", (Alternative("Husk", cost_key(parse_cost("{C}"))),))
        return exact_curve(LineModel([group], deck, 2), 2)

    assert odds("C")[1] > 0.9 and odds("R") == [0.0, 0.0] and odds("WUBRG") == [0.0, 0.0]
