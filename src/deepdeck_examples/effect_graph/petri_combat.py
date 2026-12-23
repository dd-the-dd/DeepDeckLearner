"""Combat in the rules net: attacks, blocks, damage and the deaths it causes.

Owns the attack and block declarations, the block requirements and restrictions, the damage
strikes (first strike, double strike, trample, deathtouch, lifelink, infect and wither), damage
prevention, and what the passes out of the combat steps reset.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from .petri_kinds import (
    ALL_MUST_BLOCK,
    BLOCKS_ONLY_FLYERS,
    COUNTER_DAMAGE,
    DESTROYS_DAMAGED,
    LIFE_ON_DAMAGE,
    MUST_BE_BLOCKED,
    power_of,
    protected_colors,
    toughness_left,
    toughness_of,
)
from .petri_net import ORDER, Expr, Guard, Least, Lin, PetriNet, Transition, const, tokens
from .petri_zones import BATTLEFIELD_ZONES, COMBAT_SCRATCH, phase_place

FIRST_STRIKE_PASS = "#firstStrike"
"""The suffix of the pass out of declare blockers into the first-strike damage step (`add_control_net`)."""


def first_strikers_in_combat(net: PetriNet) -> list[str]:
    """The places that hold a creature with first strike or double strike in combat as the
    declare-blockers step ends: an unblocked or a blocked attacker (`atk`, its BlockedBy pair)
    and a blocker (`blocking`), for every kind with either keyword (CR 510.4)."""
    out: list[str] = []
    for (side, kind), info in net.kinds.items():
        if {"firstStrike", "doubleStrike"} & set(info["keywords"]):
            out += [place for place in (f"atk:{side}:{kind}", f"blocking:{side}:{kind}") if place in net.places]
    out += [place for place, (side, kind) in net.pairs.items()
            if {"firstStrike", "doubleStrike"} & set(net.kinds[(side, kind)]["keywords"])]
    return sorted(set(out))


def defender_of(net: PetriNet, player: str) -> str:
    """Who a player's creatures attack: the next player (the opponent, with two)."""
    index = net.players.index(player)
    return net.players[(index + 1) % len(net.players)]


def _gains_life(keywords: Iterable[str]) -> bool:
    """Its damage adds to its controller's life: lifelink, or an Aura's lifegain on it."""
    return "lifelink" in keywords or LIFE_ON_DAMAGE in keywords


def _doom(net: PetriNet, q: str, kind: str, dealt: Expr, keywords: frozenset[str]) -> list[tuple[str, Expr]]:
    """The pending destruction a striker with `DESTROYS_DAMAGED` leaves the creature it deals
    damage to (none for no damage)."""
    if DESTROYS_DAMAGED not in keywords or "indestructible" in net.kinds[(q, kind)]["keywords"]:
        return []
    return [(net.place(f"doom:{q}:{kind}", "rule", q), Least(const(1), dealt))]


def _strike_steps(keywords: frozenset[str]) -> tuple[str, ...]:
    if "doubleStrike" in keywords:
        return ("firstStrikeDamage", "combatDamage")
    if "firstStrike" in keywords:
        return ("firstStrikeDamage",)
    return ("combatDamage",)


def _can_block(attacker: Mapping[str, Any], blocker: Mapping[str, Any]) -> bool:
    if "unblockable" in attacker["keywords"] or "cantBlock" in blocker["keywords"]:
        return False
    if BLOCKS_ONLY_FLYERS in blocker["keywords"] and "flying" not in attacker["keywords"]:
        return False
    if protected_colors(attacker["keywords"]) & set(blocker.get("colors") or ()):
        return False  # protection from a colour of the blocker's (CR 702.16e)
    if "flying" in attacker["keywords"]:
        return bool({"flying", "reach"} & blocker["keywords"])
    return True


def block_requirements(net: PetriNet, p: str) -> list[Guard]:
    """The declare-blockers step of `p`'s combat ends only once each attacker that must be blocked
    if able is blocked, or no creature that could still block it is left (CR 509.1c): per such
    attacker kind, its unblocked attackers (`atk`) must be 0 while the defender's untapped
    creatures able to block it number one (two with menace) or more. For an attacker that all
    creatures able to block it must block (`ALL_MUST_BLOCK`), besides: once the kind is blocked
    (`blockedKind`), each untapped creature of the defender able to block it is 0 (it joins the
    block, `_add_helper`). `order` guards: they only put the blocks before the pass. A creature
    that blocks another attacker is no longer untapped there, so the defender may use its
    blockers elsewhere (a requirement the defender could still obey by blocking otherwise is not
    enforced here: a sound subset; `close_other_blocks` adds the sure part of it)."""
    q = defender_of(net, p)
    big = 1e6
    out: list[Guard] = []
    for (side, a), info in net.kinds.items():
        if side != p or not MUST_BE_BLOCKED & info["keywords"] or "cantAttack" in info["keywords"]:
            continue
        menace = "menace" in info["keywords"]
        alone = "maxOneBlocker" in info["keywords"]
        if menace and alone:
            continue  # it can't be blocked
        able = [b for (side_b, b), binfo in net.kinds.items() if side_b == q and _can_block(info, binfo)]
        if not able:
            continue
        need = 2.0 if menace else 1.0
        out.append(Guard(f"atk:{p}:{a}", "<=", Lin(need * big, tuple((-big, f"bf:{q}:{b}", False) for b in able),
                                                   floor=0.0), ORDER))
        # every able creature joins the block: not when no more than one creature may block it
        # (`maxOneBlocker`, or given by a counter while its source is there, `one_if`)
        if ALL_MUST_BLOCK in info["keywords"] and not alone and \
                not any(keyword == "maxOneBlocker" for keyword, _ in net.counter_grants.get(p, [])):
            blocked = Lin(big, ((-big, f"blockedKind:{p}:{a}", False),), floor=0.0)
            out += [Guard(f"bf:{q}:{b}", "<=", blocked, ORDER) for b in able]
    return out


