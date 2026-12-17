from __future__ import annotations

import json
from pathlib import Path

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.stack_threat import counter_cost, stack_impact
from deepdeck_examples.strategic_graph import StrategyPolicy, WeightedDecisionGraph, assess_board


def _card(instance_id, name, controller, text, mana="{U}"):
    return {
        "instanceId": instance_id,
        "owner": controller,
        "controller": controller,
        "definition": {
            "id": instance_id,
            "name": name,
            "typeLine": "Instant" if name != "Show and Tell" else "Sorcery",
            "manaCost": mana,
            "oracleText": text,
            "rules": [{"text": text}],
        },
    }


def _stack(stack_id, controller, card, *, targets=None, **extra):
    return {
        "id": stack_id,
        "controller": controller,
        "card": card,
        "targets": targets or {},
        **extra,
    }


def _target(stack_id):
    # Match the actual Engine enum serialization, not only SDK convenience data.
    return {"target": {"stackObject": {"stackId": stack_id}}}


def _decision(stack, *, source=None, target_ids=None, request_id="priority-test"):
    source = source or _card("force", "Force of Will", "p1", "Counter target spell.", "{3}{U}{U}")
    players = [
        {
            "id": player,
            "life": 20,
            "hand": [source] if player == "p1" else [],
            "battlefield": [],
            "library": [],
            "graveyard": [],
            "exile": [],
        }
        for player in ("p1", "p2", "p3")
    ]
    view = Game(
        {
            "turnNumber": 4,
            "activePlayer": 0,
            "step": "postcombatMain",
            "players": players,
            "stack": stack,
        },
        "p1",
    )
    options = [
        {
            "id": f"cast:{stack_id}",
            "kind": "castSpell",
            "cardInstanceId": source["instanceId"],
            "targets": _target(stack_id),
        }
        for stack_id in (target_ids or [item["id"] for item in stack])
    ]
    options.append({"id": "pass", "kind": "passPriority"})
    return Decision(request_id, "p1", {"kind": "priority", "options": options}, view)


