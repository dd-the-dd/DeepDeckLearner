"""Damage that gets through a block declaration, read from the net's block primitives.

The proof search asks one question of a combat: how much damage does the defender take if it
blocks to take the least? This module answers it without playing the combat out, as a sum of
contributions, each read from how the net encodes one block primitive (`petri_combat.py`):

| Primitive | How the net encodes it | Function |
|---|---|---|
| unblocked attacker | its `hit` transitions add its power to the defender's life lost | `unblocked` |
| evasion (flying against no flier or reach, unblockable, protection, a kind that can't block) | no `block` transition for the pair | `evasion` |
| one blocker | a `block` that takes the attacker and one creature | `single_block` |
| menace | every `block` of the attacker takes two creatures | `menace` |
| more blockers on one attacker | a `block` that reads the attacker kind as blocked and takes one creature (`#help`) | `join` |
| at most one blocker | no join for the attacker, or a join guarded on its counter (`ctr:`) | `blocker_cap` |
| can't block for now | a `prohibition` guard on a block | `cant_block` |
| trample | the attacker's `strike` of a blocked pair sends its excess over the blockers' toughness left to the defender | `trample` |

`CombatModel` is the composition for one attacking player: per attacker kind, its blocks and
its damage arcs. `damage_through` reads a marking in which blocks are declared; `strongest`
searches the declarations for the ones that let the least through. Which block is legal is
never decided here: a block is fired on the net, or it is not made.

**Unknown primitive, no bound.** Each attacker kind's arcs are checked against the shapes above
(`CombatModel.unknown`). Anything else that touches its combat gives a reason to abstain, named
after what was met: a block with a cost or a guard of another shape (`guard:<place>`), a block
that feeds a trigger (`blockTrigger`), a first or double strike on either side (`firstStrike`),
infect (`infect`), a blocker that gains its controller life (`lifelink`), a move that reads the
attacker as blocked (`blockedEffect`), a damage weight that is no linear expression (`damage`),
a block requirement (`mustBlock`, told by the search). `CombatModel.abstains` gives the reason
at a marking, None when every attacking kind is understood: the caller then has no bound and
does what it did without one.

The numbers only order the search's work (`damage_through.py`): the net's own combat stays the
judge of every reply.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .petri import ORDER, Guard, Lin, PetriNet, Transition, phase_place

BLOCK_OUTPUTS = ("pair:", "owedA:", "owedB:", "owedH:", "blockedKind:", "blocking:", "firstB:", "help:",
                 "helped:", "helpTough:")
"""The places a block writes in `petri_combat.py`: a block that writes another feeds something
this module does not read (a block trigger)."""
COMBAT_KINDS = frozenset({"block", "strike", "die", "assign", "hit", "pass"})
"""The transitions that may read an attacker as blocked without changing what the bound reads."""
CONTROL_RESETS = ("drawing:",)
"""The places the control net makes every priority move reset (a draw in progress)."""
EPS = 1e-9


# -- one function per primitive -------------------------------------------------------------------


def _creatures(t: Transition) -> float:
    """The creatures a block takes from the defender's battlefield."""
    return sum(w.constant() or 0.0 for place, w in t.inputs if place.startswith("bf:"))


def _attacker(t: Transition) -> str | None:
    """The attacker place (`atk:`) a block takes its attacker from, None for a join."""
    return next((place for place, _ in t.inputs if place.startswith("atk:")), None)


def single_block(t: Transition) -> bool:
    """One creature blocks one attacker: the block takes the attacker and one creature."""
    return t.kind == "block" and _attacker(t) is not None and _creatures(t) == 1


def menace(t: Transition) -> bool:
    """Menace: the block takes the attacker and two creatures (the net has no block of it by one)."""
    return t.kind == "block" and _attacker(t) is not None and _creatures(t) == 2