def close_other_blocks(net: PetriNet) -> None:
    """While a creature that all creatures able to block it must block (`ALL_MUST_BLOCK`) attacks, a
    creature able to block it blocks no attacker without a requirement (CR 509.1c: a declaration
    obeys as many requirements as it can, and blocking the other one obeys one fewer): each such
    block is closed while the kind attacks, blocked or not (`atk`, `blockedKind`).

    Only where it is sure: not for a requirement that takes two blockers (menace) or that a second
    creature may be unable to join (`maxOneBlocker`), nor when the creature's block of it has a
    condition its other block has not (it may then be unable to block it). Blocks of another
    attacker that must be blocked stay open. `order` guards, as `block_requirements`. Run once
    every restriction on blocks is there."""
    blocks = [t for t in net.transitions.values() if t.kind == "block"]
    for p in net.players:
        if any(keyword == "maxOneBlocker" for keyword, _ in net.counter_grants.get(p, [])):
            continue
        lures = [a for (side, a), info in net.kinds.items() if side == p and ALL_MUST_BLOCK in info["keywords"]
                 and not {"menace", "maxOneBlocker"} & info["keywords"]]
        q = defender_of(net, p)
        # blocker place -> (the attacker it must block, the conditions of that block)
        able: dict[str, list[tuple[str, set[str]]]] = {}
        for a in lures:
            for side, b in net.kinds:
                if side == q and (first := net.transitions.get(f"block:{p}:{a}:{q}:{b}")) is not None:
                    able.setdefault(f"bf:{q}:{b}", []).append((a, {repr(g) for g in first.guards if g.family != ORDER}))
        for t in blocks if able else ():
            source = next((place for place, _ in (*t.inputs, *t.reads)
                           if place.startswith((f"atk:{p}:", f"blockedKind:{p}:"))), None)
            if source is None or MUST_BE_BLOCKED & net.kinds[(p, source.split(":", 2)[2])]["keywords"]:
                continue
            here = {repr(g) for g in t.guards}
            closing = sorted({a for place, _ in t.inputs for a, needs in able.get(place, ()) if needs <= here})
            attacking = [f"{zone}:{p}:{a}" for a in closing for zone in ("atk", "blockedKind")]
            if attacking:  # none of them holds a token
                t.guards.append(Guard(attacking[0], "<=", Lin(0.0, tuple((-1.0, place, False) for place in attacking[1:]),
                                                              floor=-1e9), ORDER))


def shielded(net: PetriNet, amount: Expr, recipient: str, source: str, combat: bool) -> Expr:
    """Damage a source of `source`'s deals to player `recipient`, less what the recipient's
    prevention statics take off each damage (CR 615.7: "prevent N of that damage"), at least 0."""
    places = [place for place, combat_only in net.shields.get((recipient, source), []) if combat or not combat_only]
    if not places:
        return amount
    if not isinstance(amount, Lin):
        net.unclassified["replaceDamage:amountNotLinear"] += 1
        return amount
    return Lin(amount.const, (*amount.terms, *((-1.0, place, False) for place in places)), floor=max(0.0, amount.floor))