def _show():
    return _card(
        "show",
        "Show and Tell",
        "p1",
        "Each player may put an artifact, creature, enchantment, or land card from their hand onto the battlefield.",
        "{2}{U}",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("archetype", ["aggro", "tempo", "midrange", "control", "combo"])
@pytest.mark.parametrize("temperature", [0, 0.05, 1])
async def test_does_not_force_of_will_its_own_show_and_tell_even_with_noise_and_preference(
    archetype, temperature
):
    agent = ForgeReferenceAgent(
        prefer_cards=["Force of Will"],
        strategy_graph={
            "archetypeMix": {archetype: 1},
            "deckAdaptation": 0,
            "temperature": temperature,
        },
    )
    for seed in range(5):
        choice = _decision([_stack("our-show", "p1", _show())], request_id=f"priority-{seed}")
        assert (await agent.make_decision(choice)).action_id == "pass"


@pytest.mark.asyncio
async def test_counters_the_opposing_counter_instead_of_our_combo_spell():
    opponent_counter = _card(
        "enemy-counter", "Counterspell", "p2", "Counter target spell.", "{U}{U}"
    )
    choice = _decision(
        [
            _stack("our-show", "p1", _show()),
            _stack("enemy-counter", "p2", opponent_counter, targets=_target("our-show")),
        ]
    )
    agent = ForgeReferenceAgent(strategy_graph={"archetypeMix": {"combo": 1}})
    assert (await agent.make_decision(choice)).action_id == "cast:enemy-counter"


@pytest.mark.asyncio
async def test_stack_controller_not_card_owner_determines_the_side():
    # A stolen/copy-controlled object may have an unrelated printed-card owner.
    choice = _decision([_stack("stolen-show", "p2", _show())])
    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "cast:stolen-show"


@pytest.mark.asyncio
async def test_does_not_reward_countering_an_unknown_or_uncounterable_object():
    enemy_spell = _card("enemy", "Enemy Engine", "p2", "Draw three cards.", "{4}{U}")
    for choice in [
        _decision([_stack("enemy-stack", "p2", enemy_spell, cantBeCountered=True)]),
        _decision([_stack("our-show", "p1", _show())], target_ids=["not-visible"]),
        _decision([_stack("unknown", "", enemy_spell)]),
    ]:
        assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "pass"


@pytest.mark.asyncio
async def test_friendly_copy_is_not_mistaken_for_a_counterspell():
    copy = _card(
        "copy",
        "Twincast",
        "p1",
        "Copy target instant or sorcery spell. You may choose new targets for the copy.",
        "{U}{U}",
    )
    choice = _decision([_stack("our-show", "p1", _show())], source=copy)
    assert (await ForgeReferenceAgent().make_decision(choice)).action_id == "cast:our-show"


def test_stack_needs_distinguish_our_spell_from_an_opposing_response():
    own = _decision([_stack("our-show", "p1", _show())])
    assert assess_board(own.game, StrategyPolicy()).needs["answer_stack"] == 0
    enemy = _decision([_stack("opposing-show", "p3", _show())])
    assert assess_board(enemy.game, StrategyPolicy()).needs["answer_stack"] == 1


def test_counter_score_explains_the_resource_loss_and_applies_card_tag_rules_to_stack_targets():
    policy = StrategyPolicy.from_mapping(
        {
            "patterns": [
                {
                    "id": "protect-show",
                    "cardNames": ["Show and Tell"],
                    "nodeAdjustments": {"resource_preservation": 0.8},
                }
            ]
        }
    )
    choice = _decision([_stack("our-show", "p1", _show())])
    score = WeightedDecisionGraph(policy).score_priority(choice, choice.actions[0])
    assert any(
        item.node == "resource_preservation" and item.raw < 0 and "our own" in item.reason
        for item in score.contributions
    )
    assert not any(item.node == "interaction" and item.raw > 0 for item in score.contributions)


@pytest.mark.asyncio
async def test_patient_combo_saves_its_last_counter_instead_of_countering_a_cantrip():
    ponder = _card(
        "ponder", "Ponder", "p2", "Look at the top three cards of your library. Draw a card."
    )
    choice = _decision([_stack("opposing-ponder", "p2", ponder)])
    agent = ForgeReferenceAgent(
        "cautious", strategy_graph={"archetypeMix": {"combo": 0.8, "control": 0.2}}
    )
    assert (await agent.make_decision(choice)).action_id == "pass"


@pytest.mark.asyncio
async def test_target_tag_can_mark_a_specific_opposing_card_as_must_answer():
    enabler = _card("cantrip", "Custom Combo Enabler", "p2", "Draw a card.")
    choice = _decision([_stack("enabler", "p2", enabler)])
    ordinary = ForgeReferenceAgent("cautious", strategy_graph={"archetypeMix": {"combo": 1}})
    customized = ForgeReferenceAgent(
        "cautious",
        strategy_graph={
            "archetypeMix": {"combo": 1},
            "patterns": [
                {
                    "id": "stop-their-engine",
                    "cardNames": ["Custom Combo Enabler"],
                    "addTags": ["must_answer"],
                }
            ],
        },
    )
    assert (await ordinary.make_decision(choice)).action_id == "pass"
    assert (await customized.make_decision(choice)).action_id == "cast:enabler"


def test_spare_counters_reduce_the_reservation_cost():
    ponder = _card("ponder", "Ponder", "p2", "Draw a card.")
    one = _decision([_stack("ponder", "p2", ponder)])
    many = _decision([_stack("ponder", "p2", ponder)])
    many.game.raw["players"][0]["hand"].append(
        _card("backup", "Counterspell", "p1", "Counter target spell.")
    )
    policy = StrategyPolicy.from_mapping({"archetypeMix": {"combo": 1}})

    def cost(choice):
        score = WeightedDecisionGraph(policy).score_priority(choice, choice.actions[0])
        return sum(
            item.score for item in score.contributions if "scarce countermagic" in item.reason
        )

    assert cost(one) < cost(many) < 0


# -- what a counter is worth: the stack object's IR and the counter's own cost ----------------

IR = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))[
    "cards"
]


def _ir(instance_id, name, controller, **extra):
    """A card built from its Engine IR (tests/fixtures/card_ir.json)."""
    definition = {key: value for key, value in IR[name].items() if value is not None}
    return {
        "instanceId": instance_id,
        "owner": controller,
        "controller": controller,
        "definition": {"id": instance_id, **definition},
        **extra,
    }


FORCE_PITCH = {
    "useAlternativeCost": True,
    "alternativeExileCard": "fow-2",
    "effectiveAlternativeCost": IR["Force of Will"]["rules"][0]["ability"],
    "manaPayment": [],
}


