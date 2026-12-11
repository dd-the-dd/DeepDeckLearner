from deepdeck_learner import deck_legality
from deepdeck_learner.deck_workshop import create_deck_variant, find_deck


def entry(name, quantity, section="main", type_line="Creature"):
    return {"name": name, "quantity": quantity, "section": section, "typeLine": type_line}


def mountains(quantity=60):
    return entry("Mountain", quantity, type_line="Basic Land — Mountain")


def side(count):
    return [entry(f"Side {index}", 1, "sideboard") for index in range(count)]


def test_extra_sideboard_cards_are_cut_from_the_end_and_the_companion_stays():
    cards, report = deck_legality.apply_rules(
        [mountains(), entry("Yorion", 1, "companion"), *side(18)], "legacy", {}
    )

    assert report["status"] == "adjusted"
    assert [change["name"] for change in report["changes"]] == [
        "Side 17",
        "Side 16",
        "Side 15",
        "Side 14",
    ]
    assert sum(card["quantity"] for card in cards if card["section"] != "main") == 15
    assert any(card["name"] == "Yorion" for card in cards)


def test_banned_cards_leave_the_sideboard_before_any_other_card():
    legalities = {"side 0": {"legacy": "banned"}}

    cards, report = deck_legality.apply_rules([mountains(), *side(16)], "legacy", legalities)

    assert report["changes"] == [
        {"name": "Side 0", "section": "sideboard", "reason": "banned", "quantity": 1}
    ]
    assert len(cards) == 16


def test_fifth_copy_comes_out_of_the_sideboard_first():
    cards, report = deck_legality.apply_rules(
        [mountains(56), entry("Bolt", 4), entry("Bolt", 2, "sideboard")], "legacy", {}
    )

    assert report["status"] == "adjusted"
    assert [card["name"] for card in cards] == ["Mountain", "Bolt"]


def test_a_short_main_deck_cannot_be_made_legal():
    legalities = {"channel": {"legacy": "banned"}}

    _, report = deck_legality.apply_rules(
        [mountains(56), entry("Channel", 4)], "legacy", legalities
    )

    assert report["status"] == "illegal"
    assert "only 56 are usable" in report["problems"][0]


def test_expanded_engine_cards_are_trimmed_one_per_copy():
    expanded = [{"name": "Mountain", "typeLine": "Basic Land — Mountain"}] * 60
    expanded += [{"name": f"Side {i}", "isSideboard": True} for i in range(19)]

    cards, report = deck_legality.apply_rules(expanded, "legacy", {})

    assert report["status"] == "adjusted"
    assert len(cards) == 75


def test_expanded_copies_count_once_even_with_their_saved_quantity():
    # The Learner expands a saved entry into one card per copy and keeps
    # every field, quantity included: 4 copies of a 4-of are 4 cards, not 16.
    def copies(name, count, side=False):
        card = {"name": name, "quantity": count, "isSideboard": side, "isCommander": False}
        return [dict(card) for _ in range(count)]

    expanded = [*copies("Ponder", 4), *copies("Brainstorm", 4)]
    expanded += copies("Mountain", 52) + copies("Pyroblast", 3, side=True)
    for card in expanded[-55:-3]:
        card["typeLine"] = "Basic Land — Mountain"

    cards, report = deck_legality.apply_rules(expanded, "legacy", {})

    assert report["status"] == "ok"
    assert cards == expanded


def test_commander_cuts_extras_but_cannot_invent_a_commander():
    leader = entry("Leader", 1, "commander", "Legendary Creature")
    cards, report = deck_legality.apply_rules([leader, mountains(101)], "commander", {})
    assert report["status"] == "adjusted"
    assert sum(card["quantity"] for card in cards) == 100

    _, report = deck_legality.apply_rules([mountains(100)], "commander", {})
    assert report["status"] == "illegal"


def test_banned_list_is_fetched_once_and_cached(tmp_path, monkeypatch):
    requests = []

    def collection(names):
        requests.append(names)
        return [{"name": "Channel // Back", "legalities": {"legacy": "banned"}}]

    monkeypatch.setattr(deck_legality, "_request_collection", collection)

    for _ in range(2):
        known = deck_legality.card_legalities(tmp_path, ["Channel"])

    assert known["channel"]["legacy"] == "banned"
    assert requests == [["channel"]]


def test_a_saved_deck_reports_its_legality(tmp_path):
    import json

    path = tmp_path / ".deepdeck" / "decks" / "base.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "name": "Base",
                "format": "legacy",
                "cards": [mountains(), entry("Needle", 16, "sideboard")],
            }
        ),
        encoding="utf-8",
    )

    saved = create_deck_variant(
        tmp_path, {"base_deck_id": "base", "changes": [{"name": "Mountain", "delta": 1}]}
    )

    assert saved["legality"]["status"] == "adjusted"
    assert find_deck(tmp_path, saved["id"])["cards"][1]["quantity"] == 16


def test_a_frozen_table_is_repaired_when_it_starts(tmp_path):
    from deepdeck_examples.local_batch import _legal_decks

    cards = [{"name": "Mountain", "typeLine": "Basic Land — Mountain"}] * 60
    cards += [{"name": f"Side {i}", "isSideboard": True} for i in range(19)]

    [deck] = _legal_decks(tmp_path, [{"id": "d", "name": "Bullies", "cards": cards}], "legacy")

    assert len(deck["cards"]) == 75


def test_competition_creation_refuses_unfixable_decks_and_lists_trimmed_ones(tmp_path):
    import json

    import pytest

    from deepdeck_learner.competitions import CompetitionService

    folder = tmp_path / ".deepdeck" / "decks"
    folder.mkdir(parents=True)
    for deck_id, cards in {
        "trimmed": [mountains(), *side(19)],
        "short": [mountains(40)],
    }.items():
        (folder / f"{deck_id}.json").write_text(
            json.dumps({"name": deck_id, "format": "legacy", "cards": cards}), encoding="utf-8"
        )
    service = CompetitionService.__new__(CompetitionService)
    service.root = tmp_path

    def competition(deck_id):
        entrant = {"name": "You", "deck_id": deck_id}
        return {"format": "legacy", "entrants": [entrant]}

    assert [item["name"] for item in service._check_decks(competition("trimmed"))] == ["trimmed"]
    with pytest.raises(ValueError, match="cannot be made into a legal legacy deck"):
        service._check_decks(competition("short"))
