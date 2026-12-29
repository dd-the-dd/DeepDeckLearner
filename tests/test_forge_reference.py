from __future__ import annotations

import itertools
import time

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples import ForgeReferenceAgent, ForgeReferenceProfile
from deepdeck_examples.engine_targets import compatible_decision
from deepdeck_examples.strategic_graph import (
    ActionScore,
    StrategyPolicy,
    WeightedDecisionGraph,
    analyze_deck,
    assess_board,
    opening_hand_score,
)


def card(
    instance_id: str,
    name: str,
    type_line: str,
    *,
    controller: str = "p1",
    mana_cost: str = "",
    power: int = 0,
    toughness: int = 0,
    rules: list | None = None,
    tapped: bool = False,
) -> dict:
    return {
        "instanceId": instance_id,
        "owner": controller,
        "controller": controller,
        "definition": {
            "id": name.casefold().replace(" ", "-"),
            "name": name,
            "typeLine": type_line,
            "manaCost": mana_cost,
            "power": str(power),
            "toughness": str(toughness),
            "rules": rules or [],
        },
        "tapped": tapped,
        "counters": {},
    }


def game(
    *,
    hand: list[dict] | None = None,
    battlefield: list[dict] | None = None,
    opponent_battlefield: list[dict] | None = None,
    life: int = 20,
    opponent_life: int = 20,
    active_player: int = 0,
    step: str = "precombatMain",
    stack: list[dict] | None = None,
    perspective: str = "p1",
) -> Game:
    return Game(
        {
            "turnNumber": 4,
            "activePlayer": active_player,
            "step": step,
            "players": [
                {
                    "id": "p1",
                    "life": life,
                    "hand": hand or [],
                    "battlefield": battlefield or [],
                    "library": [],
                    "graveyard": [],
                    "exile": [],
                    "sideboard": [],
                    "commandZone": [],
                    "manaPool": [],
                },
                {
                    "id": "p2",
                    "life": opponent_life,
                    "hand": [],
                    "battlefield": opponent_battlefield or [],
                    "library": [],
                    "graveyard": [],
                    "exile": [],
                    "sideboard": [],
                    "commandZone": [],
                    "manaPool": [],
                },
            ],
            "stack": stack or [],
        },
        perspective,
    )


def decision(kind: str, options: list[dict], current_game: Game) -> Decision:
    return Decision("request", "p1", {"kind": kind, "options": options}, current_game)


@pytest.mark.asyncio
async def test_keeps_a_functional_opening_hand_and_mulligans_one_land() -> None:
    keep_hand = [card(f"land-{index}", "Forest", "Basic Land") for index in range(3)]
    keep_hand.append(card("spell", "Bear", "Creature", mana_cost="{1}{G}", power=2, toughness=2))
    options = [{"id": "keep", "kind": "keepHand"}, {"id": "mull", "kind": "takeMulligan"}]
    agent = ForgeReferenceAgent()

    kept = await agent.make_decision(decision("mulligan", options, game(hand=keep_hand)))
    mulliganed = await agent.make_decision(decision("mulligan", options, game(hand=keep_hand[2:])))

    assert kept.action_id == "keep"
    assert mulliganed.action_id == "mull"


@pytest.mark.asyncio
async def test_never_mulligans_below_four_cards() -> None:
    bad_hand = [
        card(f"spell-{index}", f"Expensive {index}", "Creature", mana_cost="{6}{G}")
        for index in range(7)
    ]
    options = [{"id": "keep:p1:3", "kind": "keepHand"}, {"id": "mull:p1:3", "kind": "takeMulligan"}]
    choice = Decision(
        "mulligan:p1:3",
        "p1",
        {"kind": "mulligan", "options": options},
        game(hand=bad_hand),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "keep:p1:3"


@pytest.mark.asyncio
async def test_plays_a_land_before_casting_a_spell() -> None:
    land = card("land", "Forest", "Basic Land")
    bear = card("bear", "Bear", "Creature", mana_cost="{1}{G}", power=2, toughness=2)
    choice = decision(
        "priority",
        [
            {"id": "cast", "kind": "castSpell", "cardInstanceId": "bear"},
            {"id": "land", "kind": "playLand", "cardInstanceId": "land"},
            {"id": "pass", "kind": "passPriority"},
        ],
        game(hand=[land, bear]),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "land"


@pytest.mark.asyncio
async def test_land_drop_supplies_the_color_needed_by_the_hand() -> None:
    island = card("island", "Island", "Basic Land — Island")
    wasteland = card(
        "wasteland",
        "Wasteland",
        "Land",
        rules=[{"text": "Sacrifice Wasteland: Destroy target nonbasic land."}],
    )
    blue_spell = card("blue", "Blue Spell", "Sorcery", mana_cost="{U}")
    choice = decision(
        "priority",
        [
            {"id": "play-island", "kind": "playLand", "cardInstanceId": "island"},
            {"id": "play-wasteland", "kind": "playLand", "cardInstanceId": "wasteland"},
        ],
        game(hand=[island, wasteland, blue_spell]),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "play-island"


@pytest.mark.asyncio
async def test_removal_prefers_the_most_valuable_opposing_target() -> None:
    removal = card(
        "removal",
        "Clean Removal",
        "Instant",
        rules=[{"effects": [{"kind": "destroyPermanent"}]}],
    )
    small = card("small", "Small", "Creature", controller="p2", power=1, toughness=1)
    large = card("large", "Large", "Creature", controller="p2", power=6, toughness=6)
    choice = decision(
        "priority",
        [
            {
                "id": "small-target",
                "kind": "castSpell",
                "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": "small"}},
            },
            {
                "id": "large-target",
                "kind": "castSpell",
                "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": "large"}},
            },
            {"id": "pass", "kind": "passPriority"},
        ],
        game(hand=[removal], opponent_battlefield=[small, large]),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "large-target"


@pytest.mark.asyncio
async def test_aggressive_profile_attacks_where_cautious_profile_stops() -> None:
    attacker = card("attacker", "Attacker", "Creature", power=3, toughness=2)
    blocker = card("blocker", "Blocker", "Creature", controller="p2", power=2, toughness=3)
    options = [
        {
            "id": "attack",
            "kind": "declareAttacker",
            "attackerId": "attacker",
            "targets": {"defender": {"kind": "player", "playerId": "p2"}},
        },
        {"id": "finish", "kind": "finishAttackers"},
    ]
    choice = decision(
        "attackers",
        options,
        game(battlefield=[attacker], opponent_battlefield=[blocker]),
    )

    cautious = ForgeReferenceAgent(ForgeReferenceProfile.CAUTIOUS)
    aggressive = ForgeReferenceAgent(ForgeReferenceProfile.AGGRESSIVE)

    assert (await cautious.make_decision(choice)).action_id == "finish"
    assert (await aggressive.make_decision(choice)).action_id == "attack"


