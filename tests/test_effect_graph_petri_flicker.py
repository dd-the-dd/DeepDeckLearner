"""A creature exiled and returned by the same effect comes back new, with its enter triggers."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
FLICKER: dict[str, Any] = {
    "name": "Blink", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 0, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": CONTROLLER,
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "exilePermanent", "bind": "exiledObject",
                            "permanent": {"kind": "chosenTargets", "id": "targetPermanent"}},
                           {"kind": "moveCards", "bind": "movedOntoBattlefield",
                            "cards": {"kind": "boundObjects", "binding": "exiledObject"},
                            "to": {"kind": "battlefield", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}},
                                   "tapped": False}}]}]}
CLERIC: dict[str, Any] = {  # when it enters, you gain 2 life
    "name": "Cleric", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": {"kind": "integer", "value": 2}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_a_flickered_creature_comes_back_new_and_enters_again() -> None:
    net = build_petri_net([FLICKER] * 10 + [CLERIC] * 10, [BEAR] * 20)
    blink = "cast:me:Blink@Cleric@tapped:mine"
    outputs = {p for p, _ in net.transitions[blink].outputs}
    assert "new:me:Cleric" in outputs and "exile:me" not in outputs
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"tapped:me:Cleric": 1, "creatures:me": 1, "perms:me": 1, "hand:me:Blink": 1, "hand:me": 1,
                    "mana:me": 1, "mana:me:U": 1, "lib:me": 10})
    after = net.settle(net.fire(marking, blink))
    assert after.get("new:me:Cleric") == 1 and not after.get("tapped:me:Cleric")  # untapped, just arrived
    assert after.get("lifeGained:me") == 2  # its enter trigger again


def _gainer(name: str, life: int) -> dict[str, Any]:  # when it enters, you gain `life` life
    return {"name": name, "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "1", "toughness": "1",
            "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
                       "effects": [{"kind": "gainLife", "player": CONTROLLER,
                                    "amount": {"kind": "integer", "value": life}}]}]}


def test_a_flicker_of_up_to_two_creatures_returns_both_with_their_enter_triggers() -> None:
    twin = {**FLICKER, "name": "Twin Blink", "rules": [{
        **FLICKER["rules"][0],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {**FLICKER["rules"][0]["declaration"]["decisions"][0], "maximum": 2}]}}]}
    net = build_petri_net([twin] * 10 + [_gainer("Cleric", 2)] * 5 + [_gainer("Priest", 3)] * 5, [BEAR] * 20)
    pairs = [t for t in net.transitions.values() if t.card == "Twin Blink" and len(t.provenance.get("targets", [])) == 2]
    assert pairs
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Cleric": 1, "tapped:me:Priest": 1, "creatures:me": 2, "perms:me": 2,
                    "hand:me:Twin Blink": 1, "hand:me": 1, "mana:me": 1, "mana:me:U": 1, "lib:me": 10})
    both = next(t for t in pairs if net.enabled(marking, t))
    after = net.settle(net.fire(marking, both))
    assert after.get("new:me:Cleric") == 1 and after.get("new:me:Priest") == 1
    assert not after.get("bf:me:Cleric") and not after.get("tapped:me:Priest")
    assert after.get("lifeGained:me") == 5  # both enter triggers
    # two of one kind: both leave and both enter again
    marking.update({"bf:me:Cleric": 2, "tapped:me:Priest": 0})
    same = next(t for t in pairs if net.enabled(marking, t) and t.provenance["targets"] == ["Cleric", "Cleric"])
    after = net.settle(net.fire(marking, same))
    assert after.get("new:me:Cleric") == 2 and after.get("lifeGained:me") == 4


def test_a_target_flickered_in_response_is_no_longer_the_target() -> None:
    from test_effect_graph_petri_held import EXILE

    net = build_petri_net([EXILE] * 20, [FLICKER] * 10 + [CLERIC] * 10)
    for zone in ("bf", "new"):  # there since before, or arrived this turn
        marking = initial_marking(net, active="me", step="main1")
        marking.update({f"{zone}:opponent:Cleric": 1, "creatures:opponent": 1, "perms:opponent": 1,
                        "hand:opponent": 1, "hand:opponent:Blink": 1, "mana:opponent": 1, "mana:opponent:U": 1,
                        "hand:me": 1, "hand:me:Banish": 1, "mana:me": 2, "mana:me:W": 1})
        suffix = "" if zone == "bf" else "@new"
        held = net.settle(net.fire(net.settle(marking), f"cast:me:Banish@Cleric~cast{suffix}"))
        assert net.resolve_held(held)["exile:opponent"] == 1  # no answer: it is exiled
        blink = next(t for t in net.enabled_transitions(held) if t.card == "Blink" and t.provenance.get("target") == "Cleric")
        done = net.resolve_held(net.settle(net.fire(held, blink)))
        assert done["new:opponent:Cleric"] == 1 and not done.get("exile:opponent") and done["gy:me:Banish"] == 1
        assert not any(v and p.startswith(("held:", "stack:", "there:")) for p, v in done.items())
