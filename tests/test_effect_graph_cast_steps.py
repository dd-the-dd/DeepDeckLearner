"""A cast that aims at one creature and sacrifices another, held in the net as steps
(`DEEPDECK_CAST_STEPS`, `effect_graph/cast_steps.py`): the same moves, with the same ids, as the net
that holds one transition per target and creature, and no position with a cast half done. Invented cards."""

from __future__ import annotations

import pickle
from collections.abc import Mapping
from functools import cache
from typing import Any

import pytest

from deepdeck_examples.effect_graph import cast_steps, petri_builder
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.cast_steps import (
    STEP,
    differences,
    find_move,
    held_names,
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


def _reached(net: PetriNet, marking: Mapping[str, float], depth: int, own_turn_moves: bool = False) -> dict[Any, set[Any]]:
    """Each position at most `depth` moves of mine away, with the moves made from it, a move waiting
    on the stack resolved too. The place it waits on is named by what it does (`held_names`)."""
    held = held_names(net)

    def known(m: Mapping[str, float]) -> Any:
        return marking_key({held.get(p, p): v for p, v in m.items()})

    mover = Mover(net, "me", relevant=None, own_turn_moves=own_turn_moves)
    out: dict[Any, set[Any]] = {}
    layer = [dict(marking)]
    for _ in range(depth):
        after = []
        for here in layer:
            if (key := known(here)) in out:
                continue
            moves = mover.moves(here)
            out[key] = {(tuple((s.transition, s.times) for s in steps), known(child)) for steps, child in moves}
            after += [m for _, child in moves for m in (child, net.settle(net.resolve_held(child)))]
        layer = after
    return out


@pytest.mark.parametrize("spell", ["Rite", "Toll"])
def test_the_steps_add_up_to_every_cast_of_the_whole_net(spell: str, capsys: pytest.CaptureFixture[str]) -> None:
    whole, steps = _built(False, spell), _built(True, spell)
    assert split_casts(steps) and not split_casts(whole)
    assert differences(whole, steps) == []  # ids, arcs, guards, limits: every cast, playable now or not
    casts = [t for t in whole.transitions.values() if t.card == spell and t.kind == "cast"]
    held = [t for t in steps.transitions.values() if t.card == spell]
    with capsys.disabled():
        print(f"\n{spell}, five creatures of mine: {len(whole.transitions)} -> {len(steps.transitions)}, casts {len(casts)}, "
              f"variants apart {sum(len(c.apart) for c in split_casts(steps))}, whole {steps.whole_casts}")
    assert len(held) * 2 < len(casts)  # a sum, not a product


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


def test_a_banned_cast_does_not_hide_the_one_that_does_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_CAST_STEPS", "1")
    monkeypatch.setattr(cast_steps, "WORTH", 1.0)  # a small deck
    net = build_petri_net([TOLL, BEAR, OGRE, LANDS[0]] * 4, [BEAR, OGRE] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "bf:me:Ogre": 1, "creatures:me": 2, "perms:me": 2, "hand:me": 1, "hand:me:Toll": 1,
                    "mana:me": 2, "mana:me:R": 2})
    assert split_casts(net)
    mover = Mover(net, "me", relevant=None, own_turn_moves=False)

    def casts() -> dict[str, Any]:  # by id, whichever mana pays the generic part
        return {steps[-1].transition.split("@gen:")[0]: marking_key(child)
                for steps, child in mover.moves(net.settle(marking)) if ":Toll" in steps[-1].transition}

    # destroy the Bear and sacrifice the Ogre, or the other way round: one move
    (first, after), = casts().items()
    mover.banned = {first, f"{first}@gen:R"}
    (other, same), = casts().items()
    assert other != first and same == after


SPIRIT = {"typeLine": "Creature — Spirit", "manaCost": "{G}", "power": "1", "toughness": "1"}


def _chosen(kind: str, name: str, **more: Any) -> dict[str, Any]:
    return {"kind": "castingDeclaration", "decisions": [{"kind": kind, "id": name, "minimum": 1, "maximum": 1, **more}]}