@pytest.mark.asyncio
async def test_blocks_lethal_damage_even_with_an_unfavorable_trade() -> None:
    blocker = card("blocker", "Blocker", "Creature", power=1, toughness=1)
    attacker = card("attacker", "Attacker", "Creature", controller="p2", power=5, toughness=5)
    choice = decision(
        "blockers",
        [
            {
                "id": "block",
                "kind": "declareBlocker",
                "attackerId": "attacker",
                "blockerId": "blocker",
            },
            {"id": "finish", "kind": "finishBlockers"},
        ],
        game(battlefield=[blocker], opponent_battlefield=[attacker], life=5),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "block"


def _block_choice(blocker, attacker, life: int):
    return decision(
        "blockers",
        [
            {
                "id": "block",
                "kind": "declareBlocker",
                "attackerId": "attacker",
                "blockerId": "blocker",
            },
            {"id": "finish", "kind": "finishBlockers"},
        ],
        game(battlefield=[blocker], opponent_battlefield=[attacker], life=life),
    )


@pytest.mark.asyncio
async def test_does_not_chump_block_at_a_healthy_life_total() -> None:
    blocker = card("blocker", "Blocker", "Creature", power=1, toughness=1)
    attacker = card("attacker", "Attacker", "Creature", controller="p2", power=3, toughness=3)

    choice = _block_choice(blocker, attacker, life=20)

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "finish"


@pytest.mark.asyncio
async def test_blocks_when_the_blocker_kills_and_survives() -> None:
    blocker = card("blocker", "Blocker", "Creature", power=3, toughness=3)
    attacker = card("attacker", "Attacker", "Creature", controller="p2", power=2, toughness=2)

    choice = _block_choice(blocker, attacker, life=20)

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "block"


@pytest.mark.asyncio
async def test_discards_excess_land_before_a_spell() -> None:
    lands = [card(f"land-{index}", "Mountain", "Basic Land") for index in range(5)]
    spell = card("spell", "Dragon", "Creature", mana_cost="{4}{R}", power=5, toughness=5)
    choice = decision(
        "discard",
        [
            {"id": "discard-land", "kind": "discard", "cardInstanceId": "land-0"},
            {"id": "discard-spell", "kind": "discard", "cardInstanceId": "spell"},
        ],
        game(hand=[*lands, spell]),
    )

    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "discard-land"


@pytest.mark.asyncio
async def test_brainstorm_style_resolution_puts_low_value_cards_back() -> None:
    lands = [card(f"land-{index}", "Island", "Basic Land — Island") for index in range(5)]
    threat = card("threat", "Efficient Threat", "Creature", mana_cost="{U}", power=3, toughness=2)
    current_game = game(hand=[*lands, threat])
    choice = Decision(
        "resolution:cardsForLibrary",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "candidateCardInstanceIds": ["land-0", "land-1", "threat"],
                "minimum": 2,
                "maximum": 2,
            },
            "options": [{"id": "resolve", "kind": "resolveChoice"}],
        },
        current_game,
    )

    result = await ForgeReferenceAgent().make_decision(choice)

    assert result.card_instance_ids == ["land-0", "land-1"]


@pytest.mark.asyncio
async def test_holds_an_instant_until_the_opponents_end_step() -> None:
    instant = card("instant", "Flexible Instant", "Instant", mana_cost="{U}")
    options = [
        {"id": "cast", "kind": "castSpell", "cardInstanceId": "instant"},
        {"id": "pass", "kind": "passPriority"},
    ]
    own_main = decision(
        "priority",
        options,
        game(hand=[instant], active_player=0, step="precombatMain"),
    )
    opponent_end = decision(
        "priority",
        options,
        game(hand=[instant], active_player=1, step="endStep"),
    )
    agent = ForgeReferenceAgent(ForgeReferenceProfile.CAUTIOUS)

    assert (await agent.make_decision(own_main)).action_id == "pass"
    assert (await agent.make_decision(opponent_end)).action_id == "cast"


@pytest.mark.asyncio
async def test_card_pattern_prioritizes_a_known_combo_piece() -> None:
    removal = card(
        "removal",
        "Clean Removal",
        "Instant",
        rules=[{"effects": [{"kind": "destroyPermanent"}]}],
    )
    engine = card("engine", "Loop Engine", "Artifact", controller="p2", mana_cost="{2}")
    decoy = card("decoy", "Fair Relic", "Artifact", controller="p2", mana_cost="{2}")
    choice = decision(
        "priority",
        [
            {
                "id": "engine-target",
                "kind": "castSpell",
                "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": "engine"}},
            },
            {
                "id": "decoy-target",
                "kind": "castSpell",
                "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": "decoy"}},
            },
        ],
        game(hand=[removal], opponent_battlefield=[engine, decoy]),
    )
    agent = ForgeReferenceAgent(
        strategy_graph={
            "patterns": [
                {
                    "id": "loop-engine-is-a-combo-piece",
                    "cardNames": ["Loop Engine"],
                    "addTags": ["combo_payoff"],
                    "nodeAdjustments": {"combo_disruption": 1.0},
                }
            ]
        }
    )

    assert (await agent.make_decision(choice)).action_id == "engine-target"


def test_deck_analysis_produces_soft_archetype_blends() -> None:
    tempo_deck = [
        {
            "name": "Island",
            "typeLine": "Basic Land",
            "quantity": 20,
            "section": "main",
        },
        {
            "name": "Quick Threat",
            "typeLine": "Creature",
            "manaCost": "{U}",
            "quantity": 12,
            "section": "main",
        },
        {
            "name": "Permission",
            "typeLine": "Instant",
            "manaCost": "{U}",
            "oracleText": "Counter target spell.",
            "quantity": 12,
            "section": "main",
        },
        {
            "name": "Selection",
            "typeLine": "Instant",
            "manaCost": "{U}",
            "oracleText": "Scry 2, then draw a card.",
            "quantity": 16,
            "section": "main",
        },
    ]

    analysis = analyze_deck(tempo_deck)

    assert analysis.primary_archetype == "tempo"
    assert 0.99 <= sum(analysis.archetype_mix.values()) <= 1.01
    assert analysis.archetype_mix["tempo"] > analysis.archetype_mix["aggro"]


def test_user_weights_multiply_the_archetype_baseline() -> None:
    baseline = StrategyPolicy.from_mapping({"archetypeMix": {"aggro": 1.0}}, profile="balanced")
    tuned = StrategyPolicy.from_mapping(
        {
            "archetypeMix": {"aggro": 1.0},
            "weights": {"combat_pressure": 0.5},
        },
        profile="balanced",
    )

    assert tuned.weight("combat_pressure") == pytest.approx(
        baseline.weight("combat_pressure") * 0.5
    )


def test_role_assignment_turns_control_into_beatdown_when_it_has_the_clock() -> None:
    control = StrategyPolicy.from_mapping({"archetypeMix": {"control": 1.0}})
    empty = assess_board(game(), control)
    finisher = card("finisher", "Finisher", "Creature", power=5, toughness=5)
    ahead = assess_board(game(battlefield=[finisher]), control)

    assert empty.role == "control"
    assert ahead.role == "beatdown"


