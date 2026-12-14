"""Value factors: what a card's value moves with, read from the Rule IR (`effect_graph.factors`).

Reference cards (real Engine IR in `tests/fixtures/card_ir.json`) are test cases only: the module reads IR
shapes and never knows a card name.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph, factors
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.factors import (
    Deck,
    card_factors,
    deck_factors,
    measure_growth,
    spell_components,
    stat_feeders,
)
from deepdeck_examples.effect_graph.lethal import mean_turn
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.effect_graph.matchup_report import UnionOdds

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
CARDS: dict[str, dict[str, Any]] = FIXTURE["cards"]
MOVE_PERMANENT = {"stat": "event", "event": "move", "subject": "cards", "owner": "me",
                  "where": {"kind": "isPermanentCard"}, "from": None, "to": "graveyard"}
FED = {"Moonshadow": 4, "Polluted Delta": 4, "Marsh Flats": 4, "Wasteland": 4, "Undercity Sewers": 4}


def counted(counts: dict[str, int], filler: str = "Swamp", size: int = 60) -> list[dict[str, Any]]:
    cards = [CARDS[name] for name, n in counts.items() for _ in range(n)]
    return cards + [CARDS[filler]] * (size - len(cards))


def family(name: str, kind: str) -> list[factors.Factor]:
    return [f for f in card_factors(CARDS[name]) if f.family == kind]


def test_the_module_reads_ir_shapes_and_knows_no_card_name() -> None:
    source = Path(factors.__file__).read_text(encoding="utf-8")
    for name in ("Moonshadow", "Bowmasters", "Murktide", "Emry", "Force of Will", "Wasteland", "Delta", "Flats",
                 "Grapeshot", "Tendrils", "Leyline", "Rest in Peace", "fetch"):
        assert name not in source


def test_moonshadow_listens_to_permanent_cards_of_mine_reaching_my_graveyard() -> None:
    (rate,) = family("Moonshadow", "eventRate")
    assert rate.stat == MOVE_PERMANENT and rate.side == "me" and rate.aggregation == "oneOrMore"
    assert rate.unit == {"power": 1.0, "toughness": 1.0} and rate.cap == 6.0
    assert "while it has a -1/-1 counter" in rate.window and "battlefield" in rate.window


def test_bowmasters_listens_to_the_opponent_s_extra_draws_and_pings_x_1_creatures() -> None:
    (rate,) = family("Orcish Bowmasters", "eventRate")  # its own ETB is a one-shot, not a rate
    assert rate.stat == {"stat": "event", "event": "draw", "player": "opponent", "except": "firstInDrawStep"}
    assert rate.unit == {"damage": 1.0, "power": 1.0, "toughness": 1.0}  # 1 damage, +1/+1 on the army
    (targets,) = family("Orcish Bowmasters", "targets")
    assert targets.side == "opponent" and targets.stat["where"]["operands"][1] == {"kind": "toughnessAtMost", "value": 1}
    assert not family("Orcish Bowmasters", "condition")  # amass's two branches are a sequence, not a factor
    # Generic: the opponent's draw rate is unknown; with an opponent deck it is read from their draw spells.
    deck = Deck.of(counted({"Orcish Bowmasters": 4}))
    assert stat_feeders(rate.stat, deck)[0] == []
    them = Deck.of(counted({"Brainstorm": 4, "Ponder": 4}, "Island"))
    rows = deck_factors(counted({"Orcish Bowmasters": 4}), opponent=counted({"Brainstorm": 4, "Ponder": 4}, "Island"))
    draw = next(s for s in rows["stats"] if s["stat"].get("event") == "draw")
    assert {f["card"]: f["draws"] for f in draw["feeders"]} == {"Brainstorm": 3, "Ponder": 1}
    assert draw["measured"]["eventsPerTurn"] == round((4 * 3 + 4 * 1) / them.size, 3)


def test_murktide_counts_instants_and_sorceries_delved_and_emry_counts_artifacts() -> None:
    (count,) = family("Murktide Regent", "count")
    assert count.stat == {"stat": "count", "of": "cards", "zone": "graveyard", "owner": "me",
                          "where": {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                                               {"kind": "cardTypeContains", "value": "Sorcery"}]}}
    assert count.unit == {"power": 1.0, "toughness": 1.0}
    (delve,) = family("Murktide Regent", "costReduction")
    assert delve.unit == {"mana": 1.0} and delve.cap == 5.0 and delve.stat["zone"] == "graveyard"
    (leaves,) = family("Murktide Regent", "eventRate")
    assert leaves.stat["from"] == "graveyard" and leaves.aggregation == "perCard"
    (emry,) = family("Emry, Lurker of the Loch", "costReduction")
    assert emry.stat == {"stat": "count", "of": "permanents", "controller": "me",
                         "where": {"kind": "cardTypeContains", "value": "Artifact"}}
    feeders, _ = stat_feeders(emry.stat, Deck.of(counted({"Emry, Lurker of the Loch": 4, "Lotus Petal": 4,
                                                          "Brainstorm": 4})))
    assert {f["card"] for f in feeders} == {"Lotus Petal"}


def test_force_of_will_pitches_another_blue_card_and_wasteland_needs_a_nonbasic_land() -> None:
    (pitch,) = family("Force of Will", "alternativeCost")
    assert pitch.stat["zone"] == "hand" and pitch.stat["where"] == {"kind": "colorContains", "value": "Blue"}
    assert pitch.unit == {"mana": 5.0}
    rows = deck_factors(counted({"Force of Will": 4, "Brainstorm": 12}, "Island"))
    hand = next(s for s in rows["stats"] if s["stat"].get("zone") == "hand")
    assert {f["card"] for f in hand["feeders"]} == {"Force of Will", "Brainstorm"}
    assert 0.7 < hand["measured"]["pOpeningHand"] < 0.95  # 15 other blue cards among the other 6
    (targets,) = family("Wasteland", "targets")
    assert targets.side == "opponent" and targets.stat["of"] == "permanents"
    against = deck_factors(counted({"Wasteland": 4}), opponent=counted({"Underground Sea": 8}, "Swamp"))
    land = next(s for s in against["stats"] if s["stat"].get("controller") == "opponent")
    assert [f["card"] for f in land["feeders"]] == ["Underground Sea"] and land["measured"]["opponentShare"] == 0.133


def test_delver_reads_the_top_card_and_an_uncompiled_card_says_so() -> None:
    (condition,) = family("Delver of Secrets", "condition")
    assert condition.stat["zone"] == "library" and condition.stat["top"] == 1
    assert condition.threshold == {"operator": ">=", "value": 1} and condition.unit == {"transform": 1.0}
    rows = deck_factors(counted({"Delver of Secrets": 4, "Brainstorm": 15}, "Island"))
    top = next(s for s in rows["stats"] if s["stat"].get("top"))
    assert top["measured"]["pTrue"] == 0.25
    assert [f.family for f in card_factors({"name": "Not compiled", "typeLine": "Creature", "rules": []})] == ["uncompiled"]


def test_moonshadow_feeders_are_lands_that_bin_themselves_and_surveil_not_sorceries_or_token_makers() -> None:
    deck = Deck.of(counted({**FED, "Ponder": 4, "Orcish Bowmasters": 4, "Lotus Petal": 2}))
    feeders, _ = stat_feeders(MOVE_PERMANENT, deck)
    by = {f["card"]: f for f in feeders}
    assert {"Polluted Delta", "Marsh Flats", "Wasteland", "Undercity Sewers", "Lotus Petal"} <= set(by)
    assert "Ponder" not in by and "Orcish Bowmasters" not in by and "Swamp" not in by
    assert by["Polluted Delta"]["how"] == "sacrificeSelf" and by["Polluted Delta"]["timing"] == "landDrop"
    assert by["Wasteland"].get("needsTarget") and by["Undercity Sewers"]["how"] == "surveil"


def test_fed_moonshadow_kills_much_sooner_and_its_feeders_carry_value() -> None:
    fed, starved = counted(FED), counted({"Moonshadow": 4})
    (growth,) = measure_growth(fed, samples=300)
    assert growth["fed"]["pDeadT10"] >= growth["starved"]["pDeadT10"] + 0.15
    assert growth["fed"]["meanTurn"] < growth["starved"]["meanTurn"]
    (basic,) = measure_growth(starved, samples=300)
    assert basic["fed"] == basic["starved"]  # nothing feeds it: the 1/1 it is
    # Card values (blanking copies on the shared shuffles) credit the feeders.
    graph = build_effect_graph(fed)
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), samples=300, definitions=fed)
    odds = UnionOdds(search, lines, samples=300)
    without = odds.turns_without_cards({"Polluted Delta", "Marsh Flats"})
    assert odds.curve(without)[-1] <= odds.base[-1] - 0.08
    assert mean_turn(without) > mean_turn(odds.lethal_turns)


def test_storm_goals_merge_into_one_stat_and_feeders_carry_their_mana() -> None:
    deck = counted({"Grapeshot": 2, "Tendrils of Agony": 2, "Dark Ritual": 4, "Lotus Petal": 4,
                    "Simian Spirit Guide": 4, "Brainstorm": 4, "Ponder": 4}, "Swamp")
    rows = deck_factors(deck, measure=True, samples=200)
    storm = [s for s in rows["stats"] if s["stat"].get("of") == "spellsCast"]
    assert len(storm) == 1 and {p["card"] for p in storm[0]["payoffs"]} == {"Grapeshot", "Tendrils of Agony"}
    goals = {g["card"]: (g["value"], g["axis"]) for g in rows["goals"]}
    assert goals == {"Grapeshot": (19, "life"), "Tendrils of Agony": (9, "life")}
    assert spell_components(CARDS["Dark Ritual"])["netMana"] == 2
    assert spell_components(CARDS["Lotus Petal"])["netMana"] == 1
    assert spell_components(CARDS["Simian Spirit Guide"])["handMana"] == 1
    assert spell_components(CARDS["Brainstorm"])["draws"] == 3
    measured = storm[0]["measured"]
    assert measured["stormWith"] > measured["stormWithoutHelpers"]
    assert {"Dark Ritual", "Lotus Petal", "Brainstorm"} <= set(measured["helpers"])


def test_graveyard_hate_negates_the_graveyard_stats_and_null_rod_stops_artifact_feeders() -> None:
    mine = counted({**FED, "Murktide Regent": 4, "Lotus Petal": 4})
    theirs = counted({"Leyline of the Void": 4, "Null Rod": 2}, "Island") \
        + [{**CARDS["Rest in Peace"], "isSideboard": True}]
    rows = deck_factors(mine, opponent=theirs)
    negators = {n["card"]: n for n in rows["negators"]}
    move = factors.stat_key(MOVE_PERMANENT)
    murktide = next(s["key"] for s in rows["stats"] if s["stat"].get("zone") == "graveyard"
                    and s["stat"].get("where") and s["stat"].get("of") == "cards")
    for name in ("Leyline of the Void", "Rest in Peace"):
        assert move in negators[name]["negates"] and murktide in negators[name]["negates"]
    assert negators["Rest in Peace"].get("sideboard")
    assert {"stat": move, "card": "Lotus Petal"} in negators["Null Rod"]["stopsFeeders"]
    assert not negators["Null Rod"]["negates"]


def test_zone_affinity_names_the_zone_and_the_cards_that_put_it_there() -> None:
    from deepdeck_examples.effect_graph.factors import zone_affinity

    (madness,) = zone_affinity(CARDS["Fiery Temper"])
    assert madness["zone"] == "hand" and madness["operations"] == ["discard"] and madness["via"] == "madness"
    (flashback,) = zone_affinity(CARDS["Faithless Looting"])
    assert flashback["zone"] == "graveyard" and "resolves" in flashback["operations"]
    assert zone_affinity(CARDS["Stitcher's Supplier"])[0]["operations"] == ["dies"]
    assert zone_affinity(CARDS["Simian Spirit Guide"])[0]["zone"] == "hand"
    rows = deck_factors(counted({"Fiery Temper": 4, "Faithless Looting": 4, "Putrid Imp": 4, "Polluted Delta": 4},
                                "Mountain"))
    feeders = {f["card"] for f in rows["zones"]["Fiery Temper"][0]["feeders"]}
    assert feeders == {"Faithless Looting", "Putrid Imp"}  # discard outlets; a land binning itself is not one


def test_state_conditions_read_counters_tapped_and_attacking_with_their_producers() -> None:
    from deepdeck_examples.effect_graph.factors import state_conditions

    (counter,) = state_conditions(CARDS["Ainok Bond-Kin"])
    assert counter["stat"] == {"stat": "state", "state": "hasCounter", "counter": "+1/+1"}
    assert state_conditions(CARDS["Maze of Ith"])[0]["stat"]["state"] == "isAttacking"
    assert state_conditions(CARDS["Trinisphere"])[0]["stat"]["state"] == "isTapped"
    rows = deck_factors(counted({"Ainok Bond-Kin": 4, "Murktide Regent": 4}, "Island"))
    feeders = {f["card"] for f in rows["states"]["Ainok Bond-Kin"][0]["feeders"]}
    assert feeders == {"Ainok Bond-Kin", "Murktide Regent"}  # outlast and Murktide's own +1/+1 counters
