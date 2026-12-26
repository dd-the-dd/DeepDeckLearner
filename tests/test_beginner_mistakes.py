"""Decisions the Legacy pilot got wrong in games the user watched (Izzet Delver), each in a minimal
state built from the Engine's real card IR (`fixtures/beginner_cards.json`).

The pilot is the Learner's "Legacy pilot · Playbook v2": the Forge reference agent with the cast
scorer (`cast_equity=True`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.strategic_graph import burn_damage, card_tags, spell_tax

CARDS = json.loads((Path(__file__).parent / "fixtures" / "beginner_cards.json").read_text("utf-8"))


def card(instance_id: str, name: str, *, controller: str = "p1", tapped: bool = False) -> dict:
    printed = CARDS[name]
    return {
        "instanceId": instance_id,
        "owner": controller,
        "controller": controller,
        "definition": {"id": name.casefold().replace(" ", "-"), "name": name, **printed},
        "tapped": tapped,
        "counters": {},
    }


def game(*, hand: list[dict], battlefield: list[dict], opponent_battlefield: list[dict],
         opponent_life: int = 20, step: str = "precombatMain") -> Game:
    def player(player_id: str, life: int, cards_in_hand: list[dict], permanents: list[dict]) -> dict:
        return {"id": player_id, "life": life, "hand": cards_in_hand, "battlefield": permanents,
                "library": [], "graveyard": [], "exile": [], "sideboard": [], "commandZone": [],
                "manaPool": []}

    return Game({"turnNumber": 4, "activePlayer": 0, "step": step, "stack": [], "players": [
        player("p1", 20, hand, battlefield),
        player("p2", opponent_life, [{"instanceId": f"hidden:{i}"} for i in range(4)],
               opponent_battlefield),
    ]}, "p1")


def priority(options: list[dict], current: Game) -> Decision:
    return Decision("request", "p1", {"kind": "priority", "options": options}, current)


def cast(action_id: str, source: str, target: dict, **decisions: object) -> dict:
    return {"id": action_id, "kind": "castSpell", "cardInstanceId": source,
            "targets": {"target": target}, "decisions": dict(decisions)}


PLAYER_2 = {"kind": "player", "playerId": "p2"}
PASS = {"id": "pass", "kind": "passPriority"}


def pilot() -> ForgeReferenceAgent:
    return ForgeReferenceAgent(cast_equity=True)


def test_thalia_reads_as_a_tax_from_its_ir() -> None:
    from deepdeck_agent import Card

    thalia = Card(card("thalia", "Thalia, Guardian of Thraben", controller="p2"))
    assert spell_tax(thalia) == "noncreature"
    assert "tax" in card_tags(thalia)
    # Fireball's own extra-target cost is not a tax on anyone.
    assert spell_tax(Card(card("fireball", "Fireball"))) is None


@pytest.mark.asyncio
async def test_wasteland_destroys_the_only_dual_of_a_two_land_opponent() -> None:
    """Seen in game: Wasteland kept for turns while the opponent's Scrubland was their only white
    source; the generic "save removal for a bigger target" penalty and a heavy self-sacrifice
    cost made passing look better."""
    current = game(
        hand=[card("bolt", "Lightning Bolt")],
        battlefield=[card("waste", "Wasteland"), card("volcanic", "Volcanic Island")],
        opponent_battlefield=[
            card("scrub", "Scrubland", controller="p2", tapped=True),
            card("their-waste", "Wasteland", controller="p2", tapped=True),
            card("thalia", "Thalia, Guardian of Thraben", controller="p2"),
        ],
    )

    def wasteland(action_id: str, target: str) -> dict:
        return {"id": action_id, "kind": "activateAbility", "cardInstanceId": "waste",
                "decisions": {"abilityRuleIndex": 1, "tapSource": True,
                              "targetPermanent": [{"permanent": {"instanceId": target}}]},
                "targets": {"targetPermanent": {"kind": "permanent", "instanceId": target}}}

    choice = priority([
        PASS,
        {"id": "mana", "kind": "activateAbility", "cardInstanceId": "waste",
         "decisions": {"abilityRuleIndex": 0, "manaAbility": True, "manaProduced": ["C"]}},
        wasteland("waste-scrubland", "scrub"),
        wasteland("waste-their-wasteland", "their-waste"),
        wasteland("waste-volcanic", "volcanic"),
    ], current)

    assert (await pilot().make_decision(choice)).action_id == "waste-scrubland"


def test_fireball_deals_its_x_not_a_default_three() -> None:
    from deepdeck_agent import Action, Card

    fireball = Card(card("fireball", "Fireball"))
    one = Action(cast("x1", "fireball", PLAYER_2, xValue=1))
    assert burn_damage(fireball, one) == 1
    assert burn_damage(Card(card("bolt", "Lightning Bolt"))) == 3


@pytest.mark.asyncio
async def test_fireball_for_one_is_not_thrown_at_twenty_life() -> None:
    """Seen in game: Fireball sent at the face of an opponent at 20 life. With one mana of X it
    deals 1 damage, not the 3 the scorer assumed for any burn spell: keep it for a bigger X."""
    current = game(
        hand=[card("fireball", "Fireball")],
        battlefield=[card("m1", "Mountain"), card("m2", "Mountain")],
        opponent_battlefield=[card("plains", "Plains", controller="p2")],
    )
    choice = priority([
        PASS,
        cast("x1-face", "fireball", PLAYER_2, xValue=1),
    ], current)

    assert (await pilot().make_decision(choice)).action_id == "pass"


@pytest.mark.asyncio
async def test_bolt_kills_the_thalia_that_taxes_our_spells_instead_of_the_face() -> None:
    """Seen in game: Thalia left in play while every Brainstorm and Ponder cost a mana more, and
    Lightning Bolt went to the face of an opponent at 20 life."""
    current = game(
        hand=[card("bolt", "Lightning Bolt"), card("ponder", "Ponder"),
              card("brainstorm", "Brainstorm")],
        battlefield=[card("v1", "Volcanic Island"), card("v2", "Volcanic Island")],
        opponent_battlefield=[card("thalia", "Thalia, Guardian of Thraben", controller="p2"),
                              card("plains", "Plains", controller="p2")],
    )
    choice = priority([
        PASS,
        cast("bolt-face", "bolt", PLAYER_2),
        cast("bolt-thalia", "bolt", {"kind": "permanent", "instanceId": "thalia"}),
    ], current)

    assert (await pilot().make_decision(choice)).action_id == "bolt-thalia"


@pytest.mark.asyncio
async def test_maze_of_ith_stops_the_biggest_attacker() -> None:
    """Asked by the user: the Lands deck never used Maze of Ith on the attacker with the most
    power. Their Craw Wurm (6) and Grizzly Bears (2) attack us at 10 life."""
    wurm = {**card("wurm", "Craw Wurm", controller="p2"), "attacking": True, "tapped": True}
    bears = {**card("bears", "Grizzly Bears", controller="p2"), "attacking": True, "tapped": True}
    current = game(
        hand=[],
        battlefield=[card("maze", "Maze of Ith")],
        opponent_battlefield=[wurm, bears],
        step="declareAttackers",
    )
    current.raw["activePlayer"] = 1
    current.raw["players"][0]["life"] = 10
    current.raw["combat"] = {"attackers": [
        {"attackerId": "wurm", "defender": {"player": {"playerId": "p1"}}},
        {"attackerId": "bears", "defender": {"player": {"playerId": "p1"}}},
    ]}

    def maze(action_id: str, target: str) -> dict:
        return {"id": action_id, "kind": "activateAbility", "cardInstanceId": "maze",
                "decisions": {"abilityRuleIndex": 0, "tapSource": True,
                              "targetPermanent": [{"permanent": {"instanceId": target}}]},
                "targets": {"targetPermanent": {"kind": "permanent", "instanceId": target}}}

    choice = priority([PASS, maze("maze-wurm", "wurm"), maze("maze-bears", "bears")], current)

    assert (await pilot().make_decision(choice)).action_id == "maze-wurm"


@pytest.mark.parametrize("resolved", [False, True])
@pytest.mark.asyncio
async def test_the_second_maze_of_ith_stops_another_attacker(resolved: bool) -> None:
    """Seen in a real game: both Mazes went to the same Phyrexian Dreadnought, and a creature of
    power 6 dealt its damage. The first one is on the stack, or has resolved (its target is
    untapped)."""
    wurm = {**card("wurm", "Craw Wurm", controller="p2"), "attacking": True, "tapped": not resolved}
    bears = {**card("bears", "Grizzly Bears", controller="p2"), "attacking": True, "tapped": True}
    used = {**card("maze", "Maze of Ith"), "tapped": True}
    current = game(
        hand=[],
        battlefield=[used, card("maze-2", "Maze of Ith")],
        opponent_battlefield=[wurm, bears],
        step="declareAttackers",
    )
    current.raw["activePlayer"] = 1
    current.raw["players"][0]["life"] = 10
    current.raw["combat"] = {"attackers": [
        {"attackerId": "wurm", "defender": {"player": {"playerId": "p1"}}},
        {"attackerId": "bears", "defender": {"player": {"playerId": "p1"}}},
    ]}
    if not resolved:
        current.raw["stack"] = [{
            "id": "stack:1", "controller": "p1", "abilityKind": "activatedAbility", "card": used,
            "targets": {"targetPermanent": {"permanent": {"instanceId": "wurm"}}},
        }]

    def maze(action_id: str, target: str) -> dict:
        return {"id": action_id, "kind": "activateAbility", "cardInstanceId": "maze-2",
                "decisions": {"abilityRuleIndex": 0, "tapSource": True,
                              "targetPermanent": [{"permanent": {"instanceId": target}}]},
                "targets": {"targetPermanent": {"kind": "permanent", "instanceId": target}}}

    choice = priority([PASS, maze("maze-wurm", "wurm"), maze("maze-bears", "bears")], current)

    assert (await pilot().make_decision(choice)).action_id == "maze-bears"
