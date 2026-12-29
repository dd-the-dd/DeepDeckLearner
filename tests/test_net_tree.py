"""Playbook v5 (`net_tree.py`): its settings, and what it may know of the opponent's deck."""

from __future__ import annotations

import asyncio
import copy
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game
from test_net_adversary import BEAR, ME, MOUNTAIN, THEM, WURM, Stub
from test_net_value import PASS, facing_the_wurm

from deepdeck_examples.effect_graph.petri_net import NetTooLarge, PetriNet, Transition
from deepdeck_examples.effect_graph.scenarios import PLAYS, Choice, Line
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.turn_tree import Partie
from deepdeck_examples.effect_graph.win_share import OutOfTime
from deepdeck_examples.local_batch import _tree_variant, number_copies, runner_key, seat_variant
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_playouts import PRIOR, trust
from deepdeck_examples.net_tree import (
    FULL,
    KEPT_NETS,
    KEPT_TRANSITIONS,
    LARGE,
    TurnTreeAgent,
    _settled,
    _Tried,
    cards_seen,
    deck_list,
    likely,
)
from deepdeck_examples.net_value import AT_HAND
from deepdeck_examples.programmatic import enable_net_planner
from deepdeck_learner.play_settings import TREE_VARIANTS, playbook_variant, with_playbook_suffix


class Quiet(Agent):
    async def make_decision(self, decision: Any) -> Any:
        raise AssertionError("not asked")


def cards(*names: str, owner: str = "") -> list[dict[str, Any]]:
    return [{"id": f"{owner}{i}", "name": n, "section": "main"} for i, n in enumerate(names)]


def shown(*names: str) -> dict[str, Any]:
    theirs = [{"owner": "you", "definition": {"name": n}} for n in names]
    return {"players": [{"id": "me", "hand": [{"owner": "me", "definition": {"name": "Ponder"}}]},
                        {"id": "you", "battlefield": theirs, "hand": [{"owner": "you", "definition": {"name": "Hidden card"}}]}]}


@pytest.mark.parametrize("variant", sorted(TREE_VARIANTS))
def test_each_setting_makes_its_agent(variant: str) -> None:
    assert playbook_variant(variant) == variant
    assert _tree_variant(seat_variant({"playbook": variant})) == variant
    agent = enable_net_planner(Quiet(), variant)
    assert isinstance(agent, TurnTreeAgent)
    assert variant == f"v5-{agent.knows}-{agent.full_ms / 1000:g}s"
    named = with_playbook_suffix("Pilot", variant)
    assert with_playbook_suffix(named, variant) == named


def test_discover_never_reads_the_list_at_the_table() -> None:
    agent = TurnTreeAgent(Quiet(), knows="discover")
    agent.face({"me": cards("Ponder"), "you": cards("Mountain", "Lightning Bolt")}, [])
    agent._learn(shown("Mountain"), "me")
    assert agent.decks == {} and agent.guess == [] and agent.planner.assumed == []


def test_known_takes_the_other_seat_s_list() -> None:
    agent = TurnTreeAgent(Quiet(), knows="known")
    agent.face({"me": cards("Ponder"), "you": cards("Mountain", "Mountain", "Lightning Bolt")}, [])
    agent._learn(shown(), "me")
    assert [(w, d.copies) for w, d in agent.guess] == [(1.0, Counter({"Mountain": 2, "Lightning Bolt": 1}))]


def test_the_guess_follows_the_cards_seen() -> None:
    red = deck_list("red", [{"name": "Mountain", "quantity": 20}, {"name": "Lightning Bolt", "quantity": 4}], counted=True)
    blue = deck_list("blue", [{"name": "Island", "quantity": 20}, {"name": "Lightning Bolt", "quantity": 4}], counted=True)
    seen = cards_seen(shown("Lightning Bolt", "Mountain"), "me")
    assert seen == Counter({"Lightning Bolt": 1, "Mountain": 1})  # (neither my hand nor a hidden card)
    first = likely(seen, [blue, red])[0]
    assert first[1] is red and first[0] > 0.95


def test_playouts_stop_only_on_a_clear_lead() -> None:
    assert _settled({"a": [0.5, 0.52] * 5, "b": [0.1, 0.12] * 5})
    assert not _settled({"a": [0.5, 0.52] * 5, "b": [0.1, 0.12]})
    assert not _settled({"a": [0.0, 1.0] * 5, "b": [0.1, 0.9] * 5})


