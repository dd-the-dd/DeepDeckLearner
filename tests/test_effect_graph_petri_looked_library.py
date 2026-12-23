"""Combat-damage triggers that take cards from the library of the player dealt the damage: "look at
the top three cards of that player's library, exile one of them and put the rest into their
graveyard". Hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
OWNER = {"kind": "ownerOf", "object": {"kind": "candidate"}}
LOOKED = {"kind": "boundObjects", "binding": "looked"}
CHOSEN = {"kind": "decisionResult", "decisionId": "chosen"}
MOTH: dict[str, Any] = {
    "name": "Moth", "typeLine": "Creature — Insect", "manaCost": "{1}{U}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "combatDamageToPlayer", "source": SELF},
               "effects": [
                   {"kind": "lookAtTopCards", "bind": "looked", "count": {"kind": "integer", "value": 3},
                    "zone": {"kind": "library", "player": {"kind": "triggeringPlayer"}}},
                   {"kind": "chooseCards", "id": "chosen", "player": YOU, "from": LOOKED,
                    "count": {"kind": "minimum", "operands": [{"kind": "integer", "value": 1},
                                                              {"kind": "countObjects", "objects": LOOKED}]}},
                   {"kind": "moveCards", "cards": CHOSEN, "to": {"kind": "exile", "player": OWNER, "faceDown": True}},
                   {"kind": "moveCards", "cards": {"kind": "setDifference", "left": LOOKED, "right": CHOSEN},
                    "to": {"kind": "graveyard", "player": OWNER}}]}]}
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}
ELK = {**OX, "name": "Elk", "typeLine": "Creature — Elk"}


def _triggered(library: int, theirs: list[dict[str, Any]], **known: float) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([MOTH] * 20, theirs)
    place = next(p for p in net.places if p.startswith("trig:me:Moth"))
    marking = initial_marking(net, active="me", step="combatDamage")
    marking = {p: n for p, n in marking.items() if not p.startswith(("lib:opponent", "libSize:opponent"))}
    marking.update({place: 1, "bf:me:Moth": 1, "lib:opponent": library})
    marking.update({p.replace("__", ":"): n for p, n in known.items()})
    before = {p: marking.get(p, 0.0) for p in ("lib:me", "libOut:me", "gy:me", "exile:me")}
    move = next(t for t in net.transitions.values() if any(p == place for p, _ in t.inputs) and net.enabled(marking, t))
    after = net.fire(marking, move)
    assert {p: after.get(p, 0.0) for p in before} == before  # my own library is not touched
    return net, after


def test_three_cards_leave_that_player_s_library_one_exiled_two_in_the_graveyard() -> None:
    _, after = _triggered(5, [OX] * 10 + [ELK] * 10)
    assert after.get("lib:opponent") == 2 and after.get("libOut:opponent") == 3
    assert after.get("exile:opponent") == 1 and after.get("gy:opponent") == 2


def test_a_smaller_library_gives_only_what_it_holds() -> None:
    _, two = _triggered(2, [OX] * 10 + [ELK] * 10)
    assert not two.get("lib:opponent") and two.get("libOut:opponent") == 2
    assert two.get("exile:opponent") == 1 and two.get("gy:opponent") == 1
    _, none = _triggered(0, [OX] * 10 + [ELK] * 10)
    assert not none.get("libOut:opponent") and not none.get("gy:opponent") and not none.get("exile:opponent")


def test_a_library_of_one_name_loses_it_by_name() -> None:
    _, after = _triggered(5, [OX] * 20, lib__opponent__Ox=5)
    assert after.get("lib:opponent:Ox") == 2 and after.get("gy:opponent:Ox") == 2
