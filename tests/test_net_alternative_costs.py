"""What a spell is paid with, named by the net: the card an alternative cost exiles, the creature a
flashback sacrifices, the life a player pays. A move whose payment is not named looks free."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_net_adversary_follower_choices import Stub

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.deck_lines import DeckLines, Potential
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"
SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "targetPlayer"}
BLACK = {"kind": "colorContains", "value": "Black"}


def _discard(name: str, *more: dict[str, Any]) -> dict[str, Any]:
    """A black sorcery: target player discards a card."""
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{3}{B}", "rules": [
        {"kind": "spellAbility", "source": SELF,
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {"kind": "players"}}]},
         "effects": [{"kind": "discardCards", "count": {"kind": "integer", "value": 1}, "player": TARGET}]}, *more]}


MASK = _discard("Mask", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "alternativeCost", "costs": [
    {"kind": "exileCard", "where": BLACK, "zone": {"kind": "hand", "player": {"kind": "controllerOf", "object": SELF}}}]}})
RITE = _discard("Rite", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flashback", "cost": {
    "kind": "sacrificePermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}}})
GIANT = {"name": "Giant", "typeLine": "Creature — Giant", "manaCost": "{6}{B}", "power": "7", "toughness": "7", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}
BOG = {"name": "Bog", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
PINGER = {"name": "Pinger", "typeLine": "Creature — Giant", "manaCost": "{4}{R}", "power": "4", "toughness": "4", "rules": [
    {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "discardCard", "where": {"kind": "cardTypeContains", "value": "Land"}}],
     "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3}, "source": SELF, "recipient": {
         "kind": "opponentOf", "player": {"kind": "controllerOf", "object": SELF}}}]}]}


def _casts(net: Any, card: str) -> list[Any]:
    return [t for t in net.transitions.values() if t.kind == "cast" and t.side == "me" and t.card == card]


def test_an_alternative_cost_names_the_card_it_exiles_and_only_one_it_may() -> None:
    net = build_petri_net([MASK] * 4 + [GIANT] * 4 + [BEAR] * 4 + [BOG] * 8)
    pitched = [t for t in _casts(net, "Mask") if "@alt" in t.id]
    assert {t.provenance.get("pitches") for t in pitched} == {"Mask", "Giant"}  # (not the green card, nor the land)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Mask": 1, "hand:me:Giant": 1, "hand:me:Bear": 1})
    open_ = [t for t in pitched if net.enabled(marking, t)]
    assert open_ and {t.provenance["pitches"] for t in open_} == {"Giant"}  # the one Mask cannot pay for itself
    assert not any(t.provenance.get("discards") == "Giant" for t in open_)  # nor is the card exiled also discarded


def test_a_flashback_that_sacrifices_a_creature_needs_one() -> None:
    net = build_petri_net([RITE] * 4 + [BEAR] * 4 + [BOG] * 8)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"gy:me": 1, "gy:me:Rite": 1, "hand:me": 1, "hand:me:Bog": 1})
    back = [t for t in _casts(net, "Rite") if "@flashback" in t.id]
    assert back and not any(net.enabled(marking, t) for t in back)
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1})
    paid = [t for t in back if net.enabled(marking, t)]
    assert paid and {t.provenance["sacrifices"] for t in paid} == {"Bear"}
    after = net.fire(marking, paid[0])
    assert not after.get("bf:me:Bear") and after["gy:me:Bear"] == 1


def _action(identifier: str, player: str, exiled: str | None) -> dict[str, Any]:
    paid = {"useAlternativeCost": True, "alternativeExileCard": exiled} if exiled else {"useAlternativeCost": False}
    return {"id": identifier, "kind": "castSpell", "cardInstanceId": "m1", "label": identifier, "playerId": ME,
            "decisions": {"castSourceZone": "hand", "targetPlayer": [{"player": {"playerId": player}}], **paid}}


def test_an_action_is_a_line_s_first_move_only_with_its_player_and_its_payment() -> None:
    net = build_petri_net([MASK] * 4 + [GIANT] * 4 + [BOG] * 8)
    hand = [{"instanceId": i, "controller": ME, "owner": ME, "definition": d}
            for i, d in (("m1", MASK), ("m2", MASK), ("g1", GIANT))]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0, "stack": [], "players": [
        {"id": ME, "life": 20, "library": [], "hand": hand, "battlefield": [], "graveyard": []},
        {"id": THEM, "life": 20, "libraryCount": 40, "handCount": 3, "battlefield": [], "graveyard": []}]}
    options = [_action("them-giant", THEM, "g1"), _action("me-giant", ME, "g1"), _action("me-mask", ME, "m2"),
               _action("me-mana", ME, None)]
    decision = Decision("r", ME, {"id": "r", "kind": "priority", "playerId": ME, "options": options}, Game(raw, ME))
    agent = AdversarialPlannerAgent(Stub())
    move = next(t for t in _casts(net, "Mask") if t.provenance.get("pitches") == "Mask"
                and t.provenance.get("targetPlayer") == "me" and t.provenance.get("discards") == "Giant")
    steps = [Step(move.id)]
    assert [a.id for a in decision.actions if agent._same(net, steps, decision, a)] == ["me-mask"]
    assert [a.id for a in agent._action_for(decision, net, steps) or []] == ["me-mask"]
    assert agent._discards == [("mask", "giant", False)]  # what the spell takes as it resolves
    mana = next(t for t in _casts(net, "Mask") if "@alt" not in t.id and t.provenance.get("targetPlayer") == "me")
    assert [a.id for a in decision.actions if agent._same(net, [Step(mana.id)], decision, a)] == ["me-mana"]


def test_an_ability_that_only_needs_its_source_in_play_is_one_move() -> None:
    net = build_petri_net([PINGER] * 4 + [BOG] * 8)
    acts = [t for t in net.transitions.values() if t.kind == "activate" and t.side == "me" and t.card == "Pinger"]
    assert acts and not any("@source" in t.id for t in acts)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bog": 1})
    assert not any(net.enabled(marking, t) for t in acts)
    for zone in ("bf", "tapped", "new"):
        assert any(net.enabled({**marking, f"{zone}:me:Pinger": 1, "creatures:me": 1, "perms:me": 1}, t) for t in acts)


def test_the_life_a_player_pays_is_no_damage_of_the_other_s() -> None:
    net = build_petri_net([BEAR] * 10 + [BOG] * 10, [BEAR] * 10 + [BOG] * 10)
    share = WinShare(AndOrSearch(net, "me"))
    tree = TurnTree(share, Counter(), [BEAR, BOG], [BEAR, BOG])
    root = initial_marking(net, active="me", step="main1", life=20)
    lost = {**root, "lifeLost:me": 8.0}
    assert tree.note(root, lost, "me") < tree.note(root, root, "me")
    assert tree.note(root, tree.sien("me", root, lost), "me") == tree.note(root, root, "me")


def test_the_tree_keeps_a_looked_at_card_worth_more_than_the_average_one(monkeypatch: pytest.MonkeyPatch) -> None:
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    library, grave = {"kind": "library", "player": you}, {"kind": "graveyard", "player": you}
    peek = {"name": "Peek", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "lookAtTopCards", "bind": "surveilLookedCards", "count": {"kind": "integer", "value": 1}, "zone": library},
            {"kind": "moveCards", "to": grave, "cards": {"kind": "decisionResult", "decisionId": "surveilGraveyardCards"}}]}]}
    net = build_petri_net([peek] * 4 + [BEAR] * 10 + [BOG] * 10, [BEAR] * 10 + [BOG] * 10)
    share = WinShare(AndOrSearch(net, "me"), Potential(net, DeckLines(())))
    tree = TurnTree(share, Counter(), [BEAR, BOG], [BEAR, BOG])
    root = {**initial_marking(net, active="me", step="main1", life=20), "lookReq:me:surveil:first": 1.0,
            "lib:me": 24.0, "lib:me:Peek": 4.0, "lib:me:Bear": 10.0, "lib:me:Bog": 10.0}
    tree.root = root
    good, bad = "Bear", "Bog"
    held = tree.tenue({**root, "lookReq:me:surveil:first": 0}, "me", good)
    assert held == tree.note(root, {**root, "lookReq:me:surveil:first": 0, "hand:me": 1.0, "hand:me:Bear": 1.0}, "me")
    worth = {good: 0.3, bad: 0.1, "Peek": 0.2}
    monkeypatch.setattr(TurnTree, "tenue", lambda s, m, q, c: worth[c])
    for card, others, kept in ((good, bad, True), (bad, good, False)):
        order = {"me": [card, others, others], "opponent": []}
        after = tree.regarde(root, order)
        assert not after.get("lookReq:me:surveil:first")
        assert (order["me"][0] == card, after.get(f"gy:me:{card}", 0) == 0) == (kept, kept)
        assert after["lib:me"] == root["lib:me"] - (0 if kept else 1)


def test_the_tree_takes_the_best_of_the_cards_a_dig_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    seen, taken = {"kind": "boundObjects", "binding": "looked"}, {"kind": "decisionResult", "decisionId": "taken"}
    one = {"kind": "integer", "value": 1}
    dig = {"name": "Dig", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "lookAtTopCards", "bind": "looked", "count": {"kind": "integer", "value": 3}, "zone": {"kind": "library", "player": you}},
            {"kind": "chooseCards", "id": "taken", "from": seen, "count": one, "player": you},
            {"kind": "moveCards", "cards": taken, "to": {"kind": "hand", "player": you}},
            {"kind": "moveCards", "cards": {"kind": "setDifference", "left": seen, "right": taken},
             "to": {"kind": "library", "player": you, "position": "bottom"}}]}]}
    net = build_petri_net([dig] * 4 + [BEAR] * 10 + [BOG] * 10, [BEAR] * 10 + [BOG] * 10)
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [BEAR, BOG], [BEAR, BOG])
    root = {**initial_marking(net, active="me", step="main1", life=20), "digReq:me:Dig:0:0": 1.0, "digLeft:me:Dig:0": 3.0,
            "lib:me": 24.0, "lib:me:Dig": 4.0, "lib:me:Bear": 10.0, "lib:me:Bog": 10.0}
    tree.root = root
    monkeypatch.setattr(TurnTree, "note", lambda s, r, m, q: m.get("hand:me:Bear", 0.0))
    order = {"me": ["Bog", "Dig", "Bear", "Bog", "Bear"], "opponent": []}
    after = tree.fouille(root, order)
    assert (after["hand:me"], after["hand:me:Bear"], after["lib:me"]) == (1, 1, 23)
    assert order["me"] == ["Bog", "Bear", "Bog", "Dig"] and not any(p.startswith("dig") for p in after)
    order = {"me": ["Bog", "Bog", "Dig", "Bear"], "opponent": []}
    assert tree.fouille(root, order).get("hand:me:Bear", 0) == 0 and order["me"][0] == "Bear"


def test_the_tree_turns_over_a_creature_when_the_top_card_suits() -> None:
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    looked = {"kind": "boundObjects", "binding": "looked"}
    one = {"kind": "integer", "value": 1}
    delver = {"name": "Delver // Flyer", "typeLine": "Creature — Human", "manaCost": "{B}",
        "power": "1", "toughness": "1", "rules": [
            {"kind": "rulesMarker", "transformFaces": [{"name": "Delver"}, {
                "name": "Flyer", "typeLine": "Creature — Insect", "power": "3", "toughness": "2"}]}, {
            "kind": "triggeredAbility", "source": {"kind": "self"}, "event": {"kind": "stepBegan", "player": you, "step": "upkeep"},
            "effects": [
                {"kind": "lookAtTopCards", "bind": "looked", "count": one, "zone": {"kind": "library", "player": you}},
                {"kind": "optionalEffects", "player": you, "effects": [{"kind": "revealCards", "cards": looked}, {
                    "kind": "conditional", "else": [], "then": [{"kind": "transformPermanent", "object": {"kind": "self"}}],
                    "condition": {"kind": "compare", "operator": ">=", "right": one, "left": {"kind": "countObjects", "objects": {
                        "kind": "filterObjects", "objects": looked, "where": {"kind": "cardTypeContains", "value": "Sorcery"}}}}}]}]}]}
    ritual = {"name": "Ritual", "typeLine": "Sorcery", "manaCost": "{B}", "rules": []}
    net = build_petri_net([delver] * 4 + [ritual] * 10 + [BEAR] * 10, [BEAR] * 20)
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [BEAR], [BEAR])
    name = "Delver // Flyer"
    root = {**initial_marking(net, active="me", step="upkeep", life=20), f"digReq:me:{name}:1:0": 1.0, f"digLeft:me:{name}:1": 1.0,
            "lib:me": 20.0, "lib:me:Ritual": 10.0, "lib:me:Bear": 10.0, f"bf:me:{name}": 1.0, "creatures:me": 1.0, "perms:me": 1.0}
    tree.root = root
    for top, face in (("Ritual", "Flyer"), ("Bear", name)):
        order = {"me": [top, "Bear", "Ritual"], "opponent": []}
        after = tree.fouille(root, order)
        assert after[f"bf:me:{face}"] == 1 and after["creatures:me"] == 1
        assert order["me"][0] == top and after["lib:me"] == 20


def test_the_tree_names_the_cards_a_mill_turns_over() -> None:
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    mill = {"name": "Mill", "typeLine": "Sorcery", "manaCost": "{B}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "effects": [{"kind": "mill", "count": {"kind": "integer", "value": 2}, "player": you}]}]}
    moth = {"name": "Moth", "typeLine": "Creature", "manaCost": "{U}", "power": "1", "toughness": "1", "rules": [{
        "kind": "triggeredAbility", "source": {"kind": "self"},
        "event": {"kind": "eventPattern", "lemma": "move", "from": "library", "to": "graveyard", "subject": {"object": {"kind": "self"}}},
        "effects": [{"kind": "optionalEffects", "player": you, "effects": [
            {"kind": "moveCards", "cards": {"kind": "self"}, "to": {"kind": "battlefield", "player": you}}]}]}]}
    net = build_petri_net([mill] * 4 + [moth] * 4 + [BOG] * 10, [BEAR] * 10 + [BOG] * 10)
    share = WinShare(AndOrSearch(net, "me"), Potential(net, DeckLines(())))
    tree = TurnTree(share, Counter(), [mill, moth, BOG], [BEAR, BOG])
    root = {**initial_marking(net, active="me", step="main1", life=20), "hand:me": 1.0, "hand:me:Mill": 1.0, "mana:me": 1.0,
            "mana:me:B": 1.0, "lib:me": 6.0, "lib:me:Moth": 2.0, "lib:me:Bog": 4.0}
    tree.root, tree.base = root, tree.anonymes(root)
    order = {"me": ["Bog", "Moth", "Bog", "Moth", "Bog", "Bog"], "opponent": []}
    after = tree.pioche(net.settle(net.fire(root, "cast:me:Mill")), order)
    assert (after["lib:me"], after["lib:me:Moth"], after["lib:me:Bog"], after["gy:me:Bog"]) == (4, 1, 3, 1)
    assert after["new:me:Moth"] == 1 and order["me"] == ["Bog", "Moth", "Bog", "Bog"]


def test_the_tree_cascades_into_the_first_card_of_its_order() -> None:
    you = {"kind": "controllerOf", "object": {"kind": "self"}}
    burst = {"name": "Burst", "typeLine": "Instant", "manaCost": "{3}", "rules": [
        {"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "cascade"}}]}
    heal = {"name": "Heal", "typeLine": "Instant", "manaCost": "{W}", "rules": [
        {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"kind": "gainLife", "amount": {"kind": "integer", "value": 4}, "player": you}]}]}
    net = build_petri_net([burst] * 4 + [heal] * 4 + [BOG] * 10, [BEAR] * 10 + [BOG] * 10)
    share = WinShare(AndOrSearch(net, "me"), Potential(net, DeckLines(())))
    tree = TurnTree(share, Counter(), [burst, heal, BOG], [BEAR, BOG])
    root = {**initial_marking(net, active="me", step="main1", life=20), "hand:me": 1.0, "hand:me:Burst": 1.0, "mana:me": 3.0,
            "lib:me": 5.0, "lib:me:Heal": 1.0, "lib:me:Burst": 1.0, "lib:me:Bog": 3.0}
    tree.root, tree.base = root, tree.anonymes(root)
    order = {"me": ["Bog", "Burst", "Heal", "Bog", "Bog"], "opponent": []}
    after = tree.pioche(net.settle(net.fire(root, "cast:me:Burst")), order)
    assert (after["lifeGained:me"], after["gy:me:Heal"], after["lib:me"]) == (4, 1, 4)  # found, cast, and it resolved
    assert order["me"] == ["Bog", "Bog", "Bog", "Burst"]  # what it passed over is on the bottom
