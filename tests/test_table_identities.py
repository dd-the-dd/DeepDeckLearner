"""Players of a local table get a character, and nothing that gives a deck away."""

from deepdeck_learner.competition_name_data import COUNTRY_LANGUAGES, COUNTRY_NAMES
from deepdeck_learner.competition_names import name_table_players, seat_title


def _seats():
    return [
        {"kind": "human", "agentId": "local-player", "name": "You"},
        {"kind": "agent", "agentId": "pilot", "name": "Legacy pilot", "agentPool": [{"name": "Other"}]},
    ]


def test_every_country_has_a_name():
    assert set(COUNTRY_NAMES) == set(COUNTRY_LANGUAGES)


def test_the_opponent_is_drawn_afresh_and_you_keep_your_name():
    tables = [_seats() for _ in range(12)]
    for seats in tables:
        name_table_players(seats)
        you, opponent = seats
        assert opponent["displayName"] != you["displayName"]
        assert opponent["agentPool"][0]["displayName"] == opponent["displayName"]
        assert opponent["name"] == "Legacy pilot"  # (the statistics keep the pilot's own name)
    assert len({seats[0]["displayName"] for seats in tables}) == 1
    assert len({seats[1]["displayName"] for seats in tables}) > 6


def test_a_name_already_chosen_is_kept():
    seats = [
        {"kind": "human", "agentId": "p", "name": "Player 1"},
        {"kind": "agent", "agentId": "a", "name": "Pilot", "displayName": "Ada", "persona": {}},
    ]
    name_table_players(seats)
    assert "displayName" not in seats[0] and seats[1]["displayName"] == "Ada"


def test_the_title_shows_the_name_and_the_country():
    assert seat_title({"name": "x", "displayName": "Ada", "persona": {"country": "fr"}}) == "Ada (France)"
    assert seat_title({"name": "Pilot"}) == "Pilot"
