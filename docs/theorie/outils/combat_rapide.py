"""Solveur rapide du jeu de combat pur (14.10) : élagage des blocages dominés, recherche gagné/nul/perdu
avec alpha-bêta et table de transposition indépendante de l'horizon, ordre des coups en portefeuille,
tour de victoire par dichotomie sur l'horizon. Mêmes règles que combat_pur.py."""
import itertools, functools, sys
from combat_pur import C, kw, can_block, resolve_group, canon, BIG
sys.setrecursionlimit(100000)

def block_assignments_pruned(atk, dfd, prune=True):
    opts = [[-1] + [i for i, a in enumerate(atk) if can_block(d, a)] for d in dfd]
    # single blockers that kill the attacker and survive (only outcome)
    solo = {}
    if prune:
        for i, a in enumerate(atk):
            solo[i] = {j for j, d in enumerate(dfd) if can_block(d, a) and
                       resolve_group(a, (d,)) == ((True, frozenset(), 0),)}
    for asg in itertools.product(*opts):
        ok = True
        for i, a in enumerate(atk):
            k = asg.count(i)
            if 'menace' in kw(a) and k == 1: ok = False; break
            if prune and k >= 2 and any(asg[j] == i for j in solo[i]): ok = False; break
        if ok: yield asg

@functools.lru_cache(maxsize=None)
def combat_table(atk, dfd, prune=True):
    table = set()
    for asg in block_assignments_pruned(atk, dfd, prune):
        groups = [tuple(j for j, x in enumerate(asg) if x == i) for i in range(len(atk))]
        per = [resolve_group(atk[i], tuple(dfd[j] for j in groups[i])) for i in range(len(atk))]
        res = set()
        for combo in itertools.product(*per):
            dmg = 0; dead = set(); surv = []
            for i, (dies, S, tr) in enumerate(combo):
                if groups[i]: dmg += tr; dead |= {groups[i][k] for k in S}
                else: dmg += atk[i][0]
                if not dies: surv.append(atk[i])
            res.add((dmg, canon(d for j, d in enumerate(dfd) if j not in dead), canon(surv)))
        table.add(frozenset(res))
    return tuple(tuple(r) for r in table)

STATS = {'nodes': 0}
class Budget(Exception): pass
EXACT, LOWER, UPPER = 0, 1, 2

