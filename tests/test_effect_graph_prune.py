"""Dead transitions pruned at a search root: same proofs and disproofs, hidden cards kept."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import closure, prune


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR, ELK = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2), creature("Elk", 3, 3)
ZAP = {"name": "Zap", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


def position(mine: list[str], *, hand: tuple[str, ...] = (), lands: int = 0,
             library: dict[str, int] | None = None) -> tuple[Any, dict[str, float]]:
    # my list holds cards this position never sees (Elk, and Ox or Zap when not in play)
    net = build_petri_net([WURM, OX, ZAP, ELK, MOUNTAIN], [BEAR, ELK])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 5})
    for name in hand:
        marking[f"hand:me:{name}"] = marking.get(f"hand:me:{name}", 0) + 1
        marking["hand:me"] = marking.get("hand:me", 0) + 1
    if lands:
        marking.update({"bf:me:Mountain": lands, "lands:me": lands})
    marking.update({"lib:me": 0, "lib:opponent": 0})  # a puzzle: no library unless given
    for name, n in (library or {}).items():
        marking[f"lib:me:{name}"] = n
        marking["lib:me"] = marking.get("lib:me", 0) + n
    return net, marking


@pytest.mark.parametrize(("mine", "hand", "lands", "status"), [
    (["Wurm", "Ox"], (), 0, "proven"),
    (["Wurm"], (), 0, "unproven"),  # no win this turn (a later one may): no proof of the loss
    (["Wurm"], ("Zap",), 1, "proven"),
])
def test_the_pruned_net_proves_and_disproves_what_the_full_net_does(
        mine: list[str], hand: tuple[str, ...], lands: int, status: str) -> None:
    net, marking = position(mine, hand=hand, lands=lands)
    cut = prune(net, [marking])
    assert cut.dropped > 0 and len(cut.net.transitions) + cut.dropped == len(net.transitions)
    full = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    small = AndOrSearch(cut.net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert full.status == small.status == status
    assert [[s.transition for s in steps] for steps, _ in full.line] == \
        [[s.transition for s in steps] for steps, _ in small.line]


def test_what_the_position_can_never_reach_is_dropped() -> None:
    net, marking = position(["Wurm"])
    cut = prune(net, [marking])
    assert "attack:me:Wurm" in cut.net.transitions
    gone = {t.kind for t in net.transitions.values() if t.card == "Elk" and t.side == "me"} - \
        {t.kind for t in cut.net.transitions.values() if t.card == "Elk" and t.side == "me"}
    assert {"cast", "attack", "strike", "block"} <= gone
    assert not any(t.card == "Zap" for t in cut.net.transitions.values())


def test_a_card_my_library_may_hold_stays_though_no_card_of_it_is_named() -> None:
    net, marking = position(["Wurm"], library={"Wurm": 1})  # one card left: any card of my list
    cut = prune(net, [marking])
    assert any(t.card == "Zap" and t.kind == "cast" for t in cut.net.transitions.values())
    assert any(t.card == "Elk" and t.kind == "cast" and t.side == "me" for t in cut.net.transitions.values())


def test_the_opponents_hidden_hand_keeps_its_cards() -> None:
    net, marking = position(["Wurm"])
    marking["hand:opponent"] = 1  # one card, not named
    cut = prune(net, [marking])
    assert any(t.card == "Elk" and t.side == "opponent" and t.kind == "cast" for t in cut.net.transitions.values())


def test_a_later_position_is_covered_until_it_marks_a_place_outside_the_closure() -> None:
    net, marking = position(["Wurm"])
    cut = prune(net, [marking])
    later = AndOrSearch(cut.net, "me").my_moves.moves(marking)[0][1]
    assert cut.covers(later)
    assert not cut.covers({**marking, "hand:me:Elk": 1, "hand:me": 1})
    live, reached = closure(net, [p for p, v in marking.items() if v > 0])
    assert set(cut.net.transitions) == live and cut.reached == reached


def test_a_pruned_net_reads_a_position_through_the_full_net() -> None:
    from deepdeck_examples.effect_graph.petri import marking_from_decision

    enchanted = {"kind": "attachedPermanent", "attachment": {"kind": "self"}}
    wolf = creature("Wolf", 3, 3)
    mantle = {  # enchanted creature gets +1/+1; whenever it deals damage, you gain that much life
        "name": "Mantle", "typeLine": "Enchantment — Aura", "manaCost": "{G}{W}", "rules": [
            {"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {
                "kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
            {"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                {"kind": "modifyPowerToughness", "objects": enchanted,
                 "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]},
            {"kind": "triggeredAbility", "source": {"kind": "self"},
             "event": {"kind": "eventPattern", "lemma": "dealDamage", "source": enchanted},
             "effects": [{"kind": "gainLife", "amount": {"kind": "decisionResult", "decisionId": "damageAmount"},
                          "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    net = build_petri_net([BEAR, MOUNTAIN], [mantle, wolf])
    theirs = [{"instanceId": "w1", "controller": "p2", "owner": "p2", "definition": wolf},
              {"instanceId": "a1", "controller": "p2", "owner": "p2", "attachedTo": "w1", "definition": mantle}]
    observation = {"players": [{"id": "p1", "life": 20, "library": [], "hand": [], "graveyard": [], "battlefield": []},
                               {"id": "p2", "life": 20, "libraryCount": 0, "handCount": 0, "graveyard": [],
                                "battlefield": theirs}],
                   "activePlayer": 0, "step": "precombatMain", "turnNumber": 3}
    decision = {"playerId": "p1", "observation": observation}
    full = marking_from_decision(net, decision)
    assert full["bf:opponent:Wolf+lifeOnDamage"] == 1
    pruned = prune(net, [full]).net
    # no Mantle can be cast from here: its casts, which tell the reader the kind it holds the Wolf in, are gone
    assert not any(t.kind == "cast" and t.card == "Mantle" for t in pruned.transitions.values())
    assert marking_from_decision(pruned, decision)["bf:opponent:Wolf+lifeOnDamage"] == 1
