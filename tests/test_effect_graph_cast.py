from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import analyze_effect_graph, build_effect_graph
from deepdeck_examples.effect_graph.cast_profile import parse_cost
from deepdeck_examples.effect_graph.cast_report import CastLayer

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
SAMPLES = 150


def deck(name: str) -> list[dict[str, Any]]:
    return [CARDS[card] for card in FIXTURE["decks"][name]]


def cards(**counts: int) -> list[dict[str, Any]]:
    names = {k.replace("_", " "): v for k, v in counts.items()}
    return [CARDS[n] for n, count in names.items() for _ in range(count)]


def reanimator(*, goryos: bool = False, swamps_only: bool = False) -> list[dict[str, Any]]:
    lands = cards(Swamp=16) if swamps_only else cards(Underground_Sea=4, Bayou=4, Polluted_Delta=4, Marsh_Flats=4)
    spells = cards(Griselbrand=4, Reanimate=4, Entomb=4, Dark_Ritual=4, Lotus_Petal=4, Unmask=4, Putrid_Imp=4)
    filler = cards(Cabal_Therapy=8) if not goryos else cards(Cabal_Therapy=4) + [CARDS["Goryo's Vengeance"]] * 4
    return lands + spells + filler + cards(Swamp=4)


def islands(**extra: int) -> list[dict[str, Any]]:
    return cards(Island=20) + cards(**extra) + cards(Brainstorm=40 - sum(extra.values()))


def card(analysis: dict[str, Any], side: str, name: str) -> dict[str, Any]:
    return next(c for c in analysis["castLayer"]["cards"] if c["side"] == side and c["card"] == name)


def route(info: dict[str, Any], kind: str, enabler: str | None = None) -> dict[str, Any]:
    return next(r for r in info["routes"] if r["routeKind"] == kind and (enabler is None or r.get("enabler") == enabler))


def test_mana_costs_parse_amount_and_colours() -> None:
    assert parse_cost("{4}{B}{B}{B}{B}") == {"generic": 4, "pips": {"B": 4}, "total": 8}
    assert parse_cost("{B/P}")["total"] == 0


def test_griselbrand_hard_cast_is_the_fallback_and_reanimation_the_intended_route() -> None:
    analysis = analyze_effect_graph(build_effect_graph(reanimator(), islands()), samples=SAMPLES)
    griselbrand = card(analysis, "me", "Griselbrand")
    hard, reanimate = route(griselbrand, "hardCast"), route(griselbrand, "reanimation", "Reanimate")
    assert hard["turn80"] is None or hard["turn80"] >= 8
    assert reanimate["turn80"] is not None and reanimate["turn80"] <= 2
    assert {b["card"] for b in reanimate["binners"]} >= {"Entomb", "Putrid Imp"}
    assert griselbrand["intended"] == reanimate["id"]
    assert griselbrand["fallback"] == hard["id"]
    assert reanimate["piecesCurve"][3] > reanimate["piecesCurve"][0]
    # The route makes the graveyard the best zone for it.
    zones = CastLayer(build_effect_graph(reanimator(), islands()), samples=SAMPLES).zone_values("me:Griselbrand")
    assert zones["graveyard"]["value"] > zones["library"]["value"]


def test_an_aura_that_enchants_a_card_in_a_graveyard_is_a_reanimation_route() -> None:
    graph = build_effect_graph([*reanimator(), *cards(Animate_Dead=4)], islands())
    moves = [e for e in graph["edges"] if e["type"] == "moves" and str(e.get("via")).startswith("ability:me:Animate Dead:")]
    assert {(e["from"], e["to"]) for e in moves} == {
        ("res:me:graveyard", "res:me:creatures"), ("res:opponent:graveyard", "res:me:creatures")}
    assert all(e["chosen"] and e["filter"] == {"kind": "cardTypeContains", "value": "Creature"} for e in moves)
    animate = route(card(analyze_effect_graph(graph, samples=SAMPLES), "me", "Griselbrand"), "reanimation", "Animate Dead")
    # its own enter trigger brings the creature back: the two mana are paid that turn, nothing before it
    assert animate["deploy"]["total"] == 2 and animate["setup"] is None


def test_an_aura_on_a_permanent_moves_no_card_out_of_a_graveyard() -> None:
    aura = {**CARDS["Animate Dead"], "name": "Leash"}
    enchant = {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}
    aura["rules"] = [{**aura["rules"][0], "ability": enchant}, *aura["rules"][1:]]
    graph = build_effect_graph([aura], islands())
    assert not [e for e in graph["edges"] if e["type"] == "moves" and str(e.get("via")).startswith("ability:me:Leash:")]


def test_force_of_will_pitch_route() -> None:
    analysis = analyze_effect_graph(build_effect_graph(deck("Izzet Delver")), samples=SAMPLES)
    force = card(analysis, "me", "Force of Will")
    pitch = route(force, "alternativeCost")
    assert pitch["deploy"]["total"] == 0 and pitch["life"] == 1
    assert pitch["pitch"] == {"kind": "colorContains", "value": "Blue"}
    assert pitch["turn80"] == 1 and pitch["free"]
    assert force["intended"] == pitch["id"]