def _held_ability() -> tuple[list[dict[str, Any]], dict[str, float]]:
    """"{T}, sacrifice another creature: draw a card", and a creature whose death puts a creature card of
    my graveyard on top of my library: an answer changes what the ability held draws."""
    altar = {"name": "Altar", **SPIRIT, "rules": [{
        "kind": "activatedAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "paid:0"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [{
            "kind": "chooseObjects", "id": "paid", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
            "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU, "excludeSource": True}}]},
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]}]}
    thief = {"name": "Thief", **SPIRIT, "rules": [
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
         "declaration": _chosen("chooseTargets", "c", candidates={
             "kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": YOU}}),
         "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "c"},
                      "to": {"kind": "library", "player": YOU, "position": "top"}}]},
        {"kind": "keywordAbility", "source": SELF,
         "ability": {"kind": "dredge", "count": {"kind": "integer", "value": 4}}}]}
    return [altar, thief], {"bf:me:Altar": 1, "bf:me:Thief": 1, "bf:me:Bear": 1, "bf:me:Ogre": 1,
                            "creatures:me": 4, "perms:me": 4, "gy:me:Bear": 1, "gy:me": 1}


def _waiting_trigger() -> tuple[list[dict[str, Any]], dict[str, float]]:
    """"Whenever this attacks, you gain 1 life for each creature card in your graveyard"."""
    count = {"kind": "countCards", "where": CREATURE, "zone": {"kind": "graveyard", "player": YOU}}
    chanter = {"name": "Chanter", **SPIRIT, "rules": [{
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "declaredAttacker", "object": SELF},
        "effects": [{"kind": "gainLife", "amount": count, "player": YOU}]}]}
    return [chanter], {"bf:me:Chanter": 1, "bf:me:Bear": 1, "bf:me:Ogre": 1, "creatures:me": 3, "perms:me": 3}


