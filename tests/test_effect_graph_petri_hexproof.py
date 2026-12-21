"""Hexproof keeps another player's target moves off a creature, printed or granted by a static
("other creatures you control have hexproof"); read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}
VEILED: dict[str, Any] = {"name": "Veiled", "typeLine": "Creature — Elf", "types": ["Creature"], "manaCost": "{G}",
                          "power": "1", "toughness": "1",
                          "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "hexproof"}}]}
WARDEN: dict[str, Any] = {  # other creatures you control have hexproof
    "name": "Warden", "typeLine": "Creature — Angel", "types": ["Creature"], "manaCost": "{3}{G}",
    "power": "3", "toughness": "4",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "grantKeyword", "keyword": "hexproof", "objects": {"kind": "union", "selectors": [
                   {"kind": "permanents", "controller": CONTROLLER, "excludeSource": True, "where": CREATURE}]}}]}],
}
SHOCK: dict[str, Any] = {  # destroy target creature
    "name": "Shock", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}


def test_hexproof_printed_or_granted_keeps_target_moves_off_a_creature() -> None:
    net = build_petri_net([SHOCK] * 20, [VEILED] * 5 + [WARDEN] * 5 + [BEAR] * 10)
    moves = {t.id: t for t in net.transitions.values() if t.id.startswith("cast:me:Shock@")}
    assert not [m for m in moves if m.startswith("cast:me:Shock@Veiled")]  # printed: never
    bear = moves["cast:me:Shock@Bear"]  # granted: while the source stays
    assert ("untargetable:opponent:Warden:0", "<=") in [(g.place, g.op) for g in bear.guards]
    warden = moves["cast:me:Shock@Warden"]  # the source itself is left out
    assert not [g for g in warden.guards if g.place.startswith("untargetable:")]


CLOAK: dict[str, Any] = {  # permanents you control have hexproof
    "name": "Cloak", "typeLine": "Enchantment", "types": ["Enchantment"], "manaCost": "{G}",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "grantKeyword", "keyword": "hexproof",
                              "objects": {"kind": "permanents", "controller": CONTROLLER}}]}],
}
TARGET = {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1, "candidates": {"kind": "permanents", "where": CREATURE}}
WITHER: dict[str, Any] = {  # put two -1/-1 counters on target creature
    "name": "Wither", "typeLine": "Instant", "types": ["Instant"], "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [TARGET]},
               "effects": [{"kind": "putCounters", "counter": "-1/-1", "count": {"kind": "integer", "value": 2},
                            "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}
OURS = {"kind": "chooseTargets", "id": "a", "minimum": 1, "maximum": 1,
        "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}}
THEIRS = {"kind": "chooseTargets", "id": "b", "minimum": 1, "maximum": 1,
          "candidates": {"kind": "permanents", "controller": {"kind": "opponentsOf", "player": CONTROLLER},
                         "where": CREATURE}}
BRAWL: dict[str, Any] = {  # target creature you control fights target creature you don't control
    "name": "Brawl", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [OURS, THEIRS]},
               "effects": [{"kind": "fightPermanents", "first": {"kind": "chosenTarget", "id": "a"},
                            "second": {"kind": "chosenTarget", "id": "b"}}]}],
}


def test_counters_and_fights_on_their_creature_respect_its_hexproof_printed_or_granted() -> None:
    net = build_petri_net([WITHER] * 10 + [BRAWL] * 5 + [BEAR] * 5, [VEILED] * 5 + [CLOAK] * 5 + [BEAR] * 10)
    moves = {t.id: t for t in net.transitions.values() if t.card in {"Wither", "Brawl"} and t.kind == "cast"}
    on_them = [t for t in moves.values() if t.provenance.get("countersSide") == "opponent"
               or (t.provenance.get("fight") or [None, None])[1] is not None]
    assert on_them and not [t for t in on_them if "Veiled" in (t.provenance.get("counters"), *t.provenance.get(
        "fight", ()))]  # printed: never
    for t in on_them:  # granted to every permanent of theirs: while the source stays
        assert ("untargetable:opponent:Cloak:0", "<=") in [(g.place, g.op) for g in t.guards], t.id
    assert moves["cast:me:Wither#me:Bear"].guards == [g for g in moves["cast:me:Wither#me:Bear"].guards
                                                      if not g.place.startswith("untargetable:")]


ATTACHED = {"kind": "attachedPermanent", "object": SELF}
WINGS: dict[str, Any] = {  # enchant creature; it gets +1/+1 and has flying
    "name": "Wings", "typeLine": "Enchantment — Aura", "types": ["Enchantment"], "subtypes": ["Aura"],
    "manaCost": "{U}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "filter": CREATURE}},
              {"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "modifyPowerToughness", "objects": ATTACHED,
                              "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}},
                             {"kind": "grantKeyword", "keyword": "flying", "objects": ATTACHED}]}]}


def test_an_aura_is_never_cast_on_another_players_hexproof_creature() -> None:
    net = build_petri_net([WINGS] * 10 + [BEAR] * 10, [VEILED] * 10 + [BEAR] * 10)
    casts = [t for t in net.transitions.values() if t.kind == "cast" and t.card == "Wings"]
    # the creature it goes on: taken, read, or guarded present (a creature in any zone, `_present`)
    onto = {(p.split(":")[1], p.split(":", 2)[2]) for t in casts
            for p in (*(p for p, _ in (*t.inputs, *t.reads)), *(g.place for g in t.guards if g.op == ">="))
            if p.split(":")[0] in ("bf", "tapped")}
    assert ("opponent", "Veiled") not in onto  # nor any of its derived kinds
    assert not [t for t in casts if str(t.provenance.get("enchants", "")).startswith("Veiled")]
    assert ("me", "Bear") in onto  # my own creature, and the opponent's plain one, stay targets
    assert ("opponent", "Bear") in onto
