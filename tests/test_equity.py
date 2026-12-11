"""The equity model values cards by zone according to the deck's plan."""

from __future__ import annotations

import pytest
from deepdeck_agent import Card, Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.equity import DeckPlan, ZoneValuer, race_equity


def card(instance_id: str, name: str, type_line: str, **definition: object) -> dict:
    return {
        "instanceId": instance_id,
        "owner": "p1",
        "controller": "p1",
        "definition": {"id": name, "name": name, "typeLine": type_line, "rules": [], **definition},
        "tapped": False,
        "counters": {},
    }


def game(*, hand=(), battlefield=(), library=(), graveyard=(), opponent_battlefield=()) -> Game:
    def player(pid: str, **zones: object) -> dict:
        base = {
            "id": pid,
            "life": 20,
            "hand": [],
            "battlefield": [],
            "library": [],
            "graveyard": [],
            "exile": [],
            "sideboard": [],
            "commandZone": [],
            "manaPool": [],
        }
        return {**base, **zones}

    return Game(
        {
            "turnNumber": 2,
            "activePlayer": 0,
            "step": "precombatMain",
            "players": [
                player(
                    "p1",
                    hand=list(hand),
                    battlefield=list(battlefield),
                    library=list(library),
                    graveyard=list(graveyard),
                ),
                player("p2", battlefield=list(opponent_battlefield)),
            ],
            "stack": [],
        },
        "p1",
    )


def island(index: int) -> dict:
    return card(f"island-{index}", "Island", "Basic Land — Island")


GRISELBRAND = dict(
    manaCost="{4}{B}{B}{B}{B}",
    power="7",
    toughness="7",
    oracleText="Flying, lifelink. Pay 7 life: Draw seven cards.",
)
REANIMATE = dict(
    manaCost="{B}",
    oracleText="Put target creature card from a graveyard onto the battlefield under your control.",
)
DELVER = dict(
    manaCost="{U}",
    power="1",
    toughness="1",
    oracleText=(
        "At the beginning of your upkeep, look at the top card of your library. You may reveal"
        " that card. If an instant or sorcery card is revealed this way, transform Delver."
    ),
)
BOLT = dict(manaCost="{R}", rules=[{"kind": "dealDamage", "amount": 3}])


def surveil(candidate: dict, current: Game) -> Decision:
    return Decision(
        "resolution:stack:5:effect0:surveilGraveyardCards",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "surveilGraveyardCards",
                "candidateCardInstanceIds": [candidate["instanceId"]],
                "minimum": 0,
                "maximum": 1,
            },
            "options": [],
        },
        current,
    )


def test_race_equity_favours_the_faster_clock() -> None:
    assert race_equity(3, 8, our_turn=True) > 0.7
    assert race_equity(8, 3, our_turn=True) < -0.7
    assert race_equity(12, 12, our_turn=True) > race_equity(12, 12, our_turn=False)


@pytest.mark.asyncio
async def test_reanimator_surveils_its_target_into_the_graveyard() -> None:
    griselbrand = card("gris", "Griselbrand", "Legendary Creature — Demon", **GRISELBRAND)
    reanimate = card("reanimate", "Reanimate", "Sorcery", **REANIMATE)
    current = game(hand=[reanimate], battlefield=[island(0)], library=[griselbrand])
    agent = ForgeReferenceAgent()
    await agent.on_game_start(current, [griselbrand["definition"], reanimate["definition"]])

    result = await agent.make_decision(surveil(griselbrand, current))

    assert result.card_instance_ids == ["gris"]
    explanation = agent.last_decision_explanation or {}
    [recorded] = explanation["candidates"]
    assert recorded["name"] == "Griselbrand" and recorded["selected"]
    assert recorded["graveyard"] > recorded["top"]


@pytest.mark.asyncio
async def test_a_fair_deck_keeps_its_threat_on_top() -> None:
    bear = card("bear", "Grizzly Bears", "Creature — Bear", manaCost="{1}{G}", power="2")
    current = game(battlefield=[island(0), island(1)], library=[bear])
    agent = ForgeReferenceAgent()
    await agent.on_game_start(current, [bear["definition"], island(9)["definition"]])

    result = await agent.make_decision(surveil(bear, current))

    assert result.card_instance_ids == []


@pytest.mark.asyncio
async def test_delver_keeps_an_instant_on_top_to_transform() -> None:
    delver = card("delver", "Delver of Secrets", "Creature — Human Wizard", **DELVER)
    bolt = card("bolt", "Lightning Bolt", "Instant", **BOLT)
    plan = DeckPlan.from_known_deck([delver["definition"], bolt["definition"]])
    with_delver = ZoneValuer(game(battlefield=[delver, island(0)], library=[bolt]), plan)
    without = ZoneValuer(game(battlefield=[island(0)], library=[bolt]), plan)
    top_bolt = Card(bolt)

    assert plan.top_reveal
    assert with_delver.on_top(top_bolt) > without.on_top(top_bolt)
    assert with_delver.keep_on_top(top_bolt)


def test_reanimator_discards_its_target_first() -> None:
    griselbrand = card("gris", "Griselbrand", "Legendary Creature — Demon", **GRISELBRAND)
    reanimate = card("reanimate", "Reanimate", "Sorcery", **REANIMATE)
    land = island(1)
    current = game(hand=[reanimate, griselbrand, land], battlefield=[island(0)])
    plan = DeckPlan.from_known_deck([griselbrand["definition"], reanimate["definition"]])
    valuer = ZoneValuer(current, plan)

    costs = {c.name: valuer.discard_cost(c) for c in current.me.hand}

    assert costs["Griselbrand"] < costs["Island"] < costs["Reanimate"]


