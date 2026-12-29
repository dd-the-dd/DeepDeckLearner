"""Counterspells the other player may pay for ("unless they pay ..."): how much is asked, and who can pay it."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_net_adversary import ME, THEM, WURM
from test_net_stack import COUNTER, ISLAND, agent, card, read
from test_net_value import PASS

from deepdeck_examples.net_tree import _announced

TARGET = {"kind": "chosenTarget", "id": "targetStackObject"}
MINE = {"kind": "controllerOf", "object": {"kind": "self"}}
X = {"kind": "decisionResult", "decisionId": "xValue"}
BIRD = {"name": "Finch", "typeLine": "Creature — Bird", "manaCost": "{U}", "power": "1", "toughness": "1", "rules": []}


def number(n: int) -> dict[str, Any]:
    return {"kind": "integer", "value": n}


def birds() -> dict[str, Any]:
    return {"kind": "countPermanents", "player": MINE, "where": {"kind": "subtypeContains", "value": "Bird"}, "excludeSource": False}


def unless(cost: dict[str, Any], n: int = 0) -> list[dict[str, Any]]:
    """Counter the target unless its controller pays."""
    return [{"kind": "tryPayCost", "id": f"pay{n}", "cost": {"kind": "payMana", **cost}, "player": {"kind": "controllerOf", "object": TARGET}},
            {"kind": "conditional", "condition": {"kind": "costWasPaid", "decisionId": f"pay{n}", "value": False},
             "then": [{"kind": "counterStackObject", "object": TARGET}], "else": []}]


def soft(name: str, mana: str, *effects: dict[str, Any]) -> dict[str, Any]:
    return {**COUNTER, "name": name, "manaCost": mana, "rules": [{**COUNTER["rules"][0], "effects": list(effects)}]}


ONE = soft("Tax", "{U}", *unless({"manaCost": "{1}"}))
FOR_X = soft("Levy", "{X}{U}", *unless({"genericAmount": X}))
TWO = soft("Toll", "{U}", {
    "kind": "conditional", "condition": {"kind": "compare", "left": birds(), "operator": ">=", "right": number(1)},
    "then": unless({"manaCost": "{4}"}, 1), "else": unless({"manaCost": "{1}"}, 0)})
PER_BIRD = soft("Census", "{U}", {"kind": "bind", "id": "whereX", "value": {"kind": "add", "left": number(1), "right": birds()}},
                *unless({"genericAmount": {"kind": "boundValue", "id": "whereX"}}))
UNREAD = soft("Riddle", "{U}", *unless({"genericAmount": {"kind": "somethingNobodyReads"}}))
FLURRY = {**ONE, "name": "Flurry", "rules": [*ONE["rules"], {"kind": "keywordAbility", "ability": {"kind": "storm"}}]}
AGAIN = {**ONE, "name": "Again", "rules": [*ONE["rules"], {
    "kind": "keywordAbility", "ability": {"kind": "replicate", "cost": {"kind": "payMana", "manaCost": "{1}{U}"}}}]}
DECK = (COUNTER, ONE, FOR_X, TWO, PER_BIRD, UNREAD, FLURRY, AGAIN, ISLAND, BIRD)


def answer(mine: int, theirs: int, *, birds_in_play: int = 0, by: str = "me") -> tuple[Any, dict[str, float], Any]:
    """The tree, the position and their Wurm on the stack; `by`: who holds the counterspells."""
    hand = [card(f"h{i}", c, ME) for i, c in enumerate(DECK[:8])]
    field = [card(f"m{i}", ISLAND, ME) for i in range(mine)] + [card(f"b{i}", BIRD, ME) for i in range(birds_in_play)]
    stack = [{"id": "s", "controller": THEM, "targets": {}, "card": card("w", WURM, THEM)}]
    raw = {"turnNumber": 4, "step": "precombatMain", "activePlayer": 1, "combat": {"attackers": []}, "stack": stack, "players": [
        {"id": ME, "life": 20, "libraryCount": 40, "hand": hand, "graveyard": [], "landPlaysRemaining": 0, "battlefield": field},
        {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 0, "graveyard": [],
         "battlefield": [card(f"t{i}", ISLAND, THEM) for i in range(theirs)]}]}
    decision = Decision("d", ME, {"id": "d", "kind": "priority", "options": [PASS], "playerId": ME}, Game(raw, ME))
    player = agent(WURM, ISLAND)
    deck = [{**c, "id": f"m{i}", "quantity": 8, "section": "main"} for i, c in enumerate(DECK)]
    player.face({ME: deck, THEM: [{**c, "id": f"t{i}", "quantity": 20, "section": "main"} for i, c in enumerate((WURM, ISLAND))]}, [])
    player.use_deck(deck)
    tree, root, objects = read(player, decision)
    return tree, root, objects[0].obj


def asked(tree: Any, root: dict[str, float], name: str) -> tuple[float | None, bool]:
    """What the counterspell asks, and whether they pay it."""
    paid, amount, _ = tree.contrer(root, "me", name, "opponent")
    assert paid is not None
    return amount, amount is not None and tree.taxe(paid, "opponent", amount) is not None


def test_one_that_asks_nothing_always_counters() -> None:
    tree, root, _ = answer(1, 5)
    assert asked(tree, root, "Refuse") == (None, False)


@pytest.mark.parametrize(("theirs", "pays"), [(0, False), (1, True)])
def test_a_printed_amount_is_paid_when_they_have_the_mana(theirs: int, pays: bool) -> None:
    tree, root, _ = answer(1, theirs)
    assert asked(tree, root, "Tax") == (1, pays)


@pytest.mark.parametrize(("mine", "theirs", "x", "pays"), [
    (5, 0, 1, False), (5, 1, 2, False), (5, 3, 4, False),  # one more than they have, and no more than that
    (5, 4, 4, True), (3, 2, 2, True), (1, 0, 0, True),     # what I have left is not enough
])
def test_x_is_the_least_they_cannot_pay_and_never_more_than_i_can(mine: int, theirs: int, x: int, pays: bool) -> None:
    tree, root, _ = answer(mine, theirs)
    assert asked(tree, root, "Levy") == (x, pays)
    paid, _, cast = tree.contrer(root, "me", "Levy", "opponent")
    assert cast.provenance["x"] == x and paid.get("tapped:me:Island") == x + 1


@pytest.mark.parametrize(("birds_in_play", "amount", "pays"), [(0, 1, True), (1, 4, False)])
def test_of_two_amounts_the_one_whose_condition_holds_is_asked(birds_in_play: int, amount: int, pays: bool) -> None:
    tree, root, _ = answer(1, 2, birds_in_play=birds_in_play)
    assert asked(tree, root, "Toll") == (amount, pays)


@pytest.mark.parametrize("birds_in_play", [0, 2])
def test_an_amount_that_counts_something_is_counted_in_the_position(birds_in_play: int) -> None:
    tree, root, _ = answer(1, 2, birds_in_play=birds_in_play)
    assert asked(tree, root, "Census") == (1 + birds_in_play, birds_in_play == 0)


def test_an_amount_that_is_not_read_is_said_and_never_taken_for_a_sure_counter() -> None:
    tree, root, _ = answer(1, 0)
    assert asked(tree, root, "Riddle") == (0, True)
    assert tree.net.unclassified["counter:amountAsked"] >= 1


def test_the_spell_is_countered_or_arrives_as_they_can_pay_or_not() -> None:
    for theirs, arrives in ((1, False), (5, True)):
        tree, root, wurm = answer(4, theirs)
        paid, amount, _ = tree.contrer(root, "me", "Levy", "opponent")
        payer = tree.taxe(paid, "opponent", amount)
        after = tree.resout(payer, wurm) if payer is not None else tree.contre(paid, wurm)
        assert bool(after.get("creatures:opponent")) == arrives and bool(after.get("gy:opponent:Wurm")) != arrives


@pytest.mark.parametrize(("before", "theirs", "pays"), [(0, 1, True), (1, 1, False), (1, 2, True), (3, 3, False), (3, 4, True)])
def test_each_storm_copy_asks_for_its_own_payment(before: int, theirs: int, pays: bool) -> None:
    tree, root, _ = answer(1, theirs)
    root = {**root, "storm:me": before // 2, "storm:opponent": before - before // 2}  # (either player's spells count)
    assert asked(tree, root, "Flurry") == (1 + before, pays)


@pytest.mark.parametrize(("mine", "theirs", "copies", "pays"), [(5, 0, 0, False), (5, 1, 1, False), (5, 2, 2, False), (3, 2, 1, True),
                                                               (27, 12, 12, False), (27, 14, 13, True)])
def test_replicate_pays_for_as_many_copies_as_it_takes(mine: int, theirs: int, copies: int, pays: bool) -> None:
    tree, root, _ = answer(mine, theirs)
    assert asked(tree, root, "Again") == (1 + copies, pays)
    paid, _, cast = tree.contrer(root, "me", "Again", "opponent")
    assert cast.provenance.get("replicate", 0) == copies and paid.get("tapped:me:Island") == 1 + 2 * copies


def test_the_numbers_are_announced_to_the_engine_as_the_search_read_them() -> None:
    tree, root, _ = answer(5, 1)
    assert _announced(tree.contrer(root, "me", "Levy", "opponent")[2]) == {"xValue": 2}
    assert _announced(tree.contrer(root, "me", "Again", "opponent")[2]) == {"replicateCount:0": 1}
