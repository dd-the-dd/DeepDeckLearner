"""Exact solver, pure combat game with known arrival schedules (curves).

Player 0 is on the play. Ply k: active = k % 2, it is that player's turn number k//2+1.
Turn: untap active's creatures; active declares attackers among its creatures that are
not summoning sick; defender blocks with untapped creatures; attacker divides damage;
first-strike step then regular step; then the active player's arrivals for that turn
enter (post-combat main: they could not attack anyway) and can block next ply.
Value from player 0's view: +(BIG-ply_of_win), -(BIG-ply_of_loss), 0 = no result by horizon.
"""
import itertools, functools, sys
sys.setrecursionlimit(100000)
BIG = 1000

def C(p, t, *kw):
    return (p, t, tuple(sorted(kw)))

def kw(c): return c[2]

def can_block(b, a):
    return not ('flying' in kw(a) and not ('flying' in kw(b) or 'reach' in kw(b)))

def lethal(a, b):
    return 1 if 'deathtouch' in kw(a) else b[1]

@functools.lru_cache(maxsize=None)
def resolve_group(att, blockers):
    """outcomes the attacker may choose: (att_dies, frozenset killed idx, trample dmg)"""
    if not blockers:
        return ((False, frozenset(), att[0]),)
    P, n = att[0], len(blockers)
    feas = []
    for r in range(n, -1, -1):
        for S in itertools.combinations(range(n), r):
            need = sum(lethal(att, blockers[i]) for i in S)
            if need <= P:
                feas.append((frozenset(S), P - need))
    maxi = [f for f in feas if not any(f[0] < g[0] for g in feas)]
    out = set()
    fs_att = 'first' in kw(att)
    for S, spare in maxi:
        tr = spare if ('trample' in kw(att) and len(S) == n) else 0
        fsb = [b for b in blockers if 'first' in kw(b)]
        hit = lambda bs: (sum(b[0] for b in bs), any('deathtouch' in kw(b) and b[0] > 0 for b in bs))
        if fs_att:
            # attacker and first-strike blockers hit in step 1; others hit in step 2 if alive
            alive = [b for i, b in enumerate(blockers) if i not in S and 'first' not in kw(b)]
            d1, t1 = hit(fsb)
            d2, t2 = hit(alive)
            dies = (d1 + d2 >= att[1]) or t1 or t2
            out.add((dies, S, tr))
        else:
            d1, t1 = hit(fsb)
            if d1 >= att[1] or t1:
                out.add((True, frozenset(), 0))
                continue
            d, t = hit(blockers)
            out.add((d >= att[1] or t, S, tr))
    return tuple(out)

def block_assignments(atk, dfd):
    opts = [[-1] + [i for i, a in enumerate(atk) if can_block(d, a)] for d in dfd]
    for asg in itertools.product(*opts):
        if all(not ('menace' in kw(a) and asg.count(i) == 1) for i, a in enumerate(atk)):
            yield asg

def canon(xs):
    return tuple(sorted(xs))

