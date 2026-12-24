"""Every agent family answers the Engine's loop-shortcut protocol without crashing.

The JSON shapes follow external/deepdeck-engine/docs/loop-shortcut-protocol.md.
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import pytest
import torch
from deepdeck_agent import Agent, Decision, DecisionResponse, Game, RandomAgent

from deepdeck_examples import AlexiosAgent, ForgeReferenceAgent, ForgeReferenceProfile
from deepdeck_examples.deep_learning import DeepLearningAgent, ModelConfig, PolicyV12
from deepdeck_examples.forge_reference import build_forge_reference_agent
from deepdeck_examples.local_batch import _spectator_event_summaries
from deepdeck_examples.loop_shortcut import loop_shortcut_response
from deepdeck_examples.oracle_checkpoint_agent import OracleCheckpointAgent
from deepdeck_examples.v13_agent import load_v13_agent
from deepdeck_examples.v15_agent import load_v15_agent
from oracle_ai.decision_choices import expand_policy_actions, loop_shortcut_policy_action
from oracle_ai.model_v13 import GraphBeliefWorldModelV13, ModelConfigV13
from oracle_ai.model_v15 import ModelConfigV15, TypedLatentWorldModelV15

PROPOSAL_ID = "loop-shortcut:propose:4:p1:1"
BREAKPOINT_KINDS = ["newLegalAction", "cardToGraveyard", "draw", "lifeChange"]


def _game(perspective: str = "p1") -> Game:
    return Game(
        {
            "sessionId": "game:loop",
            "turnNumber": 4,
            "activePlayer": 0,
            "step": "precombatMain",
            "players": [
                {
                    "id": player_id,
                    "life": 20,
                    "hand": [],
                    "battlefield": [],
                    "library": [{}] * 30,
                    "graveyard": [],
                    "exile": [],
                    "sideboard": [],
                    "commandZone": [],
                    "manaPool": [],
                }
                for player_id in ("p1", "p2")
            ],
            "stack": [],
            "events": [],
        },
        perspective,
    )


def offer_decision() -> Decision:
    return Decision(
        "priority-12",
        "p1",
        {
            "id": "priority-12",
            "kind": "priority",
            "playerId": "p1",
            "options": [
                {"id": "pass", "kind": "passPriority", "playerId": "p1", "label": "Pass priority"},
                {
                    "id": "cast-lion",
                    "kind": "castSpell",
                    "playerId": "p1",
                    "cardInstanceId": "p1:lion:1",
                    "label": "Cast Whitemane Lion",
                },
                {
                    "id": PROPOSAL_ID,
                    "kind": "proposeLoopShortcut",
                    "playerId": "p1",
                    "label": "Shortcut the loop: Cast Whitemane Lion",
                    "decisions": {
                        "loopBody": ["Cast Whitemane Lion"],
                        "loopBodyDecisionCount": 1,
                        "maximumIterations": 1000,
                    },
                },
            ],
        },
        _game("p1"),
    )


def number_decision(decision_id: str, minimum: int, maximum: int, player: str) -> Decision:
    return Decision(
        f"{decision_id}-1",
        player,
        {
            "id": f"{decision_id}-1",
            "kind": "resolutionChoice",
            "playerId": player,
            "choice": {
                "kind": "numberSelection",
                "decisionId": decision_id,
                "minimum": minimum,
                "maximum": maximum,
            },
            "options": [
                {
                    "id": f"choose-number:{decision_id}",
                    "kind": "chooseResolution",
                    "playerId": player,
                    "label": "Choose a number",
                }
            ],
        },
        _game(player),
    )


def breakpoint_decision() -> Decision:
    subsets = [
        [kind for kind, keep in zip(BREAKPOINT_KINDS, mask, strict=True) if keep]
        for mask in itertools.product((True, False), repeat=4)
    ]
    return Decision(
        "breakpoints-1",
        "p2",
        {
            "id": "breakpoints-1",
            "kind": "resolutionChoice",
            "playerId": "p2",
            "choice": {
                "kind": "optionSelection",
                "decisionId": "loopShortcutBreakpoints",
                "options": BREAKPOINT_KINDS,
            },
            "options": [
                {
                    "id": f"loop-shortcut:breakpoints:p2:{15 - index}",
                    "kind": "chooseResolution",
                    "playerId": "p2",
                    "label": "Stop on: " + ", ".join(subset),
                    "decisions": {"loopShortcutBreakpoints": subset},
                }
                for index, subset in enumerate(subsets)
            ],
        },
        _game("p2"),
    )


ALL_BREAKPOINTS_ID = "loop-shortcut:breakpoints:p2:15"


async def assert_protocol_answers(agent: Agent) -> None:
    proposal = await agent.make_decision(offer_decision())
    assert proposal.action_id == PROPOSAL_ID
    iterations = await agent.make_decision(
        number_decision("loopShortcutIterations", 1, 1000, "p1")
    )
    assert iterations == DecisionResponse(
        action_id="choose-number:loopShortcutIterations", number_value=1000
    )
    accepted = await agent.make_decision(
        number_decision("loopShortcutAcceptedIterations", 0, 6, "p2")
    )
    assert accepted == DecisionResponse(
        action_id="choose-number:loopShortcutAcceptedIterations", number_value=6
    )
    breakpoints = await agent.make_decision(breakpoint_decision())
    assert breakpoints.action_id == ALL_BREAKPOINTS_ID


def test_policy_rule_and_expanded_actions_stay_single_and_deterministic() -> None:
    offer = offer_decision().raw
    assert loop_shortcut_policy_action(offer)["id"] == PROPOSAL_ID
    # Models never propose: without game state an idle loop looks like a winning one.
    assert [action["id"] for action in expand_policy_actions(offer)] == ["pass", "cast-lion"]
    count = number_decision("loopShortcutIterations", 1, 1000, "p1").raw
    assert [
        (action["_engineActionId"], action["_numberValue"])
        for action in expand_policy_actions(count)
    ] == [("choose-number:loopShortcutIterations", 1000)]
    accepted = number_decision("loopShortcutAcceptedIterations", 0, 1000, "p2").raw
    assert [action["_numberValue"] for action in expand_policy_actions(accepted)] == [1000]
    assert [action["id"] for action in expand_policy_actions(breakpoint_decision().raw)] == [
        ALL_BREAKPOINTS_ID
    ]
    # Other number prompts (the older loopIterations included) keep their expansion.
    legacy = number_decision("loopIterations", 0, 3, "p1").raw
    assert loop_shortcut_policy_action(legacy) is None
    assert len(expand_policy_actions(legacy)) == 4


def completed_loop_event(turn: int, stop_reason: str = "completed") -> dict[str, Any]:
    return {
        "sequence": 300,
        "turnNumber": turn,
        "kind": "loopShortcutCompleted",
        "playerId": "p1",
        "detail": {
            "loopingPlayerId": "p1",
            "requestedIterations": 1000,
            "performedIterations": 1000 if stop_reason == "completed" else 1,
            "stopReason": stop_reason,
            "firstEventSequence": 10,
            "lastEventSequence": 299,
        },
    }


@pytest.mark.asyncio
async def test_agents_do_not_repeat_a_shortcut_that_already_ran_to_completion() -> None:
    # 1000 iterations ran and the game went on: the loop does not win, so
    # proposing it again would only replay another thousand iterations.
    decision = offer_decision()
    decision.game.raw["events"] = [completed_loop_event(4)]
    assert loop_shortcut_response(decision) is None
    response = await ForgeReferenceAgent().make_decision(decision)
    assert response.action_id != PROPOSAL_ID
    # A shortcut stopped by a breakpoint, or one from an earlier turn, does not block.
    decision.game.raw["events"] = [completed_loop_event(4, "breakpoint")]
    assert loop_shortcut_response(decision) == DecisionResponse(action_id=PROPOSAL_ID)
    decision.game.raw["events"] = [completed_loop_event(3)]
    assert loop_shortcut_response(decision) == DecisionResponse(action_id=PROPOSAL_ID)


@pytest.mark.asyncio
async def test_a_loop_without_progress_is_not_proposed() -> None:
    decision = offer_decision()
    decision.raw["options"][-1]["decisions"]["loopMakesProgress"] = False
    assert loop_shortcut_response(decision) is None
    assert (await ForgeReferenceAgent().make_decision(decision)).action_id != PROPOSAL_ID
    # The Engine stopped the loop where it achieved nothing more: not proposed again.
    decision = offer_decision()
    decision.game.raw["events"] = [completed_loop_event(4, "noFurtherEffect")]
    assert loop_shortcut_response(decision) is None


def test_resolving_a_pile_is_always_proposed_and_never_exhausts_a_loop() -> None:
    decision = offer_decision()
    decision.raw["options"][-1]["decisions"]["loopKind"] = "resolving"
    decision.game.raw["events"] = [completed_loop_event(4)]
    assert loop_shortcut_response(decision) == DecisionResponse(action_id=PROPOSAL_ID)
    decision = offer_decision()
    resolved = completed_loop_event(4)
    resolved["detail"]["negotiation"] = {"loopKind": "resolving"}
    decision.game.raw["events"] = [resolved]
    assert loop_shortcut_response(decision) == DecisionResponse(action_id=PROPOSAL_ID)


def test_sdk_helper_answers_with_engine_ids_and_numbers() -> None:
    assert loop_shortcut_response(offer_decision()) == DecisionResponse(action_id=PROPOSAL_ID)
    assert loop_shortcut_response(number_decision("xValue", 0, 3, "p1")) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", list(ForgeReferenceProfile))
async def test_forge_reference_profiles_shortcut_and_accept_loops(
    profile: ForgeReferenceProfile,
) -> None:
    agent = ForgeReferenceAgent(profile)
    await assert_protocol_answers(agent)
    proposal = await agent.make_decision(offer_decision())
    assert proposal.action_id == PROPOSAL_ID
    assert agent.last_decision_explanation is not None


@pytest.mark.asyncio
async def test_strategy_graph_agent_shortcuts_loops() -> None:
    agent = build_forge_reference_agent(
        "aggressive",
        weights={"card_value": 2.0},
        prefer_cards=["Whitemane Lion"],
        strategy_graph={},
    )
    await assert_protocol_answers(agent)


@pytest.mark.asyncio
async def test_alexios_agent_shortcuts_loops() -> None:
    await assert_protocol_answers(AlexiosAgent())


@pytest.mark.asyncio
async def test_random_agent_never_crashes_on_loop_decisions() -> None:
    agent = RandomAgent(seed=3)
    for decision in (
        offer_decision(),
        number_decision("loopShortcutIterations", 1, 1000, "p1"),
        number_decision("loopShortcutAcceptedIterations", 0, 6, "p2"),
        breakpoint_decision(),
    ):
        response = await agent.make_decision(decision)
        assert response.action_id in {action.id for action in decision.actions}


@pytest.mark.asyncio
async def test_deep_learning_agent_uses_the_fixed_loop_rule() -> None:
    config = ModelConfig(
        model_size=32,
        heads=4,
        feedforward_size=48,
        state_layers=1,
        difference_layers=1,
        dropout=0,
        multiplayer_value_slots=2,
    )
    await assert_protocol_answers(DeepLearningAgent(PolicyV12(config)))


@pytest.mark.asyncio
async def test_v13_agent_uses_the_fixed_loop_rule(tmp_path: Path) -> None:
    config = ModelConfigV13(latent_dim=16, heads=4, graph_layers=1, stochastic_dim=4)
    model = GraphBeliefWorldModelV13(config)
    tmp_path.mkdir(exist_ok=True)
    torch.save(
        {
            "model": model.state_dict(),
            "model_config": vars(config),
            "observation_schema": model.observation_schema,
        },
        tmp_path / "rl-model.pt",
    )
    await assert_protocol_answers(load_v13_agent(tmp_path))


@pytest.mark.asyncio
async def test_v15_agent_uses_the_fixed_loop_rule(tmp_path: Path) -> None:
    config = ModelConfigV15(
        node_feature_dim=16,
        latent_dim=24,
        tactical_dim=16,
        strategic_dim=12,
        heads=4,
        graph_layers=1,
        text_max_tokens=16,
    )
    model = TypedLatentWorldModelV15(config)
    torch.save(
        {
            "model": model.state_dict(),
            "model_config": vars(config),
            "observation_schema": model.observation_schema,
        },
        tmp_path / "v15-model.pt",
    )
    await assert_protocol_answers(load_v15_agent(tmp_path))


@pytest.mark.asyncio
async def test_oracle_checkpoint_agent_answers_before_its_model() -> None:
    # The fixed rule runs before the checkpoint runtime is touched.
    agent = OracleCheckpointAgent.__new__(OracleCheckpointAgent)
    await assert_protocol_answers(agent)


def test_recorded_replays_keep_the_public_loop_summary() -> None:
    detail: dict[str, Any] = {
        "loopingPlayerId": "p1",
        "requestedIterations": 6,
        "performedIterations": 6,
        "stopReason": "completed",
        "breakpoint": None,
        "bodyLength": 1,
        "firstEventSequence": 120,
        "lastEventSequence": 410,
        "negotiation": {"proposedIterations": 6},
    }
    state = {
        "events": [
            {"sequence": 411, "kind": "loopShortcutCompleted", "playerId": "p1", "detail": detail}
        ]
    }
    [summary] = _spectator_event_summaries(state, 0)
    assert summary["detail"]["performedIterations"] == 6
    assert summary["detail"]["firstEventSequence"] == 120
    assert summary["detail"]["lastEventSequence"] == 410
    assert "negotiation" not in summary["detail"]
