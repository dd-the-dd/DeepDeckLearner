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

The first verified proof stops the others (a shared event, asked every `STOP_EVERY` nodes). One the
verification refused does not: the worker that holds its tree goes on checking it while it makes
progress (`_go_on`), and the others go on searching. When no worker verified its proof, the parent's
search takes the first one's tree (`AndOrSearch.take_tree`) and can go on from it. The result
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
per worker in `kernels`). The processes are started on the first search (or `load`) and kept until
`close`.

Time: a worker searches until an absolute deadline (wall clock), the parent's `max_seconds` from
the start of `prove`, so the time it spends before its search (loading a new net, a search of
its still running) comes out of its budget and its reply reaches the parent before the parent
stops waiting (`GRACE` later). `load` sends a new net ahead of the search, so the workers load it
while the parent prepares. A worker that still answers late is not restarted: its net is kept, the
parent asks it to stop (the shared event) and drops its late reply (each job has a number). Only a
dead worker, or one late `LATE_RESTART` searches in a row, starts the pool over. Each reply says
how long the worker waited before its search (`setupMs`) and how long it had (`budgetMs`).

`max_nodes` and the memory budget are each worker's own: the result's `nodes` is the sum over the
workers, so it may pass `max_nodes` by itself.

`prove` is `start` then `finish`. Between the two the parent is free: the subgoal planner runs there
(`net_adversary.py`), asking now and then whether the workers have `settled` the root, and `drop`s
their search when it finds a line first.
"""

from __future__ import annotations

import contextlib
import copy
import multiprocessing
import os
import pickle
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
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
    LoopBudget,
    Node,
    default_memory_mb,
)
from .petri import PetriNet
from .search import Step
from .shared_table import SLOTS, SharedTable

MODES = ("split", "portfolio")
GRACE = 30.0
"""Seconds the parent waits beyond the budget for a worker's answer (the worker's own deadline is
the budget's end, so this covers copying its proof out)."""
DROP_WAIT = 5.0
"""Seconds `ParallelProver.drop` waits for the workers to end a search nobody wants any more."""
LATE_RESTART = 3
"""Searches in a row a worker may answer late before the pool is started over."""
GOES_ON = ("passes", "replies", "workerLeaf")
"""Why a proof was refused (`AndOrSearch._refine`) when another round of its check may go further."""
GO_ON_MIN = 0.2
"""Seconds of budget another round needs."""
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
                     node.some_blocks, node.imported, node.source,
                     [(tuple((s.transition, s.times) for s in steps), tuple((s.transition, s.times) for s in passes))
                      for steps, passes in node.covered or []], node.covered_count))
    return rows, imports


def _decoded(rows: list[tuple[Any, ...]]) -> Node:
    nodes = [Node(marking, mine, blocks_ok=blocks_ok, after=after, pn=pn, dn=dn, evaluated=evaluated, h_me=h_me,
                  terminal=terminal, some_blocks=some_blocks, imported=imported, source=source)
             for marking, mine, blocks_ok, after, pn, dn, evaluated, h_me, terminal, _, _, some_blocks, imported,
             source, _, _ in rows]
    for node, row in zip(nodes, rows, strict=True):
        if row[14]:
            node.covered = [(tuple(Step(t, n) for t, n in steps), tuple(Step(t, n) for t, n in passes))
                            for steps, passes in row[14]]
        node.covered_count = row[15]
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


def _go_on(search: AndOrSearch, job: Mapping[str, Any], result: AdversarialResult, until: float) -> AdversarialResult:
    """While the verification refused the proof for a limit a new round lifts (`GOES_ON`) and each round
    makes progress, check it on from its own tree up to `until` (`time.perf_counter`). The last round's
    result, with the counts of all of them."""
    while result.status == PROVEN and result.verified is False and result.verify.get("refused") in GOES_ON:
        left = until - time.perf_counter()
        if left <= GO_ON_MIN or (search.stop is not None and search.stop()):
            break
        again = search.prove(job["marking"], max_nodes=job["max_nodes"], max_seconds=left, horizon=job["horizon"],
                             resume=True)
        progress = again.nodes > 0 or any(int(again.verify.get(k, 0)) for k in ("added", "opened", "moved", "walked"))
        again.nodes += result.nodes
        again.evaluations += result.evaluations
        again.seconds += result.seconds
        for key, n in result.verify.items():
            if key != "walkCapped" and isinstance(n, int | float):
                again.verify[key] = again.verify.get(key, 0) + n
        for source, n in result.disproofs.items():
            again.disproofs[source] = again.disproofs.get(source, 0) + n
        result = again
        if not progress:
            break
    return result


