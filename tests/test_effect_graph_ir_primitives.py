"""IR primitives the walker maps, each read from real Engine IR (`tests/fixtures/card_ir.json`).

One test per primitive: the edge it must give, and the side it lands on.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph

CARDS = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf-8"))["cards"]


def edges(mine: list[str], theirs: list[str] = ()) -> list[dict[str, Any]]:  # type: ignore[assignment]
    graph = build_effect_graph([CARDS[n] for n in mine], [CARDS[n] for n in theirs])
    assert not graph["unmapped"], graph["unmapped"]
    return list(graph["edges"])


def by(card: str, found: list[dict[str, Any]]) -> list[tuple[str, str, Any]]:
    return [(e["type"], e["to"], e.get("effect")) for e in found if (e.get("provenance") or {}).get("card") == card]


def test_graveyard_hate_targets_the_opponents_graveyard() -> None:
    found = edges(["Moonshadow"], ["Leyline of the Void", "Rest in Peace"])
    assert ("targets", "res:me:graveyard", "replaceGraveyardDestination") in by("Leyline of the Void", found)
    rip = by("Rest in Peace", found)
    assert ("targets", "res:me:graveyard", "replaceGraveyardDestination") in rip
    assert ("affects", "res:opponent:graveyard", "replaceGraveyardDestination") in rip  # its own too


def test_blood_moon_and_trinisphere_tax_both_sides() -> None:
    found = edges(["Blood Moon", "Trinisphere"])
    assert ("targets", "res:opponent:lands", "setLandSubtype") in by("Blood Moon", found)
    assert ("affects", "res:me:lands", "setLandSubtype") in by("Blood Moon", found)
    assert ("targets", "res:opponent:stack", "minimumCastingMana") in by("Trinisphere", found)


def test_modal_choice_walks_every_option() -> None:
    pestermite = by("Pestermite", edges(["Pestermite"]))
    assert ("targets", "res:opponent:permanents", "tapPermanent") in pestermite
    assert ("produces", "res:me:mana", "untapPermanent") in pestermite


def test_steal_copy_transform_and_cast_permission() -> None:
    found = edges(["Zealous Conscripts", "Chain of Smog", "Delver of Secrets", "Emry, Lurker of the Loch"])
    assert ("targets", "res:opponent:permanents", "gainControlPermanent") in by("Zealous Conscripts", found)
    assert ("produces", "res:me:stack", "copyResolvingStackObject") in by("Chain of Smog", found)
    assert any(t == "affects" and k == "transformPermanent" for t, _, k in by("Delver of Secrets", found))
    assert ("moves", "res:me:stack", None) in [(t, to, k) for t, to, k in by("Emry, Lurker of the Loch", found)
                                                if t == "moves"]


def test_exiled_then_returned_is_a_blink() -> None:
    moves = [e for e in edges(["Eldrazi Confluence"]) if e["type"] == "moves"]
    assert any(e["from"] == "res:me:exile" for e in moves)


def keyword_edges(name: str) -> list[tuple[str, str, Any]]:
    graph = build_effect_graph([CARDS[name]])
    assert not graph["unmapped"], graph["unmapped"]
    return [(e["type"], e["to"], e.get("keyword")) for e in graph["edges"] if e.get("keyword")]


def test_resource_keywords_get_edges() -> None:
    assert ("moves", "res:me:stack", "cascade") in keyword_edges("Bloodbraid Elf")
    assert ("produces", "res:me:creatures", "prowess") in keyword_edges("Monastery Swiftspear")
    assert ("produces", "res:me:stack", "storm") in keyword_edges("Grapeshot")
    assert ("moves", "res:me:stack", "flashback") in keyword_edges("Faithless Looting")
    assert ("moves", "res:me:graveyard", "dredge") in keyword_edges("Stinkweed Imp")
    assert ("moves", "res:me:graveyard", "cycling") in keyword_edges("Gempalm Incinerator")


def test_nonland_removal_is_not_land_removal() -> None:
    graph = build_effect_graph([CARDS["Oblivion Ring"]])
    assert not graph["unmapped"]
    removal = [e["to"] for e in graph["edges"] if e.get("effect") == "exilePermanent"]
    assert removal and not any(to.endswith(":lands") for to in removal)
    assert any(e.get("effect") == "returnExiledWithSource" for e in graph["edges"])


def test_planeswalker_loyalty_land_creatures_and_alternate_wins() -> None:
    found = edges(["Jace Beleren", "Mutavault", "Thassa's Oracle", "Emrakul, the Aeons Torn"])
    jace = [(e["type"], e.get("quantity", {}).get("value")) for e in found
            if (e.get("provenance") or {}).get("card") == "Jace Beleren" and e.get("counter") == "loyalty"]
    assert ("produces", 2) in jace and ("consumes", 1) in jace and ("consumes", 10) in jace
    assert ("produces", "res:me:creatures", "setBasePowerToughness") in by("Mutavault", found)
    assert ("produces", "res:me:win", "winGame") in by("Thassa's Oracle", found)
    assert ("produces", "res:me:turns", "grantExtraTurn") in by("Emrakul, the Aeons Torn", found)


def test_more_hosers_and_answers() -> None:
    found = edges(["Choke", "Hullbreacher", "Leyline of Punishment", "Fury", "Vanish from Sight"])
    assert ("targets", "res:opponent:lands", "doesNotUntap") in by("Choke", found)
    assert ("targets", "res:opponent:hand", "replaceDraw") in by("Hullbreacher", found)
    assert ("targets", "res:opponent:life", "prohibitPlayerAction") in by("Leyline of Punishment", found)
    assert any(t == "targets" and k == "dealDamage" for t, _, k in by("Fury", found))
    assert any(k == "putPermanentOnOwnerLibrary" for _, _, k in by("Vanish from Sight", found))


def test_costs_that_move_cards() -> None:
    found = edges(["Deprive", "Abhorrent Oculus"])
    assert any(e["type"] == "moves" and e["to"] == "res:me:hand" for e in found
               if (e.get("provenance") or {}).get("card") == "Deprive")
    assert any(e["type"] == "moves" and e["to"] == "res:me:exile" for e in found
               if (e.get("provenance") or {}).get("card") == "Abhorrent Oculus")


def moves(card: str, found: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(e["from"], e["to"]) for e in found if e["type"] == "moves" and (e.get("provenance") or {}).get("card") == card}


def test_hidden_lands_exile_until_found_then_cast_it_free_or_take_it() -> None:
    found = edges(["Hidden Necropolis"])
    assert {("res:me:library", "res:me:exile"), ("res:me:exile", "res:me:stack"),
            ("res:me:exile", "res:me:hand")} <= moves("Hidden Necropolis", found)
    cast = next(e for e in found if e["type"] == "moves" and e["to"] == "res:me:stack")
    assert cast["free"] is True


def test_wishes_fetch_from_the_sideboard_and_milled_picks_come_back() -> None:
    found = edges(["Burning Wish", "Barrowgoyf"])
    assert ("res:me:sideboard", "res:me:hand") in moves("Burning Wish", found)
    assert ("res:me:graveyard", "res:me:hand") in moves("Barrowgoyf", found)


def test_monarch_initiative_and_emblems() -> None:
    found = edges(["Court of Cunning", "Seasoned Dungeoneer", "Kaito, Bane of Nightmares"])
    assert ("produces", "res:me:hand", "becomeMonarch") in by("Court of Cunning", found)
    assert ("produces", "res:me:permanents", "takeInitiative") in by("Seasoned Dungeoneer", found)
    kaito = by("Kaito, Bane of Nightmares", found)
    assert ("produces", "res:me:creatures", "setCardTypes") in kaito  # a creature on my turn
    assert ("res:me:hand", "res:me:creatures") in moves("Kaito, Bane of Nightmares", found)  # ninjutsu


def test_lion_eye_diamond_discards_the_hand_and_mystic_forge_plays_the_top() -> None:
    found = edges(["Lion's Eye Diamond", "Mystic Forge"])
    assert ("res:me:hand", "res:me:graveyard") in moves("Lion's Eye Diamond", found)
    assert ("res:me:library", "res:me:stack") in moves("Mystic Forge", found)


def test_stax_hosers_target_the_opponent() -> None:
    found = edges(["Moonshadow"], ["Teferi, Time Raveler", "Narset, Parter of Veils", "Containment Priest",
                                   "Dress Down", "Orim's Chant"])
    assert ("targets", "res:me:stack", "castOnlyAtSorceryTiming") in by("Teferi, Time Raveler", found)
    assert ("targets", "res:me:hand", "drawLimitPerTurn") in by("Narset, Parter of Veils", found)
    assert ("targets", "res:me:creatures", "prohibitUncastBattlefieldEntry") in by("Containment Priest", found)
    assert ("targets", "res:me:creatures", "loseAllAbilities") in by("Dress Down", found)
    assert ("targets", "res:me:stack", "restrictPlayerActions") in by("Orim's Chant", found)


def test_hexmage_removes_counters_and_the_one_ring_protects() -> None:
    found = edges(["Vampire Hexmage", "The One Ring"])
    assert ("consumes", "res:me:counters") in {(e["type"], e["from"]) for e in found
                                               if (e.get("provenance") or {}).get("card") == "Vampire Hexmage"}
    assert ("protects", "res:me:life", None) in by("The One Ring", found)
