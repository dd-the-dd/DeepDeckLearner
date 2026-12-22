"""The proof search's memory: hashed transposition keys and a memory budget (`effect_graph/search_state.py`, `proof_search.py`)."""

from __future__ import annotations

import pytest
from test_net_adversary import position

from deepdeck_examples.effect_graph import proof_search, search_state
from deepdeck_examples.effect_graph.adversarial import AndOrSearch, default_memory_mb, position_hash

PAIRS = (("bf:me:Wurm", 1.0), ("life:opponent", 5.0))


def test_a_position_hash_tells_side_window_and_marking_apart() -> None:
    key = position_hash(PAIRS, True, False, None, False)
    assert key == position_hash(tuple(PAIRS), True, False, None, False) and 0 <= key < 1 << 128
    others = {position_hash(PAIRS, False, False, None, False), position_hash(PAIRS, True, True, None, False),
              position_hash(PAIRS, True, False, "block:x", False), position_hash(PAIRS, True, False, None, True),
              position_hash((("bf:me:Wurm", 2.0), ("life:opponent", 5.0)), True, False, None, False)}
    assert key not in others and len(others) == 5


def test_positions_with_the_same_hash_are_kept_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = position(["Wurm", "Ox"])
    alone = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    monkeypatch.setattr(search_state, "position_hash", lambda *fields: 7)  # every position collides
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    assert search.collisions > 0
    assert result.status == alone.status == "proven" and result.line == alone.line


def test_a_search_stops_cleanly_at_its_memory_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = position(["Wurm", "Ox"])
    monkeypatch.setattr(proof_search, "MEMORY_EVERY", 1)
    search = AndOrSearch(net, "me")
    reads = iter([90.0, 100.0])  # past the soft share (the caches go), then at the budget
    monkeypatch.setattr(search, "_memory", lambda: next(reads))
    cleared: list[bool] = []
    monkeypatch.setattr(search, "clear_caches", lambda: cleared.append(True))
    search.memory_mb = 100.0
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "budget" and search.memory_stopped and cleared == [True]
    assert result.nodes == 2 and search._table  # stopped between two expansions: the tree stands


def test_a_memory_error_ends_the_search_as_a_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    net, marking = position(["Wurm", "Ox"])
    search = AndOrSearch(net, "me")
    expand = search._expand
    calls = []

    def failing(*args: object) -> None:
        calls.append(1)
        if len(calls) == 3:
            raise MemoryError
        expand(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(search, "_expand", failing)
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "budget" and search.memory_stopped and result.nodes == 3
    assert not search._table and search._tree is None  # a half-made expansion is never resumed


def test_the_default_budget_is_a_share_of_the_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPDECK_PROOF_MEMORY_MB", raising=False)
    assert 0 < default_memory_mb(4) < default_memory_mb(1)
    monkeypatch.setenv("DEEPDECK_PROOF_MEMORY_MB", "512")
    assert default_memory_mb(4) == 512.0
