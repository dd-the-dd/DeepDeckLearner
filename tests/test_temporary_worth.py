"""A resource that perishes (a Ritual's mana, a card exiled to be played this turn) is worth what it is used for in time,
and nothing else: with nothing to follow its card is kept, and its cast is never forbidden (`resources.py`, `turn_tree.py`,
`net_tree.py`). Hand-built Engine IR."""

from __future__ import annotations

import asyncio
import statistics
from typing import Any

import pytest
from deepdeck_agent import Decision
from test_net_adversary import ME, THEM, WURM, Stub
from test_net_tree import net_ready
from test_net_value import PASS, race

from deepdeck_examples.effect_graph.cast_profile import parse_cost
from deepdeck_examples.effect_graph.scenarios import Line
from deepdeck_examples.effect_graph.turn_tree import Depense
from deepdeck_examples.net_tree import TurnTreeAgent

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def number(n: int) -> dict[str, Any]:
    return {"kind": "integer", "value": n}


def spell(name: str, cost: str, *effects: Any, kind: str = "Sorcery", more: Any = ()) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "manaCost": cost, "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": list(effects)}, *more]}


def drain(n: int) -> dict[str, Any]:
    return {"kind": "loseLife", "amount": number(n), "player": {"kind": "opponentsOf", "player": YOU}}


def exile_top(n: int, until: str) -> list[dict[str, Any]]:
    top = {"kind": "boundObjects", "binding": "top"}
    library = {"kind": "library", "player": YOU}
    return [{"kind": "bind", "id": "top", "value": {"kind": "libraryTopCards", "count": number(n), "zone": library}},
            {"kind": "moveCards", "cards": top, "to": {"kind": "exile", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}},
            {"kind": "grantPermission", "player": YOU, "duration": {"kind": until}, "action": {
                "kind": "play", "card": top, "normalCostsApply": True, "normalTimingApplies": True}}]


SWAMP = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": [
    {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
     "effects": [{"kind": "addMana", "mana": "{B}", "player": YOU}]}]}
RITUAL = spell("Ritual", "{B}", {"kind": "addMana", "mana": "{B}{B}{B}", "player": YOU}, kind="Instant")
STORM = spell("Storm", "{B}{B}", drain(2), more=[{"kind": "keywordAbility", "ability": {"kind": "storm"}, "source": SELF}])
OGRE = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{2}{B}", "power": "5", "toughness": "5", "rules": []}
TITAN = {**OGRE, "name": "Titan", "manaCost": "{7}{B}{B}"}
THINK = spell("Think", "{B}", {"kind": "drawCards", "count": number(1), "player": YOU})
BLAST = spell("Blast", "{B}{B}", drain(20))
NOW, NEXT = (spell(name, "{B}", *exile_top(1, until)) for name, until in (
    ("Spark", "untilEndOfCurrentTurn"), ("Ember", "untilEndOfNextTurn")))


def table(hand: list[dict[str, Any]], *, lands: int, library: list[dict[str, Any]], life: int = 20,
          theirs: list[dict[str, Any]] | None = None, seconds: float = 2.0) -> tuple[TurnTreeAgent, Decision]:
    """My main phase, no land to play: `lands` Swamps in play, `library` mine to draw from."""
    cards = [*hand, *library, *[SWAMP] * lands]
    agent = TurnTreeAgent(Stub(), seconds=seconds)
    mine = [{**c, "id": f"m{i}", "quantity": 1, "section": "main"} for i, c in enumerate(cards)]
    other = [{**c, "id": f"t{i}", "quantity": 1, "section": "main"} for i, c in enumerate(theirs or [WURM] * 30)]
    agent.face({ME: mine, THEM: other}, [])
    agent.use_deck(mine)
    options = [PASS, *({"id": f"cast{i}", "kind": "castSpell", "cardInstanceId": f"h{i}", "label": f"Cast {c['name']}"}
                       for i, c in enumerate(hand) if parse_cost(c["manaCost"])["total"] <= lands)]
    asked = race("priority", options, "precombatMain")
    me, them = asked.game.raw["players"]
    me.update({"life": 20, "landPlaysRemaining": 0, "landsPlayedThisTurn": 1, "graveyard": [], "libraryCount": len(library),
               "hand": [{"instanceId": f"h{i}", "definition": {**c}} for i, c in enumerate(hand)],
               "battlefield": [{"instanceId": f"s{i}", "controller": ME, "tapped": False, "definition": {**SWAMP}} for i in range(lands)]})
    them.update({"life": life, "battlefield": [], "hand": [], "handCount": 0, "libraryCount": 30})
    return agent, asked


def scores(agent: TurnTreeAgent, asked: Decision, *names: str, deals: int = 12) -> dict[str, float]:
    """The mean of each first cast's playouts and of the pass's, on the same deals, no clock."""
    net_ready(agent, asked)
    asyncio.run(agent.make_decision(asked))
    seat = agent._seat(asked)
    tree, root = agent._tree(seat, asked), seat.net.settle(seat.marking)
    tree.compte(root)
    tree.e.deadline = None
    deal = agent._deals(asked, root)
    moves = tree.liste(tree.e.seat("me"), root, "me", root)
    out: dict[str, list[float]] = {}
    for n in range(deals):
        idle = tree.suite(Line((), root, ""), root, deal(n), agent.turns, True)
        games = {"pass": idle}
        for name in names:
            x = next(x for x in moves if x[1] == f"cast:me:{name}")
            games[name] = Depense(idle, tree.suite(Line(tuple(x[2]), x[3], ""), root, deal(n), agent.turns).ouvre)
        for name, game in games.items():
            while game.avance():
                pass
            out.setdefault(name, []).append(game.valeurs()[-1])
    return {name: statistics.mean(v) for name, v in out.items()}