def _worker(conn: Connection, stop: Any, kernel: bool, table: tuple[str, int, int] | None = None) -> None:
    """A worker's loop: ("net", blob, player, delay) loads a net (after `delay` seconds: a test's
    slow load); ("prove", job) searches until the job's wall-clock deadline; ("subtree", key)
    sends the proof below a position its last search proved (or None); None ends."""
    from . import netkernel

    netkernel.ENABLED = kernel
    search: AndOrSearch | None = None
    loaded_ms = 0.0
    shared = None if table is None else SharedTable(table[0], table[1], worker=table[2])
    conn.send(("ready", netkernel.available(), hash(_PROBE)))
    while True:
        message = conn.recv()
        if message is None:
            if shared is not None:
                shared.close()
            return
        if message[0] == "net":
            began = time.time()
            if len(message) > 3 and message[3]:
                time.sleep(float(message[3]))
            search = AndOrSearch(pickle.loads(message[1]), message[2])
            loaded_ms = 1000 * (time.time() - began)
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
        # loop acceleration as the parent's search has it (its follower's Engine budget)
        search.accelerate = bool(job.get("accelerate", search.accelerate))
        search.loop_k_max = int(job.get("loop_k_max", search.loop_k_max))
        loops = job.get("loop_budget")
        search.loop_budget = loops if isinstance(loops, LoopBudget) else None
        # the block answers as the parent's search has them (a block's value stays the marking's
        # own: an evaluator is not sent)
        search.block_order = str(job.get("block_order", search.block_order))
        search.attack_order = str(job.get("attack_order", search.attack_order))
        search.reply_order = str(job.get("reply_order", search.reply_order))
        search.proof_gate = int(job.get("proof_gate", search.proof_gate))
        now = time.time()
        # the wait since the parent sent the job (a net loading, a late search before it) is
        # spent: the search gets what is left until the job's deadline
        waited = max(0.0, now - float(job.get("sent", now)))
        timing: dict[str, Any] = {"job": job.get("job"), "setupMs": round(1000 * waited, 1),
                                  "loadMs": round(loaded_ms, 1)}
        budget = max(0.0, job["deadline"] - now) if job.get("deadline") is not None else job["max_seconds"]
        timing["budgetMs"] = round(1000 * budget, 1)
        loaded_ms = 0.0
        until = time.perf_counter() + budget
        # one share of the job's budget for the walk through block declarations, over every round
        search.walk_budget, search.walk_spent = search.verify_walk_share * budget, 0.0
        try:
            result = search.prove(job["marking"], max_nodes=job["max_nodes"], max_seconds=budget,
                                  horizon=job["horizon"])
            result = _go_on(search, job, result, until)
            root = result.root
            tree, imports = _encode(root) if root is not None and root.proven else (None, [])
        except MemoryError:  # outside the search's own guard (the copy of a proof): this worker gives up
            search._table, search._tree = {}, None
            search.clear_caches()
            conn.send(("done", {"status": "budget", "nodes": search.expanded, "evaluations": 0, "seconds": 0.0,
                                "tree": None, "imports": [], "memory": True, "shared": None, **timing}))
            continue
        if tree is not None and result.verified is not False:
            stop.set()
        conn.send(("done", {"status": result.status, "nodes": result.nodes, "evaluations": result.evaluations,
                            "seconds": result.seconds, "tree": tree, "imports": imports,
                            "memory": search.memory_stopped,
                            "shared": None if search.shared is None else search.shared.stats(),
                            "verified": result.verified, "verify": result.verify,
                            "disproofs": result.disproofs, **timing}))


