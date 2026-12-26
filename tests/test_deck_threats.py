"""What beats a deck and what a deck beats, on small made-up cards."""

from __future__ import annotations

import json

from deepdeck_examples.deck_insights.disruption import disruption
from deepdeck_examples.deck_insights.plans import read_deck
from deepdeck_examples.deck_insights.threats import (
    baseline,
    castable,
    column,
    deck_version,
    disrupts,
    distinct,
    group_decks,
    meta_pool,
    read_pool,
    rules_version,
    threats,
)

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def card(name, cost="", line="Instant", rules=(), power=None, toughness=None, **more):
    return {"name": name, "manaCost": cost, "typeLine": line, "rules": list(rules), "power": power, "toughness": toughness,
            "oracleText": "text", **more}


def spell(candidates, *effects):
    return {"kind": "spellAbility", "source": {"kind": "self"}, "effects": list(effects), "declaration": {
        "kind": "castingDeclaration", "decisions": [
            {"id": "t", "kind": "chooseTargets", "minimum": 1, "maximum": 1, "candidates": candidates}]}}


CHOSEN = {"id": "t", "kind": "chosenTarget"}
SWAMP = card("Dark Land", line="Basic Land — Swamp", rules=[{
    "kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
    "effects": [{"kind": "addMana", "mana": "{B}", "player": ME}]}])
RAISE = card("Raise", "{B}", "Sorcery", [spell(
    {"kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": ME}},
    {"kind": "moveCards", "bind": "movedOntoBattlefield", "cards": {"id": "t", "kind": "chosenTargets"},
     "to": {"kind": "battlefield", "player": ME}})])
GIANT = card("Giant", "{6}{B}{B}", "Creature — Demon", power="9", toughness="9")
BEAR = card("Bear", "{1}{B}", "Creature — Bear", power="2", toughness="2")
KILL = card("Kill", "{B}", rules=[spell({"kind": "permanents", "where": CREATURE}, {"kind": "destroyPermanent", "permanent": CHOSEN})])
COUNTER = card("Counter", "{U}{U}", rules=[spell({"kind": "spells"}, {"kind": "counterSpell", "spell": CHOSEN})])
VOID = card("Void", "{B}", "Enchantment", [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
    {"kind": "replaceGraveyardDestination", "graveyardOwners": {"kind": "opponentsOf", "player": ME}}]}])
SPIKE = card("Spike", "{R}", "Sorcery", [spell(
    {"kind": "union", "sets": [{"kind": "players"},
                               {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Planeswalker"}}]},
    {"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "recipient": CHOSEN})])
POOL = [KILL, COUNTER, VOID, SPIKE]
REANIMATOR = [SWAMP] * 40 + [RAISE] * 10 + [GIANT] * 10
BEARS = [SWAMP] * 24 + [BEAR] * 36


def harm_of(cards, name):
    found = column(distinct(POOL), read_pool(POOL), read_deck(cards)).get(name)
    return found.value if found else 0.0


def test_disruption_is_read_from_the_rules():
    assert [r["kind"] for r in disruption(KILL)] == ["removal"]
    assert [r["kind"] for r in disruption(COUNTER)] == ["counter"]
    assert [r["kind"] for r in disruption(VOID)] == ["yardLock"]
    assert not disruption(BEAR)
    # A spell that hits a player or a planeswalker removes no creature.
    assert disruption(SPIKE)[0]["where"] == {"kind": "cardTypeContains", "value": "Planeswalker"}


def test_graveyard_hate_is_narrow_and_devastating():
    assert harm_of(REANIMATOR, "Void") > 0.3
    assert harm_of(BEARS, "Void") == 0.0
    assert harm_of(BEARS, "Kill") > 0.0


def test_threats_name_the_piece_and_the_deadline():
    found = threats(REANIMATOR, POOL, everyone={"Void": 0.0})
    top = next(i for i in found["items"] if i["cards"] == ["Void"])
    assert top["type"] == "hate"
    assert top["evidence"]["role"] == "creatures to reanimate" and top["evidence"]["deadline"] >= 1
    assert "locks on untapping" not in {i["evidence"].get("family") for i in found["items"]}  # none in the pool
    assert found["kind"] == "threats" and json.loads(json.dumps(found)) == found


def test_no_weak_point_is_said():
    families = {i["evidence"]["family"] for i in threats(BEARS, POOL)["items"] if i["type"] == "noWeakPoint"}
    assert "graveyard hate" in families


def test_a_late_answer_is_worth_less():
    late = {**VOID, "name": "Late Void", "manaCost": "{5}{B}{B}"}
    cells = column(distinct([VOID, late]), read_pool([VOID, late]), read_deck(REANIMATOR))
    assert cells["Void"].value > (cells["Late Void"].value if "Late Void" in cells else 0.0)


def test_sideboard_candidates_are_castable():
    deck = read_deck(REANIMATOR)
    assert castable(disruption(KILL)[0], deck) and not castable(disruption(COUNTER)[0], deck)


def test_both_views_read_the_same_cell():
    ours = [*BEARS, *({**VOID, "isSideboard": True} for _ in range(4))]
    found = disrupts(ours, [{"name": "Reanimator", "cards": REANIMATOR}, {"name": "Bears", "cards": BEARS}])
    answer = next(i for i in found["items"] if i["type"] == "answer" and i["cards"] == ["Void"])
    assert answer["evidence"]["harm"] == round(harm_of(REANIMATOR, "Void"), 4)
    summary = {i["evidence"]["deck"]: i for i in found["items"] if i["type"] == "summary"}
    assert summary["Reanimator"]["evidence"]["in"] == {"Void": 4}
    assert summary["Bears"]["evidence"]["noGoodAnswer"]
    assert "Bear" not in summary["Reanimator"]["evidence"]["out"]
    assert json.loads(json.dumps(found)) == found


def test_the_sample_counts_near_identical_lists_once():
    decks = [{"name": "a", "cards": REANIMATOR}, {"name": "b", "cards": [KILL] * 4 + REANIMATOR[4:]}, {"name": "c", "cards": BEARS}]
    assert group_decks(decks) == [[0, 1], [2]]
    assert {k: meta_pool(decks)["Kill"][k] for k in ("lists", "groups", "copies", "main", "side")} == {
        "lists": 1, "groups": 1, "copies": 4, "main": 1, "side": 0}


def test_versions_change_with_rules_and_baseline_is_a_median():
    assert rules_version(KILL) != rules_version({**KILL, "manaCost": "{B}{B}"})
    assert deck_version(read_deck(BEARS)) != deck_version(read_deck(REANIMATOR))
    rows, cards = read_pool(POOL), distinct(POOL)
    columns = [column(cards, rows, read_deck(d)) for d in (REANIMATOR, BEARS, BEARS)]
    assert baseline(columns, rows)["Void"] == 0.0
