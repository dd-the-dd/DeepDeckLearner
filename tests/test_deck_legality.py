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


def test_entries_synced_from_the_league_count_their_quantity():
    # League entries carry isSideboard/isCommander next to their quantity: they are
    # saved entries, not one-per-copy Engine cards.
    synced = [
        {**entry(f"Card {index}", 4), "isSideboard": False, "isCommander": False}
        for index in range(15)
    ]
    cards, report = deck_legality.apply_rules(synced, "legacy", {})
    assert report["problems"] == []
    assert sum(card["quantity"] for card in cards) == 60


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
        card["sourceSessionId"] = "version-1"  # every Engine copy names its deck version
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


def test_basic_lands_without_card_data_are_not_copies_over_the_limit():
    # A deck downloaded before its cards were known: every type line is blank.
    blank = {"typeLine": "", "colorIdentity": []}
    leader = {**entry("Leader", 1, "commander"), **blank}
    spells = [{**entry(f"Card {index}", 1), **blank} for index in range(58)]
    lands = [{**mountains(40), **blank}, {**entry("Snow-Covered Forest", 1), **blank}]
    _, report = deck_legality.apply_rules([leader, *spells, *lands], "commander", {})
    assert report == {"status": "ok", "problems": [], "changes": []}

    twice = [{**entry("Sol Ring", 2), **blank}, *spells[1:]]
    _, report = deck_legality.apply_rules([leader, *twice, *lands], "commander", {})
    assert [change["name"] for change in report["changes"]] == ["Sol Ring"]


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


def _download(root, deck_id, name, cards, game_format="legacy"):
    import json

    folder = root / ".deepdeck" / "decks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{deck_id}.json").write_text(
        json.dumps({"id": deck_id, "name": name, "format": game_format, "cards": cards}),
        encoding="utf-8",
    )


def test_downloaded_deck_listing_checks_each_deck_once(tmp_path, monkeypatch):
    from deepdeck_learner import catalogs

    for index in range(30):  # Three pages of twelve, in two formats.
        _download(tmp_path, f"l{index}", f"Legacy {index}", [mountains()])
    for index in range(5):
        _download(tmp_path, f"c{index}", f"Commander {index}", [mountains(100)], "commander")
    checked = []
    real = deck_legality.check

    def counting(root, deck, **kwargs):
        checked.append(deck["id"])
        return real(root, deck, **kwargs)

    monkeypatch.setattr(deck_legality, "check", counting)

    items = catalogs.downloaded_decks(tmp_path)

    assert len(items) == 35
    assert sorted(checked) == sorted(item["id"] for item in items)


def test_a_listing_never_asks_scryfall_and_marks_unknown_cards_unchecked(tmp_path, monkeypatch):
    from deepdeck_learner import catalogs, scryfall
    from deepdeck_learner.deck_workshop import list_decks

    def no_network(*args, **kwargs):
        raise AssertionError("a listing must not call Scryfall")

    monkeypatch.setattr(deck_legality, "_request_collection", no_network)
    monkeypatch.setattr(scryfall, "post_collection", no_network)
    monkeypatch.setattr(deck_legality.httpx, "post", no_network)
    queued = []
    monkeypatch.setattr(deck_legality, "refresh_later", lambda root, keys: queued.append(keys))
    _download(tmp_path, "d", "Burn", [mountains(56), entry("Lightning Bolt", 4)])

    [item] = catalogs.downloaded_decks(tmp_path, "legacy")
    page = catalogs.cached_decks(tmp_path, "", "legacy")
    create_deck_variant(
        tmp_path, {"base_deck_id": "d", "changes": [{"name": "Mountain", "delta": 1}]}
    )
    [workshop] = list_decks(tmp_path)

    assert item["legality"]["unchecked"] == ["Lightning Bolt", "Mountain"]
    assert page["items"][0]["legality"]["unchecked"] == ["Lightning Bolt", "Mountain"]
    assert workshop["legality"]["unchecked"] == ["Lightning Bolt", "Mountain"]
    assert ["lightning bolt", "mountain"] in [sorted(keys) for keys in queued]