def test_the_next_game_keeps_the_guess_and_the_net() -> None:
    red = deck_list("red", [{"name": "Mountain", "quantity": 60}], counted=True)
    agent = TurnTreeAgent(Quiet(), knows="discover")
    agent.face({}, [red])
    agent._learn(shown("Mountain"), "me")
    red.cards = [{"name": "Mountain"}]
    agent._learn(shown("Mountain"), "me")
    agent._learn(shown(), "me")
    assert [d.id for _, d in agent.guess] == ["red"]
    planner = agent.planner
    planner._set_deck(cards("Ponder", "Island"))
    deck = planner._deck
    planner._set_deck(cards("Island", "Ponder"))
    assert planner._deck is deck
    planner._set_deck(cards("Island", "Island"))
    assert planner._deck is not deck


@pytest.mark.parametrize(("playbook", "agents"), [("v5-known-10s", 2), ("v3.2", 2), ("v2", 1)])
def test_two_seats_of_one_net_agent_have_an_agent_each(playbook: str, agents: int) -> None:
    seats = [{"kind": "agent", "agentId": "a", "playbook": playbook} for _ in range(2)]
    number_copies(seats)
    number_copies(seats)
    assert len({runner_key(seat) for seat in seats}) == agents
    assert runner_key(seats[0]) == f"a#playbook-{playbook}"


@pytest.mark.parametrize(("size", "kept"), [(100, KEPT_NETS), (KEPT_TRANSITIONS, 1)])
def test_a_long_game_keeps_the_last_nets_only(size: int, kept: int) -> None:
    agent = TurnTreeAgent(Quiet())
    nets = [SimpleNamespace(transitions=range(size)) for _ in range(9)]
    for i, net in enumerate(nets):
        agent.planner._nets[frozenset({str(i)})] = (net, None)  # type: ignore[assignment]
        for tables in (agent.planner._andor, agent._attached, agent._searches, agent._trees):
            tables[id(net)] = (net, None)  # type: ignore[index]
    agent._at = (None, SimpleNamespace(net=nets[1]), {})  # type: ignore[assignment]
    agent._forget()
    left = [nets[1], *nets[-kept:]]
    assert [built[0] for built in agent.planner._nets.values()] == left
    assert set(agent._trees) == set(agent._searches) == set(agent.planner._andor) == {id(net) for net in left}


def test_the_nets_of_spells_to_answer_never_take_the_place_of_the_whole_one() -> None:
    agent = TurnTreeAgent(Quiet())
    whole, *small = nets = [SimpleNamespace(transitions=range(10)) for _ in range(8)]
    for i, net in enumerate(nets):
        agent.planner._nets[frozenset({str(i), *([AT_HAND] if i else [])})] = (net, None)  # type: ignore[assignment]
    agent._forget()
    assert [built[0] for built in agent.planner._nets.values()] == [whole, small[-1]]


