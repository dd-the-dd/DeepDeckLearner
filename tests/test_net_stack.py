"""The stack as it resolves: what passing is worth while objects wait on it (`net_stack.py`, `pending_stack.py`)."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_net_adversary import BOLT, ME, MOUNTAIN, THEM, WURM, Stub
from test_net_adversary import card as in_play
from test_net_value import PASS

from deepdeck_examples.net_stack import Act, Pending, boundaries, read_stack, weigh
from deepdeck_examples.net_tree import TurnTreeAgent, _may_answer
from deepdeck_examples.pending_stack import told, wins_by_itself


def card(instance: str, definition: dict[str, Any], controller: str) -> dict[str, Any]:
    return in_play(instance, {"power": None, "toughness": None, **definition}, controller)


SELF = {"kind": "controllerOf", "object": {"kind": "self"}}
ISLAND = {"name": "Island", "typeLine": "Basic Land — Island", "manaCost": "", "rules": []}
STIFLE = {"name": "Stifle", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseTargets", "id": "targetStackObject", "minimum": 1, "maximum": 1, "candidates": {
            "kind": "stackItems", "where": {"kind": "or", "operands": [{"kind": "isActivatedAbility"}, {"kind": "isTriggeredAbility"}]}}}]},
    "effects": [{"kind": "counterStackObject", "object": {"kind": "chosenTarget", "id": "targetStackObject"}}]}]}
COUNTER = {"name": "Refuse", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
    **STIFLE["rules"][0], "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetStackObject", "minimum": 1, "maximum": 1, "candidates": {"kind": "spells"}}]}}]}


def loses(amount: int, who: Any) -> dict[str, Any]:
    return {"kind": "loseLife", "player": who, "amount": {"kind": "integer", "value": amount}}


def trigger(controller: str, *effects: dict[str, Any], n: int = 1, name: str = "Dark Room") -> list[dict[str, Any]]:
    """`n` like triggers of a card the net does not know (a dungeon's room), as the Engine shows them."""
    rule = {"kind": "triggeredAbility", "source": {"kind": "self"}, "effects": list(effects)}
    return [{"id": f"s{controller}{name}{i}", "controller": controller, "abilityKind": "triggeredAbility", "targets": {},
             "abilityRule": rule, "card": {"definition": {"name": name, "typeLine": "Dungeon", "rules": []}}} for i in range(n)]


DRAIN = loses(1, {"kind": "opponentsOf", "player": SELF})
GAIN = {"kind": "gainLife", "player": SELF, "amount": {"kind": "integer", "value": 1}}


def asked(stack: list[dict[str, Any]], *, mine: int, theirs: int, bolts: int = 1, lands: int = 1,
          their_hand: int = 0, their_lands: int = 0) -> Decision:
    hand = [card(f"h{i}", BOLT, ME) for i in range(bolts)]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "combat": {"attackers": []}, "stack": stack,
           "players": [{"id": ME, "life": mine, "libraryCount": 40, "hand": hand, "graveyard": [], "landPlaysRemaining": 0,
                        "battlefield": [card(f"m{i}", MOUNTAIN, ME) for i in range(lands)]},
                       {"id": THEM, "life": theirs, "libraryCount": 40, "handCount": their_hand, "graveyard": [],
                        "battlefield": [card(f"i{i}", ISLAND, THEM) for i in range(their_lands)]}]}
    options = [PASS, *({"id": f"bolt{i}", "kind": "castSpell", "cardInstanceId": f"h{i}", "label": "Cast Bolt from hand"}
                       for i in range(min(bolts, 1)))]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def agent(*theirs: dict[str, Any]) -> TurnTreeAgent:
    found = TurnTreeAgent(Stub(), seconds=4.0)
    mine = [{**c, "id": f"m{i}", "quantity": 20, "section": "main"} for i, c in enumerate((BOLT, MOUNTAIN))]
    other = [{**c, "id": f"t{i}", "quantity": 20, "section": "main"} for i, c in enumerate(theirs or (WURM, ISLAND))]
    found.face({ME: mine, THEM: other}, [])
    found.use_deck(mine)
    return found


def answer(player: TurnTreeAgent, decision: Decision) -> str:
    return str(asyncio.run(player.make_decision(decision)).action_id)


def why(player: TurnTreeAgent) -> str:
    return str((player.last_decision_explanation or {})["reason"])


