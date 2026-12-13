"""The line agent's three levers and its deck inference, on hand-built decisions.

The lines are the real line analysis of the Reanimator list of
`tests/fixtures/card_ir.json` (Entomb then Reanimate first, see
`test_effect_graph_lines.py`), searched once for the module.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from deepdeck_agent import Action, Card, Decision, Game
from test_effect_graph_lines import REANIMATOR, reanimator

from deepdeck_examples import line_agent as module
from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.analysis import GraphIndex, chains
from deepdeck_examples.effect_graph.hands import HandEvaluator
from deepdeck_examples.effect_graph.lines import run_lines
from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.line_agent import (
    DeckPosterior,
    LineAgent,
    LineLibrary,
    SideAnalysis,
    cut_feasible,
    deck_counts,
    deck_families,
    keep_margin,
    kept_hand_curve,
    line_card_weights,
    line_odds,
    mulligan_baseline,
)
from deepdeck_examples.strategic_graph import ActionScore, WeightedDecisionGraph

OPPONENT = {"Dark Depths": 4, "Thespian's Stage": 4, "Grizzly Bears": 4, "Forest": 48}
OTHER = {"Lightning Bolt": 4, "Goblin Guide": 4, "Mountain": 52}
BLANKS = ["Spoils of the Vault", "Spoils of the Vault", "Stitcher's Supplier", "Stitcher's Supplier"]


@pytest.fixture(scope="module")
def side() -> SideAnalysis:
    graph = build_effect_graph(reanimator())
    search, lines, _ = run_lines(graph, chains=chains(GraphIndex(graph)), horizon=4)
    evaluator = HandEvaluator(search, lines[:8])
    baselines = {size: mulligan_baseline(evaluator, size, samples=300) for size in (6, 5, 4)}
    return SideAnalysis(search, lines, baselines, evaluator)


def library(side: SideAnalysis | None = None, **weights: Mapping[str, float]) -> LineLibrary:
    pool = {
        "rean": {"name": "Reanimator", "main": dict(REANIMATOR), "lineWeights": {}},
        "depths": {"name": "Depths", "main": OPPONENT, "lineWeights": dict(weights.get("depths", {}))},
        "burn": {"name": "Burn", "main": OTHER, "lineWeights": dict(weights.get("burn", {}))},
    }
    result = LineLibrary(pool=pool)
    if side is not None:
        result.put("rean", True, side)
        result.put("rean", False, side)
    return result


def card(instance_id: str, name: str, type_line: str = "Sorcery", *, controller: str = "p1",
         power: int = 0, toughness: int = 0, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"instanceId": instance_id, "owner": controller, "controller": controller, "tapped": False,
            "counters": {}, "definition": {"id": name, "name": name, "typeLine": type_line, "manaCost": "",
                                           "power": str(power), "toughness": str(toughness),
                                           "rules": rules or []}}


def game(*, hand: list[dict[str, Any]] | None = None, battlefield: list[dict[str, Any]] | None = None,
         graveyard: list[dict[str, Any]] | None = None, opponent_battlefield: list[dict[str, Any]] | None = None,
         opponent_hand: list[dict[str, Any]] | None = None, active: int = 0, step: str = "precombatMain",
         turn: int = 3) -> Game:
    def player(pid: str, hand: Any, battlefield: Any, graveyard: Any) -> dict[str, Any]:
        return {"id": pid, "life": 20, "hand": hand or [], "battlefield": battlefield or [], "library": [],
                "graveyard": graveyard or [], "exile": [], "sideboard": [], "commandZone": [], "manaPool": []}

    return Game({"turnNumber": turn, "activePlayer": active, "step": step, "stack": [],
                 "players": [player("p1", hand, battlefield, graveyard),
                             player("p2", opponent_hand, opponent_battlefield, [])]}, "p1")


def decision(kind: str, options: list[dict[str, Any]], current: Game, *,
             choice: dict[str, Any] | None = None, request_id: str = "request") -> Decision:
    raw: dict[str, Any] = {"kind": kind, "options": options}
    if choice is not None:
        raw["choice"] = choice
    return Decision(request_id, "p1", raw, current)


async def started(agent: LineAgent, current: Game, deck: Mapping[str, int] = REANIMATOR) -> LineAgent:
    known: list[dict[str, object]] = [{"name": n} for n, k in deck.items() for _ in range(k)]
    await agent.on_game_start(current, known)
    return agent


def fixed_scores(monkeypatch: pytest.MonkeyPatch, scores: Mapping[str, float]) -> None:
    """The reference's priority scores, set by hand: the test controls its choice."""
    def score(self: WeightedDecisionGraph, decision: Decision, action: Action) -> ActionScore:
        return ActionScore(action.id, scores.get(action.id, 0.0), ())

    monkeypatch.setattr(WeightedDecisionGraph, "score_priority", score)


