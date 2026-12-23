"""The net against the Engine: what the net predicts, compared with what the Engine did.

Two questions, on the same view of a position:

- **Divergence** (`compare`): after a line of net transitions, does the net's marking agree with
  the Engine's position? Each disagreement names the view quantity, the predicted and observed
  values, and the last transition of the line that wrote it, with the IR primitive behind it.
- **Soundness** (`reach`): can the net produce what the Engine did? From the marking of one
  Engine position, a best-first search over the net's transitions looks for a marking whose view
  matches the next position. A step the net cannot produce means the net misses a possibility:
  the worst kind of divergence, since a proof that relies on it is false.

The view (`view`, `observed_view`) is what both sides can say about a position: per side, life,
poison, the counts per zone (hand, graveyard, exile, library, permanents, creatures, lands,
artifacts), each card in hand and graveyard, each permanent kind on the battlefield with how many
are tapped, attacking and blocking, the keywords a creature has gained (its derived kind), the tapped lands, the damage marked, the creatures' total
power and toughness, the mana left (pool and untapped lands), the triggers waiting to resolve,
and the step. Quantities the
Engine reads from its own model (live power and toughness, triggers on the stack) are compared as
changes from a baseline position, so a static effect both sides already count does not show.
What the observation has and the net has no place for (other counters, attachments) is listed by
`unmodeled`, never as a divergence.
"""
from __future__ import annotations

import heapq
import itertools
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .petri import (
    SHOWN_KEYWORDS,
    STEPS,
    PetriNet,
    Transition,
    marking_from_decision,
    power_of,
    toughness_of,
)

ON_BATTLEFIELD = ("bf", "tapped", "new", "atk", "struck", "done", "blocking")
"""The places of a permanent on the battlefield: ready, tapped, summoning-sick, attacking (before,
between and after its strikes) and blocking."""
TAPPED = ("tapped", "atk", "struck", "done")
"""Zones whose permanents are tapped (an attacker with vigilance is the exception)."""
CHANGES = ("power", "toughness", "triggers")
"""View quantities compared as changes from a baseline position (the Engine's live values)."""
COUNTED = ("poison", "hand", "gy", "exile", "lib", "perms", "creatures", "lands", "artifacts")
EPSILON = 1e-6


@dataclass(frozen=True)
class Divergence:
    """One view quantity the net and the Engine disagree on."""

    quantity: str
    predicted: float
    observed: float
    transition: str | None = None
    """The last transition of the line that wrote the quantity (None: no transition did)."""
    primitive: str | None = None
    """The IR primitive behind it: an effect kind, `event:<kind>` for a trigger, or the control
    net's own transition kind (combat, steps); "unmodeled" when no transition wrote it."""
    card: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"quantity": self.quantity, "predicted": round(self.predicted, 3),
                "observed": round(self.observed, 3), "transition": self.transition,
                "primitive": self.primitive, "card": self.card}


@dataclass
class Reach:
    """The answer to "can the net produce this Engine step?"."""

    found: bool
    nodes: int
    path: list[str] = field(default_factory=list)
    """The transitions of the matching marking (found), or of the closest one."""
    closest: list[Divergence] = field(default_factory=list)
    """What the closest marking still disagrees on (empty when found)."""
    cut: bool = False
    """The search stopped on its budget before it had seen every marking it could reach."""


# -- the view ---------------------------------------------------------------------------------------


def _gained(net: PetriNet, side: str, kind: str) -> frozenset[str]:
    """The keywords a derived kind (a keyword grant, an Aura) has that its card's own kind lacks,
    of those the Engine shows (`SHOWN_KEYWORDS`)."""
    base = kind.split("+", 1)[0]
    if base == kind or (side, kind) not in net.kinds:
        return frozenset()
    own = (net.kinds.get((side, base)) or {}).get("keywords", frozenset())
    return frozenset((net.kinds[(side, kind)]["keywords"] - own) & SHOWN_KEYWORDS)


