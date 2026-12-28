"""The compiled integer net (`netkernel`) gives the Python net's results exactly: enabled sets,
firings (key order included), settles, relaxed evaluations and marking keys, on hand-built nets."""

from __future__ import annotations

import random
from typing import Any

import pytest

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.petri import (
    Guard,
    Least,
    Lin,
    PetriNet,
    Transition,
    Unless,
    add_control_net,
    build_petri_net,
    const,
    initial_marking,
    rules_net,
    tokens,
)
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.effect_graph.search import marking_key

built = pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")


@pytest.fixture
def kernel_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netkernel, "ENABLED", True)
    monkeypatch.setattr(netkernel, "KEY", None)


def _features_net() -> PetriNet:
    """Every arc kind the kernel reads: weights of each type, guards both ways, a generic cost,
    a transfer, a reset, a once-only firing and urgent transitions of two priorities."""
    net = rules_net(("me", "you"))
    pump = Lin(1.0, ((1.0, "boost:me", False), (-1.0, "tax:me", True)), floor=0.0)
    net.add(Transition("ramp", "activate", "me", card="Ramp", inputs=[("hand:me:Ramp", const(1))],
                       outputs=[("mana:me", const(2)), ("mana:me:G", const(1)), ("mana:me:R", const(1))]))
    net.add(Transition("big", "cast", "me", card="Big", inputs=[("hand:me:Big", const(1)), ("mana:me:G", const(1))],
                       generic=("me", Lin(3.0, ((-1.0, "cheap:me", False),), floor=0.0)),
                       outputs=[("bf:me:Big", const(1)), ("boost:me", const(2))]))
    net.add(Transition("hit", "activate", "me", card="Big", reads=[("bf:me:Big", const(1))],
                       guards=[Guard("lifeLost:you", "<=", Least(tokens("startLife:you"), const(30))),
                               Guard("boost:me", ">=", const(1))],
                       outputs=[("lifeLost:you", pump), ("dmg:you", Unless("shield:you", tokens("boost:me", 2.0)))],
                       max_fires=3))
    net.add(Transition("swap", "activate", "me", card="Swap", inputs=[("hand:me:Swap", const(1))],
                       transfers=[("gy:me", "hand:me:Ramp")], resets=["boost:me"],
                       outputs=[("cheap:me", const(1))]))
    net.add(Transition("shock", "activate", "you", card="Shock", inputs=[("hand:you:Shock", const(1))],
                       outputs=[("lifeLost:me", const(2)), ("tax:me", const(1))]))
    net.add(Transition("bleed", "rule", None, urgent=True, priority=0, inputs=[("dmg:you", const(1))],
                       outputs=[("lifeLost:you", const(1))]))
    net.add(Transition("burst", "rule", None, urgent=True, priority=1, inputs=[("dmg:you", const(2))],
                       outputs=[("lifeLost:you", const(3))]))
    add_control_net(net)
    return net


def _features_marking(net: PetriNet) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 4, "hand:me:Ramp": 2, "hand:me:Big": 1, "hand:me:Swap": 1, "gy:me": 1.5,
                    "hand:you:Shock": 1, "mana:me": 1, "mana:me:C": 1, "unknown:place": 0.0})
    return marking


FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}
BEAR: dict[str, Any] = {"name": "Grizzly Bears", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def _walk(net: PetriNet, marking: dict[str, float], steps: int, seed: int) -> list[dict[str, float]]:
    """Markings along a random walk (the Python net's moves), settled after each."""
    rng = random.Random(seed)
    seen = [marking]
    for _ in range(steps):
        ready = net.enabled_transitions(marking)
        if not ready:
            break
        marking = net.settle(net.fire(marking, rng.choice(ready)))
        seen.append(marking)
    return seen


def _same(a: dict[str, float], b: dict[str, float]) -> None:
    assert a == b and list(a) == list(b)


def _compare_net(net: PetriNet, markings: list[dict[str, float]]) -> None:
    kernel = netkernel.build_net_kernel(net)
    transitions = list(net.transitions.values())
    for marking in markings:
        assert [t.id for t in kernel.enabled_transitions(marking)] == \
            [t.id for t in net.enabled_transitions(marking)]
        for t in transitions:
            ok = net.enabled(marking, t)
            assert kernel.enabled(marking, t) == ok
            if ok:
                fired = net.fire(marking, t)
                _same(kernel.fire(marking, t), fired)
                _same(kernel.settle(fired), net.settle(fired))
            else:
                with pytest.raises(ValueError):
                    kernel.fire(marking, t.id)
        _same(kernel.settle(marking), net.settle(marking))


def _signature(r: Any) -> tuple[Any, ...]:
    return (r.h, r.hmax, r.actions, r.passes, list(r.plan.items()), r.relevant_cards, r.layers, r.jumps,
            r.capped, r.capped_by)


def _compare_relaxation(net: PetriNet, markings: list[dict[str, float]], monkeypatch: pytest.MonkeyPatch,
                        pumps: list[tuple[str, list[str], list[str]]] | None = None) -> set[str]:
    """Both evaluations of every marking, for both players and both modes (with `pumps`: with
    and without them). Returns the pumps some plan used."""
    used: set[str] = set()
    for budgets in (True, False):
        for player in net.players:
            monkeypatch.setattr(netkernel, "ENABLED", False)
            python = Relaxation(net, player, budgets=budgets)
            monkeypatch.setattr(netkernel, "ENABLED", True)
            compiled = Relaxation(net, player, budgets=budgets)
            assert python.kernel is None and compiled.kernel is not None
            if pumps is not None:
                python.set_pumps(pumps)
                compiled.set_pumps(pumps)
            for marking in markings:
                for omega in (True, False) if pumps is not None else (True,):
                    expected = python.evaluate(marking, omega)
                    assert _signature(compiled.evaluate(marking, omega)) == _signature(expected)
                    used |= {pid for pid, _, _ in pumps or [] if pid in expected.plan}
    return used


@built
def test_every_arc_kind_fires_and_settles_as_in_python(kernel_on: None) -> None:
    net = _features_net()
    markings = _walk(net, _features_marking(net), 60, seed=1)
    burst = {**markings[0], "dmg:you": 5}  # both urgent rules enabled: the higher priority first
    _compare_net(net, [*markings, burst, {**burst, "Alive:me": 0}])


@built
def test_relaxed_evaluations_match_python(kernel_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    net = _features_net()
    markings = _walk(net, _features_marking(net), 30, seed=2)
    _compare_relaxation(net, markings, monkeypatch)


@built
def test_relaxed_evaluations_with_pumps_match_python(kernel_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pump (`Relaxation.set_pumps`) makes the places it grows unbounded once its body has fired:
    the kernel reads it as Python does (budgets, weights reading an unbounded place, the plan)."""
    net = _features_net()
    markings = _walk(net, _features_marking(net), 30, seed=2)
    pumps = [("loop:ramp", ["ramp"], ["boost:me", "mana:me"]),
             ("loop:big", ["big", "ramp"], ["dmg:you", "gy:me", "boost:me"]),
             ("loop:shock", ["shock"], ["tax:me"])]
    used = _compare_relaxation(net, markings, monkeypatch, pumps)
    assert {"loop:ramp", "loop:big"} & used  # a pump ran in some plan


@built
def test_a_built_net_walks_and_evaluates_as_in_python(kernel_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    net = build_petri_net([FOREST] * 20 + [BEAR] * 20, [FOREST] * 20 + [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1", life=6)
    marking.update({"hand:me": 4, "hand:me:Forest": 2, "hand:me:Grizzly Bears": 2,
                    "hand:opponent": 2, "hand:opponent:Grizzly Bears": 2})
    markings = _walk(net, marking, 80, seed=3)
    _compare_net(net, markings[::4])
    _compare_relaxation(net, markings[::8], monkeypatch)


@built
def test_a_cast_worth_more_later_evaluates_as_in_python(kernel_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_effect_graph_petri_spell_mana import BLANK, RITUAL, STORM, _hand

    net = build_petri_net([RITUAL] * 4 + [STORM] * 4, [BLANK] * 10)
    marking = _hand(net, 6, Ritual=2, Storm=1)
    markings = [{**marking, "startLife:opponent": life, "mana:me": mana, "mana:me:B": mana}
                for life in (2, 6, 7, 20) for mana in (1, 4)]
    _compare_relaxation(net, [*markings, *_walk(net, marking, 40, seed=5)[::4]], monkeypatch)
    assert Relaxation(net, "me").evaluate(marking).h == 4


@built
def test_an_unsure_extrapolation_is_capped_as_in_python(kernel_on: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_net_unproven_disproof import slow_producer

    for options in ({}, {"tick": False}, {"reachable": False}):
        net, marking = slow_producer(**options)
        _compare_relaxation(net, [marking], monkeypatch)
    net, marking = slow_producer()
    assert Relaxation(net, "me").evaluate(marking).capped_by == "extrapolation"  # (the kernel's)


@built
def test_the_search_uses_the_kernel_and_keys_stay_the_same(kernel_on: None) -> None:
    net = _features_net()
    relaxation = Relaxation(net, "me")
    assert net.kernel is not None and relaxation.kernel is not None and netkernel.KEY is not None
    marking = {**_features_marking(net), "frac": 1 / 3, "neg": -2.0, "int": 3, "tiny": 1e-12}
    fast = marking_key(marking)
    netkernel.KEY = None
    assert fast == marking_key(marking)
    assert hash(fast) == hash(marking_key(marking))  # a key's job (mypyc's build makes int values floats)


def test_off_by_default_and_python_without_the_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netkernel, "KEY", None)
    monkeypatch.setattr(netkernel, "ENABLED", False)
    net = _features_net()
    assert Relaxation(net, "me").kernel is None and net.kernel is None
    monkeypatch.setattr(netkernel, "ENABLED", True)
    monkeypatch.setattr(netkernel, "_netkernel", None)
    monkeypatch.setattr(netkernel, "_warned", False)
    with pytest.warns(UserWarning, match="not built"):
        relaxation = Relaxation(net, "me")
    assert relaxation.kernel is None and net.kernel is None and netkernel.KEY is None
    assert relaxation.evaluate(_features_marking(net)).h > 0