def add_combat(net: PetriNet) -> None:
    """Combat as tokens of creature kinds. For each kind: `attack` (Untapped -> Attacking,
    spending one of the attacks left, in the declare-attackers step); `hit` per damage step of the
    kind (an unblocked attacker adds its power to the defender's life lost; lifelink to its
    controller's life gained); per pair of an attacker kind and the blocker kinds that may block
    it, the defender's `block` (flying needs flying or reach, menace two blockers), the two
    strikes of a blocked pair (DamageMarked; trample sends the excess on, deathtouch makes any
    damage lethal) and `die` when DamageMarked reaches toughness (urgent, a state-based action).
    First strike and double strike hit in the first-strike damage step. Pumps until end of turn
    (`powerEot`) land with the first unblocked hit of the combat."""
    kinds = dict(net.kinds)
    for (p, a), info in kinds.items():
        if "cantAttack" in info["keywords"]:
            continue  # it can't attack (an Aura's "enchanted creature can't attack")
        if info.get("blank") and not info.get("mayAttack", True):
            # blanked by an attack trigger while its controller defends, until that turn ends: it
            # only blocks (its blocks and its death blocking are the attackers' kinds' moves)
            _add_blocking_deaths(net, p, a, info)
            continue
        q = defender_of(net, p)
        card = info["card"]
        power = power_of(p, a, info)
        net.add(Transition(
            f"attack:{p}:{a}", "attack", p, card, f"{p} attacks with {a}", batch=True,
            inputs=[(f"bf:{p}:{a}", const(1)), (f"attacks:{p}", const(1))],
            reads=[(phase_place(p, "declareAttackers"), const(1))],
            outputs=[(f"atk:{p}:{a}", const(1)), (f"attacked:{p}", const(1))],
        ))
        steps = _strike_steps(info["keywords"])
        lifelink = _gains_life(info["keywords"])
        for i, step in enumerate(steps):
            source = f"atk:{p}:{a}" if i == 0 else f"struck:{p}:{a}"
            target = f"struck:{p}:{a}" if i < len(steps) - 1 else f"done:{p}:{a}"
            net.add(Transition(
                f"hit:{p}:{a}:{step}", "hit", p, card, f"{a} hits {q} ({step})", batch=True,
                urgent=True, priority=1,
                inputs=[(source, const(1))], reads=[(phase_place(p, step), const(1))],
                outputs=[(target, const(1)), (_player_damage(info["keywords"], q), shielded(net, power, q, p, True)),
                         (f"unblockedHits:{p}", const(1)),
                         *([(f"lifeGained:{p}", power)] if lifelink else [])],
            ))
        blockers = [(b, binfo) for (side, b), binfo in kinds.items() if side == q and _can_block(info, binfo)]
        groups: list[tuple[tuple[str, ...], list[Mapping[str, Any]]]] = []
        alone = "maxOneBlocker" in info["keywords"]  # it can't be blocked by more than one creature
        # the same, given while the kind has a +1/+1 counter and the source is there: more than
        # one blocker only while the source is gone or the kind has no counter
        big = 1e6
        one_if = [Guard(net.place(f"ctr:{p}:{a}", "rule", p), "<=", Lin(big, tuple(
            (-big, f"{z}:{p}:{k}", False) for k in (source, *(k for (s, k), i in kinds.items() if s == p and k != source
                                                              and i.get("card") == source and not i.get("blank")))
            for z in BATTLEFIELD_ZONES), floor=-1e9))
                  for keyword, source in net.counter_grants.get(p, []) if keyword == "maxOneBlocker"]
        if "menace" in info["keywords"] and alone:
            pass  # two blockers needed, one allowed: it can't be blocked
        elif "menace" in info["keywords"]:
            for x, (b1, i1) in enumerate(blockers):
                for b2, i2 in blockers[x:]:
                    groups.append(((b1, b2), [i1, i2]))
        else:
            groups = [((b,), [binfo]) for b, binfo in blockers]
        for names, infos in groups:
            _add_blocked_pair(net, p, a, info, q, names, infos, power, steps)
        for b, binfo in blockers if not alone else []:
            _add_helper(net, p, a, info, q, b, binfo, steps, one_if)
        if "trample" in info["keywords"] and blockers and not alone:
            _add_trample_over(net, p, a, info, q, [b for b, _ in blockers])
        _add_blocking_deaths(net, p, a, info)
    for p in net.players:
        q = defender_of(net, p)
        bonus = tokens(f"powerEot:{p}")
        net.add(Transition(
            f"hit:{p}:untilEndOfTurn", "hit", p, None, f"{p}'s pumps hit {q}", urgent=True, priority=1,
            inputs=[(f"powerEot:{p}", bonus)], reads=[(phase_place(p, "combatDamage"), const(1)),
                                                     (f"unblockedHits:{p}", const(1))],
            guards=[Guard(f"powerEot:{p}", ">=", const(1))], outputs=[(f"lifeLost:{q}", bonus)],
        ))
    _indestructible_deaths(net)
    for t in net.transitions.values():
        # a creature dying of its damage takes the -1/-1 counters it was dealt with it
        if t.kind == "die":
            for place, _ in list(t.inputs):
                if place.startswith("dmg:") and f"wilt:{place[4:]}" in net.places:
                    t.resets.append(f"wilt:{place[4:]}")


def _indestructible_deaths(net: PetriNet) -> None:
    """Lethal damage does not destroy an indestructible creature (CR 702.12b), deathtouch or not.
    The damage dealt to it as -1/-1 counters (`wilt`) still leaves it no toughness (CR 704.5f): its
    deaths in combat count that damage alone, and are not there when nothing deals any."""
    for t in list(net.transitions.values()):
        marked = next((p for p, _ in t.inputs if p.startswith("dmg:")), None)
        if t.kind != "die" or marked is None or \
                "indestructible" not in net.kinds[(marked.split(":", 2)[1], marked.split(":", 2)[2])]["keywords"]:
            continue
        del net.transitions[t.id]
        wilt, each = f"wilt:{marked[4:]}", f"dmgEach:{marked[4:]}"
        if wilt not in net.places:
            continue
        guards = [Guard(wilt, g.op, replace(g.rhs, terms=tuple(x for x in g.rhs.terms if x[1] != each)))
                  if g.place == marked and isinstance(g.rhs, Lin) else g for g in t.guards]
        net.add(replace(t, guards=guards, inputs=[(p, tokens(p) if p == marked else w) for p, w in t.inputs]))


