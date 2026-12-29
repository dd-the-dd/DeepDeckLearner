from __future__ import annotations

import itertools

import pytest

from deepdeck_examples.card_sets import admits, legal_set


def choice(*constraints: dict, minimum: int = 0, maximum: int = 3) -> dict:
    return {"kind": "cardSelection", "minimum": minimum, "maximum": maximum, "setConstraints": list(constraints)}


NAMES = {"kind": "distinctValues", "property": "name", "values": {"a1": "A", "a2": "A", "b": "B", "c": "C"}}
COSTS = {"kind": "totalAtMost", "property": "manaValue", "value": 6, "values": {"six": 6, "four": 4, "two": 2, "five": 5}}


def test_an_unconstrained_or_already_legal_choice_is_kept_as_it_is() -> None:
    assert legal_set({"kind": "cardSelection"}, ["a1", "a2"], ["b"]) == ["a1", "a2"]
    assert legal_set(choice(NAMES), ["b", "a1"], ["a1", "b", "c"]) == ["b", "a1"]


def test_a_set_with_one_name_twice_gives_way_to_the_next_best_card() -> None:
    assert legal_set(choice(NAMES), ["a1", "a2", "b"], ["a1", "a2", "b", "c"]) == ["a1", "b", "c"]


def test_a_total_keeps_the_best_cards_that_fit_under_it() -> None:
    assert legal_set(choice(COSTS), ["four", "five", "two"], ["four", "five", "two", "six"]) == ["four", "two"]


def test_a_required_number_is_reached_even_when_the_best_card_forbids_it() -> None:
    # Two cards at 6 or less in total: not with the best one, which costs 6 alone.
    found = legal_set(choice(COSTS, minimum=2, maximum=2), ["six", "four"], ["six", "five", "four", "two"])
    assert found == ["four", "two"]


def test_a_minimum_total_or_number_of_types_takes_as_many_cards_as_it_needs() -> None:
    power = {"kind": "totalAtLeast", "property": "power", "value": 8, "values": {"a": 3, "b": 3, "c": 3}}
    assert legal_set(choice(power), [], ["a", "b", "c"]) == ["a", "b", "c"]
    types = {"kind": "distinctValueCountAtLeast", "property": "cardType", "value": 2,
             "values": {"x": ["Instant"], "y": ["Instant"], "z": ["Land"]}}
    assert admits(choice(types), legal_set(choice(types), ["x"], ["x", "y", "z"]))


@pytest.mark.parametrize("only_between, single", [(True, True), (False, False)])
def test_shared_values(only_between: bool, single: bool) -> None:
    lands = {"kind": "sharedValue", "property": "landType", "onlyBetweenCards": only_between,
             "values": {"dual": ["U", "B"], "swamp": ["B"], "plains": ["W"], "none": []}}
    assert admits(choice(lands), ["dual", "swamp"])
    assert not admits(choice(lands), ["dual", "plains"])
    assert admits(choice(lands), ["none"]) is single


def test_one_card_of_each_color_counts_a_gold_card_once() -> None:
    colors = {"kind": "oneValueEach", "property": "color",
              "values": {"gold": ["W", "U"], "white": ["W"], "white2": ["W"]}}
    assert admits(choice(colors), ["gold", "white"])
    assert not admits(choice(colors), ["white", "white2"])
    assert legal_set(choice(colors), ["white", "white2"], ["white", "white2", "gold"]) == ["white", "gold"]


def test_a_card_whose_value_cannot_be_read_is_left_out() -> None:
    assert legal_set(choice(NAMES), ["unread", "b"], ["unread", "b", "c"]) == ["b", "c"]


def test_the_answer_is_legal_whenever_a_legal_set_exists() -> None:
    values = {"p": 1, "q": 2, "r": 2, "s": 3, "t": 5}
    distinct = {"kind": "distinctValues", "property": "manaValue", "values": {k: str(v) for k, v in values.items()}}
    for bound, size in itertools.product(range(0, 9), range(0, 4)):
        asked = choice(distinct, {"kind": "totalAtMost", "property": "manaValue", "value": bound, "values": values},
                       minimum=size, maximum=size)
        exists = any(admits(asked, ids) for ids in itertools.combinations(values, size))
        found = legal_set(asked, list(values)[:size], list(values))
        assert admits(asked, found) is exists or size == 0