def _force_decision(stack, *, active=1, step="precombatMain", them=(), graveyard=(), attackers=()):
    """Dimir holding three Forces (one pitches another) against the opponent's stack object."""
    hand = [_ir(f"fow-{i}", "Force of Will", "p1") for i in (1, 2, 3)]
    players = [
        {
            "id": "p1",
            "life": 19,
            "hand": hand,
            "battlefield": [],
            "library": [],
            "graveyard": [],
            "exile": [],
        },
        {
            "id": "p2",
            "life": 20,
            "hand": [],
            "battlefield": list(them),
            "library": [],
            "graveyard": list(graveyard),
            "exile": [],
        },
    ]
    view = Game(
        {
            "turnNumber": 2,
            "activePlayer": active,
            "step": step,
            "players": players,
            "stack": stack,
            "combat": {"attackers": [{"attackerId": a} for a in attackers], "blockers": []},
        },
        "p1",
    )
    options = [
        {
            "id": "force",
            "kind": "castSpell",
            "cardInstanceId": "fow-1",
            "targets": {"targetSpell": {"stackObject": {"stackId": stack[-1]["id"]}}},
            "decisions": FORCE_PITCH,
        },
        {"id": "pass", "kind": "passPriority"},
    ]
    return Decision("priority-force", "p1", {"kind": "priority", "options": options}, view)


def _dimir():
    return ForgeReferenceAgent(strategy_graph={"archetypeMix": {"tempo": 0.6, "control": 0.4}})


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Mishra's Bauble", "Lotus Petal"])
async def test_force_of_will_lets_a_zero_mana_artifact_resolve(name):
    choice = _force_decision([_stack("artifact", "p2", _ir("art", name, "p2"))])
    assert (await _dimir().make_decision(choice)).action_id == "pass"


def test_ir_reads_mana_and_cantrip_artifacts_as_minor():
    for name in ("Mishra's Bauble", "Lotus Petal"):
        choice = _force_decision([_stack("artifact", "p2", _ir("art", name, "p2"))])
        impact = stack_impact(choice.game, "p1", choice.game.stack[0])
        assert impact is not None and impact.minor


def test_the_pitch_cost_counts_the_exiled_card_and_the_life():
    choice = _force_decision([_stack("artifact", "p2", _ir("art", "Lotus Petal", "p2"))])
    assert counter_cost(choice.game, choice.actions[0]) == (1, 1)


@pytest.mark.asyncio
async def test_force_of_will_stops_a_lethal_pump_on_the_opposing_creature():
    scamp = _ir("scamp", "Cacophony Scamp", "p2", summoningSick=False, tapped=False)
    shoal = _stack(
        "shoal",
        "p2",
        _ir("shoal-card", "Blazing Shoal", "p2"),
        targets={"targetPermanent": {"permanent": {"instanceId": "scamp"}}},
    )
    # X is paid by the pitched card and not announced here: it can be lethal.
    choice = _force_decision([shoal], them=[scamp])
    assert (await _dimir().make_decision(choice)).action_id == "force"
    # The Scamp's death flings its power: X = 2 makes 2 x 3 = 6 (< 19), X = 9 makes 2 x 10 = 20.
    small = _force_decision([{**shoal, "decisions": {"xValue": 2}}], them=[scamp])
    assert stack_impact(small.game, "p1", small.game.stack[0]).urgent is False
    big = _force_decision(
        [{**shoal, "decisions": {"xValue": 9}}], them=[scamp], attackers=["scamp"]
    )
    assert (await _dimir().make_decision(big)).action_id == "force"


@pytest.mark.asyncio
async def test_force_of_will_stops_a_reanimation_of_a_large_threat():
    fatty = _ir("gris", "Griselbrand", "p2")
    reanimate = _stack(
        "reanimate",
        "p2",
        _ir("rean", "Reanimate", "p2"),
        targets={"targetGraveyardCard": {"card": {"instanceId": "gris"}}},
    )
    choice = _force_decision([reanimate], graveyard=[fatty])
    assert (await _dimir().make_decision(choice)).action_id == "force"


class _Playbook:
    """The playbook plug point alone: the opponent's line pieces and their threat."""

    def __init__(self, threat):
        self.threat = threat

    def stack_threat(self, card):
        return 400.0 * self.threat.get(card.name, 0.0)

    def priority_contributions(self, *args):
        return []