def hand_of(names: list[str]) -> list[dict[str, Any]]:
    lands = {"Underground Sea", "Swamp", "Bayou"}
    return [card(f"h{i}", n, "Land" if n in lands else "Sorcery") for i, n in enumerate(names)]


# -- deck inference ----------------------------------------------------------------------------


def test_posterior_finds_the_list_holding_the_revealed_cards() -> None:
    posterior = DeckPosterior({"depths": OPPONENT, "burn": OTHER})
    assert posterior.probabilities() == pytest.approx({"depths": 0.5, "burn": 0.5})
    assert posterior.observe({"Dark Depths": 1, "Hidden card": 3, "Marit Lage": 1})
    assert posterior.revealed == {"Dark Depths": 1}  # hidden cards and tokens say nothing
    assert posterior.top(1)[0][0] == "depths" and posterior.top(1)[0][1] > 0.97
    assert not posterior.observe({"Dark Depths": 1})  # counts only rise to what is visible now


def test_a_card_outside_a_list_rules_it_out_softly() -> None:
    posterior = DeckPosterior({"depths": OPPONENT, "burn": OTHER})
    posterior.observe({"Dark Depths": 1, "Grizzly Bears": 2, "Lightning Bolt": 1})
    p = posterior.probabilities()
    # Two cards outside Burn against one outside Depths: Depths stays ahead, Burn is not zero.
    assert p["depths"] > 0.9 and 0.0 < p["burn"] < 0.1
    # A fifth copy is beyond any list of four: soft, not a contradiction.
    posterior.observe({"Lightning Bolt": 5})
    assert sum(posterior.probabilities().values()) == pytest.approx(1.0)


def test_saved_copies_are_one_family_sharing_its_prior() -> None:
    copy = dict(OPPONENT)
    near = {**OPPONENT, "Forest": 47, "Grizzly Bears": 5}
    pool = {"depths": OPPONENT, "depths-copy": copy, "depths-near": near, "burn": OTHER}
    families = deck_families(pool)
    assert families == {"depths": "depths", "depths-copy": "depths", "depths-near": "depths", "burn": "burn"}
    posterior = DeckPosterior(pool, families=families)
    # Uniform over families, not over saved lists: three copies of Depths do not outweigh Burn.
    assert posterior.family_probabilities() == pytest.approx({"depths": 0.5, "burn": 0.5})
    posterior.observe({"Thespian's Stage": 1})
    assert posterior.top_family(1)[0][0] == "depths" and posterior.top_family(1)[0][1] > 0.97
    lib = library()
    assert lib.posterior().families == lib.families() == {"rean": "rean", "depths": "depths", "burn": "burn"}


def test_identify_own_deck_and_line_weights(side: SideAnalysis) -> None:
    lib = library(side)
    assert lib.identify(deck_counts([{"name": n, "quantity": k} for n, k in REANIMATOR.items()])) == "rean"
    assert lib.identify({"Plains": 60}) is None
    weights = line_card_weights(side.lines)
    # Entomb alone carries the binner group of the best line; the two reanimation spells split theirs.
    assert weights["Entomb"] > weights["Reanimate"] > 0
    assert "Underground Sea" not in weights