def _add_blocking_deaths(net: PetriNet, p: str, a: str, info: Mapping[str, Any]) -> None:
    """A blocker of kind `a` dying of the damage marked on it (`_deaths`)."""
    q = defender_of(net, p)
    for suffix, guards, damage in _deaths(p, a, info, f"blocking:{p}:{a}"):
        net.add(Transition(
            f"die:{p}:{a}:blocking{suffix}", "die", p, info["card"], f"{a} dies blocking", urgent=True, guards=guards,
            inputs=[(f"dmg:{p}:{a}", damage), (f"blocking:{p}:{a}", const(1)), *_dies(p)],
            # it absorbs no more damage from the attacker it blocked (a later damage step)
            outputs=[*_to_graveyard(p, info), (net.place(f"fallen:{q}:{p}:{a}", "combat", q), const(1))],
        ))


def _deaths(p: str, a: str, info: Mapping[str, Any], fellows: str) -> list[tuple[str, list[Guard], Expr]]:
    """The ways a creature of a kind dies of the damage marked on the kind: (id suffix, guards, the
    damage it takes away). Damage beyond lethal leaves with the creature (CR 704.5g, 120.6). The
    kind's damage is one place: the dying creature takes all of it, unless what is marked could
    kill a second creature of the kind in its situation (`fellows` counts them: two blockers of
    the kind, two blocked attackers), then it takes its toughness and leaves the rest."""
    toughness = toughness_left(p, a, info)
    marked = f"dmg:{p}:{a}"
    twice_less = Lin(2 * toughness.const - 1e-6, tuple((2 * c, place, h) for c, place, h in toughness.terms),
                     floor=-1e9)
    twice = Lin(2 * toughness.const, tuple((2 * c, place, h) for c, place, h in toughness.terms), floor=0.0)
    return [("", [Guard(marked, ">=", toughness), Guard(marked, "<=", twice_less)], tokens(marked)),
            ("#alone", [Guard(marked, ">=", twice), Guard(fellows, "<=", const(1))], tokens(marked)),
            ("#more", [Guard(marked, ">=", twice), Guard(fellows, ">=", const(2))], toughness)]


def _dies(side: str) -> list[tuple[str, Expr]]:
    return [(f"creatures:{side}", Least(const(1), tokens(f"creatures:{side}"))),
            (f"perms:{side}", Least(const(1), tokens(f"perms:{side}")))]


def _to_graveyard(side: str, info: Mapping[str, Any]) -> list[tuple[str, Expr]]:
    """A dying card adds to its owner's graveyard and to its card's copies there; an unlisted
    creature only to the count; a token to nothing (it ceases to exist, CR 111.7)."""
    if info.get("token"):
        return []
    out: list[tuple[str, Expr]] = [(f"gy:{side}", const(1))]
    if info["cardCopy"]:
        out.append((f"gy:{side}:{info['card']}", const(1)))
    return out


