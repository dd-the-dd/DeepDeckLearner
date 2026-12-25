"""Playbook v5 (`net_tree.py`): its settings, and what it may know of the opponent's deck."""

from __future__ import annotations

import asyncio
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import NetTooLarge, PetriNet, Transition
from deepdeck_examples.effect_graph.scenarios import Choice, Line
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare
from deepdeck_examples.local_batch import _tree_variant, number_copies, runner_key, seat_variant
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_tree import (
    KEPT_NETS,
    KEPT_TRANSITIONS,
    LARGE,
    TurnTreeAgent,
    _settled,
    cards_seen,
    deck_list,
    likely,
)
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


def test_playouts_stop_once_each_move_is_behind_or_level() -> None:
    assert _settled({"a": [0.5, 0.52] * 5, "b": [0.1, 0.12] * 5})
    assert not _settled({"a": [0.5, 0.52] * 5, "b": [0.1, 0.12]})
    assert not _settled({"a": [0.0, 1.0] * 5, "b": [0.1, 0.9] * 5})
    assert _settled({"a": [0.0, 1.0] * 5, "b": [0.005, 0.995] * 5})  # (the same on each deal)
    assert not _settled({"a": [0.0, 1.0] * 5, "b": [1.0, 0.0] * 5})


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


def test_a_net_stops_growing_at_its_most() -> None:
    net = PetriNet(["me", "opponent"])
    net.most = 2
    net.add(Transition("a", "cast"))
    net.add(Transition("b", "cast"))
    with pytest.raises(NetTooLarge):
        net.add(Transition("c", "cast"))
    assert len(net.transitions) == 2


def small_tree() -> tuple[TurnTree, dict[str, float]]:
    """My second main phase, with a land and a creature in hand; the land pays for the creature."""
    swamp = {"name": "Bog", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
    bear = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{B}", "power": "2", "toughness": "2", "rules": []}
    net = build_petri_net([bear] * 10 + [swamp] * 10, [bear] * 10 + [swamp] * 10)
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [bear, swamp], [bear, swamp])
    tree.combats, tree.trace = 0, []
    root = initial_marking(net, active="me", step="main2", life=20)
    root.update({"hand:me": 2, "hand:me:Bog": 1, "hand:me:Bear": 1})
    return tree, root


DEAL: Any = (Counter(), {"me": ["Bog"] * 5, "opponent": ["Bog"] * 5})


@pytest.mark.parametrize("step,empty,plays", [("main2", True, False), ("main1", True, True), ("main2", False, True)])
def test_passing_is_not_credited_with_the_land_it_leaves_in_hand(step: str, empty: bool, plays: bool) -> None:
    """After main 1 the second main phase is still to come; with my spell on the stack the step goes on."""
    tree, root = small_tree()
    root = {**initial_marking(tree.net, active="me", step=step, life=20), **{p: v for p, v in root.items() if p.startswith("hand:")}}
    tree.suite(SimpleNamespace(steps=[]), root, DEAL, 1, empty)
    assert ("play:me:Bog" in [move for side, move, _ in tree.trace if side == "me"]) is plays


def test_after_a_land_the_rest_of_the_turn_is_chosen_again(monkeypatch: pytest.MonkeyPatch) -> None:
    tree, root = small_tree()
    left: list[dict[str, float]] = []
    monkeypatch.setattr(tree, "tours", lambda m, *_: (left.append(m), (0.0, 0))[1])
    land = [Step("play:me:Bog")]
    cast = next(t.id for t in tree.net.transitions.values() if t.kind == "cast" and t.side == "me" and t.card == "Bear")
    mana = next(t.id for t in tree.net.transitions.values() if t.kind == "mana" and t.side == "me" and t.card == "Bog")
    tree.suite(SimpleNamespace(steps=[*land, Step(mana), Step(cast)]), root, DEAL, 1)
    assert left[0]["bf:me:Bog"] == 1 and left[0]["hand:me:Bear"] == 1


class Second(Agent):
    """Playbook v2's place: what it is asked, and the last option it is given."""

    def __init__(self) -> None:
        self.asked: list[list[str]] = []

    async def make_decision(self, decision: Any) -> Any:
        self.asked.append([a.id for a in decision.actions])
        return decision.choose(next(a for a in decision.actions if a.id in ("strange", "land2", "pass")))