def read(player: TurnTreeAgent, decision: Decision) -> tuple[Any, dict[str, float], list[Pending]]:
    """The tree, the position and the stack, as the agent reads them."""
    bare = Decision("d", ME, decision.raw, Game({**decision.game.raw, "stack": []}, ME))
    player._learn(decision.game.raw, ME)
    player.background = False
    seat = player._seat(bare)
    tree = player._tree(seat, decision)
    root = dict(seat.marking)
    tree.compte(root)
    objects = read_stack(tree, root, decision.game.raw, ME)
    assert objects is not None
    return tree, root, objects


def test_a_stack_that_already_wins_is_left_to_resolve() -> None:
    player = agent()
    assert answer(player, asked(trigger(ME, DRAIN, GAIN, n=3), mine=1, theirs=3)) == "pass"
    assert player.value_counters["stack.wins"] == 1 and "Dark Room x3" in why(player)


def test_what_is_as_good_later_waits() -> None:
    # 3 + 3: the spell wins once they have resolved as well as now
    player = agent()
    assert answer(player, asked(trigger(ME, DRAIN, n=3), mine=10, theirs=6)) == "pass"
    assert player.value_counters["stack.acted"] == 0 and player.value_counters["stack.resolves"] == 1


def test_it_acts_before_a_trigger_that_would_kill_it() -> None:
    lethal = trigger(THEM, loses(4, {"kind": "opponentsOf", "player": SELF}))
    player = agent()
    assert answer(player, asked(lethal, mine=4, theirs=3)) == "bolt0"
    assert player.value_counters["stack.acted"] == 1
    # its own trigger is no different
    player = agent()
    assert answer(player, asked(trigger(ME, loses(4, SELF)), mine=4, theirs=3)) == "bolt0"


def test_a_stack_that_wins_only_with_more_on_it_gets_as_many_as_it_needs() -> None:
    lethal = trigger(THEM, loses(4, {"kind": "opponentsOf", "player": SELF}))
    player = agent()
    assert answer(player, asked(lethal, mine=4, theirs=6, bolts=3, lands=3)) == "bolt0"
    assert "2 times in a row" in why(player)
    # one short: nothing is won by it
    player = agent()
    answer(player, asked(lethal, mine=4, theirs=7, bolts=2, lands=2))
    assert "times in a row" not in why(player)


@pytest.mark.parametrize(("theirs", "wins"), [(STIFLE, False), (COUNTER, True)])
def test_an_answer_to_an_ability_breaks_a_stack_that_was_just_enough(theirs: dict[str, Any], wins: bool) -> None:
    # (a counterspell for spells alone has no ability to answer)
    player = agent(theirs)
    decision = asked(trigger(ME, DRAIN, n=3), mine=10, theirs=3, their_hand=1, their_lands=1)
    tree, root, objects = read(player, decision)
    deal = (Counter({f"hand:opponent:{theirs['name']}": 1}), {"me": [], "opponent": []})
    assert weigh(tree, root, objects, [], [deal]).wins is wins
    # one more than needed, and one answer is not enough
    tree, root, objects = read(player, asked(trigger(ME, DRAIN, n=4), mine=10, theirs=3, their_hand=1, their_lands=1))
    assert weigh(tree, root, objects, [], [deal]).wins


def test_a_large_pile_of_like_objects_is_one_question() -> None:
    player = agent()
    tree, root, objects = read(player, asked(trigger(ME, DRAIN, n=400), mine=10, theirs=500))
    assert len(objects) == 400 and boundaries(objects) == [400]
    acts = [Act("x", "x", tuple(steps)) for steps, _ in tree.coups_rapides("me", root)]
    assert acts and not weigh(tree, root, objects, acts, [(Counter(), {"me": [], "opponent": []})]).acts


def test_an_object_of_theirs_that_is_not_read_keeps_the_pass() -> None:
    player = agent()
    assert answer(player, asked(trigger(THEM, {"kind": "exchangeLife"}), mine=4, theirs=3)) == "pass"
    assert player.value_counters["stack.unread"] == 1