@dataclass
class _Running:
    """A search the workers were given (`ParallelProver.start`), and what they answered so far."""

    search: AndOrSearch
    settled: Mapping[str, float]
    started: float
    deadline: float
    """When the parent stops waiting (`time.perf_counter`)."""
    horizon: bool = True
    replies: dict[int, dict[str, Any]] = field(default_factory=dict)
    gone: set[int] = field(default_factory=set)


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
        """Per worker: the last search's status, nodes, evaluations and seconds, its wait before
        the search (`setupMs`, of which `loadMs` loading a net) and its search's `budgetMs`
        ("lost": no answer before the deadline)."""
        self.load_delay = 0.0
        """Seconds each worker sleeps before it loads a net (tests: a slow load)."""
        self._job = 0
        self._running: _Running | None = None
        self._late: list[int] = []
        """Per worker: the searches in a row it answered late (`LATE_RESTART`)."""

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
        self._late = [0] * len(self._conns)
        self.kernels = [bool(r[1]) for r in ready]
        if len({r[2] for r in ready}) > 1:  # the workers hash keys differently: no shared table
            self.share = False

    def _send_net(self, net: PetriNet, player: str) -> None:
        clone = copy.copy(net)
        clone.kernel = None  # each worker builds its own
        blob = pickle.dumps(clone, protocol=pickle.HIGHEST_PROTOCOL)
        for conn in self._conns:
            conn.send(("net", blob, player, self.load_delay))
        self._net = net

    def load(self, net: PetriNet, player: str) -> None:
        """Start the workers if they are not, and send them `net` if they do not hold it: they
        load it now, before a search on it (`prove` sends it otherwise, on the search's clock)."""
        if not self._processes:
            self._start()
        if self._net is not net:
            self._send_net(net, player)

    def prove(self, search: AndOrSearch, marking: Mapping[str, float], *, max_nodes: int = 300,
              max_seconds: float = 0.5, horizon: bool = True) -> AdversarialResult:
        self.start(search, marking, max_nodes=max_nodes, max_seconds=max_seconds, horizon=horizon)
        return self.finish()

    def start(self, search: AndOrSearch, marking: Mapping[str, float], *, max_nodes: int = 300,
              max_seconds: float = 0.5, horizon: bool = True, beside: int = 0) -> None:
        """Give the workers the search and return at once: `finish` waits for its result, `drop` ends
        it. `beside`: the searches this process runs meanwhile, which take their part of the memory."""
        started = time.perf_counter()
        self.load(search.net, search.player)
        self._stop.clear()
        self._generation += 1
        self._job += 1
        generation = self._generation if self.share and self._table is not None else None
        settled = search.net.settle(marking)
        # the workers' deadline, on the wall clock (shared by the processes): the budget's end
        # from this call's start, whatever they do first (a net to load, a late search to end)
        end = time.time() + (started + max_seconds - time.perf_counter())
        for k, conn in enumerate(self._conns):
            holdings = search.holdings
            job = {"banned": sorted(search.my_moves.banned),
                   "holdings": None if holdings is None else (dict(holdings.copies), holdings.unseen, holdings.hand),
                   "card_value": search.card_value, "marking": dict(marking), "max_nodes": max_nodes,
                   "max_seconds": max_seconds, "deadline": end, "sent": time.time(), "job": self._job,
                   "horizon": horizon,
                   "part": (k, self.workers) if self.mode == "split" else None,
                   "shuffle": k if self.mode == "portfolio" and k > 0 else None, "generation": generation,
                   "memory_mb": self.memory_mb or default_memory_mb(self.workers + beside),
                   "accelerate": search.accelerate, "loop_k_max": search.loop_k_max,
                   "loop_budget": search.loop_budget,  # a frozen dataclass: pickled whole
                   "block_order": search.block_order, "attack_order": search.attack_order,
                   "reply_order": search.reply_order, "proof_gate": search.proof_gate}
            conn.send(("prove", job))
        self._running = _Running(search, settled, started, started + max_seconds + GRACE, horizon)

    def _receive(self, timeout: float) -> bool:
        """Take the answers that came, waiting up to `timeout` for one; False when none did."""
        run = self._running
        assert run is not None
        ready = wait([c for i, c in enumerate(self._conns) if i not in run.replies and i not in run.gone],
                     timeout=max(0.0, timeout))
        for ready_conn in ready:
            i = next(k for k, c in enumerate(self._conns) if c is ready_conn)
            try:
                message = self._conns[i].recv()
            except (EOFError, OSError):
                run.gone.add(i)  # a worker that died: the pool starts over (`_keep_or_restart`)
                continue
            if message[0] == "done" and message[1].get("job") == self._job:
                run.replies[i] = message[1]
            # else: a reply to an earlier search that came late (or a subtree asked for then)
        return bool(ready)

    def over(self) -> bool:
        """Every worker has answered the search started (or is gone). Never waits."""
        run = self._running
        if run is None:
            return True
        if len(run.replies) + len(run.gone) < len(self._conns):
            self._receive(0.0)
        return len(run.replies) + len(run.gone) >= len(self._conns)

    def settled(self) -> bool:
        """The search started has its answer: a verified proof, or a disproof that is one. Never waits."""
        self.over()
        run = self._running
        if run is None:
            return False
        if any(r.get("tree") is not None and r.get("verified") is True for r in run.replies.values()):
            return True
        return self.verdict([run.replies.get(i, {}).get("status") for i in range(self.workers)], False) == DISPROVEN

    def _collect(self, until: float) -> _Running:
        """Wait for the workers' answers up to `until`: what came. No search is running any more."""
        run = self._running
        assert run is not None, "no search was started"
        while not self.over() and self._receive(until - time.perf_counter()):
            pass
        self._running = None
        return run

    def _close_search(self, run: _Running) -> None:
        self.last = [run.replies.get(i, {"status": "lost"}) for i in range(self.workers)]
        if len(run.replies) < len(self._conns):
            self._stop.set()  # the late ones end their search; their reply is dropped next time
            self._keep_or_restart(set(run.replies), run.gone)
        else:
            self._late = [0] * len(self._conns)

    def drop(self, within: float = DROP_WAIT) -> None:
        """End the search started, its result not wanted: the workers stop, and their answers are
        awaited `within` seconds so that the next search finds them free."""
        if self._running is None:
            return
        self._stop.set()
        self._close_search(self._collect(time.perf_counter() + within))

    def finish(self) -> AdversarialResult:
        """The result of the search started, once every worker answered (or is late)."""
        assert self._running is not None, "no search was started"
        run = self._collect(self._running.deadline)
        search, settled, started, replies = run.search, run.settled, run.started, run.replies
        proofs = [replies[i] for i in sorted(replies) if replies[i].get("tree") is not None]
        winner = next((r for r in proofs if r.get("verified") and not r.get("imports")),
                      proofs[0] if proofs else None)
        self.grafted = 0
        if winner is not None and winner.get("imports"):
            self.grafted = self._graft(winner["tree"], winner["imports"], set(replies))
        self._close_search(run)
        statuses = [r.get("status") for r in self.last]
        proving = winner
        rows = None if proving is None else proving["tree"]
        tree = None if rows is None else _decoded(rows)
        status = self.verdict(statuses, tree is not None)
        result = AdversarialResult("pns", status, root=tree, nodes=sum(int(r.get("nodes", 0)) for r in self.last),
                                   evaluations=sum(int(r.get("evaluations", 0)) for r in self.last),
                                   seconds=time.perf_counter() - started)
        for reply in self.last:
            for source, n in (reply.get("disproofs") or {}).items():
                result.disproofs[source] = result.disproofs.get(source, 0) + int(n)
        if tree is not None and proving is not None:
            result.verified, result.verify = proving.get("verified"), proving.get("verify") or {}
            if result.verified and (proving.get("imports") or not search.sound(tree)):
                # another worker's proof below a leaf left closed (grafted or not), or a node
                # that answered some blocks only: never reported as checked against every reply
                result.verified = False
                result.verify = {**result.verify, "refused": "workerLeaf" if proving.get("imports") else "someBlocks"}
            if result.verified is False:
                search.take_tree(tree, run.horizon)  # the check can go on here, not from an empty tree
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

    def _keep_or_restart(self, answered: set[int], gone: set[int]) -> None:
        """After a search some workers did not answer in time: keep the pool (each late worker
        still holds its net and ends its search at its deadline), unless one of them is dead or
        was late `LATE_RESTART` searches in a row: then start over on the next search."""
        if len(self._late) != len(self._conns):
            self._late = [0] * len(self._conns)
        for i in range(len(self._conns)):
            self._late[i] = 0 if i in answered else self._late[i] + 1
        dead = bool(gone) or any(i not in answered and i < len(self._processes) and not self._processes[i].is_alive()
                   for i in range(len(self._conns)))
        if dead or max(self._late, default=0) >= LATE_RESTART:
            self.close()

    def close(self) -> None:
        for conn in self._conns:
            with contextlib.suppress(OSError, ValueError):
                conn.send(None)
        for process in self._processes:
            process.join(timeout=2)
            if process.is_alive():
                process.terminate()
        self._processes, self._conns, self._net, self._running = [], [], None, None
        if self._table is not None:
            self._table.close()
            self._table = None