@pytest.mark.parametrize("case", ["ability", "trigger"])
def test_the_same_answers_while_something_of_mine_waits(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    monkeypatch.setattr(cast_steps, "WORTH", 1.0)  # a small deck
    cards, mine = _held_ability() if case == "ability" else _waiting_trigger()
    nets, reached = [], []
    for held in ("0", "1"):
        monkeypatch.setenv("DEEPDECK_CAST_STEPS", held)
        net = build_petri_net([*cards, TOLL, BEAR, OGRE, LANDS[0]] * 4, [BEAR, OGRE] * 8)
        marking = initial_marking(net, active="me", step="main1" if case == "ability" else "declareAttackers", library=12)
        marking.update({**mine, "bf:opponent:Ogre": 1, "creatures:opponent": 1, "perms:opponent": 1, "hand:me": 1,
                        "hand:me:Toll": 1, "mana:me": 2, "mana:me:R": 2})
        if case == "trigger":
            trigger = next(t for t in net.transitions.values() if t.card == "Chanter" and t.kind == "trigger")
            marking.update({trigger.inputs[0][0]: 1, "atk:me:Chanter": 1, "bf:me:Chanter": 0})
        nets.append(net)
        reached.append(_reached(net, marking, 3, own_turn_moves=True))
    assert not nets[1].whole_casts and split_casts(nets[1]) and not split_casts(nets[0])
    assert differences(*nets) == []
    assert reached[0] == reached[1]
    answered = [here for here, moves in reached[1].items() for steps, _ in moves if ":Toll" in steps[-1][0]
                and any(p.startswith(("pending:me", "trig:me")) for p, _ in here)]
    assert answered  # Toll was cast while the ability or the trigger waited


def test_a_cast_that_reads_the_creature_sacrificed_stays_whole() -> None:
    assert not split_casts(_built(True, "Hurl"))
    assert differences(_built(False, "Hurl"), _built(True, "Hurl")) == []


def test_a_cast_whose_variants_are_no_sum_is_built_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    fit = cast_steps._fit
    asked: list[str] = []

    def spoiled(plan: Any, key: Any, group: Any) -> Any:
        """As if a pass had tied one target to one creature, where other variants were not made."""
        asked.append(plan.name)
        variant = next(t for pair, t in group.items() if not cast_steps._explained(plan, *pair))
        variant.outputs.append(("tied", cast_steps.const(1)))
        return fit(plan, key, group)

    monkeypatch.setenv("DEEPDECK_CAST_STEPS", "1")
    monkeypatch.setattr(cast_steps, "_fit", spoiled)
    net = build_petri_net([RITE, *MINE] * 4, [BEAR, OGRE, WOLF] * 7)
    assert asked and set(net.whole_casts) == {"cast:me:Rite"} and not split_casts(net) and "tied" not in net.places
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
        here = steps.settle(steps.resolve_held(here))
    assert AndOrSearch(steps, "me").terminal(here, horizon=True) == "win"


def test_a_search_that_fires_single_transitions_reads_the_whole_net() -> None:
    net = _built(True, "Rite")
    assert not any(STEP in t.provenance for t in NetSearch(net, "me").candidates)
    assert whole_net(whole_net(net)) is not net


MARTYR = _creature("Martyr", 1, 1, {  # when it dies, you gain 1 life
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]})
PILGRIM = _creature("Pilgrim", 1, 1, {  # when it dies, you may pay {1}; if you do, you gain 1 life
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "optionalPayCostPerformEffects", "player": YOU, "declineEffects": [],
                 "cost": {"kind": "payMana", "manaCost": "{1}"}, "effects": [
                     {"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}]})
SNARE = {"name": "Snare", "typeLine": "Instant", "manaCost": "{1}{B}", "rules": [{  # destroy target creature
    "kind": "spellAbility", "source": SELF, "declaration": _chosen("chooseTargets", "target", candidates={
        "kind": "permanents", "where": CREATURE}), "effects": [{"kind": "destroyPermanent", "permanent": TARGET}]}]}
CASES: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]] = {
    # my creatures beside the Bear and the Ogre, the opponent's cards, the classes of casts they make
    "nothing set off": ([], [], {""}),
    "a death trigger": ([MARTYR], [], {"", "~waits~loud"}),
    "a death trigger that asks": ([PILGRIM], [], {"", "~waits~loud"}),
    "a watcher of deaths": ([MOURNER], [], {"~waits~loud"}),
    "undying": ([WOLF], [], {"", "~waits~loud"}),
    "targets the opponent can take": ([MARTYR], [SNARE], {"~waits", "~waits~loud"}),
}


@pytest.mark.parametrize("hold", ["0", "1"])
@pytest.mark.parametrize("case", CASES)
def test_a_cast_that_waits_for_its_costs_triggers_is_split_exactly(
        case: str, hold: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    mine, theirs, classes = CASES[case]
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", hold)
    monkeypatch.setattr(cast_steps, "WORTH", 1.0)  # a small deck
    failed: list[set[str]] = []

    def counted(net: PetriNet, plans: Any) -> set[str]:
        failed.append(cast_steps.split(net, plans))
        return failed[-1]

    monkeypatch.setattr(petri_builder, "split", counted)
    nets, reached = [], []
    for held in ("0", "1"):
        monkeypatch.setenv("DEEPDECK_CAST_STEPS", held)
        failed.clear()
        net = build_petri_net([RITE, BEAR, OGRE, *mine, LANDS[0]] * 4, [*theirs, BEAR, OGRE] * 7)
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"bf:me:Bear": 2, "tapped:me:Ogre": 1, **{f"bf:me:{c['name']}": 1 for c in mine},
                        "creatures:me": 3 + len(mine), "perms:me": 3 + len(mine), "bf:opponent:Ogre": 1,
                        "tapped:opponent:Bear": 1, "creatures:opponent": 2, "perms:opponent": 2,
                        "hand:me": 1, "hand:me:Rite": 1, "mana:me": 3, "mana:me:R": 3})
        nets.append(net)
        reached.append(_reached(net, net.settle(marking), 3))
    whole, steps = nets
    casts = split_casts(steps)
    with capsys.disabled():
        print(f"\n{case}, hold {hold}: {len(whole.transitions)} -> {len(steps.transitions)}, of the card "
              f"{sum(t.card == 'Rite' for t in whole.transitions.values())} -> "
              f"{sum(t.card == 'Rite' for t in steps.transitions.values())}; products {len(casts)}, variants apart "
              f"{sum(len(c.apart) for c in casts)}; builds {len(failed)}, of them failed {sum(map(bool, failed))}")
    assert differences(whole, steps) == []
    assert not steps.whole_casts
    # (one product more for each when {R} pays the generic part)
    assert {c.name.removeprefix("cast:me:Rite").removesuffix("@gen:R") for c in casts} == classes
    assert reached[0] == reached[1]
    cast = [find_move(steps, taps[-1][0]) for moves in reached[1].values() for taps, _ in moves]
    assert any(t is not None and t.kind == "cast" and t.provenance.get("target") == t.provenance.get("sacrifices") == "Bear"
               for t in cast)  # one Bear aimed at, another sacrificed
