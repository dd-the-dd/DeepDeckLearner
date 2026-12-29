"""What moves are worth from uneven playouts (`net_playouts.py`), and playouts played a turn at a time."""

from __future__ import annotations

import random
import statistics

import pytest

from deepdeck_examples.net_playouts import PRIOR, Fit, fitted, scores, trust

TURNS = 4


def whole(*values: float) -> dict[int, list[float]]:
    return {n: [v] * TURNS for n, v in enumerate(values)}


def every(ends: dict[str, dict[int, list[float]]]) -> dict[str, set[int]]:
    return {k: {n for n, v in deals.items() if len(v) == TURNS} for k, deals in ends.items()}


def test_as_many_whole_playouts_each_give_the_averages_drawn_to_the_first_scores() -> None:
    got = {"a": [0.5, 0.1, 0.4], "b": [0.2, -0.3, 0.3], "c": [0.0, 0.1, -0.2]}
    prior = {"a": 0.1, "b": 0.3, "c": 0.2}
    ends = {k: whole(*v) for k, v in got.items()}
    about = statistics.mean(x for v in got.values() for x in v)
    first = {k: p - statistics.mean(prior.values()) + about for k, p in prior.items()}
    held = trust(got, first)
    found = scores(ends, every(ends), prior, TURNS)
    assert found is not None
    for k, v in got.items():
        assert found[k].mean == pytest.approx((sum(v) + held * first[k]) / (3 + held), abs=1e-6)
        assert found[k].playouts == 3 and found[k].error > 0


def test_one_playout_is_kept_and_moves_the_score_a_little() -> None:
    ends = {"a": whole(0.4), "b": whole(-0.2), "c": {}}
    found = scores(ends, every(ends), {"a": 0.0, "b": 0.1, "c": 0.05}, TURNS)
    assert found is not None
    assert found["a"].mean > found["b"].mean  # the playouts on the same deal say so
    assert found["a"].mean - found["b"].mean < 0.6  # and the first scores still count
    assert found["b"].mean < found["c"].mean < found["a"].mean  # the move not played keeps its place between them


def test_nothing_is_compared_with_one_move_played() -> None:
    assert scores({"a": whole(0.9), "b": {}}, {"a": {0}}, {"a": 0.0, "b": 0.1}, TURNS) is None


def test_a_lucky_deal_is_no_credit_to_the_move_tried_on_it() -> None:
    # b was tried on the first two deals only, bad ones; a also had good ones after: on the deals in common b is better
    ends = {"a": whole(-0.5, -0.4, 0.7, 0.8, 0.9), "b": whole(-0.4, -0.3)}
    found = scores(ends, every(ends), {"a": 0.0, "b": 0.0}, TURNS)
    assert found is not None and found["b"].mean > found["a"].mean


def test_a_playout_cut_short_is_compared_at_the_depth_in_common() -> None:
    # everybody falls behind after the first turn; b was cut there
    ends = {"a": {0: [0.3, 0.1, 0.0, -0.4]}, "b": {0: [0.35]}}
    found = scores(ends, {"a": {0}, "b": set()}, {"a": 0.0, "b": 0.0}, TURNS)
    assert found is not None and 0 < found["b"].mean - found["a"].mean <= 0.05 + 1e-6


def test_a_game_that_is_over_is_a_whole_playout() -> None:
    ends = {"a": {0: [1.0]}, "b": {0: [0.1, 0.1, 0.0, 0.0]}}
    found = scores(ends, {"a": {0}, "b": {0}}, {"a": 0.0, "b": 0.0}, TURNS)
    assert found is not None and found["a"].mean > found["b"].mean


def test_uneven_playouts_are_not_biased() -> None:
    # the same two moves, a worth 0.1 more, with uneven playouts, some cut: right on average over many draws
    rng = random.Random(3)
    apart = []
    for _ in range(400):
        deal = [rng.gauss(0, 0.4) for _ in range(12)]
        ends: dict[str, dict[int, list[float]]] = {"a": {}, "b": {}}
        for k, n, worth in (("a", 12, 0.1), ("b", 5, 0.0)):
            for i in range(n):
                level = worth + deal[i] + rng.gauss(0, 0.05)
                ends[k][i] = [level + 0.2, level + 0.1, level, level][:2 if i == n - 1 else TURNS]
        found = scores(ends, every(ends), {"a": 0.0, "b": 0.0}, TURNS)
        assert found is not None
        apart.append(found["a"].mean - found["b"].mean)
    assert statistics.mean(apart) == pytest.approx(0.1, abs=0.02)


