"""The integer net: the Petri net's inner loops in a compiled kernel (`_netkernel.pyx`), behind a flag.

Built once per net from the net's own structures (nothing is forked): places become int indices,
weights (`Lin`, `Unless`, `Least`) one flat program, transitions CSR arrays of (place, weight) arcs,
guards, resets, transfers and the generic part of a cost. A marking stays a dict for the search; a
kernel call loads it into a dense scratch array, works on ints and writes a dict back. The results are
the Python code's own (same float operations in the same order, same dict key order).

- `PetriNet.enabled` / `fire` / `settle` / `enabled_transitions` go through `net.kernel`;
- `Relaxation.evaluate` goes through `relaxation.kernel` (built from the relaxation's compiled arcs,
  anchors and aliveness conditions).

Off by default: `DEEPDECK_NET_KERNEL=1` (or `netkernel.ENABLED = True` before the nets are built)
turns it on. Without the compiled extension (`scripts/build_netkernel.py`, needs Cython and a C++
compiler) the Python code runs, after one warning. A net the kernel cannot express (an unknown weight
type, a guard operator) stays on the Python path.
"""

from __future__ import annotations

import os
import time
import warnings
from collections.abc import Mapping
from typing import Any

from .petri import COLORS, Expr, Least, Lin, PetriNet, Unless

try:  # the compiled kernel is optional
    from . import _netkernel  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - depends on the build
    _netkernel = None

ENABLED = os.environ.get("DEEPDECK_NET_KERNEL", "").strip().lower() not in {"", "0", "false", "off", "no"}
"""The flag: off unless `DEEPDECK_NET_KERNEL` is set."""
_warned = False


class Unsupported(Exception):
    """The net holds something the integer net does not express: the Python code handles it."""


def available() -> bool:
    return _netkernel is not None


def _wanted() -> bool:
    global _warned
    if not ENABLED:
        return False
    if _netkernel is None:
        if not _warned:
            warnings.warn("DEEPDECK_NET_KERNEL is set but the net kernel is not built "
                          "(python scripts/build_netkernel.py): the Python code runs", stacklevel=3)
            _warned = True
        return False
    return True


class _Program:
    """Places and weights as ints, shared by a net's kernel and its relaxations' kernels."""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.index: dict[str, int] = {}
        self.memo: dict[Any, int] = {}
        self.ex: dict[str, list[Any]] = {k: [] for k in ("kind", "t0", "t1", "a", "b", "const", "floor",
                                                         "coef", "place", "harm")}

    def place(self, name: str) -> int:
        i = self.index.get(name)
        if i is None:
            i = self.index[name] = len(self.names)
            self.names.append(name)
        return i

    def expr(self, e: Any) -> int:
        try:
            found = self.memo.get(e)
        except TypeError as error:  # an unhashable weight
            raise Unsupported(repr(e)) from error
        if found is not None:
            return found
        ex = self.ex
        kind = type(e)
        if kind is Lin:
            t0 = len(ex["coef"])
            for coef, place, harmful in e.terms:
                ex["coef"].append(float(coef))
                ex["place"].append(self.place(place))
                ex["harm"].append(1 if harmful else 0)
            node = (0, t0, len(ex["coef"]), -1, -1, float(e.const), float(e.floor))
        elif kind is Unless:
            node = (1, 0, 0, self.place(e.place), self.expr(e.inner), 0.0, 0.0)
        elif kind is Least:
            node = (2, 0, 0, self.expr(e.a), self.expr(e.b), 0.0, 0.0)
        else:
            raise Unsupported(f"weight {kind.__name__}")
        i = len(ex["kind"])
        for key, value in zip(("kind", "t0", "t1", "a", "b", "const", "floor"), node, strict=True):
            ex[key].append(value)
        self.memo[e] = i
        return i

    def known(self, e: Expr) -> int:
        try:
            return self.memo[e]
        except (KeyError, TypeError) as error:
            raise Unsupported(repr(e)) from error


def _settle_anchor(t: Any) -> str | None:
    """The place an urgent transition needs a token from (`PetriNet.settle`'s index)."""
    needs = [p for p, w in [*t.inputs, *t.reads] if (w.constant() or 0.0) > 0]
    needs.sort(key=lambda p: p.startswith(("phase:", "Alive:", "window:")))
    return needs[0] if needs else None


