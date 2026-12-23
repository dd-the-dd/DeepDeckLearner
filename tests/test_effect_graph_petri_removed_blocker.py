"""An instant that returns a creature to its owner's hand, aimed at a creature that blocks my
attacker: it leaves combat, and the attacker stays blocked. Hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPermanent"}


def _creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{2}", "power": str(power),
            "toughness": str(toughness), "rules": []}


GIANT, SCOUT, OGRE = _creature("Giant", 6, 6), _creature("Scout", 2, 1), _creature("Ogre", 3, 3)
RECALL: dict[str, Any] = {
    "name": "Test Send Home", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "returnToOwnersHand", "object": TARGET}]}]}


def _blocked(*blocks: str, scouts: int) -> tuple[PetriNet, dict[str, float]]:
    net = build_petri_net([RECALL] * 10 + [GIANT] * 10, [SCOUT] * 10 + [OGRE] * 10)
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"window:instant:me": 1, "hand:me": 2, "hand:me:Test Send Home": 2, "mana:me": 2, "mana:me:U": 2,
                    "atk:me:Giant": 1, "creatures:me": 1, "perms:me": 1, "bf:opponent:Scout": scouts,
                    "bf:opponent:Ogre": 1, "creatures:opponent": scouts + 1, "perms:opponent": scouts + 1})
    for block in blocks:
        marking = net.fire(marking, block)
    return net, marking


def _recall(net: PetriNet, marking: dict[str, float], way: str) -> dict[str, float]:
    move = next(t for t in net.transitions.values() if t.card == "Test Send Home" and t.provenance.get("target") == "Scout"
                and t.id.endswith(f"@blocking:Giant:{way}") and net.enabled(marking, t))
    return net.settle(net.fire(marking, move))


def test_both_blockers_of_a_kind_go_back_to_hand_and_the_attacker_stays_blocked() -> None:
    net, marking = _blocked("block:me:Giant:opponent:Scout", "block:me:Giant:opponent:Scout#help", scouts=2)
    after = _recall(net, _recall(net, marking, "help"), "only")
    assert after.get("hand:opponent:Scout") == 2 and after.get("creatures:opponent") == 1
    assert not after.get("blocking:opponent:Scout")
    assert after.get("pair:me:Giant:opponent:Scout") == 1 and after.get("blockedKind:me:Giant") == 1
    assert not any(n for p, n in after.items() if p.startswith(("owedB:", "owedH:")))  # they strike no more


def test_with_its_only_blocker_gone_the_attacker_deals_no_damage_to_another_creature() -> None:
    net, marking = _blocked("block:me:Giant:opponent:Scout", scouts=2)  # the other Scout stays home
    after = _recall(net, marking, "only")
    assert not after.get("owedA:me:Giant:opponent:Scout")
    assert after.get("bf:opponent:Scout") == 1 and after.get("creatures:opponent") == 2


def test_with_another_blocker_left_the_attacker_strikes_that_one() -> None:
    net, marking = _blocked("block:me:Giant:opponent:Scout", "block:me:Giant:opponent:Ogre#help", scouts=1)
    assert not any(t.id.endswith("@blocking:Giant:only") and net.enabled(marking, t)
                   for t in net.transitions.values())
    after = _recall(net, marking, "first>Ogre")
    assert after.get("pair:me:Giant:opponent:Ogre") == 1 and after.get("blockedKind:me:Giant") == 1
    assert after.get("owedA:me:Giant:opponent:Ogre") == 1 and not after.get("owedA:me:Giant:opponent:Scout")
    assert after.get("owedB:me:Giant:opponent:Ogre:Ogre") == 1
    assert not after.get("helped:me:Giant") and not after.get("owedH:me:Giant:opponent:Ogre")


def test_no_such_move_without_a_block() -> None:
    net, marking = _blocked(scouts=1)
    assert not any("@blocking:" in t.id and net.enabled(marking, t) for t in net.transitions.values())
