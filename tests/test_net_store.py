"""The nets kept on disk (`net_store.py`)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest
from test_net_adversary import BEAR, MOUNTAIN
from test_net_tree import Stub, tree_agent
from test_net_value import facing_the_wurm

from deepdeck_examples import net_store
from deepdeck_examples.net_store import SUFFIX, NetStore, store_here


def test_an_entry_comes_back_as_it_was(tmp_path: Path) -> None:
    store = NetStore(tmp_path / "nets")
    assert store.load("a") is None
    assert store.save("a", {"x": [1.5] * 100_000, "y": frozenset({"z"})})
    assert store.load("a") == {"x": [1.5] * 100_000, "y": frozenset({"z"})}
    assert [p.suffix for p in store.folder.iterdir()] == [SUFFIX]


@pytest.mark.parametrize("damage", [lambda b: b[: len(b) // 2], lambda b: b[:-1] + bytes([b[-1] ^ 1]), lambda b: b"", lambda b: b"x" + b])
def test_an_entry_that_was_damaged_is_made_again(tmp_path: Path, damage: Any) -> None:
    store = NetStore(tmp_path)
    store.save("a", list(range(1000)))
    path = store._path("a")
    path.write_bytes(damage(path.read_bytes()))
    assert store.load("a") is None and not path.exists()


def test_the_least_lately_used_go_first_and_nothing_else_is_removed(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("mine")
    store = NetStore(tmp_path)
    for i, name in enumerate("abc"):
        store.save(name, os.urandom(1000))
        os.utime(store._path(name), (i, i))
    assert store.load("a") is not None  # (used now)
    store.most = 3500
    store.save("d", os.urandom(1000))
    assert {p.name for p in tmp_path.iterdir()} == {"notes.txt", f"a{SUFFIX}", f"c{SUFFIX}", f"d{SUFFIX}"}
    store.most = 10
    assert not store.save("e", os.urandom(1000))


def test_what_cannot_be_kept_changes_nothing(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("")
    assert not NetStore(tmp_path / "file").save("a", 1)
    assert not NetStore(tmp_path).save("a", lambda: 1) and not list(tmp_path.glob(f"*{SUFFIX}"))


def test_the_key_names_the_rules_and_the_code_not_the_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    key = NetStore.key([[{**BEAR, "id": "m1"}]], 0)
    assert key == NetStore.key([[{**BEAR, "id": "m2"}]], 0)
    assert key != NetStore.key([[{**BEAR, "power": "3"}]], 0) and key != NetStore.key([[{**BEAR}]], 1)
    monkeypatch.setattr(net_store, "code_version", lambda: "another")
    assert key != NetStore.key([[{**BEAR, "id": "m1"}]], 0)


def test_the_folder_is_the_learner_s_or_the_one_asked_for(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(net_store.SETTING)
    assert store_here() is None
    (tmp_path / ".deepdeck").mkdir()
    found = store_here()
    assert found is not None and found.folder == tmp_path / ".deepdeck" / "nets"
    monkeypatch.setenv(net_store.SETTING, str(tmp_path / "other"))
    found = store_here()
    assert found is not None and found.folder == tmp_path / "other"
    monkeypatch.setenv(net_store.SETTING, "0")
    assert store_here() is None


def test_an_agent_plays_the_same_on_a_net_it_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(net_store.SETTING, str(tmp_path))
    nets = []
    for stored in (False, True):
        agent = tree_agent(Stub(), BEAR, MOUNTAIN)
        decision = facing_the_wurm(resolved=False)
        # the whole net first, however long it takes: on a busy machine the agent answers on a smaller one
        # (the cards at hand, `_at_hand`) while this one is still being made, and the two would be compared
        job = agent._asked(decision.game.raw, decision.player_id)
        assert job is not None and agent.ahead.wait(job, 600)
        key = job.key[1]
        assert asyncio.run(agent.make_decision(decision)).action_id == "cast"
        assert bool(agent.value_counters["net.stored"]) == stored
        nets.append(agent.planner._nets[key][0])
    assert list(nets[0].transitions) == list(nets[1].transitions) and list(nets[0].places) == list(nets[1].places)
    assert all(repr(t) == repr(nets[1].transitions[k]) for k, t in nets[0].transitions.items())
