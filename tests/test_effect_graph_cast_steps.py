"""A cast that aims at one creature and sacrifices another, held in the net as steps
(`DEEPDECK_CAST_STEPS`, `effect_graph/cast_steps.py`): the same moves, with the same ids, as the net
that holds one transition per target and creature, and no position with a cast half done. Invented cards."""

from __future__ import annotations

import pickle
from collections.abc import Mapping
from functools import cache
from typing import Any

import pytest

from deepdeck_examples.effect_graph import cast_steps
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.cast_steps import (
    STEP,
    differences,
    find_move,
    split_casts,
    steps_of,
    whole_net,
)
from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import prune
from deepdeck_examples.effect_graph.relaxed import INF, Relaxation
from deepdeck_examples.effect_graph.search import NetSearch, marking_key

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}


def _creature(name: str, power: int, toughness: int, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Creature — {name}", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


def _spell(name: str, *effects: dict[str, Any], sacrifice: dict[str, Any] | None = None) -> dict[str, Any]:
    """An instant for {1}{R}: sacrifice a creature as a cost, then `effects` on target creature."""
    return {"name": name, "typeLine": "Instant", "manaCost": "{1}{R}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": list(effects),
        "declaration": {"kind": "castingDeclaration", "additionalCosts": [
            {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost"}, **(sacrifice or {})}],
            "decisions": [
                {"kind": "chooseObjects", "id": "cost", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "controller": YOU, "where": CREATURE}},
                {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                 "candidates": {"kind": "permanents", "where": CREATURE}}]}}]}


def _damage(amount: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "dealDamage", "amount": amount, "recipient": TARGET, "source": SELF}


def _source(name: str, *mana: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Land", "manaCost": "", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
         "effects": [{"kind": "addMana", "mana": m, "player": YOU}]} for m in mana]}


BEAR, OGRE = _creature("Bear", 2, 2), _creature("Ogre", 4, 4)
WOLF = _creature("Wolf", 2, 2, {"kind": "keywordAbility", "ability": {"kind": "undying"}, "source": SELF})
TENDER = _creature("Tender", 1, 1, {  # a creature that makes mana: tapped, then sacrificed
    "kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
    "effects": [{"kind": "addMana", "mana": "{G}", "player": YOU}]})
