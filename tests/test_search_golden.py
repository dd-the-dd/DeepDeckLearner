"""Golden values of the search stack: today's verdicts, node counts, moves and values on small
hand-built positions, pinned so a refactor of `adversarial.py`, `petri.py` or the search's parts
(`effect_graph/components.py`) cannot drift unseen.

Each case builds its position from synthetic test cards (the same positions as
`test_net_adversary.py` and `test_effect_graph_loop_acceleration.py`), runs the default parts
(`components.DEFAULTS`) with budgets far above what the case needs (so wall time never cuts a
search), and compares a summary with the value recorded from CI. A change of any value is a
behaviour change: update the value only when that change is intended."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AdversarialResult, Holdings
from deepdeck_examples.effect_graph.components import EVALUATORS, SEARCHES
from deepdeck_examples.effect_graph.petri import (
    Guard,
    PetriNet,
    Transition,
    add_control_net,
    build_petri_net,
    const,
    initial_marking,
    instant_window,
    rules_net,
)


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


def damage_spell(name: str, amount: int, candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": candidates, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


CREATURES = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2)
SLAY = damage_spell("Slay", 5, CREATURES)
ZAP = damage_spell("Zap", 3, CREATURES)


def attackers(mine: list[str], their_life: int) -> tuple[PetriNet, dict[str, float], Holdings | None]:
    """My creatures in main 1 against the opponent's Bear (`test_net_adversary.position`)."""
    net = build_petri_net([WURM, OX, MOUNTAIN], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": their_life})
    return net, marking, None


def against_slay(wurms: int) -> tuple[PetriNet, dict[str, float], Holdings | None]:
    """My Wurms against an opponent at 5 life with Slay and a Mountain (`_against_slay`)."""
    net = build_petri_net([WURM, MOUNTAIN], [BEAR, SLAY, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Wurm": wurms, "creatures:me": wurms, "perms:me": wurms, "startLife:opponent": 5,
                    "hand:opponent:Slay": 1, "hand:opponent": 1, "bf:opponent:Mountain": 1, "lands:opponent": 1,
                    "perms:opponent": 1})
    return net, marking, None


def hidden_zap() -> tuple[PetriNet, dict[str, float], Holdings | None]:
    """My Bear against an opponent at 2 life whose one hidden card may be Zap
    (`answer_position`)."""
    net = build_petri_net([BEAR, MOUNTAIN], [ZAP, MOUNTAIN])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "startLife:opponent": 2,
                    "bf:opponent:Mountain": 1, "lands:opponent": 1, "hand:opponent": 1})
    return net, marking, Holdings({"Zap": 1.0}, unseen=8, hand=1)


def crank(goal: float) -> tuple[PetriNet, dict[str, float], Holdings | None]:
    """A free instant-speed `crank` adds one to a counter; `finish` wins at `goal`
    (`test_effect_graph_loop_acceleration._net`): a pump for loop acceleration."""
    net = rules_net(("me", "you"))
    net.add(Transition("crank", "activate", "me", card="Crank", label="crank",
                       reads=[(instant_window("me"), const(1))], outputs=[("count:me", const(1)), ("used:me", const(1))]))
    net.add(Transition("finish", "activate", "me", card="Finish", label="finish",
                       guards=[Guard("count:me", ">=", const(goal))], outputs=[("lifeLost:you", const(20))]))
    add_control_net(net)
    return net, initial_marking(net, active="me", step="main1"), None


CASES = {
    "two-attackers": (lambda: attackers(["Wurm", "Ox"], 5), 2000),
    "no-lethal": (lambda: attackers(["Wurm"], 20), 2000),
    "slay-one-wurm": (lambda: against_slay(1), 2000),
    "slay-two-wurms": (lambda: against_slay(2), 2000),
    "hidden-zap": (hidden_zap, 2000),
    "crank-50": (lambda: crank(50), 60),
}


def _moves(result: AdversarialResult) -> list[tuple[str, list[str]]]:
    return [(side, [f"{s.transition}x{s.times}" if s.times > 1 else s.transition for s in steps])
            for steps, side in result.line]