def _csr(groups: dict[int, list[int]], size: int) -> tuple[list[int], list[int]]:
    head, items = [0], []
    for i in range(size):
        items += groups.get(i, [])
        head.append(len(items))
    return head, items


def build_net_kernel(net: PetriNet) -> Any:
    """The `NetKernel` of `net` (raises `Unsupported`)."""
    prog = _Program()
    for place in net.places:
        prog.place(place)
    tobjs = list(net.transitions.values())
    arcs: dict[str, list[Any]] = {k: [] for k in (
        "in0", "rd0", "ou0", "gd0", "rs0", "tr0", "in_place", "in_expr", "rd_place", "rd_expr", "ou_place",
        "ou_expr", "gd_place", "gd_op", "gd_expr", "rs_place", "tr_src", "tr_dst", "gen_side", "gen_expr",
        "side_pool", "side_col", "maxf", "fired_place", "urgent", "in_dup", "in_twice", "u_list", "u_prio", "always")}
    sides: dict[str, int] = {}
    for t in tobjs:
        for key, place_key, expr_key, items in (("in0", "in_place", "in_expr", t.inputs),
                                                ("rd0", "rd_place", "rd_expr", t.reads),
                                                ("ou0", "ou_place", "ou_expr", t.outputs)):
            arcs[key].append(len(arcs[place_key]))
            for place, weight in items:
                arcs[place_key].append(prog.place(place))
                arcs[expr_key].append(prog.expr(weight))
        arcs["gd0"].append(len(arcs["gd_place"]))
        for g in t.guards:
            if g.op not in (">=", "<="):
                raise Unsupported(f"guard {g.op}")
            arcs["gd_place"].append(prog.place(g.place))
            arcs["gd_op"].append(0 if g.op == ">=" else 1)
            arcs["gd_expr"].append(prog.expr(g.rhs))
        arcs["rs0"].append(len(arcs["rs_place"]))
        arcs["rs_place"] += [prog.place(p) for p in t.resets]
        arcs["tr0"].append(len(arcs["tr_src"]))
        for a, b in t.transfers:
            arcs["tr_src"].append(prog.place(a))
            arcs["tr_dst"].append(prog.place(b))
        if t.generic is not None:
            side, amount = t.generic
            if side not in sides:
                sides[side] = len(sides)
                arcs["side_pool"].append(prog.place(f"mana:{side}"))
                arcs["side_col"] += [prog.place(f"mana:{side}:{c}") for c in COLORS]
            arcs["gen_side"].append(sides[side])
            arcs["gen_expr"].append(prog.expr(amount))
        else:
            arcs["gen_side"].append(-1)
            arcs["gen_expr"].append(0)
        arcs["maxf"].append(float(t.max_fires) if t.max_fires is not None else -1.0)
        arcs["fired_place"].append(prog.place(f"fired:{t.id}") if t.max_fires is not None else 0)
        arcs["urgent"].append(1 if t.urgent else 0)
        taken = [place for place, _ in t.inputs]
        twice = {place for place in taken if taken.count(place) > 1}
        arcs["in_dup"].append(1 if twice else 0)
        # 1: a fixed amount, taken first; 2: a weight that reads the marking (`_input_takes`)
        arcs["in_twice"] += [0 if place not in twice else 1 if weight.constant() is not None else 2
                             for place, weight in t.inputs]
    if len(COLORS) != 6 or COLORS[5] != "C":
        raise Unsupported("colours")
    for key in ("in0", "rd0", "ou0", "gd0", "rs0", "tr0"):
        arcs[key].append(len(arcs[key.replace("0", "_place") if key != "tr0" else "tr_src"]))
    anchored: dict[int, list[int]] = {}
    for i, t in enumerate(tobjs):
        if not t.urgent:
            continue
        u = len(arcs["u_list"])
        arcs["u_list"].append(i)
        arcs["u_prio"].append(int(t.priority))
        anchor = _settle_anchor(t)
        if anchor is None:
            arcs["always"].append(u)
        else:
            anchored.setdefault(prog.place(anchor), []).append(u)
    if not prog.ex["kind"]:
        prog.expr(Lin(0.0))
    arcs["anc_head"], arcs["anc_items"] = _csr(anchored, len(prog.names))
    kernel = _netkernel.NetKernel(prog.names, prog.ex, arcs, net.transitions, tobjs)
    kernel_program[id(kernel)] = prog
    return kernel


