"""An activated ability limited to a timing window ("activate only during your turn, before
attackers are declared"; "activate only as a sorcery"): every activation of it is guarded on the
phase token lying in a step the window admits. Hand-built IR."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_fidelity import MOUNTAIN, activated
from test_effect_graph_petri_leaves import BEAR, creature

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
BEFORE_ATTACKS = {"kind": "and", "operands": [
    {"kind": "duringControllerTurn", "player": CONTROLLER},
    {"kind": "duringSteps", "steps": ["untap", "upkeep", "draw", "precombatMain", "beginningOfCombat"]}]}


def _sacrifice_for_life(condition: dict[str, Any]) -> dict[str, Any]:
    return {**activated([{"kind": "sacrificePermanent", "permanent": SELF}],
                        [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 3}}]),
            "activationCondition": condition}


SQUIRE = creature("Squire", 1, 1, _sacrifice_for_life(BEFORE_ATTACKS))
PAGE = creature("Page", 1, 1, _sacrifice_for_life({"kind": "sorceryTiming"}))
HERALD = creature("Herald", 1, 1, _sacrifice_for_life({"kind": "duringSteps", "steps": ["endOfCombat", "endStep"]}))


def _enabled(net: Any, active: str, step: str, sorcery: bool = False) -> set[str]:
    marking = initial_marking(net, active=active, step=step, life=20)
    marking.update({"window:instant:me": 1, "window:sorcery:me": 1 if sorcery else 0,
                    "bf:me:Squire": 1, "bf:me:Page": 1, "bf:me:Herald": 1, "creatures:me": 3, "perms:me": 3,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    return {t if isinstance(t, str) else t.id for t in net.enabled_transitions(marking)}


def _activates(enabled: set[str], card: str) -> bool:
    return any(t.startswith(f"act:me:{card}") for t in enabled)


def test_a_sacrifice_before_attacks_waits_for_its_window() -> None:
    net = build_petri_net([SQUIRE, PAGE, HERALD, MOUNTAIN], [BEAR])
    assert not any(key.startswith("activationCondition:and") for key in net.unclassified)
    assert all(t.guards for t in net.transitions.values() if t.kind == "activate" and t.card == "Squire")
    for step in ("upkeep", "draw", "main1", "beginCombat"):
        assert _activates(_enabled(net, "me", step), "Squire"), step
    for step in ("declareAttackers", "declareBlockers", "combatDamage", "endCombat", "main2", "end"):
        assert not _activates(_enabled(net, "me", step), "Squire"), step
    # during the opponent's turn, even in a step the window names
    assert not _activates(_enabled(net, "opponent", "beginCombat"), "Squire")


def test_a_sorcery_speed_ability_needs_the_sorcery_window() -> None:
    net = build_petri_net([SQUIRE, PAGE, HERALD, MOUNTAIN], [BEAR])
    assert _activates(_enabled(net, "me", "main1", sorcery=True), "Page")
    assert not _activates(_enabled(net, "me", "main1", sorcery=False), "Page")


def test_the_end_of_combat_step_the_engine_never_offers_is_left_out() -> None:
    net = build_petri_net([SQUIRE, PAGE, HERALD, MOUNTAIN], [BEAR])
    assert not any("endOfCombat" in key for key in net.unclassified)
    assert _activates(_enabled(net, "me", "end"), "Herald")
    assert _activates(_enabled(net, "opponent", "end"), "Herald")
    assert not _activates(_enabled(net, "me", "endCombat"), "Herald")