def summary(case: str, accelerate: bool) -> dict[str, Any]:
    build, max_nodes = CASES[case]
    net, marking, holdings = build()
    search = SEARCHES["pn-andor"](net, "me")
    search.accelerate = accelerate  # the agent turns it on; pinned here whatever the environment says
    # the values are those of the default switches: another order counts other nodes (the verdicts
    # with the switches on: `test_effect_graph_combat_bound.py`, `test_effect_graph_block_order.py`)
    search.block_order, search.attack_order, search.reply_order, search.proof_gate = "declared", "relaxed", "walk", 0
    search.holdings = holdings
    root = net.settle(marking)
    proof = search.prove(marking, max_nodes=max_nodes, max_seconds=600)
    out: dict[str, Any] = {
        "status": proof.status, "nodes": proof.nodes, "verified": proof.verified,
        "line": _moves(proof), "disproofs": dict(sorted(proof.disproofs.items())),
        "h": [search.h(root).h, search.h(root, theirs=True).h],
    }
    if not case.startswith("crank"):
        evaluator = EVALUATORS["race-v1"](search)
        expectimax = evaluator.run(marking, depth=2, max_seconds=600, max_nodes=400)
        out["leaf"] = round(evaluator.win_probability(root, root), 6)
        out["expectimax"] = {"status": expectimax.status, "nodes": expectimax.nodes,
                             "moves": [(m["move"], m["value"]) for m in expectimax.moves[:4]]}
    return out


INF = float("inf")
PASS_TO_ATTACKS = "pass me main1 -> me beginCombat; pass me beginCombat -> me declareAttackers"
TO_COMBAT = [("me", ["pass:me:main1", "pass:me:beginCombat"]), ("them", [])]
THROUGH_BLOCKS = [("me", ["pass:me:declareAttackers"]), ("them", []), ("me", ["pass:me:declareBlockers"])]

SAME: dict[str, dict[str, Any]] = {
    "two-attackers": {
        "status": "proven", "nodes": 16, "verified": True,
        "line": [*TO_COMBAT, ("me", ["attack:me:Wurm"]), ("me", ["attack:me:Ox"]), *THROUGH_BLOCKS],
        "disproofs": {}, "h": [8, 280], "leaf": 0.99478,
        "expectimax": {"status": "done", "nodes": 2, "moves": [(PASS_TO_ATTACKS, 0.995)]}},
    "no-lethal": {
        "status": "unproven", "nodes": 8, "verified": None, "line": [], "disproofs": {"horizon": 2},
        "h": [80, 280], "leaf": 0.977023,
        "expectimax": {"status": "done", "nodes": 2, "moves": [(PASS_TO_ATTACKS, 0.977)]}},
    "slay-one-wurm": {
        "status": "unproven", "nodes": 3, "verified": None, "line": [], "disproofs": {"extrapolation": 1},
        "h": [8, 129], "leaf": 0.996827,
        "expectimax": {"status": "done", "nodes": 3, "moves": [(PASS_TO_ATTACKS, 0.562)]}},
    "slay-two-wurms": {
        "status": "proven", "nodes": 14, "verified": True,
        "line": [*TO_COMBAT, ("me", ["attack:me:Wurm"]), ("me", ["attack:me:Wurm"]), *THROUGH_BLOCKS],
        "disproofs": {}, "h": [8, 129], "leaf": 0.996827,
        "expectimax": {"status": "done", "nodes": 3, "moves": [(PASS_TO_ATTACKS, 0.997)]}},
    "hidden-zap": {
        "status": "proven", "nodes": 6, "verified": True,
        "line": [*TO_COMBAT, ("me", ["attack:me:Bear"]), *THROUGH_BLOCKS],
        "disproofs": {}, "h": [8, INF], "leaf": 0.996827,
        "expectimax": {"status": "done", "nodes": 3, "moves": [(PASS_TO_ATTACKS, 0.935)]}},
}
"""Cases with no pump: loop acceleration on or off gives the same values."""

GOLDEN: dict[tuple[str, bool], dict[str, Any]] = {
    **{(case, accelerate): values for case, values in SAME.items() for accelerate in (False, True)},
    ("crank-50", False): {"status": "budget", "nodes": 60, "verified": None, "line": [], "disproofs": {},
                          "h": [53, 1326]},
    ("crank-50", True): {"status": "proven", "nodes": 4, "verified": True,
                         "line": [("me", ["crank"]), ("them", []), ("me", ["loop:crankx49"]), ("me", ["finish"])],
                         "disproofs": {}, "h": [4, 1326]},
}
"""Recorded from CI (see the module docstring)."""


@pytest.mark.parametrize(("case", "accelerate"), list(GOLDEN))
def test_the_search_stack_gives_todays_values(case: str, accelerate: bool) -> None:
    observed = summary(case, accelerate)
    assert observed == GOLDEN[(case, accelerate)], f"GOLDEN {case!r} {accelerate}: {observed!r}"