kernel_program: dict[int, _Program] = {}
"""The program each net kernel was built from (its weight memo), by kernel id."""


KEY: Any = None
"""`search.marking_key` compiled: set by `attach` once the flag is on."""


def attach(net: PetriNet) -> Any:
    """`net.kernel` when the flag is on and the kernel is built (None otherwise)."""
    global KEY
    if not _wanted():
        return None
    KEY = _netkernel.marking_key
    current = getattr(net, "kernel", None)
    if current is not None and len(net.transitions) == current.NT:
        return current
    try:
        net.kernel = build_net_kernel(net)
    except Unsupported:
        net.kernel = None
    return net.kernel


class RelaxationKernel:
    """`Relaxation.evaluate` through the kernel; the `HResult` is the relaxation's own `_result`."""

    def __init__(self, relaxation: Any, kernel: Any, net_kernel: Any = None) -> None:
        self.relaxation = relaxation
        self.kernel = kernel
        self.net_kernel = net_kernel

    def set_pumps(self, pumps: list[tuple[str, tuple[str, ...], tuple[str, ...]]]) -> None:
        """`Relaxation.set_pumps`: each pump's transitions and places as the kernel's indices."""
        index = {tid: i for i, tid in enumerate(self.kernel.tids)}
        self.kernel.set_pumps([(pid, [index[t] for t in needs], [self.net_kernel.intern(p) for p in places])
                               for pid, needs, places in pumps])

    def evaluate(self, marking: Mapping[str, float], omega: bool = True) -> Any:
        started = time.perf_counter()
        h, hmax, plan, computed, jumps, capped_by = self.kernel.evaluate(marking, omega)
        if h is None:
            # capped_by: the layer limit or an unsure extrapolation stopped it (inf proves
            # nothing, `HResult.capped`)
            return self.relaxation._result(float("inf"), float("inf"), {}, computed, jumps, started,
                                           capped_by=str(capped_by))
        return self.relaxation._result(h, hmax, dict(plan), computed, jumps, started)