@pytest.mark.parametrize(("size", "names"), [(LARGE, "abc"), (LARGE + 1, "ab"), (2 * LARGE + 1, "a")])
def test_a_net_too_large_is_made_with_fewer_guessed_cards(size: int, names: str, monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[str] = []

    def build(self: Any, deck: Any, mine: Any, seen: Any, depth: int, most: int | None = None) -> Any:
        made.append("".join(c["name"] for c in seen))
        n = size if len(made) == 1 else 1
        if most is not None and n > most:
            raise NetTooLarge(most)
        return SimpleNamespace(transitions=range(n)), None

    monkeypatch.setattr(AdversarialPlannerAgent, "_built", build)
    planner = TurnTreeAgent(Quiet()).planner
    seen = [{"name": n} for n in "abc"]
    planner._place = {id(c): i for i, c in enumerate(seen)}
    planner.assumed = [deck_list(n, [], counted=True) for n in "bc"]
    planner._built([], [], seen, 1)
    assert made[-1] == names and len(made) <= 2
    planner._built([], [], seen, 1)
    assert made[-1] == names and len(made) <= 3  # (what was too large is not tried again)


def test_a_net_of_the_cards_seen_has_a_limit_too(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[int, int | None]] = []

    def build(self: Any, deck: Any, mine: Any, seen: Any, depth: int, most: int | None = None) -> Any:
        asked.append((len(deck), most))
        if len(deck) > 1:
            raise NetTooLarge(most)
        return SimpleNamespace(transitions=range(1)), None

    monkeypatch.setattr(AdversarialPlannerAgent, "_built", build)
    planner = TurnTreeAgent(Quiet()).planner
    deck, seen = [{"name": "a"}, {"name": "b"}], [{"name": "c"}]
    with pytest.raises(NetTooLarge):
        planner._built(deck, [], [], 1)
    assert asked == [(2, FULL)]
    with pytest.raises(NetTooLarge):  # (it would only be larger with one card more)
        planner._built(deck, [], seen, 1)
    assert len(asked) == 1
    planner._built(deck[:1], [], seen, 1)  # the cards at hand
    assert asked[-1] == (1, FULL)


def test_a_net_stops_growing_at_its_most() -> None:
    net = PetriNet(["me", "opponent"])
    net.most = 2
    net.add(Transition("a", "cast"))
    net.add(Transition("b", "cast"))
    with pytest.raises(NetTooLarge):
        net.add(Transition("c", "cast"))
    assert len(net.transitions) == 2


def test_a_series_remembers_the_cards_of_the_earlier_games() -> None:
    red = deck_list("red", [{"name": "Mountain", "quantity": 20}, {"name": "Lightning Bolt", "quantity": 4}], counted=True)
    blue = deck_list("blue", [{"name": "Island", "quantity": 20}, {"name": "Lightning Bolt", "quantity": 4}], counted=True)
    for deck in (red, blue):
        deck.cards = [{"name": n} for n in deck.copies]
    agent = TurnTreeAgent(Quiet(), knows="discover")
    agent.face({}, [blue, red])
    agent._learn(shown("Mountain", "Mountain"), "me")
    agent.face({}, [blue, red], again=True)
    assert [d.id for _, d in agent.guess] == ["red"]  # (known before the first card of the next game)
    agent._learn(shown("Lightning Bolt"), "me")  # (both decks have it)
    assert [d.id for _, d in agent.guess] == ["red"]
    agent.face({}, [blue, red])  # (another opponent)
    assert agent.guess == [] and agent.planner.assumed == [] and agent._earlier == {}


def test_a_deck_the_library_does_not_have_is_known_by_the_cards_it_showed() -> None:
    agent = TurnTreeAgent(Quiet(), knows="discover")
    agent.face({}, [])
    agent._learn(shown("Swamp", "Reanimate"), "me")
    assert agent.planner.assumed == []  # (this game's cards are in the net already)
    agent.face({}, [], again=True)
    agent._learn(shown(), "me")
    deck, = agent.planner.assumed
    assert deck.partial and deck.copies == Counter({"Swamp": 1, "Reanimate": 1})
    assert agent.guess == []  # (its other cards are not known: no hand is dealt from these alone)


def test_a_known_list_is_the_same_deck_in_the_next_game() -> None:
    agent = TurnTreeAgent(Quiet(), knows="known")
    table = {"me": cards("Ponder"), "you": cards("Mountain")}
    agent.face(table, [])
    agent._learn(shown(), "me")
    agent.face(table, [], again=True)
    agent._learn(shown(), "me")
    assert [d.copies for d in agent.planner.assumed] == [Counter({"Mountain": 1})]


def test_a_draft_deck_of_forty_cards_is_guessed() -> None:
    draft = deck_list("draft", [{"name": "Swamp", "quantity": 17}, *({"name": f"Card {i}"} for i in range(23))], counted=True)
    draft.cards = [{"name": n} for n in draft.copies]
    agent = TurnTreeAgent(Quiet(), knows="discover")
    agent.face({}, [draft])
    agent._learn(shown("Swamp", "Card 1"), "me")
    assert [d.id for _, d in agent.guess] == ["draft"]


def tree_agent(stub: Stub, *deck: dict[str, Any], seconds: float = 2.0) -> TurnTreeAgent:
    agent = TurnTreeAgent(stub, seconds=seconds)
    mine = [{**c, "id": f"m{i}", "quantity": 1, "section": "main"} for i, c in enumerate(deck)]
    theirs = [{**WURM, "id": "t0", "quantity": 1, "section": "main"}]
    agent.face({ME: mine, THEM: theirs}, [])
    agent.use_deck(mine)
    return agent


def net_ready(agent: TurnTreeAgent, asked: Any) -> None:
    """Wait for the whole net of the position, however slow the machine: no smaller one stands in for it."""
    job = agent._asked(asked.game.raw, asked.player_id)
    assert job is None or agent.ahead.wait(job, 600)


def test_the_best_score_is_played_and_playbook_v2_is_not_asked() -> None:
    # dead on the swing back unless the 2/2 is cast; Playbook v2 (the stub: the first action) would pass
    stub = Stub()
    agent = tree_agent(stub, BEAR, MOUNTAIN)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    assert stub.calls == 0
    told = agent.last_decision_explanation or {}
    assert "Playbook v2" not in str(told["reason"]) and told["netPlan"]["model"] == "turn-tree-v5"


def test_a_slow_position_leaves_the_first_scores_and_the_next_one_is_played_out(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    agent._cost = 60.0  # (what one slow position measured)
    asked: list[int] = []
    explore = agent._explore
    monkeypatch.setattr(agent, "_explore", lambda *args: asked.append(1) or explore(*args))
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    assert asked and agent._cost < 60.0
    monkeypatch.setattr(agent, "_explore", lambda *args: None)
    agent._plan = None
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"


def test_a_setting_stops_the_playouts_once_little_is_at_stake_in_answering_a_spell(monkeypatch: pytest.MonkeyPatch) -> None:
    spell = {"id": "s1", "controller": THEM, "card": {"definition": WURM}}
    stopped = {}
    for points, stack in (("", [spell]), ("2", []), ("2", [spell])):
        monkeypatch.setenv("DEEPDECK_STOP_AT_STAKE", points)
        agent, asked = tree_agent(Stub(), BEAR, MOUNTAIN), facing_the_wurm(resolved=False)
        asked.game.raw["answered"] = stack
        assert asyncio.run(agent.make_decision(asked)).action_id == "cast"
        stopped[points, bool(stack)] = agent.value_counters["tree.clear"]
    assert stopped == {("", True): 0, ("2", False): 0, ("2", True): 1}  # (a main phase has all its time)


def test_a_stack_the_net_does_not_read_resolves() -> None:
    stub = Stub()
    agent = tree_agent(stub, BEAR, MOUNTAIN)
    asked = facing_the_wurm(resolved=False)
    asked.game.raw["stack"] = [{"id": "s1", "controller": THEM, "abilityKind": "triggeredAbility"}]
    assert asyncio.run(agent.make_decision(asked)).action_id == "pass" and stub.calls == 0
    # the same with a plan under way
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast" and agent._plan is not None
    assert asyncio.run(agent.make_decision(asked)).action_id == "pass" and stub.calls == 0 and agent._plan is None


def test_a_card_no_line_plays_is_scored_by_what_it_adds_in_play(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = Stub()
    agent = tree_agent(stub, BEAR, MOUNTAIN)
    monkeypatch.setattr(agent, "_weigh", lambda *args, **options: None)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
    assert stub.calls == 0 and agent.value_counters["score.unread"] == 1


def test_passing_keeps_the_cards_for_a_later_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    # the agent follows a pass to the end of its turn: its playouts must not play the card after combat
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    seen: list[tuple[bool, bool]] = []
    whole = Partie.avance

    def advance(game: Any) -> bool:
        first, game.arbre.trace = not game.bouts, []
        out = whole(game)
        if first:
            seen.append((game.tient, any(who == "me" for who, *_ in game.arbre.trace)))
        return out

    monkeypatch.setattr(Partie, "avance", advance)
    asyncio.run(agent.make_decision(facing_the_wurm(resolved=False)))
    kept = [played for keep, played in seen if keep]
    assert kept and not any(kept) and len(kept) < len(seen)


@pytest.mark.parametrize(("ahead", "played"), [(0.0, "land"), (0.1, "pass")])
def test_between_equal_scores_the_land_is_played(monkeypatch: pytest.MonkeyPatch, ahead: float, played: str) -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    land = {"id": "land", "kind": "playLand", "cardInstanceId": "h1", "label": "Play Mountain"}
    asked = facing_the_wurm(resolved=False, options=[PASS, land])
    me = asked.game.raw["players"][0]
    me.update({"battlefield": [], "hand": [{"instanceId": "h1", "definition": {**MOUNTAIN}}],
               "landPlaysRemaining": 1, "landsPlayedThisTurn": 0})
    monkeypatch.setattr(agent, "_explore", lambda tree, prior, *rest: {
        k: 0.2 + (ahead if k == "pass" else 0.0) for k in prior})
    assert asyncio.run(agent.make_decision(asked)).action_id == played


def test_a_plan_made_before_the_main_phase_does_not_choose_what_i_play() -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    asked = facing_the_wurm(resolved=False)
    asked.game.raw["step"] = "draw"
    asyncio.run(agent.make_decision(asked))
    agent.value_counters.clear()
    main = facing_the_wurm(resolved=False)
    assert asyncio.run(agent.make_decision(main)).action_id == "cast"
    assert agent.value_counters["planned"] == 1 and not agent.value_counters["premoved"]


def test_every_card_i_can_play_has_a_score_when_the_clock_reads_only_a_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    whole = agent._followed

    def only_pass(choice: Any, *rest: Any) -> Any:
        held = [li for li in choice.lines if not li.plays]
        return whole(replace(choice, lines=held, best=held[0], cut=True), *rest)

    monkeypatch.setattr(agent, "_followed", only_pass)
    monkeypatch.setattr(agent, "_explore", lambda *args: None)
    assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"


def with_a_land_and_a_bear() -> Any:
    """My main phase: a Mountain in play, another one and a Bear in hand, nobody else on the table."""
    land = {"id": "land", "kind": "playLand", "cardInstanceId": "h1", "label": "Play Mountain"}
    asked = facing_the_wurm(resolved=False, options=[PASS, land])
    me, them = asked.game.raw["players"]
    me.update({"life": 20, "battlefield": me["battlefield"][:1], "landPlaysRemaining": 1, "landsPlayedThisTurn": 0,
               "hand": [{"instanceId": "h1", "definition": {**MOUNTAIN}}, {"instanceId": "h2", "definition": {**BEAR}}]})
    them["battlefield"] = []
    return asked


def test_a_turn_is_worth_what_it_leaves_once_it_is_over() -> None:
    # the land is lost if it is not played: the net says so by itself, nothing is written about lands
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    asked = with_a_land_and_a_bear()
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree = agent._tree(seat, asked)
    root = seat.net.settle(seat.marking)
    landed = seat.net.settle(seat.net.fire(root, "play:me:Mountain"))
    assert tree.note(root, root, "me") == pytest.approx(tree.note(root, landed, "me"), abs=0.01)  # it may still be played
    assert tree.acquis(root, landed, "me") > tree.acquis(root, root, "me")
    assert tree.ferme(landed, "opponent") is landed  # not their turn


def test_the_land_then_the_creature_it_pays_for_is_one_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    monkeypatch.setattr(agent, "_explore", lambda *args: None)
    searched: list[Any] = []
    whole = agent._every_move
    monkeypatch.setattr(agent, "_every_move", lambda *args: searched.append(whole(*args)) or searched[-1])
    assert asyncio.run(agent.make_decision(with_a_land_and_a_bear())).action_id == "land"
    lines = {li.label: li.value for li in searched[0].lines}
    both = next(v for label, v in lines.items() if "plays Mountain" in label and "casts Bear" in label)
    assert both > max(v for label, v in lines.items() if "casts Bear" not in label)


def test_lucky_deals_do_not_undo_a_clear_difference() -> None:
    first = {"land": 0.3, "pass": 0.1}
    noisy = {"land": [0.9, -0.9, -0.3], "pass": [-0.5, 0.8, 0.0]}
    assert trust(noisy, first) > 10
    # a move ahead on every deal is believed at once, however much the deals themselves differ
    assert trust({"land": [-0.9, 0.0, 0.8], "pass": [-0.5, 0.41, 1.2]}, first) < 0.1
    assert trust({"land": [0.5], "pass": [0.1]}, first) == PRIOR


def test_a_dig_takes_the_card_that_does_best_over_the_next_turns() -> None:
    # dead on the swing back without a blocker: the 2/2 the Mountain pays for, not the 5/5 it does not
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    seen, taken = {"kind": "boundObjects", "binding": "looked"}, {"kind": "decisionResult", "decisionId": "taken"}
    dig = {"name": "Dig", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "lookAtTopCards", "bind": "looked", "count": {"kind": "integer", "value": 2}, "zone": {"kind": "library", "player": you}},
            {"kind": "chooseCards", "id": "taken", "from": seen, "count": {"kind": "integer", "value": 1}, "player": you},
            {"kind": "moveCards", "cards": taken, "to": {"kind": "hand", "player": you}},
            {"kind": "moveCards", "cards": {"kind": "setDifference", "left": seen, "right": taken},
             "to": {"kind": "library", "player": you, "position": "bottom"}}]}]}
    giant = {**WURM, "name": "Giant", "manaCost": "{9}{G}"}
    asked = facing_the_wurm(resolved=False)
    me = asked.game.raw["players"][0]
    me["hand"] = []
    me["library"] = [{"instanceId": i, "definition": {**c}} for i, c in (("w9", giant), ("b9", BEAR), ("m9", MOUNTAIN), ("m8", MOUNTAIN))]
    raw = {"id": "r", "kind": "resolutionChoice", "playerId": ME, "options": [], "sourceCard": {"instanceId": "d1", "definition": dig},
           "choice": {"kind": "cardSelection", "decisionId": "taken", "candidateCardInstanceIds": ["w9", "b9"], "minimum": 1, "maximum": 1}}
    agent = tree_agent(Stub(), dig, giant, BEAR, MOUNTAIN, MOUNTAIN, MOUNTAIN)
    asyncio.run(agent.make_decision(type(asked)("r", ME, raw, asked.game)))  # (its net is made)
    response = asyncio.run(agent.make_decision(type(asked)("r", ME, raw, asked.game)))
    assert agent.value_counters["dig.weighed"] == 2 and response.card_instance_ids == ["b9"]