def test_flooded_deck_bins_an_extra_land_and_short_deck_keeps_it() -> None:
    extra = Card(island(9))
    flooded = ZoneValuer(game(battlefield=[island(i) for i in range(6)], library=[island(9)]))
    short = ZoneValuer(
        game(
            hand=[card("bear", "Grizzly Bears", "Creature", manaCost="{2}{G}{G}", power="4")],
            battlefield=[island(0)],
            library=[island(9)],
        )
    )

    assert flooded.bin_with_surveil(extra)
    assert not short.bin_with_surveil(extra)


def test_a_second_reanimation_spell_is_worth_less() -> None:
    griselbrand = card("gris", "Griselbrand", "Legendary Creature — Demon", **GRISELBRAND)
    first = card("r1", "Reanimate", "Sorcery", **REANIMATE)
    second = card("r2", "Reanimate", "Sorcery", **REANIMATE)
    alone = ZoneValuer(game(hand=[first], graveyard=[griselbrand], battlefield=[island(0)]))
    doubled = ZoneValuer(
        game(hand=[first, second], graveyard=[griselbrand], battlefield=[island(0)])
    )

    assert doubled.in_hand(Card(first)) < alone.in_hand(Card(first))


DELVER_ROLE = {
    "id": "delver-flip",
    "name": "Keep instants and sorceries on top for Delver",
    "card": {
        "kind": "or",
        "operands": [
            {"kind": "cardTypeContains", "value": "Instant"},
            {"kind": "cardTypeContains", "value": "Sorcery"},
        ],
    },
    "when": {
        "kind": "compare",
        "left": {
            "kind": "countPermanents",
            "where": {"kind": "nameEquals", "value": "Delver of Secrets"},
        },
        "operator": ">=",
        "right": {"kind": "integer", "value": 1},
    },
    "zoneValue": {"top": 0.4, "graveyard": -0.2},
}


@pytest.mark.asyncio
async def test_a_user_role_written_in_engine_language_changes_surveil() -> None:
    delver = card("delver", "Delver of Secrets", "Creature — Human Wizard", manaCost="{U}")
    opt = card("opt", "Opt", "Instant", manaCost="{U}")
    with_delver = game(battlefield=[delver, *(island(i) for i in range(6))], library=[opt])
    without = game(battlefield=[island(i) for i in range(6)], library=[opt])
    plan = DeckPlan()
    roles = [DELVER_ROLE]

    def top_value(current: Game, with_roles: bool) -> float:
        return ZoneValuer(current, plan, roles=roles if with_roles else ()).on_top(Card(opt))

    # The role adds its bonus only while the condition holds.
    assert top_value(with_delver, True) == pytest.approx(top_value(with_delver, False) + 0.4)
    assert top_value(without, True) == pytest.approx(top_value(without, False))
    tuned = ForgeReferenceAgent(strategy_graph={"cardRoles": roles})
    assert (await tuned.make_decision(surveil(opt, with_delver))).card_instance_ids == []
    assert tuned.last_decision_explanation is not None


def test_card_roles_reject_forms_outside_the_language() -> None:
    from deepdeck_examples.rule_language import normalize_card_roles

    bad_filter = {**DELVER_ROLE, "card": {"kind": "evalPython", "value": "1"}}
    bad_zone = {**DELVER_ROLE, "zoneValue": {"sideboard": 0.2}}
    with pytest.raises(ValueError, match="unsupported card filter"):
        normalize_card_roles([bad_filter])
    with pytest.raises(ValueError, match="zoneValue"):
        normalize_card_roles([bad_zone])
    assert normalize_card_roles([DELVER_ROLE])[0]["zoneValue"] == {"top": 0.4, "graveyard": -0.2}


def test_conditions_count_graveyard_card_types_like_the_engine_parser() -> None:
    from deepdeck_examples.rule_language import holds

    delirium = {
        "kind": "compare",
        "left": {"kind": "countDistinctCardTypes", "zone": {"kind": "graveyard"}},
        "operator": ">=",
        "right": {"kind": "integer", "value": 2},
    }
    one_type = game(graveyard=[island(1), island(2)])
    two_types = game(graveyard=[island(1), card("opt", "Opt", "Instant")])

    assert not holds(one_type, delirium)
    assert holds(two_types, delirium)


def test_agent_studio_keeps_valid_card_roles_and_rejects_bad_ones() -> None:
    from deepdeck_learner.agent_studio import _strategy_graph, heuristic_catalog

    weights = {}
    graph = _strategy_graph({"cardRoles": [DELVER_ROLE]}, profile="balanced", weights=weights)
    kept = _strategy_graph({}, profile="balanced", weights=weights, current=graph)

    assert graph["cardRoles"][0]["id"] == "delver-flip"
    assert kept["cardRoles"] == graph["cardRoles"]
    assert heuristic_catalog()["cardRoleLanguage"]["zones"] == [
        "hand",
        "top",
        "graveyard",
        "battlefield",
        "cast",
    ]
    with pytest.raises(ValueError):
        _strategy_graph(
            {"cardRoles": [{**DELVER_ROLE, "when": {"kind": "opponentHand"}}]},
            profile="balanced",
            weights=weights,
        )
