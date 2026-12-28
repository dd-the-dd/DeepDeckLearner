"""The win share of a position (`effect_graph/win_share.py`) and the lines weighed over the
opponent's scenarios (`effect_graph/scenarios.py`), on small hand-built positions (synthetic
test cards)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from test_effect_graph_block_order import at_blocks, blocks
from test_effect_graph_petri_combat import creature, setup, to_step
from test_search_golden import CREATURES, MOUNTAIN, damage_spell

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Expectimax, Holdings
from deepdeck_examples.effect_graph.components import DEFAULTS, EVALUATORS, Evaluator
from deepdeck_examples.effect_graph.deck_lines import DeckLine, DeckLines, Need, Potential, Way
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.scenarios import Choice, Line, ScenarioSearch
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.win_share import LATER, OPEN, OutOfTime, WinShare, put_off

BEAR, PUP = creature("Bear", 2, 2), creature("Pup", 1, 1)
WURM, OX = creature("Wurm", 5, 5), creature("Ox", 5, 5)
GUARD = creature("Guard", 2, 2, "vigilance")
ZAP = damage_spell("Zap", 3, CREATURES)
ALL_OUT = "me attacks with Bear; me attacks with Bear"
LOST_LATER = -1.0 + LATER
"""A loss on their next turn: a turn better than one now."""


def share(net: Any, player: str = "me") -> WinShare:
    found = EVALUATORS["win-share-v1"](AndOrSearch(net, player))
    assert isinstance(found, WinShare)
    return found


def choose(net: Any, marking: dict[str, float], holdings: Holdings | None = None, **options: Any) -> Choice:
    return ScenarioSearch(share(net)).choose(marking, holdings, max_seconds=600, **options)


def values(choice: Choice) -> dict[str, float]:
    return {line.label: round(line.value, 4) for line in choice.lines}


# -- the scale


def test_a_share_is_the_part_of_the_way_to_a_loss_capped_at_one() -> None:
    net, marking = setup({"Bear": (BEAR, 1)}, {"Pup": (PUP, 1)})
    evaluator = share(net)
    root = net.settle({**marking, "startLife:opponent": 10})
    assert evaluator.taken(root, {**root, "lifeLost:opponent": 12}, "opponent") == 1.0  # 12 on 10 life
    assert evaluator.taken(root, {**root, "lifeLost:opponent": 5}, "opponent") == 0.5
    twenty = {**root, "startLife:opponent": 20}
    assert evaluator.taken(twenty, {**twenty, "lifeLost:opponent": 10}, "opponent") == 0.5  # 10 on 20 life
    assert evaluator.taken(root, {**root, "poison:opponent": 5}, "opponent") == 0.5  # 5 of 10 counters
    library = root["libSize:opponent"]
    assert evaluator.taken(root, {**root, "libOut:opponent": library / 4}, "opponent") == 0.25  # cards / library
    # the best route counts, not their sum; life gained moves the threshold away
    assert evaluator.taken(root, {**root, "lifeLost:opponent": 5, "poison:opponent": 2}, "opponent") == 0.5
    assert evaluator.taken(root, {**root, "lifeLost:opponent": 5, "lifeGained:opponent": 5}, "opponent") == 0.0
    # the opponent's share is negative
    assert evaluator.signed(root, {**root, "lifeLost:me": 5}, "me") == -0.25
    assert evaluator.signed(root, {**root, "lifeLost:me": 5, "lifeLost:opponent": 5}, "me") == 0.25


def test_the_routes_are_the_nets_loss_thresholds() -> None:
    net, _ = setup({"Bear": (BEAR, 1)}, {"Pup": (PUP, 1)})
    evaluator = share(net)
    for player in net.players:
        assert {place for place, _ in evaluator.routes[player]} >= {
            f"lifeLost:{player}", f"poison:{player}", f"libOut:{player}"}


def test_a_game_that_is_over_is_worth_one_whatever_was_dealt_before() -> None:
    net, marking = setup({"Bear": (BEAR, 1)}, {"Pup": (PUP, 1)})
    evaluator = share(net)
    root = net.settle(marking)
    lost = {**root, "Lost:me": 1, "lifeLost:opponent": 19}
    assert evaluator.signed(root, lost, "me") == -1.0 and evaluator.signed(root, lost, "opponent") == 1.0
    assert evaluator.signed(root, {**root, "Lost:me": 1, "Lost:opponent": 1}, "me") == 0.0


def test_twelve_damage_into_ten_life_is_the_whole_win() -> None:
    net, marking = setup({"Wurm": (WURM, 1), "Ox": (OX, 1), "Bear": (BEAR, 1)}, {})
    evaluator = share(net)
    reading = evaluator.read({**marking, "startLife:opponent": 10})
    assert reading.value == 1.0
    assert [e.what for e in reading.events] == ["attack"] and reading.events[0].side == "me"
    assert evaluator.win_probability({**marking, "startLife:opponent": 10}, net.settle(marking)) == 1.0
    # 12 on 20 life with nothing to fear: six tenths, and an even position is P(win) one half
    assert evaluator.value(marking) == 0.6
    quiet, still = setup({}, {})
    assert share(quiet).win_probability(still, quiet.settle(still)) == 0.5


def test_the_evaluator_is_registered_and_is_not_a_default() -> None:
    net, _ = setup({"Bear": (BEAR, 1)}, {"Pup": (PUP, 1)})
    search = AndOrSearch(net, "me")
    assert isinstance(EVALUATORS["win-share-v1"](search), Evaluator)
    assert DEFAULTS["evaluator"] == "race-v1" and isinstance(EVALUATORS[DEFAULTS["evaluator"]](search), Expectimax)


# -- the two combats


def race(*, their_life: int, my_life: int = 4, wurm: str = "bf", mine: dict[str, Any] = BEAR,
         zap_in_hand: bool = False) -> tuple[Any, dict[str, float]]:
    """Two 2/2s of mine in main 1, at `my_life`, against a 5/5 (untapped, or `tapped` until its
    turn), an untapped Mountain and one card in the opponent's hand (hidden, or Zap shown)."""
    name = str(mine["name"])
    net = build_petri_net([mine, MOUNTAIN], [WURM, ZAP, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({f"bf:me:{name}": 2, "creatures:me": 2, "perms:me": 2, "startLife:me": my_life,
                    "startLife:opponent": their_life, f"{wurm}:opponent:Wurm": 1, "creatures:opponent": 1,
                    "bf:opponent:Mountain": 1, "lands:opponent": 1, "perms:opponent": 2, "hand:opponent": 1})
    if zap_in_hand:
        marking["hand:opponent:Zap"] = 1
    return net, marking


def test_an_attack_that_does_not_kill_and_leaves_me_dead_scores_below_holding_back() -> None:
    # at 4 life against a 5/5: both 2/2s attacking deal 2 of 20 at best, then nothing blocks the 5/5
    net, marking = race(their_life=20)
    choice = choose(net, marking)
    assert values(choice) == {"no attack": 0.0, "me attacks with Bear": 0.0, ALL_OUT: LOST_LATER}
    assert choice.best is not None and choice.best.label == "no attack" and not choice.best.sure
    all_out = next(line for line in choice.lines if line.label == ALL_OUT)
    assert all_out.base is not None
    assert [(e.side, e.what, e.label) for e in all_out.base.events] == [
        ("opponent", "block", "opponent blocks Bear with Wurm"), ("opponent", "attack", "opponent attacks with Wurm")]


def test_with_no_reply_possible_both_best_lines_are_still_given() -> None:
    net, marking = race(their_life=20)
    told = choose(net, marking).explain()
    json.dumps(told)  # a plain dict
    assert told["model"] == "win-share-v1" and told["move"] == "no attack" and told["value"] == 0.0
    assert told["myLine"] == ["no attack"] and told["theirLine"] == ["no attack"]
    assert [(s["scenario"], s["name"], s["probability"], s["value"]) for s in told["scenarios"]] == [
        (1, "no intervention", 1.0, 0.0)]
    assert [line["line"] for line in told["lines"]] == ["no attack", "me attacks with Bear", ALL_OUT]


def test_a_vigilant_attacker_still_blocks_on_the_swing_back() -> None:
    # the same race with the 5/5 tapped until its turn: the 2/2s deal 4 of 20, and block or not
    plain = choose(*race(their_life=20, wurm="tapped"))
    assert values(plain)[ALL_OUT] == LOST_LATER
    vigilant = choose(*race(their_life=20, wurm="tapped", mine=GUARD))
    best = vigilant.best
    assert best is not None and best.label == "me attacks with Guard; me attacks with Guard" and best.value == 0.2


def test_the_defender_never_puts_every_blocker_on_the_small_attacker() -> None:
    # two 5/5s and a 1/1 into three 2/2s at 10 life: the declaration the score picks stops a 5/5
    net, marking = at_blocks({"Wurm": (WURM, 1), "Ox": (OX, 1), "Pup": (PUP, 1)}, {"Bear": (BEAR, 3)}, life=10)
    choice = ScenarioSearch(share(net, "opponent")).choose(marking, replies=False, max_seconds=600)
    assert choice.best is not None and choice.best.base is not None
    block = choice.best.base.events[0]
    assert (block.side, block.what) == ("opponent", "block")
    declared = blocks(block.steps)
    assert declared["block:me:Wurm:opponent:Bear"] + declared["block:me:Ox:opponent:Bear"] >= 1
    assert choice.best.value > -1.0  # it lives


def test_at_a_priority_what_the_step_declared_stands() -> None:
    # both 2/2s attack a player at 4 with an untapped 5/5, and no block was declared
    net, marking = race(their_life=4)
    declared = to_step(net, dict(marking), "declareAttackers")
    for _ in range(2):
        declared = net.fire(declared, "attack:me:Bear")
    unblocked = to_step(net, declared, "declareBlockers")
    evaluator = share(net)
    assert evaluator.read(unblocked).value == LOST_LATER  # the blocks are still to declare: one is stopped
    assert evaluator.read(unblocked, settled=True).value == 1.0  # I have priority: nothing was blocked
    assert choose(net, unblocked, settled=True).best.value == 1.0  # type: ignore[union-attr]
    # in my declare-attackers step with priority, no attacker is added to the one declared
    one = net.fire(to_step(net, dict(marking), "declareAttackers"), "attack:me:Bear")
    lines = choose(net, one, settled=True).lines
    assert [line.label for line in lines] == ["pass"] and choose(net, one).lines[0].label == "no attack"


# -- scenarios: probability x value


@pytest.mark.parametrize(("holdings", "holds", "move"), [
    (Holdings({"Zap": 1.0}, unseen=20, hand=1), 0.05, ALL_OUT),
    (Holdings({"Zap": 4.0}, unseen=8, hand=4), 0.9857, "no attack"),
])
def test_an_instant_they_may_hold_changes_the_choice_with_its_probability(holdings: Holdings, holds: float,
                                                                         move: str) -> None:
    # they are at 4 with no blocker: both 2/2s are lethal, unless they kill one in response; then
    # the 5/5 swings back into my 4 life with no blocker left
    net, marking = race(their_life=4, wurm="tapped")
    choice = choose(net, marking, holdings)
    assert choice.best is not None and choice.best.label == move
    all_out = next(line for line in choice.lines if line.label == ALL_OUT)
    assert [(s.order, s.answer, round(s.holds, 4), round(s.probability, 4), s.value) for s in all_out.scenarios] == [
        (1, None, 1.0, round(1 - holds, 4), 1.0), (2, "Zap", holds, holds, LOST_LATER)]
    p = holdings.p_holds("Zap")
    assert all_out.value == pytest.approx((1 - p) + p * LOST_LATER)
    assert not all_out.sure and values(choice)["no attack"] == 0.0
    answered = all_out.scenarios[1].reading
    assert [(e.side, e.what) for e in answered.events][:2] == [("opponent", "answer"), ("opponent", "attack")]
    json.dumps(choice.explain())


def test_an_answer_they_show_or_cannot_have_weighs_one_or_nothing() -> None:
    shown = choose(*race(their_life=4, wurm="tapped", zap_in_hand=True))
    assert shown.best is not None and shown.best.label == "no attack"
    assert values(shown)[ALL_OUT] == LOST_LATER
    # full information and no Zap in hand: no answer, the attack wins whatever they do
    net, marking = race(their_life=4, wurm="tapped")
    sure = choose(net, marking)
    assert sure.best is not None and sure.best.label == ALL_OUT and sure.best.sure and sure.best.value == 1.0
    assert [s.order for s in sure.best.scenarios] == [1]
    # a card they may hold but cannot pay for is no scenario either
    tapped = choose(net, {**marking, "bf:opponent:Mountain": 0, "tapped:opponent:Mountain": 1},
                    Holdings({"Zap": 4.0}, unseen=8, hand=4))
    assert tapped.best is not None and tapped.best.label == ALL_OUT
    assert [s.order for s in tapped.best.scenarios if s.order == 2] == []


def test_an_answer_on_their_turn_takes_my_last_blocker() -> None:
    # one 2/2 of mine at 4 life against a 5/5 and a Zap they show: holding back does not save me
    net, marking = race(their_life=20, zap_in_hand=True)
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1})
    choice = choose(net, marking)
    hold = next(line for line in choice.lines if line.label == "no attack")
    assert hold.value == LOST_LATER
    assert [(s.order, s.value) for s in hold.scenarios] == [(1, 0.0), (hold.scenarios[1].order, LOST_LATER)]
    assert hold.scenarios[1].answer == "Zap" and hold.scenarios[1].probability == 1.0