@pytest.mark.parametrize("life,answer", [(20, "pay"), (2, "decline")])
def test_a_land_that_asks_for_life_enters_as_the_line_has_it(life: int, answer: str) -> None:
    # paid, it casts the 2/2 this turn; at two life the payment is the game
    me_ref = {"kind": "controllerOf", "object": {"kind": "self"}}
    vents = {**MOUNTAIN, "name": "Vents", "typeLine": "Land — Mountain", "rules": [*(MOUNTAIN.get("rules") or []), {
        "kind": "replacementEffect", "source": {"kind": "self"},
        "event": {"kind": "wouldEnterBattlefield", "object": {"kind": "self"}},
        "decisions": [{"kind": "chooseWhetherToPay", "id": "optionalLifePayment", "player": me_ref,
                       "cost": {"kind": "payLife", "amount": {"kind": "integer", "value": 2}}}],
        "replacement": [{"kind": "conditional", "then": [{"kind": "setEnteringState", "object": {"kind": "self"}, "tapped": True}],
                         "condition": {"kind": "not", "operand": {"kind": "costWasPaid", "decisionId": "optionalLifePayment"}}}]}]}
    land = {"id": "land", "kind": "playLand", "cardInstanceId": "h1", "label": "Play Vents"}
    asked = facing_the_wurm(resolved=False, options=[PASS, land])
    me, them = asked.game.raw["players"]
    them.update({"battlefield": [], "life": 20})
    me.update({"life": life, "battlefield": me["battlefield"][:1], "landPlaysRemaining": 1, "landsPlayedThisTurn": 0,
               "hand": [{"instanceId": "h1", "definition": vents}, {"instanceId": "h2", "definition": {**BEAR, "manaCost": "{1}{R}"}}]})
    agent = tree_agent(Stub(), {**BEAR, "manaCost": "{1}{R}"}, vents, MOUNTAIN, MOUNTAIN)
    asyncio.run(agent.make_decision(asked))
    played = asyncio.run(agent.make_decision(asked))
    assert played.action_id == "land"
    raw = {"id": "replacement:h1:optionalLifePayment", "kind": "replacementChoice", "playerId": ME, "options": [
        {"id": "pay", "kind": "payLife", "cardInstanceId": "h1", "label": "Pay 2 life"},
        {"id": "decline", "kind": "declinePayment", "cardInstanceId": "h1", "label": "Enter tapped"}]}
    assert asyncio.run(agent.make_decision(type(asked)(raw["id"], ME, raw, asked.game))).action_id == answer


