"""A chosen number (an X) has no maximum but the mana that pays for it: those larger than the ones the net
writes out are made when asked for, the same as if they had been written; and the ones worth trying
first are read backward from what the move is for."""

from __future__ import annotations

import itertools
import pickle
from typing import Any

import pytest

from deepdeck_examples.effect_graph import petri_build_casts
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import pruned
from deepdeck_examples.effect_graph.relevant import postponed
from deepdeck_examples.effect_graph.relevant_numbers import Watch, number_of, order, split
from deepdeck_examples.effect_graph.search import NetSearch, marking_key
from deepdeck_examples.effect_graph.turn_tree import Possibles

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
FOE = {"kind": "opponentsOf", "player": ME}
X = {"kind": "decisionResult", "decisionId": "xValue"}


def _spell(name: str, cost: str, *effects: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": cost,
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


DRAIN = _spell("Drain", "{X}{R}", {"kind": "loseLife", "amount": X, "player": FOE})
SMALL = _spell("Small", "{1}{R}", {"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": ME})
GOLEM: dict[str, Any] = {
    "name": "Golem", "typeLine": "Artifact Creature — Golem", "manaCost": "{X}{X}", "power": "0", "toughness": "0",
    "rules": [{"kind": "replacementEffect", "source": SELF, "event": {"kind": "wouldEnterBattlefield", "object": SELF},
               "replacement": [{"kind": "putEnteringCounters", "counter": "+1/+1", "count": X}]}]}
WOLF = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3", "toughness": "3", "rules": []}
PEAK = {"name": "Peak", "typeLine": "Basic Land — Mountain", "rules": []}


def _marking(net: Any, mana: int, *hand: str, life: int = 20) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=life)
    marking.update({f"hand:me:{name}": 1 for name in hand})
    marking.update({"hand:me": len(hand), "mana:me": mana, "mana:me:R": mana})
    return marking


def _moves(net: Any, marking: dict[str, float]) -> dict[str, Any]:
    mover = Mover(net, "me", relevant=None, own_turn_moves=False)
    return {steps[-1].transition: marking_key(after) for steps, after in mover.moves(marking, forced=False)}


@pytest.mark.parametrize("mana", [3, 9, 24])
def test_the_numbers_made_on_demand_are_those_a_net_that_writes_them_all_has(
        mana: int, monkeypatch: pytest.MonkeyPatch) -> None:
    net = build_petri_net([DRAIN, SMALL, GOLEM], [WOLF])
    monkeypatch.setattr(petri_build_casts, "WRITTEN", 30)
    every = build_petri_net([DRAIN, SMALL, GOLEM], [WOLF])
    assert len(every.transitions) > len(net.transitions)
    marking = _marking(net, mana, "Drain", "Small", "Golem", life=60)
    found = _moves(net, marking)
    assert found == _moves(every, marking)
    assert f"cast:me:Drain:n{mana - 1}" in found and f"cast:me:Golem:x{mana // 2}" in found


def test_a_number_is_a_move_by_its_id_like_the_others() -> None:
    net = build_petri_net([DRAIN], [WOLF])
    listed = len(net.transitions)
    move = net.transitions["cast:me:Drain:n17"]
    assert move.provenance["x"] == 17 and "17" in move.label and move.generic is not None
    assert move.generic[1].value({}) == 17 and len(net.transitions) == listed
    assert "cast:me:Drain:n17@gen:R" in net.transitions and "cast:me:Drainn17" not in net.transitions
    for copy in (pickle.loads(pickle.dumps(net)), pruned(net, set(net.transitions))):
        generic = copy.transitions["cast:me:Drain:n18"].generic
        assert generic is not None and generic[1].value({}) == 18


def test_a_win_that_takes_an_x_above_ten_is_found_and_proved() -> None:
    net = build_petri_net([DRAIN], [WOLF])
    marking = _marking(net, 18, "Drain", life=17)
    search = AndOrSearch(net, "me")
    assert search.prove(marking).status == "proven"
    assert search.prove(_marking(net, 18, "Drain", life=18)).status != "proven"  # one more than the mana pays for
    plan = NetSearch(net, "me").search(marking).plan
    assert [s.transition for s in plan][:1] == ["cast:me:Drain:n17"]