def build_relaxation_kernel(relaxation: Any, net_kernel: Any) -> Any:
    """The `RelaxKernel` of `relaxation` on its net's kernel (raises `Unsupported`)."""
    prog = kernel_program[id(net_kernel)]
    place = net_kernel.intern
    net = relaxation.net
    comp = list(relaxation._all)
    tids = [c.t.id for c in comp]
    ci = {tid: i for i, tid in enumerate(tids)}
    rank = {tid: r for r, tid in enumerate(sorted(tids))}
    d: dict[str, Any] = {k: [] for k in (
        "rd0", "rd_place", "rd_expr", "rd_b0", "rd_hasc", "rd_cval", "ge0", "ge_place", "ge_expr", "ge_b0",
        "ge_hasc", "ge_cval", "cs0", "cs_place", "cs_expr", "cs_b0", "cs_hasc", "cs_cval", "cs_cons", "ou0",
        "ou_place", "ou_expr", "ou_slot", "ou_hasc", "ou_cval", "ou_lin", "tf0", "tf_src", "tf_dst", "tf_slot",
        "ou_own", "ou_filled", "w0", "wait", "sl0", "slot_place", "blk", "c_cond0", "cond_ids", "maxf", "batch")}
    for key in ("rd_b0", "ge_b0", "cs_b0"):
        d[key].append(0)
    for c in comp:
        if [(p, w) for p, w, _, _ in c.reads_c] != list(c.reads) \
                or [(p, w) for p, w, _, _ in c.ge_c] != list(c.ge) \
                or [(p, w, k) for p, w, k, _, _ in c.consumed_c] != list(c.consumed) \
                or [(p, w) for p, w, _ in c.outputs_c] != list(c.outputs):
            raise Unsupported(f"compiled arcs of {c.t.id}")
        for prefix, items in (("rd", c.reads_c), ("ge", c.ge_c)):
            d[prefix + "0"].append(len(d[prefix + "_place"]))
            for p, w, value, blockers in items:
                d[prefix + "_place"].append(place(p))
                d[prefix + "_expr"].append(prog.known(w))
                d[prefix + "_hasc"].append(0 if value is None else 1)
                d[prefix + "_cval"].append(0.0 if value is None else float(value))
                d["blk"] += [place(b) for b in blockers]
                d[prefix + "_b0"].append(len(d["blk"]))
        d["cs0"].append(len(d["cs_place"]))
        for p, w, conserved, value, blockers in c.consumed_c:
            d["cs_place"].append(place(p))
            d["cs_expr"].append(prog.known(w))
            d["cs_cons"].append(1 if conserved else 0)
            d["cs_hasc"].append(0 if value is None else 1)
            d["cs_cval"].append(0.0 if value is None else float(value))
            d["blk"] += [place(b) for b in blockers]
            d["cs_b0"].append(len(d["blk"]))
        slots: dict[str, int] = {}

        def slot(p: str, slots: dict[str, int] = slots) -> int:
            if p not in slots:
                slots[p] = len(d["slot_place"])
                d["slot_place"].append(place(p))
            return slots[p]

        d["sl0"].append(len(d["slot_place"]))
        d["ou0"].append(len(d["ou_place"]))
        # what a firing adds itself to the count each weight reads, and the places counted
        own = {(p, id(w)): x for p, _, arcs in c.counting for w, _, x in arcs}
        filled = {b for _, b in c.transfers}
        d["w0"].append(len(d["wait"]))
        d["wait"] += [place(a) for a, _ in c.transfers]
        for _, _, arcs in c.counting:
            for w, value, _ in arcs:
                d["wait"] += [place(q) for q in sorted(w.helpful(True))] if value is None else []
        for p, w, value in c.outputs_c:
            d["ou_own"].append(float(own.get((p, id(w)), 0.0)))
            d["ou_filled"].append(1 if p in filled else 0)
            d["ou_place"].append(place(p))
            d["ou_expr"].append(prog.known(w))
            d["ou_slot"].append(slot(p))
            d["ou_hasc"].append(0 if value is None else 1)
            d["ou_cval"].append(0.0 if value is None else float(value))
            inner: Any = w
            while not hasattr(inner, "terms") and hasattr(inner, "inner"):
                inner = inner.inner
            d["ou_lin"].append(prog.known(inner) if type(inner) is Lin else -1)
        d["tf0"].append(len(d["tf_src"]))
        for a, b in c.transfers:
            d["tf_src"].append(place(a))
            d["tf_dst"].append(place(b))
            d["tf_slot"].append(slot(b))
        d["c_cond0"].append(len(d["cond_ids"]))
        d["cond_ids"] += list(relaxation._condition_ids[c.t.id])
        d["maxf"].append(float(c.t.max_fires) if c.t.max_fires is not None else -1.0)
        d["batch"].append(1 if net.transitions[c.t.id].batch else 0)
    for key, items in (("w0", "wait"), ("rd0", "rd_place"), ("ge0", "ge_place"), ("cs0", "cs_place"), ("ou0", "ou_place"),
                       ("tf0", "tf_src"), ("sl0", "slot_place"), ("c_cond0", "cond_ids")):
        d[key].append(len(d[items]))
    d["cond_kind"], d["cond_place"], d["cond_expr"], d["cond_val"] = [], [], [], []
    for kind, p, rhs in relaxation._conditions:
        d["cond_kind"].append(0 if kind == "le" else 1)
        d["cond_place"].append(place(p))
        d["cond_expr"].append(prog.known(rhs) if kind == "le" else 0)
        d["cond_val"].append(0.0 if kind == "le" else float(rhs))
    anchored: dict[int, list[tuple[int, float]]] = {}
    for p, items in relaxation._anchored.items():
        anchored[place(p)] = [(ci[tid], float(value)) for tid, value in items]
    d["goal"] = place(relaxation.goal)
    size = net_kernel.P
    d["anc_head"], d["anc_ci"], d["anc_val"] = [0], [], []
    for i in range(size):
        for c_index, value in anchored.get(i, []):
            d["anc_ci"].append(c_index)
            d["anc_val"].append(value)
        d["anc_head"].append(len(d["anc_ci"]))
    d["unanchored"] = [ci[tid] for tid in relaxation._unanchored]
    d["tids"] = tids
    d["rank"] = [rank[tid] for tid in tids]
    d["period"] = int(relaxation.period)
    d["budgets"] = 1 if relaxation.budgets else 0
    _credit_arrays(d, relaxation.credit, comp, ci, place, prog)
    from . import relaxed

    d["max_layers"] = int(relaxed.MAX_LAYERS)
    return _netkernel.RelaxKernel(net_kernel, d)


