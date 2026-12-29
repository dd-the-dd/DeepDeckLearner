"""An additional cost the caster may decline ("bargain", "you may sacrifice an artifact"), and a searched card they may
then cast for free (Beseech the Mirror's rules as compiled): each cast pays and does its own branch."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
PAYS = {"kind": "selectionContains", "selection": {"decisionId": "additionalCostMode", "kind": "decisionResult"}, "value": "pay"}


def typed(value: str) -> dict[str, Any]:
    return {"kind": "cardTypeContains", "value": value}


BARGAIN: dict[str, Any] = {
    "kind": "spellAbility", "source": SELF, "effects": [], "keywordProvenance": {"keyword": "bargain"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"id": "additionalCostMode", "kind": "chooseModes", "minimum": 1, "maximum": 1, "options": ["decline", "pay"]},
        {"id": "additionalCostPermanent", "kind": "chooseObjects", "condition": PAYS, "candidates": {
            "kind": "permanents", "controller": ME,
            "where": {"kind": "or", "operands": [typed("Artifact"), typed("Enchantment"), {"kind": "isToken"}]}}}],
        "additionalCosts": [{"kind": "conditional", "condition": PAYS, "else": [], "then": [
            {"kind": "sacrificePermanent", "permanent": {"id": "additionalCostPermanent", "kind": "chosenObject"}}]}]}}
COMPILED: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "optional_cost_ir.json").read_text(encoding="utf-8"))["cards"]
BESEECH = COMPILED["Beseech the Mirror"]
MIRROR = {**BESEECH, "name": "Mirror", "manaCost": "{B}"}  # its rules as the Engine compiles them, at a smaller cost
PETAL = {"name": "Petal", "typeLine": "Artifact", "manaCost": "{0}", "rules": []}
BLOOM = {"name": "Bloom", "typeLine": "Artifact", "manaCost": None, "rules": [  # no mana cost: cast for free, or suspended
    {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "suspend", "timeCounters": 3, "cost": {"kind": "payMana", "manaCost": "{0}"}}}]}
WURM = {"name": "Wurm", "typeLine": "Creature — Wurm", "manaCost": "{6}", "power": "6", "toughness": "6", "rules": []}
SWAMP = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "rules": []}
DECK = [MIRROR] * 4 + [PETAL] * 8 + [BLOOM] * 4 + [WURM] * 4 + [SWAMP] * 20


def ready(net: Any, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Mirror": 1, "mana:me": 1, "mana:me:B": 1, "bf:me:Petal": 1, "perms:me": 1, "artifacts:me": 1,
                    "lib:me:Bloom": 4, "lib:me:Wurm": 4, "lib:me:Swamp": 20, "lib:me:Mirror": 3})
    return {**marking, **more}


def resolved(net: Any, marking: dict[str, float], move: str) -> dict[str, float]:
    after = net.settle(net.fire(marking, move))
    return dict(net.settle(net.resolve_held(after)) if net.waiting(after) else after)


def test_the_sacrifice_is_optional_and_names_the_permanent() -> None:
    net = build_petri_net(DECK, DECK)
    plain = ready(net)
    del plain["bf:me:Petal"], plain["perms:me"], plain["artifacts:me"]
    assert net.enabled(plain, net.transitions["cast:me:Mirror:Bloom"])
    assert not any(t.id.startswith("cast:me:Mirror@kicked") and net.enabled(plain, t) for t in net.transitions.values())
    paid = net.fire(ready(net), "cast:me:Mirror@kicked:Bloom~Petal")
    assert not paid.get("bf:me:Petal") and not paid.get("perms:me") and not paid.get("artifacts:me") and paid["gy:me:Petal"] == 1


def test_a_spell_not_bargained_puts_the_card_into_the_hand() -> None:
    net = build_petri_net(DECK, DECK)
    after = resolved(net, ready(net), "cast:me:Mirror:Bloom")
    assert after["hand:me:Bloom"] == 1 and after["bf:me:Petal"] == 1 and not after.get("exile:me")
    assert after["lib:me:Bloom"] == 3 and after["storm:me"] == 1


def test_a_bargained_spell_casts_the_card_for_free() -> None:
    net = build_petri_net(DECK, DECK)
    waiting = resolved(net, ready(net), "cast:me:Mirror@kicked:Bloom~Petal")
    assert waiting["givenKept:me:Bloom"] == 1 and waiting["exile:me"] == 1 and not waiting.get("hand:me")
    cast = resolved(net, waiting, "cast:me:Bloom@givenKept")
    assert cast["bf:me:Bloom"] == 1 and cast["storm:me"] == 2 and not cast.get("exile:me") and not cast.get("givenKept:me")
    kept = net.fire(waiting, "leave:givenKept:me:Bloom")
    assert kept["hand:me:Bloom"] == 1 and kept["storm:me"] == 1 and not kept.get("exile:me")


def test_a_bargained_spell_keeps_what_it_may_not_cast() -> None:
    net = build_petri_net(DECK, DECK)
    for card in ("Wurm", "Swamp"):  # too much mana value; no spell
        after = resolved(net, ready(net), f"cast:me:Mirror@kicked:{card}~Petal")
        assert after[f"hand:me:{card}"] == 1 and not after.get("exile:me")


def test_the_spell_found_may_be_bargained_in_turn() -> None:
    net = build_petri_net(DECK, DECK)
    waiting = resolved(net, ready(net, **{"bf:me:Petal": 2, "perms:me": 2, "artifacts:me": 2}), "cast:me:Mirror@kicked:Mirror~Petal")
    again = resolved(net, waiting, "cast:me:Mirror@givenKept@kicked:Bloom~Petal")
    assert again["givenKept:me:Bloom"] == 1 and again["storm:me"] == 2 and not again.get("bf:me:Petal")


def test_each_branch_of_an_optional_sacrifice_is_done_by_its_own_cast() -> None:
    def gain(n: int) -> dict[str, Any]:
        return {"kind": "gainLife", "player": ME, "amount": {"kind": "integer", "value": n}}

    unnamed = {k: v for k, v in BARGAIN.items() if k != "keywordProvenance"}  # "you may sacrifice an artifact"
    surge = {"name": "Surge", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [
        {**unnamed, "effects": [{"kind": "conditional", "condition": PAYS, "then": [gain(4)], "else": [gain(2)]}]}]}
    net = build_petri_net([surge] * 10 + [PETAL] * 10, DECK)
    marking = ready(net, **{"hand:me:Surge": 1})
    assert resolved(net, marking, "cast:me:Surge")["lifeGained:me"] == 2
    assert resolved(net, marking, "cast:me:Surge@kicked~Petal")["lifeGained:me"] == 4


def test_a_card_with_no_mana_cost_is_not_cast_from_the_hand() -> None:
    net = build_petri_net(DECK, DECK)
    assert "cast:me:Bloom" not in net.transitions and "cast:me:Bloom@givenKept" in net.transitions
    # it is suspended from there, which is no cast
    assert "suspend:me:Bloom" in net.transitions and not net.unclassified["keyword:suspend"]


def test_mana_value_four_is_cast_and_five_goes_to_the_hand() -> None:
    four = {"name": "Four", "typeLine": "Creature — Beast", "manaCost": "{3}{B}", "power": "4", "toughness": "4", "rules": []}
    five = {**four, "name": "Five", "manaCost": "{4}{B}"}
    net = build_petri_net([BESEECH, PETAL, four, five, SWAMP] * 4, DECK)
    name = "Beseech the Mirror"
    marking = ready(net, **{f"hand:me:{name}": 1, "mana:me": 4, "mana:me:B": 4, "lib:me:Four": 4, "lib:me:Five": 4})
    del marking["hand:me:Mirror"]
    waiting = resolved(net, marking, f"cast:me:{name}@kicked:Four~Petal")
    assert waiting["givenKept:me:Four"] == 1 and resolved(net, waiting, "cast:me:Four@givenKept")["creatures:me"] == 1
    assert resolved(net, marking, f"cast:me:{name}@kicked:Five~Petal")["hand:me:Five"] == 1
    assert resolved(net, marking, f"cast:me:{name}:Four")["hand:me:Four"] == 1  # not bargained
    assert not any(name in str(card) for card in net.unread)


def test_a_permanent_used_up_for_mana_is_not_sacrificed_again() -> None:
    """Three black mana and one artifact that makes the fourth: a Lotus Petal is gone once it did, a tapped Mox Jet is not."""
    name = "Beseech the Mirror"
    for artifact, bargains in (("Lotus Petal", False), ("Mox Jet", True)):
        net = build_petri_net([BESEECH, COMPILED[artifact], WURM, SWAMP] * 4, DECK)
        marking = initial_marking(net, active="me", step="main1")
        marking.update({f"hand:me:{name}": 1, "hand:me": 1, "mana:me": 3, "mana:me:B": 3, f"bf:me:{artifact}": 1, "perms:me": 1,
                        "artifacts:me": 1, "lib:me:Wurm": 4})
        assert not any(t.card == name and t.kind == "cast" for t in net.enabled_transitions(marking))
        moves = Mover(net, "me", relevant=None, own_turn_moves=True, likely_only=True).moves(marking)
        cast = {steps[-1].transition for steps, _ in moves if net.transitions[steps[-1].transition].card == name}
        assert cast and any("@kicked" in t for t in cast) is bargains, artifact
