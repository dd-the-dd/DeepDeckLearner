"""The proof search on several processes: a root split or a portfolio, the first proof wins.

`ParallelProver(workers, mode).prove(search, marking, ...)` runs `AndOrSearch.prove` in `workers`
processes at once, each on its own copy of the net (sent once per net, kept by the worker) and
with the search's settings (banned moves, holdings, the value of a card):

- `split`: worker k keeps the root's children k, k + n, k + 2n, ... (`AndOrSearch.root_part`). A
  proof of a share is a proof of the root (one move of mine that wins against every answer); the
  root is disproven only when every share is (without proof, `UNPROVEN`, when one share's disproof
  rests on a cycle cut).
- `portfolio`: every worker searches the whole tree, worker 0 in the usual order, the others with
  each node's children shuffled by their own seed (`AndOrSearch.shuffle`). Any proof or disproof
  is the root's.

The first proof stops the others (a shared event, asked every `STOP_EVERY` nodes). The result
holds the winner's proof tree (my proven move at each of my nodes, every answer at the
opponent's), copied out of the worker, so a line can be followed in the parent.

With `share` (the default; `DEEPDECK_SHARE_TABLE=0` turns it off), the workers share one table of
solved positions (`shared_table.SharedTable`, in shared memory): a position one worker proves or
disproves is a solved leaf for the others (`AndOrSearch.shared`). Only final results go there,
with the approximation flags of their proof. The winner's verification (`AndOrSearch.verify`)
opens such a leaf: it expands it, takes its children from the table, and checks every reply
below it as in the rest of the proof. A verified proof therefore has no imported leaf left. A proof
the verification could not finish (deadline, node or memory budget) may still end at one: the
parent asks the worker that found it for its proof subtree and grafts it in (`_graft`), so the
line is whole; a leaf it cannot graft keeps its flags (`Node.imported`). That proof stays
unverified: a grafted subtree is the other worker's proof, never checked against every reply.
The parent reports a proof verified only when its worker verified it, no imported leaf is left
in it, and it answers every block (`AndOrSearch.sound`). When several workers return a proof, a
verified one wins.

Each worker imports the package as the parent does: the mypyc modules when built, and the net
kernel when `netkernel.ENABLED` (the parent's flag is passed on; `netkernel.available()` is reported
per worker in `kernels`). The processes are started on the first search and kept until `close`.
"""

from __future__ import annotations

import contextlib
import copy
import multiprocessing
import os
import pickle
import time
from collections.abc import Mapping
from multiprocessing.connection import Connection, wait
from typing import Any

from .adversarial import (
    BUDGET,
    DISPROVEN,
    PROVEN,
    UNPROVEN,
    AdversarialResult,
    AndOrSearch,
    Holdings,
    Node,
    default_memory_mb,
)
from .petri import PetriNet
from .search import Step
from .shared_table import SLOTS, SharedTable

MODES = ("split", "portfolio")
GRACE = 30.0
"""Seconds a worker gets beyond the budget to answer (it checks the clock every node)."""
GRAFT_CAP = 200000
"""Rows a proof tree may reach by grafting other workers' subtrees."""
HASH_SEED = "0"
"""`PYTHONHASHSEED` of the workers when the parent has none: one salt, so one key hashes alike in each."""
_PROBE = "deepdeck shared table"


def proof_tree(root: Node) -> Node:
    """A copy of the proof below a proven `root`: my proven move at each of my nodes, every
    answer at the opponent's (and every outcome of a chance node). Its nodes have no parents."""
    return _decoded(_encoded(root))


def _encoded(root: Node) -> list[tuple[Any, ...]]:
    """The proof below `root` in plain values (a compiled class may not unpickle): one row per
    node, the root first, each child as (its steps as (transition, times) pairs, its row)."""
    return _encode(root)[0]