class Table:
    """The Engine's side of a deferred decision: what each card offers, and what it was asked."""

    def __init__(self, offers: dict[str, dict[str, Any]]) -> None:
        self.offers = offers
        self.asked: list[tuple[str, Any]] = []

    async def __call__(self, proposal: dict[str, Any]) -> dict[str, Any]:
        assert proposal["proposal"] == "open", "nothing is listed"
        self.asked.append((proposal["cardInstanceId"], proposal.get("choices")))
        offered = self.offers.get(proposal["cardInstanceId"])
        return {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [PASSING, *([offered] if offered else [])],
                **({"openedCardInstanceId": proposal["cardInstanceId"]} if offered else {"refusal": "noLegalAction"})}


PASSING = {"id": "pass", "kind": "passPriority", "label": "Pass"}


def cast_of(name: str, **provenance: Any) -> Transition:
    return Transition(f"cast:me:{name}", "cast", "me", name, f"Cast {name}", inputs=[(f"hand:me:{name}", 1)],  # type: ignore[list-item]
                      provenance=provenance)


def held(*names: str, step: str = "precombatMain", cost: str = "{R}") -> Game:
    hand = [{"instanceId": n.lower(), "definition": {"name": n, "rules": [], "manaCost": cost}} for n in names]
    return Game({"step": step, "turnNumber": 3, "activePlayer": 0, "stack": [], "players": [{"id": "me", "hand": hand}]}, "me")