class Game:
    def __init__(self, sched0, sched1, horizon=40, prune=True, order=True, passive=()):
        self.passive = set(passive); self.n = 0; self.limit = float('inf')
        self.sched = (sched0, sched1); self.H = horizon; self.prune = prune; self.order = order
        self.last = max([0] + list(sched0) + list(sched1))
        self.tt = {}

    def start(self, life0=20, life1=20, board0=(), board1=()):
        self.root = (0, life0, life1, canon((c, 0) for c in board0), canon((c, 0) for c in board1))
        return self.ab(*self.root, -1, 1)

    def ab(self, ply, l0, l1, b0, b1, alpha, beta):
        h = self.H - ply
        if h <= 0: return 0
        act = ply % 2; turn = ply // 2 + 1
        key = (act, turn if turn <= self.last else 0, l0, l1, b0, b1)
        e = self.tt.get(key)
        if e is not None:
            v, hu, flag = e
            if v == 1 and flag != UPPER and hu <= h: return 1      # proven win: holds for a longer horizon
            if v == -1 and flag != LOWER and hu <= h: return -1    # proven loss
            if hu >= h and v == 0:                                 # "no forced result" holds for a shorter horizon
                if flag == EXACT: return 0
                if flag == UPPER: beta = min(beta, 0)
                if flag == LOWER: alpha = max(alpha, 0)
                if alpha >= beta: return 0
        a0, b0_ = alpha, beta
        v = self._ab(ply, l0, l1, b0, b1, alpha, beta)
        flag = EXACT if a0 < v < b0_ else (LOWER if v >= b0_ else UPPER)
        self.tt[key] = (v, h, flag)
        return v

    def _ab(self, ply, l0, l1, b0, b1, alpha, beta):
        STATS['nodes'] += 1
        self.n += 1
        if self.n > self.limit: raise Budget()
        act = ply % 2; maxi = act == 0
        lifes = (l0, l1); boards = (b0, b1)
        sick = [c for c, s in boards[act] if s == 2]
        ready = [c for c, s in boards[act] if s != 2]
        oppU = canon(c for c, s in boards[1 - act] if s != 1)
        oppT = [c for c, s in boards[1 - act] if s == 1]
        arrivals = self.sched[act].get(ply // 2 + 1, [])
        nR = len(ready); seen = set()
        if act in self.passive: nR = 0
        strong = sorted(range(1, 1 << nR), key=lambda m: -sum(ready[i][0] for i in range(nR) if m >> i & 1))
        if not self.order: masks = range(1 << nR)
        elif self.order == 'pass': masks = [0] + strong
        else: masks = strong + [0]
        best = -2 if maxi else 2
        for mask in masks:
            atk = canon(ready[i] for i in range(nR) if mask >> i & 1)
            if atk in seen: continue
            seen.add(atk)
            home = [ready[i] for i in range(nR) if not mask >> i & 1]
            table = combat_table(atk, oppU, self.prune)
            if self.order:  # defender: try assignments letting the least damage through first
                table = sorted(table, key=lambda res: min(r[0] for r in res))
            # value of this attack = min over defender assignments of max over attacker damage choices
            a2, b2 = alpha, beta
            worst = 2 if maxi else -2
            for results in table:
                bestc = -2 if maxi else 2
                for dmg, survD, survA in results:
                    nl = lifes[1 - act] - dmg
                    if nl <= 0:
                        v = 1 if maxi else -1
                    else:
                        newopp = canon([(c, 0) for c in survD] + [(c, 1) for c in oppT])
                        newme = canon([(c, 0) for c in home] + [(c, 0) for c in sick] +
                                      [(c, 0 if 'vigilance' in kw(c) else 1) for c in survA] + [(c, 2) for c in arrivals])
                        if maxi: v = self.ab(ply + 1, l0, nl, newme, newopp, a2, b2)
                        else: v = self.ab(ply + 1, nl, l1, newopp, newme, a2, b2)
                    if maxi:
                        bestc = max(bestc, v)
                        if bestc >= b2 or bestc == 1: break
                    else:
                        bestc = min(bestc, v)
                        if bestc <= a2 or bestc == -1: break
                # defender picks the assignment worst for the attacker
                if maxi:
                    worst = min(worst, bestc); b2 = min(b2, worst)
                    if worst <= alpha: break
                else:
                    worst = max(worst, bestc); a2 = max(a2, worst)
                    if worst >= beta: break
            if maxi:
                best = max(best, worst); alpha = max(alpha, best)
            else:
                best = min(best, worst); beta = min(beta, best)
            if alpha >= beta: break
        return best

def solve_wdl(b0, b1, life0=20, life1=20, horizon=40, sched=({}, {}), **kw_):
    g = Game(sched[0], sched[1], horizon, **kw_)
    return g.start(life0, life1, b0, b1)

def solve_full(b0, b1, life0=20, life1=20, horizon=40, sched=({}, {}), **kw_):
    """Returns (wdl, turn string)."""
    v = solve_wdl(b0, b1, life0, life1, horizon, sched, **kw_)
    if v == 0: return 0, 'pat'
    lo, hi = 1, horizon          # smallest horizon h with the same result
    while lo < hi:
        mid = (lo + hi) // 2
        if solve_wdl(b0, b1, life0, life1, mid, sched, **kw_) == v: hi = mid
        else: lo = mid + 1
    d = lo - 1                   # win happens at ply d
    return v, f"{'J1' if v > 0 else 'J2'} gagne au tour {d // 2 + 1} de {'J1' if d % 2 == 0 else 'J2'}"


def solve_fast(b0, b1, life0=20, life1=20, horizon=40, sched=({}, {})):
    """Pat certificate first: if neither player can force a win against a passive opponent
    (one who only blocks), the full game is a pat. Otherwise full search."""
    w1 = solve_wdl(b0, b1, life0, life1, horizon, sched, passive=(1,))
    if w1 != 1:
        w2 = solve_wdl(b0, b1, life0, life1, horizon, sched, passive=(0,))
        if w2 != -1:
            return 0
    return solve_wdl(b0, b1, life0, life1, horizon, sched)


def solve_portfolio(b0, b1, life0=20, life1=20, horizon=40, sched=({}, {}), start=5000):
    """Alternate the two move orders with a doubling node budget; first to finish wins."""
    lim = start
    while True:
        for order in ('pass', 'win'):
            g = Game(sched[0], sched[1], horizon, order=order); g.limit = lim
            try:
                return g.start(life0, life1, b0, b1)
            except Budget:
                pass
        lim *= 2

def solve_turn(b0, b1, life0=20, life1=20, horizon=40, sched=({}, {})):
    v = solve_portfolio(b0, b1, life0, life1, horizon, sched)
    if v == 0: return 0, 'pat'
    lo, hi = 1, horizon
    while lo < hi:
        mid = (lo + hi) // 2
        if solve_portfolio(b0, b1, life0, life1, mid, sched) == v: hi = mid
        else: lo = mid + 1
    d = lo - 1
    return v, f"{'J1' if v > 0 else 'J2'} gagne au tour {d // 2 + 1} de {'J1' if d % 2 == 0 else 'J2'}"
