"""Which creatures attack and which ones block (`effect_graph/combat_search.py`), on small hand-built positions
(synthetic test cards)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

import pytest
from test_effect_graph_petri_combat import creature
from test_effect_graph_petri_stolen import _earthbender
from test_search_golden import CREATURES, MOUNTAIN, damage_spell

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Holdings
from deepdeck_examples.effect_graph.combat_search import CombatSearch
from deepdeck_examples.effect_graph.deck_lines import Potential
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.resources import Resources
from deepdeck_examples.effect_graph.scenarios import Choice, Line, ScenarioSearch
from deepdeck_examples.effect_graph.win_share import OutOfTime, WinShare

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
BEAR, PUP = creature("Bear", 2, 2), creature("Pup", 1, 1)
LYNX, PLAIN = creature("Lynx", 3, 4, "lifelink"), creature("Plain", 3, 4)
BRUTE = creature("Brute", 5, 5)
ZAP = damage_spell("Zap", 4, CREATURES)
Board = Sequence[dict[str, Any]]


def when(card: dict[str, Any], event: str, *effects: dict[str, Any]) -> dict[str, Any]:
    """`card` with a trigger on its attack (`declaredAttacker`) or on its damage (`combatDamageToPlayer`)."""
    of = {"kind": event, "source" if event == "combatDamageToPlayer" else "object": SELF}
    return {**card, "rules": [*card["rules"], {"kind": "triggeredAbility", "source": SELF, "event": of, "effects": list(effects)}]}


def tokens(count: int) -> dict[str, Any]:
    return {"kind": "createTokens", "controller": ME, "quantity": {"kind": "integer", "value": count}, "token": {
        "name": "Cat", "types": ["Creature"], "subtypes": ["Cat"], "power": 2, "toughness": 2}}


def board(net: Any, active: str, mine: Board, theirs: Board, **places: float) -> dict[str, float]:
    """The declare-attackers step of `active`, these creatures untapped; `__` in a place's name stands for `:`."""
    marking = initial_marking(net, active=active, step="declareAttackers", life=20)
    for side, cards in (("me", mine), ("opponent", theirs)):
        for name, count in Counter(str(c["name"]) for c in cards).items():
            marking[f"bf:{side}:{name}"] = count
        marking[f"creatures:{side}"] = marking[f"perms:{side}"] = len(cards)
        marking[f"lib:{side}:Mountain"] = marking[f"lib:{side}"]  # (what a draw finds)
    marking[f"attacks:{active}"] = marking[f"creatures:{active}"]
    marking.update({p.replace("__", ":"): float(n) for p, n in places.items()})
    return marking


def search(net: Any, marking: dict[str, float], blocks: bool = False, holdings: Holdings | None = None) -> Choice:
    evaluator = WinShare(AndOrSearch(net, "me"), potential=Potential(net, None, clock=True, development=True))
    evaluator.divides = True
    choice = CombatSearch(ScenarioSearch(evaluator)).choose(marking, holdings, blocks=blocks, max_seconds=600)
    assert not choice.cut and choice.best is not None
    return choice


# -- the attack


def attack(mine: Board, theirs: Board, *hand: dict[str, Any], **places: float) -> Choice:
    net = build_petri_net([*mine, *hand, MOUNTAIN], [*theirs, MOUNTAIN])
    held = {f"hand:me:{c['name']}": 1.0 for c in hand}
    return search(net, {**board(net, "me", mine, theirs, hand__me=len(hand), **places), **held})


def names(line: Line) -> Counter[str]:
    return Counter(s.transition.split(":")[2] for s in line.steps if s.transition.startswith("attack:"))


def attackers(choice: Choice) -> Counter[str]:
    assert choice.best is not None
    return names(choice.best)


def everybody(choice: Choice) -> Line:
    return max(choice.lines, key=lambda li: sum(names(li).values()))


@pytest.mark.parametrize("wall", [LYNX, PLAIN], ids=["lifelink", "no lifelink"])
def test_an_attack_that_only_loses_a_creature_is_not_made(wall: dict[str, Any]) -> None:
    choice = attack([BEAR, BEAR, PUP], [wall])
    assert not attackers(choice)
    assert len(choice.lines) == 6  # 0 to 2 Bears, with or without the Pup: each set once, not only all or none
    assert everybody(choice).value < choice.lines[0].value


