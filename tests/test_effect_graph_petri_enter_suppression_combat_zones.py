"""Enter triggers, counters, combat places and life gain, read from hand-built Engine IR: an
effect on the entering creature's controller named through the event it observes hurts that
player; a static that stops creatures entering from triggering abilities stops them (its own
entry included) until it leaves; a creature entering with X +1/+1 counters keeps them as
counters and survives; a blocked attacker, or one done striking, is still on the battlefield and
still attacking; "players can't gain life" stops lifelink."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ON_BATTLEFIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
WATCHER: dict[str, Any] = {  # whenever another creature enters, 1 damage to that creature's controller
    "name": "Watcher", "typeLine": "Creature — Beast", "manaCost": "{2}{R}", "power": "3", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentEntered", "where": CREATURE, "anyController": True, "excludeSource": True},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "controllerOf",
                                          "object": {"kind": "observedEventObject", "event": "permanentEntered"}}}]}],
}
HUSH: dict[str, Any] = {  # creatures entering the battlefield don't cause abilities to trigger
    "name": "Hush", "typeLine": "Creature — Bird", "manaCost": "{2}{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
               "modifiers": [{"kind": "suppressTriggerCreation",
                              "causedBy": {"kind": "enterBattlefield",
                                           "object": {"kind": "eventObject", "where": CREATURE}}}]}],
}
HERALD: dict[str, Any] = {  # when it enters, each opponent loses 2 life
    "name": "Herald", "typeLine": "Creature — Elf", "manaCost": "{1}{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2},
                            "player": {"kind": "opponentsOf", "player": YOU}}]}],
}
SLAY: dict[str, Any] = {  # destroy target creature
    "name": "Slay", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "targetPermanent"}}]}],
}
GOLEM: dict[str, Any] = {  # enters with X +1/+1 counters; remove one: 1 damage to any target
    "name": "Coil Golem", "typeLine": "Artifact Creature — Golem", "manaCost": "{X}{X}", "power": "0", "toughness": "0",
    "rules": [{"kind": "replacementEffect", "source": SELF,
               "event": {"kind": "wouldEnterBattlefield", "object": SELF},
               "replacement": [{"kind": "putEnteringCounters", "counter": "+1/+1",
                                "count": {"kind": "decisionResult", "decisionId": "xValue"}}]},
              {"kind": "activatedAbility", "source": SELF,
               "costs": [{"kind": "removeCounters", "object": SELF, "counter": "+1/+1",
                          "count": {"kind": "integer", "value": 1}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": SELF,
                            "recipient": {"kind": "chosenTarget", "id": "target"}}]}],
}
JAILER: dict[str, Any] = {  # when it enters, exile an opposing creature until it leaves
    "name": "Jailer", "typeLine": "Creature — Cleric", "manaCost": "{1}{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE,
                                   "controller": {"kind": "opponentsOf", "player": YOU}}}]},
               "effects": [{"kind": "exilePermanent", "permanent": {"kind": "chosenTarget", "id": "targetPermanent"},
                            "until": {"kind": "sourceLeavesBattlefield"}}]}],
}
REPEL: dict[str, Any] = {  # exile target attacking creature
    "name": "Repel", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents",
                                   "where": {"kind": "and", "operands": [{"kind": "isAttacking"}, CREATURE]}}}]},
               "effects": [{"kind": "exilePermanent", "permanent": {"kind": "chosenTarget", "id": "targetPermanent"}}]}],
}
WARD: dict[str, Any] = {  # players can't gain life
    "name": "Ward", "typeLine": "Enchantment", "manaCost": "{1}{R}",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_BATTLEFIELD,
               "modifiers": [{"kind": "prohibitPlayerAction", "action": "gainLife", "players": {"kind": "eachPlayer"}}]}],
}
LIFER: dict[str, Any] = {"name": "Lifer", "typeLine": "Creature — Bat", "manaCost": "{1}{B}", "power": "2",
                         "toughness": "2", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                      "ability": {"kind": "lifelink"}}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
DRAKE: dict[str, Any] = {"name": "Drake", "typeLine": "Creature — Dragon", "manaCost": "{1}{R}",
                         "power": "2", "toughness": "2", "rules": []}


def test_my_creature_entering_hurts_me_through_the_observed_event_object() -> None:
    net = build_petri_net([BEAR] * 20, [WATCHER] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bear": 1, "mana:me": 2, "mana:me:G": 2,
                    "bf:opponent:Watcher": 1, "creatures:opponent": 1, "perms:opponent": 1})
    cast = net.fire(marking, "cast:me:Bear")
    assert cast.get("trig:opponent:Watcher:0:me") == 1 and not cast.get("trig:opponent:Watcher:0")
    hit = net.settle(net.fire(cast, "trigger:opponent:Watcher:0:me"))
    assert hit["lifeLost:me"] == 1 and not hit.get("lifeLost:opponent")


def test_a_trigger_suppression_stops_enter_triggers_until_its_source_leaves() -> None:
    net = build_petri_net([HUSH] * 5 + [HERALD] * 5 + [BEAR] * 10, [WATCHER] * 10 + [SLAY] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Hush": 1, "hand:me:Bear": 1, "hand:me:Herald": 1,
                    "mana:me": 7, "mana:me:W": 3, "mana:me:G": 4,
                    "bf:opponent:Watcher": 1, "creatures:opponent": 1, "perms:opponent": 1})
    # its own entry is checked with its static there (CR 603.2, 603.6d): nothing triggers
    hushed = net.settle(net.fire(marking, "cast:me:Hush"))
    assert hushed["prohibit:trigger:me:Hush"] == 1 and hushed["prohibit:trigger:opponent:Hush"] == 1
    assert not any(k.startswith("trig:") for k, v in hushed.items() if v)
    bear = net.settle(net.fire(hushed, "cast:me:Bear"))
    assert not any(k.startswith("trig:") for k, v in bear.items() if v)  # a listener's trigger stopped
    assert not net.enabled(hushed, net.transitions["cast:me:Herald"])  # its own enter trigger stopped
    quiet = net.settle(net.fire(hushed, "cast:me:Herald~quiet"))
    assert quiet["new:me:Herald"] == 1 and not quiet.get("lifeLost:opponent")
    # the source leaves: they trigger again
    slay = next(t for t in net.transitions.values() if t.card == "Slay" and t.provenance.get("target") == "Hush"
                and net.enabled({**hushed, "hand:opponent": 1, "hand:opponent:Slay": 1, "mana:opponent": 1,
                                 "mana:opponent:B": 1, "bf:me:Hush": 1, "new:me:Hush": 0}, t))
    gone = net.resolve_held(net.fire({**hushed, "hand:opponent": 1, "hand:opponent:Slay": 1, "mana:opponent": 1,
                                      "mana:opponent:B": 1, "bf:me:Hush": 1, "new:me:Hush": 0}, slay))
    assert gone["gy:me:Hush"] == 1
    assert not gone.get("prohibit:trigger:me:Hush") and not gone.get("prohibit:trigger:opponent:Hush")
    assert net.fire(gone, "cast:me:Bear")["trig:opponent:Watcher:0:me"] == 1
    assert not net.enabled(gone, net.transitions["cast:me:Herald~quiet"])
    assert net.settle(net.fire(gone, "cast:me:Herald"))["lifeLost:opponent"] == 2


def test_a_creature_entering_with_one_counter_survives_and_can_remove_it() -> None:
    net = build_petri_net([GOLEM] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Coil Golem": 1, "mana:me": 2, "mana:me:C": 2})
    golem = net.settle(net.fire(marking, "cast:me:Coil Golem:x1"))
    assert golem["new:me:Coil Golem"] == 1 and golem["counters:me"] == 1 and golem["ctr:me:Coil Golem"] == 1
    assert net.kinds[("me", "Coil Golem")]["toughness"] + golem.get("tough:me:Coil Golem", 0) == 1  # a 1/1
    pings = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Coil Golem"]
    assert any(net.enabled(golem, t) for t in pings)  # the counter pays the cost


def test_an_exile_until_its_source_leaves_holds_while_the_source_is_blocked_or_done() -> None:
    net = build_petri_net([JAILER] * 10 + [BEAR] * 10, [BEAR] * 10 + [DRAKE] * 10)
    pair = next(p for p, held in net.pairs.items() if held == ("me", "Jailer") and p.endswith(":opponent:Bear"))
    marking = initial_marking(net, active="me", step="combatDamage")
    marking.update({"held:me:Jailer:opponent:Drake": 1, "exile:opponent": 1, pair: 1, "blocking:opponent:Bear": 1,
                    "creatures:me": 1, "perms:me": 1, "creatures:opponent": 1, "perms:opponent": 1})
    returned = "until:me:Jailer:opponent:Drake"
    assert not net.enabled(marking, net.transitions[returned])  # blocked, it is still on the battlefield
    done = {**marking, pair: 0, "blocking:opponent:Bear": 0, "done:me:Jailer": 1}
    assert not net.enabled(done, net.transitions[returned])  # it has struck: still there
    assert net.enabled({**done, "done:me:Jailer": 0, "gy:me:Jailer": 1, "creatures:me": 0, "perms:me": 0},
                       net.transitions[returned])


def test_a_target_attacking_creature_may_be_a_blocked_attacker() -> None:
    net = build_petri_net([REPEL] * 10 + [BEAR] * 10, [DRAKE] * 20)
    pair = next(p for p, held in net.pairs.items() if held == ("opponent", "Drake") and p.endswith(":me:Bear"))
    marking = initial_marking(net, active="opponent", step="declareBlockers")
    marking.update({"hand:me": 1, "hand:me:Repel": 1, "mana:me": 1, "mana:me:W": 1, pair: 1,
                    "blockedKind:opponent:Drake": 1, "blocking:me:Bear": 1, "creatures:me": 1, "perms:me": 1,
                    "creatures:opponent": 1, "perms:opponent": 1})
    casts = [t for t in net.transitions.values() if t.card == "Repel" and net.enabled(marking, t)]
    assert casts
    after = net.resolve_held(net.fire(marking, casts[0]))
    assert not after.get(pair) and after["exile:opponent"] == 1 and not after.get("creatures:opponent")


def test_lifelink_gains_nothing_while_players_cannot_gain_life() -> None:
    net = build_petri_net([LIFER] * 20, [WARD] * 10 + [BEAR] * 10)
    hit = net.transitions["hit:me:Lifer:combatDamage"]  # unblocked: its damage to the player
    marking = initial_marking(net, active="me", step="combatDamage")
    marking.update({"atk:me:Lifer": 1, "creatures:me": 1, "perms:me": 1})
    assert net.enabled(marking, hit)
    assert net.fire(marking, hit)["lifeGained:me"] == 2
    warded = {**marking, "bf:opponent:Ward": 1, "perms:opponent": 1,
              "prohibit:gainLife:me:Ward": 1, "prohibit:gainLife:opponent:Ward": 1}
    assert not net.fire(warded, hit).get("lifeGained:me")