def test_the_pitch_route_needs_another_blue_card_in_hand() -> None:
    from deepdeck_examples.effect_graph.castability import Simulator
    from deepdeck_examples.effect_graph.routes import find_routes

    def given(deck: list[dict[str, Any]]) -> list[float]:
        graph = build_effect_graph(deck)
        sim = Simulator([c for c in graph["cards"] if c["side"] == "me"], samples=SAMPLES)
        pitch = next(r for r in find_routes(graph)["me:Force of Will"] if r.get("pitch"))
        return sim.curve(pitch, start="given")

    assert given(cards(Force_of_Will=1, Island=59)) == [0.0] * 10  # never itself
    alone = given(cards(Force_of_Will=4, Lightning_Bolt=20, Island=36))  # three other Forces
    blue = given(cards(Force_of_Will=4, Brainstorm=20, Island=36))
    assert 0.1 < alone[0] < 0.5 and blue[0] > 0.9


def test_daze_returns_an_island_instead_of_paying() -> None:
    analysis = analyze_effect_graph(build_effect_graph(deck("Izzet Delver")), samples=SAMPLES)
    daze = card(analysis, "me", "Daze")
    alternative = route(daze, "alternativeCost")
    assert alternative["returnLand"] == {"kind": "subtypeContains", "value": "Island"}
    assert alternative["deploy"]["total"] == 0 and alternative["free"]
    assert alternative["castableCurve"][0] > 0.7
    assert alternative["turn80"] < route(daze, "hardCast")["turn80"]


def test_land_drop_cap_slows_field_of_the_dead_unless_manabond_puts_lands_in() -> None:
    names = [
        "Abundant Countryside", "Ancient Tomb", "Cavern of Souls", "City of Traitors", "Eldrazi Temple",
        "Eye of Ugin", "Wasteland", "Reliquary Tower", "Bayou", "Underground Sea", "Volcanic Island",
        "Verdant Catacombs", "Undercity Sewers", "Underground Mortuary",
    ]
    lands = [CARDS[n] for n in names for _ in range(3)] + cards(Field_of_the_Dead=4)
    plain = lands + cards(Brainstorm=14)
    with_manabond = lands + cards(Manabond=4, Brainstorm=10)
    slow = CastLayer(build_effect_graph(plain), samples=SAMPLES).card("me:Field of the Dead")
    fast = CastLayer(build_effect_graph(with_manabond), samples=SAMPLES).card("me:Field of the Dead")
    assert slow["condition"] == {"kind": "distinctLandNames", "atLeast": 7}
    assert slow["onlineTurn80"] is None or slow["onlineTurn80"] >= 7
    assert fast["onlineTurn80"] is not None and fast["onlineTurn80"] < (slow["onlineTurn80"] or 11)
    assert fast["onlineCurve"][4] > slow["onlineCurve"][4]


def cut(analysis: dict[str, Any], actor: str) -> dict[str, Any]:
    return next(c for c in analysis["castLayer"]["routeCuts"] if c["card"] == actor and c["side"] == "opponent")


def test_wasteland_weighs_by_how_much_the_opponent_needs_nonbasic_lands() -> None:
    wasteland = islands(Wasteland=4)
    nonbasic = analyze_effect_graph(build_effect_graph(reanimator(), wasteland), samples=SAMPLES)
    basic = analyze_effect_graph(build_effect_graph(reanimator(swamps_only=True), wasteland), samples=SAMPLES)
    assert cut(nonbasic, "Wasteland")["weight"] > 0
    assert cut(basic, "Wasteland")["weight"] == 0


def test_surgical_extraction_cuts_the_reanimation_route() -> None:
    analysis = analyze_effect_graph(build_effect_graph(reanimator(), islands(Surgical_Extraction=4)), samples=SAMPLES)
    surgical = cut(analysis, "Surgical Extraction")
    effect = next(e for e in surgical["effects"] if e["card"] == "Griselbrand")
    assert effect["from"] is not None and effect["from"] <= 2
    assert effect["to"] is None or effect["to"] >= 8
    assert "cuts the route of" in surgical["text"]
    interaction = next(i for i in analysis["interactions"] if i["card"] == "Surgical Extraction")
    assert interaction["weight"] == surgical["weight"] > 0


def test_redundant_routes_lower_a_counter_s_weight() -> None:
    counter = islands(Force_of_Will=4)
    alone = analyze_effect_graph(build_effect_graph(reanimator(), counter), samples=SAMPLES)
    redundant = analyze_effect_graph(build_effect_graph(reanimator(goryos=True), counter), samples=SAMPLES)
    single = next(e for e in cut(alone, "Force of Will")["effects"] if e["card"] == "Griselbrand")
    double = next(e for e in cut(redundant, "Force of Will")["effects"] if e["card"] == "Griselbrand")
    assert double["redundancy"] > single["redundancy"]
    assert double["delay"] < single["delay"]


def test_routes_are_graph_nodes_with_provenance_and_deck_summaries() -> None:
    graph = build_effect_graph(deck("Reanimator"), deck("Izzet Delver"))
    routes = [n for n in graph["nodes"] if n["type"] == "route" and n["card"] == "Griselbrand"]
    assert {r["routeKind"] for r in routes} >= {"hardCast", "reanimation", "fromHand"}
    assert any(e["type"] == "enables" and e["from"] == "card:me:Reanimate" for e in graph["edges"])
    assert any(n["id"] == "rule:me:landDrop" for n in graph["nodes"])
    summary = analyze_effect_graph(graph, samples=SAMPLES)["castLayer"]["decks"]
    assert summary["me"]["earliestWinTurn"] is not None
    assert summary["me"]["earliestWinTurn"] < (summary["opponent"]["earliestWinTurn"] or 21)
    assert summary["opponent"]["freeSpells"] > 0