def _credit_arrays(d: dict[str, Any], credit: Any, comp: list[Any], ci: dict[str, int], place: Any, prog: Any) -> None:
    """The count credit's tables (`count_credit.Tables`) as the kernel's arrays, empty when there are none."""
    for key in ("ou_plain", "cl_place", "cl_src", "cl_w", "cl_m0", "cm_c", "cm_slot", "cm_a0", "ca_val", "ca_row", "cc0",
                "cc", "wk0", "wk", "rw_owner", "rw_expr", "rw_lin", "rw_own", "rw_a0", "ra_c", "ra_x", "rw_s0", "rs_src",
                "rs_w", "rs_m0", "rm_c", "rm_x", "rw_l0", "rl_c", "rl_p"):
        d[key] = []
    d["credit"] = 0 if credit is None else 1
    if credit is None:
        return
    inside = {(tid, cell.place) for cell in credit.cells for tid, _ in cell.members}
    for c in comp:
        d["ou_plain"] += [0 if (c.t.id, p) in inside else 1 for p, _, _ in c.outputs_c]
        d["cc0"].append(len(d["cc"]))
        d["cc"] += credit.cells_of.get(c.t.id, [])
    d["cc0"].append(len(d["cc"]))
    for cell in credit.cells:
        d["cl_place"].append(place(cell.place))
        d["cl_src"].append(-1 if cell.source is None else place(cell.source))
        d["cl_w"].append(float(cell.spends))
        d["cl_m0"].append(len(d["cm_c"]))
        for tid, arcs in cell.members:
            i = ci[tid]
            slots = d["slot_place"][d["sl0"][i]:d["sl0"][i + 1]]
            d["cm_c"].append(i)
            d["cm_slot"].append(d["sl0"][i] + slots.index(place(cell.place)))
            d["cm_a0"].append(len(d["ca_row"]))
            d["ca_val"] += [0.0 if value is None else float(value) for value, _ in arcs]
            d["ca_row"] += [row for _, row in arcs]
    d["cl_m0"].append(len(d["cm_c"]))
    d["cm_a0"].append(len(d["ca_row"]))
    for row in credit.rows:
        d["rw_owner"].append(ci[row.owner])
        d["rw_expr"].append(prog.known(row.weight))
        d["rw_lin"].append(1 if type(row.weight) is Lin else 0)
        d["rw_own"].append(float(row.own))
        d["rw_a0"].append(len(d["ra_c"]))
        d["ra_c"] += [ci[tid] for tid, _ in row.alone]
        d["ra_x"] += [float(x) for _, x in row.alone]
        d["rw_s0"].append(len(d["rs_src"]))
        for (source, spends), ways in row.shared.items():
            d["rs_src"].append(place(source))
            d["rs_w"].append(float(spends))
            d["rs_m0"].append(len(d["rm_c"]))
            d["rm_c"] += [ci[tid] for tid, _ in ways]
            d["rm_x"] += [float(x) for _, x in ways]
        d["rw_l0"].append(len(d["rl_c"]))
        d["rl_c"] += [ci[tid] for tid, _ in row.loose]
        d["rl_p"] += [-1 if source is None else place(source) for _, source in row.loose]
    d["rw_a0"].append(len(d["ra_c"]))
    d["rw_s0"].append(len(d["rs_src"]))
    d["rs_m0"].append(len(d["rm_c"]))
    d["rw_l0"].append(len(d["rl_c"]))
    wake = {place(p): cells for p, cells in credit.wake.items()}
    for at in range(max(wake, default=-1) + 1):
        d["wk0"].append(len(d["wk"]))
        d["wk"] += wake.get(at, [])
    d["wk0"].append(len(d["wk"]))


def attach_relaxation(relaxation: Any) -> RelaxationKernel | None:
    """`relaxation.kernel` when the flag is on and both kernels are built (None otherwise)."""
    net_kernel = attach(relaxation.net)
    if net_kernel is None:
        return None
    try:
        return RelaxationKernel(relaxation, build_relaxation_kernel(relaxation, net_kernel), net_kernel)
    except Unsupported:
        return None