def _encode(root: Node) -> tuple[list[tuple[Any, ...]], list[tuple[int, Any, int]]]:
    """`_encoded`, and its imported leaves (another worker's proof): (row, key, worker) each."""
    rows: list[tuple[Any, ...]] = []
    imports: list[tuple[int, Any, int]] = []
    index: dict[int, int] = {}
    order = [root]
    index[id(root)] = 0
    while len(rows) < len(order):
        node = order[len(rows)]
        kept: list[tuple[tuple[Step, ...], Node]] = []
        if node.children is not None and node.terminal is None:
            if node.mine:
                pick = AndOrSearch.proven_move(node)
                kept = [pick] if pick is not None else []
            else:
                kept = list(node.children)
        children = []
        for steps, child in kept:
            if id(child) not in index:
                index[id(child)] = len(order)
                order.append(child)
            children.append((tuple((s.transition, s.times) for s in steps), index[id(child)]))
        if node.imported >= 0 and node.children is None:
            imports.append((len(rows), node.hkey, node.source))  # its `shared_key`, set as it was imported
        rows.append((dict(node.marking), node.mine, node.blocks_ok, node.after, node.pn, node.dn, node.evaluated,
                     node.h_me, node.terminal, node.outcomes is not None,
                     children if node.children is not None and node.terminal is None else None,
                     node.some_blocks, node.imported, node.source))
    return rows, imports


def _decoded(rows: list[tuple[Any, ...]]) -> Node:
    nodes = [Node(marking, mine, blocks_ok=blocks_ok, after=after, pn=pn, dn=dn, evaluated=evaluated, h_me=h_me,
                  terminal=terminal, some_blocks=some_blocks, imported=imported, source=source)
             for marking, mine, blocks_ok, after, pn, dn, evaluated, h_me, terminal, _, _, some_blocks, imported,
             source in rows]
    for node, row in zip(nodes, rows, strict=True):
        children = row[10]
        if children is not None:
            node.children = [(tuple(Step(t, n) for t, n in steps), nodes[i]) for steps, i in children]
            if row[9]:
                node.outcomes = node.children
    return nodes[0]


def _remapped(row: tuple[Any, ...], at: Any) -> tuple[Any, ...]:
    children = row[10]
    if children is None:
        return row
    return (*row[:10], [(steps, at(i)) for steps, i in children], *row[11:])


def _worker(conn: Connection, stop: Any, kernel: bool, table: tuple[str, int, int] | None = None) -> None:
    """A worker's loop: ("net", blob, player) loads a net; ("prove", job) searches; ("subtree",
    key) sends the proof below a position its last search proved (or None); None ends."""
    from . import netkernel

    netkernel.ENABLED = kernel
    search: AndOrSearch | None = None
    shared = None if table is None else SharedTable(table[0], table[1], worker=table[2])
    conn.send(("ready", netkernel.available(), hash(_PROBE)))
    while True:
        message = conn.recv()
        if message is None:
            if shared is not None:
                shared.close()
            return
        if message[0] == "net":
            search = AndOrSearch(pickle.loads(message[1]), message[2])
            continue
        if message[0] == "subtree":
            known = None if search is None else getattr(search, "_table", {}).get(message[1])
            ok = known is not None and known.proven and known.imported < 0
            conn.send(("subtree", _encode(known) if known is not None and ok else None))
            continue
        job = message[1]
        assert search is not None
        search.my_moves.banned = set(job["banned"])
        search.all_my_moves.banned = set(job["banned"])
        search.holdings = None if job["holdings"] is None else Holdings(*job["holdings"])
        search.card_value = job["card_value"]
        search.root_part = job["part"]
        search.shuffle = job["shuffle"]
        search.stop = stop.is_set
        search.shared = shared if job.get("generation") is not None else None
        if search.shared is not None:
            search.shared.generation = job["generation"]
            search.shared.reset_stats()
        search.memory_mb = job.get("memory_mb")
        try:
            result = search.prove(job["marking"], max_nodes=job["max_nodes"], max_seconds=job["max_seconds"],
                                  horizon=job["horizon"])
            root = result.root
            tree, imports = _encode(root) if root is not None and root.proven else (None, [])
        except MemoryError:  # outside the search's own guard (the copy of a proof): this worker gives up
            search._table, search._tree = {}, None
            search.clear_caches()
            conn.send(("done", {"status": "budget", "nodes": search.expanded, "evaluations": 0, "seconds": 0.0,
                                "tree": None, "imports": [], "memory": True, "shared": None}))
            continue
        if tree is not None:
            stop.set()
        conn.send(("done", {"status": result.status, "nodes": result.nodes, "evaluations": result.evaluations,
                            "seconds": result.seconds, "tree": tree, "imports": imports,
                            "memory": search.memory_stopped,
                            "shared": None if search.shared is None else search.shared.stats(),
                            "verified": result.verified, "verify": result.verify}))