def test_my_own_instant_answers_their_swing_back() -> None:
    # at 2 life with no creature against a 2/2, Zap in hand and a Mountain open: passing is not
    # lost, the 2/2 dies as it attacks
    net = build_petri_net([ZAP, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"startLife:me": 2, "hand:me": 1, "hand:me:Zap": 1, "bf:me:Mountain": 1, "lands:me": 1,
                    "perms:me": 1, "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    choice = choose(net, marking)
    held = next(line for line in choice.lines if line.label == "no attack")
    assert held.value == 0.0 and held.base is not None
    assert [(e.side, e.what) for e in held.base.events] == [("opponent", "attack"), ("me", "answer")]
    assert "Zap" in held.base.events[1].label
    # without the open Mountain the same pass loses
    tapped = choose(net, {**marking, "bf:me:Mountain": 0, "tapped:me:Mountain": 1})
    assert values(tapped)["no attack"] == LOST_LATER


# -- both seats


def _positions() -> list[tuple[WinShare, WinShare, dict[str, float]]]:
    """(the evaluator of each seat, a position): my main phase, an attack being declared, their
    blocks, their own main phase."""
    out: list[tuple[WinShare, WinShare, dict[str, float]]] = []
    for their_life, wurm in ((20, "bf"), (4, "tapped"), (20, "tapped")):
        net, marking = race(their_life=their_life, wurm=wurm)
        mine, theirs = share(net, "me"), share(net, "opponent")
        attacked = net.fire(to_step(net, dict(marking), "declareAttackers"), "attack:me:Bear")
        later = net.settle(marking)  # on to their main phase (their draw made on the way)
        while not later.get("phase:opponent:main1"):
            stepped = mine.advance(later)
            assert stepped is not None
            later = stepped[1]
        out += [(mine, theirs, position)
                for position in (marking, attacked, to_step(net, dict(attacked), "declareBlockers"), later)]
    return out


def test_the_value_is_antisymmetric_between_the_two_seats() -> None:
    seen = set()
    for mine, theirs, marking in _positions():
        value = mine.value(marking)
        assert value == -theirs.value(marking)
        root = mine.net.settle(marking)
        assert mine.win_probability(marking, root) == pytest.approx(1.0 - theirs.win_probability(marking, root))
        seen.add(value)
    assert len(seen) > 2  # (not all the same position)


def test_among_equal_values_the_line_that_deals_the_most_is_played() -> None:
    # their 2/2 is tapped: attacking deals two and takes two back, holding back does neither
    net, marking = setup({"Bear": (BEAR, 1)}, {"Bear": (BEAR, 1)})
    marking["tapped:opponent:Bear"] = marking.pop("bf:opponent:Bear")
    choice = choose(net, marking)
    assert values(choice) == {"no attack": 0.0, "me attacks with Bear": 0.0}
    assert choice.best is not None and choice.best.label == "me attacks with Bear" and choice.best.taken == 0.1


def test_a_reading_the_clock_stops_is_left_out_never_cut_short() -> None:
    net, marking = setup({"Bear": (BEAR, 2)}, {"Pup": (PUP, 1)})
    full = values(choose(net, marking))
    late = ScenarioSearch(share(net)).choose(marking, max_seconds=0.0)
    assert late.truncated and late.best is None and not late.lines
    partial = ScenarioSearch(share(net)).choose(marking, max_seconds=0.02)
    assert all(full[line.label] == round(line.value, 4) for line in partial.lines)


def stops_after(monkeypatch: pytest.MonkeyPatch, step: str, calls: int) -> None:
    """The clock runs out at the call of `ScenarioSearch.<step>` that follows the first `calls`."""
    made = 0
    does = getattr(ScenarioSearch, step)

    def counted(*args: Any) -> None:
        nonlocal made
        made += 1
        if made > calls:
            raise OutOfTime
        does(*args)

    monkeypatch.setattr(ScenarioSearch, step, counted)


def all_out(line: Line) -> bool:
    return line.label == ALL_OUT


def test_a_line_weighed_alone_is_compared_with_no_intervention(monkeypatch: pytest.MonkeyPatch) -> None:
    # the policy wants the attack that leaves me dead: it is weighed first, and the clock stops there
    net, marking = race(their_life=20)
    stops_after(monkeypatch, "_weigh", 1)
    choice = choose(net, marking, prefer=all_out)
    assert choice.truncated and not any(line.weighed for line in choice.lines)
    assert values(choice) == {"no attack": 0.0, "me attacks with Bear": 0.0, ALL_OUT: LOST_LATER}
    assert choice.best is not None and choice.best.label == "no attack"


def test_a_weighed_value_is_not_compared_with_a_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    # lethal unless they hold Zap (likely): weighed, the attack is worth less than holding back's bound
    net, marking = race(their_life=4, wurm="tapped")
    held = Holdings({"Zap": 4.0}, unseen=8, hand=4)
    full = choose(net, marking, held)
    attack = next(line for line in full.lines if line.label == ALL_OUT)
    assert attack.base is not None and attack.value < attack.base.value == 1.0
    stops_after(monkeypatch, "_weigh", 1)
    cut = choose(net, marking, held)
    line = next(line for line in cut.lines if line.label == ALL_OUT)
    assert line.value == 1.0 and not line.weighed and not line.sure and len(line.scenarios) == 1


def test_a_line_read_alone_is_no_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = race(their_life=4, wurm="tapped")  # (attacking with both wins; holding back is read first)
    with monkeypatch.context() as patch:
        stops_after(patch, "_read_alone", 1)
        choice = choose(net, marking)
        assert [line.label for line in choice.lines] == ["no attack"] and choice.best is None
    with monkeypatch.context() as patch:
        stops_after(patch, "_read_alone", 2)
        choice = choose(net, marking)
        assert choice.best is not None and choice.best.label == ALL_OUT


def test_the_rivals_of_a_preferred_move_are_read_before_all_its_lines() -> None:
    def line(label: str, plays: int, early: bool = True) -> Line:
        return Line((), {}, label, plays=plays, early=early)

    lines = [line("hold", 0), line("one", 0, early=False), line("all", 0), line("play", 1), line("play, all", 1),
             line("other", 1), line("play, more", 2), line("play, one", 1, early=False)]
    order = ScenarioSearch._order(lines, [line.label.startswith("play") for line in lines])
    assert [lines[i].label for i in order] == [
        "play", "play, all", "hold", "all", "play, more", "play, one", "other", "one"]


# -- a spell that must have a target


def aimed(name: str, candidates: dict[str, Any], *effects: dict[str, Any]) -> dict[str, Any]:
    """An instant for one red mana with one target it must have."""
    spell = damage_spell(name, 1, candidates)
    spell["rules"][0]["effects"] = list(effects)
    return spell


TARGET = {"kind": "chosenTarget", "id": "target"}
NO = aimed("No", {"kind": "spells"}, {"kind": "counterSpell", "spell": TARGET})
SMALL = aimed("Small", CREATURES, {
    "kind": "conditional", "else": [], "then": [{"kind": "destroyPermanent", "object": TARGET}],
    "condition": {"kind": "compare", "operator": "<=", "left": {"kind": "manaValueOf", "object": TARGET},
                  "right": {"kind": "integer", "value": 2}}})
BOLT = damage_spell("Bolt", 3, {"kind": "anyTarget"})


def holding(spell: dict[str, Any], side: str = "me", **more: float) -> tuple[Any, dict[str, float]]:
    """My main phase, an untapped Mountain a side, `spell` in the hand of `side`."""
    net = build_petri_net([spell, BEAR, MOUNTAIN], [spell, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for player in net.players:
        marking.update({f"bf:{player}:Mountain": 1, f"lands:{player}": 1, f"perms:{player}": 1})
    marking.update({f"hand:{side}": 1, f"hand:{side}:{spell['name']}": 1, **more})
    return net, marking


@pytest.mark.parametrize(("spell", "is_line"), [(NO, False), (SMALL, False), (BOLT, True)])
def test_a_spell_with_nothing_to_target_is_no_line(spell: dict[str, Any], is_line: bool) -> None:
    net, marking = holding(spell)
    name = spell["name"]
    assert f"cast:me:{name}" in net.transitions  # (still a move of the net, for its other readers)
    assert any(f"casts {name}" in label for label in values(choose(net, marking))) is is_line
    theirs = to_step(net, marking, "upkeep", "opponent")
    assert any(f"casts {name}" in label for label in values(choose(net, theirs))) is is_line


@pytest.mark.parametrize(("spell", "is_answer"), [(NO, False), (BOLT, True)])
def test_a_spell_with_nothing_to_target_is_no_answer(spell: dict[str, Any], is_answer: bool) -> None:
    net, marking = holding(spell, "opponent")
    groups = ScenarioSearch(share(net))._answers("opponent", net.settle(marking), None, ("attack", "main"))
    assert [g.label for g in groups] == ([spell["name"]] if is_answer else [])


# -- cards drawn on the way


def glance(cards: int = 1) -> dict[str, Any]:
    """An instant that costs nothing and draws."""
    return {"name": "Glance", "typeLine": "Instant", "manaCost": "{0}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": cards},
                     "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}


def drawing(step: str, *, cards: int = 1, library: int = 50, lines: bool = False,
            investment: bool = True) -> tuple[float, float, float]:
    """On an empty board: (the best value of a line that casts Glance, the value of passing, which may
    still cast it on their turn, the value without Glance in hand)."""
    net = build_petri_net([glance(cards), BEAR, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step=step, life=20, library=library)
    marking.update({"hand:me": 1, "hand:me:Glance": 1, "lib:me:Bear": min(4, library),
                    "lib:me:Mountain": max(0, library - 4)})
    evaluator = share(net)
    if lines:
        bear = DeckLine(("Bear",), (Need((Way("Bear", 0),)),), 0.5)
        evaluator.potential = Potential(net, DeckLines([bear]), clock=True)
    search = ScenarioSearch(evaluator, investment=investment)
    choice = search.choose(marking, settled=True, max_seconds=600)
    cast = [line.value for line in choice.lines if "Glance" in line.label]
    held = [line.value for line in choice.lines if "Glance" not in line.label]
    assert cast and held, values(choice)
    bare = search.choose({**marking, "hand:me": 0, "hand:me:Glance": 0}, settled=True, max_seconds=600)
    assert bare.best is not None
    return max(cast), max(held), bare.best.value


@pytest.mark.parametrize("step", ["upkeep", "main1", "declareAttackers", "main2"])
@pytest.mark.parametrize("cards", [1, 3])
@pytest.mark.parametrize("lines", [False, True])
@pytest.mark.parametrize("investment", [False, True])
def test_a_free_card_is_never_worth_less_than_a_pass(step: str, cards: int, lines: bool, investment: bool) -> None:
    cast, held, without = drawing(step, cards=cards, lines=lines, investment=investment)
    assert cast >= held - 1e-9
    if lines:
        assert cast > without  # one more look at the library for the line's piece


@pytest.mark.parametrize("step", ["main1", "main2"])
def test_a_library_about_to_run_out_is_still_a_way_to_lose(step: str) -> None:
    cast, held, _ = drawing(step, library=3)
    assert held == 0.0 and cast == pytest.approx(-1 / 3)
    cast, held, _ = drawing(step, cards=2, library=1)  # the second draw is from an empty library
    assert held == 0.0 and cast == -1.0


def test_what_a_draw_sets_off_still_counts() -> None:
    net, marking = setup({}, {})
    evaluator = share(net)
    before = net.settle(marking)
    after = {**before, "libOut:me": before.get("libOut:me", 0) + 1, "lifeLost:me": 1}
    root = evaluator.rebased(before, before, (Step("draw:me"), after))
    assert root["libOut:me"] == after["libOut:me"] and root.get("lifeLost:me", 0) == 0
    assert evaluator.signed(root, after, "me") == pytest.approx(-0.05)


def test_a_win_now_is_worth_more_than_the_same_win_a_turn_later() -> None:
    # 2 life left and nothing to block with: attacking wins this turn, and nothing read later is worth as much
    net, marking = setup({"Bear": (BEAR, 1)}, {})
    root = net.settle({**marking, "startLife:opponent": 2})
    choice = choose(net, root)
    assert choice.best is not None and choice.best.label == "me attacks with Bear"
    assert choice.best.value == 1.0 and choice.best.sure
    assert 1.0 > put_off(1.0) > put_off(1.0, 2) > OPEN  # each turn of waiting costs, a win ahead stays a win
    assert -1.0 < put_off(-1.0) < put_off(-1.0, 2)  # and a loss is better late
    # an unfinished game, however far ahead, is worth less than a win read ahead
    assert share(net).signed(root, {**root, "lifeLost:opponent": 1.9999}, "me") <= OPEN
