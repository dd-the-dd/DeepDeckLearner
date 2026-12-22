"""Where a subgoal comes from: what would have to change for an all-out attack to be lethal.

The subgoal planner (`subgoal.py`) looks for a way to reach a condition; this module proposes the
conditions. It asks the combat bound (`combat_bound.py`) how much an all-out attack from here
deals against the block that lets the least through. When that falls short of the defender's
life, each block primitive has one generator (`GENERATORS`) that reads, from the net's own block
and damage arcs, the conditions that would close the gap:

| Primitive | Subgoal proposed |
|---|---|
| `unblocked` | an attacker strong enough, with nothing left that can block it; or enough of the pumps that land with the first unblocked hit |
| `evasion` | the same for a kind of the attacker's card that fewer creatures can block (it gained flying, say) |
| `menace` | the same for a kind only two creatures can block together: at most one of them left |
| `single_block` | so few untapped creatures able to block that the attackers they leave alone are lethal |
| `trample` | the attacker's power over the toughness left in front of it: all its possible blockers together, or each one alone when only one may block it |
| `blocker_cap` | the guard that lets a second creature join the block closed, and then the `trample` condition for each blocker alone |
| `cant_block` | a prohibition guard on a block, true now, made false |

A subgoal is a list of `Guard`s over the places of the main phase, all of which must hold. It is
neither sufficient (the opponent then blocks otherwise) nor claimed to be necessary: the planner
only looks for it, and the proof search judges each position reached.

**Unknown primitive, no subgoal.** Where the bound abstains (`CombatModel.abstains`) nothing is
proposed; a kind whose arcs the bound does not read is left out; a guard whose right side is not
linear has no opposite here. Each is counted under its name. First and double strike and the block
triggers the bound reads change the numbers in these conditions, not their shape
(`Shortfall.excess`). `join` has no generator: one more creature on an attacker matters only
through `trample` and `blocker_cap`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from .adversarial import AndOrSearch
from .block_answers import block_parts
from .combat_bound import AttackerArcs, blocker_cap, cant_block, join, menace
from .petri import Guard, Lin, Transition

BIG = 1e6
"""The weight that switches a guard off (as the net's own guards use it)."""
LOW = -1e12
"""The floor of a linear form that may go negative."""
NOTHING = "subgoal:zero"
"""A place that never holds a token: the left side of a condition on a linear form alone."""


@dataclass(frozen=True)
class Subgoal:
    """Conditions to reach before combat, all together."""

    primitive: str
    label: str
    conditions: tuple[Guard, ...]

    def reached(self, marking: Mapping[str, float]) -> bool:
        return all(g.holds(marking) for g in self.conditions)


# -- linear forms and conditions ------------------------------------------------------------------


def add(a: Lin, b: Lin, scale: float = 1.0) -> Lin:
    """a + scale * b, with no floor."""
    terms: dict[str, float] = {}
    for coef, place, _ in a.terms:
        terms[place] = terms.get(place, 0.0) + coef
    for coef, place, _ in b.terms:
        terms[place] = terms.get(place, 0.0) + scale * coef
    return Lin(a.const + scale * b.const, tuple((c, p, False) for p, c in terms.items() if c), LOW)


def at_least(form: Lin, need: float) -> Guard:
    """`form` >= `need`."""
    return Guard(NOTHING, ">=", add(Lin(need), form, -1.0))


def at_most(places: Iterable[str], count: float) -> Guard:
    """The tokens of `places` together <= `count`."""
    return Guard(NOTHING, ">=", Lin(-count, tuple((1.0, p, False) for p in places), LOW))


def negated(guard: Guard) -> Guard | None:
    """The opposite of a guard on whole tokens, None when its right side is not linear."""
    if not isinstance(guard.rhs, Lin):
        return None
    step = 1.0 if guard.op == "<=" else -1.0
    rhs = Lin(guard.rhs.const + step, guard.rhs.terms, guard.rhs.floor + step)
    return Guard(guard.place, ">=" if guard.op == "<=" else "<=", rhs)


# -- the shortfall --------------------------------------------------------------------------------


class Shortfall:
    """An all-out attack from a position, against the block that lets the least through."""

    def __init__(self, search: AndOrSearch, marking: Mapping[str, float]) -> None:
        self.net = search.net
        self.player = search.player
        self.opponent = search.opponent
        self.marking = marking
        self.model = search._combat_model()
        self.abstained: Counter[str] = Counter()
        self.missing = 0.0
        """The damage the attack lacks to be lethal (0: lethal, or no attack to read)."""
        self._snapshots = self._damage_snapshots()
        position = search._blocks_position(marking)
        if position is None:
            return
        reason = self.model.abstains(position)
        if reason is not None:
            self.abstained[reason] += 1
            return
        self.attacking = self.model.attacking(position)
        self.count = {arcs.place: position.get(arcs.place, 0.0) for arcs in self.attacking}
        declared: Mapping[str, float] = position
        self.least = self.model.damage_through(position)
        best = self.model.strongest(position, 1)
        if best and best[0][0] < self.least:
            self.least = best[0][0]
            for tid in best[0][1]:
                declared = self.net.fire(declared, tid)
        self.declared = self.model.resolved(declared)
        them = self.opponent
        self.life = position.get(f"startLife:{them}", 0.0) + position.get(f"lifeGained:{them}", 0.0) \
            - position.get(f"lifeLost:{them}", 0.0)
        self.missing = max(0.0, self.life - self.least)

    def _damage_snapshots(self) -> dict[str, str]:
        """The places my passes set to another place's count (the damage marked on a blocker as
        the damage step begins): before combat, the other place is the one to read."""
        out: dict[str, str] = {}
        for t in self.net.transitions.values():
            if t.kind != "pass" or not t.id.startswith(f"pass:{self.player}:"):
                continue
            for place, weight in t.outputs:
                if place in t.resets and isinstance(weight, Lin) and weight.const == 0 and \
                        len(weight.terms) == 1 and weight.terms[0][0] == 1:
                    out[place] = weight.terms[0][1]
        return out

    def _now(self, form: Lin) -> Lin:
        """A damage weight on the main phase's places."""
        return Lin(form.const, tuple((c, self._snapshots.get(p, p), h) for c, p, h in form.terms), LOW)

    def kind(self, arcs: AttackerArcs) -> str:
        return arcs.place.split(":", 2)[2]

    def variants(self, arcs: AttackerArcs) -> list[AttackerArcs]:
        """The kinds the attacker's card may be (`arcs` first): a pump, a counter or a keyword
        gained moves a creature to another kind. Those the bound cannot read are counted."""
        card = self.net.kinds[(self.player, self.kind(arcs))]["card"]
        out = [arcs]
        for other in self.model.attackers.values():
            if other is arcs or self.net.kinds.get((self.player, self.kind(other)), {}).get("card") != card:
                continue
            if other.unknown is not None:
                self.abstained[other.unknown] += 1
                continue
            out.append(other)
        return out

    def present(self, arcs: AttackerArcs) -> Guard:
        """One creature of the kind untapped on my side."""
        return Guard(f"bf:{self.player}:{self.kind(arcs)}", ">=", Lin(1.0))

    def power(self, arcs: AttackerArcs) -> Lin:
        total = Lin(0.0, (), LOW)
        for weight in arcs.hits:
            total = add(total, self._now(weight))
        return total

    def need(self, arcs: AttackerArcs) -> float:
        """What one attacker of the kind must get through, the others dealing what they do now."""
        through = sum(self.declared.get(arcs.place, 0.0) * w.value(self.declared) for w in arcs.hits)
        through += self.model.tramples(arcs, self.declared)
        return self.missing + through / max(1.0, self.count.get(arcs.place, 1.0))

    def first_blocks(self, arcs: AttackerArcs) -> list[Transition]:
        return [t for t in arcs.blocks if not join(t)]

    def blockers(self, arcs: AttackerArcs) -> list[str]:
        """The places of the creatures the net lets block the kind."""
        return sorted({f"bf:{self.opponent}:{b}" for t in self.first_blocks(arcs) for b in block_parts(t)[3]})

    def excess(self, arcs: AttackerArcs) -> dict[str, Lin]:
        """Per creature that may block the kind alone, by its place: what still tramples over, in
        every damage step together (none in the second one when that creature's first strike kills
        the attacker as it is now), with what the block's own triggers add."""
        out: dict[str, Lin] = {}
        for t in self.first_blocks(arcs):
            names = block_parts(t)[3]
            made = {p: w.value(self.marking) for p, w in t.outputs}
            strikes = [over for over in arcs.strikes if over.pair in made]
            if len(names) != 1 or not strikes:
                continue
            killed = arcs.killed_first(self.marking, made)
            total = Lin(0.0, (), LOW)
            for over in strikes:
                if over.first or not killed:
                    total = add(total, self._now(self._triggered(over.weight, made)))
            out[f"bf:{self.opponent}:{names[0]}"] = total
        return out

    def _triggered(self, form: Lin, made: Mapping[str, float]) -> Lin:
        """A damage weight once the bounded triggers of a block (`made`: what it puts, by place)
        have resolved: their constant bonuses on the places it reads."""
        gained: dict[str, float] = {}
        for trigger, bonuses in self.model.effects.fed.items():
            for place, amount in bonuses.items():
                gained[place] = gained.get(place, 0.0) + amount * made.get(trigger, 0.0)
        return Lin(form.const + sum(c * gained.get(p, 0.0) for c, p, _ in form.terms), form.terms, form.floor)

    def capped(self, arcs: AttackerArcs) -> bool:
        """Only one creature may block the kind now: no join, or each one closed by its cap."""
        joins = [t for t in arcs.blocks if join(t)]
        return all(any(blocker_cap(g) and not g.holds(self.marking) for g in t.guards) for t in joins)


# -- one generator per primitive ------------------------------------------------------------------


def _alone(gap: Shortfall, arcs: AttackerArcs, variant: AttackerArcs, primitive: str, left: float) -> Subgoal:
    """`variant` unblocked (at most `left` creatures able to block it) and strong enough."""
    need = gap.need(arcs)
    return Subgoal(primitive, f"{gap.kind(variant)} unblocked for {need:g}",
                   (gap.present(variant), at_most(gap.blockers(variant), left), at_least(gap.power(variant), need)))


def _by_blockers(gap: Shortfall, primitive: str) -> list[Subgoal]:
    """The attackers of every kind sorted by who can block them: `primitive`'s own."""
    able = {place for arcs in gap.model.attackers.values() for place in gap.blockers(arcs)}
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            two = any(menace(t) for t in gap.first_blocks(variant))
            found = "menace" if two else "evasion" if set(gap.blockers(variant)) < able else "unblocked"
            if found == primitive:
                out.append(_alone(gap, arcs, variant, primitive, 1.0 if two else 0.0))
    return out


def unblocked_goals(gap: Shortfall) -> list[Subgoal]:
    out = _by_blockers(gap, "unblocked")
    blockers = sorted({p for arcs in gap.attacking for p in gap.blockers(arcs)})
    attackers = sum(gap.count.values())
    for rider in gap.model.riders:
        # pumps kept per player land with the first unblocked hit: one attacker must get past
        form = gap._now(rider)
        out.append(Subgoal("unblocked", "the pumps on an unblocked attacker",
                           (at_least(form, form.value(gap.marking) + gap.missing), at_most(blockers, attackers - 1))))
    return out


def evasion_goals(gap: Shortfall) -> list[Subgoal]:
    return _by_blockers(gap, "evasion")


def menace_goals(gap: Shortfall) -> list[Subgoal]:
    return _by_blockers(gap, "menace")


def single_block_goals(gap: Shortfall) -> list[Subgoal]:
    """How many blockers the attack can face and still be lethal, each stopping the most it can."""
    total = 0.0
    stops: list[tuple[int, float]] = []
    """Per attacker that can be blocked: (the creatures it takes, the damage that stops)."""
    legal: set[str] = set()
    for arcs in gap.attacking:
        power = gap.power(arcs).value(gap.marking)
        count = int(gap.count[arcs.place])
        total += count * power
        here = [p for p in gap.blockers(arcs) if gap.marking.get(p, 0.0) > 0]
        if not here:
            continue
        legal |= set(gap.blockers(arcs))
        over = [max(0.0, form.value(gap.marking)) for place, form in gap.excess(arcs).items() if place in here]
        size = 2 if any(menace(t) for t in gap.first_blocks(arcs)) else 1
        stops += [(size, power - min(over, default=0.0))] * count
    blockers = int(sum(gap.marking.get(p, 0.0) for p in legal))
    if total < gap.life or not stops:
        return []  # not lethal even with nobody to block
    best = [0.0] * (blockers + 1)
    for size, stopped in stops:
        for n in range(blockers, size - 1, -1):
            best[n] = max(best[n], best[n - size] + stopped)
    left = max(n for n in range(blockers + 1) if total - best[n] >= gap.life)
    if left >= blockers:
        return []  # the count alone does not explain the shortfall (creatures joining a trampler's block)
    return [Subgoal("single_block", f"at most {left} creatures able to block", (at_most(sorted(legal), left),))]


def _over_each(gap: Shortfall, variant: AttackerArcs, need: float) -> tuple[Guard, ...]:
    """`need` goes over whichever creature blocks `variant` alone: per kind that may, none of it
    left untapped or enough excess over it (one guard, as the net writes such a choice)."""
    return tuple(Guard(place, "<=", Lin(BIG * (form.const - need + 1.0),
                                        tuple((BIG * c, p, False) for c, p, _ in form.terms), 0.0))
                 for place, form in sorted(gap.excess(variant).items()))


def trample_goals(gap: Shortfall) -> list[Subgoal]:
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            excess = gap.excess(variant)
            if not excess:
                continue
            need = gap.need(arcs)
            if gap.capped(variant):
                over = _over_each(gap, variant, need)
            else:
                # they may all block it: its power less the toughness of every creature able to
                power = gap.power(variant)
                walls = tuple((-max(0.0, add(power, form, -1.0).value(gap.marking)), place, False)
                              for place, form in sorted(excess.items()))
                over = (at_least(add(power, Lin(0.0, walls, LOW)), need),)
            out.append(Subgoal("trample", f"{gap.kind(variant)} tramples over for {need:g}",
                               (gap.present(variant), *over)))
    return out


def blocker_cap_goals(gap: Shortfall) -> list[Subgoal]:
    out = []
    for arcs in gap.attacking:
        for variant in gap.variants(arcs):
            caps: dict[str, Guard] = {}
            for t in variant.blocks:
                if join(t):
                    caps.update({repr(g): g for g in t.guards if blocker_cap(g) and g.holds(gap.marking)})
            if not caps or not gap.excess(variant):
                continue
            for _, cap in sorted(caps.items()):
                closed = negated(cap)
                if closed is None:
                    gap.abstained["blocker_cap"] += 1
                    continue
                need = gap.need(arcs)
                out.append(Subgoal("blocker_cap", f"one blocker at most on {gap.kind(variant)}, over it for {need:g}",
                                   (gap.present(variant), closed, *_over_each(gap, variant, need))))
    return out


def cant_block_goals(gap: Shortfall) -> list[Subgoal]:
    guards: dict[str, Guard] = {}
    for arcs in gap.attacking:
        for t in arcs.blocks:
            if all(gap.marking.get(p, 0.0) >= (w.constant() or 0.0) for p, w in t.inputs if p.startswith("bf:")):
                guards.update({repr(g): g for g in t.guards if cant_block(g) and g.holds(gap.marking)})
    opposite = []
    for _, guard in sorted(guards.items()):
        closed = negated(guard)
        if closed is None:
            gap.abstained["cant_block"] += 1
            continue
        opposite.append(closed)
    out = [Subgoal("cant_block", f"{g.place} forbids a block", (g,)) for g in opposite]
    if len(opposite) > 1:
        out.append(Subgoal("cant_block", "every such block forbidden", tuple(opposite)))
    return out


GENERATORS: dict[str, Callable[[Shortfall], list[Subgoal]]] = {
    "unblocked": unblocked_goals,
    "evasion": evasion_goals,
    "menace": menace_goals,
    "single_block": single_block_goals,
    "trample": trample_goals,
    "blocker_cap": blocker_cap_goals,
    "cant_block": cant_block_goals,
}
"""Block primitive (`combat_bound.py`) -> the subgoals it proposes for a shortfall."""


def propose(search: AndOrSearch, marking: Mapping[str, float]) -> tuple[list[Subgoal], Counter[str]]:
    """The subgoals at a main-phase position that do not hold yet, in the generators' order, and
    what the generators abstained on (by primitive)."""
    gap = Shortfall(search, marking)
    if gap.missing <= 0:
        return [], gap.abstained
    goals = [goal for make in GENERATORS.values() for goal in make(gap) if not goal.reached(marking)]
    return goals, gap.abstained
