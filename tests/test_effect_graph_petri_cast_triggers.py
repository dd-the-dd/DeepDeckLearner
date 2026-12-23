""""Whenever you cast a spell" goes on the stack above the spell and resolves before it (CR 603.3b).
Read from hand-built Engine IR with invented cards."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ONE = {"kind": "integer", "value": 1}


def creature(name: str, *rules: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{B}", "power": "1", "toughness": "1", "rules": list(rules)}


def sorcery(name: str, effect: dict[str, Any], *more: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{B}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [effect]}, *more]}


CALLER = creature("Caller", {  # whenever you cast a spell, create a 1/1 Imp
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "spellCast", "player": YOU},
    "effects": [{"kind": "createTokens", "controller": YOU, "quantity": ONE, "token": {
        "types": ["Creature"], "subtypes": ["Imp"], "colors": ["Black"], "abilities": [], "power": ONE, "toughness": ONE}}]})
TALLY = creature("Tally", {  # whenever you cast a spell, you gain 1 life for each creature you control
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "spellCast", "player": YOU},
    "effects": [{"kind": "gainLife", "player": YOU,
                 "amount": {"kind": "countPermanents", "controller": YOU, "where": CREATURE}}]})
DOOM = sorcery("Doom", {"kind": "destroyPermanent", "permanent": {"kind": "eachPermanent", "where": CREATURE}})
STUDY = sorcery("Study", {"kind": "drawCards", "count": {"kind": "integer", "value": 2}, "player": YOU})
GRUB = creature("Grub")
DRAIN = sorcery("Drain", {"kind": "loseLife", "amount": ONE, "player": {"kind": "opponentsOf", "player": YOU}},
                {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "storm"}})


def _cast(watcher: dict[str, Any], spell: dict[str, Any], **more: float) -> tuple[Any, dict[str, float], dict[str, float]]:
    """(the net, once `spell` is cast and its triggers resolved, once the spell resolved)."""
    net = build_petri_net([watcher] * 5 + [spell] * 5 + [GRUB] * 5, [GRUB] * 20)
    card, name = watcher["name"], spell["name"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({f"bf:me:{card}": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, f"hand:me:{name}": 1,
                    "mana:me": 1, "mana:me:B": 1, **more})
    waiting = net.settle(net.fire(marking, f"cast:me:{name}~cast"))
    return net, waiting, net.resolve_held(waiting)


def test_a_creature_spell_is_not_on_the_battlefield_when_its_cast_trigger_resolves() -> None:
    _, waiting, after = _cast(TALLY, GRUB)
    assert waiting["lifeGained:me"] == 1 and waiting.get("creatures:me") == 1
    assert after["lifeGained:me"] == 1 and after["creatures:me"] == 2


def test_the_spell_reaches_what_its_cast_trigger_made() -> None:
    net, waiting, after = _cast(CALLER, DOOM)
    assert waiting["creatures:me"] == 2 and not waiting.get("gy:me:Doom")
    assert not after.get("creatures:me") and after["gy:me:Doom"] == 1


def test_the_copies_of_a_storm_spell_do_not_count_it() -> None:
    _, waiting, after = _cast(TALLY, DRAIN, **{"storm:me": 2})
    assert waiting["storm:me"] == 3 and after["storm:me"] == 3
    assert after["lifeLost:opponent"] == 3  # the spell and two copies


def test_a_spell_draws_after_its_cast_triggers() -> None:
    _, waiting, after = _cast(TALLY, STUDY)
    asked = ("drawReq:me", "hand:me")
    assert waiting["lifeGained:me"] == 1 and sum(waiting.get(p, 0) for p in asked) == 0
    assert sum(after.get(p, 0) for p in asked) == 2


def test_a_cast_nothing_watches_is_one_step() -> None:
    net = build_petri_net([GRUB] * 10 + [DOOM] * 10, [CALLER] * 20)
    assert "cast:me:Doom" in net.transitions and "cast:me:Doom~cast" not in net.transitions


MONK = creature("Monk", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "prowess"}})


def test_a_spell_that_sets_off_prowess_waits_for_an_answer() -> None:
    _, waiting, after = _cast(MONK, STUDY)
    assert not waiting.get("toughEot:me:Monk") and after["toughEot:me:Monk"] == after["boostEot:me:Monk"] == 1


FURY = sorcery("Fury", {"kind": "grantKeyword", "keyword": "doubleStrike", "duration": {"kind": "untilEndOfCurrentTurn"},
                        "object": {"kind": "chosenTarget", "id": "target"}})
FURY["rules"][0]["declaration"] = {"kind": "castingDeclaration", "decisions": [
    {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": {"kind": "permanents", "where": CREATURE}}]}


def test_the_creature_a_spell_changes_gets_its_own_prowess() -> None:
    net = build_petri_net([MONK] * 5 + [FURY] * 5, [GRUB] * 5)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Monk": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Fury": 1, "mana:me": 1, "mana:me:B": 1})
    cast = next(t for t in net.enabled_transitions(marking) if t.kind == "cast" and t.provenance.get("grant") == "doubleStrike")
    after = net.resolve_held(net.settle(net.fire(marking, cast)))
    assert after["bf:me:Monk+doubleStrike"] == 1
    assert after.get("boostEot:me:Monk", 0) + after.get("boostEot:me:Monk+doubleStrike", 0) == 1


def test_a_cast_of_the_opponent_whose_trigger_reads_what_it_destroys_is_approximate() -> None:
    net = build_petri_net([GRUB] * 10, [TALLY] * 5 + [DOOM] * 5 + [STUDY] * 5)
    marked = {t.card for t in net.transitions.values() if t.kind == "cast" and t.side == "opponent"
              and t.provenance.get("approximate")}
    assert marked == {"Doom"}