def _add_blocked_pair(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, names: tuple[str, ...],
                      infos: list[Mapping[str, Any]], power: Lin, steps: tuple[str, ...]) -> None:
    """A pair place `pair:p:a:q:b` (BlockedBy) holds the blocked attacker; `owedA` and `owedB`
    count the strikes still due in this combat."""
    label = "+".join(names)
    pair = net.place(f"pair:{p}:{a}:{q}:{label}", "combat", p)
    net.pairs[pair] = (p, a)
    owed_a = net.place(f"owedA:{p}:{a}:{q}:{label}", "combat", p)
    keywords = info["keywords"]
    first = infos[0]
    # lethal damage counts the damage already marked on the blocker (CR 702.2c, 702.19c)
    tough = toughness_left(q, names[0], first)
    lethal: Lin = const(1.0) if "deathtouch" in keywords else \
        Lin(tough.const, (*tough.terms, (-1.0, f"dmg:{q}:{names[0]}", False)), floor=0.0)
    inputs: list[tuple[str, Expr]] = [(f"atk:{p}:{a}", const(1))]
    outputs: list[tuple[str, Expr]] = [(pair, const(1)), (owed_a, const(len(steps))),
                                       (net.place(f"blockedKind:{p}:{a}", "combat", p), const(1))]
    for b, count in Counter(names).items():
        inputs.append((f"bf:{q}:{b}", const(count)))
        outputs.append((f"blocking:{q}:{b}", const(count)))
        outputs.append((net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p), const(count)))
    for b, binfo in zip(names, infos, strict=True):
        owed_b = net.place(f"owedB:{p}:{a}:{q}:{label}:{b}", "combat", q)
        outputs.append((owed_b, const(len(_strike_steps(binfo["keywords"])))))
    net.add(Transition(
        f"block:{p}:{a}:{q}:{label}", "block", q, net.kinds[(q, names[0])]["card"],
        f"{q} blocks {a} with {label}", batch=True,
        inputs=inputs, reads=[(phase_place(p, "declareBlockers"), const(1))], outputs=outputs,
    ))
    # the attacker's strikes: lethal damage to the first blocker, the excess to the player with trample
    if "deathtouch" in keywords:
        to_blocker: Expr = tough  # any damage is lethal: mark the toughness left
    else:
        to_blocker = Least(power, lethal) if "trample" in keywords else power
    strike_out: list[tuple[str, Expr]] = [(f"dmg:{q}:{names[0]}", to_blocker),
                                          *_doom(net, q, names[0], to_blocker, keywords),
                                          *_counter_damage(net, keywords, q, names[0], to_blocker)]
    if "trample" in keywords:
        # with trample, only what is left once every blocker has lethal damage goes to the player
        # (CR 702.19c): the blockers of the pair (two with menace) and the helpers that joined
        # (`helpTough`); unassigned, the lethal shares past the first blocker's are left out.
        # A blocker's share is its toughness less the damage marked on it, and nothing once it
        # died blocking (a blocker that died in the first-strike step, `fallen`), both as the
        # damage step began (`marked`, `gone`: taken by the passes into the damage steps, so a
        # strike never reads what its own step did). Per kind: a creature of the kind that died
        # blocking another attacker counts too
        shares: list[tuple[float, str, bool]] = []
        base = 0.0
        for b, count in Counter(names).items():
            binfo = infos[names.index(b)]
            unit = 1.0 if "deathtouch" in keywords else float(binfo["toughness"])
            base += count * unit
            shares.append((-unit, net.place(f"gone:{p}:{q}:{b}", "combat", p), False))
            if "deathtouch" not in keywords:
                shares += [(count * c, place, h) for c, place, h in toughness_left(q, b, binfo).terms]
                shares.append((-1.0, net.place(f"marked:{p}:{q}:{b}", "combat", p), False))
        excess = Lin(power.const - base, (*power.terms, *((-c, place, h) for c, place, h in shares),
                                   (-1.0, net.place(f"helpTough:{p}:{a}", "combat", p), False)),
                     floor=0.0)
        strike_out.append((_player_damage(keywords, q), shielded(net, excess, q, p, True)))
    if _gains_life(keywords):
        strike_out.append((f"lifeGained:{p}", power))
    # once its controller has assigned the damage among several blockers (CR 510.1c): all of
    # it to the pool the assigned blockers take from, ahead of the plain strike
    split_out: list[tuple[str, Expr]] = [(f"pool:{p}:{a}", power),
                                         *([(f"lifeGained:{p}", power)] if _gains_life(keywords) else [])]
    for i, step in enumerate(steps):
        # one strike per damage step (double strike: the first-strike step takes one of the two)
        due = [Guard(owed_a, ">=", const(len(steps) - i))]
        net.add(Transition(
            f"strike:{p}:{a}:{q}:{label}:{step}", "strike", p, info["card"], f"{a} strikes {label} ({step})",
            batch=True, urgent=True, priority=1, inputs=[(owed_a, const(1))], guards=list(due),
            reads=[(phase_place(p, step), const(1)), (pair, const(1))], outputs=list(strike_out),
        ))
        net.add(Transition(
            f"strike:{p}:{a}:{q}:{label}:{step}#split", "strike", p, info["card"],
            f"{a} strikes {label} and its helpers ({step})", batch=True, urgent=True, priority=2,
            inputs=[(owed_a, const(1)), (f"split:{p}:{a}", const(1))], guards=list(due),
            reads=[(phase_place(p, step), const(1)), (pair, const(1))], outputs=split_out,
        ))
    # the blockers' strikes on the attacker
    for b, binfo in zip(names, infos, strict=True):
        owed_b = f"owedB:{p}:{a}:{q}:{label}:{b}"
        dealt: Expr = toughness_of(p, a, info) if "deathtouch" in binfo["keywords"] else \
            power_of(q, b, binfo)
        b_steps = _strike_steps(binfo["keywords"])
        for i, step in enumerate(b_steps):
            net.add(Transition(
                f"strike:{q}:{b}:{p}:{a}:{label}:{step}", "strike", q, binfo["card"],
                f"{b} strikes {a} ({step})", batch=True, urgent=True, priority=1, inputs=[(owed_b, const(1))],
                guards=[Guard(owed_b, ">=", const(len(b_steps) - i))],
                reads=[(phase_place(p, step), const(1)), (f"blocking:{q}:{b}", const(1))],
                outputs=[(f"dmg:{p}:{a}", dealt), *_counter_damage(net, binfo["keywords"], p, a, dealt),
                         *([(f"lifeGained:{q}", dealt)] if _gains_life(binfo["keywords"]) else []),
                         *_doom(net, p, a, dealt, binfo["keywords"])],
            ))
    for suffix, guards, damage in _deaths(p, a, info, f"blockedKind:{p}:{a}"):
        net.add(Transition(
            f"die:{p}:{a}:{q}:{label}{suffix}", "die", p, info["card"], f"{a} dies blocked by {label}",
            urgent=True, guards=guards,
            # it leaves the kind's blocked attackers: the last one takes all the damage left
            inputs=[(f"dmg:{p}:{a}", damage), (pair, const(1)), *_dies(p),
                    (f"blockedKind:{p}:{a}", Least(const(1), tokens(f"blockedKind:{p}:{a}")))],
            outputs=_to_graveyard(p, info),
        ))


