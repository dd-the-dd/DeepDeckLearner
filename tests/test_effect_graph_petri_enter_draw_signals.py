"""Fidelity of event signals and damage targets, read from hand-built Engine IR:
- every draw sends its player's draw signal, an unseen card's too;
- "whenever an artifact enters" listens to artifacts only, a token a trigger makes included;
- a player-or-planeswalker target keeps its damage to the player beside a creature target;
- lethal damage counts the creature's toughness bonuses (+1/+1 counters)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
FOES = {"kind": "opponentsOf", "player": YOU}
ONE = {"kind": "integer", "value": 1}
CREATURES = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}


def _creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(toughness), "rules": []}


BEAR, ELK, SMALL = _creature("Bear", 2, 2), _creature("Elk", 2, 2), _creature("Small", 1, 2)


def _ping_on(event: dict[str, Any]) -> dict[str, Any]:
    """An enchantment: on `event`, 1 damage to each opponent."""
    return {"name": "Pinger", "typeLine": "Enchantment", "manaCost": "{1}{R}",
            "rules": [{"kind": "triggeredAbility", "source": SELF, "event": event,
                       "effects": [{"kind": "dealDamage", "amount": ONE, "recipient": FOES}]}]}


def _target(candidates: dict[str, Any], minimum: int = 1, name: str = "target") -> dict[str, Any]:
    return {"id": name, "kind": "chooseTargets", "minimum": minimum, "maximum": 1, "candidates": candidates}


def _damage(amount: int, target: str = "target") -> dict[str, Any]:
    return {"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
            "recipient": {"id": target, "kind": "chosenTarget"}}


def test_an_unseen_draw_fires_the_draw_trigger() -> None:
    pinger = _ping_on({"kind": "cardDrawn", "opponentOfSourceController": True})
    gift = {"name": "Gift", "typeLine": "Sorcery", "manaCost": "{U}",
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [_target({"kind": "players"})]},
                       "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 2},
                                    "player": {"id": "target", "kind": "chosenTarget"}}]}]}
    net = build_petri_net([pinger] * 10 + [gift] * 10, [BEAR] * 10 + [ELK] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Gift": 1, "mana:me": 1, "mana:me:U": 1, "bf:me:Pinger": 1,
                    "perms:me": 1, "lib:opponent": 30, "libSeen:opponent": 0})
    marking = net.fire(marking, "cast:me:Gift")
    for name in ("Bear", "Elk"):  # the library is unseen: each draw may be any card of the list
        marking = net.settle(net.fire(marking, f"draw:opponent:{name}@unseen"))
    assert marking["lifeLost:opponent"] == 2


ARTIFACT_PINGER = _ping_on({"kind": "permanentEntered", "player": YOU,
                            "where": {"kind": "cardTypeContains", "value": "Artifact"}})
MAKER: dict[str, Any] = {  # at its controller's upkeep, an artifact token (no creature)
    "name": "Maker", "typeLine": "Enchantment", "manaCost": "{2}",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "stepBegan", "step": "upkeep", "player": YOU},
               "effects": [{"kind": "createTokens", "quantity": ONE, "controller": YOU,
                            "token": {"types": ["Artifact"], "subtypes": ["Gizmo"], "colors": [], "abilities": []}}]}],
}


def test_an_artifact_token_a_trigger_makes_fires_the_artifact_enters_trigger() -> None:
    net = build_petri_net([MAKER] * 10 + [ARTIFACT_PINGER] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Maker": 1, "bf:me:Pinger": 1, "perms:me": 2, "trig:me:Maker:0": 1})
    marking = net.settle(net.fire(marking, "trigger:me:Maker:0"))
    assert marking["artifacts:me"] == 1 and marking["lifeLost:opponent"] == 1


def test_a_creature_that_is_no_artifact_does_not_fire_it() -> None:
    net = build_petri_net([BEAR] * 10 + [ARTIFACT_PINGER] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bear": 1, "mana:me": 2, "mana:me:G": 2, "bf:me:Pinger": 1, "perms:me": 1})
    marking = net.settle(net.fire(marking, "cast:me:Bear"))
    assert marking["creatures:me"] == 1 and not marking.get("lifeLost:opponent")


def test_a_creature_target_keeps_the_damage_to_the_player_or_planeswalker_target() -> None:
    blaster = {
        "name": "Blaster", "typeLine": "Creature — Goblin", "manaCost": "{2}{R}", "power": "2", "toughness": "2",
        "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
                   "declaration": {"kind": "castingDeclaration", "decisions": [
                       _target({"kind": "union", "sets": [
                           {"kind": "opponents"},
                           {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Planeswalker"}}]},
                           name="face"),
                       _target(CREATURES, minimum=0, name="body")]},
                   "effects": [_damage(3, "face"), _damage(3, "body")]}]}
    net = build_petri_net([blaster] * 20, [BEAR] * 20)
    variants = [t for tid, t in net.transitions.items() if tid.startswith("cast:me:Blaster@Bear")]
    assert variants
    for t in variants:
        assert [w.value({}) for p, w in t.outputs if p == "lifeLost:opponent"] == [3.0], t.id


def test_lethal_damage_counts_the_counters_on_the_creature() -> None:
    burst = {"name": "Burst", "typeLine": "Instant", "manaCost": "{R}",
            "rules": [{"kind": "spellAbility", "source": SELF,
                       "declaration": {"kind": "castingDeclaration", "decisions": [_target(CREATURES)]},
                       "effects": [_damage(3)]}]}
    net = build_petri_net([burst] * 20, [SMALL] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Burst": 1, "mana:me": 1, "mana:me:R": 1,
                    "bf:opponent:Small": 1, "creatures:opponent": 1, "perms:opponent": 1})
    enabled = {t.id for t in net.enabled_transitions(marking) if t.id.startswith("cast:me:Burst@Small")}
    assert "cast:me:Burst@Small" in enabled  # a 1/2: 3 damage kills it
    marking["tough:opponent:Small"] = 2  # two +1/+1 counters: a 3/4
    enabled = {t.id for t in net.enabled_transitions(marking) if t.id.startswith("cast:me:Burst@Small")}
    assert enabled == {"cast:me:Burst@Small:marked"}
    after = net.settle(net.fire(marking, "cast:me:Burst@Small:marked"))
    assert after["bf:opponent:Small"] == 1 and after["dmg:opponent:Small"] == 3
