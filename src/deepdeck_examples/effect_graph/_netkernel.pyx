# distutils: language = c++
# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
"""The Petri net's inner loops on an integer net (see `netkernel.py`, which builds the arrays).

Places are int indices and a marking is a dense `double` scratch array while a call runs (the search
keeps its dicts: a call loads one, works on ints, writes a dict back and zeroes what it touched).
Every float operation is the Python code's own, in the same order, so the results are identical:
`PetriNet.enabled` / `fire` / `settle` / `enabled_transitions` (`NetKernel`) and
`Relaxation.evaluate` (`RelaxKernel`)."""

from libc.math cimport floor, ceil, INFINITY
from libcpp.vector cimport vector
from libcpp.algorithm cimport sort as csort
from libcpp.pair cimport pair

cdef enum:
    LIN = 0
    UNLESS = 1
    LEAST = 2


cdef inline double pymax(double a, double b) noexcept:
    # Python's max(a, b): the first unless the second is larger
    return b if b > a else a


cdef inline double pymin(double a, double b) noexcept:
    return b if b < a else a


cdef class NetKernel:
    """The integer net of one `PetriNet` and its semantics."""

    cdef public list names
    cdef public dict index
    cdef public int P
    # weights
    cdef vector[int] e_kind, e_t0, e_t1, e_a, e_b
    cdef vector[double] e_c, e_f
    cdef vector[double] term_coef
    cdef vector[int] term_place
    cdef vector[char] term_harm
    # transitions
    cdef public int NT
    cdef list tobjs
    cdef dict tindex
    cdef object tdict
    cdef vector[int] in0, rd0, ou0, gd0, rs0, tr0
    cdef vector[int] in_place, in_expr, rd_place, rd_expr, ou_place, ou_expr
    cdef vector[int] gd_place, gd_op, gd_expr, rs_place, tr_src, tr_dst
    cdef vector[int] gen_side, gen_expr, side_pool, side_col
    cdef vector[double] maxf
    cdef vector[int] fired_place
    cdef vector[char] urgent
    cdef vector[char] in_dup, in_twice
    # settle
    cdef vector[int] u_list, u_prio, always, anc_head, anc_items
    cdef int max_prio, NU
    # scratch
    cdef vector[double] m, outv, saved_v
    cdef vector[int] saved_p
    cdef vector[char] inkey, written
    cdef vector[int] keys, keys2
    cdef vector[long long] cand

    def __init__(self, list names, dict exprs, dict arcs, object transitions, list tobjs):
        cdef int i
        self.names = list(names)
        self.index = {n: i for i, n in enumerate(self.names)}
        self.P = len(self.names)
        self.e_kind = exprs["kind"]; self.e_t0 = exprs["t0"]; self.e_t1 = exprs["t1"]
        self.e_a = exprs["a"]; self.e_b = exprs["b"]; self.e_c = exprs["const"]; self.e_f = exprs["floor"]
        self.term_coef = exprs["coef"]; self.term_place = exprs["place"]; self.term_harm = exprs["harm"]
        self.tdict = transitions
        self.tobjs = tobjs
        self.NT = len(tobjs)
        self.tindex = {t.id: i for i, t in enumerate(tobjs)}
        self.in0 = arcs["in0"]; self.rd0 = arcs["rd0"]; self.ou0 = arcs["ou0"]; self.gd0 = arcs["gd0"]
        self.rs0 = arcs["rs0"]; self.tr0 = arcs["tr0"]
        self.in_place = arcs["in_place"]; self.in_expr = arcs["in_expr"]
        self.rd_place = arcs["rd_place"]; self.rd_expr = arcs["rd_expr"]
        self.ou_place = arcs["ou_place"]; self.ou_expr = arcs["ou_expr"]
        self.gd_place = arcs["gd_place"]; self.gd_op = arcs["gd_op"]; self.gd_expr = arcs["gd_expr"]
        self.rs_place = arcs["rs_place"]; self.tr_src = arcs["tr_src"]; self.tr_dst = arcs["tr_dst"]
        self.gen_side = arcs["gen_side"]; self.gen_expr = arcs["gen_expr"]
        self.side_pool = arcs["side_pool"]; self.side_col = arcs["side_col"]
        self.maxf = arcs["maxf"]; self.fired_place = arcs["fired_place"]; self.urgent = arcs["urgent"]
        self.in_dup = arcs["in_dup"]; self.in_twice = arcs["in_twice"]
        self.u_list = arcs["u_list"]; self.u_prio = arcs["u_prio"]; self.always = arcs["always"]
        self.anc_head = arcs["anc_head"]; self.anc_items = arcs["anc_items"]
        self.NU = self.u_list.size()
        self.max_prio = 0
        for i in range(self.NU):
            if i == 0 or self.u_prio[i] > self.max_prio:
                self.max_prio = self.u_prio[i]
        self.m.assign(self.P, 0.0)
        self.inkey.assign(self.P, 0)
        self.written.assign(self.P, 0)

    # -- places

    cpdef int intern(self, str name):
        cdef object found = self.index.get(name)
        if found is not None:
            return <int>found
        cdef int i = self.P
        self.names.append(name)
        self.index[name] = i
        self.P += 1
        self.m.push_back(0.0)
        self.inkey.push_back(0)
        self.written.push_back(0)
        return i

    cdef inline int _place(self, object name) except -1:
        cdef object found = self.index.get(name)
        if found is not None:
            return <int>found
        return self.intern(name)

    # -- weights

    cdef double value(self, int e, double* mk) noexcept:
        cdef int kind = self.e_kind[e]
        cdef double total
        cdef int j
        if kind == LIN:
            total = self.e_c[e]
            for j in range(self.e_t0[e], self.e_t1[e]):
                total += self.term_coef[j] * mk[self.term_place[j]]
            return pymax(self.e_f[e], total)
        if kind == UNLESS:
            if mk[self.e_a[e]] > 0:
                return 0.0
            return self.value(self.e_b[e], mk)
        return pymin(self.value(self.e_a[e], mk), self.value(self.e_b[e], mk))

    cdef double bound(self, int e, double* hi, double* lo, bint upper) noexcept:
        cdef int kind = self.e_kind[e]
        cdef double total, coef
        cdef int j
        if kind == LIN:
            total = self.e_c[e]
            for j in range(self.e_t0[e], self.e_t1[e]):
                if self.term_harm[j]:
                    continue
                coef = self.term_coef[j]
                if (coef > 0) == upper:
                    total += coef * hi[self.term_place[j]]
                else:
                    total += coef * lo[self.term_place[j]]
            return pymax(self.e_f[e], total)
        if kind == UNLESS:
            if (lo if upper else hi)[self.e_a[e]] > 0:
                return 0.0
            return self.bound(self.e_b[e], hi, lo, upper)
        return pymin(self.bound(self.e_a[e], hi, lo, upper), self.bound(self.e_b[e], hi, lo, upper))

    # -- the scratch marking

    cdef int _load(self, object marking) except -1:
        cdef int i
        self.keys.clear()
        for k, v in marking.items():
            i = self._place(k)
            self.m[i] = <double>v
            self.inkey[i] = 1
            self.written[i] = 0
            self.keys.push_back(i)
        return 0

    cdef void _clear(self) noexcept:
        cdef int i
        for i in self.keys:
            self.m[i] = 0.0
            self.inkey[i] = 0
            self.written[i] = 0
        self.keys.clear()

    cdef inline void _w(self, int p, double v) noexcept:
        if not self.inkey[p]:
            self.inkey[p] = 1
            self.keys.push_back(p)
        self.m[p] = v
        self.written[p] = 1

    cdef void _compact(self) noexcept:
        # `{k: v for k, v in after.items() if v != 0.0}`
        cdef int i
        self.keys2.clear()
        for i in self.keys:
            if self.m[i] != 0.0:
                self.keys2.push_back(i)
            else:
                self.m[i] = 0.0
                self.inkey[i] = 0
                self.written[i] = 0
        self.keys.swap(self.keys2)

    cdef dict _dump(self, object marking):
        cdef dict out = {}
        cdef int i
        cdef double v
        for i in self.keys:
            v = self.m[i]
            if v != 0.0:
                name = self.names[i]
                out[name] = marking[name] if not self.written[i] else v
        return out

    # -- semantics

    cdef bint _takes(self, int t, int n) noexcept:
        # `_input_takes`: the arcs on a place the transition takes twice, the fixed amounts
        # (in_twice 1) then the others (2), in order, each read with the place holding what the
        # arcs before it left; each take into outv[n + arc] (n >= 0). The scratch marking is
        # restored before returning.
        cdef double* mk = &self.m[0]
        cdef int j, p, rnd, i0 = self.in0[t]
        cdef double take
        cdef bint ok = True
        self.saved_p.clear()
        self.saved_v.clear()
        for rnd in range(1, 3):
            for j in range(i0, self.in0[t + 1]):
                if self.in_twice[j] != rnd:
                    continue
                p = self.in_place[j]
                take = self.value(self.in_expr[j], mk)
                if mk[p] < take:
                    ok = False
                    break
                if n >= 0:
                    self.outv[n + j - i0] = take
                self.saved_p.push_back(p)
                self.saved_v.push_back(mk[p])
                mk[p] = mk[p] - take
            if not ok:
                break
        for j in range(<int>self.saved_p.size() - 1, -1, -1):
            mk[self.saved_p[j]] = self.saved_v[j]
        return ok

    cdef bint _enabled(self, int t) noexcept:
        cdef double* mk = &self.m[0]
        cdef int j, pool, s
        cdef double pips, left, right
        if self.maxf[t] >= 0 and mk[self.fired_place[t]] >= self.maxf[t]:
            return False
        for j in range(self.in0[t], self.in0[t + 1]):
            if mk[self.in_place[j]] < self.value(self.in_expr[j], mk):
                return False
        if self.in_dup[t] and not self._takes(t, -1):
            return False
        for j in range(self.rd0[t], self.rd0[t + 1]):
            if mk[self.rd_place[j]] < self.value(self.rd_expr[j], mk):
                return False
        s = self.gen_side[t]
        if s >= 0:
            pool = self.side_pool[s]
            pips = 0.0
            for j in range(self.in0[t], self.in0[t + 1]):
                if self.in_place[j] == pool:
                    pips += self.value(self.in_expr[j], mk)
            if mk[pool] - pips < self.value(self.gen_expr[t], mk):
                return False
        for j in range(self.gd0[t], self.gd0[t + 1]):
            left = mk[self.gd_place[j]]
            right = self.value(self.gd_expr[j], mk)
            if self.gd_op[j] == 0:
                if not (left >= right):
                    return False
            elif not (left <= right):
                return False
        return True

    cdef void _fire(self, int t) noexcept:
        # outputs, inputs and the generic amount read the marking before the firing
        cdef double* mk = &self.m[0]
        cdef int j, s, c, k, p, n, best
        cdef double amount, left, take, moved
        cdef int order[6]
        cdef double have[6]
        cdef int i0 = self.in0[t], i1 = self.in0[t + 1], o0 = self.ou0[t], o1 = self.ou0[t + 1]
        self.outv.clear()
        for j in range(o0, o1):
            self.outv.push_back(self.value(self.ou_expr[j], mk))
        n = self.outv.size()
        for j in range(i0, i1):
            self.outv.push_back(self.value(self.in_expr[j], mk))
        if self.in_dup[t]:
            self._takes(t, n)
        s = self.gen_side[t]
        amount = self.value(self.gen_expr[t], mk) if s >= 0 else 0.0
        for j in range(i0, i1):
            p = self.in_place[j]
            self._w(p, self.m[p] - self.outv[n + j - i0])
        if s >= 0:
            # _pay_generic: colourless first, then the most plentiful colour (WUBRG order on ties)
            for c in range(6):
                have[c] = self.m[self.side_col[s * 6 + c]]
            order[0] = 5
            k = 1
            for c in range(5):
                order[k] = c
                k += 1
            for c in range(2, 6):  # stable insertion sort of order[1:] by -have
                best = order[c]
                k = c - 1
                while k >= 1 and -have[order[k]] > -have[best]:
                    order[k + 1] = order[k]
                    k -= 1
                order[k + 1] = best
            left = amount
            for c in range(6):
                if left <= 0:
                    break
                p = self.side_col[s * 6 + order[c]]
                take = pymin(left, self.m[p])
                self._w(p, self.m[p] - take)
                left -= take
            p = self.side_pool[s]
            self._w(p, self.m[p] - amount)
        for j in range(self.tr0[t], self.tr0[t + 1]):
            moved = self.m[self.tr_src[j]]
            self._w(self.tr_src[j], 0.0)
            self._w(self.tr_dst[j], self.m[self.tr_dst[j]] + moved)
        for j in range(self.rs0[t], self.rs0[t + 1]):
            self._w(self.rs_place[j], 0.0)
        for j in range(o0, o1):
            p = self.ou_place[j]
            self._w(p, self.m[p] + self.outv[j - o0])
        if self.maxf[t] >= 0:
            p = self.fired_place[t]
            self._w(p, self.m[p] + 1)

    cdef int _settle(self) noexcept:
        """Fire urgent transitions until none is enabled; how many fired."""
        cdef int it, u, i, j, fired = 0, pick
        cdef long long width = self.NU
        cdef long long item
        for it in range(100000):
            self.cand.clear()
            for u in self.always:
                self.cand.push_back((self.max_prio - self.u_prio[u]) * width + u)
            for i in self.keys:
                if self.m[i] > 0 and i + 1 < <int>self.anc_head.size():
                    for j in range(self.anc_head[i], self.anc_head[i + 1]):
                        u = self.anc_items[j]
                        self.cand.push_back((self.max_prio - self.u_prio[u]) * width + u)
            csort(self.cand.begin(), self.cand.end())
            pick = -1
            for item in self.cand:
                u = <int>(item % width)
                if self._enabled(self.u_list[u]):
                    pick = self.u_list[u]
                    break
            if pick < 0:
                break
            self._fire(pick)
            self._compact()
            fired += 1
        return fired

    cdef int _tid(self, object transition) except -2:
        cdef object i
        if isinstance(transition, str):
            i = self.tindex.get(transition)
            return -1 if i is None else <int>i
        i = self.tindex.get(transition.id)
        if i is None or self.tobjs[<int>i] is not transition:
            return -1
        return <int>i

    cdef bint _stale(self):
        return len(self.tdict) != self.NT

    # -- the PetriNet methods (None: not handled here, the caller runs the Python code)

    def enabled(self, marking, transition):
        if self._stale():
            return None
        cdef int t = self._tid(transition)
        if t < 0:
            return None
        self._load(marking)
        cdef bint ok = self._enabled(t)
        self._clear()
        return ok

    def enabled_transitions(self, marking):
        if self._stale():
            return None
        cdef int t
        cdef list ready = []
        cdef list urgent = []
        cdef int top = 0
        self._load(marking)
        for t in range(self.NT):
            if self._enabled(t):
                ready.append(t)
                if self.urgent[t]:
                    urgent.append(t)
        self._clear()
        if urgent:
            top = max(self.tobjs[t].priority for t in urgent)
            return [self.tobjs[t] for t in urgent if self.tobjs[t].priority == top]
        return [self.tobjs[t] for t in ready]

    def fire(self, marking, transition):
        if self._stale():
            return None
        cdef int t = self._tid(transition)
        if t < 0:
            return None
        self._load(marking)
        if not self._enabled(t):
            self._clear()
            raise ValueError(f"{self.tobjs[t].id} is not enabled")
        self._fire(t)
        out = self._dump(marking)
        self._clear()
        return out

    def settle(self, marking):
        if self._stale():
            return None
        self._load(marking)
        cdef int fired = self._settle()
        out = self._dump(marking) if fired else dict(marking)
        self._clear()
        return out