def join(t: Transition) -> bool:
    """One more creature on an attacker already blocked: the block reads the attacker kind as
    blocked (`blockedKind:`) and takes one creature, no attacker."""
    return t.kind == "block" and _attacker(t) is None and _creatures(t) == 1 and \
        any(place.startswith("blockedKind:") for place, _ in t.reads)


def blocker_cap(guard: Guard) -> bool:
    """"Can't be blocked by more than one creature" while a counter is on the attacker: the
    guard on a join that closes it once the kind's counter place (`ctr:`) holds a token. (The
    static form has no join at all: nothing to recognise.)"""
    return guard.place.startswith("ctr:") and guard.op == "<="


def cant_block(guard: Guard) -> bool:
    """A creature that can't block for now: a `prohibition` guard on its block."""
    return guard.family == "prohibition"


def evasion(net: PetriNet, player: str, kind: str) -> list[Transition]:
    """The first blocks the net has for attacker `kind` of `player`, in id order: a blocker kind
    with none here cannot block it (flying against no flier or reach, unblockable, protection, a
    creature that can't block). An empty list: nothing can block it."""
    place = f"atk:{player}:{kind}"
    return sorted((t for t in net.transitions.values() if t.kind == "block" and _attacker(t) == place),
                  key=lambda t: t.id)


def joins(net: PetriNet, player: str, kind: str) -> list[Transition]:
    """The joins the net has for attacker `kind` of `player` (`join`), in id order."""
    read = f"blockedKind:{player}:{kind}"
    return sorted((t for t in net.transitions.values() if join(t) and any(place == read for place, _ in t.reads)),
                  key=lambda t: t.id)


def _hurt(net: PetriNet, player: str) -> tuple[str, str]:
    defender = next(p for p in net.players if p != player)
    return f"lifeLost:{defender}", f"poison:{defender}"


def unblocked(net: PetriNet, player: str, kind: str) -> list[Lin] | str:
    """What one unblocked attacker of `kind` deals the defender: the weight of each of its `hit`
    transitions on the defender's life lost. A reason (`CombatModel.unknown`) when a hit is not
    of the plain shape."""
    life, poison = _hurt(net, player)
    sources = {f"atk:{player}:{kind}", f"struck:{player}:{kind}"}
    first = phase_place(player, "firstStrikeDamage")
    out: list[Lin] = []
    for t in net.transitions.values():
        if t.kind != "hit" or not any(place in sources for place, _ in t.inputs):
            continue
        if any(place == first for place, _ in t.reads):
            return "firstStrike"
        for place, weight in t.outputs:
            if place == poison:
                return "infect"
            if place == life:
                if not isinstance(weight, Lin):
                    return "damage"
                out.append(weight)
    return out


def trample(net: PetriNet, player: str, kind: str) -> list[tuple[str, Lin]] | str:
    """What one blocked attacker of `kind` still deals the defender: per pair place, the weight
    of its `strike` on the defender's life lost (the power less the toughness left of the pair's
    blockers and of the creatures that joined, `helpTough:`). Empty without trample. A reason
    when a strike is not of the plain shape."""
    life, poison = _hurt(net, player)
    first = phase_place(player, "firstStrikeDamage")
    out: list[tuple[str, Lin]] = []
    for t in net.transitions.values():
        if t.kind != "strike" or t.side != player:
            continue
        pair = next((place for place, _ in t.reads if net.pairs.get(place) == (player, kind)), None)
        if pair is None:
            continue
        if any(place == first for place, _ in t.reads):
            return "firstStrike"
        for place, weight in t.outputs:
            if place == poison:
                return "infect"
            if place == life:
                if not isinstance(weight, Lin):
                    return "damage"
                out.append((pair, weight))
    return out


