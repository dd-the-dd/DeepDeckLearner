"""The playbook in Commander: four seats, generic playbook only, threat targeting, the commander
always available (mulligan table, best line) at its mana value plus commander tax."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.playbook import PlaybookLibrary, compile_playbook
from deepdeck_examples.playbook.hand_model import HandModel
from deepdeck_examples.playbook.runtime import THREAT_POINTS, PlaybookAdvisor
from deepdeck_examples.playbook.threat import opponent_threats


def card(instance_id: str, name: str, type_line: str, *, controller: str = "p1", mana_cost: str = "",
         power: int = 0, toughness: int = 0, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"instanceId": instance_id, "owner": controller, "controller": controller,
            "definition": {"id": name.casefold().replace(" ", "-"), "name": name, "typeLine": type_line,
                           "manaCost": mana_cost, "power": str(power), "toughness": str(toughness),
                           "rules": rules or []},
            "tapped": False, "counters": {}}


def player(pid: str, life: int = 40, **zones: list[dict[str, Any]]) -> dict[str, Any]:
    base = {zone: [] for zone in ("hand", "battlefield", "library", "graveyard", "exile", "sideboard",
                                  "commandZone", "manaPool")}
    return {"id": pid, "life": life, **base, **zones}


def forests(count: int) -> list[dict[str, Any]]:
    return [card(f"f{i}", "Forest", "Basic Land — Forest") for i in range(count)]


def table(*, me: dict[str, Any] | None = None, boards: dict[str, list[dict[str, Any]]] | None = None,
          commanders: list[dict[str, Any]] | None = None, stack: list[dict[str, Any]] | None = None) -> Game:
    """A four-seat Commander game seen by p1."""
    boards = boards or {}
    players = [player("p1", **(me or {}))] + [player(p, battlefield=boards.get(p, [])) for p in ("p2", "p3", "p4")]
    return Game({"turnNumber": 5, "activePlayer": 0, "startingPlayer": 0, "step": "precombatMain",
                 "players": players, "stack": stack or [], "commanders": commanders or []}, "p1")


def line(identifier: str, groups: list[tuple[list[str], str, str]], *, score: float, mana: int = 4) -> dict[str, Any]:
    return {"id": identifier, "label": identifier, "score": score, "curve": [0, 0.2, 0.4, 0.5, 0.6, 0.7],
            "earliestTurn": 2, "steps": [{"phase": "deploy", "committed": {"cards": 1, "mana": mana}}],
            "pieces": [{"role": role, "phase": phase, "land": role == "land",
                        "alternatives": [{"card": c, "copies": 1} for c in cards]} for cards, phase, role in groups]}


MAIN = {"Forest": 38, "Leader": 1, "Bear": 1, "Ritual": 1, "Bolt": 1, "Filler": 58}
LINES = [line("commander", [(["Ritual"], "setup", "binner"), (["Leader"], "deploy", "threat")], score=0.4),
         line("bear", [(["Bear"], "deploy", "threat")], score=0.2, mana=2)]
CARDS = [{"name": n, "typeLine": "Basic Land — Forest" if n == "Forest" else "Legendary Creature"
          if n == "Leader" else "Creature" if n == "Bear" else "Instant", "rules": [], "isSideboard": False}
         for n in MAIN]


def generic(commander: tuple[str, ...] = ("Leader",)) -> dict[str, Any]:
    sides = {seat: {"lines": LINES, "drops": {"Leader": [0.1, 0.12]}} for seat in ("play", "draw")}
    return compile_playbook(
        key={"myDeck": "mine", "opponent": None, "rules": "r", "effectGraph": "e", "compiler": "c"},
        my_deck={"id": "mine", "name": "Mine", "main": MAIN}, my_sides=sides, my_cards=CARDS, samples=30,
        commander=commander)


async def started(current: Game, *books: dict[str, Any]) -> ForgeReferenceAgent:
    agent = ForgeReferenceAgent(playbook=PlaybookLibrary.from_playbooks(books or (generic(),)))
    await agent.on_game_start(current, [{"name": n, "quantity": q} for n, q in MAIN.items()])
    agent._playbook_states["p1"].new_game(current)
    return agent


# -- threat ------------------------------------------------------------------------------------------


def test_threat_ranks_the_strongest_board_and_ignores_two_player_games() -> None:
    current = table(boards={"p2": [card("a", "Bear", "Creature", controller="p2", power=2, toughness=2)],
                            "p3": [card(f"g{i}", "Giant", "Creature", controller="p3", mana_cost="{4}{G}",
                                        power=6, toughness=6) for i in range(2)]})
    threats = opponent_threats(current)

    assert threats["p3"] == 1.0
    assert threats["p4"] < threats["p2"] < 1.0  # life alone ranks below a 2/2
    duel = Game({**current.raw, "players": current.raw["players"][:2]}, "p1")
    assert opponent_threats(duel) == {}


def removal_decision(current_boards: dict[str, list[dict[str, Any]]]) -> Decision:
    removal = card("removal", "Bolt", "Instant", rules=[{"effects": [{"kind": "destroyPermanent"}]}])
    options = [{"id": f"{t}-target", "kind": "castSpell", "cardInstanceId": "removal",
                "targets": {"target": {"kind": "permanent", "instanceId": t}}} for t in ("weak-bear", "strong-bear")]
    return Decision("request", "p1", {"kind": "priority", "options": [*options, {"id": "pass", "kind": "passPriority"}]},
                    table(me={"hand": [removal]}, boards=current_boards))


@pytest.mark.asyncio
async def test_removal_goes_to_the_most_threatening_opponent() -> None:
    # The lone 4/4 is the bigger body; the 3/3 sits next to two 6/6s on the most threatening side.
    boards = {"p2": [card("weak-bear", "Bear", "Creature", controller="p2", power=4, toughness=4)],
              "p3": [card("strong-bear", "Bear", "Creature", controller="p3", power=3, toughness=3),
                     *(card(f"g{i}", "Giant", "Creature", controller="p3", mana_cost="{4}{G}", power=6,
                            toughness=6) for i in range(2))]}
    decision = removal_decision(boards)
    reference = await ForgeReferenceAgent().make_decision(decision)
    agent = await started(decision.game)

    chosen = await agent.make_decision(decision)

    assert reference.action_id == "weak-bear-target"
    assert chosen.action_id == "strong-bear-target"
    advisor = PlaybookAdvisor(agent._playbook_states["p1"], decision.game)
    assert advisor.player_threat("p3") == pytest.approx(THREAT_POINTS)
    assert advisor.player_threat("p4") < advisor.player_threat("p2") < THREAT_POINTS  # type: ignore[operator]
    assert advisor.player_threat("p1") is None


@pytest.mark.asyncio
async def test_multiplayer_skips_opponent_deck_inference() -> None:
    matchup = {**generic(), "opponent": {"id": "opp", "name": "Opp", "main": {"Bear": 4, "Swamp": 56}},
               "targets": {"Bear": {"threat": 0.3}}}
    current = table(boards={"p2": [card("b", "Bear", "Creature", controller="p2", power=2, toughness=2)]})
    agent = await started(current, generic(), matchup)
    state = agent._playbook_states["p1"]

    state.observe(current)

    assert state.multiplayer and not state.posterior.revealed
    view = state.view()
    assert view.mix == [] and view.threat == {}


# -- the commander -------------------------------------------------------------------------------------


def test_mulligan_table_keeps_the_commander_out_of_the_library() -> None:
    book = generic()
    play = book["mulligan"]["play"]
    assert book["commander"] == ["Leader"] and play["commander"] == ["Leader"]
    assert "Leader" not in play["copies"]

    with_commander = HandModel.from_json(play, True)
    without = HandModel.from_json({**play, "commander": []}, True)
    hand = ["Forest", "Forest", "Forest", "Forest", "Ritual", "Filler", "Filler"]
    assert with_commander.value(hand) > without.value(hand)


@pytest.mark.parametrize(("casts", "best"), [(0, "commander"), (1, "bear")])
def test_commander_tax_decides_whether_its_line_is_reachable_this_turn(casts: int, best: str) -> None:
    # Four untapped Forests: the {3}{G} commander is castable untaxed, not after one cast (+2).
    leader = card("leader", "Leader", "Legendary Creature", mana_cost="{3}{G}", power=4, toughness=4)
    current = table(me={"battlefield": forests(4), "commandZone": [leader]},
                    commanders=[{"cardInstanceId": "leader", "name": "Leader", "ownerId": "p1",
                                 "castsFromCommandZone": casts}])
    state = PlaybookLibrary.from_playbooks([generic()]).start([{"name": n, "quantity": q} for n, q in MAIN.items()])
    assert state is not None
    state.new_game(current)
    advisor = PlaybookAdvisor(state, current)

    assert advisor.commander_costs() == {"Leader": 4 + 2 * casts}
    found = advisor._best_line()
    assert found is not None
    assert advisor.view.lines(True)[found.index]["id"] == best