def _land_mana(net: PetriNet, side: str, land: str) -> float:
    """The mana a land's own ability makes when it taps (two for a land that adds {U}{R}; one
    for most), read once from its mana moves and kept on the card's entry."""
    card = net.cards.get(f"{side}:{land}")
    if card is None:
        return 1.0
    if "manaMade" not in card:
        ready, pool = f"bf:{side}:{land}", f"mana:{side}"
        made = [w.constant() or 1.0 for t in net.transitions.values()
                if t.kind == "mana" and t.card == land and any(p == ready for p, _ in t.inputs)
                for p, w in t.outputs if p == pool]
        card["manaMade"] = max(made, default=1.0)
    return float(card["manaMade"])


def view(net: PetriNet, marking: Mapping[str, float]) -> dict[str, float]:
    """The comparable quantities of a net marking."""
    out: dict[str, float] = defaultdict(float)
    get = marking.get
    for side in net.players:
        out[f"life:{side}"] = get(f"startLife:{side}", 0.0) - get(f"lifeLost:{side}", 0.0) + \
            get(f"lifeGained:{side}", 0.0)
        out[f"lost:{side}"] = get(f"Lost:{side}", 0.0)
        for family in COUNTED:
            out[f"{family}:{side}"] = get(f"{family}:{side}", 0.0)
        # mana left: the pool plus the untapped lands, each the mana it makes (the net makes mana
        # before a cast, the Engine as it pays; which lands it taps is the Engine's choice)
        out[f"manaLeft:{side}"] = get(f"mana:{side}", 0.0) + get(f"lands:{side}", 0.0)
    paired: dict[tuple[str, str], float] = defaultdict(float)
    for place, value in marking.items():
        if not value:
            continue
        pair = net.pairs.get(place)
        if pair is not None:
            # a blocked attacker: still on the battlefield, attacking (tapped unless vigilant)
            side, kind = pair
            base = kind.split("+", 1)[0]
            paired[pair] += value
            out[f"bf:{side}:{base}"] += value
            out[f"attacking:{side}:{base}"] += value
            if "vigilance" not in (net.kinds.get(pair) or {}).get("keywords", ()):
                out[f"tapped:{side}:{base}"] += value
            continue
        if place.startswith("phase:"):
            out[place] = value
            continue
        # a kind's name may hold a colon (`stolen:<card>`, `token:<name>`): zone and side first
        parts = place.split(":", 2)
        if parts[0] == "trig" and len(parts) >= 2:
            out[f"triggers:{parts[1]}"] += value
            continue
        if len(parts) != 3:
            continue
        zone, side, name = parts
        base = name.split("+", 1)[0]
        if zone in {"hand", "gy"}:
            out[place] += value
        elif zone in ON_BATTLEFIELD:
            out[f"bf:{side}:{base}"] += value
            land = bool(net.cards.get(f"{side}:{base}", {}).get("land"))
            vigilant = "vigilance" in (net.kinds.get((side, name)) or {}).get("keywords", ())
            if zone in TAPPED and not (zone != "tapped" and vigilant):
                if land:
                    out[f"manaLeft:{side}"] -= value
                else:
                    out[f"tapped:{side}:{base}"] += value
            elif land:
                # an untapped land is worth the mana it makes (`lands` counted it as one)
                out[f"manaLeft:{side}"] += (_land_mana(net, side, base) - 1.0) * value
            if zone in {"atk", "struck", "done", "blocking"}:
                out[f"{'blocking' if zone == 'blocking' else 'attacking'}:{side}:{base}"] += value
        elif zone == "dmg":
            out[f"dmg:{side}:{base}"] += value
    for (side, kind), info in net.kinds.items():
        count = sum(get(f"{zone}:{side}:{kind}", 0.0) for zone in ON_BATTLEFIELD) + paired.get((side, kind), 0.0)
        if count:
            out[f"power:{side}"] += count * power_of(side, kind, info).value(marking)
            out[f"toughness:{side}"] += count * toughness_of(side, kind, info).value(marking)
            # the damage on each creature of the kind, summed as the Engine's is
            out[f"dmg:{side}:{kind.split('+', 1)[0]}"] += count * get(f"dmgEach:{side}:{kind}", 0.0)
            for keyword in _gained(net, side, kind):
                out[f"keyword:{side}:{kind.split('+', 1)[0]}:{keyword}"] += count
    for side in net.players:
        out[f"power:{side}"] += get(f"powerEot:{side}", 0.0)
    return {k: v for k, v in out.items() if abs(v) > EPSILON}


