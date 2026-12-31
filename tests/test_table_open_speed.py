"""Opening a table fast: playbooks compile off the critical path, named seats read only what they
name, the session marker comes first, fewer disk flushes and UTF-8 worker logs."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from test_agent_studio import _deck
from test_deck_playbooks import FakeCompiler, _cards, _seat
from test_playbook import compiled

from deepdeck_examples import local_batch
from deepdeck_examples.playbook import compiler as playbook_compiler
from deepdeck_examples.playbook import sources
from deepdeck_examples.playbook.compiler import playbook_key
from deepdeck_learner import (
    agent_studio,
    deck_playbooks,
    entity_selection,
    format_pilots,
    statistics_store,
)
from deepdeck_learner import jobs as jobs_module
from deepdeck_learner.agent_studio import create_agent
from deepdeck_learner.deck_playbooks import deck_playbook_directory, ensure_deck_playbook
from deepdeck_learner.entity_selection import resolve_seats
from deepdeck_learner.format_pilots import PlaybookPrecompiler
from deepdeck_learner.jobs import TABLE_KIND, Job, JobManager


@pytest.fixture
def fake_compiler(monkeypatch):
    FakeCompiler.calls = 0
    monkeypatch.setattr(deck_playbooks, "PlaybookCompiler", FakeCompiler)
    return FakeCompiler


def _stale_by_code(root: Path, deck_id: str = "deck-v1") -> Path:
    """A playbook right about this deck and its rules, compiled by older code."""
    book = compiled(None)
    book["key"] = {**playbook_key(deck_id, None, _cards(), None), "effectGraph": "older"}
    path = deck_playbook_directory(root, deck_id) / f"{deck_id}__generic.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(book), "utf-8")
    return path


# -- playbooks off the critical path ---------------------------------------------------------------


def test_a_table_starts_with_a_playbook_stale_by_code_without_compiling_or_waiting(
    tmp_path, fake_compiler
) -> None:
    path = _stale_by_code(tmp_path)
    before = path.read_bytes()
    # A background compile of this deck holds the lock: the table must not wait for it.
    (path.parent / deck_playbooks.LOCK_FILE).write_text("1234", "utf-8")
    lines: list[str] = []

    started = time.monotonic()
    status = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards(), log=lines.append, defer=True)

    assert time.monotonic() - started < 1.0
    assert fake_compiler.calls == 0 and path.read_bytes() == before
    assert status["deferred"] == "code" and not status["compiled"] and status["state"] == "code"
    assert Path(status["folder"]) == path.parent
    assert "recompiled in the background" in lines[0]


def test_a_missing_playbook_plays_the_plain_pilot_and_a_rules_change_still_compiles_first(
    tmp_path, fake_compiler
) -> None:
    lines: list[str] = []
    missing = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards(), log=lines.append, defer=True)
    assert missing["deferred"] == "missing" and fake_compiler.calls == 0
    assert "plain pilot" in lines[0]

    ensure_deck_playbook(tmp_path, "deck-v1", "Burn", _cards())  # A batch compiles first.
    assert fake_compiler.calls == 1
    changed = _cards([{"kind": "damage", "amount": 3}])
    ruled = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", changed, defer=True)
    assert ruled["compiled"] and "deferred" not in ruled and fake_compiler.calls == 2
    fresh = ensure_deck_playbook(tmp_path, "deck-v1", "Burn", changed, defer=True)
    assert not fresh["compiled"] and "deferred" not in fresh and fake_compiler.calls == 2


def test_an_interactive_table_defers_and_asks_for_a_background_recompile(tmp_path, capsys) -> None:
    calls: list[dict[str, Any]] = []

    def ensure(_root, deck_id, _name, _cards, **kwargs):
        calls.append(kwargs)
        reason = {"d1": "code", "d2": "missing"}[deck_id]
        return {"folder": f"/books/{deck_id}", "compiled": False, "deferred": reason}

    seats = [_seat("a", playbook="v2", decks=("d1",)), _seat("b", playbook=True, decks=("d2",))]
    spec = {"interactive": True, "seats": seats}
    local_batch.prepare_playbooks(tmp_path, spec, [seats[0]["decks"][0], seats[1]["decks"][0]], ensure)

    assert all(call.get("defer") is True for call in calls)
    assert seats[0]["playbookFolders"] == ["/books/d1"]  # The stale playbook plays.
    assert seats[1]["playbookFolders"] == []  # None yet: the plain pilot plays.
    assert local_batch.playbook_selection(seats[1], "d2")["used"] is False
    markers = [json.loads(line.split(" ", 1)[1]) for line in capsys.readouterr().out.splitlines()
               if line.startswith("DEEPDECK_PLAYBOOK_PROGRESS ")]
    assert markers[-1]["recompile"] == ["d1", "d2"] and markers[-1]["compiled"] == 0
    assert "background" in markers[-1]["note"]

    # A batch (no one waiting at the table) keeps compiling first.
    calls.clear()
    local_batch.prepare_playbooks(tmp_path, {"seats": [_seat("a", playbook=True)]}, [
        {"id": "d9", "name": "D9", "cards": []}],
        lambda *_a, **kwargs: calls.append(kwargs) or {"folder": "/books/d9", "compiled": True})
    assert calls == [{"log": calls[0]["log"]}]


def test_the_learner_queues_the_recompile_the_worker_asked_for(tmp_path, monkeypatch) -> None:
    queued: list[tuple[Path, list[str]]] = []
    monkeypatch.setattr(format_pilots, "queue_compiles", lambda root, ids: queued.append((root, list(ids))))
    manager = JobManager(tmp_path)
    job = Job(id="j", kind=TABLE_KIND, label="table", argv=[])
    marker = {"state": "ready", "total": 1, "compiled": 0, "recompile": ["d1", "../bad", 3]}

    manager._consume_process_marker(job, "DEEPDECK_PLAYBOOK_PROGRESS " + json.dumps(marker))  # noqa: SLF001

    assert queued == [(manager.root, ["d1"])]
    assert job.details == {"playbook": {"state": "ready", "total": 1, "compiled": 0}}


def test_no_deck_is_ever_compiled_twice_at_once(tmp_path, monkeypatch) -> None:
    """The background queue keeps one entry per deck, and the compile lock serialises the
    worker and the background child: the second finds the playbook fresh and compiles nothing."""
    running = threading.Event()
    release = threading.Event()
    compiles: list[str] = []

    class Slow(FakeCompiler):
        def compile(self, deck_id: str, opponent: str | None, path: Path) -> Path:
            compiles.append(deck_id)
            running.set()
            release.wait(5)
            return super().compile(deck_id, opponent, path)

    monkeypatch.setattr(deck_playbooks, "PlaybookCompiler", Slow)
    first = threading.Thread(target=ensure_deck_playbook, args=(tmp_path, "deck-v1", "Burn", _cards()))
    first.start()
    assert running.wait(5)
    second = threading.Thread(target=ensure_deck_playbook, args=(tmp_path, "deck-v1", "Burn", _cards()))
    second.start()
    time.sleep(0.1)
    release.set()
    first.join(5)
    second.join(5)
    assert compiles == ["deck-v1"]

    # The Learner's background queue: the same deck asked for again while it compiles.
    queued: list[str] = []
    gate = threading.Event()

    def compile_playbook(_manager: Any, deck_id: str, _url: str) -> None:
        queued.append(deck_id)
        gate.wait(5)

    monkeypatch.setattr(format_pilots, "BACKGROUND", True)
    precompiler = PlaybookPrecompiler(SimpleNamespace(root=tmp_path / "other"), lambda: "http://127.0.0.1:8787",
                                      compile_playbook=compile_playbook, delay=0, pause=0)
    precompiler.submit(["d1"])
    precompiler.submit(["d1", "d1"])
    deadline = time.monotonic() + 5
    while not queued and time.monotonic() < deadline:
        time.sleep(0.01)
    precompiler.submit(["d1"])
    gate.set()
    while precompiler._thread is not None and time.monotonic() < deadline:  # noqa: SLF001
        time.sleep(0.01)
    assert queued == ["d1"]


def test_a_playbook_is_replaced_atomically_and_waits_for_a_reader(tmp_path, monkeypatch) -> None:
    path = tmp_path / "deck__generic.json"
    path.write_text('{"old": true}', "utf-8")
    real = sources.os.replace
    attempts: list[int] = []

    def busy_then_free(source, target):
        attempts.append(1)
        if len(attempts) < 3:  # Windows: a match is reading the playbook.
            raise PermissionError("in use")
        assert json.loads(Path(target).read_text("utf-8")) == {"old": True}
        real(source, target)

    monkeypatch.setattr(sources.os, "replace", busy_then_free)
    monkeypatch.setattr(sources.time, "sleep", lambda _s: None)
    sources._write(path, {"new": True})  # noqa: SLF001

    assert len(attempts) == 3 and json.loads(path.read_text("utf-8")) == {"new": True}
    assert [p.name for p in tmp_path.iterdir()] == ["deck__generic.json"]  # No *.json temporary.


def test_the_code_key_lists_exactly_the_modules_a_compile_imports() -> None:
    assert playbook_compiler.import_closure() == sorted(playbook_compiler.CODE_MODULES)
    names = set(playbook_compiler.CODE_MODULES)
    assert {"effect_graph/lines.py", "effect_graph/walker.py", "playbook/sources.py"} <= names
    # Code that never runs during a compile no longer makes every playbook stale.
    assert not names & {"effect_graph/petri.py", "effect_graph/search.py", "playbook/runtime.py",
                        "programmatic.py", "forge_reference.py", "strategic_graph.py", "decision_nodes.py"}


def test_an_unrelated_module_edit_keeps_the_code_key(tmp_path, monkeypatch) -> None:
    package = tmp_path / "pkg"
    for name in playbook_compiler.CODE_MODULES + ("effect_graph/petri.py",):
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        (package / name).write_text(f"# {name}\n", "utf-8")
    monkeypatch.setattr(playbook_compiler, "PACKAGE", package)

    def versions() -> tuple[str, str]:
        return playbook_compiler.effect_graph_version(), playbook_compiler.compiler_version()

    before = versions()
    (package / "effect_graph/petri.py").write_text("# changed\n", "utf-8")
    assert versions() == before
    (package / "effect_graph/lines.py").write_text("# changed, longer\n", "utf-8")
    assert versions()[0] != before[0]
    (package / "playbook/inference.py").write_text("# changed, longer\n", "utf-8")
    assert versions()[1] != before[1]


# -- named seats -------------------------------------------------------------------------------------


def _library(root: Path) -> str:
    _deck(root, "deck-v1")
    _deck(root, "deck-v2")
    return create_agent(root, {"name": "Pilot", "format": "legacy", "deckVersionIds": ["deck-v1"]})["id"]


def test_named_seats_read_only_their_agent_and_decks(tmp_path, monkeypatch) -> None:
    agent_id = _library(tmp_path)
    seats = [{"kind": "human", "deck_id": "deck-v2"},
             {"kind": "agent", "agent_id": agent_id, "deck_id": "deck-v1", "playbook": "v2"}]
    full = resolve_seats(tmp_path, seats, "legacy", 3)

    scans: list[Any] = []
    real_catalog = entity_selection.deck_catalog

    def catalog(root, game_format, only=None):
        scans.append(only)
        return real_catalog(root, game_format, only)

    def no_scan(_root):
        raise AssertionError("every agent was read")

    monkeypatch.setattr(entity_selection, "deck_catalog", catalog)
    monkeypatch.setattr(agent_studio, "list_agents", no_scan)
    fast = resolve_seats(tmp_path, seats, "legacy", 3)

    assert fast == full
    assert scans == [{"deck-v1", "deck-v2"}]


@pytest.mark.parametrize("seat", [
    {"kind": "agent", "agent_id": "AGENT", "deck_id": "deck-v2"},  # not one of its decks
    {"kind": "agent", "agent_id": "AGENT", "deck_id": "deck-gone"},  # not downloaded
    {"kind": "agent", "agent_id": "programmatic-000000000000", "deck_id": "deck-v1"},  # unknown agent
])
def test_named_seats_keep_the_same_errors(tmp_path, monkeypatch, seat) -> None:
    agent_id = _library(tmp_path)
    seats = [{"kind": "human", "deck_id": "deck-v2"}, {**seat, "agent_id": seat["agent_id"].replace("AGENT", agent_id)}]
    with pytest.raises(ValueError) as fast:
        resolve_seats(tmp_path, seats, "legacy", 3)
    monkeypatch.setattr(entity_selection, "_named", lambda _seats: None)  # Force the full scan.
    with pytest.raises(ValueError) as full:
        resolve_seats(tmp_path, seats, "legacy", 3)
    assert str(fast.value) == str(full.value)


def test_random_seats_still_scan_everything(tmp_path, monkeypatch) -> None:
    agent_id = _library(tmp_path)
    scans: list[Any] = []
    real_catalog = entity_selection.deck_catalog
    monkeypatch.setattr(entity_selection, "deck_catalog",
                        lambda root, fmt, only=None: scans.append(only) or real_catalog(root, fmt, only))
    resolved = resolve_seats(tmp_path, [{"kind": "human", "deck_id": "deck-v2"},
                                        {"kind": "agent", "agent_id": agent_id}], "legacy", 3)
    assert scans == [None] and resolved[1]["agent_id"] == agent_id
    assert resolved[1]["_deck_candidates"] == ["deck-v1"]


# -- the session marker, disk flushes and polling ------------------------------------------------------


@pytest.mark.asyncio
async def test_the_session_marker_is_printed_before_the_analytics_flag(tmp_path, monkeypatch) -> None:
    import random

    events: list[str] = []
    monkeypatch.setattr(local_batch, "note_engine_analytics", lambda *_a: events.append("analytics"))
    real_print = print

    def recording_print(*args: Any, **kwargs: Any) -> None:
        text = " ".join(str(a) for a in args)
        if text.startswith("DEEPDECK_PLAYTEST_SESSION ") and "sessionId" in text:
            events.append("session")
        real_print(*args, **kwargs)

    monkeypatch.setattr(local_batch, "print", recording_print, raising=False)
    final = {"sessionId": "s", "revision": 1,
             "state": {"status": "complete", "outcome": {"winner": "batch-seat-2"}, "players": []}}
    seats = [{"kind": "human", "agentId": "local-player", "name": "You",
              "decks": [{"id": "human", "name": "Human", "cards": []}]},
             {"kind": "agent", "agentId": "pilot", "name": "Test pilot",
              "decks": [{"id": "ai", "name": "AI", "cards": []}]}]
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8787",
                                 transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=final))) as client:
        await local_batch._one_game(  # noqa: SLF001
            client, tmp_path, "order", 1,
            {"format": "legacy", "seed": 1, "firstSeed": 1, "maxTurns": 100, "gameTimeoutSeconds": None,
             "seats": seats},
            {"pilot": SimpleNamespace(controller_id="controller")}, random.Random(1))
    assert events == ["session", "analytics"]


def test_the_analytics_flag_is_written_only_when_it_changes(tmp_path, monkeypatch) -> None:
    writes: list[Path] = []
    real = statistics_store._atomic  # noqa: SLF001
    monkeypatch.setattr(statistics_store, "_atomic", lambda path, data: writes.append(path) or real(path, data))

    statistics_store.note_engine_analytics(tmp_path, False)
    statistics_store.note_engine_analytics(tmp_path, False)
    statistics_store.note_engine_analytics(tmp_path, True)
    statistics_store.note_engine_analytics(tmp_path, True)

    assert len(writes) == 2
    assert statistics_store.storage_status(tmp_path)["engineAnalyticsDisabled"] is True


class _Worker:
    """A table worker that prints its session marker on its third log read."""

    def __init__(self, log: Path, saved: list[str], manager: JobManager, job_id: str) -> None:
        self.log, self.saved, self.manager, self.job_id = log, saved, manager, job_id
        self.pid, self.timeouts = 4242, []

    def poll(self) -> None:
        return None

    def wait(self, timeout: float) -> int | None:
        if not self.timeouts:  # The first wait: what the database held when the worker started.
            self.saved.append(json.loads(self.manager.get_persisted(self.job_id))["status"])
        self.timeouts.append(timeout)
        if len(self.timeouts) == 3:
            with self.log.open("a", encoding="utf-8") as out:
                out.write('DEEPDECK_PLAYTEST_SESSION {"sessionId": "game-session:1"}\n')
        if len(self.timeouts) == 5:
            return 0
        raise subprocess.TimeoutExpired("worker", timeout)


def test_a_table_job_is_saved_once_before_its_worker_and_read_fast_until_its_session(
    tmp_path, monkeypatch
) -> None:
    manager = JobManager(tmp_path)

    def persisted(job_id: str) -> str:
        from deepdeck_learner.database import connect

        with connect(manager.database_path) as db:
            return db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()[0]

    manager.get_persisted = persisted  # type: ignore[attr-defined]
    saves: list[str] = []
    real_write = manager._write_job  # noqa: SLF001
    monkeypatch.setattr(manager, "_write_job", lambda job: saves.append(job.status) or real_write(job))
    states: list[str] = []
    workers: list[_Worker] = []

    def popen(argv, *, stdout, **_kwargs):
        worker = _Worker(Path(stdout.name), states, manager, job.id)
        workers.append(worker)
        return worker

    monkeypatch.setattr(jobs_module.subprocess, "Popen", popen)
    monkeypatch.setattr(jobs_module, "cap_process_memory", lambda _pid: None)
    job = Job(id="table-1", kind=TABLE_KIND, label="Local legacy table", argv=["worker"])
    manager._jobs[job.id] = job  # noqa: SLF001
    manager._persist(job)  # noqa: SLF001  (as `create` does)
    manager._run(job)  # noqa: SLF001

    assert saves[:2] == ["queued", "running"]  # No save between the two: the worker starts first.
    assert states == ["running"]  # Saved as running as soon as the worker exists.
    assert workers[0].timeouts == [0.1, 0.1, 0.1, 0.5, 0.5]
    assert job.details["sessionId"] == "game-session:1" and job.status == "completed"


def test_a_saved_queued_table_is_reconciled_with_the_live_workers() -> None:
    job = {"id": "j", "kind": TABLE_KIND, "status": "queued", "logs": [],
           "argv": ["python", "-m", "deepdeck_examples.local_batch", "--spec", "D:/b/1/batch-spec.json"]}

    gone = JobManager._reconcile_persisted_job(job, [])  # noqa: SLF001
    assert gone["status"] == "stopped" and gone["finished_at"]
    alive = JobManager._reconcile_persisted_job(  # noqa: SLF001
        job, ["python -m deepdeck_examples.local_batch --spec d:/b/1/batch-spec.json"])
    assert alive["status"] == "running"
    other = {**job, "kind": "dependency.engine.start"}
    assert JobManager._reconcile_persisted_job(other, []) is other  # noqa: SLF001


# -- encoding -----------------------------------------------------------------------------------------


def test_a_worker_label_round_trips_the_middle_dot(tmp_path) -> None:
    """Workers print UTF-8 whatever the system code page, and their log is read as UTF-8."""
    manager = JobManager(tmp_path)
    environment = manager._child_environment()  # noqa: SLF001
    assert environment["PYTHONIOENCODING"] == "utf-8"
    label = "Legacy pilot · Playbook v2 — Jötun Grunt"
    log = tmp_path / "worker.log"
    with log.open("a", encoding="utf-8") as output:
        subprocess.run([sys.executable, "-c", f"print({label!r})"], stdout=output,
                       env={**environment, "PYTHONPATH": ""}, check=True)
    job = Job(id="j", kind=TABLE_KIND, label=label, argv=[])

    manager._append_process_log(job, log, 0)  # noqa: SLF001

    assert list(job.logs) == [label]
    assert job.public()["label"] == label and "Â" not in json.dumps(job.public(), ensure_ascii=False)
