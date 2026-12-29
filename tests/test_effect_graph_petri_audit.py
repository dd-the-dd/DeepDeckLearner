"""What a card says and what the net does with it, from hand-built Engine IR: cards put back, delayed triggers,
amounts read on the target, whole zones shuffled away, and each kind of mana symbol."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
TAP = {"kind": "tap", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _zone(kind: str) -> dict[str, Any]:
    return {"kind": kind, "player": ME}


def _card(name: str, kind: str, cost: str = "", *rules: Any, **more: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "manaCost": cost, "rules": list(rules), **more}


def _spell(name: str, cost: str, *effects: Any, kind: str = "Instant", **rule: Any) -> dict[str, Any]:
    return _card(name, kind, cost, {"kind": "spellAbility", "source": SELF, "effects": list(effects), **rule})


def _makes(mana: Any, **more: Any) -> dict[str, Any]:
    return {"kind": "manaAbility", "source": SELF, "costs": [TAP],
            "effects": [{"kind": "addMana", "mana": mana, "player": ME, **more}]}


ISLAND = _card("Island", "Basic Land — Island", "", _makes("{U}"))
WASTES = _card("Wastes", "Basic Land", "", _makes("{C}"))
BEAR = _card("Bear", "Creature — Bear", "{1}{G}", power="2", toughness="2")
GIANT = _card("Giant", "Creature — Giant", "{4}{R}", power="5", toughness="5")
DRAW = {"kind": "drawCards", "count": _n(3), "player": ME}


def _at(net: Any, step: str = "main1", **places: float) -> dict[str, float]:
    marking = {p: n for p, n in initial_marking(net, active="me", step=step, life=20).items()
               if not p.startswith(("hand:", "lib:", "libSeen:"))}
    marking.update({p.replace("__", ":"): float(n) for p, n in places.items()})
    return marking


def _with(net: Any, zones: dict[str, list[str]], **places: float) -> dict[str, float]:
    marking = _at(net, **places)
    for zone, cards in zones.items():
        marking[f"{zone}:me"] = float(len(cards))
        marking.update({f"{zone}:me:{c}": float(n) for c, n in Counter(cards).items()})
    return marking


def _do(net: Any, marking: dict[str, float], *moves: str) -> dict[str, float]:
    for move in moves:
        assert net.enabled(marking, net.transitions[move]), move
        marking = net.settle(net.fire(marking, move))
    return marking


def _pass_to(net: Any, marking: dict[str, float], place: str) -> dict[str, float]:
    for _ in range(30):
        if marking.get(place, 0) >= 1:
            return marking
        move = next(t for t in net.transitions.values() if t.kind in {"pass", "draw"} and net.enabled(marking, t))
        marking = net.settle(net.fire(marking, move.id))
    raise AssertionError(place)


def _mana(**colors: float) -> dict[str, float]:
    return {"mana__me": sum(colors.values()), **{f"mana__me__{c}": n for c, n in colors.items()}}


def test_cards_put_back_from_the_hand_are_the_next_ones_drawn() -> None:
    two = {"kind": "minimum", "operands": [_n(2), {"kind": "countObjects", "objects": {
        "kind": "cardsInZone", "where": None, "zone": _zone("hand")}}]}
    storm = _spell("Storm", "{U}", DRAW, {
        "kind": "chooseCards", "id": "back", "count": two, "player": ME,
        "from": {"kind": "cardsInZone", "where": None, "zone": _zone("hand")}}, {
        "kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "back"},
        "to": {**_zone("library"), "position": "top"}})
    net = build_petri_net([storm, ISLAND, BEAR, GIANT], [ISLAND])
    start = _with(net, {"hand": ["Storm", "Bear", "Giant"], "lib": ["Island"] * 5}, **_mana(U=1))
    drawn = _do(net, start, "cast:me:Storm", *["draw:me:Island"] * 3)
    assert not any(net.enabled(drawn, t) for t in net.transitions.values() if t.kind in {"pass", "land"})
    after = _do(net, drawn, "putBack:me:top:Bear", "putBack:me:top:Giant")
    assert (after["hand:me"], after["lib:me"]) == (3, 4)  # three drawn, two put back
    after["drawReq:me"] = 1
    assert [t.id for t in net.transitions.values() if t.kind == "draw" and net.enabled(after, t)] == ["draw:me:Giant@top"]


def test_a_card_drawn_at_the_next_upkeep_is_drawn_then_and_not_before() -> None:
    bauble = _card("Bauble", "Artifact", "{0}", {
        "kind": "activatedAbility", "source": SELF, "costs": [TAP, {"kind": "sacrificePermanent", "permanent": SELF}],
        "effects": [{"kind": "installDelayedStepTrigger", "step": "upkeep", "controller": ME,
                     "effects": [{"kind": "drawCards", "count": _n(1), "player": ME}]}]})
    net = build_petri_net([bauble, ISLAND], [ISLAND])
    start = _with(net, {"lib": ["Island"] * 5}, bf__me__Bauble=1, perms__me=1, artifacts__me=1)
    used = _do(net, start, "act:me:Bauble:0")
    assert not used.get("drawReq:me")
    assert _pass_to(net, used, "phase:opponent:upkeep")["drawReq:me"] == 1


def _reanimate(name: str, *more: Any) -> dict[str, Any]:
    target = {"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1, "candidates": {
        "kind": "cards", "where": CREATURE, "zone": _zone("graveyard")}}
    back = {"kind": "moveCards", "bind": "back", "cards": {"kind": "chosenTargets", "id": "it"},
            "to": {**_zone("battlefield"), "tapped": False}}
    return _spell(name, "{B}", {"kind": "bind", "id": "value", "value": {
        "kind": "manaValueOf", "object": {"kind": "chosenTarget", "id": "it"}}}, back, *more, kind="Sorcery",
        declaration={"kind": "castingDeclaration", "decisions": [target]})


def test_life_lost_for_a_mana_value_is_the_one_of_the_card_returned() -> None:
    dark = _reanimate("Dark", {"kind": "loseLife", "amount": {"kind": "boundValue", "id": "value"}, "player": ME})
    net = build_petri_net([dark, BEAR, GIANT], [ISLAND])
    start = _with(net, {"hand": ["Dark"], "gy": ["Bear", "Giant"]}, **_mana(B=1))
    assert _do(net, start, "cast:me:Dark:Giant")["lifeLost:me"] == 5
    assert _do(net, start, "cast:me:Dark:Bear")["lifeLost:me"] == 2


def test_a_creature_returned_until_the_end_step_leaves_then() -> None:
    def later(kind: str) -> dict[str, Any]:
        return {"kind": "installDelayedStepTrigger", "step": "endStep", "captureBindings": ["back"], "controller": ME,
                "effects": [{"kind": kind, "permanent": {"kind": "singleBoundObject", "binding": "back"}}]}

    for kind, zone in (("exilePermanent", "exile:me"), ("sacrificePermanent", "gy:me:Giant")):
        net = build_petri_net([_reanimate("Rite", later(kind)), GIANT], [ISLAND])
        start = _with(net, {"hand": ["Rite"], "gy": ["Giant"]}, **_mana(B=1))
        there = _pass_to(net, _do(net, start, "cast:me:Rite:Giant"), "phase:me:main2")
        assert there["creatures:me"] == 1
        gone = _pass_to(net, there, "phase:me:end")
        assert (gone.get("creatures:me", 0), gone[zone]) == (0, 1)


def test_each_player_shuffles_hand_and_graveyard_away_but_not_the_spell_that_says_so() -> None:
    def each(bind: str, effect: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "forEachPlayer", "bind": bind, "players": {"kind": "eachPlayer"},
                "effects": [{**effect, "performer": {"kind": "boundValue", "id": bind}}]}

    def away(zone: str) -> dict[str, Any]:
        return {"kind": "moveCards", "cards": {"kind": "cardsInZone", "zone": _zone(zone)}, "to": {
            "kind": "library", "position": "bottom", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}

    echo = _spell("Echo", "{U}", each("a", away("hand")), each("b", away("graveyard")),
                  each("c", {"kind": "drawCards", "count": _n(7), "player": ME}), kind="Sorcery")
    net = build_petri_net([echo, BEAR, GIANT, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Echo", "Bear"], "gy": ["Giant"], "lib": ["Island"] * 9}, **_mana(U=1),
                  hand__opponent=3, gy__opponent=2, lib__opponent=30)
    after = _do(net, start, "cast:me:Echo")
    assert (after["lib:me"], after["lib:me:Bear"], after["lib:me:Giant"], after.get("lib:me:Echo", 0)) == (11, 1, 1, 0)
    assert (after.get("hand:me", 0), after["gy:me"], after["gy:me:Echo"], after["lib:opponent"]) == (0, 1, 1, 35)
    assert after["drawReq:me"] == after["drawReq:opponent"] == 7


def test_a_trigger_counts_the_counters_an_ability_further_down_the_card_puts() -> None:
    burden = {"kind": "countCounters", "counter": "burden", "object": SELF}
    ring = _card("Ring", "Artifact", "{4}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "stepBegan", "player": ME, "step": "upkeep"},
        "effects": [{"kind": "loseLife", "amount": burden, "player": ME}]}, {
        "kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [
            {"kind": "putCounters", "count": _n(1), "counter": "burden", "permanent": SELF}]})
    net = build_petri_net([ring], [ISLAND])
    start = _at(net, "untap", bf__me__Ring=1, perms__me=1, artifacts__me=1, pctr__me__Ring__burden=3)
    assert _pass_to(net, start, "phase:me:upkeep")["lifeLost:me"] == 3


def test_a_colourless_symbol_is_paid_with_colourless_mana_only() -> None:
    net = build_petri_net([_card("Seer", "Creature — Eldrazi", "{1}{C}", power="4", toughness="4"), ISLAND], [ISLAND])
    hand = {"hand": ["Seer"]}
    seer = net.transitions["cast:me:Seer"]
    assert not net.enabled(_with(net, hand, **_mana(U=2)), seer)
    assert net.enabled(_with(net, hand, **_mana(U=1, C=1)), seer)


def test_a_hybrid_symbol_takes_either_colour_and_a_phyrexian_one_its_colour_or_two_life() -> None:
    net = build_petri_net([_spell("Either", "{R/G}", DRAW), _spell("Oil", "{B/P}", DRAW), ISLAND], [ISLAND])

    def ways(card: str, life: float = 0, **mana: float) -> list[float]:
        marking = _with(net, {"hand": [card]}, **_mana(**mana), lifeLost__me=life)
        return [net.fire(marking, t.id).get("lifeLost:me", 0) - life for t in net.transitions.values()
                if t.kind == "cast" and t.card == card and net.enabled(marking, t)]

    assert ways("Either", R=1) == ways("Either", G=1) == [0] and ways("Either", U=1) == []
    assert ways("Oil", U=1) == [2] and sorted(ways("Oil", B=1)) == [0, 2]
    assert ways("Oil", life=19, U=1) == []  # one life left


def test_mana_for_some_spells_only_pays_for_no_other() -> None:
    cave = _card("Cave", "Land", "", _makes("{C}{C}", spendRestriction={"kind": "castSpell", "where": CREATURE}))
    golem = _card("Golem", "Artifact Creature — Golem", "{2}", power="2", toughness="2")
    net = build_petri_net([cave, golem, _card("Rock", "Artifact", "{2}"), WASTES], [ISLAND])
    start = _with(net, {"hand": ["Golem", "Rock"]}, bf__me__Cave=1, bf__me__Wastes=2, lands__me=3, perms__me=3)
    made = _do(net, start, "mana:me:Cave:0")
    assert net.enabled(made, net.transitions["cast:me:Golem"]) and not net.enabled(made, net.transitions["cast:me:Rock"])
    more = _do(net, made, "mana:me:Wastes:0", "mana:me:Wastes:0")
    assert net.enabled(_do(net, more, "cast:me:Golem"), net.transitions["cast:me:Rock"])  # its own mana went first
    assert net.enabled(_do(net, more, "cast:me:Rock"), net.transitions["cast:me:Golem"])


def test_mana_empties_at_each_step_but_what_is_kept_until_the_end_of_the_turn() -> None:
    herald = _card("Herald", "Creature — God", "{2}{R}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "spellCast", "player": ME, "where": None},
        "effects": [{"kind": "addMana", "mana": "{R}", "player": ME, "spendRestriction": {"retainedUntilEndOfTurn": True}}]},
        power="3", toughness="3")
    net = build_petri_net([herald, _card("Bead", "Artifact", "{0}"), _spell("Bolt", "{R}", DRAW)], [ISLAND])
    start = _with(net, {"hand": ["Bead", "Bolt"]}, bf__me__Herald=1, creatures__me=1, perms__me=1, **_mana(R=1, U=1))
    cast = _do(net, start, "cast:me:Bead")
    assert cast["mana:me"] == 3
    later = _pass_to(net, cast, "phase:me:main2")
    assert (later["mana:me"], later["mana:me:R"], later.get("mana:me:U", 0)) == (1, 1, 0)
    assert _pass_to(net, later, "phase:opponent:untap").get("mana:me", 0) == 0
    spent = _pass_to(net, {**cast, "mana:me": 0.0, "mana:me:R": 0.0, "mana:me:U": 0.0}, "phase:me:main2")
    assert spent.get("retained:me:R", 0) == 0


def test_a_mode_may_be_chosen_several_times_when_the_card_says_so() -> None:
    def mode(value: str, nth: int, effect: dict[str, Any]) -> dict[str, Any]:
        return {"kind": "conditional", "then": [effect], "condition": {
            "kind": "selectionCountAtLeast", "minimum": _n(nth), "value": value,
            "selection": {"kind": "decisionResult", "decisionId": "modes"}}}

    drain = {"kind": "dealDamage", "amount": _n(2), "recipient": {"kind": "opponentsOf", "player": ME}, "source": SELF}
    gain = {"kind": "gainLife", "amount": _n(3), "player": ME}
    choose = {"kind": "chooseModes", "id": "modes", "allowRepeated": True, "options": ["burn", "heal"],
              "minimum": 3, "maximum": _n(3)}
    thrice = _spell("Thrice", "{R}", *[mode("burn", n, drain) for n in (1, 2, 3)], *[mode("heal", n, gain) for n in (1, 2, 3)],
                    kind="Sorcery", declaration={"kind": "castingDeclaration", "decisions": [choose]})
    net = build_petri_net([thrice, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Thrice"]}, **_mana(R=1))
    results = {}
    for t in net.transitions.values():
        if t.kind == "cast" and t.card == "Thrice" and net.enabled(start, t):
            after = net.fire(start, t.id)
            results[tuple(t.provenance["modes"])] = (after.get("lifeLost:opponent", 0), after.get("lifeGained:me", 0))
    assert results == {("burn",) * 3: (6, 0), ("burn", "burn", "heal"): (4, 3), ("burn", "heal", "heal"): (2, 6),
                       ("heal",) * 3: (0, 9)}


def test_protection_from_everything_stops_damage_and_targeting_until_my_next_turn_when_cast_only() -> None:
    ward = _card("Ward", "Artifact", "{4}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
        "condition": {"kind": "wasCast", "object": SELF},
        "effects": [{"kind": "grantPlayerProtection", "from": ["everything"], "player": ME,
                     "duration": {"kind": "untilNextTurn", "player": ME}}]})
    rob = _spell("Rob", "{B}", {"kind": "discardCards", "count": _n(1), "player": {"kind": "chosenTarget", "id": "who"}},
                 declaration={"kind": "castingDeclaration", "decisions": [
                     {"kind": "chooseTargets", "id": "who", "minimum": 1, "maximum": 1, "candidates": {"kind": "players"}}]})
    thief = _spell("Thief", "{U}", {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "it"},
                                    "to": {**_zone("battlefield"), "tapped": False}}, kind="Sorcery",
                   declaration={"kind": "castingDeclaration", "decisions": [
                       {"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1, "candidates": {
                           "kind": "cards", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                           "zone": _zone("graveyard")}}]})
    net = build_petri_net([ward, thief, ISLAND], [BEAR, rob])
    shield = "prevent:me:opponent:protected"
    safe = _do(net, _with(net, {"hand": ["Ward"]}, **_mana(C=4), lib__opponent=30), "cast:me:Ward")
    assert safe[shield] > 0
    theirs = _pass_to(net, safe, "phase:opponent:main1")
    theirs.update({"hand:opponent": 1, "hand:opponent:Rob": 1, "mana:opponent": 1, "mana:opponent:B": 1})
    robs = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Rob" and t.side == "opponent"]
    assert {t.id for t in robs if net.enabled(theirs, t)} == {t.id for t in robs if "^self" in t.id}
    hit = net.transitions["hit:opponent:Bear:combatDamage"]
    struck = {**theirs, "phase:opponent:main1": 0, "phase:opponent:combatDamage": 1, "atk:opponent:Bear": 1}
    assert net.fire(struck, hit.id).get("lifeLost:me", 0) == 0
    assert net.fire({**struck, shield: 0}, hit.id)["lifeLost:me"] == 2
    assert not _pass_to(net, theirs, "phase:me:untap").get(shield)
    back = _do(net, _with(net, {"hand": ["Thief"], "gy": ["Ward"]}, **_mana(U=1)), "cast:me:Thief:Ward")
    assert back["bf:me:Ward"] == 1 and not back.get(shield)  # it was not cast


def test_a_creature_grows_for_the_spells_it_delves_and_those_that_leave_the_graveyard_later() -> None:
    spells = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": v} for v in ("Instant", "Sorcery")]}
    drake = _card("Drake", "Creature — Dragon", "{2}{U}", {
        "kind": "keywordAbility", "source": SELF, "ability": {"kind": "delve"}}, {
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
        "replacement": [{"kind": "putEnteringCounters", "counter": "+1/+1", "count": {
            "kind": "countDecisionCardsMatching", "decisionId": "delveCards", "where": spells}}]}, {
        "kind": "triggeredAbility", "source": SELF, "event": {
            "kind": "cardsLeftGraveyard", "aggregation": "perCard", "player": ME, "where": spells},
        "effects": [{"kind": "putCounters", "count": _n(1), "counter": "+1/+1", "permanent": SELF}]},
        power="3", toughness="3")
    net = build_petri_net([drake, _spell("Bolt", "{R}", DRAW), BEAR, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Drake"], "gy": ["Bolt", "Bolt", "Bear"]}, **_mana(U=1))
    cast = _do(net, start, "cast:me:Drake+delve2")
    asked = {t.id for t in net.transitions.values() if t.kind == "delve" and net.enabled(cast, t)}
    assert asked == {"delve:me@Drake:Bolt", "delve:me@Drake:spare?"}
    both = _do(net, cast, "delve:me@Drake:Bolt", "delve:me@Drake:Bolt")
    assert (both["boost:me:Drake"], both["tough:me:Drake"], both["gy:me"]) == (2, 2, 1)
    one = _do(net, cast, "delve:me@Drake:Bolt", "delve:me@Drake:spare?")
    assert (one["boost:me:Drake"], one["gy:me:Bolt"]) == (1, 1)
    another = _do(net, {**one, "hand:me": 1.0, "hand:me:Drake": 1.0, "mana:me": 2.0, "mana:me:U": 2.0},
                  "cast:me:Drake+delve1", "delve:me@Drake:Bolt")
    assert another.get("gy:me", 0) == 0


def _counted(mana: str, **amount: Any) -> dict[str, Any]:
    return _makes({"kind": "fixedMana", "symbol": mana, "amount": {"kind": "countPermanents", **amount}})


def test_mana_for_each_permanent_and_for_seven_cards_in_the_graveyard() -> None:
    grove = _card("Grove", "Legendary Land", "", _counted("G", player=ME, where=CREATURE))
    post = _card("Post", "Land — Locus", "", _counted("C", allPlayers=True, where={"kind": "subtypeContains", "value": "Locus"}))
    rite = _spell("Rite", "{1}{B}", {
        "kind": "conditional", "condition": {"kind": "compare", "operator": ">=", "right": _n(7), "left": {
            "kind": "countCards", "where": None, "zone": _zone("graveyard")}},
        "then": [{"kind": "addMana", "mana": "{B}{B}{B}{B}{B}", "player": ME}],
        "else": [{"kind": "addMana", "mana": "{B}{B}{B}", "player": ME}]})
    net = build_petri_net([grove, post, rite, BEAR], [post])
    marking = _at(net, bf__me__Grove=1, bf__me__Bear=2, tapped__me__Bear=1, bf__me__Post=2, tapped__opponent__Post=1)
    assert _do(net, marking, "mana:me:Grove:0")["mana:me:G"] == 3
    assert _do(net, marking, "mana:me:Post:0", "mana:me:Post:0")["mana:me:C"] == 6
    for cards, made in ((6, 3), (7, 5)):
        cast = _with(net, {"hand": ["Rite"], "gy": ["Bear"] * cards}, **_mana(B=2))
        ways = [t for t in net.transitions.values() if t.card == "Rite" and t.side == "me" and net.enabled(cast, t)]
        assert {net.fire(cast, t.id)["mana:me:B"] for t in ways} == {made}, [t.id for t in ways]


def test_a_land_that_enters_with_counters_goes_with_the_last_one() -> None:
    where = {"kind": "hasCounter", "counter": "depletion", "minimum": 0, "maximum": 0}
    lot = _card("Lot", "Land", "", {
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
        "replacement": [{"kind": "putEnteringCounters", "counter": "depletion", "count": _n(2)}]}, {
        "kind": "manaAbility", "source": SELF, "costs": [TAP, {
            "kind": "removeCounters", "counter": "depletion", "count": _n(1), "permanent": SELF}],
        "effects": [{"kind": "addMana", "mana": "{G}{G}", "player": ME}, {
            "kind": "conditional", "else": [], "condition": {"kind": "objectMatchesFilter", "object": SELF, "where": where},
            "then": [{"kind": "sacrificePermanent", "permanent": SELF}]}]})
    net = build_petri_net([lot], [ISLAND])
    once = _do(net, _with(net, {"hand": ["Lot"]}, landDrops__me=1), "play:me:Lot", "mana:me:Lot:1")
    assert (once["mana:me:G"], once["tapped:me:Lot"], once["lands:me"]) == (2, 1, 1)
    twice = _do(net, {**once, "tapped:me:Lot": 0, "bf:me:Lot": 1}, "mana:me:Lot:1:emptied")
    assert (twice["mana:me:G"], twice.get("lands:me", 0), twice.get("tapped:me:Lot", 0), twice["gy:me:Lot"]) == (4, 0, 0, 1)
    pair = {**once, "tapped:me:Lot": 0, "bf:me:Lot": 2, "lands:me": 2, "perms:me": 2, "pctr:me:Lot:depletion": 3}
    assert net.enabled(pair, net.transitions["mana:me:Lot:1"]) and not net.enabled(pair, net.transitions["mana:me:Lot:1:emptied"])


def test_a_removal_that_asks_the_mana_value_of_its_target_or_the_colours_spent() -> None:
    aim = {"kind": "chosenTarget", "id": "it"}
    aims = {"kind": "castingDeclaration", "decisions": [{"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1,
                                                         "candidates": {"kind": "permanents", "where": CREATURE}}]}

    def least(right: Any, effect: str) -> dict[str, Any]:
        return {"kind": "conditionalEffect", "else": [], "then": [{"kind": effect, "permanent": aim}], "condition": {
            "kind": "objectMatchesFilter", "object": aim, "where": {
                "kind": "compare", "operator": "<=", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}, "right": right}}}

    left = {"kind": "countEventsThisTurn", "event": "permanentLeftBattlefield", "player": ME, "where": None}
    push = _card("Push", "Instant", "{B}", {
        "kind": "spellAbility", "source": SELF, "declaration": aims, "effects": [least(_n(2), "destroyPermanent")]}, {
        "kind": "spellAbility", "source": SELF, "effects": [{
            "kind": "conditionalEffect", "else": [], "then": [least(_n(5), "destroyPermanent")],
            "condition": {"kind": "compare", "operator": ">=", "left": left, "right": _n(1)}}]})
    ending = _spell("Ending", "{X}{W}", least({"kind": "colorsOfManaSpentToCastSource"}, "exilePermanent"),
                    kind="Sorcery", declaration=aims)
    net = build_petri_net([push, ending, ISLAND], [BEAR, GIANT])

    def reached(card: str, **more: float) -> set[str]:
        marking = _with(net, {"hand": [card]}, **{"bf__opponent__Bear": 1, "bf__opponent__Giant": 1, "creatures__opponent": 2,
                                                  "perms__opponent": 2, **more})
        return {str(t.provenance["target"]) for t in net.transitions.values()
                if t.card == card and t.side == "me" and t.provenance.get("target") and net.enabled(marking, t)}

    assert reached("Push", **_mana(B=1)) == {"Bear"}
    assert reached("Push", **_mana(B=1), leftThisTurn__me=1) == {"Bear", "Giant"}
    assert reached("Ending", **_mana(W=1)) == set() == reached("Ending", **_mana(W=2))
    assert reached("Ending", **_mana(W=1, U=1)) == {"Bear"}


def _enters(*effects: Any, **rule: Any) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
            "effects": list(effects), **rule}


GONE = {"kind": "sacrificePermanent", "permanent": SELF}


def _unless(cost: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"kind": "tryPayCost", "id": "pay", "cost": cost, "player": ME}, {
        "kind": "conditional", "else": [], "then": [GONE],
        "condition": {"kind": "costWasPaid", "decisionId": "pay", "value": False, "required": True}}]


def test_a_creature_that_sacrifices_itself_as_it_enters_goes_to_the_graveyard_unless_its_trigger_is_countered() -> None:
    colossus = _card("Colossus", "Artifact Creature — Dreadnought", "{1}", _enters(*_unless(
        {"kind": "payChosenObjects", "action": "sacrifice", "where": CREATURE, "minimum": 0})), power="12", toughness="12")
    hush = _spell("Hush", "{U}", {"kind": "counterStackObject", "object": {"kind": "chosenTarget", "id": "it"}}, declaration={
        "kind": "castingDeclaration", "decisions": [{"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "stackItems", "where": {"kind": "or", "operands": [{"kind": "isActivatedAbility"}, {"kind": "isTriggeredAbility"}]}}}]})
    alone = build_petri_net([colossus, ISLAND], [ISLAND])
    dead = _do(alone, _with(alone, {"hand": ["Colossus"]}, **_mana(U=1)), "cast:me:Colossus@gen:U")
    assert (dead["gy:me:Colossus"], dead.get("creatures:me", 0), dead.get("artifacts:me", 0), dead.get("perms:me", 0)) == (1, 0, 0, 0)
    net = build_petri_net([colossus, hush, ISLAND], [ISLAND])
    held = _do(net, _with(net, {"hand": ["Colossus", "Hush"]}, **_mana(U=2)), "cast:me:Colossus@gen:U")
    assert held["new:me:Colossus"] == 1
    assert not any(net.enabled(held, t) for t in net.transitions.values() if t.kind == "pass")
    saved = _do(net, held, "cast:me:Hush@trig:me:Colossus:0")
    assert (saved["new:me:Colossus"], saved["creatures:me"], saved.get("gy:me:Colossus", 0)) == (1, 1, 0)


def test_echo_is_paid_once_or_the_creature_goes() -> None:
    marshal = _card("Marshal", "Creature — Goblin", "{1}{R}", {
        "kind": "triggeredAbility", "source": SELF, "condition": {"kind": "sourceNeedsEcho"},
        "event": {"kind": "stepBegan", "step": "upkeep", "player": ME},
        "effects": _unless({"kind": "payMana", "manaCost": "{1}{R}"})}, power="1", toughness="1")
    net = build_petri_net([marshal, ISLAND], [ISLAND])
    trigger = "trigger:me:Marshal:0"
    due = _at(net, "upkeep", bf__me__Marshal=1, creatures__me=1, perms__me=1, echo__me__Marshal=1,
              trig__me__Marshal__0=1, **_mana(R=2))
    assert not net.enabled(due, net.transitions[f"{trigger}:unmet"])
    paid = _do(net, due, f"{trigger}:paid@gen:R")
    assert paid["bf:me:Marshal"] == 1 and not paid.get("echo:me:Marshal") and not paid.get("mana:me")
    assert _do(net, {**paid, "trig:me:Marshal:0": 1}, f"{trigger}:unmet")["bf:me:Marshal"] == 1
    assert _do(net, due, trigger)["gy:me:Marshal"] == 1


def test_a_land_without_its_counters_makes_its_token_and_a_copy_of_it_has_none() -> None:
    depths = _card("Depths", "Legendary Snow Land", "", {
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
        "replacement": [{"kind": "putEnteringCounters", "counter": "ice", "count": _n(10)}]}, {
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{3}"}],
        "effects": [{"kind": "removeCounters", "counter": "ice", "count": 1, "permanent": SELF}]}, {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "stateConditionMet", "condition": {
            "kind": "compare", "operator": "==", "right": _n(0), "left": {"kind": "countCounters", "counter": "ice", "object": SELF}}},
        "effects": [{"kind": "performAction", "action": GONE, "onPerformed": [{
            "kind": "createTokens", "controller": ME, "quantity": _n(1), "token": {
                "name": "Avatar", "types": ["Creature"], "subtypes": ["Avatar"], "abilities": [{"kind": "flying"}],
                "power": _n(20), "toughness": _n(20)}}]}]})
    stage = _card("Stage", "Land", "", {
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{2}"}, TAP],
        "effects": [{"kind": "becomeCopyOfPermanent", "copy": {"kind": "chosenTarget", "id": "it"}, "object": SELF}],
        "declaration": {"kind": "castingDeclaration", "decisions": [{
            "kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1,
            "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}}}]}})
    net = build_petri_net([depths, stage, ISLAND], [ISLAND])
    start = _with(net, {}, bf__me__Depths=1, bf__me__Stage=1, lands__me=2, perms__me=2, pctr__me__Depths__ice=10, **_mana(U=3))
    assert _do(net, start, "act:me:Depths:1@gen:U")["pctr:me:Depths:ice"] == 9
    made = _do(net, start, "act:me:Stage:0@Depths:bf@gen:U")
    assert (made["new:me:Avatar"], made["creatures:me"], made["perms:me"]) == (1, 1, 1)
    assert (made["gy:me:Depths"], made.get("lands:me", 0), made.get("bf:me:Stage", 0)) == (2, 0, 0)
    last = _do(net, {**start, "pctr:me:Depths:ice": 1}, "act:me:Depths:1@gen:U")
    assert (last["new:me:Avatar"], last["bf:me:Stage"], last["lands:me"]) == (1, 1, 1)


def _look(which: str, away: str, count: int) -> list[dict[str, Any]]:
    looked = {"kind": "boundObjects", "binding": f"{which}LookedCards"}
    zone = _zone("graveyard") if which == "surveil" else {**_zone("library"), "position": "bottom"}
    return [{"kind": "lookAtTopCards", "bind": f"{which}LookedCards", "count": _n(count), "zone": _zone("library")},
            {"kind": "chooseCards", "id": f"{which}{away}Cards", "from": looked, "player": ME, "minimum": _n(0), "maximum": _n(count)},
            {"kind": "moveCards", "to": zone, "cards": {"kind": "decisionResult", "decisionId": f"{which}{away}Cards"}},
            {"kind": "moveCards", "to": {**_zone("library"), "position": "top"},
             "cards": {"kind": "decisionResult", "decisionId": f"{which}TopOrder"}}]


def test_surveil_and_scry_let_their_player_keep_the_cards_or_not_before_the_draw() -> None:
    one = {"kind": "drawCards", "count": _n(1), "player": ME}
    net = build_petri_net([_spell("Peek", "{U}", *_look("surveil", "Graveyard", 1), one),
                           _spell("Sift", "{U}", *_look("scry", "Bottom", 2), one), ISLAND, BEAR], [ISLAND])
    start = _with(net, {"hand": ["Peek", "Sift"], "lib": ["Bear", "Bear", "Bear"]}, **_mana(U=2))
    asked = _do(net, start, "cast:me:Peek")
    assert asked["lib:me"] == 3 and not net.enabled(asked, net.transitions["draw:me:Bear"])
    kept = _do(net, asked, "look:me:surveil:first:keep", "draw:me:Bear")
    away = _do(net, asked, "look:me:surveil:first:away", "draw:me:Bear")
    assert (kept["lib:me"], kept.get("gy:me:Bear", 0), away["lib:me"], away["gy:me:Bear"]) == (2, 0, 1, 1)
    sifted = _do(net, start, "cast:me:Sift", "look:me:scry:first:away", "look:me:scry:first:keep", "draw:me:Bear")
    assert (sifted["lib:me"], sifted["gy:me"]) == (2, 1)
    known = {**asked, "known:me": 1, "top:me:1:Bear": 1, "lib:me:Island": 2, "lib:me:Bear": 1}
    assert _do(net, known, "look:me:surveil:first:away")["gy:me:Bear"] == 1


def test_a_land_that_leaves_is_no_longer_counted() -> None:
    fetch = _card("Fetch", "Land", "", {
        "kind": "activatedAbility", "source": SELF, "costs": [TAP, GONE], "effects": [DRAW]})
    net = build_petri_net([fetch, ISLAND], [ISLAND])
    used = _do(net, _with(net, {}, bf__me__Fetch=1, lands__me=1, perms__me=1), "act:me:Fetch:0")
    assert not used.get("lands:me") and not used.get("perms:me")


def test_a_lock_on_a_mana_value_stops_the_spells_of_that_value_only() -> None:
    lock = _card("Lock", "Artifact", "{X}{X}", {
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF}, "replacement": [{
            "kind": "putEnteringCounters", "counter": "charge", "count": {"kind": "decisionResult", "decisionId": "xValue"}}]}, {
        "kind": "triggeredAbility", "source": SELF, "effects": [{"kind": "counterSpell", "spell": {"kind": "triggeringStackObject"}}],
        "event": {"kind": "spellCast", "anyPlayer": True, "where": {
            "kind": "compare", "operator": "==", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}},
            "right": {"kind": "countCounters", "counter": "charge", "object": SELF}}}})
    net = build_petri_net([lock, _spell("Peek", "{U}", DRAW), BEAR, ISLAND], [_spell("Bolt", "{U}", DRAW), ISLAND])
    start = _with(net, {"hand": ["Lock", "Peek", "Bear"]}, hand__opponent=1, hand__opponent__Bolt=1, mana__opponent=1,
                  mana__opponent__U=1, **_mana(U=2, G=2))
    assert net.enabled(start, net.transitions["cast:me:Peek"])
    one = _do(net, start, "cast:me:Lock:n1@gen:U")
    assert (one["pctr:me:Lock:charge"], one["mana:me"]) == (1, 2)
    casts = {t.card for t in net.transitions.values() if t.kind == "cast" and net.enabled({**one, "mana:me:U": 1, "mana:me": 3}, t)}
    assert casts == {"Bear"}


def _army(count: int) -> list[dict[str, Any]]:
    where = {"kind": "subtypeContains", "subtypeClass": "creature", "value": "Army"}
    there = {"kind": "controlsPermanent", "where": where}
    return [{"kind": "conditional", "condition": {"kind": "not", "operand": there}, "then": [{
                "kind": "createTokens", "controller": ME, "quantity": _n(1), "token": {
                    "name": "Army", "types": ["Creature"], "subtypes": ["Orc", "Army"], "power": 0, "toughness": 0}}]},
            {"kind": "conditional", "condition": there, "then": [
                {"kind": "choosePermanents", "id": "amassedArmy", "candidates": {"kind": "permanents", "controller": ME, "where": where},
                 "minimum": _n(1), "maximum": _n(1), "player": ME},
                {"kind": "putCounters", "counter": "+1/+1", "count": _n(count),
                 "permanent": {"kind": "decisionResult", "decisionId": "amassedArmy"}}]}]


def test_amass_makes_one_army_that_grows() -> None:
    net = build_petri_net([_spell("Muster", "{B}", *_army(1)), _spell("Horde", "{B}", *_army(2)), ISLAND], [ISLAND])
    first = _do(net, _with(net, {"hand": ["Muster", "Horde"]}, **_mana(B=2)), "cast:me:Muster")
    assert (first["new:me:Army"], first["creatures:me"], first["boost:me:Army"]) == (1, 1, 1)
    printed = net.kinds[("me", "Army")]["toughness"]  # a 0/0 with one counter: 1, then 3
    assert printed + first.get("tough:me:Army", 0) == 1
    second = _do(net, first, "cast:me:Horde")
    assert (second["new:me:Army"], second["creatures:me"], second["ctr:me:Army"], second["boost:me:Army"]) == (1, 1, 3, 3)
    assert printed + second["tough:me:Army"] == 3


def _bender() -> dict[str, Any]:
    """A creature that earthbends a land as it enters."""
    land = {"kind": "chosenTarget", "id": "earthbendLand"}
    return _card("Cub", "Creature — Badger", "{G}", _enters(
        {"kind": "becomeCreature", "object": land, "addTypes": ["Creature"], "basePower": _n(0), "baseToughness": _n(0)},
        {"kind": "grantKeyword", "keyword": "haste", "object": land},
        {"kind": "putCounters", "counter": "+1/+1", "count": _n(1), "permanent": land},
        {"kind": "emitAbilitySignal", "abilityId": "earthbend", "player": ME},
        declaration={"kind": "castingDeclaration", "decisions": [{
            "kind": "chooseTargets", "id": "earthbendLand", "minimum": 1, "maximum": 1,
            "candidates": {"kind": "permanents", "controller": ME, "where": {"kind": "cardTypeContains", "value": "Land"}}}]}), {
        "kind": "triggeredAbility", "source": SELF, "effects": [{"kind": "addMana", "mana": "{G}", "player": ME}],
        "event": {"kind": "controlledPermanentManaAbilityActivated", "player": ME, "where": CREATURE}}, power="2", toughness="2")


def test_an_earthbent_land_is_a_creature_that_taps_for_mana_and_comes_back() -> None:
    cub = _bender()
    bolt = _spell("Bolt", "{U}", {"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "it"}}, declaration={
        "kind": "castingDeclaration", "decisions": [{"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1,
                                                     "candidates": {"kind": "permanents", "where": CREATURE}}]})
    net = build_petri_net([cub, bolt, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Cub", "Bolt"]}, bf__me__Island=1, lands__me=1, perms__me=1, **_mana(G=1))
    asked = _do(net, start, "cast:me:Cub")
    assert not any(net.enabled(asked, t) for t in net.transitions.values() if t.kind in {"pass", "mana"})
    bent = _do(net, asked, "earthbend:me:Island")
    assert (bent["bf:me:Island+earth"], bent["creatures:me"], bent["lands:me"], bent["boost:me:Island+earth"]) == (1, 2, 1, 1)
    tapped = _do(net, bent, "mana:me:Island:0^Island+earth")
    assert (tapped["mana:me:U"], tapped["mana:me:G"], tapped["mana:me"]) == (1, 1, 2)
    back = _do(net, tapped, next(t.id for t in net.transitions.values() if t.card == "Bolt" and t.provenance.get("target") == "Island+earth"
                                 and net.enabled(tapped, t)))
    assert (back["tapped:me:Island"], back["lands:me"], back["creatures:me"], back.get("gy:me:Island", 0)) == (1, 1, 1, 0)


def test_a_live_earthbent_land_is_the_land_that_comes_back() -> None:
    # the Engine shows it as "Land Creature": it must not be read as a creature that no list has
    net = build_petri_net([_bender(), ISLAND], [BEAR])
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "stack": [], "events": [],
        "calculatedStats": {"a:1": {"currentPower": 2, "currentToughness": 2}},
        "players": [{"id": "a", "life": 20, "hand": [], "library": [], "battlefield": [
                        {**ISLAND, "instanceId": "a:1", "typeLine": "Basic Land Creature — Island", "counters": {"+1/+1": 2}}]},
                    {"id": "b", "life": 20, "hand": [], "battlefield": [], "library": []}]}})
    assert marking["bf:me:Island+earth"] == marking["lands:me"] == marking["creatures:me"] == 1
    dead = net.settle({**marking, "bf:me:Island+earth": 0, "blocking:me:Island+earth": 1, "dmg:me:Island+earth": 5})
    assert (dead["tapped:me:Island"], dead["lands:me"], dead.get("creatures:me", 0), dead.get("gy:me:Island", 0)) == (1, 1, 0, 0)


@pytest.mark.parametrize(("life", "left"), [(20, 10), (17, 8), (7, 3), (2, 1), (1, 0), (45, 22.5)])
def test_losing_half_a_life_total_rounded_up(life: int, left: float) -> None:
    half = {"kind": "divide", "round": "up", "right": _n(2),
            "left": {"kind": "lifeTotal", "player": {"kind": "triggeringPlayer"}}}
    slasher = _card("Slasher", "Creature — Zombie", "{B}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "combatDamageToPlayer", "source": SELF},
        "effects": [{"kind": "loseLife", "player": {"kind": "triggeringPlayer"}, "amount": half}]}, power="0", toughness="3")
    net = build_petri_net([slasher], [BEAR])
    start = {**_at(net), "startLife:opponent": float(life), "trig:me:Slasher:0": 1.0}
    assert life - net.settle(start).get("lifeLost:opponent", 0) == left


def _dig(look: int, take: int, where: Any = None, rest: str = "library", more: Any = None) -> list[dict[str, Any]]:
    seen = {"kind": "boundObjects", "binding": "lookedCards"}
    count = {"kind": "minimum", "operands": [_n(take), {"kind": "countObjects", "objects": seen}]}
    taken = {"kind": "decisionResult", "decisionId": "cardsForHand"}
    return [{"kind": "lookAtTopCards", "bind": "lookedCards", "count": _n(look), "zone": {"kind": "library", "player": ME}},
            {"kind": "chooseCards", "id": "cardsForHand", "from": seen, "player": ME, **({"where": where} if where else {}),
             "count": count if more is None else {"kind": "conditionalValue", "condition": more, "ifFalse": count, "ifTrue": _n(take + 1)}},
            {"kind": "moveCards", "cards": taken, "to": {"kind": "hand", "player": ME}},
            {"kind": "moveCards", "cards": {"kind": "setDifference", "left": seen, "right": taken},
             "to": {"kind": rest, "player": ME, **({"position": "bottom"} if rest == "library" else {})}}]


def test_a_dig_takes_cards_by_chance_and_not_any_card_of_the_library() -> None:
    net = build_petri_net([_spell("Stock", "{U}", *_dig(5, 2)), _spell("Hunt", "{U}", *_dig(4, 1, CREATURE, "graveyard")), BEAR, ISLAND],
                          [ISLAND])
    library = {"lib__me": 20, "lib__me__Bear": 4, "lib__me__Island": 16}
    start = _with(net, {"hand": ["Stock", "Hunt"]}, **library, **_mana(U=2))
    asked = _do(net, start, "cast:me:Stock")
    ready = [t for t in net.transitions.values() if net.enabled(asked, t)]
    assert {t.kind for t in ready} == {"draw"} and {t.card for t in ready} == {"Bear", "Island"}
    done = _do(net, asked, "dig:me:Stock:0:0:Bear", "dig:me:Stock:0:0:Island")
    assert (done["hand:me"], done["lib:me"]) == (3, 18) and not any(p.startswith("dig") for p, v in done.items() if v)
    hunted = _do(net, start, "cast:me:Hunt", "dig:me:Hunt:0:0:Bear")
    assert (hunted["hand:me:Bear"], hunted["lib:me"], hunted["gy:me"]) == (1, 16, 4)
    assert _do(net, start, "cast:me:Hunt", "dig:me:Hunt:0:0:none")["gy:me"] == 5


def test_a_dig_takes_one_more_card_under_its_condition() -> None:
    more = {"kind": "compare", "operator": ">=", "right": _n(1), "left": {
        "kind": "countCards", "where": {"kind": "cardTypeContains", "value": "Sorcery"}, "zone": {"kind": "graveyard", "player": ME}}}
    net = build_petri_net([_spell("Flow", "{U}", *_dig(3, 1, more=more), kind="Sorcery"), BEAR, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Flow"]}, lib__me=20, lib__me__Bear=20, **_mana(U=1))
    assert _do(net, start, "cast:me:Flow")["digReq:me:Flow:0:0"] == 1  # not itself, still being cast
    assert _do(net, {**start, "gy:me": 1.0, "gy:me:Flow": 1.0}, "cast:me:Flow")["digReq:me:Flow:0:0"] == 2


def _fetch(player: Any, **to: Any) -> list[dict[str, Any]]:
    """`player` may search their library for a basic land and put it onto the battlefield."""
    return [{"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": player, "candidates": {
                "kind": "cards", "where": {"kind": "typeLineContains", "value": "Basic"}, "zone": {"kind": "library", "player": player}}},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "found"}, "to": {"kind": "battlefield", "player": player, **to}},
            {"kind": "shuffleZone", "zone": {"kind": "library", "player": player}}]


def _quarter(bound: bool) -> dict[str, Any]:
    """"Destroy target land. Its controller may search their library for a basic land"."""
    land = {"kind": "chosenTarget", "id": "target"}
    its = {"kind": "controllerOf", "object": land}
    named = [{"kind": "bind", "id": "its", "value": its}] if bound else []
    who = {"kind": "boundValue", "id": "its"} if bound else its
    return _spell("Quarter", "{U}", *named, {"kind": "destroyPermanent", "permanent": land},
                  {"kind": "optionalEffects", "player": who, "effects": _fetch(who)},
                  declaration={"kind": "castingDeclaration", "decisions": [{
                      "kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                      "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Land"}}}]})


@pytest.mark.parametrize("bound", [False, True])
def test_the_controller_of_the_land_destroyed_searches_and_not_me(bound: bool) -> None:
    net = build_petri_net([_quarter(bound), WASTES, ISLAND], [WASTES, ISLAND])
    start = _with(net, {"hand": ["Quarter"]}, **_mana(U=1), lib__me=9, lib__me__Island=9, bf__opponent__Wastes=1, lands__opponent=1,
                  perms__opponent=1, lib__opponent=9, lib__opponent__Island=2)
    asked = _do(net, start, "cast:me:Quarter@Wastes")
    ready = {t.id: str(t.side) for t in net.transitions.values() if net.enabled(asked, t)}
    assert set(ready.values()) == {"opponent"}  # theirs to choose, before anything else
    found = _do(net, asked, next(i for i in ready if i.endswith(":Island")))
    assert (found["bf:opponent:Island"], found["lands:opponent"], found["lib:opponent"]) == (1, 1, 8)
    assert found["lib:me"] == 9 and not found.get("bf:me:Island")
    declined = _do(net, asked, next(i for i in ready if i.endswith(":declined")))
    assert not declined.get("lands:opponent") and declined["lib:opponent"] == 9


def test_a_land_found_enters_tapped_until_there_are_four() -> None:
    four = {"kind": "conditionalEffect", "else": [], "then": [
                {"kind": "untapPermanents", "objects": {"kind": "decisionResult", "decisionId": "found"}}],
            "condition": {"kind": "compare", "operator": ">=", "right": _n(4), "left": {
                "kind": "countPermanents", "player": ME, "where": {"kind": "cardTypeContains", "value": "Land"}}}}
    passage = _card("Passage", "Land", "", {
        "kind": "activatedAbility", "source": SELF, "costs": [TAP, {"kind": "sacrificePermanent", "permanent": SELF}],
        "effects": [*_fetch(ME, tapped=True), four]})
    net = build_petri_net([passage, ISLAND], [ISLAND])
    for others, tapped in ((2, 1), (3, 0)):
        start = _with(net, {"lib": ["Island"] * 5}, bf__me__Passage=1, bf__me__Island=others, lands__me=others + 1, perms__me=others + 1)
        done = _do(net, start, "act:me:Passage:0:Island")
        assert (done.get("tapped:me:Island", 0), done["bf:me:Island"], done["lands:me"]) == (tapped, others + 1 - tapped, others + 1)


CHARGES = {"kind": "countCounters", "counter": "charge", "object": SELF}
AS_MANY = {"kind": "compare", "operator": "==", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}, "right": CHARGES}
RUBY = _card("Ruby", "Artifact", "{0}", _makes("{R}"))


def test_a_card_is_put_in_play_only_at_the_mana_value_of_the_counters() -> None:
    charge = {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "stepBegan", "step": "upkeep", "player": ME}, "effects": [
        {"kind": "optionalEffects", "player": ME, "effects": [
            {"kind": "putCounters", "counter": "charge", "count": _n(1), "permanent": SELF}]}]}
    vial = _card("Vial", "Artifact", "{1}", charge, {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [
        {"kind": "chooseCards", "id": "one", "minimum": _n(0), "maximum": _n(1), "player": ME, "candidates": {
            "kind": "cards", "zone": _zone("hand"), "where": {"kind": "and", "operands": [CREATURE, AS_MANY]}}},
        {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "one"}, "to": _zone("battlefield")}]})
    net = build_petri_net([vial, BEAR, GIANT], [ISLAND])
    for charges, puts in ((1, set()), (2, {"act:me:Vial:1:Bear"}), (5, {"act:me:Vial:1:Giant"})):
        start = _with(net, {"hand": ["Bear", "Giant"]}, bf__me__Vial=1, perms__me=1, artifacts__me=1, pctr__me__Vial__charge=charges)
        assert {t.id for t in net.transitions.values() if t.kind == "activate" and net.enabled(start, t)} == puts
    upkeep = {**_at(net, "upkeep", bf__me__Vial=1, perms__me=1), "trig:me:Vial:0": 1.0}
    assert not _do(net, upkeep, "trigger:me:Vial:0:declined").get("pctr:me:Vial:charge")  # "you may"


def test_each_permanent_of_the_mana_value_of_the_counters_is_destroyed() -> None:
    bomb = _card("Bomb", "Artifact", "{X}", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "sunburst"}}, {
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "sacrificePermanent", "permanent": SELF}], "effects": [{
            "kind": "destroyPermanent", "permanent": {"kind": "eachPermanent", "where": {"kind": "and", "operands": [
                {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}, AS_MANY]}}}]})
    net = build_petri_net([bomb, ISLAND, RUBY], [BEAR, GIANT, RUBY])
    board = {"bf__opponent__Bear": 2, "bf__opponent__Giant": 1, "bf__opponent__Ruby": 1, "creatures__opponent": 3,
             "artifacts__opponent": 1, "perms__opponent": 4}
    cast = _do(net, _with(net, {"hand": ["Bomb"]}, **board, **_mana(U=1, R=1)), "cast:me:Bomb@colors:RU")
    assert cast["pctr:me:Bomb:charge"] == 2 and not cast.get("mana:me")
    after = _do(net, cast, "act:me:Bomb:1:mv2")
    assert (after["gy:opponent:Bear"], after["creatures:opponent"], after["bf:opponent:Ruby"], after["perms:opponent"]) == (2, 1, 1, 2)
    none = _do(net, _with(net, {}, **board, bf__me__Bomb=1, perms__me=1, artifacts__me=1), "act:me:Bomb:1:mv0")
    assert (none["gy:opponent:Ruby"], none["creatures:opponent"], none["gy:me"], none.get("perms:me", 0)) == (1, 3, 1, 0)


def test_one_more_card_is_drawn_with_a_small_hand() -> None:
    small = {"kind": "compare", "operator": "<=", "right": _n(1), "left": {"kind": "countCards", "where": None, "zone": _zone("hand")}}
    riddler = _card("Riddler", "Artifact Creature — Sphinx", "{U}", {
        "kind": "staticAbility", "source": SELF, "condition": small, "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
        "modifiers": [{"kind": "increaseDrawReplacementCount", "amount": 1, "player": ME}]}, power="4", toughness="6")
    look = _spell("Look", "{U}", {**DRAW, "count": _n(1)})
    net = build_petri_net([riddler, look, ISLAND], [ISLAND])
    for hand, there, asked in ((["Look"], 1, 2), (["Look", "Island"], 1, 2), (["Look", "Island", "Island"], 1, 1), (["Look"], 0, 1)):
        start = _with(net, {"hand": hand}, lib__me=9, lib__me__Island=9, bf__me__Riddler=there, **_mana(U=1))
        assert _do(net, start, "cast:me:Look")["drawReq:me"] == asked


def test_what_enters_tapped_is_untapped_once_per_amulet() -> None:
    amulet = _card("Amulet", "Artifact", "{1}", {
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "permanentEntered", "entryState": {"tapped": True}, "player": ME, "where": None},
        "effects": [{"kind": "untapPermanent", "permanent": {"event": "permanentEntered", "kind": "observedEventObject"}}]})
    gate = _card("Gate", "Land", "", {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
                                       "replacement": [{"kind": "setEnteringState", "object": SELF, "tapped": True}]}, _makes("{U}"))
    net = build_petri_net([amulet, gate, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Gate", "Island"]}, bf__me__Amulet=2, artifacts__me=2, perms__me=2, landDrops__me=2)
    ready = _do(net, start, "land:me:Gate" if "land:me:Gate" in net.transitions else "play:me:Gate")
    assert ready["tapped:me:Gate"] == 1 and ready["untapOwed:me:Gate"] == 2
    assert not net.enabled(ready, net.transitions["play:me:Island"])  # (the triggers are on the stack)
    twice = _do(net, ready, "trigger:me:Amulet:0:Gate", "mana:me:Gate:1", "trigger:me:Amulet:0:Gate", "mana:me:Gate:1")
    assert twice["mana:me:U"] == 2 and net.enabled(twice, net.transitions["play:me:Island"])
    assert not _do(net, start, "play:me:Island").get("untapOwed:me:Island")


def test_an_effect_under_a_condition_on_counts_is_done_only_while_it_holds() -> None:
    library = {"kind": "countCards", "where": None, "zone": {"kind": "library", "player": ME}}
    oracle = _card("Oracle", "Creature — Merfolk", "{U}{U}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
        "effects": [{"kind": "bind", "id": "whereX", "value": {"kind": "devotion", "colors": ["Blue"], "player": ME}},
                    {"kind": "conditional", "else": [], "then": [{"kind": "winGame", "player": ME}],
                     "condition": {"kind": "compare", "operator": ">=", "right": library,
                                   "left": {"kind": "boundValue", "id": "whereX"}}}]}, power="1", toughness="3")
    visions = _card("Visions", "Instant", "{U}", {"kind": "spellAbility", "effects": [
        {"kind": "conditional", "condition": {"kind": "compare", "operator": "<=", "left": {
            "kind": "countCards", "where": None, "zone": {"kind": "hand", "player": ME}}, "right": {"kind": "integer", "value": 0}},
         "then": [{"kind": "drawCards", "count": {"kind": "integer", "value": 3}, "player": ME}],
         "else": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME}]}]})
    net = build_petri_net([oracle, visions, ISLAND], [ISLAND])
    for cards, wins in ((2, 1), (3, 0)):  # (its own two blue symbols)
        start = _with(net, {"hand": ["Oracle"], "lib": ["Island"] * cards}, mana__me=2, mana__me__U=2)
        assert _do(net, start, "cast:me:Oracle").get("wins:me", 0) == wins, cards
    for hand, drawn in ((["Visions"], 3), (["Visions", "Island"], 1)):  # (the spell itself has left the hand)
        start = _with(net, {"hand": hand, "lib": ["Island"] * 9}, mana__me=1, mana__me__U=1)
        fired = net.fire(start, "cast:me:Visions")
        assert fired["drawReq:me"] == drawn, hand


def _entry(replacement: Any, **rule: Any) -> dict[str, Any]:
    return {"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
            "replacement": [replacement], **rule}


ENTERS_TAPPED = {"kind": "setEnteringState", "object": SELF, "tapped": True}


def test_a_land_enters_untapped_for_two_life_or_tapped() -> None:
    vents = _card("Vents", "Land — Island", "", _entry(
        {"kind": "conditional", "then": [ENTERS_TAPPED],
         "condition": {"kind": "not", "operand": {"kind": "costWasPaid", "decisionId": "optionalLifePayment"}}},
        decisions=[{"kind": "chooseWhetherToPay", "id": "optionalLifePayment", "player": ME,
                    "cost": {"kind": "payLife", "amount": _n(2)}}]), _makes("{U}"))
    net = build_petri_net([vents, ISLAND], [ISLAND])
    start = _with(net, {"hand": ["Vents"]}, startLife__me=3)
    tapped, ready = _do(net, start, "play:me:Vents"), _do(net, start, "play:me:Vents:untapped")
    assert tapped["tapped:me:Vents"] == 1 and not tapped.get("lifeLost:me")
    assert (ready["bf:me:Vents"], ready["lifeLost:me"], ready["lands:me"]) == (1, 2, 1) and not ready.get("tapped:me:Vents")
    assert not net.enabled({**start, "startLife:me": 1.0}, net.transitions["play:me:Vents:untapped"])


def test_a_land_enters_untapped_beside_three_islands_and_only_then_triggers() -> None:
    three = {"kind": "compare", "operator": ">=", "right": _n(3), "left": {
        "kind": "countPermanents", "player": ME, "where": {"kind": "subtypeContains", "value": "Island"}}}
    back = {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "spell"},
            "to": {"kind": "library", "player": ME, "position": "top"}}
    sanctuary = _card("Sanctuary", "Land — Island", "", _entry(ENTERS_TAPPED, condition={"kind": "not", "operand": three}), {
        "kind": "triggeredAbility", "source": SELF,
        "event": {"kind": "enterBattlefield", "object": SELF, "entryState": {"tapped": False}},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "spell", "minimum": 1, "maximum": 1, "candidates": {
                "kind": "cards", "where": {"kind": "cardTypeContains", "value": "Instant"}, "zone": {"kind": "graveyard", "player": ME}}}]},
        "effects": [{"kind": "optionalEffects", "player": ME, "effects": [back]}]}, _makes("{U}"))
    net = build_petri_net([sanctuary, ISLAND, _spell("Shock", "{R}", {"kind": "drawCards", "count": _n(1), "player": ME})], [ISLAND])
    start = _with(net, {"hand": ["Sanctuary"], "gy": ["Shock"]}, bf__me__Island=2, lands__me=2, perms__me=2)
    assert _do(net, start, "play:me:Sanctuary")["tapped:me:Sanctuary"] == 1
    assert not net.enabled(start, net.transitions["play:me:Sanctuary:untapped"])
    third = {**start, "bf:me:Island": 3.0, "lands:me": 3.0, "perms:me": 3.0}
    assert not net.enabled(third, net.transitions["play:me:Sanctuary"])
    entered = _do(net, third, "play:me:Sanctuary:untapped")
    assert entered["bf:me:Sanctuary"] == 1
    move = next(t.id for t in net.transitions.values() if t.kind == "trigger" and t.card == "Sanctuary" and t.provenance.get("picks") == "Shock")
    assert _do(net, entered, move)["lib:me:Shock"] == 1


def test_a_mox_gives_the_colours_of_the_card_exiled_with_it() -> None:
    held = {"kind": "cardsInZone", "where": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}},
            "zone": {"kind": "hand", "player": ME}}
    mox = _card("Mox", "Artifact", "{0}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
        "effects": [{"kind": "optionalEffects", "player": ME, "effects": [
            {"kind": "chooseCards", "id": "chosen", "from": held, "player": ME,
             "count": {"kind": "minimum", "operands": [_n(1), {"kind": "countObjects", "objects": held}]}},
            {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "chosen"}, "linkToSource": True,
             "to": {"kind": "exile", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}]}]},
        _makes({"kind": "linkedExiledCardColors", "amount": 1, "object": {"kind": "cardExiledWithSource", "link": "pair"}}))
    gold = _spell("Gold", "{R}{G}", {"kind": "drawCards", "count": _n(1), "player": ME})
    net = build_petri_net([mox, gold, ISLAND], [ISLAND])
    entered = _do(net, _with(net, {"hand": ["Mox", "Gold", "Island"]}), "cast:me:Mox")
    assert entered["hand:me"] == 2 and "trigger:me:Mox:0:Island" not in net.transitions
    lent = _do(net, entered, "trigger:me:Mox:0:Gold")
    assert (lent["hand:me"], lent["exile:me"]) == (1, 1)
    assert _do(net, lent, "mana:me:Mox:1:R")["mana:me:R"] == 1 and _do(net, lent, "mana:me:Mox:1:G")["mana:me:G"] == 1
    bare = _do(net, entered, "trigger:me:Mox:0:declined")
    assert not any(t.kind == "mana" and t.card == "Mox" and net.enabled(bare, t) for t in net.transitions.values())


def _moved(to: str, owner: dict = ME, **event: object) -> dict:
    return {"kind": "eventPattern", "lemma": "move", "to": "graveyard", "subject": {"object": {"kind": "cards", "owner": owner, "where": {
        "kind": "cardTypeContains", "value": to}}}, **event}


BACK = {"kind": "moveCards", "cards": SELF, "from": {"kind": "graveyard", "player": ME}, "to": {"kind": "battlefield", "player": ME}}


def test_a_creature_loses_a_minus_counter_when_a_land_goes_to_the_graveyard() -> None:
    shade = _card("Shade", "Creature", "{B}", {
        "kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
        "replacement": [{"kind": "putEnteringCounters", "counter": "-1/-1", "count": _n(2)}]}, {
        "kind": "triggeredAbility", "source": SELF, "event": _moved("Land", aggregation="oneOrMore"),
        "effects": [{"kind": "removeCounters", "count": 1, "counter": "-1/-1", "permanent": SELF}]}) | {"power": "4", "toughness": "4"}
    mine = _card("Mine", "Land", None, {
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
        "effects": [{"kind": "gainLife", "amount": _n(1), "player": ME}]})
    net = build_petri_net([shade, mine, ISLAND], [ISLAND])
    assert (net.kinds[("me", "Shade")]["power"], net.kinds[("me", "Shade")]["toughness"]) == (2.0, 2.0)
    m = _do(net, _with(net, {"hand": ["Shade"], "mana": {"B": 1}, "bf": ["Mine"]}), "cast:me:Shade")
    assert m["mctr:me:Shade"] == 2
    m = net.settle(_do(net, m, "act:me:Mine:0"))
    assert (m["mctr:me:Shade"], m["boost:me:Shade"], m["tough:me:Shade"]) == (1, 1, 1)


def test_a_card_that_dies_or_is_turned_over_brings_back_itself_only() -> None:
    ghast = _card("Ghast", "Creature", "{B}", {
        "kind": "triggeredAbility", "source": SELF, "triggerZone": "graveyard",
        "event": {"kind": "permanentEntered", "player": ME, "where": {"kind": "cardTypeContains", "value": "Land"}},
        "effects": [{"kind": "optionalEffects", "player": ME, "effects": [BACK]}]})
    engine = _card("Engine", "Artifact", "{1}", {
        "kind": "activatedAbility", "source": SELF, "activationZone": "graveyard", "costs": [{"kind": "payMana", "manaCost": "{B}"}],
        "effects": [BACK]})
    net = build_petri_net([ghast, engine, ISLAND], [ISLAND])
    m = _do(net, _with(net, {"hand": ["Island"], "gy": ["Ghast"]}), "play:me:Island")
    m = _do(net, m, "trigger:me:Ghast:0")
    assert m["new:me:Ghast"] == 1 and not m.get("gy:me")
    assert [t.id for t in net.transitions.values() if t.kind == "activate" and t.card == "Engine"] == ["act:me:Engine:0:Engine"]


def test_a_pact_is_paid_at_the_next_upkeep_or_the_game_is_lost() -> None:
    pact = _spell("Pact", "{0}", {"kind": "drawCards", "count": _n(1), "player": ME}, {
        "kind": "installDelayedStepTrigger", "controller": ME, "step": "upkeep", "turnOf": ME, "effects": [{
            "kind": "optionalPayCostPerformEffects", "player": ME, "effects": [], "cost": {"kind": "payMana", "manaCost": "{1}{U}"},
            "declineEffects": [{"kind": "loseGame", "player": ME}]}]})
    net = build_petri_net([pact, ISLAND], [ISLAND])
    due = next(p for p in net.places if p.startswith("trig:me:Pact:later:"))
    at = {**_at(net), due: 1.0, "mana:me": 2.0, "mana:me:U": 1.0, "mana:me:C": 1.0}
    paid, unpaid = (next(t for t in net.transitions.values() if t.card == "Pact" and "later" in t.id and
                         t.id.endswith(":unpaid") == end and net.enabled(at, t)) for end in (False, True))
    kept = net.settle(net.fire(at, paid.id))
    assert not kept.get("mana:me") and not kept.get("Lost:me")
    assert net.settle(net.fire(at, unpaid.id))["Lost:me"] == 1
    assert not net.enabled({**at, "mana:me": 0.0, "mana:me:U": 0.0, "mana:me:C": 0.0}, paid)


def _types_in(zone: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "countDistinctCardTypes", "zone": zone}


GOYF: dict[str, Any] = {  # power = the card types in all graveyards, toughness that plus 1; its damage mills, for a creature
    "name": "Goyf", "typeLine": "Creature — Lhurgoyf", "manaCost": "{B}", "power": "*", "toughness": "1+*", "rules": [
        {"kind": "staticAbility", "source": SELF, "characteristicDefining": True, "modifiers": [
            {"kind": "setBasePowerToughness", "objects": SELF, "power": _types_in({"kind": "anyGraveyard"}),
             "toughness": {"kind": "add", "left": _types_in({"kind": "anyGraveyard"}), "right": _n(1)}}]},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "combatDamageToPlayer", "source": SELF}, "effects": [
            {"kind": "optionalAction", "player": ME, "action": {
                "kind": "mill", "bind": "milled", "player": ME, "count": {"kind": "decisionResult", "decisionId": "damageAmount"}},
             "onPerformed": [
                {"kind": "chooseCards", "id": "kept", "from": {"kind": "boundObjects", "binding": "milled"}, "player": ME,
                 "minimum": _n(0), "maximum": _n(1), "where": {"kind": "cardTypeContains", "value": "Creature"}},
                {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "kept"},
                 "to": {"kind": "hand", "player": ME}}]}]}]}
HEAT: dict[str, Any] = {  # 2 damage to target creature, 6 instead with four card types in my graveyard
    "name": "Heat", "typeLine": "Instant", "manaCost": "{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "aim", "minimum": 1, "maximum": 1, "candidates": {
                "kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
         "effects": [{"kind": "conditional", "condition": {
             "kind": "compare", "operator": ">=", "right": _n(4),
             "left": _types_in({"kind": "graveyard", "player": ME})},
             **{branch: [{"kind": "dealDamage", "amount": _n(n), "source": SELF,
                          "recipient": {"kind": "chosenTarget", "id": "aim"}}] for branch, n in (("then", 6), ("else", 2))}}]}]}


def _plain(name: str, line: str) -> dict[str, Any]:
    return {"name": name, "typeLine": line, "manaCost": "{1}", "power": "5", "toughness": "5", "rules": []}


def test_a_size_follows_the_card_types_in_the_graveyards_and_its_damage_mills() -> None:
    rock, ox, plain = _plain("Rock", "Artifact"), _plain("Ox", "Creature — Ox"), _plain("Plain", "Land")
    net = build_petri_net([GOYF] * 4 + [HEAT] * 4 + [rock] * 4 + [plain] * 4 + [ox] * 4, [ox] * 20)
    m = net.settle({**initial_marking(net, active="me", step="main1"), "gy:me:Rock": 1.0, "gy:me": 1.0,
                    "gy:opponent:Ox": 2.0, "gy:opponent": 2.0})
    assert (m["boost:me:Goyf"], m["tough:me:Goyf"]) == (2, 2)  # an artifact and a creature
    m = net.settle({**m, "gy:me:Plain": 1.0})
    assert m["boost:me:Goyf"] == 3
    assert net.settle({**m, "gy:me:Rock": 0.0})["boost:me:Goyf"] == 2

    hit = next(t for t in net.transitions.values() if t.kind == "hit" and t.card == "Goyf")
    amount = next(w for p, w in hit.outputs if p == "trig:me:Goyf:1:amount")
    assert amount.value(m) == 3
    milled = net.transitions["trigger:me:Goyf:1"]
    asked = net.fire({**m, "trig:me:Goyf:1": 1.0, "trig:me:Goyf:1:amount": 3.0, "lib:me": 10.0}, milled.id)
    assert asked["digLeft:me:Goyf:1"] == 3 and asked["digReq:me:Goyf:1:0"] == 1
    assert {t.provenance["takes"] for t in net.transitions.values() if t.provenance.get("digs") == "me:Goyf:1"
            and t.kind == "draw" and t.side == "me"} == {None, "Goyf", "Ox"}  # a creature, or none


def test_damage_that_depends_on_the_card_types_in_a_graveyard() -> None:
    kinds = [_plain("Rock", "Artifact"), _plain("Ox", "Creature — Ox"), _plain("Plain", "Land"), _plain("Rite", "Sorcery")]
    net = build_petri_net([HEAT] * 4 + [c for c in kinds for _ in range(4)], [kinds[1]] * 20)
    ready = {**initial_marking(net, active="me", step="main1"), "hand:me": 1.0, "hand:me:Heat": 1.0, "mana:me": 1.0, "mana:me:R": 1.0,
             "bf:opponent:Ox": 1.0, "creatures:opponent": 1.0, "perms:opponent": 1.0}
    full = net.settle({**ready, "gy:me": 4.0, **{f"gy:me:{c['name']}": 1.0 for c in kinds}})
    marked, lethal = net.transitions["cast:me:Heat@Ox:marked"], net.transitions["cast:me:Heat@Ox"]
    assert net.fire(net.settle(ready), marked.id)["dmg:opponent:Ox"] == 2
    assert not net.enabled(net.settle(ready), lethal)
    assert net.enabled(full, lethal) and not net.enabled(full, marked)


FREE: dict[str, Any] = {"kind": "castAnyNumber", "player": ME, "withoutPayingManaCost": True, "sourceZone": "exile"}
HELD: dict[str, Any] = {"kind": "cardsExiledWithSource", "link": "pair"}
BOLT = _card("Bolt", "Instant", "{R}", {"kind": "spellAbility", "source": SELF, "effects": [
    {"kind": "gainLife", "amount": _n(3), "player": ME}]})


def _me_first(net: Any, **places: float) -> dict[str, float]:
    return {**initial_marking(net, active="me", step="main1"), **{p.replace("__", ":"): v for p, v in places.items()}}


def test_cascade_finds_a_lesser_nonland_card_and_offers_it() -> None:
    outburst = _card("Outburst", "Instant", "{3}", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "cascade"}})
    big, land = _plain("Big", "Creature — Ox"), _card("Hill", "Land")
    net = build_petri_net([outburst] * 4 + [BOLT] * 4 + [{**big, "manaCost": "{5}"}] * 4 + [land] * 8, [land] * 20)
    m = net.settle(net.fire(_me_first(net, hand__me=1, hand__me__Outburst=1, mana__me=3, lib__me=9, lib__me__Bolt=4, lib__me__Big=5),
                            "cast:me:Outburst"))
    found = [t.id for t in net.transitions.values() if t.provenance.get("gives") and t.kind == "draw" and net.enabled(m, t)]
    assert found == ["give:me:Outburst:cascade:Bolt"]  # neither a land, nor a card that costs as much, nor itself
    assert not any(net.enabled(m, t) for t in net.transitions.values() if t.kind == "pass")
    m = net.settle(net.fire(m, found[0]))
    m = net.settle(net.fire(m, "cast:me:Bolt@given"))
    assert m["lifeGained:me"] == 3 and m["gy:me:Bolt"] == 1 and m["storm:me"] == 2
    assert not m.get("given:me") and not m.get("exile:me")
    assert any(net.enabled(m, t) for t in net.transitions.values() if t.kind == "pass")


def test_a_card_hidden_under_a_land_is_cast_once_the_damage_is_dealt() -> None:
    knoll = _card(
        "Knoll", "Land", "",
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF}, "effects": [
            {"kind": "lookAtTopCards", "bind": "seen", "count": _n(4), "zone": _zone("library")},
            {"kind": "chooseCards", "id": "hidden", "count": _n(1), "player": ME, "from": {"kind": "boundObjects", "binding": "seen"}},
            {"kind": "moveCards", "linkToSource": True, "cards": {"kind": "decisionResult", "decisionId": "hidden"},
             "to": {"kind": "exile", "player": ME, "faceDown": True}},
            {"kind": "moveCards", "cards": {"kind": "setDifference", "left": {"kind": "boundObjects", "binding": "seen"},
                                            "right": {"kind": "decisionResult", "decisionId": "hidden"}},
             "to": {"kind": "library", "position": "bottom", "player": ME}}]},
        {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [{"kind": "conditional", "condition": {
            "kind": "compare", "operator": ">=", "right": _n(7), "left": {
                "kind": "countEventsThisTurn", "event": "damageDealt", "measure": "amount", "where": None,
                "player": {"kind": "opponentsOf", "player": ME}}}, "then": [{**FREE, "cards": HELD}], "else": []}]})
    ox = _plain("Ox", "Creature — Ox")
    net = build_petri_net([knoll] * 4 + [BOLT] * 8 + [ox] * 8, [ox] * 20)
    m = net.settle(net.fire(_me_first(net, hand__me=1, hand__me__Knoll=1, landDrops__me=1, lib__me=9, lib__me__Bolt=9), "play:me:Knoll"))
    m = net.settle(net.fire(m, "dig:me:Knoll:0:0:Bolt"))
    assert m["held:me:Knoll:me:Bolt"] == 1 and m["exile:me"] == 1 and not m.get("hand:me")
    asleep = net.settle(net.fire(m, "act:me:Knoll:1"))
    assert asleep["held:me:Knoll:me:Bolt"] == 1 and not asleep.get("given:me")
    awake = net.settle(net.fire({**m, "damaged:opponent": 7.0}, "act:me:Knoll:1"))
    assert awake["given:me:Bolt"] == 1 and net.enabled(awake, net.transitions["cast:me:Bolt@given"])
    hit = next(t for t in net.transitions.values() if t.kind == "hit" and t.side == "me" and t.card == "Ox")
    assert any(p == "damaged:opponent" for p, _ in hit.outputs)


def test_a_copy_of_the_card_a_permanent_holds_is_cast_each_time() -> None:
    scepter = _card(
        "Scepter", "Artifact", "{2}",
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF}, "effects": [
            {"kind": "optionalEffects", "player": ME, "effects": [
                {"kind": "chooseCards", "id": "imprinted", "count": _n(1), "player": ME, "from": {
                    "kind": "cards", "zone": _zone("hand"), "where": {"kind": "cardTypeContains", "value": "Instant"}}},
                {"kind": "moveCards", "linkToSource": True, "cards": {"kind": "decisionResult", "decisionId": "imprinted"},
                 "to": {"kind": "exile", "player": ME}}]}]},
        {"kind": "activatedAbility", "source": SELF, "costs": [TAP], "effects": [{"kind": "optionalAction", "player": ME, "action": {
            "kind": "createCardCopy", "bind": "copy", "card": {"kind": "cardExiledWithSource", "link": "pair"}},
            "onPerformed": [{**FREE, "cards": {"kind": "boundObjects", "binding": "copy"}}, {"kind": "ceaseToExist"}]}]})
    net = build_petri_net([scepter] * 4 + [BOLT] * 16, [BOLT] * 20)
    m = _me_first(net, bf__me__Scepter=1, artifacts__me=1, perms__me=1, exile__me=1, held__me__Scepter__me__Bolt=1)
    m = net.settle(net.fire(m, "act:me:Scepter:1"))
    m = net.settle(net.fire(m, "cast:me:Bolt@copied"))
    assert m["lifeGained:me"] == 3 and m["storm:me"] == 1
    assert m["held:me:Scepter:me:Bolt"] == 1 and m["exile:me"] == 1 and not m.get("gy:me")


def _exiles(count: int, until: str) -> dict[str, Any]:
    top = {"kind": "boundObjects", "binding": "top"}
    return {"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "bind", "id": "top", "value": {"kind": "libraryTopCards", "count": _n(count), "zone": _zone("library")}},
        {"kind": "moveCards", "cards": top, "to": {"kind": "exile", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}},
        {"kind": "grantPermission", "player": ME, "duration": {"kind": until}, "action": {
            "kind": "play", "card": top, "normalCostsApply": True, "normalTimingApplies": True}}]}


def _to_step(net: Any, m: dict[str, float], side: str, step: str) -> dict[str, float]:
    while m.get(f"phase:{side}:{step}", 0) < 1:
        for request in [p for p in m if p.startswith("drawReq:") and m[p] > 0]:
            m = {**m, request: 0.0}  # (which card is drawn does not matter here)
        m = net.settle(net.fire(m, next(t for t in net.transitions.values() if t.kind == "pass" and net.enabled(m, t))))
    return m


def test_cards_exiled_from_the_top_are_played_from_exile_while_they_may_be() -> None:
    for until, turns in (("untilEndOfCurrentTurn", 0), ("untilEndOfNextTurn", 1)):
        impulse = _card("Impulse", "Sorcery", "{1}{R}", _exiles(2, until))
        net = build_petri_net([impulse] * 4 + [BOLT] * 8 + [_card("Hill", "Land")] * 8, [BOLT] * 20)
        m = net.settle(net.fire(_me_first(net, hand__me=1, hand__me__Impulse=1, mana__me=3, mana__me__R=3, landDrops__me=1,
                                          lib__me=9, lib__me__Bolt=5, lib__me__Hill=4), "cast:me:Impulse"))
        assert not any(net.enabled(m, t) for t in net.transitions.values() if t.kind == "pass")
        for card in ("Bolt", "Hill"):
            m = net.settle(net.fire(m, next(t for t in net.transitions.values() if t.kind == "draw" and t.card == card
                                            and t.provenance.get("exiles") and net.enabled(m, t))))
        assert (m["exile:me"], m.get("hand:me", 0), m["lib:me"], m["playable:me:Bolt"], m["playable:me:Hill"]) == (2, 0, 7, 1, 1)
        played = net.settle(net.fire(net.settle(net.fire(m, "play:me:Hill@exiled")), "cast:me:Bolt@exiled"))
        assert (played["lifeGained:me"], played["lands:me"], played["gy:me:Bolt"], played.get("exile:me", 0)) == (3, 1, 1, 0)
        mine = _to_step(net, _to_step(net, m, "opponent", "main1"), "me", "main1")
        assert mine.get("playable:me:Bolt", 0) == turns and mine["exile:me"] == 2  # still in exile, playable or not
        assert not _to_step(net, mine, "opponent", "main1").get("playable:me:Bolt")


def test_a_hand_exiled_to_be_played_draws_as_many() -> None:
    hex_magic = _card("Hex", "Sorcery", "{R}", {"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "moveCards", "bind": "gone", "cards": {"kind": "cardsInZone", "zone": _zone("hand")},
         "to": {"kind": "exile", "player": ME}},
        {"kind": "drawCards", "player": ME, "count": {"kind": "countObjects", "objects": {"kind": "boundObjects", "binding": "gone"}}},
        {"kind": "grantPermission", "player": ME, "duration": {"kind": "untilEndOfNextTurn"}, "action": {
            "kind": "play", "card": {"kind": "boundObjects", "binding": "gone"}, "normalCostsApply": True}}]})
    net = build_petri_net([hex_magic] * 4 + [BOLT] * 16, [BOLT] * 20)
    m = net.settle(net.fire(_me_first(net, hand__me=3, hand__me__Hex=1, hand__me__Bolt=2, mana__me=1, mana__me__R=1, lib__me=9,
                                      lib__me__Bolt=9), "cast:me:Hex"))
    assert (m["playable:me:Bolt"], m["exile:me"], m["drawReq:me"], m.get("hand:me", 0)) == (2, 2, 2, 0)


def _instead(costs: list[Any], condition: Any = None) -> dict[str, Any]:
    return {"kind": "keywordAbility", "source": SELF, "ability": {
        "kind": "alternativeCost", "costs": costs, **({"condition": condition} if condition else {})}}


def test_a_free_cost_waits_for_its_condition() -> None:
    """Free only on the other player's turn, with a Swamp, or as the first spell of the game."""
    draws = {"kind": "spellAbility", "source": SELF, "effects": [DRAW]}
    swamp = _card("Swamp", "Basic Land — Swamp", "", _makes("{B}"))
    negation = _card("Negation", "Instant", "{1}{U}{U}", _instead(
        [{"kind": "exileCard", "where": {"kind": "colorContains", "value": "Blue"}, "zone": _zone("hand")}],
        {"kind": "notYourTurn"}), draws)
    snuff = _card("Snuff", "Instant", "{3}{B}", _instead(
        [{"kind": "payLife", "amount": _n(4), "player": ME}],
        {"kind": "compare", "operator": ">=", "right": _n(1), "left": {
            "kind": "countPermanents", "excludeSource": False, "player": ME,
            "where": {"kind": "subtypeContains", "value": "Swamp"}}}), draws)
    once = _card("Once", "Instant", "{1}{G}", _instead([], {
        "kind": "spellCastOrdinal", "ordinal": 1, "period": "game", "spell": SELF}), draws)
    net = build_petri_net([negation, snuff, once] * 4 + [swamp] * 8, [BEAR] * 20)

    def free(marking: dict[str, float], name: str) -> bool:
        return any(net.enabled(marking, t) for t in net.transitions.values() if t.id.startswith(f"cast:me:{name}@alt0"))

    hand = {"hand": ["Negation", "Negation", "Snuff", "Once"]}
    mine = _with(net, hand)
    assert not free(mine, "Negation") and not free(mine, "Snuff") and free(mine, "Once")
    theirs = {p: n for p, n in _with(net, hand).items() if not p.startswith("phase:me:")}
    assert free({**theirs, "phase:opponent:main1": 1.0}, "Negation")
    assert free(_with(net, {**hand, "bf": ["Swamp"]}), "Snuff")
    assert not free(_with(net, hand, castThisGame__me=1), "Once")