def _add_helper(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, b: str,
                binfo: Mapping[str, Any], steps: tuple[str, ...], guards: Sequence[Guard] = ()) -> None:
    """A creature joining a block already made (CR 509.1a: any number of creatures may block one
    attacker), and the division of the attacker's damage among its blockers (CR 510.1c).

    One helper block per (attacker kind, blocker kind), not per group of blockers: it reads that
    the attacker kind is blocked, and the helper strikes the attacker like a first blocker. The
    attacker's controller divides the damage: once a helper joined, it may assign a blocker of
    the attacker kind lethal damage or the rest (`assign`, once per blocker of the kind blocking
    that attacker kind: in a pair, `firstB`, or helping, `help`). The search makes all of one
    combat's assignments in one move (`Mover.assignments`, CR 510.1c). An assignment makes the attacker's
    strike put all its damage in a pool, which the assigned blockers take, lethal first; damage
    left in the pool is lost, as if assigned beyond lethal to a blocker, or goes to the player
    with trample.
    Bounded approximation: blocks, assignments and the pool are per kind, so with two attackers of
    one kind blocked, an assignment may land on the other one; a blocker kind takes as many shares
    as creatures of the kind block the attacker kind (any attacker of the kind)."""
    share = const(1.0) if "deathtouch" in info["keywords"] else toughness_left(q, b, binfo)
    help_place = net.place(f"help:{p}:{a}:{q}:{b}", "combat", q)
    owed = net.place(f"owedH:{p}:{a}:{q}:{b}", "combat", q)
    pool = net.place(f"pool:{p}:{a}", "combat", p)
    split = net.place(f"split:{p}:{a}", "combat", p)
    assigned = net.place(f"assigned:{p}:{a}:{q}:{b}", "combat", p)
    first = net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p)
    net.add(Transition(
        f"block:{p}:{a}:{q}:{b}#help", "block", q, binfo["card"], f"{q} also blocks {a} with {b}",
        inputs=[(f"bf:{q}:{b}", const(1))], guards=list(guards),
        reads=[(phase_place(p, "declareBlockers"), const(1)), (f"blockedKind:{p}:{a}", const(1))],
        outputs=[(f"blocking:{q}:{b}", const(1)), (help_place, const(1)),
                 (net.place(f"helped:{p}:{a}", "combat", p), const(1)),
                 # the lethal damage the helper needs before any tramples over (CR 702.19c)
                 *([(net.place(f"helpTough:{p}:{a}", "combat", p), share)]
                   if "trample" in info["keywords"] else []),
                 (owed, const(len(_strike_steps(binfo["keywords"]))))],
    ))
    dealt: Expr = toughness_of(p, a, info) if "deathtouch" in binfo["keywords"] else power_of(q, b, binfo)
    h_steps = _strike_steps(binfo["keywords"])
    for i, step in enumerate(h_steps):
        net.add(Transition(
            f"strike:{q}:{b}:{p}:{a}:help:{step}", "strike", q, binfo["card"], f"{b} strikes {a} ({step})",
            batch=True, urgent=True, priority=1, inputs=[(owed, const(1))],
            # one strike per helper and damage step: the strikes of the later steps stay owed
            guards=[Guard(owed, ">=", Lin(1.0, ((len(h_steps) - i - 1.0, help_place, False),)))],
            reads=[(phase_place(p, step), const(1)), (help_place, const(1)), (f"blocking:{q}:{b}", const(1))],
            outputs=[(f"dmg:{p}:{a}", dealt), *([(f"lifeGained:{q}", dealt)] if _gains_life(binfo["keywords"]) else []),
                     *_doom(net, p, a, dealt, binfo["keywords"]), *_counter_damage(net, binfo["keywords"], p, a, dealt)],
        ))
    deathtouch = "deathtouch" in info["keywords"]
    # lethal damage counts the damage already marked (CR 702.19c, 510.1c), at least 1: the
    # toughness left (less the damage on each creature of the kind), and on one share of the
    # kind per damage step, less the kind's damage on one creature as the step began (`carried`,
    # a snapshot the passes into the damage steps take, spent by that share)
    left = toughness_left(q, b, binfo)
    carried = net.place(f"carried:{p}:{q}:{b}", "combat", p)
    lethal: Expr = const(1.0) if deathtouch else Lin(left.const, (*left.terms, (-1.0, carried, False)), floor=1.0)
    pooled = tokens(pool)
    for mode, priority, taken in (("lethal", 2, Least(pooled, lethal)), ("rest", 1, pooled)):
        spent = [(carried, tokens(carried))] if mode == "lethal" and not deathtouch else []
        # a share per damage step (`take...:step`): a double striker's second strike takes again
        # from the blockers still there, and goes over the ones its first strike killed
        takes = {step: net.place(f"take{mode.title()}:{p}:{a}:{q}:{b}:{step}", "combat", p) for step in steps}
        net.add(Transition(
            f"assign:{p}:{a}:{q}:{b}:{mode}", "assign", p, info["card"],
            f"{a} assigns {mode} damage to {b}",
            reads=[(phase_place(p, "declareBlockers"), const(1)), (f"helped:{p}:{a}", const(1)),
                   (f"blocking:{q}:{b}", const(1))],
            # one share per blocker of the kind blocking this attacker kind (two of a kind
            # blocking take two lethal shares); none for a kind that blocks another attacker
            guards=[Guard(assigned, "<=", Lin(-1.0, ((1.0, first, False), (1.0, help_place, False)),
                                              floor=-1.0))],
            outputs=[(assigned, const(1)), *((take, const(1)) for take in takes.values()),
                     (split, const(len(steps)))],
            provenance={"split": split},
        ))
        for step, take in takes.items():
            net.add(Transition(
                f"take:{p}:{a}:{q}:{b}:{mode}:{step}", "strike", p, info["card"],
                f"{b} takes {mode} damage from {a} ({step})",
                urgent=True, priority=priority, inputs=[(pool, taken), (take, const(1)), *spent],
                reads=[(phase_place(p, step), const(1)), (f"blocking:{q}:{b}", const(1))],
                guards=[Guard(pool, ">=", const(1))],
                outputs=[(f"dmg:{q}:{b}", left if deathtouch else taken),
                         *_counter_damage(net, info["keywords"], q, b,
                                          left if deathtouch else taken)],
            ))