def test_board_assessment_recognizes_a_noncombat_mill_clock() -> None:
    mill_engine = card(
        "mill-engine",
        "Mill Engine",
        "Artifact",
        # Its Engine IR: "At the beginning of your upkeep, target opponent mills four cards."
        rules=[{"kind": "triggeredAbility", "source": {"kind": "self"},
                "event": {"kind": "stepBegan", "step": "upkeep"},
                "effects": [{"kind": "mill", "count": {"kind": "integer", "value": 4},
                             "player": {"kind": "chosenTarget", "id": "targetPlayer"}}]}],
    )
    assessment = assess_board(game(battlefield=[mill_engine]), StrategyPolicy.from_mapping(None))

    assert assessment.our_clock.kind == "mill"
    assert assessment.our_clock.turns < 99
    assert assessment.our_clock.sources == ("Mill Engine",)
    # The rate is the IR's four cards: a 40-card library falls in ten turns.
    assert assessment.our_clock.turns == 10


def test_board_assessment_recognizes_a_poison_clock() -> None:
    infect = card("blight", "Blighted Agent", "Creature", power=4, toughness=1,
                  rules=[{"ability": {"kind": "infect"}, "kind": "keywordAbility", "source": {"kind": "self"}}])
    assessment = assess_board(game(battlefield=[infect]), StrategyPolicy.from_mapping(None))
    assert assessment.our_clock.kind == "poison" and assessment.our_clock.turns == 3  # 4 poison a turn


def test_opening_hand_scores_plan_and_early_action_not_only_land_count() -> None:
    policy = StrategyPolicy.from_mapping({"archetypeMix": {"aggro": 1.0}})
    functional = game(
        hand=[
            card("land-a", "Mountain", "Basic Land"),
            card("land-b", "Mountain", "Basic Land"),
            card("one-a", "One Drop A", "Creature", mana_cost="{R}", power=2, toughness=1),
            card("one-b", "One Drop B", "Creature", mana_cost="{R}", power=2, toughness=1),
        ]
    ).me.hand
    stranded = game(
        hand=[
            card("land-c", "Mountain", "Basic Land"),
            card("land-d", "Mountain", "Basic Land"),
            card("six-a", "Six Drop A", "Creature", mana_cost="{5}{R}", power=6, toughness=6),
            card("six-b", "Six Drop B", "Creature", mana_cost="{5}{R}", power=6, toughness=6),
        ]
    ).me.hand

    functional_score = opening_hand_score(functional, policy)[0]
    stranded_score = opening_hand_score(stranded, policy)[0]

    assert functional_score > stranded_score + 80


def test_opening_hand_checks_early_color_access() -> None:
    policy = StrategyPolicy.from_mapping({"archetypeMix": {"tempo": 1.0}})
    spells = [
        card("threat-blue", "Blue Threat", "Creature", mana_cost="{U}", power=2, toughness=1),
        card(
            "answer-blue",
            "Blue Answer",
            "Instant",
            mana_cost="{U}",
            rules=[{"text": "Counter target spell."}],
        ),
    ]
    blue_hand = game(
        hand=[
            card("island-a", "Island", "Basic Land — Island"),
            card("island-b", "Island", "Basic Land — Island"),
            *spells,
        ]
    ).me.hand
    wrong_color_hand = game(
        hand=[
            card("mountain-a", "Mountain", "Basic Land — Mountain"),
            card("mountain-b", "Mountain", "Basic Land — Mountain"),
            *spells,
        ]
    ).me.hand

    blue_score = opening_hand_score(blue_hand, policy)[0]
    wrong_color_score = opening_hand_score(wrong_color_hand, policy)[0]

    assert blue_score > wrong_color_score + 60


def test_decision_noise_is_reproducible_and_bounded_to_plausible_actions() -> None:
    policy = StrategyPolicy.from_mapping({"temperature": 1.0, "seed": 90210})
    graph = WeightedDecisionGraph(policy)
    choice = decision(
        "priority",
        [
            {"id": "best", "kind": "passPriority"},
            {"id": "close", "kind": "passPriority"},
            {"id": "tactical-blunder", "kind": "passPriority"},
        ],
        game(),
    )
    scores = [
        ActionScore("best", 100.0, ()),
        ActionScore("close", 82.0, ()),
        ActionScore("tactical-blunder", -1_000.0, ()),
    ]

    first = graph.choose(choice, scores)
    second = WeightedDecisionGraph(policy).choose(choice, scores)

    assert first.action_id == second.action_id
    assert first.action_id in {"best", "close"}


@pytest.mark.asyncio
@pytest.mark.parametrize("temperature", [0, 1])
async def test_equipment_does_not_repeat_equip_on_its_current_bearer(temperature) -> None:
    equipment = card("equipment", "Lightning Greaves", "Artifact — Equipment")
    equipment["attachedTo"] = "bearer"
    bearer = card("bearer", "Commander", "Legendary Creature", power=4, toughness=4)
    choice = decision(
        "priority",
        [
            {
                "id": "equip",
                "kind": "activateAbility",
                "cardInstanceId": "equipment",
                "decisions": {"equip": True},
                "targets": {"equipTarget": {"permanent": {"instanceId": "bearer"}}},
            },
            {"id": "pass", "kind": "passPriority"},
        ],
        game(battlefield=[equipment, bearer], step="postcombatMain"),
    )
    policy = StrategyPolicy.from_mapping({"temperature": temperature})
    graph = WeightedDecisionGraph(policy)
    scores = [graph.score_priority(choice, action) for action in choice.actions]
    assert graph.choose(choice, scores).action_id == "pass"
    assert "redundant_equip" in scores[0].tags
    chosen = await ForgeReferenceAgent("balanced").choose_priority(choice)
    assert chosen.id == "pass"


def test_equipment_can_still_equip_a_new_bearer() -> None:
    equipment = card("equipment", "Lightning Greaves", "Artifact — Equipment")
    equipment["attachedTo"] = "old-bearer"
    bearer = card("bearer", "Commander", "Legendary Creature", power=4, toughness=4)
    choice = decision(
        "priority",
        [
            {
                "id": "equip",
                "kind": "activateAbility",
                "cardInstanceId": "equipment",
                "decisions": {"equip": True},
                "targets": {"equipTarget": {"permanent": {"instanceId": "bearer"}}},
            },
        ],
        game(battlefield=[equipment, bearer]),
    )
    score = WeightedDecisionGraph(StrategyPolicy.from_mapping({})).score_priority(
        choice,
        choice.actions[0],
    )
    assert "redundant_equip" not in score.tags
    assert score.total > -1_000