MOURNER = _creature("Mourner", 1, 3, {  # whenever another creature dies, each opponent loses 1 life
    "kind": "triggeredAbility", "source": SELF,
    "event": {"kind": "permanentDied", "where": CREATURE, "excludeSource": True},
    "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                 "player": {"kind": "opponentsOf", "player": YOU}}]})
RITE = _spell("Rite", _damage({"kind": "integer", "value": 3}))
TOLL = _spell("Toll", {"kind": "destroyPermanent", "permanent": TARGET})
HURL = _spell("Hurl", _damage({"kind": "decisionResult", "decisionId": "thrown"}), sacrifice={"bindPowerAs": "thrown"})
LANDS = [_source("Peak", "{R}"), _source("Grove", "{G}"), _source("Vale", "{R}", "{G}")]
MINE = [BEAR, OGRE, WOLF, TENDER, MOURNER, *LANDS]


@cache
def _built(steps: bool, *spells: str) -> PetriNet:
    cards = {c["name"]: c for c in (RITE, TOLL, HURL)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DEEPDECK_CAST_STEPS", "1" if steps else "0")
        return build_petri_net([*(cards[s] for s in spells), *MINE] * 4, [BEAR, OGRE, WOLF] * 7)


def _position(net: PetriNet, *hand: str, life: int = 20) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    mine = {"bf:me:Bear": 1, "bf:me:Tender": 1, "tapped:me:Wolf": 1, "new:me:Mourner": 1}
    theirs = {"bf:opponent:Ogre": 1, "tapped:opponent:Bear": 1}
    marking.update({**mine, **theirs, "creatures:me": 4, "creatures:opponent": 2, "bf:me:Peak": 1, "bf:me:Vale": 1,
                    "bf:me:Grove": 1, "lands:me": 3, "perms:me": 7, "perms:opponent": 2, "hand:me": len(hand),
                    "startLife:opponent": life, **{f"hand:me:{name}": 1 for name in hand}})
    return net.settle(marking)


def _reached(net: PetriNet, marking: Mapping[str, float], depth: int) -> dict[Any, set[Any]]:
    """Each position at most `depth` moves of mine away, with the moves made from it."""
    mover = Mover(net, "me", relevant=None, own_turn_moves=False)
    out: dict[Any, set[Any]] = {}
    layer = [dict(marking)]
    for _ in range(depth):
        after = []
        for here in layer:
            if (key := marking_key(here)) in out:
                continue
            moves = mover.moves(here)
            out[key] = {(tuple((s.transition, s.times) for s in steps), marking_key(child)) for steps, child in moves}
            after += [child for _, child in moves]
        layer = after
    return out


@pytest.mark.parametrize("spell", ["Rite", "Toll"])
def test_the_steps_add_up_to_every_cast_of_the_whole_net(spell: str) -> None:
    whole, steps = _built(False, spell), _built(True, spell)
    assert split_casts(steps) and not split_casts(whole)
    assert differences(whole, steps) == []  # ids, arcs, guards, limits: every cast, playable now or not
    casts = [t for t in whole.transitions.values() if t.card == spell and t.kind == "cast"]
    held = [t for t in steps.transitions.values() if t.card == spell]
    assert len(held) * 4 < len(casts)  # a sum, not a product


@pytest.mark.parametrize("spell", ["Rite", "Toll"])
def test_each_reachable_position_has_the_same_casts_to_the_same_positions(spell: str) -> None:
    whole, steps = _built(False, spell), _built(True, spell)
    old = _reached(whole, _position(whole, spell), 3)
    new = _reached(steps, _position(steps, spell), 3)
    assert old == new
    first = old[marking_key(_position(whole, spell))]
    assert sum(1 for taps, _ in first if f":{spell}" in taps[-1][0]) > 10


def test_a_step_never_fires_alone() -> None:
    net = _built(True, "Rite")
    rich = {place: 9.0 for place in net.places if not place.startswith(("castStep:", "stack:", "drawReq:"))}
    assert not [t.id for t in net.transitions.values() if STEP in t.provenance and net.enabled(rich, t)]


def test_no_node_of_a_search_holds_an_unfinished_cast(monkeypatch: pytest.MonkeyPatch) -> None:
    results = []
    for held in (False, True):
        net = prune(_built(held, "Rite"), [_position(_built(held, "Rite"), "Rite", life=2)]).net
        seen: list[Mapping[str, float]] = []
        attach = AndOrSearch._attach

        def watched(self: Any, node: Any, steps: Any, child: Any, *rest: Any, seen: Any = seen, attach: Any = attach) -> Any:
            seen.append(child.marking)
            return attach(self, node, steps, child, *rest)

        monkeypatch.setattr(AndOrSearch, "_attach", watched)
        result = AndOrSearch(net, "me").prove(_position(net, "Rite", life=2), max_nodes=400, max_seconds=60)
        monkeypatch.setattr(AndOrSearch, "_attach", attach)
        assert seen and not [p for m in seen for p in m if p.startswith(("castPaid:", "castSac:", "castStep:"))]
        fired = [s.transition for steps, _ in result.line for s in steps]
        assert any(":Rite" in tid for tid in fired)
        assert all(STEP not in net.transitions[tid].provenance for tid in fired)
        results.append(result.status)
    assert results[0] == results[1] == "proven"  # two creatures die, the opponent loses 2 life


def test_a_cast_that_reads_the_creature_sacrificed_stays_whole() -> None:
    assert not split_casts(_built(True, "Hurl"))
    assert differences(_built(False, "Hurl"), _built(True, "Hurl")) == []


def test_a_cast_whose_variants_are_no_sum_is_built_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    fit = cast_steps._fit
    asked: list[str] = []

    def spoiled(plan: Any, suffix: str, group: Any) -> Any:
        """As if a pass had tied one target to one creature, where other variants were not made."""
        asked.append(plan.name)
        variant = next(t for pair, t in group.items() if not cast_steps._explained(plan, pair))
        variant.outputs.append(("tied", cast_steps.const(1)))
        return fit(plan, suffix, group)

    monkeypatch.setenv("DEEPDECK_CAST_STEPS", "1")
    monkeypatch.setattr(cast_steps, "_fit", spoiled)
    net = build_petri_net([RITE, *MINE] * 4, [BEAR, OGRE, WOLF] * 7)
    assert asked and not split_casts(net) and "tied" not in net.places
    assert differences(_built(False, "Rite"), net) == []


def test_a_whole_cast_is_found_by_its_id_in_a_copy_sent_to_a_worker() -> None:
    net = _built(True, "Rite")
    tid = next(split_casts(net)[0].moves()).id
    sent = pickle.loads(pickle.dumps(net))
    assert tid in sent.transitions and sent.transitions[tid] == net.transitions[tid] == find_move(net, tid)
    assert len(steps_of(net, tid)) == 3 and tid not in list(net.transitions)
    assert find_move(net, tid + "?") is None and sent.transitions.get(tid + "?") is None


def test_the_relaxed_value_never_cuts_a_line_that_wins_and_counts_a_cast_once() -> None:
    whole, steps = _built(False, "Rite"), _built(True, "Rite")
    one = [Relaxation(net, "me").evaluate(_position(net, "Rite", life=1)).h for net in (whole, steps)]
    assert one[0] == one[1]  # one sacrifice wins: the cast is one action, not three
    marking = _position(steps, "Rite", life=2)
    result = AndOrSearch(whole, "me").prove(marking, max_nodes=400, max_seconds=60)
    relaxation, here = Relaxation(steps, "me"), marking
    for fired, _ in result.line:
        assert relaxation.evaluate(here).h != INF
        for step in fired:
            for _ in range(step.times):
                here = steps.settle(steps.fire(here, steps.transitions[step.transition]))
    assert AndOrSearch(steps, "me").terminal(here, horizon=True) == "win"


def test_a_search_that_fires_single_transitions_reads_the_whole_net() -> None:
    net = _built(True, "Rite")
    assert not any(STEP in t.provenance for t in NetSearch(net, "me").candidates)
    assert whole_net(whole_net(net)) is not net