def test_cards_scryfall_does_not_know_are_not_asked_for_again(tmp_path, monkeypatch):
    requests = []

    def collection(names):
        requests.append(names)
        return []

    monkeypatch.setattr(deck_legality, "_request_collection", collection)

    for _ in range(3):
        known = deck_legality.card_legalities(tmp_path, ["Not A Real Card"])

    assert known == {}
    assert requests == [["not a real card"]]
    deck_legality._memory.clear()  # Survives a restart: the miss is in the cache file.
    deck_legality.card_legalities(tmp_path, ["Not A Real Card"])
    assert len(requests) == 1


def test_an_answer_under_another_name_is_cached_under_the_asked_name(tmp_path, monkeypatch):
    requests = []

    def collection(names):
        requests.append(names)
        return [
            {
                "name": "Snake // Zombie",
                "card_faces": [{"name": "Snake"}, {"name": "Zombie"}],
                "legalities": {"legacy": "not_legal"},
            },
            {"name": "Lim-Dûl's Vault", "legalities": {"legacy": "legal"}},
        ]

    monkeypatch.setattr(deck_legality, "_request_collection", collection)

    for _ in range(2):
        known = deck_legality.card_legalities(tmp_path, ["Zombie", "Lim-Dul's Vault"])

    assert known["zombie"]["legacy"] == "not_legal"
    assert known["lim-dul's vault"]["legacy"] == "legal"
    assert len(requests) == 1


def test_tokens_in_a_deck_list_are_not_looked_up(tmp_path, monkeypatch):
    requests = []
    monkeypatch.setattr(
        deck_legality, "_request_collection", lambda names: requests.append(names) or []
    )
    token = {**entry("Zombie", 1, "sideboard"), "typeLine": "Token Creature — Zombie"}

    deck_legality.check(tmp_path, {"format": "legacy", "cards": [mountains(), token]})

    assert requests == [["mountain"]]


def test_the_real_card_wins_over_a_playtest_card_of_the_same_name(tmp_path, monkeypatch):
    """Mystery Booster's playtest "Wasteland" is never legal; the real Wasteland is."""
    playtest = {"name": "Wasteland", "set": "cmb2", "set_type": "funny", "promo_types": ["playtest"],
                "legalities": {"legacy": "not_legal", "commander": "not_legal"}}
    real = {"name": "Wasteland", "set": "tmp", "set_type": "expansion",
            "legalities": {"legacy": "legal", "commander": "legal"}}
    for answer in ([playtest, real], [real, playtest]):
        root = tmp_path / str(len(answer)) / answer[0]["set"]
        monkeypatch.setattr(deck_legality, "_request_collection", lambda names, a=answer: a)
        assert deck_legality.card_legalities(root, ["Wasteland"])["wasteland"]["legacy"] == "legal"
    # Only the playtest card answers: unknown, never "not legal".
    monkeypatch.setattr(deck_legality, "_request_collection", lambda names: [playtest])
    assert "wasteland" not in deck_legality.card_legalities(tmp_path / "alone", ["Wasteland"])
    deck = [{"name": "Wasteland", "quantity": 4, "section": "main"},
            {"name": "Island", "quantity": 56, "section": "main", "typeLine": "Basic Land — Island"}]
    _, report = deck_legality.enforce(tmp_path / "alone", deck, "legacy")
    assert report["status"] == "ok" and "Wasteland" in report["unchecked"]


def test_open_accepts_any_list_with_an_opening_hand(tmp_path, monkeypatch):
    def no_lookup(*args, **kwargs):
        raise AssertionError("Open never looks a card up")

    monkeypatch.setattr(deck_legality, "card_legalities", no_lookup)
    deck = [mountains(17), entry("Black Lotus", 9), entry("Chaos Orb", 14), *side(20)]

    cards, report = deck_legality.enforce(tmp_path, deck, "open")

    assert report == {"status": "ok", "problems": [], "changes": [], "unchecked": []}
    assert cards == deck
    _, report = deck_legality.enforce(tmp_path, [mountains(6)], "open")
    assert report["status"] == "illegal"
    assert report["problems"] == [
        "Open needs at least 7 cards in the main deck; only 6 are usable."
    ]