def test_the_rules_alone_say_when_a_stack_wins() -> None:
    def raw(stack: list[dict[str, Any]], mine: int, theirs: int) -> dict[str, Any]:
        return asked(stack, mine=mine, theirs=theirs).game.raw

    assert wins_by_itself(raw(trigger(ME, DRAIN, n=5), 10, 3), ME) == 3
    assert wins_by_itself(raw(trigger(ME, DRAIN, n=2), 10, 3), ME) is None
    # theirs resolves first and kills me; below mine, it is too late
    theirs = trigger(THEM, loses(4, {"kind": "opponentsOf", "player": SELF}))
    assert wins_by_itself(raw([*trigger(ME, DRAIN, n=3), *theirs], 4, 3), ME) is None
    assert wins_by_itself(raw([*theirs, *trigger(ME, DRAIN, n=3)], 4, 3), ME) == 3
    # not read: nothing is promised
    assert wins_by_itself(raw([*trigger(ME, DRAIN, n=3), *trigger(THEM, {"kind": "exchangeLife"})], 4, 3), ME) is None
    each = {"kind": "forEachPlayer", "players": {"kind": "opponentsOf", "player": SELF},
            "effects": [loses(2, {"kind": "boundValue", "id": "quantifiedPlayer"})]}
    assert told(trigger(ME, each)[0], [ME, THEM]).does == {("loseLife", THEM): 2}


def test_the_whole_stack_resolves_on_one_answer_when_the_engine_offers_it() -> None:
    whole = {**PASS, "id": "whole", "decisions": {"passUntilStackResolves": True, "stackObjects": 3}}
    winning = asked(trigger(ME, DRAIN, n=3), mine=10, theirs=3)
    winning.raw["options"].append(whole)
    assert answer(agent(), winning) == "whole"
    # something to do once some have resolved: it stays asked for each
    later = asked(trigger(ME, DRAIN, n=3), mine=10, theirs=6)
    later.raw["options"].append(whole)
    assert answer(agent(), later) == "pass"


def test_a_spell_seen_for_the_first_time_is_weighed_though_the_net_has_only_the_cards_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("deepdeck_examples.net_tree.LARGE", 0)  # (the net with the opponent's whole deck is too large)
    mine = [{**c, "id": f"m{i}", "quantity": 20, "section": "main"} for i, c in enumerate((COUNTER, ISLAND))]
    player = TurnTreeAgent(Stub(), seconds=4.0)
    player.face({ME: mine, THEM: [{**c, "id": f"t{i}", "quantity": 20, "section": "main"} for i, c in enumerate((WURM, ISLAND))]}, [])
    player.use_deck(mine)
    wurm = {"id": "s0", "controller": THEM, "targets": {}, "card": card("w0", WURM, THEM)}
    raw = {**asked([wurm], mine=6, theirs=20, bolts=0, lands=0, their_lands=6).game.raw, "activePlayer": 1}
    raw["players"][0].update(hand=[card("h0", COUNTER, ME)], battlefield=[card("m0", ISLAND, ME)])
    answers = [PASS, {"id": "refuse", "kind": "castSpell", "cardInstanceId": "h0", "label": "Cast Refuse from hand",
                      "targets": {"targetStackObject": {"stackId": "s0"}}}]
    assert answer(player, Decision("d", ME, {"id": "d", "kind": "priority", "options": answers, "playerId": ME}, Game(raw, ME))) == "refuse"
    assert player.value_counters["stack.weighed"] == 1 and not player.value_counters["stack.unread"]


def answering(*hand: dict[str, Any], tapped: bool = False, shown: tuple[dict[str, Any], ...] = (ISLAND,)) -> bool:
    raw = {"stack": [{}], "players": [{"id": ME, "hand": [{"definition": c} for c in hand],
                                      "battlefield": [{**card(f"m{i}", c, ME), "tapped": tapped} for i, c in enumerate(shown)]}]}

    async def ask(_: Any) -> Any:
        return None

    return _may_answer(Decision("d", ME, {"id": "d", "kind": "priority", "options": [PASS], "playerId": ME, "optionsDeferred": True},
                                Game(raw, ME), ask))


def test_a_net_is_made_for_a_spell_only_when_i_may_answer_it() -> None:
    free = {**COUNTER, "rules": [*COUNTER["rules"], {"kind": "keywordAbility", "ability": {"kind": "alternativeCost"}}]}
    fetch = {**ISLAND, "rules": [{"kind": "activatedAbility", "effects": []}]}
    assert answering(COUNTER) and answering(free, tapped=True)
    assert answering(shown=({**WURM, "rules": [{"kind": "activatedAbility", "effects": []}]},))
    assert not answering(COUNTER, tapped=True) and not answering(WURM, ISLAND) and not answering(shown=(fetch,))
