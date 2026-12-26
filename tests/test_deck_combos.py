"""The combos of a decklist (`deck_insights.combos`), on an exam of known infinite combos and near-misses.

The names are here, in the exam, and nowhere in the code: the cards are their Engine IR
(`tests/fixtures/combo_ir.json`), and a combo counts when a played loop comes back with a gain.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.deck_insights.combo_machine import Machine
from deepdeck_examples.deck_insights.combo_net import Net
from deepdeck_examples.deck_insights.combos import combos, readable

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "combo_ir.json").read_text(encoding="utf-8"))["cards"]

INFINITE = """
Splinter Twin + Pestermite
Splinter Twin + Deceiver Exarch
Kiki-Jiki, Mirror Breaker + Zealous Conscripts
Kiki-Jiki, Mirror Breaker + Restoration Angel
Saheeli Rai + Felidar Guardian
Devoted Druid + Vizier of Remedies
Grand Architect + Pili-Pala
Freed from the Real + Bloom Tender
Dramatic Reversal + Isochron Scepter + Mana Vault
Basalt Monolith + Mesmeric Orb
Kitchen Finks + Vizier of Remedies + Viscera Seer
Murderous Redcap + Vizier of Remedies + Viscera Seer
Gravecrawler + Phyrexian Altar
Gravecrawler + Warren Soultrader + Blood Artist
Reveillark + Karmic Guide + Goblin Bombardment
Thopter Foundry + Sword of the Meek + Krark-Clan Ironworks
Auriok Salvagers + Lion's Eye Diamond
Myr Retriever + Krark-Clan Ironworks
Nim Deathmantle + Ashnod's Altar + Grave Titan
Enduring Renewal + Ornithopter + Goblin Bombardment
Worldgorger Dragon + Animate Dead
Heliod, Sun-Crowned + Walking Ballista
Spike Feeder + Archangel of Thune
Spike Feeder + Heliod, Sun-Crowned
Mikaeus, the Unhallowed + Triskelion
Basking Broodscale + Blade of the Bloodchief
Scurry Oak + Rosie Cotton of South Lane
Herd Baloth + Ivy Lane Denizen
Exquisite Blood + Sanguine Bond
Exquisite Blood + Vito, Thorn of the Dusk Rose
Cephalid Illusionist + Nomads en-Kor
Cephalid Illusionist + Shuko
Chain of Smog + Witherbloom Apprentice
Dualcaster Mage + Twinflame
Dualcaster Mage + Heat Shimmer
Earthcraft + Squirrel Nest
Midnight Guard + Presence of Gond
Marauding Raptor + Polyraptor
Niv-Mizzet, Parun + Curiosity
Archaeomancer + Ghostly Flicker + Peregrine Drake
Archaeomancer + Ghostly Flicker + Zaffai and the Tempests
Emiel the Blessed + Peregrine Drake
Aluren + Cavern Harpy + Parasitic Strix
Mystic Forge + Sensei's Divining Top + Helm of Awakening
Goblin Welder + Sewer-veillance Cam + Legion Extruder
"""
"""The exam the search was written with."""

HELD_OUT = """
Kiki-Jiki, Mirror Breaker + Village Bell-Ringer
Kiki-Jiki, Mirror Breaker + Felidar Guardian
Splinter Twin + Midnight Guard
Intruder Alarm + Presence of Gond + Llanowar Elves
Safehold Elite + Vizier of Remedies + Goblin Bombardment
Juniper Order Ranger + Kitchen Finks + Viscera Seer
Pitiless Plunderer + Gravecrawler + Viscera Seer
Thermopod + Enduring Renewal + Memnite
Reveillark + Karmic Guide + Altar of Dementia
Nim Deathmantle + Ashnod's Altar + Wurmcoil Engine
Myr Retriever + Ashnod's Altar
Bloodthirsty Conqueror + Sanguine Bond
Eternal Witness + Ghostly Flicker + Peregrine Drake
Deceiver Exarch + Kiki-Jiki, Mirror Breaker
Hullbreaker Horror + Sol Ring + Mana Vault
Tidespout Tyrant + Sol Ring + Mana Vault
Curiosity + Niv-Mizzet, the Firemind
Blasting Station + Enduring Renewal + Ornithopter
Emiel the Blessed + Great Whale
Cathars' Crusade + Herd Baloth
Phyrexian Altar + Gravecrawler + Pitiless Plunderer
"""
"""Written after it: these did not shape it, but for the two that return their own permanents to hand."""

NOT_INFINITE = """
Freed from the Real + Priest of Titania
Freed from the Real + Llanowar Elves
Splinter Twin + Restoration Angel
Saheeli Rai + Restoration Angel
Splinter Twin + Grave Titan
Kiki-Jiki, Mirror Breaker + Eternal Witness
Gravecrawler + Warren Soultrader
Kitchen Finks + Viscera Seer
Kitchen Finks + Vizier of Remedies
Thopter Foundry + Sword of the Meek
Dramatic Reversal + Isochron Scepter + Llanowar Elves
Basalt Monolith + Voltaic Key
Basalt Monolith
Grim Monolith + Voltaic Key
Goblin Engineer + Sewer-veillance Cam + Legion Extruder
Goblin Welder + Sewer-veillance Cam
Dualcaster Mage + Lightning Bolt
Archaeomancer + Ghostly Flicker
Squirrel Nest + Intruder Alarm
Spike Feeder + Walking Ballista
Reveillark + Goblin Bombardment
Myr Retriever + Viscera Seer
Exquisite Blood + Blood Artist
Triskelion + Goblin Bombardment
Murderous Redcap + Goblin Bombardment
Young Wolf + Viscera Seer
Mystic Forge + Sensei's Divining Top
Birthing Pod + Kitchen Finks
Emiel the Blessed + Archaeomancer
Horseshoe Crab + Llanowar Elves
Lion's Eye Diamond + Eternal Witness
Chain of Smog + Blood Artist
Eldrazi Displacer + Brood Monitor + Goblin Bombardment
Young Wolf + Ashnod's Altar + Good-Fortune Unicorn
Geralf's Messenger + Yawgmoth, Thran Physician + Young Wolf
Walking Ballista + Archangel of Thune
Staff of Domination + Priest of Titania
Earthcraft + Presence of Gond
Umbral Mantle + Bloom Tender
Good-Fortune Unicorn + Scurry Oak
Cloudstone Curio + Heritage Druid + Nettle Sentinel
Horseshoe Crab + Grand Architect
Nest of Scarabs + Blasting Station + Devoted Druid
"""
"""One piece short, or a loop that pays for itself: with one copy of each mana creature."""


def sets(text: str) -> list[tuple[str, ...]]:
    return [tuple(line.split(" + ")) for line in text.strip().splitlines()]


def deck(names: tuple[str, ...], quantity: int = 2) -> list[dict[str, Any]]:
    # Two mana creatures under Dramatic Reversal are a combo; one is the near-miss.
    return [{**CARDS[n], "quantity": 1 if n == "Llanowar Elves" else quantity} for n in names]


@pytest.mark.parametrize("names", sets(INFINITE) + sets(HELD_OUT), ids=" + ".join)
def test_infinite_combo_is_proved(names: tuple[str, ...]) -> None:
    items = combos(deck(names))["items"]
    assert items and set(items[0]["cards"]) <= set(names)
    assert all(i["evidence"]["type"] == "infinite" and i["evidence"]["gain_per_loop"] and not i["missing"] for i in items)


@pytest.mark.parametrize("names", sets(NOT_INFINITE), ids=" + ".join)
def test_near_miss_is_no_combo(names: tuple[str, ...]) -> None:
    assert combos(deck(names))["items"] == []


@pytest.mark.parametrize("names", sets(INFINITE) + sets(HELD_OUT), ids=" + ".join)
def test_the_counting_half_keeps_every_combo(names: tuple[str, ...]) -> None:
    machine = Machine(CARDS)
    machine.harms = True
    assert Net(machine, names).survives(names)


def test_the_linear_program_agrees_with_the_signs_on_a_combo() -> None:
    pytest.importorskip("scipy")
    names = ("Splinter Twin", "Pestermite")
    assert Net(Machine(CARDS), names).vector(names)
    names = ("Goblin Engineer", "Sewer-veillance Cam", "Legion Extruder")
    assert Net(Machine(CARDS), names).vector(names) is None


def test_one_card_away_names_the_missing_card() -> None:
    pool = deck(("Pestermite", "Lightning Bolt", "Kitchen Finks", "Demonic Consultation"))
    items = combos(deck(("Splinter Twin", "Thassa's Oracle", "Llanowar Elves")), pool)["items"]
    assert {(tuple(i["cards"]), tuple(i["missing"])) for i in items} == {
        (("Pestermite", "Splinter Twin"), ("Pestermite",)),
        (("Demonic Consultation", "Thassa's Oracle"), ("Demonic Consultation",))}
    assert all(i["title"].startswith("One card away") and i["score"] < 1 for i in items)


def test_a_win_that_is_no_loop_is_not_called_infinite() -> None:
    for names in (("Thassa's Oracle", "Demonic Consultation"), ("Laboratory Maniac", "Leveler")):
        [item] = combos(deck(names))["items"]
        assert item["evidence"]["type"] == "winning" and "nfinite" not in item["title"]


def test_a_payoff_is_told_apart_from_the_loop_it_feeds() -> None:
    items = combos(deck(("Aluren", "Cavern Harpy", "Parasitic Strix")))["items"]
    assert [len(i["cards"]) for i in items] == [3, 2]
    assert "damage" in items[0]["evidence"]["gain_per_loop"] and "damage" not in items[1]["evidence"]["gain_per_loop"]


def test_the_report_is_json_and_the_same_twice() -> None:
    cards = deck(("Goblin Welder", "Sewer-veillance Cam", "Legion Extruder", "Splinter Twin", "Pestermite"))
    first, second = combos(cards), combos(cards)
    assert first["items"] == second["items"] and len(first["items"]) == 3
    assert json.loads(json.dumps(first)) == first
    assert {"kind", "version", "items", "unread", "ms"} <= first.keys()


def test_a_card_compiled_in_part_is_unread_and_proves_nothing() -> None:
    twin = {**CARDS["Splinter Twin"], "oracleText": "First paragraph.\nSecond paragraph.\nThird paragraph.\nFourth."}
    report = combos([twin, CARDS["Pestermite"]])
    assert not readable(twin) and report["unread"] == ["Splinter Twin"] and report["items"] == []


def test_a_word_not_read_in_an_event_silences_the_trigger() -> None:
    oak = json.loads(json.dumps(CARDS["Exquisite Blood"]))
    [trigger] = [r for r in oak["rules"] if r["kind"] == "triggeredAbility"]
    trigger["event"]["duringCombat"] = True
    assert combos([oak, CARDS["Sanguine Bond"]])["items"] == []


def test_the_sideboard_is_left_out() -> None:
    assert combos([CARDS["Splinter Twin"], {**CARDS["Pestermite"], "section": "sideboard"}])["items"] == []
