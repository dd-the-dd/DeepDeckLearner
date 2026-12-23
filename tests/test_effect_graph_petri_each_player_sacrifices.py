"""Effects on several permanents at once that leave the choice to their players, or that only tap:
"each player sacrifices a creature", "tap each creature". What the net does not read of them is
flagged when it could favour me. Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
FOE = {"kind": "opponentsOf", "player": YOU}
EVERYONE = {"kind": "eachPlayer"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
EACH = {"kind": "eachPermanent", "where": CREATURE}
ONE = {"kind": "integer", "value": 1}


def _creature(name: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "types": ["Creature"], "manaCost": "{1}{G}", "power": "2",
            "toughness": "2", "rules": list(rules)}


def _spell(name: str, *effects: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{W}",
            "rules": [{"kind": "spellAbility", "source": SELF, "effects": list(effects)}]}


def _loop(players: dict[str, Any]) -> dict[str, Any]:
    who = {"kind": "boundValue", "id": "each"}
    return {"kind": "forEachPlayer", "bind": "each", "players": players, "effects": [
        {"kind": "sacrificePermanents", "performer": who, "player": who, "count": ONE, "where": CREATURE}]}


BEAR = _creature("Bear")
EMBER = _creature("Ember", {  # when this dies, each opponent loses 2 life
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": FOE}]})
SCOPED = {"kind": "sacrificePermanentsEachPlayer", "controller": YOU, "count": ONE, "where": CREATURE}


def _ready(net: Any, caster: str, spell: str) -> dict[str, float]:
    marking = initial_marking(net, active=caster, step="main1")
    marking.update({f"hand:{caster}": 1, f"hand:{caster}:{spell}": 1, f"mana:{caster}": 1, f"mana:{caster}:W": 1,
                    "bf:me:Bear": 1, "perms:me": 1, "creatures:me": 1,
                    "bf:opponent:Ember": 1, "perms:opponent": 1, "creatures:opponent": 1})
    return marking


@pytest.mark.parametrize("caster", ["me", "opponent"])
@pytest.mark.parametrize(("effect", "everyone"), [
    (_loop(EVERYONE), True), ({**SCOPED, "scope": "allPlayers"}, True),
    (_loop(FOE), False), ({**SCOPED, "scope": "opponents"}, False)])
def test_each_player_sacrifices_a_creature_of_their_choice(effect: dict[str, Any], everyone: bool, caster: str) -> None:
    toll = _spell("Toll", effect)
    net = build_petri_net([toll] * 10 + [BEAR] * 10, [toll] * 10 + [EMBER] * 10)
    after = net.settle(net.fire(_ready(net, caster, "Toll"), f"cast:{caster}:Toll"))
    mine, theirs = everyone or caster == "opponent", everyone or caster == "me"
    assert after.get("gy:me:Bear", 0) == mine and after.get("perms:me", 0) == (not mine)
    assert after.get("edict:opponent", 0) == theirs  # theirs to choose: an answer the search covers
    if theirs:
        after = net.settle(net.fire(after, "edict:opponent:Ember"))
        assert after["gy:opponent:Ember"] == 1 and after["lifeLost:me"] == 2
    assert not any(v for p, v in after.items() if p.startswith("approx"))


@pytest.mark.parametrize(("effect", "flagged"), [
    ({**SCOPED, "scope": "allPlayers", "all": True}, True), ({**SCOPED, "scope": "opponents", "all": True}, False),
    ({**SCOPED, "scope": "allPlayers", "where": None}, True),
    ({"kind": "conditional", "condition": {"kind": "always"}, "then": [_loop(EVERYONE)]}, True)])
def test_a_sacrifice_of_mine_the_net_does_not_read_is_flagged(effect: dict[str, Any], flagged: bool) -> None:
    net = build_petri_net([_spell("Toll", effect)] * 10 + [BEAR] * 10, [EMBER] * 20)
    after = net.settle(net.fire(_ready(net, "me", "Toll"), "cast:me:Toll"))
    assert bool(after.get("approxSacrifice")) == flagged


def test_tap_each_taps_every_creature_on_both_sides() -> None:
    hush = _spell("Hush", {"kind": "tapPermanent", "permanent": EACH})
    net = build_petri_net([BEAR] * 20, [hush] * 10 + [EMBER] * 10)
    marking = _ready(net, "opponent", "Hush")
    marking.update({"bf:me:Bear": 2, "new:me:Bear": 1, "perms:me": 3, "creatures:me": 3})
    after = net.settle(net.fire(marking, "cast:opponent:Hush"))
    assert after["tapped:me:Bear"] == 3 and after["tapped:opponent:Ember"] == 1 and after["perms:me"] == 3


def test_another_effect_of_theirs_on_each_permanent_is_flagged() -> None:
    crown = _spell("Crown", {"kind": "gainControlPermanent", "permanent": EACH, "controller": YOU,
                             "duration": {"kind": "untilEndOfCurrentTurn"}})
    net = build_petri_net([crown] * 10 + [BEAR] * 10, [crown] * 10 + [EMBER] * 10)
    for caster, flagged in (("opponent", True), ("me", False)):
        casts = [t for t in net.transitions.values() if t.kind == "cast" and t.side == caster and t.card == "Crown"]
        assert casts and all(any(p == "approxEach" for p, _ in t.outputs) == flagged for t in casts)
