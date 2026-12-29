"""The words of a combo (`deck_insights.combo_account`, `combo_text`): told from the played line, or not told."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.deck_insights.combo_account import account, proved
from deepdeck_examples.deck_insights.combo_text import NP, Voice, text
from deepdeck_examples.deck_insights.combos import combos

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "combo_ir.json").read_text(encoding="utf-8"))["cards"]

TOLD = """
Splinter Twin + Pestermite
Saheeli Rai + Felidar Guardian
Devoted Druid + Vizier of Remedies
Freed from the Real + Bloom Tender
Dramatic Reversal + Isochron Scepter + Mana Vault
Kitchen Finks + Vizier of Remedies + Viscera Seer
Reveillark + Karmic Guide + Goblin Bombardment
Thopter Foundry + Sword of the Meek + Krark-Clan Ironworks
Enduring Renewal + Ornithopter + Goblin Bombardment
Mikaeus, the Unhallowed + Triskelion
Cephalid Illusionist + Nomads en-Kor
Archaeomancer + Ghostly Flicker + Zaffai and the Tempests
Goblin Welder + Sewer-veillance Cam + Legion Extruder
Dualcaster Mage + Heat Shimmer
Dualcaster Mage + Twinflame
Marauding Raptor + Polyraptor
Juniper Order Ranger + Kitchen Finks + Viscera Seer
"""


def told(names: str) -> dict[str, Any]:
    facts = account(CARDS, names.split(" + "))
    assert facts is not None
    return facts


@pytest.mark.parametrize("names", TOLD.split("\n")[1:-1])
@pytest.mark.parametrize("language", ["en", "fr"])
def test_every_card_that_acts_or_changes_is_named(names: str, language: str) -> None:
    facts = told(names)
    words = text(facts, language)
    assert words["unsaid"] is None
    line = " ".join(words["setup"] + words["loop"])
    named = Voice(facts, language).names
    for step in facts["setup"] + facts["loop"]:
        refs = [step.get("actor") or {}, *(c.get("ref") or {} for c in step["changes"])]
        for ref in refs:
            if ref.get("is") == "card" and step["do"] != "resolve":
                assert named[ref["card"]] in line
    assert words == text(facts, language)


def test_the_steps_of_a_combo() -> None:
    words = text(told("Archaeomancer + Ghostly Flicker + Zaffai and the Tempests"))
    assert words["loop"] == [
        "On your turn, use Zaffai to cast Ghostly Flicker for free and choose Archaeomancer and Zaffai. "
        "Both leave play and come straight back. Zaffai counts as new, so its free spell is available again.",
        "As it comes into play, Archaeomancer returns Ghostly Flicker to your hand. Go back to step 1.",
    ]


def test_a_copied_spell_needs_a_creature_to_target_first() -> None:
    words = text(told("Dualcaster Mage + Twinflame"))
    assert words["need"].startswith("Another creature in play")
    assert "to cast Twinflame and choose the other creature" in words["setup"][0]
    assert words["loop"] == ["The new Dualcaster Mage copies Twinflame. Choose the original for the copy. "
                             "The copy resolves: you get a hasty copy of Dualcaster Mage. Repeat."]


def test_the_card_that_gets_a_bonus_is_named() -> None:
    [line] = text(told("Marauding Raptor + Polyraptor"))["loop"]
    assert line.startswith("Marauding Raptor deals 2 damage to the new Polyraptor and gets +2/+0 until end of turn.")


def evidence(*names: str) -> list[dict[str, Any]]:
    return [i["evidence"] for i in combos([{**CARDS[n], "quantity": 1} for n in names])["items"]]


def test_the_proof_of_the_detector_is_the_one_told() -> None:
    drain = evidence("Aluren", "Cavern Harpy", "Parasitic Strix")[0]
    facts = proved(CARDS, drain)
    assert facts is not None and facts["gain"] == drain["gain_per_loop"]
    words = text(facts)
    assert "Parasitic Strix makes your opponent lose 2 life and gains you 2 life" in " ".join(words["loop"])
    assert words["finish"][0]["status"] == "proven"


def test_the_rooms_of_the_dungeon_are_told_from_the_evidence() -> None:
    facts = proved(CARDS, evidence("Aluren", "Acererak the Archlich")[0])
    assert facts is not None
    words = text(facts)
    assert "In Dark Pool, your opponent loses 1 life and you gain 1 life." in words["after"]
    assert "Do not finish Tomb of Annihilation" in words["after"]
    assert "watch your library" in words["finish"][0]["text"] and words["finish"][0]["status"] == "found"
    assert "have not worked out" in text({**facts, "rooms": None})["after"]


def test_a_finisher_is_proven_only_when_its_ending_was_played() -> None:
    names = ("Archaeomancer", "Ghostly Flicker", "Zaffai and the Tempests", "Empty the Warrens", "Ignite Memories", "Guttersnipe")
    casts = next(e for e in evidence(*names) if set(e["replay"]["names"]) == set(names[:3]))
    facts = proved(CARDS, casts)
    assert facts is not None
    ends = {f["card"]: f for f in text(facts, "en", casts["finishers"])["finish"]}
    assert ends["Guttersnipe"]["text"] == "With it in play, each loop takes 2 life from your opponent."
    assert (ends["Empty the Warrens"]["status"], ends["Ignite Memories"]["status"]) == ("proven", "found")


def test_a_payoff_says_when_its_creatures_can_attack() -> None:
    facts = told("Archaeomancer + Ghostly Flicker + Zaffai and the Tempests")

    def said(language: str, **more: Any) -> str:
        end = {"card": "Talrand, Sky Summoner", "by": "each loop", "proved": True, **more}
        return str(text(facts, language, [end])["finish"][0]["text"])

    assert said("en", gives={"tokens": 1.0}, haste="none") == "With it in play, each loop makes 1 creature. It can attack on your next turn."
    assert said("en", gives={"tokens": 3.0}, haste="all").endswith("They have haste, so they can attack right away.")
    assert said("fr", gives={"tokens": 3.0}, haste="some").endswith(
        "Celles qui ont la célérité peuvent attaquer tout de suite, les autres à votre prochain tour.")
    assert "3 more power" in said("en", gives={"power": 3.0}, haste="")
    assert text(facts, "en", [{"card": "Talrand, Sky Summoner", "by": "each loop", "proved": False, "gives": {}}])["finish"][0]["status"] == "found"


def test_a_shorter_sentence_keeps_who_does_what() -> None:
    first = text(told("Goblin Welder + Sewer-veillance Cam + Legion Extruder"))["loop"][0]
    assert first.endswith("Legion Extruder goes to the graveyard. As it comes into play, Sewer-veillance Cam untaps Goblin Welder.")
    voice = Voice(told("Goblin Welder + Sewer-veillance Cam + Legion Extruder"), "en")
    kept = "Goblin Welder untaps and Legion Extruder dies. Goblin Welder comes back."
    assert voice.smooth(kept) == kept
    assert voice.smooth("Goblin Welder untaps. Goblin Welder dies.") == "Goblin Welder untaps and dies."
    assert "Kitchen Finks revient en jeu et vous fait gagner 2 points de vie." in \
        text(told("Kitchen Finks + Vizier of Remedies + Viscera Seer"), "fr")["loop"][0]


def test_a_change_without_a_sentence_is_not_guessed() -> None:
    facts = told("Splinter Twin + Pestermite")
    facts["loop"][-1]["changes"].append({"t": "other", "kind": "something new"})
    words = text(facts)
    assert words["unsaid"] == "other something new" and not words["loop"]


def test_no_loop_gives_no_account() -> None:
    assert account(CARDS, ["Splinter Twin", "Restoration Angel"]) is None


def test_french_contractions() -> None:
    assert (NP("Archaeomancer").de, NP("Zaffai").de, NP("le terrain").a) == ("d'Archaeomancer", "de Zaffai", "au terrain")


def test_a_loop_that_copies_every_creature_gives_no_fixed_number() -> None:
    names = ["Archaeomancer", "Battle Hymn", "Face Yourself", "Goblin Electromancer"]
    facts = proved(CARDS, {"replay": {"names": names, "beyond": [], "stash": 16, "objects": 40}})
    assert facts is not None
    words = text(facts)
    assert words["mana"].startswith("12 mana (5 red) to start.")
    assert "You get 1 red mana for each of your creatures." in words["loop"][1]
    assert words["gives"][:2] == ["At least 4 mana", "At least 8 new hasty creatures"]
    assert "it makes more than the last" in words["after"]