def _block_shape(t: Transition) -> str | None:
    """Why block `t` is none of the primitives above, None when it is one."""
    is_join = join(t)
    if not (single_block(t) or menace(t) or is_join):
        return "block"
    if t.generic is not None or t.max_fires is not None or t.transfers or \
            any(not place.startswith(CONTROL_RESETS) for place in t.resets):
        return "blockCost"
    if any(not place.startswith(("atk:", "bf:")) for place, _ in t.inputs):
        return "blockCost"
    if any(not place.startswith(BLOCK_OUTPUTS) for place, _ in t.outputs):
        return "blockTrigger"
    for guard in t.guards:
        if guard.family == ORDER or cant_block(guard) or (is_join and blocker_cap(guard)):
            continue  # (an `order` guard only puts the block after a draw that waits)
        return "guard:" + guard.place.split(":", 1)[0]
    return None


def _blockers_strikes(net: PetriNet, player: str, kind: str) -> str | None:
    """Why the blockers' strikes on attacker `kind` change what the bound reads, None when they
    do not: a first strike kills before the attacker's damage, a life gain moves the life total."""
    defender = next(p for p in net.players if p != player)
    first = phase_place(player, "firstStrikeDamage")
    marked = f"dmg:{player}:{kind}"
    for t in net.transitions.values():
        if t.kind != "strike" or t.side != defender or not any(place == marked for place, _ in t.outputs):
            continue
        if any(place == first for place, _ in t.reads):
            return "firstStrike"
        if any(place == f"lifeGained:{defender}" for place, _ in t.outputs):
            return "lifelink"
    return None


def _blocked_effect(net: PetriNet, player: str, kind: str) -> bool:
    """Whether a move outside combat's own (`COMBAT_KINDS`) reads attacker `kind` as blocked."""
    heads = (f"pair:{player}:{kind}:", f"blockedKind:{player}:{kind}")
    for t in net.transitions.values():
        if t.kind in COMBAT_KINDS:
            continue
        places = [place for place, _ in (*t.inputs, *t.reads)] + [g.place for g in t.guards]
        if any(place.startswith(heads[0]) or place == heads[1] for place in places):
            return True
    return False


# -- the composition ------------------------------------------------------------------------------


@dataclass
class AttackerArcs:
    """One attacker kind's part of the bound."""

    place: str
    """Its attackers not blocked yet (`atk:`)."""
    blocks: list[Transition] = field(default_factory=list)
    """Its first blocks (`evasion`), then its joins."""
    hits: list[Lin] = field(default_factory=list)
    strikes: list[tuple[str, Lin]] = field(default_factory=list)
    unknown: str | None = None
    """Why the bound abstains when this kind attacks, None when every arc is understood."""


