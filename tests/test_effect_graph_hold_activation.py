"""An activated ability kept on the stack while I answer it (`DEEPDECK_HOLD_PRIORITY`), read from
hand-built Engine IR: "{T}, sacrifice two other creatures: target players each lose 2 life and
sacrifice a creature; add {B}{B} and draw a card", and a creature whose death puts a creature card
on top of my library and that has dredge."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ONE, TWO = {"kind": "integer", "value": 1}, {"kind": "integer", "value": 2}


def _creature(name: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Spirit", "manaCost": "{G}", "power": "1", "toughness": "1",
            "rules": list(rules)}


def _each(bind: str, effect: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "forEachPlayer", "bind": bind, "players": {"kind": "chosenTargets", "id": "who"},
            "effects": [{**effect, "performer": {"kind": "boundValue", "id": bind}, "player": YOU}]}


CLERIC = _creature("Cleric", {
    "kind": "activatedAbility", "source": SELF,
    "costs": [{"kind": "tap", "object": SELF}, *({"kind": "sacrificePermanent", "permanent": {
        "kind": "chosenObject", "id": f"paid:{i}"}} for i in (0, 1))],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseObjects", "id": "paid", "quantity": {"kind": "exactly", "value": TWO},
         "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU, "excludeSource": True}},
        {"kind": "chooseTargets", "id": "who", "minimum": 0, "maximum": {"kind": "countPlayers"},
         "candidates": {"kind": "players"}}]},
    "effects": [_each("a", {"kind": "loseLife", "amount": TWO}),
                _each("b", {"kind": "sacrificePermanents", "count": ONE, "where": CREATURE}),
                {"kind": "addMana", "mana": "{B}{B}", "player": YOU}, {"kind": "drawCards", "count": ONE, "player": YOU}]})
DREDGE = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "dredge", "count": {"kind": "integer", "value": 4}}}
THIEF = _creature("Thief", {
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "declaration": {"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseTargets", "id": "c", "minimum": 1, "maximum": 1,
        "candidates": {"kind": "cards", "where": CREATURE, "zone": {"kind": "graveyard", "player": YOU}}}]},
    "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "c"},
                 "to": {"kind": "library", "player": YOU, "position": "top"}}]}, DREDGE)
FODDER, KNIGHT = _creature("Fodder"), _creature("Knight")
BLANK = {"name": "Blank", "typeLine": "Sorcery", "manaCost": "{9}", "rules": []}


def _position(thief: dict[str, Any] = THIEF, fodder: int = 2) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([CLERIC] * 2 + [thief] + [FODDER] * 2 + [BLANK] * 12, [KNIGHT] * 4)
    marking = initial_marking(net, active="me", step="main1", library=12)
    mine = 3 + fodder
    marking.update({"bf:me:Cleric": 2, "bf:me:Thief": 1, "bf:me:Fodder": fodder, "creatures:me": mine, "perms:me": mine,
                    "lib:me:Blank": 12, "bf:opponent:Knight": 4, "creatures:opponent": 4, "perms:opponent": 4})
    return net, marking


def _holds(net: Any) -> list[str]:
    return [t.id for t in net.transitions.values() if t.provenance.get("paid")]


def _moves(net: Any, marking: dict[str, float]) -> dict[str, dict[str, float]]:
    return {steps[-1].transition: child for steps, child in Mover(net, "me", relevant=None, own_turn_moves=True).moves(marking)}


def _theirs(net: Any, marking: dict[str, float]) -> dict[str, float]:
    """The opponent makes the sacrifices it owes."""
    while marking.get("edict:opponent"):
        marking = net.settle(net.fire(marking, next(t for t in net.transitions.values()
                                                    if t.provenance.get("edict") and net.enabled(marking, t))))
    return marking


def test_an_answer_pays_with_the_first_ones_source_and_each_draw_takes_its_card(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    net, marking = _position()
    offered = _moves(net, marking)
    held = {t for t in offered if net.transitions[t].provenance.get("paid")}
    # only a hold that leaves the other Cleric two creatures to answer with
    assert held and {tuple(net.transitions[t].provenance["sacrificed"]) for t in held} <= {("Fodder", "Fodder"), ("Fodder", "Thief")}
    first = next(t for t in held if net.transitions[t].provenance["sacrificed"] == ["Fodder", "Fodder"])
    waiting = offered[first]
    assert waiting["gy:me:Fodder"] == 2 and waiting["tapped:me:Cleric"] == 1  # the costs are paid
    assert not waiting.get("mana:me") and not waiting.get("lifeLost:opponent") and not waiting.get("edict:opponent")
    kinds = {net.transitions[t].kind for t in _moves(net, waiting)}
    assert "resolve" in kinds and not kinds & {"pass", "attack", "land"}  # the step does not end
    # the answer: the other Cleric, with the first one (tapped) and the Thief
    answered = next(child for t, child in _moves(net, waiting).items() if net.transitions[t].kind == "activate"
                    and sorted(net.transitions[t].provenance["sacrificed"]) == ["Cleric", "Thief"]
                    and child.get("tapped:me:Cleric") == 1)
    assert not answered.get("lifeLost:opponent")  # its cost set off a trigger, which is above it
    triggers = _moves(net, answered)
    assert {net.transitions[t].kind for t in triggers} == {"trigger"}  # the death trigger resolves first
    on_top = next(child for t, child in triggers.items() if net.transitions[t].provenance.get("toTop") == "Cleric")
    assert net.waiting(on_top) and "resolve" not in {net.transitions[t].kind for t in _moves(net, on_top)}
    on_top = _theirs(net, net.resolve_held(on_top))
    assert on_top["lifeLost:opponent"] == 2
    draws = _moves(net, on_top)
    assert "resolve" not in {net.transitions[t].kind for t in draws}  # the later ability is done first
    drawn = next(child for t, child in draws.items() if net.transitions[t].kind == "draw")
    assert drawn["hand:me:Cleric"] == 1 and drawn["mana:me"] == 2
    resolved = _theirs(net, next(child for t, child in _moves(net, drawn).items() if net.transitions[t].kind == "resolve"))
    assert resolved["lifeLost:opponent"] == 4 and resolved["mana:me"] == 4 and resolved["bf:opponent:Knight"] == 2
    back = next(child for t, child in _moves(net, resolved).items() if net.transitions[t].kind == "dredge")
    assert back["hand:me:Thief"] == back["hand:me:Cleric"] == 1 and not back.get("stack:me")


def test_nothing_is_held_when_no_answer_changes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    net, _ = _position()
    assert not _holds(net)  # the switch is off by default
    monkeypatch.setenv("DEEPDECK_HOLD_PRIORITY", "1")
    net, _ = _position(_creature("Thief"))  # no death trigger, no dredge: the draws take what they take
    assert not _holds(net)
    net, marking = _position(fodder=1)  # two creatures paid: the other Cleric cannot answer
    assert _holds(net) and not any(net.transitions[t].provenance.get("paid") for t in _moves(net, marking))