def observed_marking(net: PetriNet, observation: Mapping[str, Any], player_id: str, *,
                     decks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> dict[str, float]:
    """The net marking of an Engine observation (as the agents read it)."""
    return marking_from_decision(net, {"playerId": player_id, "observation": observation}, decks=decks)


def observed_view(net: PetriNet, observation: Mapping[str, Any], player_id: str, *,
                  marking: Mapping[str, float] | None = None,
                  decks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> dict[str, float]:
    """The view of an Engine observation: the view of its marking, with the creatures' live
    power and toughness and the triggers waiting on the stack read from the Engine's own model.
    A power below 0 counts as 0, as the net's does (`power_of`; it deals no damage, CR 107.1b)."""
    if marking is None:
        marking = observed_marking(net, observation, player_id, decks=decks)
    out = dict(view(net, marking))
    sides = _sides(observation, player_id)
    stats = observation.get("calculatedStats") or {}
    for side in net.players:
        out.pop(f"power:{side}", None)
        out.pop(f"toughness:{side}", None)
        out.pop(f"triggers:{side}", None)
    for player_key, side in sides.items():
        for card in _zone(observation, player_key, "battlefield"):
            if "Creature" not in str(_definition(card).get("typeLine") or card.get("typeLine") or ""):
                continue
            live = stats.get(str(card.get("instanceId"))) if isinstance(stats, Mapping) else None
            if isinstance(live, Mapping) and "currentPower" in live:
                power, toughness = _number(live.get("currentPower")), _number(live.get("currentToughness"))
            else:
                definition = _definition(card)
                power = _number(definition.get("power")) + _number(card.get("powerModifier"))
                toughness = _number(definition.get("toughness")) + _number(card.get("toughnessModifier"))
            out[f"power:{side}"] = out.get(f"power:{side}", 0.0) + max(0.0, power)
            out[f"toughness:{side}"] = out.get(f"toughness:{side}", 0.0) + toughness
    for item in observation.get("stack") or []:
        if isinstance(item, Mapping) and item.get("abilityKind") == "triggeredAbility":
            owner = sides.get(str(item.get("controller")))
            if owner is not None:
                out[f"triggers:{owner}"] = out.get(f"triggers:{owner}", 0.0) + 1
    return {k: v for k, v in out.items() if abs(v) > EPSILON}


def hidden_keys(observation: Mapping[str, Any], player_id: str) -> set[str]:
    """Families the observation does not show: the cards of a hidden hand; attackers and blockers
    once the game is over (the Engine ends the combat with the game); the creatures' live power
    and toughness without the Engine's `calculatedStats` (a game's final state has none)."""
    out: set[str] = set()
    players = [p for p in observation.get("players") or [] if isinstance(p, Mapping)]
    if observation.get("outcome") or any(p.get("hasLost") for p in players):
        out |= {"attacking:", "blocking:"}
    if not observation.get("calculatedStats"):
        out |= {"power:", "toughness:"}
    for player_key, side in _sides(observation, player_id).items():
        hand = _zone(observation, player_key, "hand")
        if any(_hidden(card) for card in hand) or not isinstance(_player(observation, player_key).get("hand"), list):
            out.add(f"hand:{side}:")
    return out


def unmodeled(observation: Mapping[str, Any]) -> dict[str, int]:
    """What the observation holds that the view does not compare: counters other than +1/+1 and
    -1/-1 on permanents, player counters other than poison, attachments, spells and abilities on
    the stack (the net resolves them at once)."""
    out: dict[str, int] = defaultdict(int)
    for player in observation.get("players") or []:
        if not isinstance(player, Mapping):
            continue
        for name, count in (player.get("counters") or {}).items() if isinstance(player.get("counters"), Mapping) else []:
            if name != "poison" and _number(count):
                out[f"playerCounter:{name}"] += 1
        for card in player.get("battlefield") or []:
            if not isinstance(card, Mapping):
                continue
            for name, count in (card.get("counters") or {}).items() if isinstance(card.get("counters"), Mapping) else []:
                if name not in {"+1/+1", "-1/-1"} and _number(count):
                    out[f"counter:{name}"] += 1
            if card.get("attachedTo") or card.get("attachedToId"):
                out["attachment"] += 1
    for item in observation.get("stack") or []:
        if isinstance(item, Mapping) and item.get("abilityKind") != "triggeredAbility":
            out[f"stack:{item.get('abilityKind') or 'spell'}"] += 1
    return dict(out)


# -- divergence -------------------------------------------------------------------------------------


def compare(predicted: Mapping[str, float], observed: Mapping[str, float], *,
            baseline: tuple[Mapping[str, float], Mapping[str, float]] | None = None,
            skip: Iterable[str] = ()) -> list[Divergence]:
    """The view quantities two views disagree on. With a baseline (the predicted and observed
    views of the position the line started from), the Engine's live quantities (`CHANGES`) are
    compared as changes from it. `skip` lists key prefixes neither side can see."""
    skipped = tuple(skip)
    out: list[Divergence] = []
    keys = set(predicted) | set(observed)
    # a player both sides show lost: the game is over (CR 104.1), and what the Engine does with
    # the loser's objects after it is no play to compare; only who lost is
    over = any(k.startswith("lost:") and predicted.get(k, 0.0) >= 1 and observed.get(k, 0.0) >= 1 for k in keys)
    for key in sorted(keys):
        if skipped and key.startswith(skipped) or over and not key.startswith("lost:"):
            continue
        p, o = predicted.get(key, 0.0), observed.get(key, 0.0)
        if baseline is not None and key.split(":", 1)[0] in CHANGES:
            p, o = p - baseline[0].get(key, 0.0), o - baseline[1].get(key, 0.0)
        if abs(p - o) > 1e-3:
            out.append(Divergence(key, p, o))
    return out


FAVOURABLE = {"life": 1.0, "power": 1.0, "toughness": 1.0, "poison": -1.0, "tapped": -1.0, "manaLeft": 1.0}
"""The direction in which a quantity of mine is better for me (the opponent's: the other way).
More of my permanents tapped is worse for me; more of the opponent's is better. More mana left
(a mana floating that the net spent, an untapped land) only adds payments a line need not use."""


def favourable(d: Divergence, me: str = "me") -> bool:
    """The Engine's position is ahead of the prediction for `me` on this quantity: more life,
    power or toughness on my side, less on the opponent's (poison the other way round); more of
    the opponent's permanents tapped, fewer of mine. The net's arcs only grow with these (damage
    with power, survival with toughness), and a tapped permanent only loses options (it cannot
    block or pay), so a line proven against every answer on the prediction still holds; any other
    divergence may not."""
    parts = d.quantity.split(":")
    sign = FAVOURABLE.get(parts[0])
    if sign is None or len(parts) < 2 or (len(parts) > 2 and parts[0] != "tapped"):
        return False
    if parts[1] != me:
        sign = -sign
    return sign * (d.observed - d.predicted) > 0


def blame(net: PetriNet, path: Sequence[str], divergences: Iterable[Divergence]) -> list[Divergence]:
    """Each divergence with the last transition of `path` that wrote its quantity, and the IR
    primitive behind that transition; a quantity no transition of the path wrote is "unmodeled"
    when the net has no transition at all that writes it."""
    writers = [(t_id, _keys_written(net, net.transitions[t_id])) for t_id in path if t_id in net.transitions]
    out = []
    for d in divergences:
        family = _family(d.quantity)
        hit = next((t_id for t_id, keys in reversed(writers) if d.quantity in keys or family in keys), None)
        if hit is None:
            any_writer = any(d.quantity in _keys_written(net, t) or family in _keys_written(net, t)
                             for t in net.transitions.values())
            out.append(Divergence(d.quantity, d.predicted, d.observed, None,
                                  None if any_writer else "unmodeled", None))
            continue
        t = net.transitions[hit]
        out.append(Divergence(d.quantity, d.predicted, d.observed, hit, primitive_of(net, t), t.card))
    return out


def primitive_of(net: PetriNet, t: Transition) -> str:
    """The IR primitive behind a transition: its ability's effect kinds (a trigger also names its
    event), a permanent spell's "cast:permanent", or the control net's transition kind."""
    provenance = t.provenance or {}
    card = provenance.get("card")
    rules = (net.cards.get(f"{t.side}:{card}") or {}).get("rules") if card else None
    if not rules:
        return f"net:{t.kind}"
    index = provenance.get("ability")
    if isinstance(index, int) and 0 <= index < len(rules):
        return "+".join(rule_primitives(rules[index])) or f"net:{t.kind}"
    if t.kind == "cast":
        spells = [r for r in rules if r.get("kind") == "spellAbility"]
        if spells:
            return "+".join(p for r in spells for p in rule_primitives(r)) or "cast:spell"
        return "cast:permanent"
    return f"net:{t.kind}"


def rule_primitives(rule: Mapping[str, Any]) -> list[str]:
    """The IR primitives of one rule: `event:<kind>` for a trigger, then its effect kinds."""
    out: list[str] = []
    if rule.get("kind") == "triggeredAbility":
        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        out += [f"event:{e.get('kind')}" for e in events or [] if isinstance(e, Mapping)]
    for effect in _effects(rule.get("effects") or []):
        out.append(str(effect.get("kind")))
    if not out:
        out.append(str(rule.get("kind")))
    return list(dict.fromkeys(out))


def _effects(effects: Iterable[Any]) -> Iterable[Mapping[str, Any]]:
    for effect in effects:
        if not isinstance(effect, Mapping):
            continue
        yield effect
        for key in ("effects", "then", "otherwise", "choices", "modes"):
            nested = effect.get(key)
            if isinstance(nested, list):
                yield from _effects(nested)
            elif isinstance(nested, Mapping):
                yield from _effects([nested])


def _family(quantity: str) -> str:
    parts = quantity.split(":")
    return ":".join(parts[:2])


def _keys_written(net: PetriNet, t: Transition) -> set[str]:
    """The view quantities a transition's arcs touch (cached per net)."""
    cache: dict[str, set[str]] = net.__dict__.setdefault("_view_keys", {})
    keys = cache.get(t.id)
    if keys is None:
        keys = set()
        places = [p for p, _ in [*t.inputs, *t.outputs]] + [p for pair in t.transfers for p in pair] + list(t.resets)
        for place in places:
            keys |= _keys_of_place(net, place)
        cache[t.id] = keys
    return keys


def _keys_of_place(net: PetriNet, place: str) -> set[str]:
    pair = net.pairs.get(place)
    if pair is not None:
        side, base = pair[0], pair[1].split("+", 1)[0]
        return {f"bf:{side}:{base}", f"attacking:{side}:{base}", f"tapped:{side}:{base}",
                f"power:{side}", f"toughness:{side}"}
    parts = place.split(":")
    if place.startswith("phase:"):
        return {place}
    if len(parts) == 2:
        family, side = parts
        if family in {"lifeLost", "lifeGained", "startLife"}:
            return {f"life:{side}"}
        if family == "Lost":
            return {f"lost:{side}"}
        if family in {"anthem", "powerEot"}:
            return {f"power:{side}"}
        if family in {"mana", "lands"}:
            return {f"manaLeft:{side}", place}
        return {place}
    if parts[0] == "trig" and len(parts) >= 2:
        return {f"triggers:{parts[1]}"}
    if len(parts) != 3:
        return set()
    zone, side, name = parts
    base = name.split("+", 1)[0]
    if zone in {"hand", "gy"}:
        return {place, f"{zone}:{side}"}
    if zone in ON_BATTLEFIELD:
        keys = {f"bf:{side}:{base}", f"power:{side}", f"toughness:{side}", f"tapped:{side}:{base}",
                f"manaLeft:{side}", f"attacking:{side}:{base}", f"blocking:{side}:{base}"}
        return keys | {f"keyword:{side}:{base}:{keyword}" for keyword in _gained(net, side, name)}
    if zone == "boost":
        return {f"power:{side}"}
    if zone in {"tough", "toughEot"}:
        return {f"toughness:{side}"}
    if zone == "boostEot":
        return {f"power:{side}"}
    if zone in {"dmg", "dmgEach"}:
        return {f"dmg:{side}:{base}"}
    if zone in {"lib", "exile"}:
        return {f"{zone}:{side}"}
    if zone == "mana":
        return {f"manaLeft:{side}"}
    return set()


# -- soundness --------------------------------------------------------------------------------------


def reach(net: PetriNet, start: Mapping[str, float], target: Mapping[str, float], *,
          baseline: tuple[Mapping[str, float], Mapping[str, float]] | None = None,
          skip: Iterable[str] = (), max_nodes: int = 3000, max_seconds: float = 5.0, max_depth: int = 8) -> Reach:
    """Can the net produce the Engine's step? Best-first from `start` (a marking) over every
    player's moves (`adversarial.Mover`: mana made as a move needs it; urgent transitions settle
    after each move), toward a marking whose view
    agrees with `target` (the next position's view), at most `max_depth` moves deep. Returns the
    matching path, or the closest marking's divergences, blamed on its path; `cut` says the node
    or time budget stopped it before every marking within the depth was seen."""
    skipped = tuple(skip)
    first = net.settle(dict(start))
    counter = itertools.count()

    def distance(marking: Mapping[str, float]) -> tuple[float, list[Divergence]]:
        found = compare(view(net, marking), target, baseline=baseline, skip=skipped)
        return sum(abs(d.predicted - d.observed) for d in found), found

    d0, div0 = distance(first)
    best: tuple[float, list[str], list[Divergence]] = (d0, [], div0)
    if d0 == 0:
        return Reach(True, 1)
    frontier: list[tuple[float, int, int, dict[str, float], list[str]]] = [(d0, 0, next(counter), first, [])]
    seen = {_key(first)}
    nodes = 0
    started = time.perf_counter()
    from .adversarial import Mover

    # every player's choices, mana made as each move needs it; the moves nobody chooses once
    movers = [Mover(net, side, relevant=None, own_turn_moves=index == 0) for index, side in enumerate(net.players)]
    goal = None if any(k.startswith("phase:") for k in skipped) else _phase_position(net, target)
    while frontier and nodes < max_nodes:
        if time.perf_counter() - started > max_seconds:
            break
        _, depth, _, marking, path = heapq.heappop(frontier)
        if depth >= max_depth:
            continue
        last = net.transitions.get(path[-1]) if path else None
        last_block = _block_order(last) if last is not None and last.kind in BLOCK_KINDS else None
        for steps_taken, after in _successors(net, movers, marking):
            move = net.transitions[steps_taken[-1].transition]
            if last_block is not None and move.kind in BLOCK_KINDS and _block_order(move) < last_block:
                continue  # the same blocks in another order: blocks and assignments in a row commute
            nodes += 1
            key = _key(after)
            if key in seen:
                continue
            seen.add(key)
            if goal is not None:
                # a pass moves the phase one step, nothing else does: a marking further from
                # the target's step than the moves left cannot reach it
                at = _phase_position(net, after)
                if at is not None and (goal - at) % (len(net.players) * len(STEPS)) > max_depth - depth - 1:
                    continue
            d, divs = distance(after)
            steps = [*path, *(s.transition for s in steps_taken for _ in range(s.times))]
            if d == 0:
                return Reach(True, nodes, steps)
            if d < best[0] or (d == best[0] and len(steps) < len(best[1])):
                best = (d, steps, divs)
            heapq.heappush(frontier, (d, depth + 1, next(counter), after, steps))
    cut = any(depth < max_depth for _, depth, _, _, _ in frontier)
    return Reach(False, nodes, best[1], blame(net, best[1], best[2]), cut=cut)


def _successors(net: PetriNet, movers: Iterable[Any],
                marking: Mapping[str, float]) -> Iterator[tuple[tuple[Any, ...], dict[str, float]]]:
    """Every player's moves, and the resolution of the move of mine waiting on the stack, the
    last one first (`PetriNet.resolve_held`): the movers leave `resolve` steps out (the search
    resolves them as the opponent passes), and no step ends before they resolve. Also a mana
    ability on its own, one per class of interchangeable abilities (`adversarial.mana_classes`):
    the movers make mana only for a move that spends it, and the Engine may tap a land alone."""
    from .search import Step

    if any(v >= 1 and p.startswith(("edict:", "owed:")) for p, v in marking.items()):
        for t in net.transitions.values():
            # a sacrifice the opponent owes to an edict, theirs to choose (`edicts`)
            if (t.provenance.get("edict") or t.provenance.get("owes")) and not t.urgent and net.enabled(marking, t):
                yield (Step(t.id),), net.settle(net.fire(marking, t))
    for mover in movers:
        yield from mover.moves(marking)
        for group in mover.groups:
            m = next((m for m in group if net.enabled(marking, m)), None)
            if m is not None:
                yield (Step(m.id),), net.settle(net.fire(marking, m))
    waiting = net.waiting(marking)
    for t in net.resolvers.get(waiting[0], ()) if waiting else ():
        if net.enabled(marking, t):
            yield (Step(t.id),), net.settle(net.fire(marking, t))


def _phase_position(net: PetriNet, values: Mapping[str, float]) -> int | None:
    """Where the phase token stands in the round of every player's steps."""
    for i, side in enumerate(net.players):
        for j, step in enumerate(STEPS):
            if values.get(f"phase:{side}:{step}", 0.0) >= 1:
                return i * len(STEPS) + j
    return None


BLOCK_KINDS = frozenset({"block", "assign"})


def _block_order(t: Transition) -> tuple[int, str]:
    """A canonical order for blocks and damage assignments made in a row: the first blocks, the
    helpers joining them (a helper needs its block made first), then the assignments (they need a
    helper), each by id."""
    return (2 if t.kind == "assign" else 1 if "#help" in t.id else 0), t.id


def complete_hidden(net: PetriNet, start: Mapping[str, float], target: Mapping[str, float],
                    sides: Iterable[str] = ("opponent",)) -> dict[str, float]:
    """`start` with the hidden cards the step reveals put in their hidden hand: a card of a side
    whose hand is hidden that appears on the battlefield or in a graveyard in `target` more often
    than `start` holds it anywhere came from that hand; one that appears in its hand came from
    its library (the library's cards `start` does not name)."""
    out = dict(start)
    for side in sides:
        hand = out.get(f"hand:{side}", 0.0)
        for name in sorted({k.split(":", 2)[2] for k in target if k.startswith((f"bf:{side}:", f"gy:{side}:"))}):
            if f"hand:{side}:{name}" not in net.places:
                continue
            shown = target.get(f"bf:{side}:{name}", 0.0) + target.get(f"gy:{side}:{name}", 0.0)
            held = sum(out.get(f"{zone}:{side}:{name}", 0.0) for zone in (*ON_BATTLEFIELD, "hand", "gy"))
            extra = min(max(0.0, shown - held), hand - sum(v for k, v in out.items() if k.startswith(f"hand:{side}:")))
            if extra > 0:
                out[f"hand:{side}:{name}"] = out.get(f"hand:{side}:{name}", 0.0) + extra
        # a card the step shows in the side's hand that it held nowhere was drawn: it was among
        # the library's cards the start does not name
        for name in sorted({k.split(":", 2)[2] for k in target if k.startswith(f"hand:{side}:")}):
            if f"lib:{side}:{name}" not in net.places:
                continue
            held = sum(out.get(f"{zone}:{side}:{name}", 0.0) for zone in (*ON_BATTLEFIELD, "hand", "gy", "lib"))
            unnamed = out.get(f"lib:{side}", 0.0) - sum(v for k, v in out.items() if k.startswith(f"lib:{side}:"))
            extra = min(max(0.0, target[f"hand:{side}:{name}"] - held), unnamed)
            if extra > 0:
                out[f"lib:{side}:{name}"] = out.get(f"lib:{side}:{name}", 0.0) + extra
    return out


def _key(marking: Mapping[str, float]) -> frozenset[tuple[str, float]]:
    return frozenset((k, round(v, 3)) for k, v in marking.items() if abs(v) > EPSILON)


# -- the Engine's side: which primitives a step used -------------------------------------------------


def engine_primitives(observation: Mapping[str, Any], events: Iterable[Mapping[str, Any]]) -> list[str]:
    """The IR primitives the Engine resolved in a run of its events: for each spell, ability or
    trigger that started resolving, its card's matching rules' primitives (read from the card's
    definition in the observation); combat and land plays by their event."""
    cards = {str(c.get("instanceId")): c for p in observation.get("players") or [] if isinstance(p, Mapping)
             for zone in ("battlefield", "graveyard", "exile", "hand") for c in p.get(zone) or []
             if isinstance(c, Mapping)}
    out: list[str] = []
    for event in events:
        kind = event.get("kind")
        detail = event.get("detail") or {}
        if kind == "stackObjectStartedResolving":
            card = cards.get(str(event.get("cardInstanceId")))
            rules = [r for r in _definition(card).get("rules") or [] if isinstance(r, Mapping)] if card else []
            wanted = {"triggeredAbility": "triggeredAbility", "activatedAbility": "activatedAbility"}.get(
                str(detail.get("objectKind")), "spellAbility")
            matched = [r for r in rules if r.get("kind") == wanted]
            if matched:
                out += [p for r in matched for p in rule_primitives(r)]
            elif wanted == "spellAbility":
                out.append("cast:permanent")
            else:
                out.append(f"{wanted}:unread")
        elif kind in {"attackDeclared", "blockDeclared", "combatDamageDealt", "damageDealt"} and \
                str(event.get("step", "")).startswith(("declare", "combat", "firstStrike")):
            out.append(f"combat:{kind}")
        elif kind == "landPlayed":
            out.append("landPlayed")
    return list(dict.fromkeys(out))


# -- observation helpers ----------------------------------------------------------------------------


def _sides(observation: Mapping[str, Any], player_id: str) -> dict[str, str]:
    return {str(p.get("id")): ("me" if str(p.get("id")) == player_id else "opponent")
            for p in observation.get("players") or [] if isinstance(p, Mapping)}


def _player(observation: Mapping[str, Any], player_key: str) -> Mapping[str, Any]:
    return next((p for p in observation.get("players") or [] if isinstance(p, Mapping)
                 and str(p.get("id")) == player_key), {})


def _zone(observation: Mapping[str, Any], player_key: str, zone: str) -> list[Mapping[str, Any]]:
    return [c for c in _player(observation, player_key).get(zone) or [] if isinstance(c, Mapping)]


def _definition(card: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if not card:
        return {}
    definition = card.get("definition")
    return definition if isinstance(definition, Mapping) else card


def _hidden(card: Mapping[str, Any]) -> bool:
    return str(card.get("instanceId", "")).startswith("hidden:") or card.get("name") == "Hidden card"


def _number(value: Any) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except ValueError:
        return 0.0