@pytest.mark.asyncio
async def test_free_equip_does_not_loop_between_two_creatures() -> None:
    # Equip {0} stays legal on either creature; the agent must not move the
    # equipment back and forth forever (the state returns to one already met).
    agent = ForgeReferenceAgent("balanced")
    bearer = "first"
    choices: list[str] = []
    for _ in range(12):
        equipment = card("equipment", "Free Equipment", "Artifact — Equipment", mana_cost="{2}")
        equipment["attachedTo"] = bearer
        creatures = [
            card(name, name.title(), "Creature", power=1, toughness=1)
            for name in ("first", "second")
        ]
        other = "second" if bearer == "first" else "first"
        choice = decision(
            "priority",
            [
                {
                    "id": f"equip:{other}",
                    "kind": "activateAbility",
                    "cardInstanceId": "equipment",
                    "decisions": {"equip": True},
                    "targets": {"equipTarget": {"permanent": {"instanceId": other}}},
                },
                {"id": "pass", "kind": "passPriority"},
            ],
            game(battlefield=[equipment, *creatures], step="postcombatMain"),
        )
        chosen = await agent.choose_priority(choice)
        choices.append(chosen.id)
        if chosen.id == "pass":
            break
        bearer = other

    assert choices[0] == "equip:second"  # without the guard it repeats forever
    assert choices[-1] == "pass"
    assert len(choices) <= 3


def test_repeat_guard_keeps_an_equip_loop_that_draws_cards() -> None:
    # An "equipped" trigger that draws makes each move change the state: the
    # loop builds resources, so the guard leaves it to the scorer.
    from deepdeck_examples.repeat_guard import RepeatGuard

    guard = RepeatGuard()
    bearer = "first"
    kept: list[list[str]] = []
    for drawn in range(6):
        other = "second" if bearer == "first" else "first"
        equipment = card("equipment", "Free Equipment", "Artifact — Equipment", mana_cost="{2}")
        equipment["attachedTo"] = bearer
        creatures = [
            card(name, name.title(), "Creature", power=1, toughness=1)
            for name in ("first", "second")
        ]
        hand = [card(f"drawn-{index}", "Drawn Card", "Instant") for index in range(drawn)]
        choice = decision(
            "priority",
            [
                {
                    "id": f"equip:{other}",
                    "kind": "activateAbility",
                    "cardInstanceId": "equipment",
                    "decisions": {"equip": True},
                    "targets": {"equipTarget": {"permanent": {"instanceId": other}}},
                },
                {"id": "pass", "kind": "passPriority"},
            ],
            game(battlefield=[equipment, *creatures], hand=hand, step="postcombatMain"),
        )
        allowed = guard.allowed(choice, choice.actions)
        kept.append([action.id for action in allowed])
        guard.record(choice, choice.actions[0])
        bearer = other

    assert all(len(ids) == 2 for ids in kept)


def _redirect_decision(targets: list[str], stack: list[dict], library: int = 30) -> Decision:
    """A free activation (Nomads en-Kor) aimed at each of `targets`, above `stack`."""
    state = game(battlefield=[card("nomads", "Free Redirector", "Creature", power=1, toughness=1)])
    raw = dict(state.raw)
    raw["stack"] = stack
    raw["players"] = [
        {**player, "library": [{"instanceId": f"lib-{n}"} for n in range(library)]}
        for player in raw["players"]
    ]
    options = [
        {
            "id": f"redirect:{target}",
            "kind": "activateAbility",
            "cardInstanceId": "nomads",
            "targets": {"target": {"permanent": {"instanceId": target}}},
        }
        for target in targets
    ]
    return decision(
        "priority", [*options, {"id": "pass", "kind": "passPriority"}], type(state)(raw, "p1")
    )


def _waiting(kind: str = "activatedAbility", controller: str = "p1") -> dict:
    return {"controller": controller, "abilityKind": kind, "card": {"instanceId": "nomads"}}


def test_repeat_guard_lets_a_free_activation_resolve_before_the_next() -> None:
    from deepdeck_examples.repeat_guard import RepeatGuard

    guard = RepeatGuard()
    targets = ["nomads", "illusionist"]

    def allowed(stack: list[dict], library: int = 30) -> tuple[Decision, list[str]]:
        choice = _redirect_decision(targets, stack, library)
        return choice, [action.id for action in guard.allowed(choice, choice.actions)]

    choice, ids = allowed([])
    assert ids == ["redirect:nomads", "redirect:illusionist", "pass"]
    guard.record(choice, choice.actions[1])
    # Each copy piled up is a new stack, whatever its target: none is played until it resolves.
    assert allowed([_waiting()])[1] == ["pass"]
    assert allowed([_waiting(), _waiting("triggeredAbility")])[1] == ["pass"]
    # The trigger milled three cards: the activation still waits below it.
    assert allowed([_waiting()], library=27)[1] == ["pass"]
    # The first copy answers an opponent's spell: it still resolves before the next.
    assert allowed([_waiting(controller="p2"), _waiting()])[1] == ["pass"]
    # The opponent answered: what to do about it stays the scorer's call.
    assert len(allowed([_waiting(), _waiting(controller="p2")])[1]) == 3
    # All resolved, and the library changed: the loop goes on.
    assert len(allowed([], library=27)[1]) == 3


def test_repeat_guard_keeps_a_paid_activation_above_another() -> None:
    from deepdeck_examples.repeat_guard import RepeatGuard

    guard = RepeatGuard()
    choice = _redirect_decision(["illusionist"], [])
    guard.record(choice, choice.actions[0])
    # The activation cost something (here, a card of the library).
    after = _redirect_decision(["illusionist"], [_waiting()], library=29)
    assert len(guard.allowed(after, after.actions)) == 2


@pytest.mark.asyncio
async def test_control_preserves_removal_for_a_relevant_threat() -> None:
    removal = card(
        "removal",
        "Clean Removal",
        "Instant",
        rules=[{"effects": [{"kind": "destroyPermanent"}]}],
    )
    harmless = card("harmless", "Harmless", "Creature", controller="p2", power=1, toughness=1)
    threat = card("threat", "Threat", "Creature", controller="p2", power=7, toughness=7)

    def removal_decision(target: dict) -> Decision:
        return decision(
            "priority",
            [
                {
                    "id": "remove",
                    "kind": "castSpell",
                    "cardInstanceId": "removal",
                    "targets": {
                        "target": {"kind": "permanent", "instanceId": target["instanceId"]}
                    },
                },
                {"id": "pass", "kind": "passPriority"},
            ],
            game(
                hand=[removal],
                opponent_battlefield=[target],
                life=7,
                active_player=1,
                step="endStep",
            ),
        )

    agent = ForgeReferenceAgent(ForgeReferenceProfile.CAUTIOUS)

    assert (await agent.make_decision(removal_decision(harmless))).action_id == "pass"
    assert (await agent.make_decision(removal_decision(threat))).action_id == "remove"