class ParallelProver:
    """`AndOrSearch.prove` on `workers` processes (see the module docstring)."""

    def __init__(self, workers: int = 2, mode: str = "split", *, share: bool | None = None,
                 slots: int = SLOTS, memory_mb: float | None = None) -> None:
        if workers < 2:
            raise ValueError("a parallel search needs at least 2 workers")
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        self.workers = workers
        self.mode = mode
        self.share = os.environ.get("DEEPDECK_SHARE_TABLE", "1") != "0" if share is None else share
        """Whether the workers share a table of solved positions (see the module docstring)."""
        self.slots = slots
        self.memory_mb = memory_mb
        """Each worker's memory budget in MiB (None: `default_memory_mb(workers)`, a share of the
        machine): a worker that reaches it stops with "budget" (`AndOrSearch.memory_mb`)."""
        self._table: SharedTable | None = None
        self._generation = 0
        self.grafted = 0
        """Subtrees of other workers grafted into the last result's proof tree."""
        self._context = multiprocessing.get_context("spawn")
        self._stop = self._context.Event()
        self._processes: list[Any] = []
        self._conns: list[Any] = []
        self._net: PetriNet | None = None
        self.kernels: list[bool] = []
        """Per worker: whether the compiled net kernel could be loaded there."""
        self.last: list[dict[str, Any]] = []
        """Per worker: the last search's status, nodes, evaluations and seconds."""

    def _start(self) -> None:
        from . import netkernel

        if self.share and self._table is None:
            self._table = SharedTable(slots=self.slots)
        seed = os.environ.get("PYTHONHASHSEED")
        if self._table is not None and (seed is None or not seed.isdigit()):
            os.environ["PYTHONHASHSEED"] = HASH_SEED  # one salt for every worker's string hashes
        try:
            for k in range(self.workers):
                mine, theirs = self._context.Pipe()
                table = None if self._table is None else (self._table.name, self.slots, k)
                process = self._context.Process(target=_worker, args=(theirs, self._stop, netkernel.ENABLED, table),
                                                daemon=True)
                process.start()
                self._processes.append(process)
                self._conns.append(mine)
        finally:
            if seed is None:
                os.environ.pop("PYTHONHASHSEED", None)
            else:
                os.environ["PYTHONHASHSEED"] = seed
        ready = [conn.recv() for conn in self._conns]
        self.kernels = [bool(r[1]) for r in ready]
        if len({r[2] for r in ready}) > 1:  # the workers hash keys differently: no shared table
            self.share = False

    def _send_net(self, net: PetriNet, player: str) -> None:
        clone = copy.copy(net)
        clone.kernel = None  # each worker builds its own
        blob = pickle.dumps(clone, protocol=pickle.HIGHEST_PROTOCOL)
        for conn in self._conns:
            conn.send(("net", blob, player))
        self._net = net

    def prove(self, search: AndOrSearch, marking: Mapping[str, float], *, max_nodes: int = 300,
              max_seconds: float = 0.5, horizon: bool = True) -> AdversarialResult:
        started = time.perf_counter()
        if not self._processes:
            self._start()
        if self._net is not search.net:
            self._send_net(search.net, search.player)
        self._stop.clear()
        self._generation += 1
        generation = self._generation if self.share and self._table is not None else None
        settled = search.net.settle(marking)
        for k, conn in enumerate(self._conns):
            holdings = search.holdings
            job = {"banned": sorted(search.my_moves.banned),
                   "holdings": None if holdings is None else (dict(holdings.copies), holdings.unseen, holdings.hand),
                   "card_value": search.card_value, "marking": dict(marking), "max_nodes": max_nodes,
                   "max_seconds": max_seconds, "horizon": horizon,
                   "part": (k, self.workers) if self.mode == "split" else None,
                   "shuffle": k if self.mode == "portfolio" and k > 0 else None, "generation": generation,
                   "memory_mb": self.memory_mb or default_memory_mb(self.workers)}
            conn.send(("prove", job))
        replies: dict[int, dict[str, Any]] = {}
        deadline = started + max_seconds + GRACE
        while len(replies) < len(self._conns):
            left = deadline - time.perf_counter()
            ready = wait([c for i, c in enumerate(self._conns) if i not in replies], timeout=max(0.0, left))
            if not ready:
                break
            for ready_conn in ready:
                i = self._conns.index(ready_conn)
                replies[i] = self._conns[i].recv()[1]
        proofs = [replies[i] for i in sorted(replies) if replies[i].get("tree") is not None]
        winner = next((r for r in proofs if r.get("verified") and not r.get("imports")),
                      proofs[0] if proofs else None)
        self.grafted = 0
        if winner is not None and winner.get("imports"):
            self.grafted = self._graft(winner["tree"], winner["imports"], set(replies))
        if len(replies) < len(self._conns):  # a worker that does not answer: start over next time
            self.close()
        self.last = [replies.get(i, {"status": "lost"}) for i in range(self.workers)]
        statuses = [r.get("status") for r in self.last]
        proving = winner
        rows = None if proving is None else proving["tree"]
        tree = None if rows is None else _decoded(rows)
        status = self.verdict(statuses, tree is not None)
        result = AdversarialResult("pns", status, root=tree, nodes=sum(int(r.get("nodes", 0)) for r in self.last),
                                   evaluations=sum(int(r.get("evaluations", 0)) for r in self.last),
                                   seconds=time.perf_counter() - started)
        if tree is not None and proving is not None:
            result.verified, result.verify = proving.get("verified"), proving.get("verify") or {}
            if result.verified and (proving.get("imports") or not search.sound(tree)):
                # another worker's proof below a leaf left closed (grafted or not), or a node
                # that answered some blocks only: never reported as checked against every reply
                result.verified = False
            result.line, result.responses = search.proof_line(tree)
            result.landmarks = sorted(search.landmarks_at(settled).places)
        return result

    def _graft(self, rows: list[tuple[Any, ...]], imports: list[tuple[int, Any, int]], answered: set[int]) -> int:
        """Put in place of each imported leaf of `rows` the proof subtree of the worker that found
        it (asked in turn; its own imported leaves too). A leaf whose worker no longer holds a
        proof for it, or holds another position, stays a leaf with its flags. Returns the grafts."""
        pending = list(imports)
        grafted = 0
        while pending and len(rows) < GRAFT_CAP:
            index, key, worker = pending.pop()
            if worker not in answered or worker >= len(self._conns):
                continue
            conn = self._conns[worker]
            conn.send(("subtree", key))
            if not conn.poll(GRACE):
                answered.discard(worker)
                continue
            sub = conn.recv()[1]
            if sub is None:
                continue
            sub_rows, sub_imports = sub
            if sub_rows[0][0] != rows[index][0] or sub_rows[0][1] != rows[index][1]:
                continue  # a hash collision in the table: not the same position
            offset = len(rows) - 1

            def at(i: int, index: int = index, offset: int = offset) -> int:
                return index if i == 0 else offset + i

            remapped = [_remapped(row, at) for row in sub_rows]
            rows[index] = remapped[0]
            rows.extend(remapped[1:])
            pending += [(at(i), k, w) for i, k, w in sub_imports]
            grafted += 1
        return grafted

    def verdict(self, statuses: list[Any], proven: bool) -> str:
        """The root's status from the workers' (`AndOrSearch.verdict`). A split's root is
        disproven when every share is: with proof when every share's disproof is one, else
        `UNPROVEN` (a share rests on a cycle cut). A portfolio's root takes any worker's disproof
        (each searched the whole tree), with proof first."""
        if proven:
            return PROVEN
        if self.mode == "portfolio":
            if DISPROVEN in statuses:
                return DISPROVEN
            return UNPROVEN if UNPROVEN in statuses else BUDGET
        if statuses and all(s in (DISPROVEN, UNPROVEN) for s in statuses):
            return UNPROVEN if UNPROVEN in statuses else DISPROVEN
        return BUDGET

    def close(self) -> None:
        for conn in self._conns:
            with contextlib.suppress(OSError, ValueError):
                conn.send(None)
        for process in self._processes:
            process.join(timeout=2)
            if process.is_alive():
                process.terminate()
        self._processes, self._conns, self._net = [], [], None
        if self._table is not None:
            self._table.close()
            self._table = None