def decided(monkeypatch: pytest.MonkeyPatch, values: dict[str, float], options: list[str], step: str = "precombatMain",
            ways: int = 1) -> tuple[str, list[list[str]]]:
    """The action played when the lines have these values, and what Playbook v2 was asked."""
    second = Second()
    agent = TurnTreeAgent(second)
    lines = [Line((name,), {}, name, value=value, weighed=True) for name, value in values.items()]  # type: ignore[arg-type]
    choice = Choice("me", lines, max(lines, key=Choice.rank))
    raw = [{"id": o, "kind": "passPriority" if o == "pass" else "castSpell", "label": o, "playerId": "me"} for o in options]
    asked = Decision("x", "me", {"id": "x", "kind": "priority", "playerId": "me", "options": raw}, Game({"step": step, "players": []}, "me"))
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: choice)
    monkeypatch.setattr(agent, "_acts", lambda net, line: line.label != "pass")
    monkeypatch.setattr(agent, "_starts", lambda net, line, decision, action: action.id.startswith(line.label))
    monkeypatch.setattr(agent, "_keep", lambda *a: None)
    monkeypatch.setattr(agent, "_remaining", lambda: 1.0)
    monkeypatch.setattr(agent.planner, "_action_for", lambda decision, net, steps: [
        a for a in decision.actions if a.id.startswith(steps[0])][:ways])
    response = asyncio.run(agent._decide(asked, SimpleNamespace(net=None), None, None, None))  # type: ignore[arg-type]
    return response.action_id, second.asked


def test_the_best_line_is_played_without_asking_playbook_v2(monkeypatch: pytest.MonkeyPatch) -> None:
    assert decided(monkeypatch, {"land": 0.101, "pass": 0.1}, ["pass", "land", "strange"]) == ("land", [])
    assert decided(monkeypatch, {"land": 0.1, "pass": 0.2}, ["pass", "land"]) == ("pass", [])


def test_playbook_v2_says_how_to_play_the_move_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    played, asked = decided(monkeypatch, {"land": 0.3, "pass": 0.1}, ["pass", "land1", "land2", "strange"], ways=2)
    assert (played, asked) == ("land2", [["land1", "land2"]])


def test_a_card_no_line_reads_is_asked_about_when_the_best_line_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    played, asked = decided(monkeypatch, {"land": 0.1, "pass": 0.2}, ["pass", "land", "strange"])
    assert (played, asked) == ("strange", [["strange", "pass"]])