@pytest.mark.asyncio
async def test_control_deploys_a_blocker_before_drawing_under_a_lethal_clock() -> None:
    blocker = card(
        "blocker",
        "Timely Blocker",
        "Creature",
        mana_cost="{1}{U}",
        power=2,
        toughness=3,
    )
    draw_spell = card(
        "draw",
        "Slow Insight",
        "Sorcery",
        mana_cost="{1}{U}",
        rules=[{"text": "Draw two cards."}],
    )
    threat = card("threat", "Lethal Threat", "Creature", controller="p2", power=5, toughness=5)
    choice = decision(
        "priority",
        [
            {"id": "cast-blocker", "kind": "castSpell", "cardInstanceId": "blocker"},
            {"id": "cast-draw", "kind": "castSpell", "cardInstanceId": "draw"},
            {"id": "pass", "kind": "passPriority"},
        ],
        game(
            hand=[blocker, draw_spell],
            opponent_battlefield=[threat],
            life=5,
            active_player=0,
            step="postcombatMain",
        ),
    )

    assert (
        await ForgeReferenceAgent(ForgeReferenceProfile.CAUTIOUS).make_decision(choice)
    ).action_id == "cast-blocker"


@pytest.mark.asyncio
async def test_payment_permutations_are_collapsed_before_strategic_scoring() -> None:
    spell = card("spell", "Test Spell", "Sorcery", mana_cost="{1}{U}")
    options = [
        {
            "id": f"cast-{index}",
            "kind": "castSpell",
            "cardInstanceId": "spell",
            "paymentSources": [f"source-a-{index}", f"source-b-{index}"],
        }
        for index in range(1_000)
    ]
    options.append({"id": "pass", "kind": "passPriority"})
    choice = decision("priority", options, game(hand=[spell]))
    agent = ForgeReferenceAgent()

    selected = await agent.make_decision(choice)

    assert len(agent._strategic_actions(choice)) == 2  # noqa: SLF001
    assert selected.action_id in {option["id"] for option in options}


@pytest.mark.asyncio
async def test_exile_cost_permutations_are_collapsed_and_scored_quickly() -> None:
    # Escape and delve expose one legal action per choice of cards to exile.
    # A real Nethergoyf escape decision took 364 s when each scored action
    # rebuilt and scanned the whole option list.
    spell = card("goyf", "Test Escaper", "Creature", mana_cost="{B}", power=2, toughness=2)
    graveyard_ids = [f"gy-{index}" for index in range(14)]
    options = [
        {
            "id": f"escape-{index}",
            "kind": "castSpell",
            "cardInstanceId": "goyf",
            "paymentSources": ["swamp"],
            "decisions": {
                "castSourceZone": "graveyard",
                "useEscape": True,
                "escapeExileCards": list(exiled),
                "manaPayment": [{"sourceId": "swamp", "mana": ["B"]}],
            },
        }
        for index, exiled in enumerate(itertools.combinations(graveyard_ids, 4))
    ]
    options.append({"id": "pass", "kind": "passPriority"})
    choice = decision("priority", options, game(hand=[spell]))
    agent = ForgeReferenceAgent()

    started = time.perf_counter()
    selected = await agent.make_decision(choice)
    elapsed = time.perf_counter() - started

    assert len(options) > 1_000
    assert len(agent._strategic_actions(compatible_decision(choice))) == 2  # noqa: SLF001
    assert selected.action_id in {option["id"] for option in options}
    assert elapsed < 2.0, f"{len(options)} actions took {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_deck_adaptation_is_isolated_between_concurrent_players() -> None:
    aggro_deck = [
        {
            "name": "Quick Threat",
            "typeLine": "Creature",
            "manaCost": "{R}",
            "quantity": 40,
        },
        {"name": "Mountain", "typeLine": "Basic Land — Mountain", "quantity": 20},
    ]
    combo_deck = [
        {
            "name": "Combo Engine",
            "typeLine": "Enchantment",
            "manaCost": "{2}{U}",
            "oracleText": "You may cast spells without paying their mana cost.",
            "quantity": 20,
        },
        {
            "name": "Combo Payoff",
            "typeLine": "Creature",
            "manaCost": "{7}{U}",
            "quantity": 20,
        },
        {"name": "Island", "typeLine": "Basic Land — Island", "quantity": 20},
    ]
    agent = ForgeReferenceAgent(strategy_graph={"deckAdaptation": 1.0})

    await agent.on_game_start(game(perspective="p1"), aggro_deck)
    first_mix = dict(agent._policies_by_player_id["p1"].archetype_mix)  # noqa: SLF001
    await agent.on_game_start(game(perspective="p2"), combo_deck)

    assert first_mix == agent._policies_by_player_id["p1"].archetype_mix  # noqa: SLF001
    assert agent._policies_by_player_id["p2"].archetype_mix["combo"] > 0.5  # noqa: SLF001


@pytest.mark.asyncio
@pytest.mark.parametrize("decision_id", ["delveCards", "escapeExileCards"])
async def test_delve_and_escape_exile_the_least_useful_graveyard_cards(decision_id: str) -> None:
    land = card("land", "Island", "Basic Land — Island")
    bolt = card("bolt", "Lightning Bolt", "Instant", mana_cost="{R}")
    threat = card("threat", "Efficient Threat", "Creature", mana_cost="{U}", power=3, toughness=2)
    flashback = card(
        "flashback",
        "Faithless Looting",
        "Sorcery",
        mana_cost="{R}",
        rules=[{"kind": "keywordAbility", "ability": {"kind": "flashback"}}],
    )
    choice = Decision(
        "resolution:42",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": decision_id,
                "candidateCardInstanceIds": ["threat", "flashback", "bolt", "land"],
                "minimum": 2,
                "maximum": 2,
            },
            "options": [{"id": "resolve", "kind": "resolveChoice"}],
        },
        game(hand=[land, bolt, threat, flashback]),
    )

    result = await ForgeReferenceAgent().make_decision(choice)

    # The instant goes first (delve payoffs count it); the flashback card stays.
    assert result.card_instance_ids == ["bolt", "land"]


def _staged_targets(
    candidates: list[dict], *, minimum: int, maximum: int, hand: list[dict]
) -> Decision:
    return Decision(
        "resolution:43",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "castingTargets:command:graveyardCards",
                "candidateCardInstanceIds": [c["instanceId"] for c in candidates],
                "minimum": minimum,
                "maximum": maximum,
            },
            "options": [{"id": "resolve", "kind": "resolveChoice"}],
        },
        game(hand=hand),
    )


@pytest.mark.asyncio
async def test_staged_targets_hit_opposing_cards_before_our_own() -> None:
    ours = card("ours", "Our Flashback", "Sorcery", rules=[{"kind": "flashback"}])
    land = card("their-land", "Their Land", "Land", controller="p2")
    escape = card(
        "their-escape", "Their Escape", "Creature", controller="p2", rules=[{"kind": "escape"}]
    )
    decision = _staged_targets(
        [ours, land, escape], minimum=0, maximum=3, hand=[ours, land, escape]
    )

    result = await ForgeReferenceAgent().make_decision(decision)

    # Only opposing cards, the graveyard threat first; ours is left alone.
    assert result.card_instance_ids == ["their-escape", "their-land"]


@pytest.mark.asyncio
async def test_staged_targets_on_our_own_cards_fill_the_slot_for_a_helpful_spell() -> None:
    first = card("a", "Ally A", "Creature")
    second = card("b", "Ally B", "Creature")
    helpful = card("command", "Rallying Cry", "Sorcery")
    decision = _staged_targets([first, second], minimum=0, maximum=2, hand=[first, second, helpful])

    result = await ForgeReferenceAgent().make_decision(decision)

    assert sorted(result.card_instance_ids) == ["a", "b"]


