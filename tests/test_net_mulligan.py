"""Opening hands on the net (`net_mulligan`), with playouts that only count what the test says a hand is worth."""

from __future__ import annotations

from collections import Counter
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.net_mulligan import (
    HandsAtHand,
    OpeningHands,
    Worth,
    cards_it_finds,
    clearly_worse,
    prepare_at_hand,
)
from deepdeck_examples.net_tree import TurnTreeAgent

DECK = {"Land": 24, "Bear": 32, "Dud": 4}


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 0.01
        return self.t


class Tree:
    """A hand is worth a tenth per card that is not a Dud."""

    def __init__(self) -> None:
        self.notes: dict[Any, Any] = {}
        self.coups: dict[Any, Any] = {}
        self.root: Any = None
        self.orders: list[list[str]] = []

    def note(self, root: Any, marking: Any, side: str) -> float:
        return (marking["hand:me"] - marking.get("hand:me:Dud", 0)) / 10

    def tours(self, marking: Any, root: Any, order: Any, turns: int) -> tuple[float, int]:
        self.orders.append(order["me"])
        return self.note(root, marking, "me") + 0.001 * (len(self.orders) % 2), 0


def hands() -> OpeningHands:
    return OpeningHands(Tree(), {"life:me": 20.0, "hand:me": 7.0, "hand:me:Bear": 7.0, "lib:me": 53.0, "libSize:me": 53.0}, DECK)


def test_the_marking_holds_the_hand_and_every_other_card_is_in_the_library() -> None:
    marking = hands().marking(["Land", "Land", "Dud"])
    assert (marking["hand:me"], marking["hand:me:Land"], marking["hand:me:Dud"]) == (3, 2, 1)
    assert "hand:me:Bear" not in marking
    assert (marking["lib:me"], marking["libSize:me"], marking["lib:me:Land"], marking["lib:me:Bear"]) == (57, 57, 22, 32)
    assert marking["life:me"] == 20


def test_the_player_who_starts_has_no_first_draw() -> None:
    position = {"phase:me:untap": 1.0, "hand:me": 7.0, "lib:me": 53.0}
    assert OpeningHands(Tree(), position, DECK).marking(["Land"] * 7)["phase:me:untap"] == 1
    starts = OpeningHands(Tree(), position, DECK, first=True).marking(["Land"] * 7)
    assert starts["phase:me:main1"] == 1 and "phase:me:untap" not in starts


async def test_the_agent_weighs_its_hand_for_the_seat_it_has() -> None:
    agent = _agent()
    agent.hands_first = hands()
    agent.hands_first.after = {6: Worth(0.9, 0.01, 40)}
    good = ["Land"] * 3 + ["Bear"] * 4
    assert (await agent.make_decision(_asked(good, 0))).action_id == "again"
    second = _asked(good, 0)
    second.game.raw["activePlayer"] = 1
    assert (await agent.make_decision(second)).action_id == "keep"


def test_the_worst_card_goes_to_the_bottom_and_is_not_drawn_again() -> None:
    opening = hands()
    found = opening.weigh(["Land"] * 3 + ["Bear"] * 3 + ["Dud"], 6, seconds=60, now=Clock())
    assert found is not None and found[1] == ["Dud"]
    kept_all_but_the_dud = [o for o in opening.tree.orders if Counter(o)["Dud"] == 3]
    assert kept_all_but_the_dud and all(len(o) == 53 for o in kept_all_but_the_dud)


def test_too_short_a_time_says_nothing() -> None:
    assert hands().weigh(["Land"] * 7, 7, seconds=0.02, now=Clock()) is None


def test_a_mulligan_needs_a_clear_difference() -> None:
    mulligan = Worth(0.5, 0.02, 40)
    assert not clearly_worse(Worth(0.4, 0.06, 6), mulligan)
    assert clearly_worse(Worth(0.2, 0.06, 6), mulligan)
    assert not clearly_worse(Worth(0.42, 0.01, 24), Worth(0.5, 0.01, 40, spread=0.2))  # (no more than those hands differ)
    assert clearly_worse(Worth(0.3, 0.01, 24), Worth(0.5, 0.01, 40, spread=0.2))