cdef class RelaxKernel:
    """`Relaxation.evaluate` on the integer net: the relaxed planning graph with firing budgets, the
    period jump and the FF-style plan extraction (`relaxed.py` documents the method)."""

    cdef NetKernel k
    cdef int NC, goal, period, budgets, P
    cdef long long max_layers, fires_cap
    cdef public list tids
    cdef vector[int] rank, c_cond0, cond_ids, cond_kind, cond_place, cond_expr
    cdef vector[double] cond_val
    cdef vector[double] c_maxf
    cdef vector[char] c_batch
    # arcs: reads, ge, consumed (needs) and outputs, transfers
    cdef vector[int] rd0, rd_place, rd_expr, rd_b0, ge0, ge_place, ge_expr, ge_b0
    cdef vector[int] cs0, cs_place, cs_expr, cs_b0, ou0, ou_place, ou_expr, ou_slot, ou_lin
    cdef vector[int] tf0, tf_src, tf_dst, tf_slot, sl0, slot_place, blk
    cdef vector[char] rd_hasc, ge_hasc, cs_hasc, cs_cons, ou_hasc
    cdef vector[double] rd_cval, ge_cval, cs_cval, ou_cval
    cdef vector[int] anc_head, anc_ci, unanchored
    cdef vector[double] anc_val
    cdef vector[int] grow, gw0, gw_place
    # per evaluation (reset from touched lists)
    cdef vector[double] lo, hi, moved, spent, delta, rate, supply, need, produced, outnow
    cdef vector[char] hi_t, moved_t, spent_t, delta_t, rate_t, supply_t, need_t
    cdef vector[int] released, blocked_t_flag
    cdef vector[vector[int]] blocked
    cdef vector[int] hi_l, moved_l, spent_l, delta_l, rate_l, supply_l, need_l, blocked_l, released_l
    cdef vector[signed char] verdict, held
    cdef vector[double] fires, peak  # (doubles: `relaxed.FIRES_CAP`)
    cdef vector[long long] first, plan, mark, outnow_mark
    cdef vector[int] c_l, v_l, cond_l, plan_l
    cdef long long stamp
    # history: one record per layer of the last period
    cdef vector[vector[int]] h_dp, h_fc, h_os
    cdef vector[vector[double]] h_da, h_oa
    cdef vector[vector[double]] h_fk
    cdef int h_head, h_len
    # pumps (`Relaxation.set_pumps`): each one's transitions (CSR pu_c0/pu_c) and grown places
    # (pu_p0/pu_p); per evaluation, which ones ran (pu_on) and each place's first pump (grown: 1 + it)
    cdef list pu_ids
    cdef vector[int] pu_c0, pu_c, pu_p0, pu_p, grown, grown_l
    cdef vector[char] pu_on

    def __init__(self, NetKernel k, dict data):
        self.k = k
        self.tids = data["tids"]
        self.NC = len(self.tids)
        self.goal = data["goal"]; self.period = data["period"]; self.budgets = data["budgets"]
        self.max_layers = data.get("max_layers", 20000)  # relaxed.MAX_LAYERS
        self.fires_cap = data.get("fires_cap", 2 ** 53)  # relaxed.FIRES_CAP
        self.rank = data["rank"]; self.c_maxf = data["maxf"]; self.c_batch = data["batch"]
        self.c_cond0 = data["c_cond0"]; self.cond_ids = data["cond_ids"]
        self.cond_kind = data["cond_kind"]; self.cond_place = data["cond_place"]
        self.cond_expr = data["cond_expr"]; self.cond_val = data["cond_val"]
        self.rd0 = data["rd0"]; self.rd_place = data["rd_place"]; self.rd_expr = data["rd_expr"]
        self.rd_b0 = data["rd_b0"]; self.rd_hasc = data["rd_hasc"]; self.rd_cval = data["rd_cval"]
        self.ge0 = data["ge0"]; self.ge_place = data["ge_place"]; self.ge_expr = data["ge_expr"]
        self.ge_b0 = data["ge_b0"]; self.ge_hasc = data["ge_hasc"]; self.ge_cval = data["ge_cval"]
        self.cs0 = data["cs0"]; self.cs_place = data["cs_place"]; self.cs_expr = data["cs_expr"]
        self.cs_b0 = data["cs_b0"]; self.cs_hasc = data["cs_hasc"]; self.cs_cval = data["cs_cval"]
        self.cs_cons = data["cs_cons"]
        self.ou0 = data["ou0"]; self.ou_place = data["ou_place"]; self.ou_expr = data["ou_expr"]
        self.ou_slot = data["ou_slot"]; self.ou_hasc = data["ou_hasc"]; self.ou_cval = data["ou_cval"]
        self.ou_lin = data["ou_lin"]
        self.tf0 = data["tf0"]; self.tf_src = data["tf_src"]; self.tf_dst = data["tf_dst"]
        self.tf_slot = data["tf_slot"]; self.sl0 = data["sl0"]; self.slot_place = data["slot_place"]
        self.blk = data["blk"]
        self.anc_head = data["anc_head"]; self.anc_ci = data["anc_ci"]; self.anc_val = data["anc_val"]
        self.unanchored = data["unanchored"]
        self.grow = data["grow"]; self.gw0 = data["gw0"]; self.gw_place = data["gw_place"]
        cdef int nc = self.NC, ncond = self.cond_kind.size(), ns = self.slot_place.size()
        self.verdict.assign(nc, -1); self.fires.assign(nc, 0); self.peak.assign(nc, 0)
        self.first.assign(nc, -1); self.plan.assign(nc, 0); self.mark.assign(nc, 0)
        self.held.assign(ncond, -1)
        self.produced.assign(ns, 0.0); self.outnow.assign(ns, 0.0); self.outnow_mark.assign(ns, 0)
        self.P = 0
        self._grow()
        self.stamp = 0
        self.h_dp.resize(self.period); self.h_da.resize(self.period); self.h_fc.resize(self.period)
        self.h_fk.resize(self.period); self.h_os.resize(self.period); self.h_oa.resize(self.period)
        self.set_pumps([])

    def set_pumps(self, list pumps):
        """`Relaxation.set_pumps`: [(id, [transition index], [place index])]."""
        cdef int c, p
        self.pu_ids = []
        self.pu_c0.clear(); self.pu_c.clear(); self.pu_p0.clear(); self.pu_p.clear()
        self.pu_c0.push_back(0)
        self.pu_p0.push_back(0)
        for pid, needs, places in pumps:
            self.pu_ids.append(pid)
            for c in needs:
                self.pu_c.push_back(c)
            for p in places:
                self.pu_p.push_back(p)
            self.pu_c0.push_back(<int>self.pu_c.size())
            self.pu_p0.push_back(<int>self.pu_p.size())
        self.pu_on.assign(len(self.pu_ids), 0)

    cdef void _grow(self):
        cdef int P = self.k.P
        if P == self.P:
            return
        self.P = P
        self.lo.resize(P, 0.0); self.hi.resize(P, 0.0); self.moved.resize(P, 0.0); self.spent.resize(P, 0.0)
        self.delta.resize(P, 0.0); self.rate.resize(P, 0.0)
        self.supply.resize(P, 0.0); self.need.resize(P, 0.0)
        self.hi_t.resize(P, 0); self.moved_t.resize(P, 0); self.spent_t.resize(P, 0); self.delta_t.resize(P, 0)
        self.rate_t.resize(P, 0); self.supply_t.resize(P, 0); self.need_t.resize(P, 0)
        self.released.resize(P, 0); self.blocked_t_flag.resize(P, 0); self.blocked.resize(P)
        self.grown.resize(P, 0)

    # -- helpers

    cdef inline void _hi_add(self, int p, double amount) noexcept:
        if not self.hi_t[p]:
            self.hi_t[p] = 1
            self.hi_l.push_back(p)
        self.hi[p] = self.hi[p] + amount

    cdef bint _alive(self, int c) noexcept:
        cdef signed char v = self.verdict[c]
        cdef int j, i
        cdef signed char ok
        cdef bint verdict
        if v >= 0:
            return v == 1
        verdict = True
        for j in range(self.c_cond0[c], self.c_cond0[c + 1]):
            i = self.cond_ids[j]
            ok = self.held[i]
            if ok < 0:
                if self.cond_kind[i] == 0:
                    ok = 1 if self.lo[self.cond_place[i]] <= self.k.bound(
                        self.cond_expr[i], &self.hi[0], &self.lo[0], True) else 0
                else:
                    ok = 1 if self.lo[self.cond_place[i]] >= self.cond_val[i] else 0
                self.held[i] = ok
                self.cond_l.push_back(i)
            if not ok:
                verdict = False
                break
        # a plain statement: Cython 3.3 compiles `vector[i] = a if b else c` through an unbound
        # reference temporary, a write to stray memory
        if verdict:
            self.verdict[c] = 1
        else:
            self.verdict[c] = 0
        self.v_l.push_back(c)
        return verdict

    cdef double _attempt(self, int c, int* b0, int* b1) noexcept:
        """`Relaxation._try`: how often c fires in this layer; when 0, the blockers [b0, b1)."""
        cdef double allowed = INFINITY, w, have
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        cdef int j, p
        b0[0] = 0
        b1[0] = 0
        if self.c_maxf[c] >= 0:
            allowed = self.c_maxf[c] - self.fires[c]
            if allowed <= 0:
                return 0
        for j in range(self.rd0[c], self.rd0[c + 1]):
            w = self.rd_cval[j] if self.rd_hasc[j] else self.k.bound(self.rd_expr[j], hi, lo, False)
            if hi[self.rd_place[j]] < w:
                b0[0] = self.rd_b0[j]; b1[0] = self.rd_b0[j + 1]
                return 0
        for j in range(self.ge0[c], self.ge0[c + 1]):
            w = self.ge_cval[j] if self.ge_hasc[j] else self.k.bound(self.ge_expr[j], hi, lo, False)
            if hi[self.ge_place[j]] < w:
                b0[0] = self.ge_b0[j]; b1[0] = self.ge_b0[j + 1]
                return 0
        for j in range(self.cs0[c], self.cs0[c + 1]):
            p = self.cs_place[j]
            w = self.cs_cval[j] if self.cs_hasc[j] else self.k.bound(self.cs_expr[j], hi, lo, False)
            have = hi[p]
            if have < w:
                b0[0] = self.cs_b0[j]; b1[0] = self.cs_b0[j + 1]
                return 0
            # a place grown without bound (a pump, a relaxed untap loop) spends no budget
            if self.budgets and self.cs_cons[j] and w > 0 and have != INFINITY:
                allowed = pymin(allowed, floor(have / w + 1e-9) - self.fires[c])
                if allowed <= 0:
                    b0[0] = self.cs_b0[j]; b1[0] = self.cs_b0[j + 1]
                    return 0
        if allowed == INFINITY or not self.budgets:
            return 1
        return allowed

    cdef inline long long _capped(self, double count) noexcept:
        """`count` (whole, not negative) up to `fires_cap`, compared before the cast: a larger double fits no long long."""
        if count >= <double>self.fires_cap:
            return self.fires_cap
        return <long long>count

    cdef void _release(self, int p, double amount, vector[int]& into) noexcept:
        cdef int start, i, end, c
        if p + 1 >= <int>self.anc_head.size():
            return
        end = self.anc_head[p + 1]
        start = self.anc_head[p] + self.released[p]
        i = start
        while i < end and self.anc_val[i] <= amount:
            i += 1
        if i > start:
            for c in range(start, i):
                self._add(self.anc_ci[c], into)
            if self.released[p] == 0:
                self.released_l.push_back(p)
            self.released[p] = i - self.anc_head[p]

    cdef inline void _add(self, int c, vector[int]& into) noexcept:
        if self.mark[c] != self.stamp:
            self.mark[c] = self.stamp
            into.push_back(c)

    cdef void _block(self, int p, int c) noexcept:
        if not self.blocked_t_flag[p]:
            self.blocked_t_flag[p] = 1
            self.blocked_l.push_back(p)
        self.blocked[p].push_back(c)

    cdef void _clear_blocked(self) noexcept:
        cdef int p
        for p in self.blocked_l:
            self.blocked[p].clear()
            self.blocked_t_flag[p] = 0
        self.blocked_l.clear()

    cdef void _fired(self, int c) noexcept:
        if self.first[c] == -1:
            self.c_l.push_back(c)

    cdef double _periods(self, vector[int]& alive) noexcept:
        """`Relaxation._periods_to_next`."""
        cdef int L, r, slot, j, c, p
        cdef double best = INFINITY, need, gap, w
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        L = self.h_len
        for r in range(L):
            slot = (self.h_head + r) % self.period
            for j in range(<int>self.h_dp[slot].size()):
                p = self.h_dp[slot][j]
                if not self.rate_t[p]:
                    self.rate_t[p] = 1
                    self.rate_l.push_back(p)
                self.rate[p] = self.rate[p] + self.h_da[slot][j]
        for c in alive:
            if self.fires[c] > 0:
                continue
            need = 1
            for j in range(self.rd0[c], self.rd0[c + 1]):
                w = self.k.bound(self.rd_expr[j], hi, lo, False)
                need = self._gap(need, self.rd_place[j], w)
                if need == INFINITY:
                    break
            if need != INFINITY:
                for j in range(self.ge0[c], self.ge0[c + 1]):
                    w = self.k.bound(self.ge_expr[j], hi, lo, False)
                    need = self._gap(need, self.ge_place[j], w)
                    if need == INFINITY:
                        break
            if need != INFINITY:
                for j in range(self.cs0[c], self.cs0[c + 1]):
                    w = self.k.bound(self.cs_expr[j], hi, lo, False)
                    need = self._gap(need, self.cs_place[j], w)
                    if need == INFINITY:
                        break
            best = pymin(best, need)
        for p in self.rate_l:
            self.rate[p] = 0.0
            self.rate_t[p] = 0
        self.rate_l.clear()
        return best

    cdef bint _grew(self) noexcept:
        """Whether a place grew in the last period's history."""
        cdef int r, slot, j
        for r in range(self.h_len):
            slot = (self.h_head + r) % self.period
            for j in range(<int>self.h_da[slot].size()):
                if self.h_da[slot][j] > 0:
                    return True
        return False

    cdef void _late_growth(self, vector[int]& late_c, vector[int]& late_j, vector[double]& late_a) noexcept:
        """`Relaxation._late_growth`: (transition, output arc, amount)."""
        cdef int i, c, j, h, s, p
        cdef double total, more
        cdef vector[int] own_p
        cdef vector[double] own_v
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        cdef bint done
        late_c.clear(); late_j.clear(); late_a.clear()
        for i in range(<int>self.grow.size()):
            c = self.grow[i]
            if self.fires[c] <= 0:
                continue
            # what its output places got without it: a firing never reads what it gives itself
            own_p.clear(); own_v.clear()
            for j in range(self.ou0[c], self.ou0[c + 1]):
                p = self.ou_place[j]
                done = hi[p] == INFINITY
                for h in range(<int>own_p.size()):
                    if own_p[h] == p:
                        done = True
                if not done:
                    own_p.push_back(p)
                    own_v.push_back(hi[p])
                    hi[p] = hi[p] - self.produced[self.ou_slot[j]]
            for j in range(self.ou0[c], self.ou0[c + 1]):
                if self.ou_hasc[j]:
                    continue
                s = self.ou_slot[j]
                done = False
                for h in range(self.ou0[c], j):
                    if self.ou_slot[h] == s and not self.ou_hasc[h]:
                        done = True
                        break
                if done:
                    continue
                total = 0.0
                for h in range(self.ou0[c], self.ou0[c + 1]):
                    if self.ou_slot[h] == s:
                        if self.ou_hasc[h]:
                            total += self.ou_cval[h]
                        else:
                            total += self.k.bound(self.ou_expr[h], hi, lo, True)
                more = total * self.fires[c] - self.produced[s]
                if more > 1e-9:
                    late_c.push_back(c)
                    late_j.push_back(j)
                    late_a.push_back(more)
            for h in range(<int>own_p.size()):
                hi[own_p[h]] = own_v[h]

    cdef bint _goal_may_grow(self, vector[int]& alive) noexcept:
        """`Relaxation._goal_may_grow`: the closure of the places that may still grow, from the
        transitions that fire now through the ones their places may unblock (`_attempt`'s
        blockers). Uses `blocked` (cleared first) as the waiting lists, `mark` (a new stamp) as
        the opened transitions and `need_t` (unused before the extraction) as the grown places."""
        cdef int c, j, p, b0, b1, i
        cdef vector[int] queue
        self._clear_blocked()
        self.stamp += 1
        for c in alive:
            if self._attempt(c, &b0, &b1) > 0:
                self._open_growth(c, queue)
            else:
                for j in range(b0, b1):
                    self._block(self.blk[j], c)
        for i in range(<int>self.grow.size()):
            if self.fires[self.grow[i]] > 0:  # what it gave grows with what its outputs read
                for j in range(self.gw0[i], self.gw0[i + 1]):
                    self._block(self.gw_place[j], self.grow[i])
        while queue.size() > 0:
            p = queue.back()
            queue.pop_back()
            if not self.blocked_t_flag[p]:
                continue
            for i in range(<int>self.blocked[p].size()):
                c = self.blocked[p][i]
                if self.mark[c] != self.stamp:
                    self._open_growth(c, queue)
            self.blocked[p].clear()
        return self.need_t[self.goal] != 0

    cdef void _open_growth(self, int c, vector[int]& queue) noexcept:
        """`Relaxation._open_growth`."""
        cdef int j
        self.mark[c] = self.stamp
        for j in range(self.ou0[c], self.ou0[c + 1]):
            if self.ou_hasc[j] and self.ou_cval[j] <= 0:
                continue
            self._may_grow(self.ou_place[j], queue)
        for j in range(self.tf0[c], self.tf0[c + 1]):
            self._may_grow(self.tf_dst[j], queue)

    cdef inline void _may_grow(self, int p, vector[int]& queue) noexcept:
        if not self.need_t[p]:
            self.need_t[p] = 1
            self.need_l.push_back(p)
            queue.push_back(p)

    cdef inline double _gap(self, double need, int p, double w) noexcept:
        cdef double gap = w - self.hi[p]
        if gap <= 0:
            return need
        if self.rate[p] <= 0:
            return INFINITY
        return pymax(need, ceil(gap / self.rate[p] - 1e-9))

    cdef void _queue_preconditions(self, int c, long long reps, vector[int]& qp, vector[double]& qk) noexcept:
        cdef int j
        cdef double w
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        for j in range(self.cs0[c], self.cs0[c + 1]):
            w = self.k.bound(self.cs_expr[j], hi, lo, False)
            if w > 0:
                qp.push_back(self.cs_place[j])
                qk.push_back(w * reps if self.budgets and self.cs_cons[j] else w)
        for j in range(self.rd0[c], self.rd0[c + 1]):
            w = self.k.bound(self.rd_expr[j], hi, lo, False)
            if w > 0:
                qp.push_back(self.rd_place[j])
                qk.push_back(w)
        for j in range(self.ge0[c], self.ge0[c + 1]):
            qp.push_back(self.ge_place[j])
            qk.push_back(self.k.bound(self.ge_expr[j], hi, lo, False))

    cdef void _queue_output_needs(self, int c, int place, double amount, vector[int]& qp,
                                  vector[double]& qk) noexcept:
        cdef int j, e, t
        cdef double total, need, share, coef
        cdef NetKernel k = self.k
        for j in range(self.tf0[c], self.tf0[c + 1]):
            if self.tf_dst[j] == place:
                qp.push_back(self.tf_src[j])
                qk.push_back(amount)
        for j in range(self.ou0[c], self.ou0[c + 1]):
            if self.ou_place[j] != place or self.ou_hasc[j]:
                continue
            e = self.ou_lin[j]
            if e < 0:
                continue
            total = 0.0
            for t in range(k.e_t0[e], k.e_t1[e]):
                coef = k.term_coef[t]
                if coef > 0 and not k.term_harm[t]:
                    total += coef * self.hi[k.term_place[t]]
            if total <= 0:
                continue
            need = pymax(0.0, amount - k.e_c[e])
            if total == INFINITY:
                # a place a pump grows without bound: the whole need on the first such term
                for t in range(k.e_t0[e], k.e_t1[e]):
                    coef = k.term_coef[t]
                    if coef > 0 and not k.term_harm[t] and self.hi[k.term_place[t]] == INFINITY:
                        qp.push_back(k.term_place[t])
                        qk.push_back(need / coef)
                        break
                continue
            for t in range(k.e_t0[e], k.e_t1[e]):
                coef = k.term_coef[t]
                if coef > 0 and not k.term_harm[t]:
                    share = coef * self.hi[k.term_place[t]] / total
                    if share > 0:
                        qp.push_back(k.term_place[t])
                        qk.push_back(need * share / coef)

    cdef void _extract(self, int nfired) noexcept:
        """`Relaxation._extract`: fills plan / plan_l."""
        cdef int c, s, p, j, steps, a0, a1, i, place
        cdef long long room, add
        cdef double fired, wanted, amount, want, base, deficit, per, nd
        cdef vector[int] qp
        cdef vector[double] qk
        # achievers: (place, first, -amount/n, tid) sorted (the tid by its string rank)
        cdef vector[pair[pair[int, long long], pair[double, long long]]] items
        cdef pair[pair[int, long long], pair[double, long long]] item
        cdef long long NC = self.NC
        for c in self.c_l:
            fired = self.fires[c]
            if fired <= 0:
                continue
            for s in range(self.sl0[c], self.sl0[c + 1]):
                amount = self.produced[s]
                if amount > 0:
                    item.first.first = self.slot_place[s]
                    item.first.second = self.first[c]
                    item.second.first = -amount / fired
                    item.second.second = self.rank[c] * NC + c
                    items.push_back(item)
        csort(items.begin(), items.end())
        cdef dict ranges = {}
        i = 0
        while i < <int>items.size():
            j = i
            while j < <int>items.size() and items[j].first.first == items[i].first.first:
                j += 1
            ranges[items[i].first.first] = (i, j)
            i = j
        qp.push_back(self.goal)
        qk.push_back(1.0)
        steps = 0
        while qp.size() > 0 and steps < 200000:
            steps += 1
            place = qp.back(); qp.pop_back()
            want = qk.back(); qk.pop_back()
            base = self.lo[place]
            nd = self.need[place] if self.need_t[place] else base
            if want <= pymax(base, nd) + 1e-9:
                continue
            if not self.need_t[place]:
                self.need_t[place] = 1
                self.need_l.push_back(place)
            self.need[place] = want
            deficit = want - base - self.supply[place]
            if deficit > 1e-9 and self.grown[place] > 0:
                # made unbounded by a pump: the pump once (one action) covers all its places
                i = self.grown[place] - 1
                self.plan_l.push_back(<int>NC + i)
                for j in range(self.pu_p0[i], self.pu_p0[i + 1]):
                    p = self.pu_p[j]
                    if not self.supply_t[p]:
                        self.supply_t[p] = 1
                        self.supply_l.push_back(p)
                    self.supply[p] = INFINITY
                continue
            rng = ranges.get(place)
            if rng is None:
                continue
            a0, a1 = rng
            for i in range(a0, a1):
                if deficit <= 1e-9:
                    break
                per = -items[i].second.first
                c = <int>(items[i].second.second % NC)
                room = self._capped(self.fires[c]) - self.plan[c]
                if self.budgets and room > 0:
                    room = self._room(c, room)
                if room <= 0:
                    continue
                wanted = deficit / per - 1e-9
                if wanted >= <double>room:
                    add = room
                else:
                    add = <long long>ceil(wanted)
                    if add < 1:
                        add = 1
                if self.plan[c] == 0:
                    self.plan_l.push_back(c)
                self.plan[c] += add
                if self.budgets:
                    self._spend(c, add)
                fired = self.fires[c]
                for s in range(self.sl0[c], self.sl0[c + 1]):
                    amount = self.produced[s]
                    if amount > 0:
                        p = self.slot_place[s]
                        if not self._is_target(c, p) or p == place:
                            if not self.supply_t[p]:
                                self.supply_t[p] = 1
                                self.supply_l.push_back(p)
                            self.supply[p] = self.supply[p] + amount / fired * add
                self._queue_preconditions(c, self.plan[c], qp, qk)
                self._queue_output_needs(c, place, pymin(per, deficit / add), qp, qk)
                deficit -= per * add

    cdef long long _room(self, int c, long long room) noexcept:
        """`Relaxation._room`: fewer firings of c in the plan if a conserved place it spends has
        not that many tokens left."""
        cdef int j, p
        cdef double w, left
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        for j in range(self.cs0[c], self.cs0[c + 1]):
            if not self.cs_cons[j]:
                continue
            p = self.cs_place[j]
            w = self.cs_cval[j] if self.cs_hasc[j] else self.k.bound(self.cs_expr[j], hi, lo, False)
            if w > 0 and hi[p] != INFINITY:
                left = floor((hi[p] - self.spent[p]) / w + 1e-9)
                if left < room:
                    room = <long long>left
        return room

    cdef void _spend(self, int c, long long add) noexcept:
        cdef int j, p
        cdef double w
        cdef double* hi = &self.hi[0]
        cdef double* lo = &self.lo[0]
        for j in range(self.cs0[c], self.cs0[c + 1]):
            if not self.cs_cons[j]:
                continue
            p = self.cs_place[j]
            w = self.cs_cval[j] if self.cs_hasc[j] else self.k.bound(self.cs_expr[j], hi, lo, False)
            if w > 0 and hi[p] != INFINITY:
                if not self.spent_t[p]:
                    self.spent_t[p] = 1
                    self.spent_l.push_back(p)
                self.spent[p] = self.spent[p] + w * add

    cdef bint _is_target(self, int c, int p) noexcept:
        cdef int j
        for j in range(self.tf0[c], self.tf0[c + 1]):
            if self.tf_dst[j] == p:
                return True
        return False

    cdef void _record(self, int slot, vector[int]& dl, vector[int]& batch_c, vector[double]& batch_k,
                      vector[int]& on_l):
        cdef int p, s
        self.h_dp[slot].clear(); self.h_da[slot].clear(); self.h_fc[slot].clear(); self.h_fk[slot].clear()
        self.h_os[slot].clear(); self.h_oa[slot].clear()
        for p in dl:
            self.h_dp[slot].push_back(p)
            self.h_da[slot].push_back(self.delta[p])
        for s in range(<int>batch_c.size()):
            self.h_fc[slot].push_back(batch_c[s])
            self.h_fk[slot].push_back(batch_k[s])
        for s in on_l:
            self.h_os[slot].push_back(s)
            self.h_oa[slot].push_back(self.outnow[s])

    def evaluate(self, marking, bint omega=True):
        """(h, hmax, plan [(tid, n)], layers, jumps, capped_by); h is None when inf; capped_by
        (`HResult.capped_by`): "layers" when the layer limit (`max_layers`, `relaxed.MAX_LAYERS`)
        stopped it, "extrapolation" when the period's extrapolation found nothing to unblock while
        a place still grew and the goal may still grow (`_goal_may_grow`): inf proves nothing; "fires"
        when a count reached `fires_cap` (h is given, its plan is a guide).
        `omega`: with the pumps."""
        cdef NetKernel k = self.k
        cdef int i, p, c, j, s, b0, b1, slot, r, u
        cdef int npu = len(self.pu_ids) if omega else 0
        cdef int pending = npu
        cdef bint ready
        cdef long long layer = 0, computed = 0, jumps = 0
        cdef double kk, skip
        cdef int quiet = 0
        cdef bint new
        cdef double v, amount, w, periods
        cdef vector[int] agenda, nxt, batch_c, dl, on_l, alive, drained
        cdef vector[double] batch_k
        cdef vector[int] late_c, late_j
        cdef vector[double] late_a
        cdef bint have_alive = False
        cdef double* hi
        cdef double* lo
        cdef object result = None
        cdef bint inf = False
        cdef int capped = 0
        for key, value in marking.items():
            k._place(key)
        self._grow()
        hi = &self.hi[0]
        lo = &self.lo[0]
        self.stamp += 1
        for key, value in marking.items():
            p = k.index[key]
            v = <double>value
            self.lo[p] = v
            self.hi[p] = v
            if not self.hi_t[p]:
                self.hi_t[p] = 1
                self.hi_l.push_back(p)
        for c in self.unanchored:
            self._add(c, agenda)
        for key, value in marking.items():
            if <double>value > 0:
                self._release(k.index[key], <double>value, agenda)
        self.h_head = 0
        self.h_len = 0
        while self.hi[self.goal] < 1:
            if computed >= self.max_layers:
                inf = True
                capped = 1
                break
            layer += 1
            computed += 1
            batch_c.clear(); batch_k.clear()
            self._late_growth(late_c, late_j, late_a)
            for c in agenda:
                if not self._alive(c):
                    continue
                kk = self._attempt(c, &b0, &b1)
                if kk > 0:
                    batch_c.push_back(c)
                    batch_k.push_back(kk)
                else:
                    for j in range(b0, b1):
                        self._block(self.blk[j], c)
            if batch_c.size() == 0 and late_c.size() == 0:
                inf = True
                break
            dl.clear(); on_l.clear()
            new = False
            self.stamp += 1  # outnow marks for this layer
            for i in range(<int>late_c.size()):
                j = late_j[i]
                amount = late_a[i]
                self._delta(self.ou_place[j], amount, dl)
                s = self.ou_slot[j]
                self.produced[s] = self.produced[s] + amount
                self.outnow_mark[s] = self.stamp
                on_l.push_back(s)
                self.outnow[s] = amount
            for i in range(<int>batch_c.size()):
                c = batch_c[i]
                kk = batch_k[i]
                self._fired(c)
                for j in range(self.ou0[c], self.ou0[c + 1]):
                    w = self.ou_cval[j] if self.ou_hasc[j] else k.bound(self.ou_expr[j], hi, lo, True)
                    amount = w * kk
                    if amount > 0:
                        p = self.ou_place[j]
                        self._delta(p, amount, dl)
                        s = self.ou_slot[j]
                        self.produced[s] = self.produced[s] + amount
                        if self.outnow_mark[s] != self.stamp:
                            self.outnow_mark[s] = self.stamp
                            on_l.push_back(s)
                            self.outnow[s] = 0.0
                        self.outnow[s] = self.outnow[s] + amount
                for j in range(self.tf0[c], self.tf0[c + 1]):
                    p = self.tf_src[j]
                    # every transfer of the layer reads what its source held before the layer (the
                    # order of the batch changes nothing); the source counts as moved after it
                    amount = self.hi[p] - self.moved[p]
                    if amount > 0:
                        drained.push_back(p)
                        self._delta(self.tf_dst[j], amount, dl)
                        s = self.tf_slot[j]
                        self.produced[s] = self.produced[s] + amount
                        if self.outnow_mark[s] != self.stamp:
                            self.outnow_mark[s] = self.stamp
                            on_l.push_back(s)
                            self.outnow[s] = 0.0
                        self.outnow[s] = self.outnow[s] + amount
                self.fires[c] += kk
                if kk > self.peak[c]:
                    self.peak[c] = kk
                if self.first[c] == -1:
                    self.first[c] = layer
                    new = True
            for p in drained:
                if not self.moved_t[p]:
                    self.moved_t[p] = 1
                    self.moved_l.push_back(p)
                self.moved[p] = self.hi[p]
            drained.clear()
            self.stamp += 1
            nxt.clear()
            for c in batch_c:
                self._add(c, nxt)
            for p in dl:
                self._hi_add(p, self.delta[p])
                if self.blocked_t_flag[p]:
                    for c in self.blocked[p]:
                        self._add(c, nxt)
                    self.blocked[p].clear()
                    self.blocked_t_flag[p] = 0
                self._release(p, self.hi[p], nxt)
            if new and pending > 0:
                for u in range(npu):
                    if self.pu_on[u]:
                        continue
                    ready = True
                    for j in range(self.pu_c0[u], self.pu_c0[u + 1]):
                        if self.fires[self.pu_c[j]] <= 0:
                            ready = False
                            break
                    if not ready:
                        continue
                    # every move of the pump has fired: it can run any number of times
                    self.pu_on[u] = 1
                    pending -= 1
                    for j in range(self.pu_p0[u], self.pu_p0[u + 1]):
                        p = self.pu_p[j]
                        if self.grown[p] == 0:
                            self.grown[p] = u + 1
                            self.grown_l.push_back(p)
                        if not self.hi_t[p]:
                            self.hi_t[p] = 1
                            self.hi_l.push_back(p)
                        self.hi[p] = INFINITY
                        if self.blocked_t_flag[p]:
                            for c in self.blocked[p]:
                                self._add(c, nxt)
                            self.blocked[p].clear()
                            self.blocked_t_flag[p] = 0
                        self._release(p, INFINITY, nxt)
            agenda.swap(nxt)
            # history (a deque of the last `period` layers)
            if self.h_len < self.period:
                slot = (self.h_head + self.h_len) % self.period
                self.h_len += 1
            else:
                slot = self.h_head
                self.h_head = (self.h_head + 1) % self.period
            self._record(slot, dl, batch_c, batch_k, on_l)
            for p in dl:
                self.delta[p] = 0.0
                self.delta_t[p] = 0
            quiet = 0 if new else quiet + 1
            if quiet >= self.period and self.hi[self.goal] < 1:
                if not have_alive:
                    for c in range(self.NC):
                        if self._alive(c):
                            alive.push_back(c)
                    have_alive = True
                periods = self._periods(alive)
                if periods == INFINITY:
                    inf = True
                    # a proof only when the period grew nothing or nothing leads to the goal now
                    if self._grew() and self._goal_may_grow(alive):
                        capped = 2
                    break
                if periods > 1:
                    skip = floor(periods) - 1
                    for r in range(self.h_len):
                        slot = (self.h_head + r) % self.period
                        for j in range(<int>self.h_dp[slot].size()):
                            self._hi_add(self.h_dp[slot][j], self.h_da[slot][j] * skip)
                        for j in range(<int>self.h_fc[slot].size()):
                            self.fires[self.h_fc[slot][j]] += self.h_fk[slot][j] * skip
                        for j in range(<int>self.h_os[slot].size()):
                            s = self.h_os[slot][j]
                            self.produced[s] = self.produced[s] + self.h_oa[slot][j] * skip
                    layer = self._capped(<double>layer + skip * self.period)
                    jumps += 1
                    self.stamp += 1
                    agenda.clear()
                    for c in alive:
                        self._add(c, agenda)
                    self._clear_blocked()
                self.h_len = 0
                self.h_head = 0
                quiet = 0
        if not inf:
            self._extract(0)
            steps = []
            cost = 0
            capped = 3 if layer >= self.fires_cap else 0
            for c in self.c_l:
                if self.fires[c] >= <double>self.fires_cap:
                    capped = 3
            for c in self.plan_l:
                if c >= self.NC:
                    steps.append((self.pu_ids[c - self.NC], 1))  # a pump: one action
                    cost += 1
                    continue
                n = self.plan[c]
                steps.append((self.tids[c], n))
                if self.c_batch[c]:
                    cost += <long long>ceil(<double>n / (self.peak[c] if self.peak[c] > 1 else 1))
                else:
                    cost += n
            if cost >= self.fires_cap:
                cost = self.fires_cap
                capped = 3
            result = (cost, float(layer), steps, computed, jumps, "fires" if capped == 3 else "")
        else:
            result = (None, None, [], computed, jumps,
                      "layers" if capped == 1 else "extrapolation" if capped == 2 else "")
        self._reset()
        return result

    cdef inline void _delta(self, int p, double amount, vector[int]& dl) noexcept:
        if not self.delta_t[p]:
            self.delta_t[p] = 1
            dl.push_back(p)
        self.delta[p] = self.delta[p] + amount

    cdef void _reset(self) noexcept:
        cdef int p, c, i
        for p in self.hi_l:
            self.hi[p] = 0.0; self.lo[p] = 0.0; self.hi_t[p] = 0
        self.hi_l.clear()
        for p in self.moved_l:
            self.moved[p] = 0.0; self.moved_t[p] = 0
        self.moved_l.clear()
        for p in self.spent_l:
            self.spent[p] = 0.0; self.spent_t[p] = 0
        self.spent_l.clear()
        for p in self.supply_l:
            self.supply[p] = 0.0; self.supply_t[p] = 0
        self.supply_l.clear()
        for p in self.need_l:
            self.need[p] = 0.0; self.need_t[p] = 0
        self.need_l.clear()
        for p in self.released_l:
            self.released[p] = 0
        self.released_l.clear()
        self._clear_blocked()
        for c in self.v_l:
            self.verdict[c] = -1
        self.v_l.clear()
        for c in self.c_l:
            self.fires[c] = 0; self.peak[c] = 0; self.first[c] = -1; self.plan[c] = 0
            for i in range(self.sl0[c], self.sl0[c + 1]):
                self.produced[i] = 0.0
        self.c_l.clear()
        self.plan_l.clear()
        for i in self.cond_l:
            self.held[i] = -1
        self.cond_l.clear()
        for p in self.grown_l:
            self.grown[p] = 0
        self.grown_l.clear()
        for i in range(<int>self.pu_on.size()):
            self.pu_on[i] = 0


from libc.math cimport fabs


def marking_key(object marking):
    """`search.marking_key`: the same tuple (places with tokens, sorted, values rounded to 6
    places), built without the generator. A float with an integral value rounds to itself."""
    cdef list items = []
    cdef double x
    for k, v in marking.items():
        x = <double>v
        if fabs(x) > 1e-9:
            if type(v) is float and x == floor(x) and fabs(x) < 4503599627370496.0:
                items.append((k, v))
            else:
                items.append((k, round(v, 6)))
    items.sort()
    return tuple(items)