@pytest.mark.asyncio
async def test_staged_targets_never_spend_our_own_cards_on_a_harmful_spell() -> None:
    first = card("a", "Ally A", "Creature")
    harmful = card("command", "Exile Spell", "Instant", rules=[{"kind": "exilePermanent"}])
    decision = _staged_targets([first], minimum=0, maximum=1, hand=[first, harmful])

    result = await ForgeReferenceAgent().make_decision(decision)

    assert result.card_instance_ids == []


def _with_zones(current: Game, *, library: list[dict] = (), graveyard: list[dict] = ()) -> Game:
    raw = current.raw
    raw["players"][0]["library"] = list(library)
    raw["players"][0]["graveyard"] = list(graveyard)
    return Game(raw, "p1")


@pytest.mark.asyncio
async def test_a_search_whose_cards_are_hidden_still_takes_a_card() -> None:
    # Older Engines hid library candidates from agents; finding nothing with a
    # fetchland is never the right answer.
    search = Decision(
        "resolution:stack:3:searchedCards",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "searchedCards",
                "candidateCardInstanceIds": ["volcanic", "island"],
                "minimum": 0,
                "maximum": 1,
            },
            "options": [],
        },
        game(),
    )

    result = await ForgeReferenceAgent().make_decision(search)

    assert result.card_instance_ids == ["volcanic"]


@pytest.mark.asyncio
async def test_pays_to_keep_a_spell_rather_than_decline() -> None:
    daze = Decision(
        "costPayment:stack:15:resolutionPayment0",
        "p1",
        {
            "kind": "resolutionChoice",
            "options": [
                {
                    "id": "costPayment:stack:15:decline",
                    "kind": "declinePayment",
                    "label": "Decline payment",
                },
                {"id": "costPayment:stack:15:pay", "kind": "chooseResolution", "label": "Pay {1}"},
            ],
        },
        game(),
    )

    result = await ForgeReferenceAgent().make_decision(daze)

    assert result.action_id == "costPayment:stack:15:pay"


@pytest.mark.asyncio
async def test_performs_optional_effects() -> None:
    choice = decision(
        "resolutionChoice",
        [
            {"id": "decline", "kind": "chooseResolution", "label": "Choose Decline"},
            {
                "id": "perform",
                "kind": "chooseResolution",
                "label": "Choose Perform the optional effects",
            },
        ],
        game(),
    )

    result = await ForgeReferenceAgent().make_decision(choice)

    assert result.action_id == "perform"


@pytest.mark.asyncio
async def test_cavern_names_the_creature_type_the_deck_plays() -> None:
    agent = ForgeReferenceAgent()
    current = game()
    await agent.on_game_start(
        current,
        [
            {"name": "Thought-Knot Seer", "typeLine": "Creature — Eldrazi", "quantity": 4},
            {"name": "Eldrazi Linebreaker", "typeLine": "Creature — Eldrazi Horror", "quantity": 4},
            {"name": "Cavern of Souls", "typeLine": "Land", "quantity": 4},
        ],
    )
    options = [
        {
            "id": f"choose:chosenCreatureType:{value.casefold()}",
            "kind": "chooseResolution",
            "label": f"Choose {value}",
            "decisions": {"chosenCreatureType": value},
        }
        for value in ("Advisor", "Eldrazi", "Horror")
    ]

    result = await agent.make_decision(decision("replacementChoice", options, current))

    assert result.action_id == "choose:chosenCreatureType:eldrazi"


def _ponder_shuffle(top: dict, battlefield: list[dict]) -> Decision:
    top = {**top, "flags": {"knownToViewer": True}}
    return Decision(
        "resolution:stack:4:chooseOption:0",
        "p1",
        {
            "kind": "resolutionChoice",
            "options": [
                {
                    "id": "keep",
                    "kind": "chooseResolution",
                    "label": "Choose Keep the current order",
                },
                {
                    "id": "shuffle",
                    "kind": "chooseResolution",
                    "label": "Choose Shuffle the library",
                },
            ],
        },
        _with_zones(game(battlefield=battlefield), library=[top]),
    )


@pytest.mark.asyncio
async def test_ponder_shuffles_away_a_land_when_flooded_and_keeps_it_when_short() -> None:
    island = card("top", "Island", "Basic Land — Island")
    flooded = [card(f"land-{index}", "Island", "Basic Land — Island") for index in range(5)]
    agent = ForgeReferenceAgent()

    when_flooded = await agent.make_decision(_ponder_shuffle(island, flooded))
    when_short = await agent.make_decision(_ponder_shuffle(island, flooded[:1]))

    assert when_flooded.action_id == "shuffle"
    assert when_short.action_id == "keep"


def _ponder_after(known_top_first: list[dict], battlefield: list[dict]) -> Decision:
    """Ponder's shuffle choice with every card it put back known (top first)."""
    unknown = card("unknown", "Hidden card", "")
    library = [
        unknown,
        *({**c, "flags": {"knownToViewer": True}} for c in reversed(known_top_first)),
    ]
    choice = _ponder_shuffle(known_top_first[0], battlefield)
    return Decision(
        choice.request_id,
        choice.player_id,
        choice.raw,
        _with_zones(game(battlefield=battlefield), library=library),
    )


@pytest.mark.asyncio
async def test_ponder_weighs_every_card_it_put_back_against_random_draws() -> None:
    def island(index: int) -> dict:
        return card(f"island-{index}", "Island", "Basic Land — Island")

    bolt = card(
        "bolt",
        "Lightning Bolt",
        "Instant",
        mana_cost="{R}",
        rules=[{"kind": "dealDamage", "amount": 3}],
    )
    flooded = [island(10 + index) for index in range(5)]
    agent = ForgeReferenceAgent()

    # Short on lands, a Bolt then two lands is a fine set of draws.
    short = await agent.make_decision(_ponder_after([bolt, island(1), island(2)], flooded[:1]))
    # Flooded, three more lands are worse than three random cards.
    lands = await agent.make_decision(_ponder_after([island(1), island(2), island(3)], flooded))

    assert short.action_id == "keep"
    assert lands.action_id == "shuffle"


@pytest.mark.asyncio
async def test_ponder_puts_the_best_draw_on_top() -> None:
    # Five lands out: the threat beats a sixth land as the next draw.
    lands = [card(f"land-{index}", "Island", "Basic Land — Island") for index in range(5)]
    island = card("island", "Island", "Basic Land — Island")
    bolt = card(
        "bolt",
        "Lightning Bolt",
        "Instant",
        mana_cost="{R}",
        rules=[{"kind": "dealDamage", "amount": 3}],
    )
    order = Decision(
        "resolution:stack:4:effect0:ponderOrder",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardOrder",
                "decisionId": "effect0:ponderOrder",
                "cardInstanceIds": ["island", "bolt"],
            },
            "options": [],
        },
        _with_zones(game(battlefield=lands), library=[bolt, island]),
    )

    result = await ForgeReferenceAgent().make_decision(order)

    assert result.card_instance_ids == ["bolt", "island"]


