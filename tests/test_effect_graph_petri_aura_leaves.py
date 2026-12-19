"""An Aura that leaves the battlefield takes its bonus with it: its creature goes back to the kind
it came from, or loses the bonus on its kind; read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, power_of

SELF = {"kind": "self"}
ATTACHED = {"kind": "attachedPermanent", "object": SELF}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "types": ["Creature"], "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def _aura(name: str, keyword: str | None) -> dict[str, Any]:
    modifiers: list[dict[str, Any]] = [{"kind": "modifyPowerToughness", "objects": ATTACHED,
                                        "power": {"kind": "integer", "value": 2},
                                        "toughness": {"kind": "integer", "value": 2}}]
    if keyword:
        modifiers.append({"kind": "grantKeyword", "keyword": keyword, "objects": ATTACHED})
    return {"name": name, "typeLine": "Enchantment — Aura", "types": ["Enchantment"], "subtypes": ["Aura"],
            "manaCost": "{U}",
            "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {
                          "kind": "enchant", "filter": {"kind": "cardTypeContains", "value": "Creature"}}},
                      {"kind": "staticAbility", "source": SELF,
                       "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
                       "modifiers": modifiers}]}


def _settle(net: Any, marking: dict[str, float]) -> dict[str, float]:
    for _ in range(10):
        urgent = [t for t in net.enabled_transitions(marking) if t.urgent]
        if not urgent:
            break
        marking = net.fire(marking, urgent[0])
    return marking


def test_a_creature_whose_aura_leaves_goes_back_to_its_kind() -> None:
    net = build_petri_net([_aura("Wings", "flying")] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Wings": 1, "mana:me": 1, "mana:me:U": 1, "bf:me:Bear": 1,
                    "creatures:me": 1, "perms:me": 1})
    cast = next(t for t in net.transitions.values() if t.id.startswith("cast:me:Wings@Bear"))
    marking = _settle(net, net.fire(marking, cast))
    assert marking["bf:me:Bear+flying"] == 1 and marking.get("bf:me:Bear", 0) == 0
    assert power_of("me", "Bear+flying", net.kinds[("me", "Bear+flying")]).value(marking) == 4
    marking.update({"bf:me:Wings": 0, "gy:me:Wings": 1})  # the Aura is destroyed
    marking = _settle(net, marking)
    assert marking["bf:me:Bear"] == 1 and marking.get("bf:me:Bear+flying", 0) == 0
    assert power_of("me", "Bear", net.kinds[("me", "Bear")]).value(marking) == 2


def test_an_auras_bonus_alone_comes_off_its_kind_when_it_leaves() -> None:
    net = build_petri_net([_aura("Might", None)] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Might": 1, "mana:me": 1, "mana:me:U": 1, "bf:me:Bear": 1,
                    "creatures:me": 1, "perms:me": 1})
    marking = _settle(net, net.fire(marking, "cast:me:Might@Bear"))
    assert power_of("me", "Bear", net.kinds[("me", "Bear")]).value(marking) == 4
    marking = _settle(net, {**marking, "bf:me:Might": 0})  # the Aura is destroyed
    assert power_of("me", "Bear", net.kinds[("me", "Bear")]).value(marking) == 2


PURGE: dict[str, Any] = {  # destroy all enchantments
    "name": "Purge", "typeLine": "Sorcery", "types": ["Sorcery"], "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "effects": [{"kind": "destroyPermanent", "permanent": {
                   "kind": "eachPermanent", "where": {"kind": "cardTypeContains", "value": "Enchantment"}}}]}],
}


def test_a_sweep_that_destroys_an_aura_takes_its_keyword_and_bonus_off_its_creature() -> None:
    net = build_petri_net([_aura("Wings", "flying")] * 5 + [PURGE] * 5 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Wings": 1, "hand:me:Purge": 1, "mana:me": 2, "mana:me:U": 1,
                    "mana:me:W": 1, "bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1})
    cast = next(t for t in net.transitions.values() if t.id.startswith("cast:me:Wings@Bear"))
    marking = _settle(net, net.fire(marking, cast))
    marking = _settle(net, net.fire(marking, "cast:me:Purge"))
    assert marking.get("bf:me:Wings", 0) == 0 and marking["gy:me:Wings"] == 1
    assert marking["bf:me:Bear"] == 1 and marking.get("bf:me:Bear+flying", 0) == 0