# -- lever 1: mulligans ------------------------------------------------------------------------


MULLIGAN = [{"id": "keep", "kind": "keepHand"}, {"id": "mull", "kind": "takeMulligan"}]


def reference_mulligan(monkeypatch: pytest.MonkeyPatch, keep: bool, score: float = 50.0) -> None:
    """The reference's mulligan verdict, set by hand, with the score it explains."""
    async def choose(self: ForgeReferenceAgent, decision: Decision) -> Action:
        self.last_decision_explanation = {"kind": "mulligan", "score": score, "threshold": 45.0}
        found = decision.first("keepHand" if keep else "takeMulligan")
        assert found is not None
        return found

    monkeypatch.setattr(ForgeReferenceAgent, "choose_mulligan", choose)


def test_keep_value_counts_the_card_and_the_reference_vote() -> None:
    # Slightly worse line odds than a mulligan: the card it would cost keeps the hand.
    assert keep_margin(0.80, 0.84, True) > 0
    assert keep_margin(0.80, 0.84, False) < 0  # ... and the reference's mulligan is not overridden
    # Clearly worse: mulligan, even against the reference's keep.
    assert keep_margin(0.20, 0.84, True) < 0
    # Clearly better: keep, even against the reference's mulligan.
    assert keep_margin(0.95, 0.70, False) > 0
    # The more confident the reference, the larger the disagreement needed.
    assert keep_margin(0.40, 0.84, True, 46, 45) < keep_margin(0.40, 0.84, True, 90, 45)
    assert line_odds([0.1, 0.2, 0.3, 0.4, 0.5, 0.6]) == pytest.approx((0.4 + 0.6) / 2)
    assert line_odds([0.1, 0.2, 0.3, 0.4]) == pytest.approx(0.4)  # a shorter horizon: its last turn


