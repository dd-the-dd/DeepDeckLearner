from __future__ import annotations

import subprocess
import sys

import pytest

from deepdeck_learner import competitions, memory_guard


def test_another_match_needs_the_memory_reserve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_MEMORY_RESERVE_MB", "4096")
    monkeypatch.setattr(memory_guard, "available_memory_bytes", lambda: 3 * 1024 * memory_guard.MIB)
    assert not memory_guard.admits_another_match()
    monkeypatch.setattr(memory_guard, "available_memory_bytes", lambda: 5 * 1024 * memory_guard.MIB)
    assert memory_guard.admits_another_match()
    monkeypatch.setenv("DEEPDECK_MEMORY_RESERVE_MB", "0")  # Switched off.
    monkeypatch.setattr(memory_guard, "available_memory_bytes", lambda: 0)
    assert memory_guard.admits_another_match()


def test_a_bad_setting_falls_back_to_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPDECK_MATCH_MEMORY_LIMIT_MB", "lots")
    assert memory_guard.match_memory_limit_bytes() == 3072 * memory_guard.MIB


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_a_capped_process_fails_alone_when_it_outgrows_its_limit() -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.readline(); b = bytearray(400 * 2**20)"],
        stdin=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert memory_guard.cap_process_memory(child.pid, 200 * memory_guard.MIB)
    _, errors = child.communicate("go\n", timeout=60)
    assert child.returncode != 0 and "MemoryError" in errors


def test_competitions_import_the_reserve_check() -> None:
    assert competitions.admits_another_match is memory_guard.admits_another_match
