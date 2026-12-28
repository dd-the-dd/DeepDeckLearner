"""What a card says and what the net does with it, from hand-built Engine IR: cards put back, delayed triggers,
amounts read on the target, whole zones shuffled away, and each kind of mana symbol."""

from __future__ import annotations

from collections import Counter
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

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


def _makes(mana: str, **more: Any) -> dict[str, Any]:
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
        move = next(t for t in net.transitions.values() if t.kind == "pass" and net.enabled(marking, t))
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
