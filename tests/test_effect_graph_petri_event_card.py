"""Triggers acting on the card their event names (`triggeringCard`), created triggers
(`installCreatedTrigger`) and Auras on a creature that entered this turn, read from hand-built
Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.graph import build_effect_graph
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
OPPONENT = {"kind": "opponentsOf", "player": YOU}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
NONTOKEN_CREATURE = {"kind": "and", "operands": [CREATURE, {"kind": "not", "operand": {"kind": "isToken"}}]}
EVENT_CARD = {"kind": "triggeringCard"}


def creature(name: str, power: int, toughness: int, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{1}{B}", "power": str(power),
            "toughness": str(toughness), "rules": rules or []}


ENTERS_DRAIN = {"kind": "triggeredAbility", "source": SELF,  # when it enters, each opponent loses 2 life
                "event": {"kind": "enterBattlefield", "object": SELF},
                "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": OPPONENT}]}
SACRIFICE_ITSELF = {"kind": "activatedAbility", "source": SELF,  # sacrifice it: gain 1 life
                    "costs": [{"kind": "sacrificePermanent", "permanent": SELF}],
                    "declaration": {"kind": "castingDeclaration", "decisions": []},
                    "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}
DRAINER = creature("Drainer", 1, 1, [ENTERS_DRAIN, SACRIFICE_ITSELF])
COPY_ON_DEATH = {  # whenever another nontoken creature you control dies, you may exile it; if you do, a 1/1 copy
    "kind": "triggeredAbility", "source": SELF,
    "event": {"kind": "permanentDied", "where": NONTOKEN_CREATURE, "player": YOU, "excludeSource": True},
    "effects": [{"kind": "optionalAction", "player": YOU,
                 "action": {"kind": "moveCards", "cards": EVENT_CARD, "to": {"kind": "exile"}},
                 "onPerformed": [{"kind": "createTokens", "controller": YOU, "quantity": {"kind": "integer", "value": 1},
                                  "token": {"kind": "copyOf", "object": EVENT_CARD, "except": [
                                      {"kind": "setBasePowerToughness", "power": {"kind": "integer", "value": 1},
                                       "toughness": {"kind": "integer", "value": 1}}]}}]}]}
MOURNER: dict[str, Any] = {"name": "Mourner", "typeLine": "Enchantment", "manaCost": "{2}{B}",
                           "rules": [COPY_ON_DEATH]}
WARDEN = creature("Warden", 2, 2, [COPY_ON_DEATH])
ALTAR: dict[str, Any] = {  # sacrifice two creatures: gain 1 life
    "name": "Altar", "typeLine": "Artifact", "manaCost": "{2}", "rules": [{
        "kind": "activatedAbility", "source": SELF,
        "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder:0"}},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "fodder:1"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseObjects", "id": "fodder", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 2}},
             "candidates": {"kind": "permanents", "where": CREATURE, "controller": YOU}}]},
        "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}]}
RETURNER: dict[str, Any] = {  # Aura: when enchanted creature dies, return that card to the battlefield under your control
    "name": "Returner", "typeLine": "Enchantment — Aura", "manaCost": "{1}{B}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "attachedPermanentDied"},
         "effects": [{"kind": "moveCards", "cards": EVENT_CARD, "to": {"kind": "battlefield", "player": YOU}}]}]}
SMITE: dict[str, Any] = {  # destroy target creature
    "name": "Smite", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"id": "target", "kind": "chosenTarget"}}]}]}
OTHERS_SHRINK = {"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
                 "power": {"kind": "integer", "value": -1}, "toughness": {"kind": "integer", "value": -1},
                 "object": {"kind": "eachPermanent", "where": CREATURE, "excludeSource": True}}
REAPER = creature("Reaper", 3, 3, [{  # when it enters: whenever a creature dies this turn, each other creature gets -1/-1
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "effects": [{"kind": "installCreatedTrigger", "controller": YOU, "duration": {"kind": "untilEndOfCurrentTurn"},
                 "oneShot": False, "event": {"kind": "permanentDied", "where": CREATURE},
                 "effects": [OTHERS_SHRINK]}]}])
IMP, GNAT, BEAR = creature("Imp", 1, 1, [SACRIFICE_ITSELF]), creature("Gnat", 1, 1), creature("Bear", 2, 2)
MIGHT: dict[str, Any] = {  # Aura: enchanted creature gets +2/+2
    "name": "Might", "typeLine": "Enchantment — Aura", "manaCost": "{G}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}]}


def _play(marking: dict[str, float], net: Any, move: str) -> dict[str, float]:
    """`move` made; one whose cost sets off a trigger is put on the stack and resolves once no
    trigger of mine asks anything."""
    return net.resolve_held(net.fire(marking, move if move in net.transitions else f"{move}~cast"))


def test_the_walker_maps_the_event_card_and_the_created_trigger() -> None:
    graph = build_effect_graph([MOURNER, RETURNER, REAPER, DRAINER] * 5, [SMITE] * 20)
    kinds = {item["kind"] for item in graph["unmapped"]}
    assert not any(k.startswith(("moveCards:triggeringCard", "installCreatedTrigger")) for k in kinds), kinds
    moves = [e for e in graph["edges"] if e["type"] == "moves" and e.get("eventCard")]
    assert {(e["from"], e["to"]) for e in moves} >= {("res:me:graveyard", "res:me:exile"),
                                                      ("res:me:graveyard", "res:me:permanents")}


def test_a_dying_creature_exiled_comes_back_as_a_token_copy_and_drains_again() -> None:
    net = build_petri_net([MOURNER] * 10 + [DRAINER] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Mourner": 1, "bf:me:Drainer": 1, "creatures:me": 1, "perms:me": 2})
    sacrificed = _play(marking, net, "act:me:Drainer:1")
    assert sacrificed["gy:me:Drainer"] == 1 and sacrificed["trig:me:Mourner:0@Drainer"] == 1
    copied = _play(sacrificed, net, "trigger:me:Mourner:0@Drainer")
    token = "token:Drainer:copy:1x1"
    assert copied[f"new:me:{token}"] == 1 and not copied.get("gy:me:Drainer") and copied["exile:me"] == 1
    assert copied["lifeLost:opponent"] == 2 and copied["creatures:me"] == 1  # the copy's enter trigger
    assert net.kinds[("me", token)]["power"] == 1 and net.kinds[("me", token)]["token"]
    declined = _play(sacrificed, net, "trigger:me:Mourner:0@Drainer:declined")
    assert declined["gy:me:Drainer"] == 1 and not declined.get("lifeLost:opponent")
    # the copy dying is a token's death: nothing to exile, no trigger
    assert not any(t.startswith("trigger:me:Mourner:0@token") for t in net.transitions)


def test_two_such_creatures_dying_at_once_each_copies_the_other() -> None:
    net = build_petri_net([WARDEN] * 10 + [ALTAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Warden": 2, "bf:me:Altar": 1, "creatures:me": 2, "perms:me": 3})
    both = next(t for t, tr in net.transitions.items()
                if t.startswith("act:me:Altar") and sum(1 for p, _ in tr.inputs if p == "bf:me:Warden") == 2)
    after = _play(marking, net, both)
    assert after["gy:me:Warden"] == 2 and after["trig:me:Warden:0@Warden"] == 2
    for _ in range(2):
        after = _play(after, net, "trigger:me:Warden:0@Warden")
    assert after["new:me:token:Warden:copy:1x1"] == 2 and not after.get("gy:me:Warden") and after["exile:me"] == 2


def test_a_token_copy_of_the_watcher_watches_too() -> None:
    net = build_petri_net([WARDEN] * 10 + [DRAINER] * 10, [BEAR] * 20)
    token = "token:Warden:copy:1x1"
    marking = initial_marking(net, active="me", step="main1")
    marking.update({f"bf:me:{token}": 2, "bf:me:Drainer": 1, "creatures:me": 3, "perms:me": 3})
    assert _play(marking, net, "act:me:Drainer:1")["trig:me:Warden:0@Drainer"] == 2
    # the card itself, with no copy there, counts once
    marking.update({f"bf:me:{token}": 0, "bf:me:Warden": 1, "creatures:me": 2, "perms:me": 2})
    assert _play(marking, net, "act:me:Drainer:1")["trig:me:Warden:0@Drainer"] == 1


def test_an_aura_returns_the_creature_it_enchanted_which_enters_again() -> None:
    net = build_petri_net([RETURNER] * 10 + [DRAINER] * 10, [SMITE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Drainer": 1, "hand:me:Returner": 1, "mana:me": 4, "mana:me:B": 4})
    cast = _play(marking, net, "cast:me:Drainer")
    assert cast["new:me:Drainer"] == 1 and cast["lifeLost:opponent"] == 2
    enchanted = _play(cast, net, "cast:me:Returner@Drainer")  # on a creature that entered this turn
    assert enchanted["enchants:me:Returner:me:Drainer"] == 1
    gone = _play(enchanted, net, "act:me:Drainer:1@new")
    # the trigger is forced: the card is back, its enter trigger drains again, the Aura is gone
    assert gone["new:me:Drainer"] == 1 and not gone.get("gy:me:Drainer") and gone["lifeLost:opponent"] == 4
    assert gone["gy:me:Returner"] == 1 and not gone.get("trig:me:Returner:1@Drainer")
    # not attached to it: its death returns nothing
    alone = _play({**cast, "bf:me:Returner": 1, "perms:me": 2}, net, "act:me:Drainer:1@new")
    assert alone["gy:me:Drainer"] == 1 and alone["lifeLost:opponent"] == 2


def test_a_trigger_left_waiting_does_not_take_the_card_back_from_the_graveyard_later() -> None:
    """The Drainer dies watched by two Wardens and enchanted: the Aura returns it, so the Wardens'
    triggers name a card that left. Dying again, unwatched, it is a new object (CR 400.7)."""
    net = build_petri_net([WARDEN] * 5 + [DRAINER] * 10 + [RETURNER] * 5, [BEAR] * 20)
    copy, back = "trigger:me:Warden:0@Drainer", "trigger:me:Returner:1@Drainer"
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Warden": 2, "bf:me:Drainer": 1, "creatures:me": 3, "perms:me": 4,
                    "bf:me:Returner": 1, "enchants:me:Returner:me:Drainer": 1})
    died = _play(marking, net, "act:me:Drainer:1")
    # two triggers, one card: the first to resolve takes it, the other finds nothing
    once = net.settle(net.fire(died, copy))
    assert once["trig:me:Warden:0@Drainer"] == 1 and not net.enabled(once, net.transitions[copy])
    returned = _play(died, net, f"{back}~ordered")
    assert returned["trig:me:Warden:0@Drainer"] == 2 and not returned.get("gy:me:Drainer")
    assert not net.enabled(returned, net.transitions[copy])
    returned.update({"bf:me:Warden": 0, "bf:me:Drainer": 1, "new:me:Drainer": 0,
                     "held:me:act:me:Drainer:1": 0, "stack:me": 0,  # (the first activation is over)
                     "below:1": 0, "below:1:trigHeld": 0})
    again = _play(returned, net, "act:me:Drainer:1")
    assert again["gy:me:Drainer"] == 1 and again["trig:me:Warden:0@Drainer"] == 2
    assert not net.enabled(again, net.transitions[copy])
    # watched this time: one of the triggers waiting names the new card, one only
    watched = _play({**returned, "bf:me:Warden": 1}, net, "act:me:Drainer:1")
    assert net.enabled(watched, net.transitions[copy])
    assert not net.enabled(net.settle(net.fire(watched, copy)), net.transitions[copy])


def test_declining_leaves_no_card_awaited_for_a_later_trigger() -> None:
    net = build_petri_net([MOURNER] * 10 + [DRAINER] * 10, [BEAR] * 20)
    copy = "trigger:me:Mourner:0@Drainer"
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Mourner": 1, "bf:me:Drainer": 2, "creatures:me": 2, "perms:me": 3})
    declined = _play(_play(marking, net, "act:me:Drainer:1"), net, f"{copy}:declined")
    assert declined["gy:me:Drainer"] == 1 and not declined.get("there:me:Mourner:0@Drainer")
    both = _play(declined, net, "act:me:Drainer:1")
    assert both["gy:me:Drainer"] == 2 and both["there:me:Mourner:0@Drainer"] == 1
    assert _play(both, net, copy)["gy:me:Drainer"] == 1


def test_a_created_trigger_shrinks_the_others_and_one_death_kills_the_other() -> None:
    net = build_petri_net([REAPER] * 10 + [IMP] * 10, [GNAT] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Reaper": 1, "mana:me": 2, "mana:me:B": 2, "bf:me:Imp": 1,
                    "creatures:me": 1, "perms:me": 1, "bf:opponent:Gnat": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    entered = _play(marking, net, "cast:me:Reaper")
    listener = "installed:me:Reaper:0:0"
    assert entered[listener] == 1 and entered["bf:me:Imp"] == 1 and entered["bf:opponent:Gnat"] == 1
    assert net.fire(entered, "act:me:Imp:0~cast")["trig:me:Reaper:0:installed0"] == 1  # once per listener
    died = _play(entered, net, "act:me:Imp:0")
    assert died["gy:me:Imp"] == 1 and died["gy:opponent:Gnat"] == 1  # its death killed the Gnat
    assert died["new:me:Reaper"] == 1 and not died.get("toughEot:me:Reaper")  # not the Reaper itself
    assert not any(v for p, v in died.items() if p.startswith("trig:me:Reaper"))  # each death fired once
    # without the created trigger, the death kills nothing
    assert _play({**entered, listener: 0}, net, "act:me:Imp:0")["bf:opponent:Gnat"] == 1
    assert listener in net.transitions["pass:me:cleanup"].resets  # it ends with the turn


def _two_triggers(step: str = "main1", **more: float) -> tuple[Any, dict[str, float]]:
    """An Imp dies beside a Warden (it may copy it) and a Reaper's created trigger (the others shrink)."""
    net = build_petri_net([REAPER] * 5 + [WARDEN] * 5 + [IMP] * 5 + [GNAT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step=step)
    size = 3 + int(sum(more.values()))
    marking.update({"installed:me:Reaper:0:0": 1, "bf:me:Reaper": 1, "bf:me:Warden": 1, "bf:me:Imp": 1,
                    "creatures:me": size, "perms:me": size, **{f"bf:me:{k}": v for k, v in more.items()}})
    return net, _play(marking, net, "act:me:Imp:0")


def test_my_triggers_of_one_moment_resolve_in_the_order_i_choose() -> None:
    net, died = _two_triggers()
    shrink, copy = "trigger:me:Reaper:0:installed0~ordered", "trigger:me:Warden:0@Imp"
    assert died["trig:me:Reaper:0:installed0"] == 1 and died["trig:me:Warden:0@Imp"] == 1
    token = "new:me:token:Imp:copy:1x1"
    shrunk = _play(_play(died, net, shrink), net, copy)  # the token comes after the -1/-1
    assert shrunk[token] == 1 and shrunk["bf:me:Warden"] == 1
    copied = _play(died, net, copy)  # nothing else asks: the -1/-1 resolves, on the token too
    assert not copied.get(token) and not copied.get("trig:me:Reaper:0:installed0")


def test_the_triggers_set_off_later_resolve_before_an_earlier_one() -> None:
    net, died = _two_triggers(Gnat=1)
    shrink, older, newer = "trigger:me:Reaper:0:installed0~ordered", "trigger:me:Warden:0@Imp", "trigger:me:Warden:0@Gnat"
    # the -1/-1 kills the Gnat, whose death sets off two triggers above the Warden's first one
    after = _play(died, net, shrink)
    assert after["gy:me:Gnat"] == 1 and after["trig:me:Warden:0@Gnat"] == 1 and after["trig:me:Reaper:0:installed0"] == 1
    assert after["below:1:trig:me:Warden:0@Imp"] == 1 and not after.get("trig:me:Warden:0@Imp")
    assert not net.enabled(after, net.transitions[older])  # though it asks: it is below
    # those two in the order I choose
    assert net.enabled(after, net.transitions[newer]) and net.enabled(after, net.transitions[shrink])
    # once both are done, the older one is next, then the ability whose cost set them off
    done = _play(after, net, f"{newer}:declined")
    assert done["gy:me:Warden"] == 1 and done["trig:me:Warden:0@Imp"] == 1 and not done.get("lifeGained:me")
    last = _play(done, net, f"{older}:declined")
    assert last["lifeGained:me"] == 1
    assert not any(v for p, v in last.items() if p.startswith(("trig", "below:", "held:", "stack:", "there:")))


def test_the_net_keeps_batches_only_where_two_may_wait_together() -> None:
    batches = [p for p in build_petri_net([WARDEN] * 5 + [IMP] * 5 + [GNAT] * 5, [BEAR] * 20).places
               if p.startswith("below:")]
    assert not batches  # what a Warden's trigger does sets off nothing


def test_an_aura_may_enchant_a_creature_that_entered_this_turn() -> None:
    net = build_petri_net([MIGHT] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Might": 1, "mana:me": 1, "mana:me:G": 1, "new:me:Bear": 1,
                    "creatures:me": 1, "perms:me": 1})
    cast = net.transitions["cast:me:Might@Bear"]
    assert net.enabled(marking, cast)
    after = _play(marking, net, cast.id)
    assert after["enchants:me:Might:me:Bear"] == 1 and after["tough:me:Bear"] == 2 and after["new:me:Bear"] == 1
    assert not net.enabled({**marking, "new:me:Bear": 0, "creatures:me": 0, "perms:me": 0}, cast)