class CombatModel:
    """`player`'s combat as the bound reads it: each attacker kind's blocks and damage arcs."""

    def __init__(self, net: PetriNet, player: str, *, must_block: bool = False) -> None:
        self.net = net
        self.player = player
        self.must_block = must_block
        """The net has a block requirement for this combat: the defender is not free to choose."""
        self.attackers: dict[str, AttackerArcs] = {}
        sources = {place for t in net.transitions.values() if t.kind == "attack" and t.side == player
                   for place, _ in t.outputs if place.startswith("atk:")}
        for place in sorted(sources):
            kind = place.split(":", 2)[2]
            arcs = AttackerArcs(place, [*evasion(net, player, kind), *joins(net, player, kind)])
            hits, strikes = unblocked(net, player, kind), trample(net, player, kind)
            arcs.unknown = next((reason for reason in map(_block_shape, arcs.blocks) if reason), None)
            if isinstance(hits, str):
                arcs.unknown = arcs.unknown or hits
            else:
                arcs.hits = hits
            if isinstance(strikes, str):
                arcs.unknown = arcs.unknown or strikes
            else:
                arcs.strikes = strikes
            arcs.unknown = arcs.unknown or _blockers_strikes(net, player, kind) or \
                ("blockedEffect" if _blocked_effect(net, player, kind) else None)
            self.attackers[place] = arcs
        life = _hurt(net, player)[0]
        self.riders: list[Lin] = []
        """Damage that lands with the first unblocked hit, whichever attacker makes it (the pumps
        until end of turn kept per player): each `hit` that takes no attacker."""
        self.rider_unknown = False
        for t in net.transitions.values():
            if t.kind == "hit" and t.side == player and not any(
                    place.startswith(("atk:", "struck:")) for place, _ in t.inputs):
                for place, weight in t.outputs:
                    if place == life and isinstance(weight, Lin):
                        self.riders.append(weight)
                    elif place == life:
                        self.rider_unknown = True

    def attacking(self, marking: Mapping[str, float]) -> list[AttackerArcs]:
        """The attacker kinds in this combat: unblocked, or blocked in a pair."""
        return [arcs for arcs in self.attackers.values()
                if marking.get(arcs.place, 0.0) > 0 or any(marking.get(pair, 0.0) > 0 for pair, _ in arcs.strikes)
                or marking.get("blockedKind:" + arcs.place[4:], 0.0) > 0]

    def abstains(self, marking: Mapping[str, float]) -> str | None:
        """Why there is no bound at `marking` (a primitive's name), None when there is one."""
        if self.must_block:
            return "mustBlock"
        attacking = self.attacking(marking)
        for arcs in attacking:
            if arcs.unknown is not None:
                return arcs.unknown
        if self.rider_unknown and attacking:
            return "damage"
        return None

    def damage_through(self, marking: Mapping[str, float]) -> float:
        """The damage the defender takes from this combat as `marking` declares it: each unblocked
        attacker's hits, each blocked attacker's excess over its blockers (`trample`), and what
        lands with the first unblocked hit. Only where `abstains` is None."""
        total = 0.0
        free = False
        for arcs in self.attackers.values():
            count = marking.get(arcs.place, 0.0)
            if count > 0:
                free = True
                for weight in arcs.hits:
                    total += count * weight.value(marking)
            for pair, weight in arcs.strikes:
                blocked = marking.get(pair, 0.0)
                if blocked > 0:
                    total += blocked * weight.value(marking)
        if free:
            for weight in self.riders:
                total += weight.value(marking)
        return total

    def strongest(self, marking: Mapping[str, float], limit: int) -> list[tuple[float, tuple[str, ...]]]:
        """The block declarations that let the least damage through, the least first (among
        equals the fewest blocks): (damage through, the blocks' ids in the order to fire them,
        first blocks before joins). At most `limit`; the empty declaration is not listed.

        A beam over the net's own blocks: from each declaration kept, every enabled block that
        lowers the damage is tried, and the `2 * limit` best go on (at least 4). The search is
        greedy, so the least listed is an upper bound on the true least; it never lists a
        declaration the net does not allow, and a block that stops nothing is not added."""
        order = [t for arcs in self.attacking(marking) for t in arcs.blocks]
        order.sort(key=lambda t: (join(t), t.id))
        at = {t.id: i for i, t in enumerate(order)}
        width = max(4, 2 * limit)
        beam: list[tuple[float, tuple[str, ...], dict[str, float]]] = [(self.damage_through(marking), (), dict(marking))]
        found: dict[tuple[str, ...], float] = {}
        for _ in range(64):
            reached: dict[tuple[str, ...], tuple[float, dict[str, float]]] = {}
            for value, chosen, current in beam:
                for t in order:
                    if not self.net.enabled(current, t):
                        continue
                    key = tuple(sorted((*chosen, t.id), key=at.__getitem__))
                    if key in reached or key in found:
                        continue
                    child = self.net.fire(current, t)
                    through = self.damage_through(child)
                    if through < value - EPS:
                        reached[key] = (through, child)
            if not reached:
                break
            ranked = sorted(reached.items(), key=lambda item: (item[1][0], item[0]))
            for key, (through, _) in ranked:
                found[key] = through
            beam = [(through, key, child) for key, (through, child) in ranked[:width]]
        best = sorted(found.items(), key=lambda item: (item[1], len(item[0]), item[0]))[:limit]
        return [(through, key) for key, through in best]