def test_lifelink_makes_the_same_attack_worse() -> None:
    assert everybody(attack([BEAR, BEAR, PUP], [LYNX])).value < everybody(attack([BEAR, BEAR, PUP], [PLAIN])).value


def test_the_same_attack_is_made_when_it_is_lethal() -> None:
    assert attackers(attack([BEAR, BEAR, PUP], [PLAIN], startLife__opponent=3)) == {"Bear": 2, "Pup": 1}
    # (against lifelink the three blocked damage come back: 3 more attackers' worth is needed)
    assert attackers(attack([BEAR] * 4, [LYNX], startLife__opponent=3)) == {"Bear": 4}


def test_a_defender_at_three_gains_three_as_it_takes_three_and_lives() -> None:
    # combat damage is dealt at once, and lifelink is part of it (CR 510.2, 120.3f)
    net = build_petri_net([BEAR, PUP], [LYNX])
    marking = board(net, "me", [BEAR, BEAR, PUP], [LYNX], startLife__opponent=3)
    evaluator = WinShare(AndOrSearch(net, "me"))
    for move in ("attack:me:Bear", "attack:me:Bear", "attack:me:Pup", "pass:me:declareAttackers"):
        marking = net.fire(marking, move)
    start = evaluator.seat("me").their_moves.settle(marking)
    assert start.get("phase:me:declareBlockers", 0) >= 1
    end, _ = evaluator.fight("me", net.fire(start, "block:me:Bear:opponent:Lynx"), start)
    assert (end["lifeLost:opponent"], end["lifeGained:opponent"]) == (3, 3)
    assert evaluator.result(end, "me") is None


@pytest.mark.parametrize("event", ["declaredAttacker", "combatDamageToPlayer"])
def test_a_trigger_worth_more_than_the_creature_lost_makes_the_attack_right(event: str) -> None:
    # (each creature sets off its own: one of the two is blocked, the other still deals its damage)
    assert attackers(attack([when(BEAR, event, tokens(2))] * 2 + [PUP], [LYNX]))["Bear"] == 2


def test_a_removal_in_hand_with_its_mana_changes_what_the_attack_is_worth() -> None:
    board_ = {"lands__me": 1, "perms__me": 4}
    ready = everybody(attack([BEAR, BEAR, PUP], [LYNX], ZAP, bf__me__Mountain=1, **board_))
    without = attack([BEAR, BEAR, PUP], [LYNX], ZAP, tapped__me__Mountain=1, **board_)
    assert ready.value > everybody(without).value
    assert ready.base is not None and ("me", "answer") in [(e.side, e.what) for e in ready.base.events]
    assert not attackers(without)


def test_with_no_time_at_all_there_is_still_a_choice_between_nobody_and_everybody() -> None:
    net = build_petri_net([BEAR, PUP], [LYNX])
    marking = board(net, "me", [BEAR, BEAR, PUP], [LYNX])
    choice = CombatSearch(ScenarioSearch(WinShare(AndOrSearch(net, "me")))).choose(marking, None, blocks=False, max_seconds=0.0)
    assert choice.cut and choice.best is not None and len(choice.lines) == 2


def test_every_attack_set_is_read_when_there_are_more_than_the_old_cap() -> None:
    six = [creature(f"C{i}", 1, 1) for i in range(6)]
    assert len(attack(six, []).lines) == 2 ** 6


# -- the block


ENGINE = {**creature("Engine", 2, 4), "rules": [{"kind": "staticAbility", "source": SELF, "modifiers": [
    {"kind": "additionalLandPlay", "player": ME, "count": {"kind": "integer", "value": 1}}]}]}


def block(mine: Board, attacker: dict[str, Any], extra: Board = (), holdings: Holdings | None = None, **places: float) -> Choice:
    """`attacker` attacks alone, and I am about to block with `mine`."""
    net = build_petri_net([*mine, *extra, MOUNTAIN], [attacker, MOUNTAIN, ZAP])
    marking = {**board(net, "opponent", mine, [attacker]), **{p.replace("__", ":"): float(n) for p, n in places.items()}}
    marking = net.fire(net.fire(marking, f"attack:opponent:{attacker['name']}"), "pass:opponent:declareAttackers")
    declared = WinShare(AndOrSearch(net, "me")).seat("opponent").their_moves.settle(marking)
    assert declared.get("phase:opponent:declareBlockers", 0) >= 1
    return search(net, declared, blocks=True, holdings=holdings)


