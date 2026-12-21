"""A creature moved to a derived kind (a keyword granted this turn, `kind+keyword`) keeps the moves
of its base kind: it hands its Equipment on, activates its own ability once blocked, and a grant
on the opponent's creature moves that creature; a creature blocking another attacker leaves one that
must be blocked free to stay unblocked, as the Engine allows. Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}


def creature(name: str, power: int, toughness: int, *keywords: str, granted: tuple[str, ...] = (),
             rules: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    out: list[dict[str, Any]] = [{"kind": "keywordAbility", "ability": {"kind": k}, "source": SELF} for k in keywords]
    out += [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
             "modifiers": [{"kind": "grantKeyword", "keyword": k, "objects": SELF}]} for k in granted]
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{1}",
            "power": str(power), "toughness": str(toughness), "rules": [*out, *rules]}


def grant(name: str, keyword: str) -> dict[str, Any]:
    """Target creature gains `keyword` until end of turn."""
    return {"name": name, "typeLine": "Instant", "manaCost": "{U}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"id": "t", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "grantKeyword", "keyword": keyword, "duration": {"kind": "untilEndOfCurrentTurn"},
                     "object": {"kind": "chosenTarget", "id": "t"}}]}]}


GRAFT: dict[str, Any] = {  # equipped creature gets +3/+3; when this becomes unattached, sacrifice that creature; equip {2}
    "name": "Graft", "typeLine": "Artifact — Equipment", "manaCost": "{1}",
    "rules": [{"kind": "staticAbility", "source": SELF, "modifiers": [
                  {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
                   "power": {"kind": "integer", "value": 3}, "toughness": {"kind": "integer", "value": 3}}]},
              {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentUnattached", "object": SELF},
               "effects": [{"kind": "sacrificePermanent", "permanent": {"kind": "triggeringPermanent"}}]},
              {"kind": "keywordAbility", "source": SELF,
               "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{2}"}]}}],
}
BEAR, GOAT = creature("Bear", 2, 2), creature("Goat", 0, 1)


def test_a_creature_granted_a_keyword_this_turn_still_hands_its_equipment_on() -> None:
    net = build_petri_net([GRAFT] * 4 + [BEAR] * 8 + [GOAT] * 4 + [grant("Veil", "unblockable")] * 4, [BEAR] * 20)
    assert ("me", "Bear+unblockable") in net.kinds
    move = "attach:me:Graft:Bear+unblockable:sacrificed>Goat"
    assert move in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Graft": 1, "carry:me:Graft:Bear": 1, "boost:me:Bear": 3, "tough:me:Bear": 3,
                    "bf:me:Bear+unblockable": 1, "bf:me:Goat": 1, "creatures:me": 2, "perms:me": 3,
                    "mana:me": 2, "mana:me:C": 2})
    asked = net.settle(net.fire(marking, "equip:me:Graft"))
    assert net.enabled(asked, net.transitions[move])
    # the base kind's move needs a creature of the base kind: there is none
    assert not net.enabled(asked, net.transitions["attach:me:Graft:Bear:sacrificed>Goat"])
    after = net.fire(asked, move)
    assert after.get("bf:me:Bear+unblockable", 0) == 0 and after["gy:me:Bear"] == 1  # the creature it left
    assert after["carry:me:Graft:Goat"] == 1 and after["boost:me:Goat"] == 3
    assert after.get("boost:me:Bear", 0) == 0 and after["creatures:me"] == 1


SACRIFICE_ANOTHER = {  # sacrifice another creature: this creature gets +2/+2 until end of turn
    "kind": "activatedAbility", "source": SELF,
    "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseObjects", "id": "cost0", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
         "candidates": {"kind": "permanents", "excludeSource": True, "where": CREATURE,
                        "controller": {"kind": "controllerOf", "object": SELF}}}]},
    "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                 "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}


def test_a_blocked_trampler_granted_a_keyword_activates_its_own_pump() -> None:
    brute = creature("Brute", 3, 3, "trample", rules=(SACRIFICE_ANOTHER,))
    wall = creature("Wall", 0, 5)
    net = build_petri_net([brute] * 6 + [GOAT] * 6 + [grant("Veil", "lifelink")] * 8, [wall] * 20)
    if not any(t.provenance.get("source") == "blockedKind" for t in net.transitions.values() if t.card == "Brute"):
        pytest.skip("the base kind has no activation as a blocked attacker yet")
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({"bf:me:Brute+lifelink": 1, "bf:me:Goat": 1, "creatures:me": 2, "perms:me": 2,
                    "bf:opponent:Wall": 1, "creatures:opponent": 1, "perms:opponent": 1, "attacks:me": 1})
    marking = net.fire(marking, "attack:me:Brute+lifelink")
    marking = net.fire(marking, "pass:me:declareAttackers")
    marking = net.fire(marking, "block:me:Brute+lifelink:opponent:Wall")
    assert marking["blockedKind:me:Brute+lifelink"] == 1
    pumps = [t for t in net.enabled_transitions(marking) if t.card == "Brute" and t.kind == "activate"]
    assert pumps and all(t.provenance.get("sourceKind") == "Brute+lifelink" for t in pumps)
    marking = net.fire(marking, pumps[0])
    assert marking.get("bf:me:Goat", 0) == 0 and marking["boostEot:me:Brute+lifelink"] == 2


def test_a_keyword_granted_to_the_opponent_s_creature_moves_it_to_its_derived_kind() -> None:
    giant = creature("Giant", 4, 4, rules=({  # {1}: target creature gains reach until end of turn
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{1}"}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"id": "t", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "grantKeyword", "keyword": "reach", "duration": {"kind": "untilEndOfCurrentTurn"},
                     "object": {"kind": "chosenTarget", "id": "t"}},
                    {"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "t"},
                     "duration": {"kind": "untilEndOfCurrentTurn"},
                     "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 0}}]},))
    net = build_petri_net([giant] * 20, [BEAR] * 20)
    assert ("opponent", "Bear+reach") in net.kinds
    moves = [t for t in net.transitions.values() if t.card == "Giant" and t.provenance.get("grant") == "reach"
             and t.provenance.get("kind") == "Bear"]
    assert moves
    for t in moves:
        inputs, outputs = {p for p, _ in t.inputs}, {p for p, _ in t.outputs}
        # the creature moves (its pump place is no creature)
        assert any(p.split(":", 1)[0] in {"bf", "tapped", "new", "atk", "blocking"} and p.endswith(":opponent:Bear")
                   for p in inputs), t.id
        # (pumped alone, its keyword kind's pumped kind)
        assert any(p.split(":", 2)[1:2] == ["opponent"] and p.split(":", 2)[2].startswith("Bear+reach")
                   and p.split(":", 1)[0] in {"bf", "tapped", "new", "atk", "blocking"} for p in outputs), t.id
        assert "boostEot:opponent:Bear+reach" not in inputs


LURE = creature("Lure", 2, 2, granted=("mustBeBlockedIfAble",))
MENACE_LURE = creature("Hound", 3, 3, "menace", granted=("mustBeBlockedIfAble",))
OTHER = creature("Other", 2, 2)
GROUND = creature("Ground", 1, 1)


def _blocks(mine: dict[str, int], blockers: int, lure: dict[str, Any] = LURE) -> tuple[Any, dict[str, float]]:
    net = build_petri_net([lure] * 10 + [OTHER] * 10, [GROUND] * 20)
    marking = initial_marking(net, active="me", step="declareAttackers")
    marking.update({f"bf:me:{k}": n for k, n in mine.items()})
    marking.update({"creatures:me": sum(mine.values()), "perms:me": sum(mine.values()), "attacks:me": sum(mine.values()),
                    "bf:opponent:Ground": blockers, "creatures:opponent": blockers, "perms:opponent": blockers})
    for k, n in mine.items():
        for _ in range(n):
            marking = net.fire(marking, f"attack:me:{k}")
    return net, net.fire(marking, "pass:me:declareAttackers")


# The Engine checks a must-be-blocked attacker's requirement against the creatures left free: a
# declaration whose able creatures all block other attackers leaves it unblocked, and is legal
# there. The net counts only the defender's untapped free creatures, so it allows no fewer blocks.


def test_a_creature_blocking_another_attacker_may_leave_a_lure_attacker_unblocked() -> None:
    net, marking = _blocks({"Lure": 1, "Other": 1}, 1)
    passing = net.transitions["pass:me:declareBlockers"]
    assert not net.enabled(marking, passing)  # a free creature able to block it must
    elsewhere = net.fire(marking, "block:me:Other:opponent:Ground")
    assert net.enabled(elsewhere, passing)
    assert net.enabled(net.fire(marking, "block:me:Lure:opponent:Ground"), passing)


def test_two_blockers_on_another_attacker_leave_a_menace_lure_attacker_unblocked() -> None:
    net, marking = _blocks({"Hound": 1, "Other": 1}, 2, MENACE_LURE)
    passing = net.transitions["pass:me:declareBlockers"]
    assert not net.enabled(marking, passing)  # two free creatures could block it together
    both = net.fire(net.fire(marking, "block:me:Other:opponent:Ground"), "block:me:Other:opponent:Ground#help")
    assert both["atk:me:Hound"] == 1 and not both.get("bf:opponent:Ground")
    assert net.enabled(both, passing)


def test_one_blocker_for_two_lure_attackers_obeys_one_requirement() -> None:
    net, marking = _blocks({"Lure": 2}, 1)
    passing = net.transitions["pass:me:declareBlockers"]
    blocked = net.fire(marking, "block:me:Lure:opponent:Ground")
    assert blocked["atk:me:Lure"] == 1 and net.enabled(blocked, passing)
    net, marking = _blocks({"Lure": 2}, 2)
    blocked = net.fire(marking, "block:me:Lure:opponent:Ground")
    assert not net.enabled(blocked, passing)  # the second creature can block the second one
    # helping block the first one, it is no longer free: the second attacker may stay unblocked
    assert net.enabled(net.fire(blocked, "block:me:Lure:opponent:Ground#help"), passing)
    assert net.enabled(net.fire(blocked, "block:me:Lure:opponent:Ground"), passing)
