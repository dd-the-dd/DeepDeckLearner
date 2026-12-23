"""A creature its controller does not own dies: with undying or persist it returns under its
owner's control (CR 702.93a, 702.79a), once; what the net does not read of such a return is
flagged, so no proof rests on it. Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_kinds import counters_in

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}
TURN = {"kind": "untilEndOfCurrentTurn"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _creature(name: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{1}{G}", "power": "2",
            "toughness": "2", "rules": list(rules)}


def _returning(keyword: str) -> dict[str, Any]:
    return _creature("Moss", {"kind": "keywordAbility", "ability": {"kind": keyword}, "source": SELF})


BEAR = _creature("Bear")
EMBER = _creature("Ember", {  # when this dies, return it to its owner's hand at the next end step
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "installDelayedStepTrigger", "step": "endStep", "controller": YOU, "effects": [
        {"kind": "moveCards", "cards": SELF,
         "to": {"kind": "hand", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}]}]})
SEIZE: dict[str, Any] = {  # gain control of target creature until end of turn, untap it, it gains haste
    "name": "Seize", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "gainControlPermanent", "permanent": TARGET, "controller": YOU, "duration": TURN},
                           {"kind": "untapPermanent", "permanent": TARGET},
                           {"kind": "grantKeyword", "keyword": "haste", "object": TARGET, "duration": TURN}]}]}
LIFT: dict[str, Any] = {  # target creature gains flying until end of turn
    "name": "Lift", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF, "declaration": SEIZE["rules"][0]["declaration"],
               "effects": [{"kind": "grantKeyword", "keyword": "flying", "object": TARGET, "duration": TURN}]}]}
NOVA: dict[str, Any] = {  # destroy all creatures
    "name": "Nova", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "destroyPermanent", "permanent": {"kind": "eachPermanent", "where": CREATURE}}]}]}


def _dies(net: Any, side: str, kind: str) -> Any:
    """A creature of `kind` blocks and dies of its damage; the forced triggers then resolve."""
    marking = initial_marking(net, active="opponent" if side == "me" else "me", step="combatDamage")
    marking.update({f"blocking:{side}:{kind}": 1, f"dmg:{side}:{kind}": net.kinds[(side, kind)]["toughness"], f"creatures:{side}": 1, f"perms:{side}": 1})
    return net.settle(net.fire(marking, f"die:{side}:{kind}:blocking"))


def _borrowed(net: Any, side: str, card: str) -> list[str]:
    return [k for (q, k), info in net.kinds.items() if q == side and k.startswith("stolen:") and info.get("card") == card]


@pytest.mark.parametrize(("keyword", "counters"), [("undying", 1), ("persist", -1)])
@pytest.mark.parametrize("side", ["me", "opponent"])
def test_a_creature_returns_to_its_owner_once_whoever_controls_it(side: str, keyword: str, counters: int) -> None:
    net = build_petri_net([SEIZE] * 10 + [LIFT] * 10, [_returning(keyword)] * 10 + [LIFT] * 10)
    kinds = [kind for (q, kind), info in net.kinds.items() if q == side and info.get("card") == "Moss"]
    held = {(counters_in(net, side, kind), "flying" in net.kinds[(side, kind)]["keywords"]) for kind in kinds}
    assert held == {(0, False), (0, True), (counters, False), (counters, True)}
    for kind in kinds:
        after = _dies(net, side, kind)
        back = after.get(f"new:opponent:Moss [{counters}]", 0)
        assert not after.get("perms:me") and not after.get("gy:me") and not after.get("approxBorrowedReturn"), kind
        if counters_in(net, side, kind):  # it had its counter already, a keyword gained since or not
            assert not back and after["gy:opponent:Moss"] == 1 and not after.get("perms:opponent"), kind
        else:
            assert back == 1 and not after.get("gy:opponent:Moss") and after["perms:opponent"] == 1, kind


def test_the_owners_copy_in_the_borrowers_deck_is_not_the_one_that_returns() -> None:
    moss = _returning("undying")
    net = build_petri_net([SEIZE] * 10 + [moss] * 10, [moss] * 20)
    after = _dies(net, "me", _borrowed(net, "me", "Moss")[0])
    assert after["new:opponent:Moss [1]"] == 1 and not after.get("new:me:Moss [1]")
    mine = _dies(net, "me", "Moss")
    assert mine["new:me:Moss [1]"] == 1 and not mine.get("new:opponent:Moss [1]")


def test_a_return_the_net_does_not_order_or_read_is_flagged() -> None:
    # the opponent controls the trigger of my creature they borrowed: they order it
    net = build_petri_net([_returning("undying")] * 20, [SEIZE] * 10 + [BEAR] * 10)
    assert _dies(net, "opponent", _borrowed(net, "opponent", "Moss")[0])["approxBorrowedReturn"] == 1
    # another trigger that moves its own card looks for it in the borrower's graveyard
    net = build_petri_net([SEIZE] * 10 + [BEAR] * 10, [EMBER] * 20)
    assert _dies(net, "me", _borrowed(net, "me", "Ember")[0])["approxBorrowedReturn"] == 1
    assert not _dies(net, "opponent", "Ember").get("approxBorrowedReturn")


@pytest.mark.parametrize(("card", "back"), [(BEAR, None), (_returning("undying"), "Moss [1]"), (_returning("persist"), "Moss [-1]")])
def test_destroy_each_sends_a_borrowed_creature_to_its_owner_who_gets_it_back(card: dict[str, Any], back: str | None) -> None:
    net = build_petri_net([SEIZE] * 10 + [NOVA] * 10, [card] * 20)
    name = card["name"]
    for place in (f"bf:me:{_borrowed(net, 'me', name)[0]}", f"bf:opponent:{name}"):
        side = place.split(":")[1]
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"hand:me": 1, "hand:me:Nova": 1, "mana:me": 1, "mana:me:W": 1, place: 1,
                        f"perms:{side}": 1, f"creatures:{side}": 1})
        after = net.settle(net.fire(marking, "cast:me:Nova"))
        assert not after.get(f"gy:me:{name}") and not after.get("perms:me") and not after.get(place)
        assert after.get(f"gy:opponent:{name}", 0) == after.get("gy:opponent", 0) == (0 if back else 1)
        assert not back or after[f"new:opponent:{back}"] == 1