def test_a_spell_paid_with_two_lands_sacrifices_them() -> None:
    mountain = _card("Mountain", "Basic Land — Mountain", "", _makes("{R}"))
    blast = _card("Blast", "Instant", "{4}{R}{R}", _instead([
        {"kind": "sacrificePermanent", "count": _n(2), "where": {"kind": "subtypeContains", "value": "Mountain"}}]),
        {"kind": "spellAbility", "source": SELF, "effects": [DRAW]})
    net = build_petri_net([blast] * 4 + [mountain] * 16, [BEAR] * 20)
    ways = [t for t in net.transitions.values() if t.id.startswith("cast:me:Blast@alt0")]
    assert not any(net.enabled(_with(net, {"hand": ["Blast"], "bf": ["Mountain"]}, perms__me=1, lands__me=1), t) for t in ways)
    two = _with(net, {"hand": ["Blast"], "bf": ["Mountain"], "tapped": ["Mountain"]}, perms__me=2, lands__me=2)
    done = _do(net, two, next(t.id for t in ways if net.enabled(two, t)))
    assert (done["gy:me:Mountain"], done.get("perms:me", 0)) == (2, 0)


def test_a_creature_that_lost_its_abilities_triggers_nothing() -> None:
    enters = {"kind": "enterBattlefield", "object": SELF}
    drain = {"kind": "loseLife", "player": {"kind": "opponent", "of": ME}, "amount": _n(3)}
    herald = _card("Herald", "Creature — Human", "{0}", {
        "kind": "triggeredAbility", "source": SELF, "event": enters, "effects": [drain]}, power="1", toughness="1")
    dress = _card("Dress", "Enchantment", "{0}", {
        "kind": "staticAbility", "source": SELF, "modifiers": [{"kind": "loseAllAbilities", "objects": {
            "kind": "permanents", "where": CREATURE}}]})
    net = build_petri_net([herald, dress] * 10, [BEAR] * 20)
    alone = _do(net, _with(net, {"hand": ["Herald"]}), "cast:me:Herald")
    assert alone["lifeLost:opponent"] == 3
    dressed = _do(net, _with(net, {"hand": ["Herald", "Dress"]}), "cast:me:Dress")
    assert not net.enabled(dressed, net.transitions["cast:me:Herald"])
    quiet = _do(net, dressed, "cast:me:Herald~quiet")
    assert quiet["new:me:Herald"] == 1 and not quiet.get("lifeLost:opponent")