def deferred(game: Game, table: Table) -> Decision:
    return Decision("x", "me", {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [PASSING]}, game, table)


def spell(name: str) -> dict[str, Any]:
    return {"id": f"cast-{name}", "kind": "castSpell", "label": f"Cast {name}", "cardInstanceId": name.lower()}


def submitted(monkeypatch: pytest.MonkeyPatch, values: dict[str, float], table: Table, game: Game, *moves: Transition) -> str:
    """What is played when the lines (each a card to cast, or "pass") have these values and nothing is listed."""
    agent = TurnTreeAgent(Quiet())
    net = SimpleNamespace(transitions={t.id: t for t in moves}, kinds={})
    lines = [Line((Step(f"cast:me:{n}"),) if n != "pass" else (), {}, n, value=v, weighed=True) for n, v in values.items()]
    choice = Choice("me", lines, max(lines, key=Choice.rank))
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: choice)
    monkeypatch.setattr(agent, "_keep", lambda *a: None)
    monkeypatch.setattr(agent, "_said", lambda *a: "")
    monkeypatch.setattr(agent, "_scenarios", lambda *a: "")
    monkeypatch.setattr(agent.planner, "_action_for", lambda decision, net, steps: [
        a for a in decision.actions if a.label == net.transitions[steps[0].transition].label])
    seat = SimpleNamespace(net=net, marking={}, andor=None)
    response = asyncio.run(agent._decide(deferred(game, table), seat, None, None, None))  # type: ignore[arg-type]
    return str(response.action_id)


