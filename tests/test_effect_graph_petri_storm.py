"""What a storm spell's copies do (CR 702.40), from hand-built Engine IR of invented cards."""

from __future__ import annotations

from collections import Counter
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
AIMED = {"kind": "chosenTarget", "id": "aimed"}
STORM = {"kind": "keywordAbility", "ability": {"kind": "storm"}, "source": SELF}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "1", "rules": []}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _aimed(name: str, candidates: str, *effects: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{0}", "rules": [STORM, {
        "kind": "spellAbility", "source": SELF, "effects": list(effects), "declaration": {
            "kind": "castingDeclaration", "decisions": [{"kind": "chooseTargets", "id": "aimed", "minimum": 1, "maximum": 1,
                                                         "candidates": {"kind": candidates}}]}}]}


def _damage(amount: int) -> dict[str, Any]:
    return {"kind": "dealDamage", "amount": _n(amount), "recipient": AIMED, "source": SELF}


def _after(net: Any, name: str, move: str, storm: int = 3, **more: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({f"hand:me:{name}": 1.0, "hand:me": 1.0, "storm:me": storm - 1.0, "storm:opponent": 1.0})
    marking.update({place.replace("__", ":"): value for place, value in more.items()})
    assert net.enabled(marking, net.transitions[move])
    return net.fire(marking, move)


def test_each_copy_of_a_burn_spell_deals_its_damage_to_the_player() -> None:
    net = build_petri_net([_aimed("Shot", "anyTarget", _damage(1))] * 20, [BEAR] * 20)
    assert _after(net, "Shot", "cast:me:Shot")["lifeLost:opponent"] == 4
    assert _after(net, "Shot", "cast:me:Shot", storm=1)["lifeLost:opponent"] == 2
    own = _after(net, "Shot", "cast:me:Shot^self")
    assert (own["lifeLost:me"], own.get("lifeLost:opponent", 0)) == (4, 0)


def test_the_copies_of_a_spell_aimed_at_a_creature_still_reach_the_player() -> None:
    net = build_petri_net([_aimed("Shot", "anyTarget", _damage(1))] * 20, [BEAR] * 20)
    after = _after(net, "Shot", "cast:me:Shot@Bear", bf__opponent__Bear=1.0, creatures__opponent=1.0, perms__opponent=1.0)
    assert (after.get("bf:opponent:Bear", 0), after["lifeLost:opponent"]) == (0, 3)


def test_the_copies_of_a_drain_hit_the_player_the_spell_is_aimed_at() -> None:
    drain = _aimed("Drain", "players", {"kind": "loseLife", "player": AIMED, "amount": _n(2)},
                   {"kind": "gainLife", "player": ME, "amount": _n(2)})
    net = build_petri_net([drain] * 20, [BEAR] * 20)
    after = _after(net, "Drain", "cast:me:Drain")
    assert (after["lifeLost:opponent"], after["lifeGained:me"], after.get("lifeLost:me", 0)) == (8, 8, 0)
    own = _after(net, "Drain", "cast:me:Drain^self")
    assert (own.get("lifeLost:opponent", 0), own["lifeGained:me"], own["lifeLost:me"]) == (0, 8, 8)


def test_the_copies_of_a_mill_stop_at_the_library() -> None:
    net = build_petri_net([_aimed("Mill", "players", {"kind": "mill", "player": AIMED, "count": _n(3)})] * 20, [BEAR] * 20)
    milled = _after(net, "Mill", "cast:me:Mill", lib__opponent=40.0)
    assert (milled["libOut:opponent"], milled.get("libOut:me", 0)) == (12, 0)
    assert _after(net, "Mill", "cast:me:Mill", lib__opponent=10.0)["libOut:opponent"] == 10
    assert _after(net, "Mill", "cast:me:Mill", lib__opponent=2.0)["libOut:opponent"] == 2
    assert _after(net, "Mill", "cast:me:Mill^self", lib__me=40.0)["libOut:me"] == 12


def test_a_storm_spell_on_the_stack_counts_the_spells_cast_before_it() -> None:
    # announced, then resolved: neither itself nor an answer cast meanwhile is one of them
    shot = _aimed("Shot", "anyTarget", _damage(1))
    net = build_petri_net([shot] * 20, [BEAR] * 20)
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [shot], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me:Shot": 1.0, "hand:me": 1.0, "storm:me": 3.0})
    stacked, waiting = tree.paye(marking, (Step("cast:me:Shot"),))
    assert stacked["storm:me"] == 4
    resolved = tree.resout({**stacked, "storm:opponent": 1.0}, waiting)
    assert (resolved["lifeLost:opponent"], resolved["storm:me"]) == (4, 4)


def test_each_copy_that_gives_a_card_to_cast_waits_for_the_cards_the_last_one_exiled() -> None:
    # every copy recasts a card of the graveyard that exiles two cards to play: none is lost for the wait
    chosen = {"kind": "decisionResult", "decisionId": "chosen"}
    owner = {"kind": "ownerOf", "object": {"kind": "candidate"}}
    exiled = {"kind": "exile", "faceDown": False, "player": owner}
    echo = {"name": "Echo", "typeLine": "Sorcery", "manaCost": "{0}", "rules": [STORM, {
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "chooseCards", "id": "chosen", "player": ME, "minimum": _n(1), "maximum": _n(1), "selection": {"kind": "random"},
             "candidates": {"kind": "cards", "zone": {"kind": "graveyard", "player": ME},
                            "where": {"kind": "cardTypeContains", "value": "Instant"}}},
            {"kind": "moveCards", "cards": chosen, "to": exiled},
            {"kind": "castAnyNumber", "bind": "offeredCast", "cards": chosen, "maximum": _n(1), "player": ME, "sourceZone": "exile",
             "timing": {"kind": "duringResolution"}, "variableManaValue": _n(0), "where": {"kind": "canBeCastAsSpell"},
             "withoutPayingManaCost": True, "additionalCostsApply": True, "alternativeCostsAllowed": False,
             "exileInsteadOfGraveyard": {"graveyard": "any"}}]}]}
    top = {"kind": "boundObjects", "binding": "top"}
    dash = {"name": "Dash", "typeLine": "Instant", "manaCost": "{9}", "rules": [{
        "kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "bind", "id": "top", "value": {"kind": "libraryTopCards", "count": _n(2),
                                                    "zone": {"kind": "library", "player": ME}}},
            {"kind": "moveCards", "cards": top, "to": exiled},
            {"kind": "grantPermission", "player": ME, "duration": {"kind": "untilEndOfNextTurn", "player": ME},
             "action": {"kind": "play", "card": top, "normalCostsApply": True, "normalTimingApplies": True}}]}]}
    net = build_petri_net([echo, dash, BEAR] * 10, [BEAR] * 20)
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [echo, dash, BEAR], [BEAR])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me:Echo": 1.0, "hand:me": 1.0, "storm:me": 9.0, "gy:me:Dash": 10.0, "gy:me": 10.0,
                    "lib:me": 30.0, "lib:me:Bear": 30.0})
    tree.compte(marking)
    tree.root = marking
    after = tree.pioche(net.fire(marking, "cast:me:Echo"), {"me": ["Bear"] * 30, "opponent": []})
    assert (after["storm:me"], after["playable:me:Bear"], after.get("gy:me:Dash", 0)) == (20, 20, 0)
