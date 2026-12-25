"""What is looked for once in the whole net (attacks, blocks that may be made, the sources of the answers)
is what a search of the whole net at each position finds. Fixture cards."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Holdings, block_parts
from deepdeck_examples.effect_graph.landmarks import Landmarks
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_zones import sorcery_window
from deepdeck_examples.effect_graph.scenarios import ANSWERS, ScenarioSearch
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.win_share import ATTACK, MAIN, NO_LANDMARKS, Answer, WinShare

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))
Marking = dict[str, float]


@pytest.fixture(scope="module")
def net() -> PetriNet:
    def creatures(deck: str) -> list[dict[str, Any]]:
        return [card for card in (FIXTURE["cards"][name] for name in FIXTURE["decks"][deck])][:9]

    return build_petri_net(creatures("Eldrazi"), creatures("Izzet Delver"))


def positions(net: PetriNet) -> list[Marking]:
    """My declare-attackers step with more and more creatures on both sides."""
    out = []
    kinds = {side: [k for s, k in net.kinds if s == side and f"bf:{side}:{k}" in net.places] for side in net.players}
    for count in range(1, 5):
        marking = initial_marking(net, active="me", step="declareAttackers")
        for side, mine in kinds.items():
            for kind in mine[:count]:
                marking[f"bf:{side}:{kind}"] = 1
                marking[f"creatures:{side}"] = marking.get(f"creatures:{side}", 0) + 1
                marking[f"perms:{side}"] = marking.get(f"perms:{side}", 0) + 1
        marking["attacks:me"] = marking["creatures:me"]
        out.append(marking)
    return out


def natural(s: AndOrSearch, marking: Marking, landmarks: Landmarks) -> list[tuple[tuple[Step, ...], Marking]]:
    """`_natural_block_sets` with every block of the net looked at each time."""
    out = []
    gangs: list[list[Step]] = []
    for gang, chump in ((True, True), (True, False), (False, True), (False, False)):
        current, steps = dict(marking), []
        while options := [t for t in s._blocks if s.net.enabled(current, t) and (chump or s._trade(t) > 0)]:
            t = max(options, key=lambda t: (gang or "#help" not in t.id, s._attacker_power(current, t), s._trade(t), t.id))
            current = s.net.fire(current, t)
            steps.append(Step(t.id))
        if gang:
            gangs.append(steps)
        if steps and (gang or steps != gangs[0 if chump else 1]):
            out.append((tuple(steps), s.their_moves.settle(current)))
    for a in sorted({a for p, a, _, _ in map(block_parts, s._blocks) if f"atk:{p}:{a}" in landmarks.places}):
        if options := [t for t in s._blocks if block_parts(t)[1] == a and s.net.enabled(marking, t)]:
            t = max(options, key=lambda t: (s._trade(t), t.id))
            out.append(((Step(t.id),), s.their_moves.settle(s.net.fire(marking, t))))
    return out


def test_the_natural_blocks_are_those_of_the_whole_net(net: PetriNet) -> None:
    s = AndOrSearch(net, "me")
    attacks = [t for t in net.transitions.values() if t.kind == "attack" and t.side == "me"]
    assert s.attack_moves() == sorted(attacks, key=lambda t: t.id) and s.attack_moves() is s.attack_moves()
    some = 0
    for marking in positions(net):
        declared = s.all_out_attack(marking)
        assert declared is not None
        aims = Landmarks(places=frozenset(p for p in declared[1] if p.startswith("atk:")))
        for landmarks in (NO_LANDMARKS, aims):
            found = s._natural_block_sets(declared[1], landmarks, s._blocks)
            assert found == natural(s, declared[1], landmarks)
            some += len(found)
    assert some > 4


def answers(s: ScenarioSearch, side: str, root: Marking, holdings: Holdings,
            windows: tuple[str, ...]) -> list[tuple[Any, ...]]:
    """`_answers` with every move of the net looked at each time: (label, holds, hand place, the answers)."""
    found: dict[tuple[str, bool], tuple[float, str | None, str | None, list[str], list[str]]] = {}
    for t in s.e.replies(side).choices:
        if t.kind not in ANSWERS or t.id in s.e.net.aimless:
            continue
        hand = f"hand:{side}:{t.card}"
        from_hand = any(p == hand for p, _ in t.inputs)
        shown = not from_hand or root.get(hand, 0.0) >= 1
        holds = 1.0 if shown else holdings.p_holds(str(t.card)) if side == "opponent" else 0.0
        if holds > 0:
            entry = found.setdefault((str(t.card or t.id), from_hand),
                                     (holds, None if shown else hand, hand if from_hand else None, [], []))
            entry[3].append(t.id)
            if sorcery_window(side) not in [p for p, _ in (*t.inputs, *t.reads)]:
                entry[4].append(t.id)
    out = []
    for (label, from_hand), (holds, hidden, place, every, instant) in found.items():
        ways = [(w, instant if w == ATTACK else every if from_hand else []) for w in windows]
        if made := [Answer(side, w, tuple(ids), label, hidden) for w, ids in ways if ids]:
            out.append((label, holds, place, made))
    return sorted(out, key=lambda g: (-g[1], g[0]))


def test_the_answers_follow_the_hand_and_the_holdings_of_each_position(net: PetriNet) -> None:
    kept = ScenarioSearch(WinShare(AndOrSearch(net, "me")), max_answers=1000)
    cards = [name.split(":", 1)[1] for name in net.cards if name.startswith("opponent:")]
    some = 0
    for held, shown in ((cards[:3], cards[4:6]), (cards[2:], []), ([], cards), (cards, cards[:1])):
        holdings = Holdings({c: 1.0 + i for i, c in enumerate(held)}, unseen=40, hand=3)
        root = {**positions(net)[0], **{f"hand:opponent:{c}": 1.0 for c in shown}}
        for side in ("me", "opponent"):
            groups = kept._answers(side, root, holdings, (ATTACK, MAIN))
            assert [(g.label, g.holds, g.hand, g.answers) for g in groups] == \
                answers(kept, side, root, holdings, (ATTACK, MAIN))
            some += len(groups)
    assert some > 4