def _useful(mana: int, *hand: str, life: int = 20, taxes: tuple[int, ...] = ()) -> tuple[list[int], list[int]]:
    net = build_petri_net([DRAIN, SMALL], [WOLF])
    mover = Mover(net, "me", relevant=None, own_turn_moves=False)
    marking = _marking(net, mana, *hand, life=life)
    pool = [t for t in net.transitions.values() if t.id.startswith("cast:me:Drain")]
    first, later = split(mover, Watch(net), marking, pool, taxes)
    return [n for t in first if (n := (number_of(t) or ("", -1))[1]) >= 0], [(number_of(t) or ("", -1))[1] for t in later]


def test_the_numbers_worth_trying_come_from_what_the_move_is_for() -> None:
    # the least, the first that takes life, the one that kills, the last that pays for the other card, the most
    first, later = _useful(24, "Drain", "Small", life=14)
    assert first == [0, 1, 14, 21, 23]
    assert sorted(first + later) == list(range(24))  # the others stay, after them
    assert _useful(24, "Drain", life=30, taxes=(3,))[0] == [0, 1, 20, 23]  # mana kept for a tax


VAULT = {"name": "Vault", "typeLine": "Land", "rules": [
    {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
     "effects": [{"kind": "addMana", "mana": "{C}{C}{C}", "player": ME}]}]}
ISLE = {"name": "Isle", "typeLine": "Basic Land — Island", "rules": []}
BLUE = _spell("Blue", "{U}{U}", {"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": ME})


def _in_play(net: Any, lands: dict[str, int], *hand: str) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({f"bf:me:{name}": n for name, n in lands.items()})
    marking.update({f"hand:me:{name}": 1 for name in hand})
    marking.update({"hand:me": len(hand), "lands:me": sum(lands.values()), "perms:me": sum(lands.values())})
    return marking


@pytest.mark.parametrize("lands", [{"Vault": 2, "Isle": 2, "Peak": 1}, {"Vault": 4, "Isle": 2, "Peak": 2}, {"Vault": 1, "Isle": 3, "Peak": 3}])
def test_the_last_number_that_leaves_enough_is_found_whatever_the_lands_tapped(
        lands: dict[str, int], monkeypatch: pytest.MonkeyPatch) -> None:
    net = build_petri_net([DRAIN, BLUE, VAULT, ISLE, PEAK], [WOLF])
    marking = _in_play(net, lands, "Drain", "Blue")
    mover = Mover(net, "me", relevant=None, own_turn_moves=False)
    pool = [t for t in net.transitions.values() if t.id.startswith("cast:me:Drain")]
    with monkeypatch.context() as patch:  # the numbers to read are chosen with no payment made
        patch.setattr(Mover, "best_payment", lambda *_: pytest.fail("a payment was made"))
        assert order(mover, Watch(net), marking, pool).first
    paid = [t for t in pool if mover.can_pay(marking, t)]
    assert len(paid) > 4
    kept = {t.id for t in split(mover, Watch(net), marking, pool)[0]}
    every = [((steps[-1].transition,), net.resolve_held(after)) for steps, after in mover.moves(marking, forced=False, greedy_only=True)
             if steps[-1].transition.startswith("cast:me:Drain")]
    late = postponed(mover, every)
    assert {names[0] for i, (names, _) in enumerate(every) if i not in late} <= kept
    # read one at a time, the moves are the same, those that matter first
    seen = Possibles(net, mover, marking)
    read = []
    for i in itertools.count():
        if i >= len(seen):
            break
        read += [(i, steps[-1].transition) for steps, _ in seen.lire(i)]
    assert len({name for _, name in read}) == len(read)
    drains = {name: i for i, name in read if name.startswith("cast:me:Drain")}
    assert set(drains) == {names[0] for names, _ in every}
    assert all(drains[name] < seen.utiles for name in kept)