def _add_trample_over(net: PetriNet, p: str, a: str, info: Mapping[str, Any], q: str, kinds: Sequence[str]) -> None:
    """With trample, the damage left in the pool once the assigned blockers took theirs goes to
    the player, after every take, lethal and rest alike; only once every blocker of the attacker
    was assigned a share (CR 702.19c: lethal damage to all its blockers first): per blocker kind,
    as many assignments as blockers of the kind in the pair (`firstB`) and helping (`help`)."""
    pool = f"pool:{p}:{a}"
    guards = [Guard(pool, ">=", const(1))]
    for b in dict.fromkeys(kinds):
        due = Lin(0.0, ((1.0, net.place(f"firstB:{p}:{a}:{q}:{b}", "combat", p), False),
                        (1.0, f"help:{p}:{a}:{q}:{b}", False)))
        guards.append(Guard(f"assigned:{p}:{a}:{q}:{b}", ">=", due))
    net.add(Transition(
        f"trample:{p}:{a}:{q}", "strike", p, info["card"], f"{a} tramples over its blockers", urgent=True,
        priority=0, inputs=[(pool, tokens(pool))], guards=guards,
        outputs=[(_player_damage(info["keywords"], q), shielded(net, tokens(pool), q, p, True))],
    ))


def _player_damage(keywords: Iterable[str], player: str) -> str:
    """Where a source's damage to a player goes: poison counters with infect (CR 702.90b), else
    life lost."""
    return f"poison:{player}" if "infect" in keywords else f"lifeLost:{player}"


def _counter_damage(net: PetriNet, keywords: Iterable[str], side: str, kind: str,
                    amount: Expr) -> list[tuple[str, Expr]]:
    """Damage dealt to a creature by a source with infect or wither: as -1/-1 counters (CR
    702.80, 702.90). It is marked (`dmg`) for the deaths of this combat, and counted in `wilt`,
    which turns into the kind's lasting counters when combat ends (`combat_pass_arcs`)."""
    if not COUNTER_DAMAGE & set(keywords):
        return []
    return [(net.place(f"wilt:{side}:{kind}", "combat", side), amount)]


