"""No position reached through an approximation that may favour me (`approx…` places) is won, an
answer of the opponent's the net leaves unread included; a harmless approximation only flags the
proof. Invented cards, hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, mark_approximate
from deepdeck_examples.net_adversary import proof_approximations

BOLT: dict[str, Any] = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}", "power": "2", "toughness": "2", "rules": []}


SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
SHIELD = {"kind": "preventDamage", "amount": {"kind": "all"}, "nextTimeOnly": True, "recipient": YOU,
          "duration": {"kind": "untilEndOfCurrentTurn"}}
GAIN = {"kind": "gainLife", "player": YOU, "amount": {"kind": "integer", "value": 1}}
LOOK = {"kind": "scry", "player": YOU, "amount": {"kind": "integer", "value": 1}}
LIMIT = {"kind": "restrictPlayerActions", "duration": {"kind": "untilEndOfCurrentTurn"}}


def _warder(*effects: dict[str, Any]) -> dict[str, Any]:
    """A creature with "{T}: <effects>"."""
    return {"name": "Warder", "typeLine": "Creature — Test", "manaCost": "{1}", "power": "0", "toughness": "4",
            "rules": [{"kind": "activatedAbility", "source": SELF, "effects": list(effects),
                       "costs": [{"kind": "tap", "object": SELF}]}]}


def _prove(net: Any, *, theirs: dict[str, float]) -> tuple[AndOrSearch, Any]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me:Bolt": 1, "hand:me": 1, "bf:me:Mountain": 1, "lands:me": 1,
                    "startLife:opponent": 3, "creatures:opponent": 1, "perms:opponent": 1, **theirs})
    search = AndOrSearch(net, "me")
    return search, search.prove(marking, max_nodes=2000, max_seconds=10)


def _loosely_read(reason: str | None) -> tuple[AndOrSearch, Any]:
    net = build_petri_net([BOLT, MOUNTAIN], [BEAR])
    for t in [t for t in net.transitions.values() if t.card == "Bolt"] if reason else []:
        net.add(mark_approximate(net, net.transitions.pop(t.id), str(reason), "read loosely"))
    return _prove(net, theirs={"bf:opponent:Bear": 1})


def test_a_win_through_an_approximation_that_may_favour_me_is_no_proof() -> None:
    _, result = _loosely_read("Test")
    assert result.status == "unproven"  # nor a proof of the loss
    assert result.disproofs["approxTest"] >= 1  # and it says why


def test_a_harmless_approximation_only_flags_the_proof() -> None:
    search, result = _loosely_read("Counters")
    assert result.status == "proven"
    assert proof_approximations(search.proof_nodes(result.root)) == ["approxCounters"]
    search, result = _loosely_read(None)
    assert result.status == "proven" and proof_approximations(search.proof_nodes(result.root)) == []


@pytest.mark.parametrize(("effects", "place"), [
    ((SHIELD,), "approxUnreadPreventDamage"),
    ((GAIN, SHIELD), "approxUnreadPreventDamage"),  # read in part only
    ((LIMIT,), "approxUnreadRestrictPlayerActions"),
])
def test_no_win_while_they_may_use_an_ability_the_net_does_not_read(effects: Any, place: str) -> None:
    net = build_petri_net([BOLT, MOUNTAIN], [_warder(*effects), BEAR])
    _, result = _prove(net, theirs={"bf:opponent:Warder": 1})
    assert result.status == "unproven" and result.disproofs[place] >= 1
    # its creature tapped, they cannot
    _, result = _prove(net, theirs={"tapped:opponent:Warder": 1})
    assert result.status == "proven" and result.verified is True


def test_an_ability_that_is_read_or_harmless_is_not_flagged() -> None:
    for effect in (GAIN, LOOK):
        net = build_petri_net([BOLT, MOUNTAIN], [_warder(effect), BEAR])
        assert not [p for p in net.places if p.startswith("approxUnread")]
    _, result = _prove(net, theirs={"bf:opponent:Warder": 1})  # the one that looks
    assert result.status == "proven" and result.verified is True


def test_an_unread_ability_of_mine_is_not_flagged() -> None:
    net = build_petri_net([BOLT, MOUNTAIN, _warder(SHIELD)], [BEAR])
    assert not [p for p in net.places if p.startswith("approxUnread")]


def test_a_spell_of_theirs_the_net_does_not_read() -> None:
    fog = {"name": "Fog", "typeLine": "Instant", "manaCost": "{R}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [SHIELD]}]}
    net = build_petri_net([BOLT, MOUNTAIN], [fog, BEAR, MOUNTAIN])
    held = {"bf:opponent:Bear": 1, "hand:opponent:Fog": 1, "hand:opponent": 1}
    _, result = _prove(net, theirs={**held, "bf:opponent:Mountain": 1, "lands:opponent": 1})
    assert result.status == "unproven" and result.disproofs["approxUnreadPreventDamage"] >= 1
    _, result = _prove(net, theirs=held)  # no mana to cast it
    assert result.status == "proven"