def _loyalty(cost: int, *effects: Any) -> dict[str, Any]:
    return {"kind": "activatedAbility", "source": SELF, "effects": list(effects), "activationCondition": {"kind": "sorceryTiming"},
            "activationLimit": {"id": "loyaltyAbility", "kind": "oncePerTurn"},
            "costs": [{"kind": "payLoyalty", "amount": _n(cost), "object": SELF}]}


def _then(target: Any, *effects: Any) -> dict[str, Any]:
    return {"kind": "createReflexiveTrigger", "controller": ME, "ability": {
        "kind": "triggeredAbility", "source": SELF, "effects": list(effects), "event": {"kind": "reflexiveTriggerCreated"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"id": "aimed", "kind": "chooseTargets", "minimum": 1, "maximum": 1, "candidates": target}]}}}


def test_a_creature_given_up_as_an_ability_resolves_pays_for_what_follows() -> None:
    hamster = _card("Hamster", "Creature — Hamster", "{R}", power="4", toughness="1")
    x = {"kind": "boundValue", "id": "whereX"}
    throw = {"kind": "performAction", "action": {
        "kind": "sacrificePermanents", "bind": "given", "count": _n(1), "player": ME, "where": CREATURE},
        "onPerformed": [_then(
            {"kind": "anyTarget"},
            {"kind": "bind", "id": "whereX", "value": {"kind": "powerOf", "object": {
                "kind": "singleBoundObject", "binding": "given"}}},
            {"kind": "dealDamage", "amount": x, "recipient": {"kind": "chosenTarget", "id": "aimed"}, "source": SELF},
            {"kind": "conditional", "else": [], "then": [{"kind": "drawCards", "count": x, "player": ME}], "condition": {
                "kind": "objectMatchesFilter", "object": {"kind": "boundObjects", "binding": "given"},
                "where": {"kind": "subtypeContains", "value": "Hamster"}}})]}
    destroy = {"kind": "optionalPayCostPerformEffects", "player": ME, "declineEffects": [],
               "cost": {"kind": "sacrificePermanent", "where": CREATURE},
               "effects": [_then({"kind": "permanents", "where": CREATURE},
                                 {"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "aimed"}})]}
    walker = _card("Walker", "Legendary Planeswalker — Minsc", "{2}", _loyalty(-2, throw), _loyalty(-2, destroy), loyalty="3")
    net = build_petri_net([walker, hamster, BEAR] * 7, [BEAR] * 20)
    start = _with(net, {"bf": ["Walker", "Hamster", "Bear"]}, creatures__me=2, perms__me=3, loyalty__me__Walker=3, once__me__Walker=1)
    thrown = _do(net, start, "act:me:Walker:0~Hamster")
    assert (thrown["lifeLost:opponent"], thrown["drawReq:me"]) == (4, 4)
    bear = _do(net, start, "act:me:Walker:0~Bear")
    assert (bear["lifeLost:opponent"], bear.get("drawReq:me", 0)) == (2, 0)
    foe = {**start, "bf:opponent:Bear": 1.0, "creatures:opponent": 1.0, "perms:opponent": 1.0}
    kill = _do(net, foe, "act:me:Walker:1@Bear~Hamster")
    assert (kill.get("bf:opponent:Bear", 0), kill.get("bf:me:Hamster", 0), kill["creatures:me"]) == (0, 0, 1)
    empty = {**foe, "bf:me:Hamster": 0.0, "bf:me:Bear": 0.0, "creatures:me": 0.0}
    assert not any(net.enabled(empty, t) for t in net.transitions.values() if t.id.startswith("act:me:Walker:1"))


def test_a_process_that_may_start_over_is_done_once() -> None:
    insect = {"kind": "createTokens", "controller": ME, "quantity": _n(1), "token": {
        "types": ["Creature"], "subtypes": ["Insect"], "colors": ["Green"], "abilities": [], "power": _n(1), "toughness": _n(1)}}
    again = {"kind": "repeatableProcess", "process": "again", "effects": [
        insect, {"kind": "mill", "player": ME, "count": _n(1), "bind": "milled"},
        {"kind": "conditional", "else": [], "then": [{"kind": "repeatProcess", "process": "again"}], "condition": {
            "kind": "compare", "operator": ">=", "right": _n(1), "left": {"kind": "countObjects", "objects": {
                "kind": "boundObjects", "binding": "milled"}}}}]}
    walker = _card("Walker", "Legendary Planeswalker — Grist", "{2}", _loyalty(1, again), loyalty="3")
    net = build_petri_net([walker, BEAR] * 10, [BEAR] * 20)
    done = _do(net, _with(net, {"bf": ["Walker"]}, perms__me=1, loyalty__me__Walker=3, once__me__Walker=1,
                          lib__me=5, lib__me__Bear=5), "act:me:Walker:0")
    assert (done["new:me:Insect"], done["loyalty:me:Walker"], round(done["gy:me"], 6)) == (1, 4, 1)


def test_a_trigger_on_the_nth_spell_waits_for_it() -> None:
    enchanted = {"kind": "not", "operand": CREATURE}
    cast = {"kind": "spellCast", "where": None}
    cutter = _card("Cutter", "Enchantment", "{0}", {
        "kind": "triggeredAbility", "source": SELF, "event": {**cast, "player": ME, "spellCastOrdinal": 2}, "effects": [DRAW]})
    sentinel = _card("Sentinel", "Enchantment", "{0}", {"kind": "triggeredAbility", "source": SELF, "effects": [DRAW], "event": {
        **cast, "opponentOfSourceController": True, "spellCastOrdinal": 1, "where": enchanted}})
    free = _card("Free", "Sorcery", "{0}", {"kind": "spellAbility", "source": SELF, "effects": []})
    man = _card("Man", "Creature — Elf", "{0}", power="1", toughness="1")
    net = build_petri_net([cutter, sentinel, free, man] * 5, [free, man] * 10)
    draws = [sum(w.value(start) for p, w in net.transitions["cast:me:Free"].outputs if p == "trig:me:Cutter:0")
             for n in range(4) for start in [_with(net, {"hand": ["Free"], "bf": ["Cutter"]}, storm__me=n)]]
    assert draws == [0, 1, 0, 0]
    place = next(p for p in net.cast_counts if p.startswith("castOf:opponent"))
    seen = "trig:me:Sentinel:0"
    first = net.transitions["cast:opponent:Free"]
    assert [sum(w.value({**_with(net, {"bf": ["Sentinel"]}), place: n}) for p, w in first.outputs if p == seen)
            for n in (0.0, 1.0)] == [1, 0]
    assert not any(p == seen for p, _ in net.transitions["cast:opponent:Man"].outputs)
    assert not any(p == seen for p, _ in net.transitions["cast:me:Free"].outputs)


def test_the_spells_already_cast_this_turn_count_for_storm() -> None:
    drain = {"kind": "loseLife", "player": {"kind": "opponent", "of": ME}, "amount": _n(2)}
    tendrils = _card("Tendrils", "Sorcery", "{0}", {"kind": "keywordAbility", "ability": {"kind": "storm"}, "source": SELF},
                     {"kind": "spellAbility", "source": SELF, "effects": [drain]})
    net = build_petri_net([tendrils] * 20, [BEAR] * 20)
    spell = {"kind": "spellCast", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "stack": [],
        "events": [*({**spell, "turnNumber": 3, "playerId": "a"} for _ in range(4)),
                   {**spell, "turnNumber": 3, "playerId": "b"}, {**spell, "turnNumber": 2, "playerId": "a"}],
        "players": [{"id": "a", "life": 20, "hand": [{**tendrils, "instanceId": "a:1"}], "battlefield": [], "library": []},
                    {"id": "b", "life": 20, "hand": [], "battlefield": [], "library": []}]}})
    assert (marking["storm:me"], marking["storm:opponent"]) == (4, 1)
    lost = sum(w.value(marking) for p, w in net.transitions["cast:me:Tendrils"].outputs if p == "lifeLost:opponent")
    assert lost == 12


def test_a_trigger_already_used_this_turn_is_not_used_again() -> None:
    scout = _card("Scout", "Creature — Elf", "{0}", {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "spellCast", "player": ME, "where": None},
        "effects": [DRAW], "triggerLimit": {"kind": "onceEachTurn"}}, power="1", toughness="1")
    net = build_petri_net([scout] * 20, [BEAR] * 20)
    done = {"kind": "triggeredAbilityResolved", "playerId": "a", "cardInstanceId": "a:1", "step": "precombatMain"}

    def read(turn: int) -> float:
        return marking_from_decision(net, {"playerId": "a", "observation": {
            "turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "stack": [], "events": [{**done, "turnNumber": turn}],
            "players": [{"id": "a", "life": 20, "hand": [], "library": [], "battlefield": [{**scout, "instanceId": "a:1"}]},
                        {"id": "b", "life": 20, "hand": [], "battlefield": [], "library": []}]}}).get("fired:me:Scout:0", 0)
    assert (read(3), read(2)) == (1, 0)


def test_a_permanent_that_left_this_turn_is_remembered() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 20)
    left = {"kind": "permanentLeftBattlefield", "step": "precombatMain", "cardInstanceId": "a:1", "playerId": "a"}
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "stack": [],
        "events": [{**left, "turnNumber": 3}, {**left, "turnNumber": 2}, {**left, "turnNumber": 2, "playerId": "b"}],
        "players": [{"id": q, "life": 20, "hand": [], "library": [], "battlefield": []} for q in ("a", "b")]}})
    assert (marking.get("leftThisTurn:me", 0), marking.get("leftThisTurn:opponent", 0)) == (1, 0)