def _scry(candidates: list[dict], battlefield: list[dict], decision_id: str) -> Decision:
    return Decision(
        f"resolution:stack:5:effect0:{decision_id}",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": decision_id,
                "candidateCardInstanceIds": [value["instanceId"] for value in candidates],
                "minimum": 0,
                "maximum": len(candidates),
            },
            "options": [],
        },
        _with_zones(game(battlefield=battlefield), library=candidates),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("decision_id", ["scryBottomCards", "surveilGraveyardCards"])
async def test_scry_and_surveil_remove_only_unwanted_draws(decision_id: str) -> None:
    lands = [card(f"land-{index}", "Island", "Basic Land — Island") for index in range(5)]
    extra_land = card("extra-land", "Island", "Basic Land — Island")
    bolt = card(
        "bolt",
        "Lightning Bolt",
        "Instant",
        mana_cost="{R}",
        rules=[{"kind": "dealDamage", "amount": 3}],
    )

    result = await ForgeReferenceAgent().make_decision(
        _scry([extra_land, bolt], lands, decision_id)
    )

    assert result.card_instance_ids == ["extra-land"]


@pytest.mark.asyncio
async def test_each_decision_starts_without_the_previous_explanation() -> None:
    agent = ForgeReferenceAgent()
    agent.last_decision_explanation = {"kind": "stale"}
    choice = decision(
        "discard",
        [{"id": "discard-land", "kind": "discard", "cardInstanceId": "land-0"}],
        game(hand=[card("land-0", "Mountain", "Basic Land")]),
    )

    await agent.make_decision(choice)

    assert agent.last_decision_explanation != {"kind": "stale"}


def test_opposing_burn_clock_reads_only_cards_the_engine_showed_us() -> None:
    def bolt(instance_id: str, *, known: bool) -> dict:
        value = card(
            instance_id,
            "Lightning Bolt",
            "Instant",
            mana_cost="{R}",
            rules=[{"kind": "dealDamage", "amount": 3}],
        )
        if known:
            value["flags"] = {"knownToViewer": True}
        return value

    policy = StrategyPolicy.from_mapping(None)
    # Seen from p2, p1's hand is the opposing hand.
    unfiltered = assess_board(
        game(hand=[bolt("b1", known=False)], opponent_life=3, perspective="p2"), policy
    )
    revealed = assess_board(
        game(hand=[bolt("b1", known=True)], opponent_life=3, perspective="p2"), policy
    )

    assert unfiltered.opposing_clock.kind != "direct-damage"
    assert revealed.opposing_clock.kind == "direct-damage"
    assert revealed.opposing_clock.sources == ("Lightning Bolt",)


CHROME_MOX_RULES = [
    {
        "kind": "triggeredAbility",
        "effects": [
            {"kind": "chooseCards", "id": "chosenZoneCards", "zone": {"kind": "hand"}},
            {
                "kind": "moveCards",
                "cards": {"kind": "chosenCards", "decisionId": "chosenZoneCards"},
                "to": {"kind": "exile"},
                "linkToSource": True,
            },
        ],
    },
    {
        "kind": "activatedAbility",
        "effects": [{"kind": "addMana", "mana": {"kind": "linkedExiledCardColors"}}],
    },
]


@pytest.mark.asyncio
async def test_chrome_mox_imprints_a_cheap_card_of_a_color_the_hand_needs() -> None:
    # Replay batch-b91cd5f79607426e: the imprint took the most valuable card
    # (Thassa's Oracle). The exiled card is a cost: give up a spare card, one
    # whose color the rest of the hand needs and our lands cannot make.
    mox = card("mox", "Chrome Mox", "Artifact", mana_cost="{0}", rules=CHROME_MOX_RULES)
    hand = [
        card("oracle", "Thassa's Oracle", "Creature", mana_cost="{U}{U}", power=1, toughness=3),
        card("ritual", "Dark Ritual", "Instant", mana_cost="{B}"),
        card("bolt", "Lightning Bolt", "Instant", mana_cost="{R}"),
        card("fire", "Fireblast", "Instant", mana_cost="{4}{R}{R}"),
    ]
    swamp = card("swamp", "Swamp", "Basic Land - Swamp")
    imprint = Decision(
        "resolution:stack:2:chosenZoneCards",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "chosenZoneCards",
                "candidateCardInstanceIds": [c["instanceId"] for c in hand],
                "minimum": 0,
                "maximum": 1,
            },
            "options": [],
        },
        game(
            hand=hand,
            battlefield=[swamp, mox],
            stack=[{"id": "stack:2", "abilityKind": "triggeredAbility", "card": mox}],
        ),
    )

    result = await ForgeReferenceAgent().make_decision(imprint)

    assert len(result.card_instance_ids) == 1
    chosen = result.card_instance_ids[0]
    # Red is the color the Swamp cannot make for the other red card.
    assert chosen in {"bolt", "fire"}


def _menace_block_choice(attacker_rules: list, keywords: list[str], blockers: int) -> Decision:
    defenders = [
        card(f"blocker-{index}", f"Wall {index}", "Creature", power=4, toughness=4)
        for index in range(blockers)
    ]
    attacker = card(
        "attacker", "Brute", "Creature", controller="p2", power=5, toughness=1, rules=attacker_rules
    )
    current = game(battlefield=defenders, opponent_battlefield=[attacker], life=5)
    current.raw["calculatedStats"] = {"attacker": {"keywords": keywords}}
    options = [
        {
            "id": f"block-{index}",
            "kind": "declareBlocker",
            "attackerId": "attacker",
            "blockerId": f"blocker-{index}",
        }
        for index in range(blockers)
    ]
    options.append({"id": "finish", "kind": "finishBlockers"})
    return decision("blockers", options, current)


@pytest.mark.asyncio
async def test_never_blocks_a_menace_attacker_that_allows_at_most_one_blocker() -> None:
    # Menace needs two blockers, "can't be blocked by more than one creature"
    # allows one: even a lethal, favourable block can't be declared.
    max_one = {
        "kind": "staticAbility",
        "source": {"kind": "self"},
        "modifiers": [
            {"kind": "grantKeyword", "objects": {"kind": "self"}, "keyword": "maxOneBlocker"}
        ],
    }
    by_stats = _menace_block_choice([], ["menace", "maxOneBlocker"], blockers=3)
    by_rules = _menace_block_choice([max_one], ["menace"], blockers=3)

    assert (await ForgeReferenceAgent().make_decision(by_stats)).action_id == "finish"
    assert (await ForgeReferenceAgent().make_decision(by_rules)).action_id == "finish"