def test_the_best_line_s_card_is_the_only_one_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Table({"bolt": spell("Bolt"), "ponder": spell("Ponder")})
    values = {"Bolt": 0.3, "Ponder": 0.2, "pass": 0.1}
    assert submitted(monkeypatch, values, table, held("Bolt", "Ponder"), cast_of("Bolt"), cast_of("Ponder")) == "cast-Bolt"
    assert table.asked == [("bolt", None)]


def test_a_refused_move_leaves_its_place_to_the_next_and_the_last_is_a_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    values, moves = {"Bolt": 0.3, "Ponder": 0.2, "pass": 0.1}, (cast_of("Bolt"), cast_of("Ponder"))
    table = Table({"ponder": spell("Ponder")})
    assert submitted(monkeypatch, values, table, held("Bolt", "Ponder"), *moves) == "cast-Ponder"
    assert [card for card, _ in table.asked] == ["bolt", "ponder"]
    table = Table({})
    assert submitted(monkeypatch, values, table, held("Bolt", "Ponder"), *moves) == "pass"
    assert [card for card, _ in table.asked] == ["bolt", "ponder"]


def test_the_x_and_the_modes_of_the_net_are_stated(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Table({"command": spell("Command")})
    move = cast_of("Command", x=3, modes=["draw", "exile"])
    assert submitted(monkeypatch, {"Command": 0.3, "pass": 0.1}, table, held("Command", cost="{X}{C}{C}"), move) == "cast-Command"
    assert table.asked == [("command", {"decisions": {"xValue": 3}, "modes": ["draw", "exile"]})]


def test_submitting_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert TurnTreeAgent(Quiet()).submits
    monkeypatch.setenv("DEEPDECK_AGENT_PROPOSES", "0")
    assert not TurnTreeAgent(Quiet()).submits


def test_the_playouts_of_a_position_asked_again_still_count() -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN, seconds=3.0)
    counts = []
    for _ in range(2):
        assert asyncio.run(agent.make_decision(facing_the_wurm(resolved=False))).action_id == "cast"
        assert agent.tree is not None
        counts.append((agent.tree["playouts"], agent.tree["kept"]))
        agent._plan = agent._looked = None
    assert counts[0][1] == 0 and counts[1][1] > 0 and counts[1][0] >= counts[1][1]


