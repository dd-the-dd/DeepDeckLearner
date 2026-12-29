"""The combos of a decklist (`deck_insights.combos`), on an exam of known infinite combos and near-misses.

The names are here, in the exam, and nowhere in the code: the cards are their Engine IR
(`tests/fixtures/combo_ir.json`), and a combo counts when a played loop comes back with a gain.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.deck_insights.combo_machine import Machine, Unknown
from deepdeck_examples.deck_insights.combo_net import Net
from deepdeck_examples.deck_insights.combos import _finishers, combos, readable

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
Aluren + Acererak the Archlich
Omniscience + Riftwing Cloudskate
Archaeomancer + Face Yourself + Zaffai and the Tempests
Face Yourself + Increasing Vengeance + Scrivener + Zaffai and the Tempests
Pitiless Plunderer + Scarland Thrinax + Sek'Kuar, Deathkeeper + Teacher's Pest
Blood Artist + Pitiless Plunderer + Sek'Kuar, Deathkeeper + Teacher's Pest + Umbral Collar Zealot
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
Face Yourself + Scrivener + Zaffai and the Tempests
Archaeomancer + Face Yourself + Increasing Vengeance
Pitiless Plunderer + Scarland Thrinax + Teacher's Pest
Blood Artist + Pitiless Plunderer + Teacher's Pest + Umbral Collar Zealot
Goblin Welder + Mox Opal + Sewer-veillance Cam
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
    three = ("Goblin Engineer", "Sewer-veillance Cam", "Legion Extruder")
    assert Net(Machine(CARDS), three).vector(three) is None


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


def test_a_combo_that_needs_the_sideboard_says_so() -> None:
    main = deck(("Witherbloom Apprentice", "Llanowar Elves"))
    [item] = combos([*main, {**CARDS["Chain of Smog"], "section": "sideboard"}])["items"]
    assert item["sideboard"] == ["Chain of Smog"] and item["missing"] == []
    assert "needs the sideboard: Chain of Smog" in item["title"] and "sideboard" in item["why"][0]
    assert combos([*main, {**CARDS["Chain of Smog"], "section": "considering"}])["items"] == []
    [item] = combos([*main, CARDS["Chain of Smog"], {**CARDS["Pestermite"], "section": "sideboard"}])["items"]
    assert "sideboard" not in item
    [item] = combos([CARDS["Thassa's Oracle"], {**CARDS["Demonic Consultation"], "section": "sideboard"}])["items"]
    assert item["sideboard"] == ["Demonic Consultation"] and item["title"].startswith("Winning combination")


def test_emptying_the_library_must_leave_me_alive_and_the_library_empty() -> None:
    # One loses a life for each card exiled, the other shuffles the graveyard into the library.
    for emptier in ("Spoils of the Vault", "Paradigm Shift"):
        for winner in ("Thassa's Oracle", "Laboratory Maniac"):
            assert combos(deck((winner, emptier)))["items"] == []
            assert combos(deck((winner,)), deck((emptier,)))["items"] == []


def test_a_storm_finisher_is_played_to_its_end() -> None:
    machine = Machine(CARDS)
    assert machine.storm("Empty the Warrens") == ({"tokens": 2.0}, False)
    assert machine.storm("Brain Freeze") == ({"mill": 3.0}, False)
    assert machine.storm("Ignite Memories") is None  # It depends on the hand of the opponent.
    names = ("Archaeomancer", "Ghostly Flicker", "Zaffai and the Tempests", "Empty the Warrens", "Ignite Memories", "Guttersnipe")
    items = {tuple(i["cards"]): i["evidence"] for i in combos(deck(names, 1))["items"]}
    ends = {f["card"]: f for f in items[("Archaeomancer", "Ghostly Flicker", "Zaffai and the Tempests")]["finishers"]}
    assert ends["Guttersnipe"]["proved"] and ends["Guttersnipe"]["now"] and ends["Guttersnipe"]["gives"] == {"damage": 2.0}
    assert ends["Empty the Warrens"]["proved"] and not ends["Empty the Warrens"]["now"]
    assert not ends["Ignite Memories"]["proved"] and ends["Ignite Memories"]["gives"] == {}


def test_a_line_that_kills_me_is_no_proof() -> None:
    machine = Machine(CARDS)
    machine._starts = lambda names, starts=machine._starts: (w._replace(life=0.0) for w in starts(names))  # type: ignore[method-assign,misc]
    assert machine.loop(("Splinter Twin", "Pestermite")) is None


def test_a_combo_of_five_cards_is_found_in_a_larger_deck_and_needs_them_all() -> None:
    combo = ("Blood Artist", "Pitiless Plunderer", "Sek'Kuar, Deathkeeper", "Teacher's Pest", "Umbral Collar Zealot")
    found = combos(deck((*combo, "Llanowar Elves", "Lightning Bolt", "Pestermite", "Kitchen Finks"), 1))
    [item] = [i for i in found["items"] if set(i["cards"]) == set(combo)]
    assert item["evidence"]["gain_per_loop"]["damage"] == 2 and item["evidence"]["wins_now"]
    assert found["search"]["sizes"]["5"]["proved"] == 1


def test_what_ends_the_game_and_what_stands_in_for_a_piece() -> None:
    names = ("Archaeomancer", "Face Yourself", "Ghostly Flicker", "Zaffai and the Tempests", "Empty the Warrens")
    items = {tuple(i["cards"]): i["evidence"] for i in combos(deck(names, 1))["items"]}
    tokens = items[("Archaeomancer", "Face Yourself", "Zaffai and the Tempests")]
    assert tokens["tokens_have_haste"] and tokens["wins_now"] and tokens["mana_to_start"] == 0
    assert tokens["instead"] == {}  # Ghostly Flicker makes no tokens.
    casts = items[("Archaeomancer", "Ghostly Flicker", "Zaffai and the Tempests")]
    assert casts["instead"] == {"Ghostly Flicker": ["Face Yourself"]}
    assert not casts["wins_now"] and [f["card"] for f in casts["finishers"]] == ["Empty the Warrens"]


def test_an_additional_cost_is_paid() -> None:
    machine = Machine(CARDS)
    [alone] = machine._starts(("Fling",))
    assert list(machine.moves(alone)) == []
    thrown = [world for world, _ in machine.moves(next(iter(machine._starts(("Fling", "Llanowar Elves")))))]
    assert thrown and all(o.zone != "battlefield" for world in thrown if world.stack for o in world.objects if o.card == "Llanowar Elves")


def test_a_card_whose_static_ability_is_not_played_is_in_no_loop() -> None:
    odd = {"kind": "staticAbility", "activeWhile": {"zone": {"kind": "battlefield"}}, "modifiers": [{"kind": "somethingNew"}]}
    twin = {**CARDS["Splinter Twin"], "rules": [*CARDS["Splinter Twin"]["rules"], odd]}
    assert Machine({**CARDS, "Splinter Twin": twin}).loop(("Splinter Twin", "Pestermite")) is None


def test_a_card_the_loop_does_not_need_is_taken_away() -> None:
    # The copies double at each turn: one kind of creature is enough to take both spells back, with more mana.
    needed = {"Archaeomancer", "Battle Hymn", "Face Yourself", "Goblin Electromancer"}
    items = combos(deck((*sorted(needed), "Scrivener"), 1))["items"]
    assert [set(i["cards"]) for i in items] == [needed]
    assert items[0]["evidence"]["mana_to_start"] == 12


def test_a_copy_has_as_many_targets_as_the_spell_it_copies() -> None:
    loop = Machine(CARDS).loop(("Dualcaster Mage", "Twinflame"))
    # Cast with no target, the copy would have none: another creature has to be there to be targeted.
    assert loop is not None and "another creature on the battlefield" in loop.start
    assert next(step for step in (*loop.setup, *loop.steps) if step.startswith("Cast Twinflame")).endswith("targeting another creature")
    machine = Machine(CARDS)
    [program] = machine.info("Twinflame").spells
    world = next(iter(machine._starts(("Llanowar Elves", "Pestermite"))))
    fresh = {"self": 9, "live": False}
    for old in ((), (0,), (0, 1)):
        copies = machine._retarget(world, machine.programs[program], {"targetPermanent": old}, fresh, True)
        assert copies and {len(c["targetPermanent"]) for c in copies} == {len(old)}


def test_the_proof_can_be_played_again_and_names_its_payoff() -> None:
    items = combos(deck(("Aluren", "Cavern Harpy", "Parasitic Strix")))["items"]
    drain, casts = (i["evidence"] for i in items)
    assert drain["payoffs"] == ["Parasitic Strix"] and casts["payoffs"] == []
    for item in items:
        how = item["evidence"]["replay"]
        machine = Machine(CARDS)
        machine.stash, machine.most_objects = how["stash"], how["objects"]
        again = machine.loop(how["names"], 20_000, frozenset(how["beyond"]))
        assert again is not None and dict(again.gain) == item["evidence"]["gain_per_loop"]
        assert all(any(card in step for step in again.steps) for card in how["names"] if card != "Aluren")


def test_the_trace_says_what_it_takes_for_granted() -> None:
    raptor = Machine(CARDS).loop(("Marauding Raptor", "Polyraptor"))
    assert raptor is not None and any("Marauding Raptor gets +2/+0" in step for step in raptor.steps)
    drake = Machine(CARDS).loop(("Peregrine Drake", "Ghostly Flicker", "Archaeomancer"))
    assert drake is not None and drake.lands == 5 and "5 lands on the battlefield, each taken to make one mana" in drake.start
    [item, *_] = combos(deck(("Aluren", "Acererak the Archlich")))["items"]
    assert [r["room"] for r in item["evidence"]["dungeon"]["rooms"]][2] == "Dark Pool"


def test_every_loop_that_casts_feeds_the_same_payoffs() -> None:
    loops = (("Archaeomancer", "Face Yourself", "Zaffai and the Tempests"), ("Archaeomancer", "Ghostly Flicker", "Zaffai and the Tempests"))
    payoffs = ("Exhibition Tidecaller", "Guttersnipe", "Kiln Fiend", "Ovika, Enigma Goliath", "Talrand, Sky Summoner")
    found = {}
    for loop in loops:
        items = {tuple(i["cards"]): i["evidence"] for i in combos(deck((*loop, *payoffs, "Empty the Warrens", "Llanowar Elves"), 1))["items"]}
        found[loop] = {f["card"]: f for f in items[loop]["finishers"]}
        assert found[loop].keys() == {*payoffs, "Empty the Warrens"} and all(f["proved"] for f in found[loop].values())
    copies, casts = found.values()
    # The creatures a card makes have the haste its own text gives them, and that of the loop that copies them.
    assert (casts["Talrand, Sky Summoner"]["gives"], casts["Talrand, Sky Summoner"]["haste"]) == ({"tokens": 1.0}, "none")
    assert (casts["Ovika, Enigma Goliath"]["gives"], casts["Ovika, Enigma Goliath"]["haste"]) == ({"tokens": 3.0}, "all")
    assert copies["Talrand, Sky Summoner"]["haste"] == "some" and not copies["Talrand, Sky Summoner"]["now"]
    assert casts["Exhibition Tidecaller"]["gives"] == {"mill": 3.0}  # Nothing is paid for the spell.
    assert casts["Kiln Fiend"]["gives"] == {"power": 3.0}


def test_a_payoff_that_was_not_played_to_the_end_is_said_to_be_so() -> None:
    machine = Machine(CARDS)
    machine.stash, machine.most_objects = 16, 40
    loop = machine.loop(("Archaeomancer", "Battle Hymn", "Face Yourself", "Goblin Electromancer"), 20_000)
    assert loop is not None
    [end] = _finishers(loop, CARDS, ["Exhibition Tidecaller", "Llanowar Elves"], machine)
    assert (end["card"], end["proved"], end["gives"]) == ("Exhibition Tidecaller", False, {})


def test_a_payoff_is_played_beside_a_loop_that_makes_mana() -> None:
    names = ("Dramatic Reversal", "Grim Monolith", "Isochron Scepter")
    items = {tuple(i["cards"]): i["evidence"] for i in combos(deck((*names, "Guttersnipe"), 1))["items"]}
    assert [(f["card"], f["proved"], f["gives"]) for f in items[names]["finishers"]] == [("Guttersnipe", True, {"damage": 2.0})]


def test_a_creature_whose_haste_cannot_be_read_is_said_to_have_none(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ("Archaeomancer", "Battle Hymn", "Face Yourself", "Goblin Electromancer")
    machine = Machine(CARDS)
    machine.stash, machine.most_objects = 16, 40
    known = machine.loop(names, 20_000)
    assert known is not None and known.hasty
    proof, keywords = machine._proof, machine.keywords

    def unread(*_: object) -> set[str]:
        raise Unknown("countCards")

    def told(*args: Any) -> Any:
        monkeypatch.setattr(machine, "keywords", unread)
        try:
            return proof(*args)
        finally:
            monkeypatch.setattr(machine, "keywords", keywords)

    monkeypatch.setattr(machine, "_proof", told)
    loop = machine.loop(names, 20_000)
    assert loop is not None and not loop.hasty and loop.gain == known.gain