def blockers(choice: Choice) -> set[str]:
    assert choice.best is not None and choice.best.base is not None
    return {s.transition.replace("#help", "").split(":")[-1] for s in choice.best.base.events[0].steps}


def test_a_land_that_comes_back_blocks_before_the_creature_that_brings_lands() -> None:
    places = {"lands__me": 1, "creatures__me": 2, "perms__me": 2, "bf__me__Island+earth": 1, "boost__me__Island+earth": 1,
              "tough__me__Island+earth": 1, "startLife__me": 5}
    assert blockers(block([ENGINE], BRUTE, _earthbender(), **places)) == {"Island+earth"}


def test_among_blocks_with_the_same_result_the_cheapest_permanent_is_lost() -> None:
    assert blockers(block([ENGINE, PUP], BRUTE, startLife__me=5)) == {"Pup"}


def test_more_lands_a_turn_are_worth_what_they_let_me_play() -> None:
    plain = {**creature("Plain", 2, 4), "manaCost": ENGINE["manaCost"]}
    giant = {**creature("Giant", 5, 5), "manaCost": "{4}"}
    net = build_petri_net([ENGINE, plain, giant, MOUNTAIN], [BRUTE])
    resources = Resources(net)

    def cards(name: str, lands: int) -> float:
        held = {"hand__me": lands + 2, "hand__me__Mountain": lands, "hand__me__Giant": 2, "lands__me": 1, "bf__me__Mountain": 1}
        return resources.cards({**board(net, "opponent", [ENGINE if name == "Engine" else plain], [], **held),
                                "extraLand:me": float(name == "Engine")}, "me")

    assert cards("Engine", 3) > cards("Plain", 3)


def test_the_engine_blocks_when_its_body_kills_the_attacker_and_lives() -> None:
    assert "Engine" in blockers(block([ENGINE, PUP], creature("Raider", 3, 2)))


def test_no_creature_joins_a_block_that_it_does_not_change() -> None:
    # one Engine is enough against a 1/1: the other creatures stay out of it
    choice = block([ENGINE, BRUTE, creature("Ox", 5, 5)], PUP)
    assert choice.best is not None and choice.best.base is not None
    assert len(choice.best.base.events[0].steps) == 1


def test_the_block_that_survives_is_found_among_many_that_do_not() -> None:
    # at 3 life against four 2/2s: at most one may go through, so three of my four 1/1s must block, one each
    raiders = [creature(f"R{i}", 2, 2) for i in range(4)]
    mine = [creature(f"M{i}", 1, 1) for i in range(4)]
    net = build_petri_net(mine, raiders)
    marking = board(net, "opponent", mine, raiders, startLife__me=3)
    for card in raiders:
        marking = net.fire(marking, f"attack:opponent:{card['name']}")
    evaluator = WinShare(AndOrSearch(net, "me"))
    declared = evaluator.seat("opponent").their_moves.settle(net.fire(marking, "pass:opponent:declareAttackers"))
    grown = CombatSearch(ScenarioSearch(evaluator))
    sets: list[Any] = []
    grown.end = None
    evaluator.block_sets = 0  # (no ready-made block to start from)
    count = 0
    fight = evaluator.fight

    def counted(*args: Any) -> Any:
        nonlocal count
        count += 1
        if count > 60:  # of 5 ** 4 = 625 ways to block
            raise OutOfTime
        return fight(*args)

    evaluator.fight = counted  # type: ignore[method-assign]
    with pytest.raises(OutOfTime):
        grown._block(declared, None, sets)
    assert max(x.bound for x in sets) > -1.0


def raid(raiders: list[Any], mine: list[Any], life: int, *, seconds: float = 0.0) -> tuple[Any, list[Any]]:
    """My block with no time, against `raiders` all attacking me at `life`; and the combats read, in order."""
    net = build_petri_net(mine, raiders)
    marking = board(net, "opponent", mine, raiders, startLife__me=life)
    for card in raiders:
        marking = net.fire(marking, f"attack:opponent:{card['name']}")
    evaluator = WinShare(AndOrSearch(net, "me"))
    declared = evaluator.seat("opponent").their_moves.settle(net.fire(marking, "pass:opponent:declareAttackers"))
    choice = CombatSearch(ScenarioSearch(evaluator)).choose(declared, blocks=True, max_seconds=seconds)
    return choice, choice.lines