COPY_OF_PERMANENT = {  # the Engine's shape: the copy names the permanent that died, and adds a subtype
    "kind": "triggeredAbility", "source": SELF,
    "event": {"kind": "permanentDied", "where": NONTOKEN_CREATURE, "player": YOU, "excludeSource": True},
    "effects": [{"kind": "optionalAction", "player": YOU,
                 "action": {"kind": "moveCards", "bind": "exiledObject", "cards": EVENT_CARD,
                            "to": {"kind": "exile", "faceDown": False}},
                 "onPerformed": [{"kind": "createTokens", "controller": YOU, "quantity": {"kind": "integer", "value": 1},
                                  "token": {"kind": "copyOf", "object": {"kind": "triggeringPermanent"}, "except": [
                                      {"kind": "addSubtypes", "subtypes": ["Spirit"]},
                                      {"kind": "setBasePowerToughness", "power": {"kind": "integer", "value": 1},
                                       "toughness": {"kind": "integer", "value": 1}}]}}]}]}
KEEPER = creature("Keeper", 2, 2, [COPY_OF_PERMANENT])


def test_a_copy_of_the_permanent_that_died_with_a_subtype_added_is_the_card_copy() -> None:
    net = build_petri_net([KEEPER] * 10 + [DRAINER] * 10, [BEAR] * 20)
    assert not net.unclassified.get("trigger:eventCard:effects")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Keeper": 1, "bf:me:Drainer": 1, "creatures:me": 2, "perms:me": 2})
    sacrificed = _play(marking, net, "act:me:Drainer:1")
    assert sacrificed["gy:me:Drainer"] == 1 and sacrificed["trig:me:Keeper:0@Drainer"] == 1
    copied = _play(sacrificed, net, "trigger:me:Keeper:0@Drainer")
    token = "token:Drainer:copy:1x1"
    assert copied[f"new:me:{token}"] == 1 and not copied.get("gy:me:Drainer") and copied["lifeLost:opponent"] == 2
    assert net.kinds[("me", token)]["toughness"] == 1
