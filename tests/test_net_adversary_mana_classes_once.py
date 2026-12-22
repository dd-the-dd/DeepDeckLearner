"""The classes of interchangeable mana abilities (`mana_classes`) are read once per net and player, from the
transitions that touch a source: the same classes as reading every transition of the net each time."""

from __future__ import annotations

import pickle
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from deepdeck_examples.effect_graph import mover as mover_module
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.landmarks import expr_places
from deepdeck_examples.effect_graph.mover import Mover, _form, mana_classes
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Lin,
    PetriNet,
    Transition,
    build_petri_net,
    const,
    initial_marking,
)
from deepdeck_examples.effect_graph.prune import prune

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}


def _source(name: str, *mana: str, creature: bool = False) -> dict[str, Any]:
    body = {"typeLine": "Creature — Elf", "manaCost": "{1}{G}", "power": "1", "toughness": "1"} if creature else \
        {"typeLine": "Land", "manaCost": ""}
    return {"name": name, **body, "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
         "effects": [{"kind": "addMana", "mana": m, "player": YOU}]} for m in mana]}


SPARK: dict[str, Any] = {"name": "Spark", "typeLine": "Instant", "manaCost": "{1}{R}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}
OGRE: dict[str, Any] = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{3}", "power": "3",
                        "toughness": "3", "rules": []}
MINE = [SPARK, _source("Peak", "{R}"), _source("Crag", "{R}"), _source("Pool", "{U}"), _source("Spring", "{U}", "{R}"),
        _source("Brook", "{U}", "{R}"), _source("Tender", "{G}", creature=True), _source("Sprout", "{G}", creature=True)]


def _whole_net_classes(net: PetriNet, mana: Sequence[Transition]) -> list[list[str]]:
    """The classes read as the definition says: a swap of two sources maps the whole net to itself."""
    abilities: dict[str, list[Transition]] = defaultdict(list)
    for m in mana:
        abilities[str(m.card or m.id)].append(m)
    touching: dict[str, set[str]] = defaultdict(set)
    for t in net.transitions.values():
        places = {p for p, _ in [*t.inputs, *t.reads, *t.outputs]} | {g.place for g in t.guards} | set(t.resets) \
            | {p for pair in t.transfers for p in pair}
        for _, w in [*t.inputs, *t.reads, *t.outputs]:
            places |= expr_places(w)
        for p in places:
            for part in p.split(":"):
                if part in abilities:
                    touching[part].add(t.id)
    known = {_form(t) for t in net.transitions.values()}
    groups: list[list[Transition]] = []
    representatives: list[str] = []
    for card in sorted(abilities, key=lambda c: min(m.id for m in abilities[c])):
        mine = sorted(abilities[card], key=lambda m: m.id)
        twin = next((r for r in representatives if all(_form(net.transitions[i], r, card) in known
                                                       for i in touching[r] | touching[card])), None)
        if twin is None:
            representatives.append(card)
            groups += [[m] for m in mine]
            continue
        for m in mine:
            group = next((g for g in groups if str(g[0].card) == twin and _form(g[0]) == _form(m, card, twin)), None)
            if group is None:
                groups.append([m])
            else:
                group.append(m)
    return [[m.id for m in g] for g in groups]


def _mana(net: PetriNet) -> list[Transition]:
    return sorted((t for t in net.transitions.values() if t.kind == "mana" and t.side == "me" and not t.urgent),
                  key=lambda t: t.id)


def _spoiled(case: str) -> PetriNet:
    """The net with one more transition that touches one of two twins by one kind of arc only."""
    net = build_petri_net(MINE, [OGRE])
    extra: dict[str, dict[str, Any]] = {
        "none": {},
        "input": {"inputs": [("bf:me:Crag", const(1))]},
        "read": {"reads": [("tapped:me:Crag", const(1))]},
        "weight": {"outputs": [("drawReq:me", Lin(0.0, ((1.0, "bf:me:Crag", False),)))]},
        "guard": {"guards": [Guard("bf:me:Crag", "<=", const(0))]},
        "reset": {"resets": ["tapped:me:Crag"]},
        "transfer": {"transfers": [("tapped:me:Crag", "bf:me:Crag")]},
        "both": {"inputs": [("bf:me:Crag", const(1)), ("bf:me:Peak", const(1))]},
    }
    if extra[case]:
        net.add(Transition("extra", "activate", "me", "Other", **extra[case]))
    return net


@pytest.mark.parametrize("case", ["none", "input", "read", "weight", "guard", "reset", "transfer", "both"])
def test_the_classes_are_those_of_the_whole_net(case: str) -> None:
    net = _spoiled(case)
    group, groups = mana_classes(net, _mana(net))
    assert [[m.id for m in g] for g in groups] == _whole_net_classes(net, _mana(net))
    assert all(groups[group[m.id]].count(m) == 1 for m in _mana(net))
    twins = group["mana:me:Peak:0"] == group["mana:me:Crag:0"]
    assert twins == (case in {"none", "both"})
    assert group["mana:me:Spring:0"] == group["mana:me:Brook:0"] != group["mana:me:Pool:0"]


def test_one_reading_serves_every_move_generator_of_a_player(monkeypatch: pytest.MonkeyPatch) -> None:
    net = build_petri_net(MINE, [OGRE])
    calls: list[int] = []
    read = mover_module.mana_classes

    def counted(of: PetriNet, mana: Sequence[Transition]) -> Any:
        calls.append(len(mana))
        return read(of, mana)

    monkeypatch.setattr(mover_module, "mana_classes", counted)
    search = AndOrSearch(net, "me")
    assert len(calls) == 2  # mine once, for my two move generators, and the opponent's
    assert search.my_moves.groups is search.all_my_moves.groups
    sent = pickle.loads(pickle.dumps(net))  # as the workers get it
    theirs = AndOrSearch(sent, "me").my_moves
    assert len(calls) == 2
    assert theirs.mana_group == search.my_moves.mana_group
    assert all(m is sent.transitions[m.id] for g in theirs.groups for m in g)


def test_a_net_that_changed_is_read_again() -> None:
    net = build_petri_net(MINE, [OGRE])
    before = Mover(net, "me", relevant=None, own_turn_moves=True).mana_group
    assert before["mana:me:Peak:0"] == before["mana:me:Crag:0"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Peak": 1, "bf:me:Crag": 1, "lands:me": 2})
    small = prune(net, [marking]).net
    assert not small.mana_class_cache  # its own transitions, its own classes
    net.add(replace(net.transitions["mana:me:Crag:0"], id="act:me:Crag:9", kind="activate"))
    after = Mover(net, "me", relevant=None, own_turn_moves=True).mana_group
    assert after["mana:me:Peak:0"] != after["mana:me:Crag:0"]