@pytest.mark.asyncio
async def test_never_blocks_a_menace_attacker_alone_without_a_second_able_blocker() -> None:
    alone = _menace_block_choice([], ["menace"], blockers=1)
    paired = _menace_block_choice([], ["menace"], blockers=2)

    assert (await ForgeReferenceAgent().make_decision(alone)).action_id == "finish"
    assert (await ForgeReferenceAgent().make_decision(paired)).action_id != "finish"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rooms", "taken"),
    [(["Goblin Lair", "Mine Tunnels"], "Goblin Lair"), (["Storeroom", "Dark Pool"], "Dark Pool")],
)
async def test_a_dungeon_goes_through_the_room_that_drains(rooms: list[str], taken: str) -> None:
    me = {"kind": "controllerOf", "object": {"kind": "self"}}
    one = {"kind": "integer", "value": 1}

    def room(name: str, onward: list[str], effect: dict) -> dict:
        return {"kind": "dungeonRoom", "room": name, "nextRooms": onward, "effects": [effect]}

    mine = {
        "name": "Lost Mine",
        "typeLine": "Dungeon",
        "rules": [
            room("Goblin Lair", ["Storeroom", "Dark Pool"], {"kind": "createTokens", "quantity": one}),
            room("Mine Tunnels", ["Dark Pool"], {"kind": "gainLife", "player": me, "amount": one}),
            room("Storeroom", [], {"kind": "putCounters", "count": one}),
            room(
                "Dark Pool",
                [],
                {"kind": "loseLife", "amount": one, "player": {"kind": "opponentsOf", "player": me}},
            ),
        ],
    }
    options = [
        {"id": name, "kind": "chooseResolution", "label": f"Choose {name}"} for name in rooms
    ]
    current = Game({**game().raw, "gamePieces": [mine]}, "p1")

    result = await ForgeReferenceAgent().make_decision(
        decision("resolutionChoice", options, current)
    )

    assert result.action_id == taken


@pytest.mark.asyncio
@pytest.mark.parametrize(("minimum", "taken"), [(0, {"a1", "b1"}), (1, {"a1", "a2", "b1"})])
async def test_a_search_for_cards_with_different_names_takes_no_name_twice(minimum: int, taken: set[str]) -> None:
    library = [
        {"instanceId": i, "id": i, "definition": {"name": n, "typeLine": "Sorcery", "manaCost": c, "rules": []}}
        for i, n, c in (("a1", "Alpha", "{R}"), ("a2", "Alpha", "{R}"), ("b1", "Beta", "{8}{B}"))
    ]
    search = Decision(
        "resolution:stack:3:searchedCards",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "searchedCards",
                "candidateCardInstanceIds": ["a1", "a2", "b1"],
                "minimum": minimum,
                "maximum": 3,
            },
            "options": [],
        },
        _with_zones(game(), library=library),
    )

    result = await ForgeReferenceAgent().make_decision(search)

    assert set(result.card_instance_ids) == taken


@pytest.mark.asyncio
async def test_an_escape_that_asks_for_card_types_exiles_the_fewest_cards_that_have_them() -> None:
    goyf = card("goyf", "Type Eater", "Creature — Lhurgoyf", mana_cost="{B}", rules=[
        {"kind": "keywordAbility", "ability": {"kind": "escape", "costs": [
            {"kind": "exileGraveyardCards", "decisionId": "escapeExileCards", "quantity": {"kind": "anyNumber"},
             "aggregateCondition": {"kind": "distinctCardTypesAtLeast", "count": {"kind": "integer", "value": 4}}}]}}])
    yard = [card("i1", "Push", "Instant"), card("i2", "Bolt", "Instant"), card("l1", "Mire", "Land"),
            card("b1", "Bauble", "Artifact"), card("c1", "Wraith", "Creature"), card("a1", "Golem", "Artifact Creature")]
    choice = Decision(
        "castingCost:goyf:escapeExileCards",
        "p1",
        {
            "kind": "resolutionChoice",
            "choice": {
                "kind": "cardSelection",
                "decisionId": "escapeExileCards",
                "candidateCardInstanceIds": [c["instanceId"] for c in yard],
                "minimum": 1,
                "maximum": 6,
            },
            "options": [],
        },
        _with_zones(game(), graveyard=[goyf, *yard]),
    )

    result = await ForgeReferenceAgent().make_decision(choice)

    assert len(result.card_instance_ids) == 3 and "a1" in result.card_instance_ids and "l1" in result.card_instance_ids


SEARCHED = "searchedCards"


def _tutor(*, stated: bool, asking: bool = True) -> Decision:
    """`Search your library for up to three cards with different names`: the best card is there twice. A fetchland in
    the graveyard searches under the same decision id, with no such constraint."""
    big = [card(f"big-{i}", "Sun Titan", "Creature — Giant", mana_cost="{4}{W}{W}") for i in (1, 2)]
    others = [card("bolt", "Lightning Bolt", "Instant", mana_cost="{R}"),
              card("isle", "Island", "Basic Land — Island")]
    search = {"kind": "chooseCards", "id": SEARCHED}
    fetch = card("fetch", "Some Fetch", "Land", rules=[{"effects": [search]}])
    ultimatum = card("ultimatum", "Some Tutor", "Sorcery", rules=[
        {"effects": [{**search, "setConstraints": [{"kind": "distinctValues", "property": "name"}]}]}])
    choice = {"kind": "cardSelection", "decisionId": SEARCHED, "minimum": 0, "maximum": 3,
              "candidateCardInstanceIds": ["big-1", "big-2", "bolt", "isle"]}
    if stated:
        choice["setConstraints"] = [{"kind": "distinctValues", "property": "name", "values": {
            "big-1": "Sun Titan", "big-2": "Sun Titan", "bolt": "Lightning Bolt", "isle": "Island"}}]
    raw = {"kind": "resolutionChoice", "choice": choice, "options": []}
    if asking:
        raw["sourceCard"] = ultimatum
    return Decision(f"resolution:stack:7:{SEARCHED}", "p1", raw,
                    _with_zones(game(), library=[*big, *others], graveyard=[fetch]))


@pytest.mark.asyncio
@pytest.mark.parametrize("stated, asking", [(True, True), (True, False), (False, True)])
async def test_a_search_for_different_names_never_takes_one_name_twice(stated: bool, asking: bool) -> None:
    result = await ForgeReferenceAgent().make_decision(_tutor(stated=stated, asking=asking))

    assert len(result.card_instance_ids) == 3
    assert len({"big-1", "big-2"} & set(result.card_instance_ids)) == 1


@pytest.mark.asyncio
async def test_a_stated_card_name_does_not_change_where_the_cards_go() -> None:
    """The constraint names the candidates: a `Discard` in a card's name is not a discard."""
    decision = _tutor(stated=True)
    choice = {**decision.choice, "decisionId": "picked", "setConstraints": [
        {"kind": "distinctValues", "property": "name", "values": {
            "big-1": "Discard Bottom", "big-2": "Discard Bottom", "bolt": "Lightning Bolt", "isle": "Island"}}]}
    renamed = Decision("resolution:stack:7:picked", "p1", {**decision.raw, "choice": choice}, decision.game)

    result = await ForgeReferenceAgent().make_decision(renamed)

    assert len(result.card_instance_ids) == 3