class Baseline(Agent):
    async def make_decision(self, decision: Any) -> Any:
        return decision.choose(decision.actions[0])


def _asked(names: list[str], taken: int, kind: str = "mulligan", mode: str = "legacy") -> Decision:
    hand = [{"instanceId": f"h{i}", "owner": "me", "controller": "me", "definition": {"name": n}} for i, n in enumerate(names)]
    raw = {"turnNumber": 1, "activePlayer": 0, "step": "untap", "gameMode": mode, "stack": [], "players": [
        {"id": "me", "life": 20, "hand": hand}, {"id": "you", "life": 20, "hand": []}]}
    options = [{"id": "keep", "kind": "keepHand", "playerId": "me"}, {"id": "again", "kind": "takeMulligan", "playerId": "me"}]
    if kind == "mulliganBottom":
        options = [{"id": f"b{i}", "kind": "bottomCard", "cardInstanceId": f"h{i}", "playerId": "me"} for i in range(len(names))]
    asked = f"{kind}:me:{taken}"
    return Decision(asked, "me", {"id": asked, "kind": kind, "playerId": "me", "options": options}, Game(raw, "me"))


def _agent() -> TurnTreeAgent:
    agent = TurnTreeAgent(Baseline(), seconds=1)
    agent.hands = hands()
    agent.hands.after = {6: Worth(0.55, 0.01, 40), 5: Worth(0.5, 0.01, 40), 4: Worth(0.9, 0.01, 40)}
    return agent


async def test_the_agent_keeps_a_good_hand_and_gives_up_a_bad_one() -> None:
    agent = _agent()
    good, bad = ["Land"] * 3 + ["Bear"] * 4, ["Dud"] * 4 + ["Land"] * 3
    assert (await agent.make_decision(_asked(good, 0))).action_id == "keep"
    assert (await agent.make_decision(_asked(bad, 0))).action_id == "again"
    assert (await agent.make_decision(_asked(bad, 2))).action_id == "keep"  # (five cards: kept whatever they are)


async def test_the_card_the_hand_was_kept_without_is_the_one_sent_down() -> None:
    agent = _agent()
    names = ["Land"] * 3 + ["Bear"] * 3 + ["Dud"]
    assert (await agent.make_decision(_asked(names, 1))).action_id == "keep"
    assert (await agent.make_decision(_asked(names, 0, "mulliganBottom"))).action_id == "b6"


async def test_a_free_first_mulligan_is_left_to_playbook_v2() -> None:
    assert (await _agent().make_decision(_asked(["Dud"] * 4 + ["Land"] * 3, 0, mode="commander"))).action_id == "keep"


def test_a_deck_too_large_for_one_net_has_a_net_per_hand() -> None:
    asked: list[frozenset[str]] = []

    def made(cards: frozenset[str]) -> Any:
        asked.append(cards)
        return Tree(), {"life:me": 20.0}

    ways = [HandsAtHand(made, DECK, first=starts) for starts in (False, True)]
    prepare_at_hand(ways, 5.0, Clock())
    assert asked and all(cards <= set(DECK) for cards in asked)
    for way in ways:
        assert 0.5 < way.after[6].mean < 0.61 and 0.4 < way.after[5].mean < 0.51
    found = ways[0].weigh(["Land"] * 5 + ["Dud"] * 2, 6, seconds=5.0, now=Clock())
    assert found is not None and found[1] == ["Dud"]
    assert asked[-1] == {"Land", "Dud"}


def test_what_a_card_searches_the_library_for() -> None:
    where = {"kind": "subtypeContains", "value": "Equipment"}
    asks = {"candidates": {"kind": "cards", "where": where, "zone": {"kind": "library"}}, "kind": "chooseCards"}
    mystic = {"name": "Mystic", "typeLine": "Creature", "rules": [{"kind": "triggeredAbility", "effects": [asks]}]}
    deck = [mystic, {"name": "Sword", "typeLine": "Artifact — Equipment"}, {"name": "Bear", "typeLine": "Creature — Bear"}]
    assert cards_it_finds(mystic, deck) == {"Sword"} and cards_it_finds(deck[1], deck) == set()
