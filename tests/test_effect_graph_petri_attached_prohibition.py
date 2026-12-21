"""Two net fidelity fixes read from hand-built Engine IR: an Aura's "enchanted creature's
activated abilities can't be activated" guards that creature's activations only, not every
activation of its controller; and a creature sacrificed by a cost that also taps the source
(`{1}, {T}, sacrifice an artifact`) is the one that leaves, so its death trigger fires."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
ATTACHED = {"kind": "attachedPermanent", "attachment": SELF}
ON_FIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
ENCHANT = {"kind": "keywordAbility", "source": SELF,
           "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}}
ONE = {"kind": "integer", "value": 1}

CUFFS: dict[str, Any] = {  # enchanted creature can't attack or block, its activated abilities can't be activated
    "name": "Cuffs", "typeLine": "Enchantment — Aura", "manaCost": "{2}{W}", "rules": [
        ENCHANT, {"kind": "staticAbility", "source": SELF, "activeWhile": ON_FIELD, "modifiers": [
            {"kind": "grantKeyword", "keyword": "cantAttack", "objects": ATTACHED},
            {"kind": "prohibitActivation",
             "abilities": {"kind": "activatedAbilities", "sources": ATTACHED}}]}]}
GAIN = [{"kind": "gainLife", "amount": ONE, "player": {"kind": "controllerOf", "object": SELF}}]
TAP_ONE = [{"kind": "payMana", "manaCost": "{1}"}, {"kind": "tap", "object": SELF}]
SPRING: dict[str, Any] = {  # {1}, {T}: you gain 1 life
    "name": "Spring", "typeLine": "Land", "types": ["Land"], "manaCost": "", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": TAP_ONE,
         "declaration": {"kind": "castingDeclaration", "decisions": []}, "effects": GAIN}]}
HEALER: dict[str, Any] = {  # {1}, {T}: you gain 1 life
    "name": "Healer", "typeLine": "Creature — Cleric", "types": ["Creature"], "manaCost": "{1}{W}",
    "power": "1", "toughness": "1", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": TAP_ONE,
         "declaration": {"kind": "castingDeclaration", "decisions": []}, "effects": GAIN}]}


def _prohibitions(t: Any) -> list[str]:
    return [g.place for g in t.guards if g.family == "prohibition"]


def test_an_aura_s_activation_prohibition_guards_only_the_enchanted_creature() -> None:
    net = build_petri_net([HEALER] * 8 + [SPRING] * 8, [CUFFS] * 10 + [SPRING] * 10)
    assert not any(p.startswith("prohibit:activate:") for p in net.places)
    spring = [t for t in net.transitions.values() if t.kind == "activate" and t.side == "me" and t.card == "Spring"]
    assert spring and not any(_prohibitions(t) for t in spring)
    healer = [t for t in net.transitions.values() if t.kind == "activate" and t.side == "me" and t.card == "Healer"]
    # the Aura moves its creature to the kind that can't attack, and its place with it
    assert {t.provenance.get("sourceKind", "Healer") for t in healer} >= {"Healer", "Healer+cantAttack"}
    assert all(f"enchants:opponent:Cuffs:me:{t.provenance.get('sourceKind', 'Healer')}" in _prohibitions(t)
               for t in healer)

    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Healer+cantAttack": 1, "creatures:me": 1, "bf:me:Spring": 2, "lands:me": 2,
                    "perms:me": 3, "bf:opponent:Cuffs": 1, "perms:opponent": 1,
                    "enchants:opponent:Cuffs:me:Healer+cantAttack": 1,
                    "mana:me": 2, "mana:me:C": 2})
    ready = {t.card for t in net.enabled_transitions(marking) if t.kind == "activate" and t.side == "me"}
    assert "Spring" in ready and "Healer" not in ready
    marking.update({"bf:me:Healer": 1, "creatures:me": 2, "perms:me": 4})  # another Healer, not enchanted
    assert any(t.card == "Healer" for t in net.enabled_transitions(marking) if t.kind == "activate")


ROBOT: dict[str, Any] = {  # artifact creature; when it dies, you gain 1 life
    "name": "Robot", "typeLine": "Artifact Creature — Construct", "types": ["Artifact", "Creature"],
    "manaCost": "{2}", "power": "1", "toughness": "1", "rules": [
        {"kind": "triggeredAbility", "source": SELF,
         "event": {"kind": "permanentDied", "object": SELF},
         "effects": GAIN}]}
PRESS: dict[str, Any] = {  # {1}, {T}, sacrifice an artifact: you gain 1 life
    "name": "Press", "typeLine": "Artifact", "types": ["Artifact"], "manaCost": "{2}", "rules": [
        {"kind": "activatedAbility", "source": SELF,
         "costs": [*TAP_ONE, {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "cost0"}}],
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseObjects", "id": "cost0", "quantity": {"kind": "exactly", "value": ONE},
              "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Artifact"},
                             "controller": {"kind": "controllerOf", "object": SELF}}}]},
         "effects": GAIN}]}


def test_a_creature_sacrificed_while_the_source_taps_fires_its_death_trigger() -> None:
    net = build_petri_net([PRESS] * 8 + [ROBOT] * 8 + [SPRING] * 4, [SPRING] * 20)
    trig = [p for p in net.places if p.startswith("trig:me:Robot")]
    assert trig
    sac = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Press"
           and t.provenance.get("sacrifices") == "Robot"]
    assert sac
    for t in sac:
        assert any(p.startswith("trig:me:Robot") for p, _ in t.outputs), t.id
        assert not any(p.startswith("trig:me:Press") for p, _ in t.outputs), t.id
