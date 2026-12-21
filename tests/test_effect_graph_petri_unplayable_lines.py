"""Lines the net must not offer because no game can play them, read from hand-built Engine IR:
- the cards one draw request asks for are drawn at once, no move between them;
- a spell of mine let go from the stack resolves (or the line stops): no step ends over it;
- -X/-X kills an attacking or blocking creature, and a blocked attacker, as it kills one at rest;
- -X/-X on one creature of a kind with several copies shrinks that creature, not the kind;
- "each player returns a creature card from their graveyard to the battlefield" returns the
  opponent's card too, their choice, with its enter triggers."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ONE = {"kind": "integer", "value": 1}


def _creature(name: str, power: int, toughness: int, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(toughness), "rules": rules or []}


BEAR = _creature("Bear", 2, 2)
MARTYR = _creature("Martyr", 1, 1, [{  # sacrifice it: its controller gains 1 life (instant speed)
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
    "declaration": {"kind": "castingDeclaration", "decisions": []},
    "effects": [{"kind": "gainLife", "amount": ONE, "player": CONTROLLER}]}])
STUDY = {"name": "Study", "typeLine": "Sorcery", "manaCost": "{U}",  # draw two cards
         "rules": [{"kind": "spellAbility", "source": SELF,
                    "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 2}, "player": CONTROLLER}]}]}


# -- a draw request is drawn at once -----------------------------------------------------------------


def test_once_a_draw_request_has_drawn_a_card_only_draws_move_until_it_is_done() -> None:
    net = build_petri_net([STUDY] * 10 + [MARTYR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Study": 1, "mana:me": 1, "mana:me:U": 1, "bf:me:Martyr": 1,
                    "creatures:me": 1, "perms:me": 1, "lib:me:Martyr": 5, "lib:me:Study": 5, "lib:me": 10})
    asked = net.settle(net.fire(marking, "cast:me:Study"))
    assert asked["drawReq:me"] == 2
    enabled = {t.id for t in net.enabled_transitions(asked)}
    assert "act:me:Martyr:0" in enabled  # before the first card: not yet drawing
    drawn = net.settle(net.fire(asked, "draw:me:Martyr"))
    assert drawn["drawReq:me"] == 1
    moves = [t for t in net.enabled_transitions(drawn) if not t.urgent]
    assert moves and all(t.kind == "draw" for t in moves), [t.id for t in moves]
    done = net.settle(net.fire(drawn, "draw:me:Study"))
    assert not done.get("drawReq:me")
    assert "act:me:Martyr:0" in {t.id for t in net.enabled_transitions(done)}


# -- a spell let go from the stack resolves before the step ends -------------------------------------

BLINK: dict[str, Any] = {  # exile target creature you control, then return it
    "name": "Blink", "typeLine": "Instant", "manaCost": "{U}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}}]},
               "effects": [{"kind": "exilePermanent", "bind": "exiledObject",
                            "permanent": {"kind": "chosenTargets", "id": "targetPermanent"}},
                           {"kind": "moveCards", "bind": "movedOntoBattlefield",
                            "cards": {"kind": "boundObjects", "binding": "exiledObject"},
                            "to": {"kind": "battlefield", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}},
                                   "tapped": False}}]}]}
COPIER = _creature("Copier", 1, 1, [  # flash; when it enters, copy target instant or sorcery spell you control
    {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flash"}},
    {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
     "declaration": {"kind": "castingDeclaration", "decisions": [
         {"kind": "chooseTargets", "id": "targetSpell", "minimum": 1, "maximum": 1,
          "candidates": {"kind": "spells", "controller": CONTROLLER, "where": {"kind": "or", "operands": [
              {"kind": "cardTypeContains", "value": "Instant"}, {"kind": "cardTypeContains", "value": "Sorcery"}]}}}]},
     "effects": [{"kind": "copyStackItem", "controller": CONTROLLER, "mayChooseNewTargets": True,
                  "object": {"kind": "chosenTarget", "id": "targetSpell"}}]}])


def test_a_released_spell_none_of_whose_resolutions_can_fire_ends_no_step() -> None:
    net = build_petri_net([BLINK] * 10 + [COPIER] * 5 + [BEAR] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "hand:me:Blink": 1, "hand:me:Copier": 1,
                    "hand:me": 2, "mana:me": 2, "mana:me:U": 2})
    kept = net.settle(net.fire(marking, "cast:me:Blink@Bear~keep"))
    released = net.settle(net.fire(kept, "cast:me:Blink@Bear~release"))
    mark = next(p for p, v in released.items() if v and p.startswith("held:me:"))
    passes = [t for t in net.transitions.values() if t.kind == "pass"]
    assert not any(net.enabled(released, t) for t in passes)  # it resolves first
    assert net.resolve_held(released).get("gy:me:Blink") == 1
    # its target is there, yet no resolution of it can fire (a count it takes is spent): the line stops
    stuck = {**released, "creatures:me": 0}
    assert not any(net.enabled(stuck, t) for t in net.resolvers[mark])
    assert not any(net.enabled(stuck, t) for t in passes)


# -- -X/-X in combat, and on one creature of a kind with several -----------------------------------


def _shrink(name: str, x: int) -> dict[str, Any]:
    """An instant: target creature gets -X/-X until end of turn."""
    return {"name": name, "typeLine": "Instant", "manaCost": "{B}",
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                            "candidates": {"kind": "permanents", "where": CREATURE}}]},
                       "effects": [{"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
                                    "object": {"kind": "chosenTarget", "id": "targetPermanent"},
                                    "power": {"kind": "integer", "value": -x}, "toughness": {"kind": "integer", "value": -x}}]}]}


WITHER = _shrink("Wither", 2)
SAC_BEAR = {**MARTYR, "name": "Sacker", "power": "2", "toughness": "2"}  # a 2/2 its controller may sacrifice


def _kills(net: Any, t: Any, place: str) -> bool:
    return any(p == place for p, _ in t.inputs)


def test_minus_x_kills_a_blocking_creature_and_one_of_mine_that_attacks() -> None:
    net = build_petri_net([WITHER] * 10 + [_creature("Ox", 2, 2)] * 10, [BEAR] + [_creature("Elk", 3, 3)] * 19)
    blocker = [t for tid, t in net.transitions.items() if tid.startswith("cast:me:Wither@Bear")
               and _kills(net, t, "blocking:opponent:Bear")]
    assert blocker  # one copy of it: its own toughness, lethal as it blocks
    assert ("fallen:me:opponent:Bear", 1.0) in [(p, w.value({})) for p, w in blocker[0].outputs]
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"hand:me": 1, "hand:me:Wither": 1, "mana:me": 1, "mana:me:B": 1,
                    "blocking:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "atk:me:Ox": 1, "creatures:me": 1, "perms:me": 1})
    enabled = [t for t in net.enabled_transitions(marking) if t.id.startswith("cast:me:Wither")]
    assert any(_kills(net, t, "blocking:opponent:Bear") for t in enabled)
    assert any(_kills(net, t, "atk:me:Ox") for t in enabled)  # my own attacker too


def test_minus_x_on_an_attacker_its_controller_can_answer_has_a_lethal_resolution_when_blocked() -> None:
    net = build_petri_net([WITHER] * 20, [SAC_BEAR] + [_creature("Elk", 3, 3)] * 19)
    blocked = [t for tid, t in net.transitions.items() if tid.startswith("cast:me:Wither@Sacker") and "~cast@blocked:" in tid]
    assert blocked  # it waits on the stack: the opponent may sacrifice it in answer
    mark = next(p for p, _ in blocked[0].outputs if p.startswith("held:"))
    lethal = [t for t in net.resolvers[mark] if any(p.startswith("pair:opponent:Sacker:") for p, _ in t.inputs)]
    assert lethal and all(_kills(net, t, "creatures:opponent") for t in lethal)
    in_combat = [t for t in net.resolvers[mark] if _kills(net, t, "atk:opponent:Sacker")
                 or _kills(net, t, "blocking:opponent:Sacker")]
    assert {"atk", "blocking"} <= {p.split(":", 1)[0] for t in in_combat for p, _ in t.inputs}


def test_two_creatures_of_a_kind_each_shrunk_once_both_survive() -> None:
    ogre = _creature("Ogre", 3, 3)
    net = build_petri_net([WITHER] * 20, [ogre] * 20)  # many copies: two may be in play
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Wither": 2, "mana:me": 2, "mana:me:B": 2,
                    "bf:opponent:Ogre": 2, "creatures:opponent": 2, "perms:opponent": 2})
    once = net.settle(net.fire(marking, "cast:me:Wither@Ogre:marked"))
    assert once["bf:opponent:Ogre"] == 2 and once["dmg:opponent:Ogre"] == 2  # on that one creature
    assert not once.get("toughEot:opponent:Ogre")  # not on the kind
    enabled = {t.id for t in net.enabled_transitions(once) if t.id.startswith("cast:me:Wither@Ogre")}
    assert "cast:me:Wither@Ogre" in enabled  # the same one again: -4/-4 on a 3/3
    assert "cast:me:Wither@Ogre:another" in enabled  # the other one: it lives
    twice = net.settle(net.fire(once, "cast:me:Wither@Ogre:another"))
    assert twice["bf:opponent:Ogre"] == 2 and twice["creatures:opponent"] == 2
    from deepdeck_examples.effect_graph.petri import toughness_left
    assert toughness_left("opponent", "Ogre", net.kinds[("opponent", "Ogre")]).value(twice) == 3


def test_a_one_damage_ping_does_not_kill_either_of_two_creatures_shrunk_once() -> None:
    ping = {"name": "Ping", "typeLine": "Instant", "manaCost": "{R}",
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"id": "target", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                            "candidates": {"kind": "permanents", "where": CREATURE}}]},
                       "effects": [{"kind": "dealDamage", "amount": ONE, "recipient": {"id": "target", "kind": "chosenTarget"}}]}]}
    brute = _creature("Brute", 4, 4)
    net = build_petri_net([WITHER] * 10 + [ping] * 10, [brute] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Wither": 2, "hand:me:Ping": 1, "mana:me": 3, "mana:me:B": 2, "mana:me:R": 1,
                    "bf:opponent:Brute": 2, "creatures:opponent": 2, "perms:opponent": 2})
    shrunk = net.settle(net.fire(net.settle(net.fire(marking, "cast:me:Wither@Brute:marked")),
                                 "cast:me:Wither@Brute:another"))
    pings = [t for t in net.enabled_transitions(shrunk) if t.id.startswith("cast:me:Ping@Brute")]
    assert pings and not any(_kills(net, t, "bf:opponent:Brute") for t in pings)  # each is a 2/2 now


# -- each player returns a creature card from their graveyard -----------------------------------------

THEIR_GRAVEYARD = {"kind": "cardsInZone", "where": CREATURE, "zone": {"kind": "graveyard", "player": CONTROLLER}}
ROUSE: dict[str, Any] = {  # each player returns a creature card from their graveyard to the battlefield
    "name": "Rouse", "typeLine": "Sorcery", "manaCost": "{1}{B}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "forEachPlayer", "bind": "performer0", "players": {"kind": "eachPlayer"}, "effects": [
            {"kind": "chooseCards", "id": "chosenZoneCards", "from": THEIR_GRAVEYARD, "player": CONTROLLER,
             "performer": {"kind": "boundValue", "id": "performer0"},
             "count": {"kind": "minimum", "operands": [ONE, {"kind": "countObjects", "objects": THEIR_GRAVEYARD}]}},
            {"kind": "moveCards", "bind": "movedOntoBattlefield",
             "cards": {"kind": "decisionResult", "decisionId": "chosenZoneCards"},
             "performer": {"kind": "boundValue", "id": "performer0"},
             "to": {"kind": "battlefield", "player": CONTROLLER, "tapped": False}}]}]}]}


def _enters(effect: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
            "effects": [effect]}


DRAINER = _creature("Drainer", 1, 1, [_enters({"kind": "loseLife", "amount": {"kind": "integer", "value": 2},
                                               "player": {"kind": "opponentsOf", "player": CONTROLLER}})])
MENDER = _creature("Mender", 1, 1, [_enters({"kind": "gainLife", "player": CONTROLLER,
                                             "amount": {"kind": "integer", "value": 3}})])
FLYER = _creature("Flyer", 2, 2, [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flying"}}])


def test_each_player_returns_a_creature_card_the_opponents_one_is_their_pick() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch

    net = build_petri_net([ROUSE] * 6 + [DRAINER] * 7 + [FLYER] * 7, [MENDER] * 10 + [BEAR] * 10)
    theirs = {tid: t for tid, t in net.transitions.items() if t.side == "opponent" and t.provenance.get("owes")
              and t.provenance.get("card") == "Rouse"}
    assert {t.provenance.get("picks") for t in theirs.values()} >= {"Mender", "Bear"}  # one per card of theirs
    mender = next(t for t in theirs.values() if t.provenance.get("picks") == "Mender")
    assert ("lifeGained:opponent", 3.0) in [(p, w.value({})) for p, w in mender.outputs]  # its enter trigger
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Rouse": 1, "mana:me": 2, "mana:me:B": 2,
                    "gy:me:Drainer": 1, "gy:me": 1, "bf:me:Flyer": 1, "creatures:me": 1, "perms:me": 1,
                    "startLife:opponent": 4, "gy:opponent:Mender": 1, "gy:opponent": 1})
    # my Drainer takes 2, my flyer 2 more: 4, unless their Mender comes back and gains them 3
    result = AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=30)
    assert result.status != "proven"
    alone = {**marking, "gy:opponent:Mender": 0, "gy:opponent": 0}  # nothing of theirs to return
    assert AndOrSearch(net, "me").prove(alone, max_nodes=3000, max_seconds=30).status == "proven"