def test_the_first_scores_stand_for_a_few_playouts_until_chance_is_known() -> None:
    assert trust({"a": [0.5], "b": [0.1]}, {"a": 0.0, "b": 0.0}) == PRIOR


def test_one_move_alone_that_varies_keeps_every_score_among_what_was_seen() -> None:
    # what the deals change is then all this move's own: their worth to every move is 0, but for a rounding
    varied = [-0.997, -0.997, -0.486, -0.486, -0.997, -0.486, -0.997, -0.997]
    ends = {"a": whole(*[-1.0] * 5), "b": whole(*[-1.0] * 5), "c": whole(*varied), "d": whole(*[-1.0] * 5)}
    found = scores(ends, every(ends), dict.fromkeys(ends, 0.0), TURNS)
    assert found is not None
    assert all(-1.01 < found[k].mean < -0.9 for k in "abd") and found["a"].mean < found["c"].mean < -0.4


def test_scores_stay_the_same_as_the_worth_of_deals_goes_to_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    rng = random.Random(4)
    ends = {k: whole(*[rng.uniform(-1, 1) for _ in range(n)]) for k, n in (("a", 4), ("b", 9), ("c", 6))}
    found = []
    for between in (1e-7, 1e-12, 1e-18, 1e-300, 0.0):
        monkeypatch.setattr("deepdeck_examples.net_playouts.spread", lambda *_, between=between: (0.2, 0.1, between))
        got = scores(ends, every(ends), dict.fromkeys(ends, 0.0), TURNS)
        assert got is not None
        found.append([got[k].mean for k in ends])
    for row in found:
        assert row == pytest.approx(found[-1], abs=1e-5)


def fit(ends: dict[str, dict[int, list[float]]]) -> Fit:
    found = fitted(ends, every(ends), dict.fromkeys(ends, 0.0), TURNS)
    assert found is not None and found.varied
    return found


def test_nothing_is_at_stake_when_every_deal_says_the_same_of_both_moves() -> None:
    deals = (0.9, -0.8, 0.1, 0.4, -0.3)
    assert fit({"a": whole(*deals), "b": whole(*deals)}).at_stake() == pytest.approx(0.0, abs=1e-6)


def test_less_is_at_stake_with_a_clearer_lead_and_with_more_playouts() -> None:
    def drawn(lead: float, n: int) -> float:
        rng = random.Random(3)
        return fit({"a": whole(*(lead + rng.gauss(0, 0.2) for _ in range(n))), "b": whole(*(rng.gauss(0, 0.2) for _ in range(n)))}
                   ).at_stake()

    assert drawn(0.6, 6) < drawn(0.1, 6)
    assert drawn(0.1, 200) < drawn(0.1, 6)


def test_the_gap_of_moves_tried_on_the_same_deals_errs_less_than_their_scores() -> None:
    luck = (0.8, -0.8, 0.5, -0.5, 0.7, -0.7)
    found = fit({"a": whole(*(x + e for x, e in zip(luck, (0.02, 0.0, 0.01, 0.0, 0.02, 0.01), strict=True))), "b": whole(*luck)})
    assert found.apart("a", "b") < 0.05


def test_stopping_costs_about_what_it_was_expected_to() -> None:
    # moves whose real gap is drawn too: stopped as soon as less than two points out of a hundred are at stake
    rng, lost, late = random.Random(11), 0.0, 0
    for _ in range(300):
        real = {"a": rng.gauss(0, 0.2), "b": rng.gauss(0, 0.2)}
        ends: dict[str, dict[int, list[float]]] = {"a": {}, "b": {}}
        for n in range(60):
            luck = rng.gauss(0, 0.3)
            for k in ends:
                ends[k][n] = [real[k] + luck + rng.gauss(0, 0.15)] * TURNS
            if n >= 4 and fit(ends).at_stake() / 2 < 0.02:
                break
        late += n >= 20
        found = fit(ends).scores
        lost += max(real.values()) - real[max(found, key=lambda k: found[k].mean)]
    assert lost / 300 / 2 < 0.02
    assert late < 60  # (and most did not need a third of the playouts)