def lasting_counters(net: PetriNet) -> None:
    """At the end of combat, the -1/-1 counters dealt to another player's kind (`wilt`) last
    only while that kind has a single creature: the counters are per kind, so with more of them
    they would weaken creatures that were never dealt damage, in my favour, and a proof could
    rest on it. Then none last (the damage stays marked, to heal at cleanup), which leaves them
    stronger than they are, and `approxCounters` counts it for the bench to see. My own kinds
    take them in `combat_pass_arcs`: weakening mine too much only costs me proofs."""
    for (side, kind) in sorted(net.kinds):
        wilt = f"wilt:{side}:{kind}"
        if wilt not in net.places or side == "me":
            continue
        ending = [Guard(phase_place(p, "endCombat"), ">=", const(1)) for p in net.players
                  if phase_place(p, "endCombat") in net.places]
        if not ending:
            continue
        zones = [f"{z}:{side}:{kind}" for z in BATTLEFIELD_ZONES if f"{z}:{side}:{kind}" in net.places]
        if not zones:
            continue
        # how many of the kind are out: the first zone against the others
        rest = tuple((-1.0, z, False) for z in zones[1:])
        single = Guard(zones[0], "<=", Lin(1.0, rest, floor=-1e9))
        several = Guard(zones[0], ">=", Lin(2.0, rest, floor=-1e9))
        plus, minus = net.place(f"ctr:{side}:{kind}", "rule", side), net.place(f"mctr:{side}:{kind}", "rule", side)
        down = Lin(0.0, ((-1.0, wilt, False),), floor=-1e9)
        approx = net.place("approxCounters", "rule", None, conserved=False)
        for guard in ending:
            net.add(Transition(
                f"wilt:{side}:{kind}:lasts@{guard.place}", "combat", side, kind, f"{kind} keeps its -1/-1 counters",
                urgent=True, guards=[guard, Guard(wilt, ">=", const(1)), single],
                inputs=[(wilt, tokens(wilt)), (plus, Least(tokens(wilt), tokens(plus))),
                        (f"dmg:{side}:{kind}", Least(tokens(wilt), tokens(f"dmg:{side}:{kind}")))],
                outputs=[(f"boost:{side}:{kind}", down), (f"tough:{side}:{kind}", down),
                         (minus, Lin(0.0, ((1.0, wilt, False), (-1.0, plus, False)), floor=0.0))],
                provenance={"path": "counterDamage"}))
            net.add(Transition(
                f"wilt:{side}:{kind}:dropped@{guard.place}", "combat", side, kind,
                f"{kind}'s -1/-1 counters are not kept (several of its kind)",
                urgent=True, guards=[guard, Guard(wilt, ">=", const(1)), several],
                inputs=[(wilt, tokens(wilt))], outputs=[(approx, const(1))],
                provenance={"path": "counterDamage", "approx": "counters"}))


def combat_pass_arcs(net: PetriNet, t: Transition, player: str, step: str, nxt_step: str) -> None:
    """The control net's combat arcs: attacks left = creatures when attackers are declared (none
    after); at the end of combat attackers end tapped (untapped with vigilance), blockers untap,
    the strikes still owed are dropped."""
    if nxt_step == "declareAttackers":
        t.resets.append(f"attacks:{player}")
        t.outputs.append((f"attacks:{player}", tokens(f"creatures:{player}")))
    if step == "declareAttackers":
        t.resets.append(f"attacks:{player}")
    if step in ("declareBlockers", "firstStrikeDamage"):
        # as a damage step begins: the damage marked on each blocker kind a trampler's pair
        # reads, and how many of the kind died blocking (`_add_blocked_pair`); the damage one
        # lethal share of the kind does not need again (`_add_helper`)
        for (side, kind) in list(net.kinds):
            for snapshot, source in (("marked", f"dmg:{side}:{kind}"), ("carried", f"dmg:{side}:{kind}"),
                                     ("gone", f"fallen:{player}:{side}:{kind}")):
                place = f"{snapshot}:{player}:{side}:{kind}"
                if place in net.places:
                    t.resets.append(place)
                    t.outputs.append((place, tokens(source)))
    if step == "endCombat":
        for (side, kind) in list(net.kinds):
            wilt = f"wilt:{side}:{kind}"
            if wilt not in net.places or side != "me":
                continue  # the other players' kinds: `lasting_counters`
            # damage dealt as -1/-1 counters lasts: the kind's toughness and power go down by it
            # (no longer marked damage), and as many of its +1/+1 counters as there are new -1/-1
            # counters cancel out (CR 704.5q): the -1/-1 counters left are the rest
            plus, minus = net.place(f"ctr:{side}:{kind}", "rule", side), net.place(f"mctr:{side}:{kind}", "rule", side)
            down = Lin(0.0, ((-1.0, wilt, False),), floor=-1e9)
            t.inputs += [(plus, Least(tokens(wilt), tokens(plus))),
                         (f"dmg:{side}:{kind}", Least(tokens(wilt), tokens(f"dmg:{side}:{kind}")))]
            t.outputs += [(f"boost:{side}:{kind}", down), (f"tough:{side}:{kind}", down),
                          (minus, Lin(0.0, ((1.0, wilt, False), (-1.0, plus, False)), floor=0.0))]
            t.resets.append(wilt)
        for (side, kind), info in net.kinds.items():
            if side == player:
                rest = f"{'bf' if 'vigilance' in info['keywords'] else 'tapped'}:{side}:{kind}"
                for zone in ("atk", "struck", "done"):
                    t.transfers.append((f"{zone}:{side}:{kind}", rest))
            else:
                t.transfers.append((f"blocking:{side}:{kind}", f"bf:{side}:{kind}"))
        for place, (p, a) in net.pairs.items():
            if p == player:
                vigilant = "vigilance" in net.kinds[(p, a)]["keywords"]
                t.transfers.append((place, f"{'bf' if vigilant else 'tapped'}:{p}:{a}"))
        for place in list(net.places):
            if place.startswith(tuple(f"{prefix}:{player}:" for prefix in COMBAT_SCRATCH)):
                t.resets.append(place)
        t.resets.append(f"unblockedHits:{player}")