def test_playbook_holds_the_counter_for_their_line_piece():
    policy = StrategyPolicy.from_mapping({"archetypeMix": {"tempo": 1}})
    advisor = _Playbook({"Blood for the Blood God!": 0.3})

    def score(name):
        choice = _force_decision([_stack("s", "p2", _ir("x", name, "p2"))])
        graph = WeightedDecisionGraph(policy, advisor)
        cast, passing = (graph.score_priority(choice, action).total for action in choice.actions)
        return cast - passing

    assert score("Blood for the Blood God!") > 0
    assert score("Brainstorm") < 0


# -- soft counters (science journal E1): "counter unless its controller pays" -----------------


def test_daze_tax_is_read_from_the_ir_and_force_has_none():
    from deepdeck_agent import Card

    from deepdeck_examples.stack_threat import soft_counter_tax

    assert soft_counter_tax(Card(_ir("daze", "Daze", "p1"))) == 1
    assert soft_counter_tax(Card(_ir("fow", "Force of Will", "p1"))) is None


def _daze_decision(their_lands):
    stack = [_stack("sat", "p2", _ir("sat", "Show and Tell", "p2"))]
    choice = _force_decision(stack, active=2, them=their_lands)
    choice.game.me.raw["hand"].append(_ir("daze", "Daze", "p1"))
    choice.game.me.raw["battlefield"].append(_ir("isl", "Island", "p1"))
    choice.raw["options"] = [
        {
            "id": "daze",
            "kind": "castSpell",
            "cardInstanceId": "daze",
            "targets": {"targetSpell": {"stackObject": {"stackId": "sat"}}},
            "decisions": {"useAlternativeCost": True,
                          "effectiveAlternativeCost": IR["Daze"]["rules"][0]["ability"]},
        },
        {"id": "pass", "kind": "passPriority"},
    ]
    return choice


@pytest.mark.asyncio
async def test_soft_counter_holds_daze_when_the_opponent_can_pay():
    from deepdeck_examples.stack_threat import payable_mana

    untapped = [_ir("their-island", "Island", "p2", tapped=False)]
    choice = _daze_decision(untapped)
    assert payable_mana(choice.game, "p2") == 1
    agent = ForgeReferenceAgent(soft_counters=True)
    assert (await agent.make_decision(choice)).action_id == "pass"


@pytest.mark.asyncio
async def test_soft_counter_still_dazes_a_tapped_out_opponent():
    from deepdeck_examples.stack_threat import payable_mana

    # An untapped fetchland makes no mana: Daze still counters.
    choice = _daze_decision([_ir("their-island", "Island", "p2", tapped=True),
                             _ir("their-fetch", "Polluted Delta", "p2", tapped=False)])
    assert payable_mana(choice.game, "p2") == 0
    agent = ForgeReferenceAgent(soft_counters=True)
    assert (await agent.make_decision(choice)).action_id == "daze"


# -- Brainstorm put-back (science journal E2) -------------------------------------------------


def _brainstorm_put_back(hand_names, lands_in_play):
    hand = [_ir(f"h{i}", name, "p1") for i, name in enumerate(hand_names)]
    battlefield = [_ir(f"l{i}", "Island", "p1", tapped=True) for i in range(lands_in_play)]
    players = [
        {"id": "p1", "life": 20, "hand": hand, "battlefield": battlefield, "library": [],
         "graveyard": [], "exile": []},
        {"id": "p2", "life": 20, "hand": [], "battlefield": [], "library": [], "graveyard": [],
         "exile": []},
    ]
    view = Game({"turnNumber": 3, "activePlayer": 1, "step": "upkeep", "players": players,
                 "stack": [], "combat": {"attackers": [], "blockers": []}}, "p1")
    choice = {"kind": "cardSelection", "decisionId": "chosenZoneCards", "minimum": 2,
              "maximum": 2, "candidateCardInstanceIds": [c["instanceId"] for c in hand]}
    raw = {"kind": "resolutionChoice", "choice": choice, "options": [],
           "sourceCard": _ir("bs", "Brainstorm", "p1")}
    return Decision("resolution-bs", "p1", raw, view), {c["instanceId"]: c["definition"]["name"] for c in hand}


@pytest.mark.asyncio
async def test_brainstorm_keeps_the_fetchland_and_the_land_it_needs():
    decision, names = _brainstorm_put_back(
        ["Polluted Delta", "Island", "Force of Will", "Murktide Regent", "Ponder", "Daze"], 1
    )
    response = await ForgeReferenceAgent(put_back_equity=True).make_decision(decision)
    put_back = [names[i] for i in response.card_instance_ids]
    assert len(put_back) == 2
    assert "Polluted Delta" not in put_back