@pytest.mark.asyncio
async def test_mulligans_only_a_clearly_worse_hand_than_the_reference_keeps(
        side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    reference_mulligan(monkeypatch, keep=True)
    good = game(hand=hand_of(["Underground Sea", "Entomb", "Reanimate", *BLANKS]), step="untap", turn=1)
    agent = await started(LineAgent(library(side)), good)
    assert (await agent.make_decision(decision("mulligan", MULLIGAN, good, request_id="mulligan:p1:0"))).action_id == "keep"
    assert agent.stats.counters["mulligan.override"] == 0
    bad = game(hand=hand_of(["Swamp", "Unmask", "Unmask", "Unmask", *BLANKS[:3]]), step="untap", turn=1)
    assert (await agent.make_decision(decision("mulligan", MULLIGAN, bad, request_id="mulligan:p1:0"))).action_id == "mull"
    assert agent.stats.counters["mulligan.override.mulligan"] == 1
    record = agent.stats.mulligans[-1]
    assert record["size"] == 7 and record["referenceKeep"] and record["margin"] < 0
    assert record["next"] == pytest.approx(line_odds(side.baselines[6]), abs=1e-4)


@pytest.mark.asyncio
async def test_keeps_a_line_hand_the_reference_would_mulligan(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    reference_mulligan(monkeypatch, keep=False, score=44.0)
    good = game(hand=hand_of(["Underground Sea", "Entomb", "Reanimate", *BLANKS]), step="untap", turn=1)
    agent = await started(LineAgent(library(side)), good)
    seven = [c.name for c in good.me.hand]
    record_p = line_odds(kept_hand_curve(side.evaluator, seven, seven))
    chosen = (await agent.make_decision(decision("mulligan", MULLIGAN, good, request_id="mulligan:p1:0"))).action_id
    expected = "keep" if keep_margin(record_p, line_odds(side.baselines[6]), False, 44.0, 45.0) >= 0 else "mull"
    assert chosen == expected == "keep"
    assert agent.stats.counters["mulligan.override.keep"] == 1


@pytest.mark.asyncio
async def test_each_lever_can_be_switched_off(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    reference_mulligan(monkeypatch, keep=True)
    bad = game(hand=hand_of(["Swamp", "Unmask", "Unmask", "Unmask", *BLANKS[:3]]), step="untap", turn=1)
    agent = await started(LineAgent(library(side), levers=("play", "target")), bad)
    assert (await agent.make_decision(decision("mulligan", MULLIGAN, bad, request_id="mulligan:p1:0"))).action_id == "keep"
    assert not agent.stats.counters
    with pytest.raises(ValueError):
        LineAgent(library(side), levers=("mulligan", "colour"))


@pytest.mark.asyncio
async def test_mulligan_falls_back_to_the_reference_without_analysis() -> None:
    current = game(hand=hand_of(["Swamp", "Unmask", "Unmask", "Unmask", *BLANKS[:3]]), step="untap", turn=1)
    agent = await started(LineAgent(library()), current)
    reference = ForgeReferenceAgent()
    await reference.on_game_start(current, [])
    request = decision("mulligan", MULLIGAN, current, request_id="mulligan:p1:0")
    assert (await agent.make_decision(request)).action_id == (await reference.make_decision(request)).action_id
    assert agent.stats.counters["mulligan.fallback"] == 1


@pytest.mark.asyncio
async def test_bottom_keeps_the_pieces_of_the_best_line(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["Underground Sea", "Entomb", "Reanimate", "Unmask", *BLANKS[:3]]
    current = game(hand=hand_of(names), step="untap", turn=1)
    options = [{"id": f"bottom:h{i}", "kind": "bottomCard", "cardInstanceId": f"h{i}"} for i in range(7)]

    async def bottom_entomb(self: ForgeReferenceAgent, decision: Decision) -> Action:
        return next(a for a in decision.actions if a.card_instance_id == "h1")

    monkeypatch.setattr(ForgeReferenceAgent, "choose_mulligan_bottom", bottom_entomb)
    agent = await started(LineAgent(library(side)), current)
    chosen = await agent.make_decision(decision("mulliganBottom", options, current))
    assert chosen.action_id not in {"bottom:h0", "bottom:h1", "bottom:h2"}
    assert agent.stats.counters["bottom.override"] == 1


# -- lever 2: play order -----------------------------------------------------------------------


def cast(instance_id: str, **extra: Any) -> dict[str, Any]:
    return {"id": f"cast:{instance_id}", "kind": "castSpell", "cardInstanceId": instance_id, **extra}


PASS = {"id": "pass", "kind": "passPriority"}


@pytest.mark.asyncio
async def test_casts_the_setup_piece_before_the_deploy_piece(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    current = game(hand=[card("e", "Entomb"), card("r", "Reanimate"), card("u", "Unmask")],
                   battlefield=[card("sea", "Underground Sea", "Land")])
    options = [cast("u"), cast("r"), cast("e"), PASS]
    fixed_scores(monkeypatch, {"cast:u": 60, "cast:r": 55, "cast:e": 30, "pass": 18})
    agent = await started(LineAgent(library(side)), current)
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "cast:e"
    assert agent.stats.counters["play.override"] == 1
    # Far below the reference's choice, the line action is not forced.
    fixed_scores(monkeypatch, {"cast:u": 90, "cast:r": 55, "cast:e": 30, "pass": 18})
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "cast:u"
    # Once Entomb resolved, Reanimate (the deploy piece) comes before the other spell.
    after = game(hand=[card("r", "Reanimate"), card("u", "Unmask")], graveyard=[card("e", "Entomb")],
                 battlefield=[card("sea", "Underground Sea", "Land")])
    fixed_scores(monkeypatch, {"cast:u": 60, "cast:r": 30, "pass": 18})
    assert (await agent.make_decision(decision("priority", [cast("u"), cast("r"), PASS], after))).action_id == "cast:r"


@pytest.mark.asyncio
async def test_deploy_piece_waits_for_its_setup_and_opponent_turns_are_untouched(
        side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    current = game(hand=[card("r", "Reanimate"), card("u", "Unmask")])
    fixed_scores(monkeypatch, {"cast:u": 60, "cast:r": 50, "pass": 18})
    agent = await started(LineAgent(library(side)), current)
    assert (await agent.make_decision(decision("priority", [cast("u"), cast("r"), PASS], current))).action_id == "cast:u"
    theirs = game(hand=[card("e", "Entomb"), card("u", "Unmask")], active=1)
    fixed_scores(monkeypatch, {"cast:u": 60, "cast:e": 50, "pass": 18})
    assert (await agent.make_decision(decision("priority", [cast("u"), cast("e"), PASS], theirs))).action_id == "cast:u"
    assert not agent.stats.counters["play.override"]


@pytest.mark.asyncio
async def test_does_not_spend_a_line_piece_as_a_cost(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    current = game(hand=[card("e", "Entomb"), card("r", "Reanimate"), card("f", "Force of Will")], active=0)
    options = [cast("f", decisions={"exileCardCost": ["r"]}), PASS]
    fixed_scores(monkeypatch, {"cast:f": 80, "pass": 18})
    agent = await started(LineAgent(library(side)), current)
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "pass"
    assert agent.stats.counters["play.keepPiece"] == 1


@pytest.mark.asyncio
async def test_plays_the_land_the_line_needs(side: SideAnalysis, monkeypatch: pytest.MonkeyPatch) -> None:
    current = game(hand=[card("e", "Entomb"), card("m", "Mountain", "Land"), card("s", "Swamp", "Land")])
    options = [{"id": "play:m", "kind": "playLand", "cardInstanceId": "m"},
               {"id": "play:s", "kind": "playLand", "cardInstanceId": "s"}, PASS]
    fixed_scores(monkeypatch, {"play:m": 1000, "play:s": 990, "pass": 18})
    agent = await started(LineAgent(library(side)), current)
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "play:s"
    # With black already in play, the reference's land stands.
    black = game(hand=[card("e", "Entomb"), card("m", "Mountain", "Land"), card("s", "Swamp", "Land")],
                 battlefield=[card("sea", "Underground Sea", "Land")])
    assert (await agent.make_decision(decision("priority", options, black))).action_id == "play:m"


# -- lever 3: targets ----------------------------------------------------------------------------


def target(instance_id: str, target_id: str) -> dict[str, Any]:
    return cast(instance_id, id=f"cast:{instance_id}:{target_id}",
                targets={"targetPermanent": {"permanent": {"instanceId": target_id}}})


BOLT = [{"kind": "spellAbility", "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}}]}]
DESTROY = [{"kind": "spellAbility", "effects": [{"kind": "destroyPermanent"}]}]


@pytest.mark.asyncio
async def test_removal_goes_to_the_card_carrying_the_opponent_line(monkeypatch: pytest.MonkeyPatch) -> None:
    board = [card("dd", "Dark Depths", "Legendary Land", controller="p2"),
             card("gb", "Grizzly Bears", "Creature", controller="p2", power=2, toughness=2)]
    current = game(hand=[card("rot", "Rain of Tears")], opponent_battlefield=board, active=1)
    options = [target("rot", "gb"), target("rot", "dd"), PASS]
    fixed_scores(monkeypatch, {"cast:rot:gb": 70, "cast:rot:dd": 60, "pass": 18})
    agent = await started(LineAgent(library(depths={"Dark Depths": 0.4, "Thespian's Stage": 0.4})), current)
    # Before any opponent card is seen the reference keeps its target.
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "cast:rot:gb"
    await agent.on_observation(current)
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "cast:rot:dd"
    assert agent.stats.counters["target.override"] == 1
    assert agent.stats.inference[-1]["history"][-1]["top"] == "depths"


@pytest.mark.asyncio
async def test_a_cut_that_cannot_work_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    big = card("big", "Grizzly Bears", "Creature", controller="p2", power=5, toughness=5)
    small = card("gg", "Goblin Guide", "Creature", controller="p2", power=2, toughness=2)
    bolt = card("b", "Lightning Bolt", "Instant", rules=BOLT)
    current = game(hand=[bolt], opponent_battlefield=[big, small], active=1)
    fixed_scores(monkeypatch, {"cast:b:big": 70, "cast:b:gg": 40, "pass": 18})
    agent = await started(LineAgent(library(depths={"Grizzly Bears": 0.5})), current)
    await agent.on_observation(current)
    options = [target("b", "big"), target("b", "gg"), PASS]
    assert (await agent.make_decision(decision("priority", options, current))).action_id == "cast:b:gg"
    alone = game(hand=[bolt], opponent_battlefield=[big], active=1)
    assert (await agent.make_decision(decision("priority", [target("b", "big"), PASS], alone))).action_id == "pass"
    assert agent.stats.counters["target.infeasibleSkipped"] == 1


def test_cut_feasibility() -> None:
    bolt = Card(card("b", "Lightning Bolt", "Instant", rules=BOLT))
    murder = Card(card("m", "Murder", "Instant", rules=DESTROY))
    swords = Card(card("s", "Swords", "Instant", rules=[{"effects": [{"kind": "exilePermanentAndControllerGainsPower"}]}]))
    lage = Card(card("ml", "Marit Lage", "Creature", controller="p2", power=20, toughness=20,
                     rules=[{"kind": "keywordAbility", "keyword": "indestructible"}]))
    bear = Card(card("gb", "Bear", "Creature", controller="p2", power=2, toughness=2))
    assert cut_feasible(bolt, bear) and not cut_feasible(bolt, lage)
    assert not cut_feasible(murder, lage) and cut_feasible(murder, bear)
    assert cut_feasible(swords, lage) and cut_feasible(None, lage)


@pytest.mark.asyncio
async def test_staged_targets_and_hand_discard_take_the_line_card() -> None:
    board = [card("gb", "Grizzly Bears", "Creature", controller="p2", power=2, toughness=2),
             card("dd", "Dark Depths", "Legendary Land", controller="p2")]
    source = card("rot", "Rain of Tears")
    current = game(hand=[source], opponent_battlefield=board, active=1,
                   opponent_hand=[card("st", "Thespian's Stage", "Land", controller="p2"),
                                  card("gb2", "Grizzly Bears", "Creature", controller="p2")])
    agent = await started(LineAgent(library(depths={"Dark Depths": 0.4, "Thespian's Stage": 0.3})), current)
    await agent.on_observation(current)
    staged = {"kind": "cardSelection", "decisionId": "castingTargets:rot:targetPermanent",
              "candidateCardInstanceIds": ["gb", "dd"], "minimum": 1, "maximum": 1}
    chosen = await agent.make_decision(decision("resolutionChoice", [], current, choice=staged))
    assert chosen.card_instance_ids == ["dd"]
    discard = {"kind": "cardSelection", "decisionId": "stack:1:discardedCard",
               "candidateCardInstanceIds": ["gb2", "st"], "minimum": 1, "maximum": 1}
    chosen = await agent.make_decision(decision("resolutionChoice", [], current, choice=discard))
    assert chosen.card_instance_ids == ["st"]
    assert agent.stats.counters["target.override.hand"] == 1


def test_module_constants_are_consistent() -> None:
    assert max(module.KEEP_TURNS) <= 6 and 0 < module.CARD_VALUE < module.REFERENCE_VOTE[0] + module.REFERENCE_VOTE[1] and module.SETUP > module.DEPLOY > 1