def test_with_no_time_at_all_the_block_that_survives_is_already_read() -> None:
    # not blocking loses, and so does every creature on the same attacker: one each is needed
    choice, lines = raid([creature(f"R{i}", 3, 3) for i in range(4)], [creature(f"M{i}", 1, 1) for i in range(4)], 3)
    assert choice.best is not None and choice.best.value > -1.0
    assert len(lines) <= 4  # nobody, the two usual ones, and that one


def test_the_creature_that_alone_can_stop_an_attacker_is_kept_for_it() -> None:
    raiders = [creature("Ground", 5, 5), creature("Bird", 3, 3, "flying")]
    choice, _ = raid(raiders, [creature("Reacher", 1, 1, "reach"), creature("Walker", 1, 1)], 3)
    assert choice.best is not None and choice.best.value > -1.0


def test_with_fewer_blockers_than_attackers_what_each_one_brings_decides() -> None:
    # at 4 life: the 3/3 let through leaves me at 1, the 2/2 strikes twice
    raiders = [creature("Plain", 3, 3), creature("Twice", 2, 2, "doubleStrike")]
    choice, _ = raid(raiders, [creature("Chump", 0, 1)], 4)
    assert choice.best is not None and choice.best.value > -1.0
    assert "Twice" in choice.best.label


def test_shadow_blocks_shadow_only() -> None:
    shade = creature("Shade", 3, 2, "shadow")
    net = build_petri_net([shade, BEAR], [shade, BEAR])
    for attacker in ("Shade", "Bear"):
        for blocker in ("Shade", "Bear"):
            assert (f"block:me:{attacker}:opponent:{blocker}" in net.transitions) == (attacker == blocker)


def test_a_trick_the_attacker_may_hold_weighs_on_the_block_by_its_probability() -> None:
    def value(copies: float, mountain: str = "bf") -> float:
        choice = block([ENGINE], creature("Raider", 3, 2), holdings=Holdings({"Zap": copies}, unseen=10, hand=1),
                       hand__opponent=1, perms__opponent=2, lands__opponent=1, **{f"{mountain}__opponent__Mountain": 1})
        return next(li.value for li in choice.lines if li.label != "no block")

    assert value(8) < value(2) < value(0)
    assert value(8, "tapped") == value(0, "tapped")  # no mana for it: nothing to fear


def test_the_attacker_divides_its_damage_to_kill_as_many_as_it_can() -> None:
    # 4 damage among a 2/2 and two 1/1s: all three die, not one of them four times over (CR 510.1c)
    big = creature("Big", 4, 9)
    net = build_petri_net([big], [BEAR, PUP])
    marking = board(net, "me", [big], [BEAR, PUP, PUP])
    for move in ("attack:me:Big", "pass:me:declareAttackers"):
        marking = net.fire(marking, move)
    evaluator = WinShare(AndOrSearch(net, "me"))
    evaluator.divides = True
    start = evaluator.seat("me").their_moves.settle(marking)
    piled = start
    for move in ("block:me:Big:opponent:Bear", "block:me:Big:opponent:Pup#help", "block:me:Big:opponent:Pup#help"):
        piled = net.fire(piled, move)
    end, _ = evaluator.fight("me", piled, start)
    assert end.get("creatures:opponent", 0) == 0


def test_a_blocker_can_be_removed_before_damage_and_its_attacker_stays_blocked() -> None:
    # CR 506.4, 509.1h: the Lynx is gone, nothing hurts the Bear, nothing goes through
    net = build_petri_net([BEAR, ZAP, MOUNTAIN], [LYNX])
    marking = board(net, "me", [BEAR], [LYNX], hand__me=1, hand__me__Zap=1, bf__me__Mountain=1, lands__me=1)
    evaluator = WinShare(AndOrSearch(net, "me"))
    for move in ("attack:me:Bear", "pass:me:declareAttackers"):
        marking = net.fire(marking, move)
    start = evaluator.seat("me").their_moves.settle(marking)
    blocked = net.fire(start, "block:me:Bear:opponent:Lynx")
    zap = next(t.id for t in net.transitions.values() if t.id.startswith("cast:me:Zap@Lynx:blocking"))
    paid = net.settle(net.fire({**blocked, "mana:me": 1, "mana:me:R": 1}, zap))
    end, _ = evaluator.fight("me", paid, start)
    assert (end["gy:opponent:Lynx"], end["creatures:me"]) == (1, 1)
    assert not end.get("lifeLost:opponent") and not end.get("lifeGained:opponent")