class GameSimple:
    def __init__(self, sched0, sched1, horizon=40):
        # sched: dict turn -> list of creatures (turn numbers from 1)
        self.sched = (sched0, sched1)
        self.H = horizon
        self.solve = functools.lru_cache(maxsize=None)(self._solve)

    def start(self, life0=20, life1=20, board0=(), board1=()):
        b0 = canon((c, 0) for c in board0)   # (creature, status) status 0 ready, 1 tapped, 2 sick
        b1 = canon((c, 0) for c in board1)
        return self.solve(0, life0, life1, b0, b1)

    def _solve(self, ply, l0, l1, b0, b1):
        if ply >= self.H:
            return 0
        act = ply % 2
        lifes = [l0, l1]; boards = [b0, b1]
        mine = [c for c, s in boards[act]]                      # untap all, sickness ends
        sick = [c for c, s in boards[act] if s == 2]
        ready = [c for c, s in boards[act] if s != 2]
        opp_untapped = [c for c, s in boards[1 - act] if s != 1]
        opp_tapped = [c for c, s in boards[1 - act] if s == 1]
        sign = 1 if act == 0 else -1
        arrivals = self.sched[act].get(ply // 2 + 1, [])
        best = None
        nR = len(ready)
        seen = set()
        for mask in range(1 << nR):
            atk = tuple(sorted(ready[i] for i in range(nR) if mask >> i & 1))
            if atk in seen: continue
            seen.add(atk)
            home = [ready[i] for i in range(nR) if not mask >> i & 1]
            worst = None
            for asg in block_assignments(atk, opp_untapped):
                groups = [tuple(j for j, x in enumerate(asg) if x == i) for i in range(len(atk))]
                per = [resolve_group(atk[i], tuple(opp_untapped[j] for j in groups[i])) for i in range(len(atk))]
                bestc = None
                for combo in itertools.product(*per):
                    dmg = 0; dead = set(); surv_atk = []
                    for i, (dies, S, tr) in enumerate(combo):
                        if groups[i]:
                            dmg += tr; dead |= {groups[i][k] for k in S}
                        else:
                            dmg += atk[i][0]
                        if not dies:
                            surv_atk.append(atk[i])
                    nl = lifes[1 - act] - dmg
                    if nl <= 0:
                        v = sign * (BIG - ply)
                    else:
                        newopp = canon([(c, 0) for j, c in enumerate(opp_untapped) if j not in dead] + [(c, 1) for c in opp_tapped])
                        newme = canon([(c, 0) for c in home] + [(c, 0) for c in sick] +
                                      [(c, 0 if 'vigilance' in kw(c) else 1) for c in surv_atk] +
                                      [(c, 2) for c in arrivals])
                        nl_ = [0, 0]; nl_[act] = lifes[act]; nl_[1 - act] = nl
                        nb = [None, None]; nb[act] = newme; nb[1 - act] = newopp
                        v = self.solve(ply + 1, nl_[0], nl_[1], nb[0], nb[1])
                    if bestc is None or sign * v > sign * bestc: bestc = v
                if worst is None or sign * bestc < sign * worst: worst = bestc
                if best is not None and sign * worst <= sign * best: break
            if best is None or sign * worst > sign * best: best = worst
        return best

def verdict(v):
    if v == 0: return 'pat'
    ply = BIG - abs(v)
    who = 'J1' if v > 0 else 'J2'
    return f'{who} gagne au tour {ply // 2 + 1} de {"J1" if ply % 2 == 0 else "J2"}'


# --- version rapide : tables de combat en cache ---

@functools.lru_cache(maxsize=None)
def combat_table(atk, dfd):
    """atk, dfd: sorted tuples. Returns tuple over block assignments of tuples of distinct
    results (dmg, surviving defenders tuple, surviving attackers tuple)."""
    table = []
    for asg in block_assignments(atk, dfd):
        groups = [tuple(j for j, x in enumerate(asg) if x == i) for i in range(len(atk))]
        per = [resolve_group(atk[i], tuple(dfd[j] for j in groups[i])) for i in range(len(atk))]
        res = set()
        for combo in itertools.product(*per):
            dmg = 0; dead = set(); surv = []
            for i, (dies, S, tr) in enumerate(combo):
                if groups[i]:
                    dmg += tr; dead |= {groups[i][k] for k in S}
                else:
                    dmg += atk[i][0]
                if not dies: surv.append(atk[i])
            res.add((dmg, canon(d for j, d in enumerate(dfd) if j not in dead), canon(surv)))
        table.append(tuple(res))
    # remove duplicate assignments
    return tuple(set(table))

class Game:
    def __init__(self, sched0, sched1, horizon=40):
        self.sched = (sched0, sched1); self.H = horizon
        self.solve = functools.lru_cache(maxsize=None)(self._solve)
    def start(self, life0=20, life1=20, board0=(), board1=()):
        return self.solve(0, life0, life1, canon((c, 0) for c in board0), canon((c, 0) for c in board1))
    def _solve(self, ply, l0, l1, b0, b1):
        if ply >= self.H: return 0
        act = ply % 2; sign = 1 if act == 0 else -1
        lifes = (l0, l1); boards = (b0, b1)
        sick = [c for c, s in boards[act] if s == 2]
        ready = [c for c, s in boards[act] if s != 2]
        oppU = canon(c for c, s in boards[1 - act] if s != 1)
        oppT = [c for c, s in boards[1 - act] if s == 1]
        arrivals = self.sched[act].get(ply // 2 + 1, [])
        best = None; seen = set(); nR = len(ready)
        masks = sorted(range(1 << nR), key=lambda m: -bin(m).count('1'))
        for mask in masks:
            atk = canon(ready[i] for i in range(nR) if mask >> i & 1)
            if atk in seen: continue
            seen.add(atk)
            home = [ready[i] for i in range(nR) if not mask >> i & 1]
            worst = None
            for results in combat_table(atk, oppU):
                bestc = None
                for dmg, survD, survA in results:
                    nl = lifes[1 - act] - dmg
                    if nl <= 0:
                        v = sign * (BIG - ply)
                    else:
                        newopp = canon([(c, 0) for c in survD] + [(c, 1) for c in oppT])
                        newme = canon([(c, 0) for c in home] + [(c, 0) for c in sick] +
                                      [(c, 0 if 'vigilance' in kw(c) else 1) for c in survA] + [(c, 2) for c in arrivals])
                        if act == 0: v = self.solve(ply + 1, l0, nl, newme, newopp)
                        else: v = self.solve(ply + 1, nl, l1, newopp, newme)
                    if bestc is None or sign * v > sign * bestc: bestc = v
                if worst is None or sign * bestc < sign * worst: worst = bestc
                if best is not None and sign * worst <= sign * best: break
            if best is None or sign * worst > sign * best: best = worst
        return best

def solve_board(b0, b1, life0=20, life1=20, horizon=40):
    return Game({}, {}, horizon).start(life0, life1, b0, b1)

def pv(game, life0=20, life1=20, board0=(), board1=(), maxply=12):
    """Principal variation: list of (ply, attackers, damage) along an optimal line."""
    from combat2 import kw
    state = (0, life0, life1, canon((c, 0) for c in board0), canon((c, 0) for c in board1))
    line = []
    target = game.solve(*state)
    while state[0] < min(maxply, game.H):
        ply, l0, l1, b0, b1 = state
        act = ply % 2; sign = 1 if act == 0 else -1
        lifes = (l0, l1); boards = (b0, b1)
        sick = [c for c, s in boards[act] if s == 2]; ready = [c for c, s in boards[act] if s != 2]
        oppU = canon(c for c, s in boards[1 - act] if s != 1); oppT = [c for c, s in boards[1 - act] if s == 1]
        arrivals = game.sched[act].get(ply // 2 + 1, [])
        val = game.solve(*state); chosen = None
        nR = len(ready)
        for mask in sorted(range(1 << nR), key=lambda m: bin(m).count('1')):
            atk = canon(ready[i] for i in range(nR) if mask >> i & 1)
            home = [ready[i] for i in range(nR) if not mask >> i & 1]
            worst = None; wnext = None
            for results in combat_table(atk, oppU):
                bestc = None; bnext = None
                for dmg, survD, survA in results:
                    nl = lifes[1 - act] - dmg
                    if nl <= 0: v = sign * (BIG - ply); nxt = None
                    else:
                        newopp = canon([(c, 0) for c in survD] + [(c, 1) for c in oppT])
                        newme = canon([(c, 0) for c in home] + [(c, 0) for c in sick] + [(c, 0 if 'vigilance' in kw(c) else 1) for c in survA] + [(c, 2) for c in arrivals])
                        nxt = (ply + 1, l0, nl, newme, newopp) if act == 0 else (ply + 1, nl, l1, newopp, newme)
                        v = game.solve(*nxt)
                    if bestc is None or sign * v > sign * bestc: bestc, bnext = v, (nxt, dmg, survD, survA)
                if worst is None or sign * bestc < sign * worst: worst, wnext = bestc, bnext
            if worst == val: chosen = (atk, wnext); break
        atk, (nxt, dmg, survD, survA) = chosen
        line.append((ply, 'J%d' % (act + 1), [f'{c[0]}/{c[1]}' for c in atk], dmg))
        if nxt is None: break
        state = nxt
    return line
