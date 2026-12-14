"""Matchup playbooks: compiler, cache key, overlays, blending and every plug point."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from deepdeck_agent import Card, Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.playbook import PlaybookLibrary, compile_playbook, is_stale, playbook_key
from deepdeck_examples.playbook.compiler import choice_table, tracked_stats
from deepdeck_examples.playbook.hand_model import HandModel
from deepdeck_examples.playbook.inference import DeckPosterior, deck_families
from deepdeck_examples.playbook.runtime import (
    OVERLAY_FILE,
    OVERLAY_SCHEMA,
    PlaybookAdvisor,
    validate_overlay,
)
from deepdeck_examples.playbook.sources import swap_report
from deepdeck_examples.strategic_graph import (
    WeightedDecisionGraph,
    card_tags,
    permanent_value,
)

# -- builders -------------------------------------------------------------------------------------


def card(instance_id: str, name: str, type_line: str, *, controller: str = "p1", mana_cost: str = "",
         power: int = 0, toughness: int = 0, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"instanceId": instance_id, "owner": controller, "controller": controller,
            "definition": {"id": name.casefold().replace(" ", "-"), "name": name, "typeLine": type_line,
                           "manaCost": mana_cost, "power": str(power), "toughness": str(toughness),
                           "rules": rules or []},
            "tapped": False, "counters": {}}


def player(pid: str, **zones: list[dict[str, Any]]) -> dict[str, Any]:
    base = {zone: [] for zone in ("hand", "battlefield", "library", "graveyard", "exile", "sideboard",
                                  "commandZone", "manaPool")}
    return {"id": pid, "life": 20, **base, **zones}


def game(*, hand: list[dict[str, Any]] | None = None, battlefield: list[dict[str, Any]] | None = None,
         graveyard: list[dict[str, Any]] | None = None, theirs: list[dict[str, Any]] | None = None,
         their_graveyard: list[dict[str, Any]] | None = None, stack: list[dict[str, Any]] | None = None,
         step: str = "precombatMain", active: int = 0) -> Game:
    return Game({"turnNumber": 3, "activePlayer": active, "startingPlayer": 0, "step": step,
                 "players": [player("p1", hand=hand or [], battlefield=battlefield or [], graveyard=graveyard or []),
                             player("p2", battlefield=theirs or [], graveyard=their_graveyard or [])],
                 "stack": stack or []}, "p1")


def line(identifier: str, groups: list[tuple[list[str], str, str]], *, score: float = 0.3, mana: int = 2,
         earliest: int = 2) -> dict[str, Any]:
    """A `lines.line_dict` entry: groups of (cards, phase, role)."""
    return {"id": identifier, "label": identifier, "score": score, "curve": [0, 0.2, 0.4, 0.5, 0.6, 0.7],
            "earliestTurn": earliest, "steps": [{"phase": "deploy", "committed": {"cards": 1, "mana": mana}}],
            "pieces": [{"role": role, "phase": phase, "land": role == "land",
                        "alternatives": [{"card": c, "copies": 4} for c in cards]} for cards, phase, role in groups],
            "someNewField": {"ignored": True}}


MY_MAIN = {"Forest": 20, "Bear": 4, "Ritual": 4, "Giant": 4, "Bolt": 4, "Filler": 24}
MY_LINES = [line("line-1", [(["Ritual"], "setup", "binner"), (["Giant"], "deploy", "threat")], score=0.4),
            line("line-2", [(["Bear"], "deploy", "threat")], score=0.2)]
MY_CARDS = [{"name": n, "typeLine": "Basic Land — Forest" if n == "Forest" else "Creature" if n in {"Bear", "Giant"}
             else "Instant", "rules": [], "isSideboard": False} for n in MY_MAIN]


def report(*, opponent_cards: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "onThePlay": True, "horizon": 6,
        "verdict": {"me": {"speed": 3, "consistency": 0.8, "interaction": {"share": 0.5},
                           "vulnerability": {"share": 0.2}},
                    "opponent": {"speed": 5, "consistency": 0.6, "interaction": {"share": 0.2},
                                 "vulnerability": {"share": 0.5}}},
        "plans": {"me": [], "opponent": [{"id": "line-1", "cards": ["Combo Piece", "Payoff"], "typicalTurn": 4}]},
        "cards": {"me": [{"card": "Giant", "drop4": 0.1, "drop6": 0.15, "cutValue": 0.0, "tone": "good"},
                         {"card": "Bolt", "drop4": 0.0, "drop6": 0.0, "cutValue": 0.08, "tone": "good",
                          "exchange": {"cards": 1.0, "mana": 2.0, "against": "x"}}],
                  "opponent": [{"card": "Combo Piece", "drop4": 0.3, "drop6": 0.35, "cutValue": 0.0},
                               {"card": "Payoff", "drop4": 0.05, "drop6": 0.1, "cutValue": 0.0},
                               {"card": "Vanilla", "drop4": 0.0, "drop6": 0.0, "cutValue": 0.0}]},
        "cuts": [{"side": "me", "card": "Bolt", "line": "line-1", "pieces": ["Combo Piece"], "effect": "damage",
                  "weight": 1.0, "inTime": True, "lineTurn": 4},
                 {"side": "opponent", "card": "Their Removal", "line": "line-1", "pieces": ["Giant"],
                  "effect": "destroy", "weight": 1.0}],
        "brandNewWinModelField": [1, 2, 3],
    }


def locked_report() -> dict[str, Any]:
    """`report()` with their lock line (`effect_graph.locks` through `verdict.me.locks`) and my outs."""
    base = report()
    lock_plan = {"id": "line-2", "label": "Blood Moon", "pieces": [
        {"role": "lock", "alternatives": [{"card": "Blood Moon"}, {"card": "Magus of the Moon"}]}]}
    base["plans"]["opponent"].append(lock_plan)
    base["verdict"]["me"]["locks"] = [{
        "line": "line-2", "label": "Blood Moon", "kind": "lock", "effects": ["nonbasic lands are Mountains"],
        "assembled": 0.4, "wins": 0.25, "outs": 0.375, "hurt": 0.8, "text": "...",
        "outLines": [{"id": "answer-1", "out": "answer", "card": "Otawara", "label": "Island + Otawara",
                      "pieces": [{"role": "answer", "alternatives": [{"card": "Otawara"}]}], "curve": [0.1, 0.35]},
                     {"id": "line-1", "out": "clock", "pieces": [{"alternatives": [{"card": "Giant"}]}],
                      "curve": [0.2, 0.5], "lethal": {"curve": [0.0, 0.3]}}]}]
    base["verdict"]["opponent"]["locks"] = []
    return base


def compiled(opponent: str | None = "opp-a", *, reports: dict[str, Any] | None = None,
             opponent_main: dict[str, int] | None = None, extra_cards: list[dict[str, Any]] | None = None
             ) -> dict[str, Any]:
    my_cards = MY_CARDS + (extra_cards or [])
    key = {"myDeck": "mine", "opponent": opponent, "rules": "r", "effectGraph": "e", "compiler": "c"}
    sides = {"play": {"lines": MY_LINES, "drops": {"Giant": [0.1, 0.12], "Ritual": [0.05, 0.06]}},
             "draw": {"lines": MY_LINES, "drops": {"Giant": [0.1, 0.12]}}}
    return compile_playbook(
        key=key, my_deck={"id": "mine", "name": "Mine", "main": MY_MAIN}, my_sides=sides, my_cards=my_cards,
        opponent=None if opponent is None else {"id": opponent, "name": opponent,
                                                "main": opponent_main or {"Combo Piece": 4, "Payoff": 4,
                                                                          "Vanilla": 4, "Swamp": 48}},
        opponent_cards=None if opponent is None else [],
        reports=None if opponent is None else (reports or {"play": report(), "draw": report()}),
        samples=40)


def library(*books: dict[str, Any], overlays: dict[str, Any] | None = None) -> PlaybookLibrary:
    return PlaybookLibrary.from_playbooks(books, overlays)


KNOWN_DECK = [{"name": n, "quantity": q} for n, q in MY_MAIN.items()]


async def started(lib: PlaybookLibrary, current: Game | None = None, **kwargs: Any) -> ForgeReferenceAgent:
    agent = ForgeReferenceAgent(playbook=lib, **kwargs)
    current = current or game()
    await agent.on_game_start(current, KNOWN_DECK)
    return agent


def reveal(agent: ForgeReferenceAgent, names: list[str]) -> None:
    state = agent._playbook_states["p1"]
    state.observe(game(their_graveyard=[card(f"r{i}", n, "Instant", controller="p2") for i, n in enumerate(names)]))


# -- compiler -----------------------------------------------------------------------------------


def test_compiler_builds_every_table_and_tolerates_new_fields() -> None:
    book = compiled()

    assert book["schema"] == "deepdeck-playbook/v1"
    # Faster than them and able to cut their lines: race and interact.
    assert book["weights"]["clock_pressure"] > 1 and book["weights"]["interaction"] > 1
    assert all(0.7 <= w <= 1.4 for w in book["weights"].values())
    assert book["cards"]["Giant"]["lineValue"] == pytest.approx(0.15)
    assert book["cards"]["Bolt"]["exchange"] == {"cards": 1.0, "mana": 2.0}
    assert set(book["targets"]) == {"Combo Piece", "Payoff"}  # Vanilla carries nothing
    assert book["targets"]["Combo Piece"]["lineTurn"] == 4
    assert book["cuts"]["Bolt"]["Combo Piece"]["ok"] is True
    assert book["roles"]["mine"]["Ritual"] == ["line_setup"]
    assert "must_protect" in book["roles"]["mine"]["Giant"] and "cut" in book["roles"]["mine"]["Bolt"]
    assert "must_answer" in book["roles"]["theirs"]["Combo Piece"]
    assert book["sequencing"]["play"][0]["exposure"] == 1.0  # their removal cuts the Giant line
    assert book["mulligan"]["play"]["baseline"]["7"] >= book["mulligan"]["play"]["baseline"]["5"]
    assert book["mulligan"]["cutValues"] == {"Bolt": 0.08}
    assert book["locks"] == [] and book["outs"] == [] and book["concession"] is None


def test_locks_and_outs_come_from_the_report() -> None:
    book = compiled(reports={"play": locked_report(), "draw": report()})

    assert book["locks"] == [{"seat": "play", "owner": "theirs", "line": "line-2", "label": "Blood Moon",
                              "kind": "lock", "effects": ["nonbasic lands are Mountains"],
                              "pieces": ["Blood Moon", "Magus of the Moon"], "assembled": 0.4, "wins": 0.25,
                              "outs": 0.375, "hurt": 0.8}]
    assert [(o["kind"], o["card"], o["cards"], o["p"]) for o in book["outs"]] == [
        ("answer", "Otawara", ["Otawara"], 0.35), ("clock", None, ["Giant"], 0.3)]
    assert "lock_piece" in book["roles"]["theirs"]["Magus of the Moon"]
    assert {s["id"] for s in book["stats"]} == {"opponent.family", "lines.progress", "opponent.linePieces"}


def test_generic_playbook_uses_my_lines_alone() -> None:
    book = compiled(None)

    assert book["opponent"] is None and book["weights"] == {} and book["targets"] == {}
    assert book["cards"]["Giant"]["lineValue"] == pytest.approx(0.12)
    assert {s["id"] for s in book["stats"]} == {"lines.progress"}


def test_report_swap_gives_the_other_decks_view() -> None:
    swapped = swap_report(report())

    assert swapped["verdict"]["me"]["speed"] == 5
    assert swapped["cards"]["me"][0]["card"] == "Combo Piece"
    assert [c["side"] for c in swapped["cuts"]] == ["opponent", "me"]
    assert swapped["onThePlay"] is False
    assert swapped["brandNewWinModelField"] == [1, 2, 3]


def test_cache_key_changes_with_rules_and_marks_playbooks_stale() -> None:
    cards = [{"name": "Bear", "typeLine": "Creature", "rules": []}]
    changed = [{"name": "Bear", "typeLine": "Creature", "rules": [{"kind": "new"}]}]
    key = playbook_key("mine", "opp", cards, cards)

    assert key == playbook_key("mine", "opp", cards, cards)
    assert key["rules"] != playbook_key("mine", "opp", cards, changed)["rules"]
    book = {"schema": "deepdeck-playbook/v1", "key": key}
    assert not is_stale(book, key)
    assert is_stale(book, playbook_key("mine", "opp", cards, changed))
    assert is_stale({**book, "key": {**key, "effectGraph": "old"}}, key)
    assert is_stale({**book, "schema": "old"}, key)


# -- the hand model ----------------------------------------------------------------------------------


def test_hand_model_values_lines_and_lands() -> None:
    table = compiled(None)["mulligan"]["play"]
    model = HandModel.from_json(table, True)

    good = model.value(["Forest", "Forest", "Ritual", "Giant", "Bear", "Filler", "Filler"])
    no_land = model.value(["Ritual", "Giant", "Bear", "Filler", "Filler", "Filler", "Filler"])

    assert good > no_land
    assert model.bottom(["Forest", "Forest", "Ritual", "Giant", "Bear", "Filler", "Filler"], 1).count("Filler") == 1


# -- blending ----------------------------------------------------------------------------------------


def test_posterior_groups_saved_copies_into_one_family() -> None:
    a = {"Combo Piece": 4, "Payoff": 4, "Swamp": 52}
    a2 = {"Combo Piece": 4, "Payoff": 3, "Swamp": 53}
    b = {"Island": 56, "Counter": 4}
    families = deck_families({"a": a, "a2": a2, "b": b})

    assert families["a"] == families["a2"] != families["b"]
    posterior = DeckPosterior({"a": a, "a2": a2, "b": b}, families=families)
    posterior.observe({"Combo Piece": 1})
    assert posterior.top_family() is not None and posterior.top_family()[0] == families["a"]


@pytest.mark.asyncio
async def test_generic_until_the_opponent_is_known_then_switch() -> None:
    a = compiled("opp-a")
    b = compiled("opp-b", opponent_main={"Island": 56, "Counter": 4},
                 reports={"play": {**report(), "cards": {"me": [], "opponent": [
                     {"card": "Counter", "drop4": 0.2, "drop6": 0.2}]}}})
    agent = await started(library(compiled(None), a, b))
    state = agent._playbook_states["p1"]

    assert state.view().confidence == 0.0 and state.view().threat == {}
    reveal(agent, ["Combo Piece", "Payoff"])
    view = state.view()
    assert view.confidence == 1.0 and view.top == "opp-a"
    assert view.threat["Combo Piece"] == pytest.approx(0.35)
    assert "Counter" not in view.threat


@pytest.mark.asyncio
async def test_blend_by_confidence_and_ignore_an_unknown_deck() -> None:
    a = compiled("opp-a", opponent_main={"Shared": 4, "Combo Piece": 4, "Swamp": 52})
    b = compiled("opp-b", opponent_main={"Shared": 4, "Island": 56})
    agent = await started(library(compiled(None), a, b))
    state = agent._playbook_states["p1"]

    reveal(agent, ["Shared"])
    view = state.view()
    assert 0 < view.confidence < 0.8
    assert 0 < view.threat["Combo Piece"] < 0.35  # blended toward the generic (no threat)
    reveal(agent, ["Shared", "Mystery 1", "Mystery 2", "Mystery 3"])
    assert state.view().confidence == 0.0  # most revealed cards are in no known list


# -- plug points ---------------------------------------------------------------------------------------


async def known_opponent(**kwargs: Any) -> ForgeReferenceAgent:
    agent = await started(library(compiled(None), compiled("opp-a")), **kwargs)
    reveal(agent, ["Combo Piece", "Payoff"])
    return agent


def removal_decision(source_rules: list[Any] | None = None) -> Decision:
    removal = card("removal", "Bolt", "Instant", rules=source_rules or [{"effects": [{"kind": "destroyPermanent"}]}])
    piece = card("piece", "Combo Piece", "Creature", controller="p2", power=1, toughness=1)
    big = card("big", "Vanilla", "Creature", controller="p2", power=5, toughness=5)
    options = [{"id": f"{t}-target", "kind": "castSpell", "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": t}}} for t in ("piece", "big")]
    return Decision("request", "p1", {"kind": "priority", "options": [*options, {"id": "pass", "kind": "passPriority"}]},
                    game(hand=[removal], theirs=[piece, big]))


@pytest.mark.asyncio
async def test_targets_go_to_the_line_piece_not_the_biggest_body() -> None:
    reference = await ForgeReferenceAgent().make_decision(removal_decision())
    agent = await known_opponent(playbook_diagnostics=True)
    chosen = await agent.make_decision(removal_decision())

    assert reference.action_id == "big-target"
    assert chosen.action_id == "piece-target"
    assert agent.playbook_stats is not None
    assert agent.playbook_stats.counters["override.priority.targets"] == 1
    assert agent.playbook_stats.trace[0]["stats"]["opponent.family"]["top"] == "opp-a"


@pytest.mark.asyncio
async def test_an_infeasible_cut_keeps_a_small_share_of_the_target_value() -> None:
    agent = await known_opponent()
    state = agent._playbook_states["p1"]
    view = state.view()
    view.cuts.setdefault("Bolt", {})["Vanilla"] = {"ok": False}
    current = game(theirs=[card("big", "Vanilla", "Creature", controller="p2", power=5, toughness=5)])
    advisor = PlaybookAdvisor(state, current)
    target = Card(card("big", "Vanilla", "Creature", controller="p2", power=5, toughness=5))

    assert advisor.target_value(target, Card(card("removal", "Bolt", "Instant"))) == pytest.approx(
        0.25 * permanent_value(target))
    assert advisor.target_value(target, None) is None  # no threat and no known source: reference value


@pytest.mark.asyncio
async def test_staged_targets_follow_the_playbook() -> None:
    agent = await known_opponent()
    piece = card("piece", "Combo Piece", "Creature", controller="p2", power=1, toughness=1)
    big = card("big", "Vanilla", "Creature", controller="p2", power=5, toughness=5, mana_cost="{5}")
    choice = Decision("resolution:1", "p1", {
        "kind": "resolutionChoice",
        "choice": {"kind": "cardSelection", "decisionId": "castingTargets:removal:target",
                   "candidateCardInstanceIds": ["big", "piece"], "minimum": 1, "maximum": 1},
        "options": [{"id": "resolve", "kind": "resolveChoice"}]},
        game(hand=[card("removal", "Bolt", "Instant")], theirs=[big, piece]))

    result = await agent.make_decision(choice)

    assert result.card_instance_ids == ["piece"]


@pytest.mark.asyncio
async def test_sequencing_sets_up_before_deploying_and_values_line_cards() -> None:
    agent = await started(library(compiled(None)))
    state = agent._playbook_states["p1"]
    ritual = card("ritual", "Ritual", "Sorcery", mana_cost="{B}")
    giant = card("giant", "Giant", "Creature", mana_cost="{B}", power=4, toughness=4)
    current = game(hand=[ritual, giant])
    choice = Decision("request", "p1", {"kind": "priority", "options": [
        {"id": "ritual", "kind": "castSpell", "cardInstanceId": "ritual"},
        {"id": "giant", "kind": "castSpell", "cardInstanceId": "giant"}]}, current)
    advisor = PlaybookAdvisor(state, current)
    graph = WeightedDecisionGraph(agent._policy_for(choice), advisor)

    setup = graph.score_priority(choice, choice.actions[0])
    early = graph.score_priority(choice, choice.actions[1])

    assert any(c.reason.startswith("Playbook: Ritual sets up") for c in setup.contributions)
    assert any("before casting Giant" in c.reason for c in early.contributions)
    assert not any(c.reason.startswith("Playbook: Giant carries") for c in early.contributions)
    reference = WeightedDecisionGraph(agent._base_policy_for(choice))
    gap = reference.score_priority(choice, choice.actions[1]).total - reference.score_priority(
        choice, choice.actions[0]).total
    # Ritual: setup +35 and its line value +18 (0.06 x 300); Giant: early deploy -20, no priority.
    assert early.total - setup.total == pytest.approx(gap - 73, abs=1e-6)


@pytest.mark.asyncio
async def test_roles_and_weights_reach_the_strategy_policy() -> None:
    agent = await known_opponent()
    request = Decision("request", "p1", {"kind": "priority", "options": []}, game())
    policy = agent._policy_for(request)
    base = agent._base_policy_for(request)

    assert "must_answer" in card_tags(Card(card("x", "Combo Piece", "Creature", controller="p2")), policy.patterns)
    assert "line_setup" in card_tags(Card(card("y", "Ritual", "Sorcery")), policy.patterns)
    assert "must_answer" not in card_tags(Card(card("x", "Combo Piece", "Creature")), base.patterns)
    assert policy.weight("interaction") > base.weight("interaction")


def mulligan(hand: list[dict[str, Any]], *, taken: int = 0) -> Decision:
    options = [{"id": "keep", "kind": "keepHand"}, {"id": "mull", "kind": "takeMulligan"}]
    return Decision(f"mulligan:p1:{taken}", "p1", {"kind": "mulligan", "options": options}, game(hand=hand))


@pytest.mark.asyncio
async def test_mulligan_votes_only_with_a_clear_margin_and_counts_the_lost_card() -> None:
    agent = await started(library(compiled(None)), playbook_diagnostics=True)
    state = agent._playbook_states["p1"]
    state.new_game(game())
    advisor = PlaybookAdvisor(state, game())
    lands = [card(f"f{i}", "Forest", "Basic Land — Forest") for i in range(3)]
    fillers = [card(f"x{i}", "Filler", "Instant", mana_cost="{5}") for i in range(4)]
    good = [*lands[:2], card("r", "Ritual", "Sorcery", mana_cost="{G}"),
            card("g", "Giant", "Creature", mana_cost="{1}{G}"), card("b", "Bear", "Creature", mana_cost="{1}{G}"),
            *fillers[:2]]
    bad = [*fillers, card("y1", "Filler", "Instant"), card("y2", "Filler", "Instant"), lands[0]]

    keep = advisor.mulligan_delta([c["definition"]["name"] for c in good], 0)
    drop = advisor.mulligan_delta([c["definition"]["name"] for c in bad], 0)

    assert keep is not None and drop is not None
    assert keep["delta"] > drop["delta"]
    assert keep["delta"] == pytest.approx(keep["keep"] + 0.12 - keep["next"], abs=1e-3)
    assert advisor.mulligan_delta(["Forest"] * 7, 2) is None  # only the first two decisions
    assert (await agent.make_decision(mulligan(bad))).action_id == "mull"


@pytest.mark.asyncio
async def test_bottom_keeps_the_line_pieces() -> None:
    agent = await started(library(compiled(None)))
    hand = [card("f1", "Forest", "Basic Land — Forest"), card("f2", "Forest", "Basic Land — Forest"),
            card("r", "Ritual", "Sorcery", mana_cost="{G}"), card("g", "Giant", "Creature", mana_cost="{6}{G}"),
            card("b", "Bear", "Creature", mana_cost="{1}{G}"), card("x1", "Filler", "Instant", mana_cost="{1}"),
            card("x2", "Filler", "Instant", mana_cost="{1}")]
    choice = Decision("bottom:p1:1", "p1", {"kind": "mulliganBottom", "options": [
        {"id": f"bottom-{c['instanceId']}", "kind": "bottomCard", "cardInstanceId": c["instanceId"]} for c in hand]},
        game(hand=hand))

    result = await agent.make_decision(choice)

    assert result.action_id in {"bottom-x1", "bottom-x2"}


# -- obvious choices --------------------------------------------------------------------------------

WINDING_WAY_RULES = [{"kind": "spellAbility", "effects": [
    {"id": "resolutionCardType", "kind": "chooseOption", "options": ["Creature", "Land"]},
    {"id": "topCards", "kind": "bind", "value": {"kind": "libraryTopCards", "count": {"kind": "integer", "value": 4}}},
    {"kind": "moveCards", "to": {"kind": "hand"},
     "cards": {"kind": "filterObjects", "objects": {"kind": "boundObjects", "binding": "topCards"},
               "where": {"kind": "chosenCardType", "decisionId": "resolutionCardType"}}}]}]


def winding_way_library(lands: int, creatures: int) -> PlaybookLibrary:
    main = {"Forest": lands, "Elf": creatures, "Winding Way": 4, "Spell": 60 - lands - creatures - 4}
    cards = [{"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []},
             {"name": "Elf", "typeLine": "Creature — Elf", "rules": []},
             {"name": "Spell", "typeLine": "Instant", "rules": []},
             {"name": "Winding Way", "typeLine": "Sorcery", "rules": WINDING_WAY_RULES}]
    book = compile_playbook(key={"myDeck": "ww"}, my_deck={"id": "ww", "main": main},
                            my_sides={"play": {"lines": []}}, my_cards=cards, samples=10)
    return PlaybookLibrary.from_playbooks([book])


def option_decision() -> Decision:
    spell = card("ww", "Winding Way", "Sorcery", rules=WINDING_WAY_RULES)
    options = [{"id": f"choose-{o}", "kind": "chooseResolution", "label": f"Choose {o}",
                "decisions": {"chooseOption:stack-1:12": [o]}} for o in ("Creature", "Land")]
    return Decision("resolution:9", "p1", {
        "kind": "resolutionChoice",
        "choice": {"kind": "optionSelection", "decisionId": "chooseOption:stack-1:12", "options": ["Creature", "Land"]},
        "options": options}, game(stack=[{"id": "stack-1", "controller": "p1", "card": spell}]))


def test_choice_table_reads_winding_way_from_the_ir() -> None:
    table = choice_table([{"name": "Winding Way", "rules": WINDING_WAY_RULES}])

    assert table == {"Winding Way": {"decision": "resolutionCardType", "kind": "cardTypeToHand",
                                     "options": ["Creature", "Land"], "count": 4}}
    assert tracked_stats(choices=table, sequencing_lines=False, targets=False, matchup=False)[0]["id"] == \
        "library.composition"


def test_choice_table_skips_bindings_whose_value_is_not_a_mapping() -> None:
    # A binding's value is any IR expression: a bare integer or boolean, and a move of a bare value.
    rules = [{"kind": "spellAbility", "effects": [
        {"kind": "bind", "id": "n", "value": 3}, {"kind": "bind", "id": "flag", "value": True},
        {"kind": "chooseOption", "id": "pick", "options": ["Creature", "Land"]},
        {"kind": "moveCards", "cards": True, "to": {"kind": "hand"}}]}]

    assert choice_table([{"name": "Odd Card", "rules": rules}]) == {}


async def ww_agent(lands: int, creatures: int) -> ForgeReferenceAgent:
    lib = winding_way_library(lands, creatures)
    main = lib.decks["ww"].main
    agent = ForgeReferenceAgent(playbook=lib, playbook_diagnostics=True)
    await agent.on_game_start(game(), [{"name": n, "quantity": q} for n, q in main.items()])
    await agent.on_observation(option_decision().game)
    return agent


@pytest.mark.asyncio
async def test_winding_way_names_land_in_a_land_deck() -> None:
    agent = await ww_agent(40, 1)
    reference = await ForgeReferenceAgent().make_decision(option_decision())

    result = await agent.make_decision(option_decision())

    assert reference.action_id == "choose-Creature"  # the reference takes the first option
    assert result.action_id == "choose-Land"
    stats = agent._playbook_states["p1"].stats
    assert stats.library["Land"] == 40 and stats.library_size == 59  # one Winding Way is on the stack
    assert agent.playbook_stats is not None and agent.playbook_stats.counters["override.choices"] == 1
    assert agent.last_decision_explanation is not None
    assert agent.last_decision_explanation["expectedCards"]["Land"] == pytest.approx(4 * 40 / 59, abs=1e-3)


@pytest.mark.asyncio
async def test_winding_way_in_a_balanced_deck_is_left_to_the_reference() -> None:
    agent = await ww_agent(20, 20)

    result = await agent.make_decision(option_decision())

    assert result.action_id == "choose-Creature"
    assert agent.playbook_stats is not None and not agent.playbook_stats.counters["override.choices"]


# -- overlays, loading and the reference without a playbook -------------------------------------------------


def test_overlays_survive_recompiling(tmp_path: Path) -> None:
    (tmp_path / "mine__opp-a.json").write_text(json.dumps(compiled("opp-a")), "utf-8")
    (tmp_path / "mine__generic.json").write_text(json.dumps(compiled(None)), "utf-8")
    overlay = {"schema": OVERLAY_SCHEMA, "entries": {
        "opp-a": validate_overlay({"targets": {"Payoff": {"threat": 0.9}}, "weights": {"interaction": 1.3}}),
        "*": validate_overlay({"levers": {"mulligan": False}})}}
    (tmp_path / OVERLAY_FILE).write_text(json.dumps(overlay), "utf-8")

    first = PlaybookLibrary.load(tmp_path)
    (tmp_path / "mine__opp-a.json").write_text(json.dumps(compiled("opp-a")), "utf-8")  # recompiled
    second = PlaybookLibrary.load(tmp_path)

    for lib in (first, second):
        book = lib.decks["mine"].opponents["opp-a"]
        assert book["targets"]["Payoff"]["threat"] == 0.9
        assert book["targets"]["Combo Piece"]["threat"] == pytest.approx(0.35)
        assert book["weights"]["interaction"] == 1.3
        assert book["levers"] == {"mulligan": False}
    with pytest.raises(ValueError):
        validate_overlay({"weights": {"interaction": 5}})
    with pytest.raises(ValueError):
        validate_overlay({"levers": {"teleport": True}})


@pytest.mark.asyncio
async def test_a_lever_switched_off_by_an_overlay_stays_silent() -> None:
    lib = library(compiled(None), overlays={"*": {"levers": {"mulligan": False}}})
    agent = await started(lib)
    advisor = PlaybookAdvisor(agent._playbook_states["p1"], game())

    assert advisor.mulligan_delta(["Forest"] * 3 + ["Giant", "Ritual", "Bear", "Filler"], 0) is None


@pytest.mark.asyncio
async def test_an_unknown_deck_plays_the_plain_reference() -> None:
    agent = ForgeReferenceAgent(playbook=library(compiled(None)))
    await agent.on_game_start(game(), [{"name": "Island", "quantity": 60}])

    assert agent._playbook_states == {}
    assert agent.playbook_stats is not None and agent.playbook_stats.counters["games.withoutPlaybook"] == 1
    assert (await agent.make_decision(removal_decision())).action_id == "big-target"


def test_missing_directory_loads_an_empty_library(tmp_path: Path) -> None:
    assert PlaybookLibrary.load(tmp_path / "nothing").decks == {}
