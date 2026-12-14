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