def test_a_move_nearly_level_with_passing_waits_for_a_main_phase(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {"land": 0.11, "pass": 0.1}
    assert decided(monkeypatch, values, ["pass", "land"], step="upkeep")[0] == "pass"
    assert decided(monkeypatch, values, ["pass", "land"])[0] == "land"


@pytest.mark.parametrize("hidden,counter,limits,plays", [
    (0, 0.0, frozenset(), "short"), (2, 0.0, frozenset(), None), (0, 0.3, frozenset(), "land"), (0, 0.0, frozenset({"blocks"}), None)])
def test_the_shortest_winning_line_is_played_at_once(hidden: int, counter: float, limits: frozenset[str], plays: str | None,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    agent = TurnTreeAgent(Second())
    net = SimpleNamespace(transitions={"spell": Transition("spell", "cast"), "attack": Transition("attack", "attack")})
    won = {"value": 1.0, "weighed": True, "sure": True, "taken": 1.0}
    lines = [Line((Step("spell"), Step("attack", 3)), {}, "long", plays=1, **won),  # type: ignore[arg-type]
             Line((Step("spell"), Step("attack")), {}, "short", plays=1, **won),  # type: ignore[arg-type]
             Line((Step("attack"), Step("attack"), Step("attack"), Step("attack")), {}, "land", plays=2, **won),  # type: ignore[arg-type]
             Line((Step("attack"),), {}, "later", value=1.0, weighed=True, sure=True, taken=0.5)]
    tree = SimpleNamespace(melange=lambda marking, deal: (marking, {}), risque=lambda side, marking, t: counter)
    monkeypatch.setattr(agent, "_tree", lambda *a: tree)
    monkeypatch.setattr(agent, "_deals", lambda *a: lambda n: None)
    monkeypatch.setattr(agent, "_acts", lambda net, line: False)
    found = agent._winning(Choice("me", lines, lines[0], limits=limits), None, SimpleNamespace(net=net),  # type: ignore[arg-type]
                           {"hand:opponent": hidden})
    assert (found.label if found is not None else None) == plays


def test_an_ability_on_the_stack_resolves_before_it_is_used_again() -> None:
    """A free ability (Nomads en-Kor's) was used hundreds of times with none of them resolving."""
    second = Second()
    agent = TurnTreeAgent(second)
    options = [{"id": "land2", "kind": "activateAbility", "cardInstanceId": "nomads", "playerId": "me"},
               {"id": "pass", "kind": "passPriority", "playerId": "me"}]
    waiting = {"id": "s1", "controller": "me", "abilityKind": "activatedAbility", "card": {"instanceId": "nomads"}}

    def ask(*stack: dict[str, Any]) -> str:
        raw = {"step": "precombatMain", "turnNumber": 3, "players": [], "stack": list(stack)}
        asked = Decision("x", "me", {"id": "x", "kind": "priority", "playerId": "me", "options": options}, Game(raw, "me"))
        return str(asyncio.run(agent._priority(asked)).action_id)

    assert ask(waiting) == "pass" and second.asked == []
    answer = {"id": "s2", "controller": "you", "abilityKind": "activatedAbility", "card": {"instanceId": "theirs"}}
    assert ask(waiting, answer) == "land2"  # (they answered it: it may be used again)


def test_playbook_v2_uses_an_unread_ability_once_a_turn() -> None:
    agent = TurnTreeAgent(Second())
    options = [{"id": "land2", "kind": "activateAbility", "cardInstanceId": "nomads", "playerId": "me"},
               {"id": "pass", "kind": "passPriority", "playerId": "me"}]

    def ask(turn: int) -> Any:
        asked = Decision("x", "me", {"id": "x", "kind": "priority", "playerId": "me", "options": options},
                         Game({"turnNumber": turn, "players": []}, "me"))
        return asyncio.run(agent._about(asked, [a for a in asked.actions if a.id != "pass"]))

    assert [ask(3) is not None, ask(3) is not None, ask(4) is not None] == [True, False, True]


class Table:
    """The Engine's side of a deferred decision: what each card offers, and what it was asked."""

    def __init__(self, offers: dict[str, dict[str, Any]], everything: list[dict[str, Any]] | None = None) -> None:
        self.offers, self.everything, self.asked = offers, everything or [], []

    async def __call__(self, proposal: dict[str, Any]) -> dict[str, Any]:
        self.asked.append(proposal.get("cardInstanceId") or proposal["proposal"])
        passing = {"id": "pass", "kind": "passPriority", "label": "Pass"}
        if proposal["proposal"] == "all":
            return {"id": "x", "kind": "priority", "options": [passing, *self.everything]}
        offered = self.offers.get(proposal["cardInstanceId"])
        return {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [passing, *([offered] if offered else [])],
                **({"openedCardInstanceId": proposal["cardInstanceId"]} if offered else {"refusal": "noLegalAction"})}


def cast_of(name: str) -> Transition:
    return Transition(f"cast:me:{name}", "cast", "me", name, f"Cast {name}", inputs=[(f"hand:me:{name}", 1)])  # type: ignore[list-item]


def held(*cards: tuple[str, str], step: str = "precombatMain", stack: tuple[Any, ...] = (), rules: tuple[Any, ...] = ()) -> Game:
    hand = [{"instanceId": i, "definition": {"name": n, "rules": list(rules)}} for i, n in cards]
    return Game({"step": step, "turnNumber": 3, "activePlayer": 0, "stack": list(stack), "players": [{"id": "me", "hand": hand}]}, "me")


def deferred(game: Game, table: Table) -> Decision:
    raw = {"id": "x", "kind": "priority", "optionsDeferred": True, "options": [{"id": "pass", "kind": "passPriority", "label": "Pass"}]}
    return Decision("x", "me", raw, game, table)


def proposed(monkeypatch: pytest.MonkeyPatch, values: dict[str, float], table: Table, *cards: str) -> str:
    """What is played when the lines (each a card to cast, or "pass") have these values and nothing is listed."""
    agent = TurnTreeAgent(Second())
    net = SimpleNamespace(transitions={f"cast:me:{n}": cast_of(n) for n in values if n != "pass"}, kinds={})
    lines = [Line((Step(f"cast:me:{n}"),) if n != "pass" else (), {}, n, value=v, weighed=True) for n, v in values.items()]
    choice = Choice("me", lines, max(lines, key=Choice.rank))
    monkeypatch.setattr(agent, "_weigh", lambda *a, **k: choice)
    monkeypatch.setattr(agent, "_keep", lambda *a: None)
    monkeypatch.setattr(agent, "_remaining", lambda: 1.0)
    monkeypatch.setattr(agent.planner, "_action_for", lambda decision, net, steps: [
        a for a in decision.actions if a.label == net.transitions[steps[0].transition].label])
    asked = deferred(held(*((c.lower(), c) for c in cards)), table)
    response = asyncio.run(agent._decide(asked, SimpleNamespace(net=net), None, None, None))  # type: ignore[arg-type]
    return str(response.action_id)


def spell(name: str) -> dict[str, Any]:
    return {"id": f"cast-{name}", "kind": "castSpell", "label": f"Cast {name}", "cardInstanceId": name.lower()}


def test_the_best_line_s_card_is_the_only_one_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Table({"bolt": spell("Bolt"), "ponder": spell("Ponder")})
    assert proposed(monkeypatch, {"Bolt": 0.3, "Ponder": 0.2, "pass": 0.1}, table, "Bolt", "Ponder") == "cast-Bolt"
    assert table.asked == ["bolt"]


def test_a_refused_card_leaves_its_place_to_the_next_line(monkeypatch: pytest.MonkeyPatch) -> None:
    table = Table({"ponder": spell("Ponder")})
    assert proposed(monkeypatch, {"Bolt": 0.3, "Ponder": 0.2, "pass": 0.1}, table, "Bolt", "Ponder") == "cast-Ponder"
    assert table.asked == ["bolt", "ponder"]


def test_passing_lists_nothing_unless_a_card_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {"Bolt": 0.1, "pass": 0.2}
    table = Table({})
    assert proposed(monkeypatch, values, table, "Bolt") == "pass" and table.asked == []
    table = Table({}, [{"id": "strange", "kind": "castSpell", "label": "Cast Strange", "cardInstanceId": "strange"}])
    assert proposed(monkeypatch, values, table, "Bolt", "Strange") == "strange" and table.asked == ["all"]


@pytest.mark.parametrize("fast,listed", [([], []), ([("a move",)], ["all"])])
def test_nothing_to_play_passes_at_once(fast: list[Any], listed: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    agent = TurnTreeAgent(Second())
    net = SimpleNamespace(transitions={"cast:me:Bolt": cast_of("Bolt")}, kinds={})
    tree = SimpleNamespace(coups_rapides=lambda side, m: fast, contres={"me": {}}, e=SimpleNamespace(where=lambda m: ("me", 3)))
    monkeypatch.setattr(agent, "_seat", lambda decision: SimpleNamespace(net=net, marking={}))
    monkeypatch.setattr(agent, "_tree", lambda *a: tree)
    table = Table({})
    theirs = {"id": "s", "controller": "you", "abilityKind": "triggeredAbility", "card": {"instanceId": "t"}}
    response = asyncio.run(agent._priority(deferred(held(("bolt", "Bolt"), stack=(theirs,)), table)))
    assert (response.action_id, table.asked) == ("pass", listed)


def test_playbook_v2_is_given_every_action(monkeypatch: pytest.MonkeyPatch) -> None:
    second = Second()
    agent = TurnTreeAgent(second)
    table = Table({}, [{"id": "strange", "kind": "castSpell", "label": "Cast Strange"}])
    asyncio.run(agent._fall_back(deferred(held(), table), "error"))
    assert second.asked == [["pass", "strange"]]


def test_proposing_is_off_unless_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not TurnTreeAgent(Quiet()).proposes
    monkeypatch.setenv("DEEPDECK_AGENT_PROPOSES", "1")
    assert TurnTreeAgent(Quiet()).proposes
