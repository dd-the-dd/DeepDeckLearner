"""What beats a deck and what a deck beats, on small made-up cards."""

from __future__ import annotations

import json

from deepdeck_examples.deck_insights.disruption import disruption
from deepdeck_examples.deck_insights.plans import _piece, read_deck
from deepdeck_examples.deck_insights.threats import (
    _reach,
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


def lock(name, *modifiers):
    return card(name, "{1}", "Artifact", [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [m]} for m in modifiers])


NO_ENTER = {"kind": "prohibitEnterBattlefieldFromZones", "where": CREATURE, "zones": ["graveyard", "library"]}
NO_CAST = {"kind": "prohibitCastFromZones", "where": None, "zones": ["graveyard", "library"]}


def test_a_lock_on_entering_from_the_graveyard_closes_reanimation():
    cage = lock("Cage", NO_ENTER, NO_CAST)
    found = column(distinct([cage, VOID]), read_pool([cage, VOID]), read_deck(REANIMATOR))
    assert found["Cage"].raw == found["Void"].raw == 1.0
    assert found["Cage"].value == found["Void"].value


def test_the_locks_of_one_card_count_together():
    # Half of the cards that come back enter by themselves, half are cast from there.
    crawler = card("Crawler", "{B}", "Creature — Zombie", [{
        "kind": "triggeredAbility", "source": {"kind": "self"}, "event": {"kind": "upkeep", "zone": {"kind": "graveyard"}},
        "effects": [{"kind": "moveCards", "cards": {"kind": "self"}, "to": {"kind": "battlefield"}}]}], "2", "2")
    ghost = card("Ghost", "{B}", "Creature — Spirit", [
        {"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "escape"}}], "2", "2")
    fill = card("Fill", "{B}", "Sorcery", [{"kind": "spellAbility", "source": {"kind": "self"},
                                           "effects": [{"kind": "mill", "player": ME, "count": {"kind": "integer", "value": 4}}]}])
    pool = [lock("Enter", NO_ENTER), lock("Cast", NO_CAST), lock("Both", NO_ENTER, NO_CAST)]
    cells = column(distinct(pool), read_pool(pool), read_deck([SWAMP] * 24 + [crawler] * 8 + [ghost] * 8 + [fill] * 20))
    assert cells["Both"].raw == 1.0 > max(cells[n].raw for n in ("Enter", "Cast") if n in cells)


def token_land(name, event):
    return card(name, line="Land", rules=[{"kind": "triggeredAbility", "source": {"kind": "self"}, "event": event, "effects": [
        {"kind": "createTokens", "quantity": {"kind": "integer", "value": 1}, "controller": ME, "token": {
            "types": ["Creature"], "subtypes": ["Zombie"], "colors": ["Black"], "power": {"kind": "integer", "value": 2},
            "toughness": {"kind": "integer", "value": 2}}}]}])


def test_one_token_gone_does_not_stop_its_source():
    plan = read_deck(BEARS).plans[0]
    field = _piece(token_land("Field", {"kind": "permanentEntered", "where": {"kind": "cardTypeContains", "value": "Land"}}), 4)
    once = _piece(token_land("Tomb", {"kind": "enterBattlefield", "object": {"kind": "self"}}), 4)
    one, sweep = disruption(KILL)[0], {**disruption(KILL)[0], "each": True}
    ruin = {"kind": "removal", "how": "destroy", "where": {"kind": "cardTypeContains", "value": "Land"}}
    assert field.again and not once.again
    assert [_reach(one, p, plan) for p in (field, once)] == [0.0, 1.0]
    assert _reach(sweep, field, plan) == 0.5
    assert _reach(ruin, field, plan) == 1.0  # the land itself


def test_a_plan_from_outside_shows_its_weak_point():
    combo = {"label": "bear loop", "turn": 4, "order": ["cast Bear", "return Giant"], "pieces": [
        {"cards": ["Bear"], "need": 1, "zones": ["hand", "battlefield"]},
        {"cards": ["Giant"], "zones": ["library", "graveyard", "battlefield"]}]}
    deck = [SWAMP] * 40 + [BEAR] * 19 + [GIANT]
    assert "Void" not in {n for i in threats(deck, POOL)["items"] for n in i["cards"]}
    found = threats(deck, POOL, plans=[combo])
    top = next(i for i in found["items"] if i["cards"] == ["Void"])
    assert top["evidence"]["hits"] == ["Giant"] and top["evidence"]["plan"] == "outside"
    assert "In order: cast Bear, then return Giant." in top["why"]
    assert threats(deck, POOL, deck=read_deck(deck), plans=[combo])["items"] == found["items"]
    assert len(read_deck(deck, [{"pieces": [{"cards": ["Absent"]}]}]).plans) == len(read_deck(deck).plans)


def test_titles_name_the_piece_and_the_turn_and_no_win_rate():
    found = threats(REANIMATOR, POOL)
    top = next(i for i in found["items"] if i["cards"] == ["Void"])
    assert top["title"].startswith("Void keeps Giant out of the graveyard: it stops your reanimation if it is in play by turn ")
    words = json.dumps([[i["title"], i["why"]] for i in found["items"]])
    assert "win chance" not in words and "win rate" not in words
    assert all("%" not in i["title"] for i in found["items"])


def test_a_spare_copy_survives_one_answer():
    def hurt(need):
        combo = {"label": "loop", "turn": 4, "pieces": [{"cards": ["Giant"], "zones": ["hand", "stack"]},
                                                        {"cards": ["Bear"], "need": need, "zones": ["library", "battlefield"]}]}
        deck = read_deck([SWAMP] * 40 + [GIANT] * 18 + [BEAR] * 2, [combo])
        return column(distinct([KILL]), read_pool([KILL]), deck).get("Kill")

    assert hurt(1) is None and hurt(2).raw == 1.0