def played(agent: TurnTreeAgent, asked: Decision) -> str:
    label = asyncio.run(agent.make_decision(asked)).action_id
    return next(str(a.label) for a in asked.actions if a.id == label)


def test_a_ritual_with_nothing_to_follow_is_kept() -> None:
    hand, library = [RITUAL, TITAN], [SWAMP] * 15 + [TITAN] * 15
    found = scores(*table(hand, lands=1, library=library), "Ritual")
    assert found["Ritual"] <= found["pass"]
    assert played(*table(hand, lands=1, library=library)) == PASS["label"]


def test_one_spell_short_of_a_deadly_storm_it_is_cast_and_its_mana_left() -> None:
    # three lands pay for both spells: the Ritual is cast for the count alone
    hand, library = [RITUAL, STORM], [SWAMP] * 30
    agent, asked = table(hand, lands=3, library=library, life=4)
    assert played(agent, asked) == "Cast Ritual"
    seat = agent._seat(asked)
    net, m = seat.net, seat.net.settle(seat.marking)
    for name in ("Ritual", "Storm"):
        for _ in range(2 if name == "Storm" else 1):
            m = net.fire(m, next(t for t in net.transitions.values() if t.kind == "mana" and net.enabled(m, t)))
        if name == "Storm":
            assert m["mana:me"] == 5  # (its three are not needed)
        m = net.settle(net.fire(m, f"cast:me:{name}"))
    assert m["lifeLost:opponent"] == 4 and m["mana:me"] == 3
    # with no Storm to count it, it is not worth its card
    far = scores(*table(hand[:1], lands=3, library=library, life=20), "Ritual")
    assert far["Ritual"] <= far["pass"]


def test_a_follow_up_only_a_draw_finds_is_worth_its_chance() -> None:
    gain = {}
    for finishers in (0, 2, 10):
        found = scores(*table([RITUAL, THINK], lands=1, library=[BLAST] * finishers + [SWAMP] * (30 - finishers)), "Ritual", deals=30)
        gain[finishers] = found["Ritual"] - found["pass"]
    assert gain[0] <= 0 and gain[2] < 0.05 < gain[10]


@pytest.mark.parametrize(("card", "lands", "cast"), [(NOW, 1, False), (NOW, 2, False), (NOW, 4, True), (NEXT, 1, False), (NEXT, 4, True)])
def test_a_card_that_exiles_waits_for_the_mana_to_play_what_it_finds(card: dict[str, Any], lands: int, cast: bool) -> None:
    found = scores(*table([card], lands=lands, library=[OGRE] * 24 + [SWAMP] * 6), card["name"])
    assert (found[card["name"]] > found["pass"]) is cast


def test_a_card_exiled_until_the_next_turn_is_paid_for_with_that_turns_mana() -> None:
    # the same card found with no mana left: lost with this turn, or played in the next one, which its cast prepares
    library = [OGRE] * 24 + [SWAMP] * 6
    now, later = (scores(*table([card], lands=2, library=library), card["name"]) for card in (NOW, NEXT))
    assert now["Spark"] < now["pass"] == later["pass"] < later["Ember"]
    assert played(*table([NOW], lands=2, library=library)) == PASS["label"]


@pytest.mark.parametrize("step", ["upkeep", "draw"])
def test_mana_made_before_the_main_phase_is_lost_with_its_step(step: str) -> None:
    agent, asked = table([RITUAL, OGRE], lands=1, library=[SWAMP] * 30)
    asked.game.raw["step"] = step
    assert played(agent, asked) == PASS["label"]


def test_the_same_game_goes_on_without_the_card_until_it_is_missed() -> None:
    # their choices cannot turn on a card spent for nothing; from the turn it would have paid for the Ogre, they may
    for hand, library, same in (([RITUAL], [SWAMP] * 30, True), ([RITUAL, OGRE], [SWAMP] * 30, False)):
        agent, asked = table(hand, lands=1, library=library)
        asyncio.run(agent.make_decision(asked))
        seat = agent._seat(asked)
        tree, root = agent._tree(seat, asked), seat.net.settle(seat.marking)
        tree.compte(root)
        tree.e.deadline = None
        x = next(x for x in tree.liste(tree.e.seat("me"), root, "me", root) if x[1] == "cast:me:Ritual")
        deal = agent._deals(asked, root)(0)
        idle = tree.suite(Line((), root, ""), root, deal, 4, True)
        game = Depense(idle, tree.suite(Line(tuple(x[2]), x[3], ""), root, deal, 4).ouvre)
        while game.avance():
            pass
        if same:  # (the Ritual would never have been cast: only the card is gone)
            assert game.ecart and all(a.get("gy:me:Ritual") == 1 and b.get("hand:me:Ritual") == 1
                                      for a, b in zip(game.bouts, idle.bouts, strict=True))
        else:
            assert not game.ecart and game.valeurs() != idle.valeurs()
