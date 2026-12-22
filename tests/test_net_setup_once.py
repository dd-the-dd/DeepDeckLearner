"""A large net's set-up is done once: what a search reads from the whole net is kept with it, sent to
the workers, and read again only when the net grows. Same places, same evaluations, same proofs."""

from __future__ import annotations

import gc
import pickle
from dataclasses import replace
from typing import Any

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples.effect_graph import petri_net, relaxed
from deepdeck_examples.effect_graph.adversarial import KEY_SEEDS, AndOrSearch
from deepdeck_examples.effect_graph.collector import collector_paused
from deepdeck_examples.effect_graph.parallel import ParallelProver
from deepdeck_examples.effect_graph.petri import build_petri_net, dead_places, initial_marking
from deepdeck_examples.effect_graph.proof_tree import APPROX
from deepdeck_examples.effect_graph.prune import prune
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.net_adversary import AdversarialPlannerAgent
from deepdeck_examples.net_planner import NetPlannerAgent

SELF = {"kind": "self"}
SEEDS = (*KEY_SEEDS, APPROX)
ZAP: dict[str, Any] = {"name": "Zap", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": SELF}]}]}
OGRE: dict[str, Any] = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{3}", "power": "3", "toughness": "3",
                        "rules": []}
WALL: dict[str, Any] = {**OGRE, "name": "Wall", "power": "0"}


def _position(life: int = 3) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([ZAP, OGRE], [WALL])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"mana:me": 1, "mana:me:R": 1, "hand:me": 1, "hand:me:Zap": 1, "bf:me:Ogre": 1, "creatures:me": 1,
                    "bf:opponent:Wall": 1, "creatures:opponent": 1, "startLife:opponent": life})
    return net, marking


def _grow(net: Any) -> None:
    cast = next(t for t in net.transitions.values() if t.kind == "cast")
    net.add(replace(cast, id=f"{cast.id}@again"))


def test_the_dead_places_are_read_once_and_again_when_the_net_grows(monkeypatch: Any) -> None:
    net, _ = _position()
    reads = []
    monkeypatch.setattr(petri_net, "dead_places", lambda n, seeds=(): (reads.append(len(n.transitions)), dead_places(n, seeds))[1])
    searches = [AndOrSearch(net, "me"), AndOrSearch(net, "me")]
    assert [s._dead() for s in searches] == [dead_places(net, SEEDS)] * 2 and len(reads) == 1
    _grow(net)
    assert searches[0]._dead() == dead_places(net, SEEDS) and len(reads) == 2


def test_two_searches_share_what_the_relaxation_compiles_but_not_their_pumps() -> None:
    net, marking = _position()
    one, two = Relaxation(net, "me"), Relaxation(net, "me")
    assert one.compiled is two.compiled and Relaxation(net, "opponent").compiled is not one.compiled
    fresh, _ = _position()
    settled = net.settle(marking)
    assert one.evaluate(settled).h == two.evaluate(settled).h == Relaxation(fresh, "me").evaluate(settled).h
    move = next(iter(one.compiled))
    one.set_pumps([("pump", [move], ["mana:me"])])
    assert one.pumps and not two.pumps
    _grow(net)
    assert set(Relaxation(net, "me").compiled) > set(one.compiled)


def test_a_pruned_net_reads_its_own() -> None:
    net, marking = _position()
    AndOrSearch(net, "me")._dead()
    small = prune(net, [net.settle(marking)]).net
    assert small.dead_cache == {} and small.compiled_cache == {}
    assert set(Relaxation(small, "me").compiled) <= set(small.transitions)


def test_a_worker_is_sent_what_was_read_and_not_the_net_it_was_pruned_from() -> None:
    net, marking = _position()
    small = prune(net, [net.settle(marking)]).net
    AndOrSearch(small, "me")

    class Pipe:
        sent: list[Any] = []

        def send(self, message: Any) -> None:
            self.sent.append(message)

    prover = ParallelProver(workers=2)
    prover._conns = [Pipe()]  # type: ignore[list-item]
    prover._send_net(small, "me")
    prover._conns = []
    got = pickle.loads(Pipe.sent[0][1])
    assert got.full is None and got.kernel is None and got.compiled_cache == {}
    assert small.full is net and small.compiled_cache  # the parent keeps its own
    assert got.dead_cache[SEEDS] == (len(small.transitions), dead_places(small, SEEDS))
    assert got.mana_class_cache.keys() == small.mana_class_cache.keys()
    settled = small.settle(marking)
    here, there = (AndOrSearch(n, "me").prove(settled, max_nodes=500, max_seconds=20) for n in (small, got))
    assert here.status == there.status == "proven" and here.nodes == there.nodes


@pytest.mark.parametrize("agent_class", [NetPlannerAgent, AdversarialPlannerAgent])
def test_the_plain_search_is_built_only_when_asked_for(monkeypatch: Any, agent_class: Any) -> None:
    built = []
    compiled = relaxed.Relaxation._compile
    monkeypatch.setattr(relaxed.Relaxation, "_compile", lambda self: (built.append(self.player), compiled(self))[1])
    agent = agent_class(None)
    agent._set_deck([ZAP, OGRE])
    raw = {"players": [{"id": "a", "battlefield": [], "hand": []}, {"id": "b", "battlefield": [], "hand": []}]}
    decision = Decision("d", "a", {"id": "d", "kind": "priority", "playerId": "a", "options": []}, Game(raw, "a"))
    net, search = agent._net(decision)
    assert search is None and not built
    made = agent._net_search(net)
    assert built and made.net is net and agent._net(decision) == (net, made) and agent._net_search(net) is made


@pytest.mark.parametrize("was", [True, False])
def test_the_collector_comes_back_as_it_was(was: bool) -> None:
    before = gc.isenabled()
    try:
        (gc.enable if was else gc.disable)()
        with pytest.raises(ValueError), collector_paused():
            with collector_paused():
                pass
            assert not gc.isenabled()
            raise ValueError
        assert gc.isenabled() is was
    finally:
        (gc.enable if before else gc.disable)()
