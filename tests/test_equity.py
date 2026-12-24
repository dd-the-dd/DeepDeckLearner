"""The equity model values cards by zone according to the deck's plan."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from deepdeck_agent import Card, Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.equity import DeckPlan, ZoneValuer, race_equity
from deepdeck_examples.forge_reference import sacrificed_as_cost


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


IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))[
    "cards"
]


def ir_card(instance_id: str, name: str, *, owner: str = "p1", **extra: object) -> dict:
    """A card built from its Engine IR (tests/fixtures/card_ir.json)."""
    definition = {
        key: value for key, value in IR[name].items() if value is not None and key != "name"
    }
    built = card(instance_id, name, definition.pop("typeLine"), **{**definition, **extra})
    built["owner"] = built["controller"] = owner
    return built


def imp_activations(current: Game, payments: list[str]) -> Decision:
    options = [
        {
            "id": f"imp-{paid}",
            "kind": "activateAbility",
            "cardInstanceId": "imp",
            "decisions": {
                "abilityRuleIndex": 0,
                "activationCostCard0": [{"card": {"instanceId": paid}}],
                "manaPayment": [],
            },
        }
        for paid in payments
    ]
    options.append({"id": "pass", "kind": "passPriority"})
    return Decision("priority:4:0:0", "p1", {"kind": "priority", "options": options}, current)


@pytest.mark.asyncio
async def test_a_discard_outlet_bins_the_target_once_and_keeps_the_rest_of_the_hand() -> None:
    # Bug: Putrid Imp was activated again and again until the hand was empty
    # (Reanimate included): the activation was scored without its cost card.
    imp = ir_card("imp", "Putrid Imp")
    gris = ir_card("gris", "Griselbrand", **GRISELBRAND)
    reanimate = card("reanimate", "Reanimate", "Sorcery", **REANIMATE)
    lands = [island(0), island(1)]
    deck = [imp["definition"], gris["definition"], reanimate["definition"]]
    # The user's starter prefers Putrid Imp: the preference must not pay for a card.
    agent = ForgeReferenceAgent(prefer_cards=["Putrid Imp", "Reanimate"])
    before = game(hand=[gris, reanimate, island(2)], battlefield=[imp, *lands])
    await agent.on_game_start(before, deck)

    first = await agent.make_decision(imp_activations(before, ["reanimate", "gris", "island-2"]))
    after = game(hand=[reanimate, island(2)], battlefield=[imp, *lands], graveyard=[gris])
    second = await agent.make_decision(imp_activations(after, ["reanimate", "island-2"]))

    assert first.action_id == "imp-gris"
    assert second.action_id == "pass"


@pytest.mark.asyncio
async def test_atraxa_takes_the_fatty_sneak_attack_can_put_in_play() -> None:
    # Bug: with Sneak Attack and red mana ready, the big creatures were left
    # behind (and binned ones feed an opponent's Reanimate from any graveyard).
    sneak = ir_card("sneak", "Sneak Attack")
    atraxa = ir_card("atraxa", "Atraxa, Grand Unifier")
    gris = ir_card("gris", "Griselbrand")
    supplier = ir_card("supplier", "Stitcher's Supplier")
    their_reanimate = ir_card("their-reanimate", "Reanimate", owner="p2")
    lands = [card(f"mountain-{i}", "Mountain", "Basic Land — Mountain") for i in range(3)]
    current = game(battlefield=[sneak, atraxa, *lands[:2]], library=[gris, supplier])
    current.raw["players"][1]["graveyard"] = [their_reanimate]
    agent = ForgeReferenceAgent()
    await agent.on_game_start(current, [sneak["definition"], gris["definition"]])
    choice = Decision(
        "resolution:stack:6:cardTypeCreature",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "cardTypeCreature",
                "candidateCardInstanceIds": ["supplier", "gris"],
                "minimum": 0,
                "maximum": 1,
                "prompt": "Choose cards to put into hand.",
            },
            "options": [],
        },
        current,
    )

    result = await agent.make_decision(choice)
    # Then the hand is too big: the land goes, not the creature Sneak Attack
    # puts in play (it was binned as an uncastable 7-drop).
    second = ir_card("atraxa-2", "Atraxa, Grand Unifier")
    later = game(hand=[second, lands[2]], battlefield=[sneak, atraxa, *lands[:2]])
    later.raw["players"][1]["graveyard"] = [their_reanimate]
    discard = Decision(
        "discard:p1",
        "p1",
        {
            "kind": "discard",
            "options": [
                {"id": "discard-atraxa", "kind": "discard", "cardInstanceId": "atraxa-2"},
                {"id": "discard-land", "kind": "discard", "cardInstanceId": "mountain-2"},
            ],
        },
        later,
    )
    discarded = await agent.make_decision(discard)

    assert result.card_instance_ids == ["gris"]
    assert discarded.action_id == "discard-land"
    valuer = ZoneValuer(later, agent._plans_by_player_id["p1"])
    assert valuer.outlet_delay == 0
    assert valuer.opponent_reanimates and valuer.in_graveyard(Card(second)) < 0


def altar_offers(current: Game, payments: list[str], *, may_pass: bool = True) -> Decision:
    options = [
        {
            "id": f"altar-{paid}",
            "kind": "activateAbility",
            "cardInstanceId": "altar",
            "decisions": {
                "abilityRuleIndex": 0,
                "activationCostPermanent0": [{"permanent": {"instanceId": paid}}],
            },
        }
        for paid in payments
    ]
    if may_pass:
        options.append({"id": "pass", "kind": "passPriority"})
    return Decision("priority:4:0:0", "p1", {"kind": "priority", "options": options}, current)


ALTAR = {
    "kind": "activatedAbility",
    "costs": [
        {
            "kind": "sacrificePermanent",
            "permanent": {"kind": "chosenObject", "id": "activationCostPermanent0"},
        }
    ],
    "effects": [],
}
ADD_BLUE = {"kind": "manaAbility", "effects": [{"kind": "addMana", "mana": "{U}"}]}


def test_a_sacrifice_costs_what_the_plan_loses_without_the_permanent() -> None:
    altar = card("altar", "Altar", "Artifact", rules=[ALTAR])
    gem = card("gem", "Gem", "Artifact", manaCost="{0}", rules=[ADD_BLUE])
    trinket = card("trinket", "Trinket", "Artifact", manaCost="{0}")
    ogre = card("ogre", "Ogre", "Creature", manaCost="{3}", power="4", toughness="4")
    spell = card("spell", "Big Spell", "Sorcery", manaCost="{4}{U}")
    mountain = card("mountain", "Mountain", "Basic Land — Mountain")
    paid = ["mountain", "gem", "ogre", "trinket"]
    current = game(hand=[spell], battlefield=[altar, gem, trinket, ogre, mountain])
    valuer = ZoneValuer(current)
    cost = {c.id: valuer.sacrifice_cost(c) for c in current.me.battlefield}
    # a mana source is worth its mana, whatever its type; a card that does nothing here, the least
    assert cost["trinket"] < min(cost["mountain"], cost["gem"], cost["ogre"])

    # of two sources, the one whose color a card in hand needs
    assert cost["gem"] > cost["mountain"]

    decision = altar_offers(current, paid)
    offers = {a.id: [c.id for c in sacrificed_as_cost(decision, a)] for a in decision.actions}
    assert offers == {**{f"altar-{i}": [i] for i in paid}, "pass": []}
    for order in (paid, paid[::-1]):  # no tie left to the order of the offers
        only = altar_offers(current, order, may_pass=False)
        # (a new agent each time: one does not repeat an activation that changed nothing)
        assert asyncio.run(ForgeReferenceAgent().make_decision(only)).action_id == "altar-trinket"