def test_playouts_follow_the_moves_made_and_nothing_else() -> None:
    # a land then the Bear it pays for: once the land is there, those playouts are playouts of casting the Bear
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    asked = with_a_land_and_a_bear()
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree, root = agent._tree(seat, asked), seat.net.settle(seat.marking)
    e = tree.e
    lands = [x for x in tree.liste(e.seat("me"), root, "me", root) if x[1] == "play:me:Mountain"]
    landed = lands[0][3]
    bear = next(x for x in tree.liste(e.seat("me"), landed, "me", root) if "cast:me:Bear" in x[1])
    steps = (*lands[0][2], *bear[2])
    deals = agent._deals(asked, root)
    tree.compte(root)
    game = tree.suite(Line(steps, bear[3], ""), root, deals(0), 4)
    while game.avance():
        pass
    line = {"bear": tuple(bear[2])}
    for now, kept in ((landed, 1), ({**landed, "lifeLost:me": 1.0}, 0)):
        agent._tried = _Tried(seat.net, root, {"land": (steps, {0: (deals(0), replace_etapes(game))})})
        found = agent._followed_on(tree, now, line, deals)
        assert sum(map(len, found.values())) == kept
    agent._tried = _Tried(seat.net, root, {"land": (steps, {0: (deals(0), replace_etapes(game))})})
    assert not agent._followed_on(tree, landed, line, lambda n: ({"hand:opponent:Wurm": 1}, {})).get("bear")


def replace_etapes(game: Partie) -> Partie:
    """A copy of a playout, with its own list of positions."""
    out = copy.copy(game)
    out.etapes = list(game.etapes)
    return out


def test_a_playout_cut_by_the_clock_goes_on_where_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    asked = facing_the_wurm(resolved=False)
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree, root = agent._tree(seat, asked), dict(seat.marking)
    deal = agent._deals(asked, root)(0)
    line = Line((), root, "")
    tree.compte(root)
    whole = tree.suite(line, root, deal, 4)
    while whole.avance():
        pass
    cut = tree.suite(line, root, deal, 4)
    checks = tree.e.check
    left = [3]

    def check() -> None:
        left[0] -= 1
        if left[0] < 0:
            left[0] = 40
            raise OutOfTime
        checks()

    monkeypatch.setattr(tree.e, "check", check)
    tree.vus.clear()
    tree.coups.clear()
    stopped = 0
    for _ in range(200):
        try:
            if not cut.avance():
                break
        except OutOfTime:
            stopped += 1
    assert stopped and cut.finie and cut.valeurs() == whole.valeurs()


def test_moves_are_read_one_way_of_each_card_first_and_none_is_lost() -> None:
    agent = tree_agent(Stub(), BEAR, MOUNTAIN)
    asked = with_a_land_and_a_bear()
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree, root = agent._tree(seat, asked), seat.net.settle(seat.marking)
    mover = tree.e.seat("me").all_my_moves
    tree.compte(root)
    tree.vus.clear()
    tree.coups.clear()
    listed = {(x[1], str(x[2])) for x in tree.liste(tree.e.seat("me"), root, "me", root)}
    plain = {(steps[-1].transition, str(steps)) for steps, _ in mover.moves(root, greedy_only=True)
             if seat.net.transitions[steps[-1].transition].kind in PLAYS and steps[-1].transition not in seat.net.aimless}
    assert listed == plain and listed
