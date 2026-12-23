"""A move made only in a main phase takes no creature in combat (CR 307.1, 511.3): the net does not
hold such a move, and no position it reaches has a creature in combat in a main phase. Hand-built IR."""

from __future__ import annotations

import random
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet
from deepdeck_examples.effect_graph.petri_zones import COMBAT_ZONES

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
DECLARED = {"kind": "castingDeclaration", "decisions": [
    {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
     "candidates": {"kind": "permanents", "where": CREATURE}}]}
TURN = {"kind": "untilEndOfCurrentTurn"}
KILL = [{"kind": "destroyPermanent", "permanent": TARGET}]
VENOM = [{"kind": "grantKeyword", "keyword": "deathtouch", "object": TARGET, "duration": TURN}]


def _creature(name: str, *rules: dict[str, Any], keywords: tuple[str, ...] = ()) -> dict[str, Any]:
    printed = [{"kind": "keywordAbility", "ability": {"kind": k}, "source": SELF} for k in keywords]
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{0}", "power": "2",
            "toughness": "2", "rules": [*printed, *rules]}


def _spell(name: str, kind: str, effects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "types": [kind], "manaCost": "{0}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": DECLARED, "effects": effects}]}


def _ability(condition: dict[str, Any] | None) -> dict[str, Any]:
    return {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{0}"}],
            "declaration": DECLARED, "effects": KILL, **({"activationCondition": condition} if condition else {})}


BEAR = _creature("Bear")
GUARD = _creature("Guard", keywords=("vigilance",))
LANCER = _creature("Lancer", keywords=("doubleStrike",))
AXE, BOLT = _spell("Axe", "Sorcery", KILL), _spell("Bolt", "Instant", KILL)
BREW = _spell("Brew", "Sorcery", VENOM)
SAGE = _creature("Sage", _ability({"kind": "sorceryTiming"}))
MONK = _creature("Monk", _ability({"kind": "duringControllerMainPhase", "player": YOU}))
IMP = _creature("Imp", _ability(None))
MINE, THEIRS = [BEAR, GUARD, LANCER, AXE, BOLT, BREW, SAGE, MONK, IMP], [BEAR, GUARD, LANCER, AXE, BOLT]


SLOW = {"Axe", "Brew", "Sage", "Monk"}  # made in a main phase only


def _in_combat(net: Any, t: Any) -> bool:
    return any(p.split(":", 1)[0] in COMBAT_ZONES and w.constant() for p, w in (*t.inputs, *t.reads))


def test_only_a_move_made_in_combat_aims_at_a_creature_in_combat() -> None:
    net = build_petri_net(MINE, THEIRS)
    moves = [t for t in net.transitions.values() if t.kind in {"cast", "activate"} and _in_combat(net, t)]
    assert {t.card for t in moves} == {"Bolt", "Imp"}
    # out of combat, each still has its targets
    for card in sorted(SLOW):
        assert any(t.card == card and "Bear" in t.id for t in net.transitions.values()), card


def test_the_end_of_combat_takes_every_creature_out_of_it() -> None:
    net = build_petri_net(MINE, THEIRS)
    for player in net.players:
        moved = {a for a, _ in net.transitions[f"pass:{player}:endCombat"].transfers}
        for place in net.places:
            zone, _, rest = place.partition(":")
            if zone in COMBAT_ZONES and rest.count(":"):
                attacks = rest.split(":", 1)[0] == player
                assert (place in moved) == (attacks != (zone == "blocking")), place


def test_an_activation_that_waits_on_the_stack_keeps_its_timing() -> None:
    # the opponent's Bolt may take the target first, so the activation waits on the stack
    net = build_petri_net(MINE, THEIRS)

    def activations(step: str, sorcery: bool) -> dict[str, list[Any]]:
        marking = initial_marking(net, active="me", step=step, life=20)
        marking.update({"window:sorcery:me": 1 if sorcery else 0, "bf:me:Sage": 1, "bf:me:Monk": 1, "bf:me:Imp": 1,
                        "creatures:me": 3, "perms:me": 3, "bf:opponent:Bear": 1, "creatures:opponent": 1,
                        "perms:opponent": 1})
        ready = [t for t in net.enabled_transitions(net.settle(marking)) if t.kind == "activate"]
        return {card: [t for t in ready if t.card == card] for card in ("Sage", "Monk", "Imp")}

    main, fight = activations("main1", True), activations("declareBlockers", False)
    assert all(main.values()) and any("held" in t.provenance for t in main["Sage"])
    assert fight["Imp"] and not fight["Sage"] and not fight["Monk"]
    # and once activated, it resolves without asking for its timing again
    windows = ("phase:", "window:sorcery:")
    for t in (t for card in ("Sage", "Monk") for t in main[card] if "held" in t.provenance):
        assert not [g.place for r in net.resolvers[t.provenance["held"]] for g in r.guards if g.place.startswith(windows)]


@pytest.mark.parametrize("seed", range(6))
def test_no_move_left_out_could_be_made_in_a_position_reached(seed: int, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = set(build_petri_net(MINE, THEIRS).transitions)
    never = PetriNet.never_made
    monkeypatch.setattr(PetriNet, "never_made", lambda self, t: False)
    net = build_petri_net(MINE, THEIRS)
    left_out = [t for t in net.transitions.values() if t.id not in kept]
    refused = {t.id for t in left_out if never(net, t)}
    assert refused
    # the others resolve such moves (or do nothing for them): each waits for a token only moves left out
    # make, or takes a creature in combat for a move made in a main phase, whose step does not end
    # while it waits
    out = {t.id for t in left_out}
    made = {p for t in net.transitions.values() if t.id not in out
            for p in (*(p for p, _ in t.outputs), *(b for _, b in t.transfers))}
    others = [t for t in left_out if t.id not in refused]
    assert not [t.id for t in others if t.card not in SLOW or not (_in_combat(net, t) or any(
        (w.constant() or 0) > 0 and p not in made for p, w in (*t.inputs, *t.reads)))]
    pick = random.Random(seed)
    marking = initial_marking(net, active="me", step="main1", life=20)
    for side in net.players:
        for card in ("Bear", "Guard", "Lancer", *(("Sage", "Monk") if side == "me" else ())):
            marking[f"bf:{side}:{card}"] = 3
        for card in ("Axe", "Bolt"):
            marking[f"hand:{side}:{card}"] = 1
        marking[f"hand:{side}"], marking[f"creatures:{side}"], marking[f"perms:{side}"] = 2, *[15 if side == "me" else 9] * 2
        marking[f"lib:{side}"] = 30
    marking = net.settle(marking)
    fought = mains = 0
    for _ in range(120):
        busy = sum(n for p, n in marking.items() if p.split(":", 1)[0] in COMBAT_ZONES)
        fought += busy > 0
        if any(marking.get(f"window:sorcery:{side}") for side in net.players):
            mains += 1
            assert not busy, {p: n for p, n in marking.items() if n}
        assert not [t.id for t in left_out if net.enabled(marking, t)]
        moves = [t for t in net.enabled_transitions(marking)]
        if not moves:
            break
        # attacks and blocks come first, and most other moves are passes, so that the walks fight
        combat = [t for t in moves if t.kind in {"attack", "block"}]
        passes = [t for t in moves if t.kind == "pass"] if pick.random() < 0.6 else []
        waiting = net.settle(net.fire(marking, pick.choice(combat or passes or moves)))
        assert not [t.id for t in left_out if net.enabled(waiting, t)]  # nor while it waits on the stack
        marking = net.settle(net.resolve_held(waiting))
    assert fought and mains
