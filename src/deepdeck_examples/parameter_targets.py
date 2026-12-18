"""Ability parameters that choose the target: counters on the source, the X announced.

Some effects hit "each nonland permanent with mana value equal to N", where N is a number the
player sets: the counters on the source (Blast Zone, Ratchet Bomb, Powder Keg), or the X of the
activation. N is not "more is better": it is the target. For each value k, the effect's net is
what it takes from the opponents minus what it takes from us; the agent
- fires the effect when its net at the current N is positive, more strongly at the best N;
- sets N with the abilities that add counters to the source only up to the best value, never past
  it (counters do not come back), and never when no value gains anything.

Read from the rules IR only (`eachPermanent` filters comparing `manaValueOf(candidate)` to
`countCounters(self)` or `decisionResult(xValue)`), never from card names or text. A filter with a
node this module does not know is left alone (no contribution).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deepdeck_agent import Action, Card, Decision

COUNTER = "counter"
X = "x"

OVERSHOOT_PENALTY = 40.0
"""Counters past the best value: the effect only gets worse and the counters stay."""
IDLE_PENALTY = 30.0
"""Counters added when no value gains anything, or the source already sits at the best one."""


@dataclass(frozen=True)
class Parameter:
    kind: str
    """``COUNTER`` (counters of ``counter`` on the source) or ``X`` (the X announced)."""
    counter: str = ""


@dataclass(frozen=True)
class SweepByNumber:
    """An effect on each permanent that passes ``where`` at the parameter's value."""

    where: Mapping[str, Any]
    parameter: Parameter


# -- reading the IR ------------------------------------------------------------------------------


def _parameter(expression: Any) -> Parameter | None:
    if not isinstance(expression, Mapping):
        return None
    kind = expression.get("kind")
    if kind == "countCounters" and (expression.get("object") or {}).get("kind") == "self":
        return Parameter(COUNTER, str(expression.get("counter", "")))
    if kind == "decisionResult" and expression.get("decisionId") == "xValue":
        return Parameter(X)
    return None


def _filter_parameter(node: Any) -> Parameter | None:
    """The parameter a filter compares mana values to (None: none, or one this module cannot read)."""
    if not isinstance(node, Mapping):
        return None
    kind = node.get("kind")
    if kind in ("and", "or"):
        found = [p for operand in node.get("operands") or [] if (p := _filter_parameter(operand)) is not None]
        return found[0] if found else None
    if kind == "not":
        return _filter_parameter(node.get("operand"))
    if kind == "compare":
        return _parameter(node.get("right")) or _parameter(node.get("left"))
    return None


def sweeps(rule: Mapping[str, Any]) -> list[SweepByNumber]:
    """The parameter-filtered sweeps among a rule's effects."""
    found = []
    for effect in rule.get("effects") or []:
        if not isinstance(effect, Mapping):
            continue
        target = effect.get("permanent")
        if not isinstance(target, Mapping) or target.get("kind") != "eachPermanent":
            continue
        where = target.get("where")
        parameter = _filter_parameter(where)
        if parameter is not None and isinstance(where, Mapping):
            found.append(SweepByNumber(where, parameter))
    return found


def counter_setter(rule: Mapping[str, Any]) -> tuple[str, int | None] | None:
    """(counter, fixed count or None for X) when the rule puts counters on its own source."""
    for effect in rule.get("effects") or []:
        if not isinstance(effect, Mapping) or effect.get("kind") != "putCounters":
            continue
        if (effect.get("permanent") or {}).get("kind") != "self":
            continue
        count = effect.get("count") or {}
        counter = str(effect.get("counter", ""))
        if count.get("kind") == "integer":
            return counter, int(count.get("value", 1))
        if count.get("kind") == "decisionResult" and count.get("decisionId") == "xValue":
            return counter, None
    return None


def _matches(node: Any, card: Card, value: int) -> bool | None:
    """Does ``card`` pass the filter when the parameter is ``value``? None: unknown node."""
    if not isinstance(node, Mapping):
        return None
    kind = node.get("kind")
    if kind in ("and", "or"):
        results = [_matches(operand, card, value) for operand in node.get("operands") or []]
        if any(r is None for r in results):
            return None
        return all(results) if kind == "and" else any(results)
    if kind == "not":
        inner = _matches(node.get("operand"), card, value)
        return None if inner is None else not inner
    if kind == "cardTypeContains":
        return str(node.get("value", "")).casefold() in card.type_line.casefold()
    if kind == "compare":
        left, right = node.get("left"), node.get("right")
        if _parameter(right) is not None and _is_candidate_mana_value(left):
            mine, theirs = _mana_value(card), value
        elif _parameter(left) is not None and _is_candidate_mana_value(right):
            mine, theirs = value, _mana_value(card)
        else:
            return None
        operator = node.get("operator")
        comparisons = {"==": mine == theirs, "<=": mine <= theirs, ">=": mine >= theirs,
                       "<": mine < theirs, ">": mine > theirs, "!=": mine != theirs}
        return comparisons.get(str(operator))
    return None


def _is_candidate_mana_value(expression: Any) -> bool:
    return (isinstance(expression, Mapping) and expression.get("kind") == "manaValueOf"
            and (expression.get("object") or {}).get("kind") == "candidate")


def _mana_value(card: Card) -> int:
    from .strategic_graph import mana_value

    return mana_value(card)


# -- the value of each number --------------------------------------------------------------------


def net_value(sweep: SweepByNumber, decision: Decision, source: Card | None, value: int) -> float | None:
    """What the sweep takes from the opponents minus what it takes from us, at ``value``."""
    from .strategic_graph import permanent_value

    game = decision.game
    total = 0.0
    for player, sign in [(game.me, -1.0), *((p, 1.0) for p in game.opponents)]:
        for card in player.battlefield:
            if source is not None and card.id == source.id:
                continue
            hit = _matches(sweep.where, card, value)
            if hit is None:
                return None
            if hit:
                total += sign * permanent_value(card)
    return total


def _counters(card: Card, counter: str) -> int:
    counters = card.raw.get("counters")
    if not isinstance(counters, Mapping):
        return 0
    try:
        return int(counters.get(counter, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _candidate_values(decision: Decision, current: int) -> list[int]:
    """Values worth comparing: the current one and every mana value on the battlefield above it."""
    game = decision.game
    seen = {_mana_value(c) for p in (game.me, *game.opponents) for c in p.battlefield}
    return sorted({current, *(v for v in seen if v >= current)})


def _rule(action: Action, source: Card) -> Mapping[str, Any] | None:
    decisions = action.raw.get("decisions")
    if not isinstance(decisions, Mapping):
        return None
    granted = decisions.get("grantedAbilityRule")
    if isinstance(granted, Mapping):
        return granted
    index = decisions.get("abilityRuleIndex")
    rules = source.rules
    rule = rules[index] if isinstance(index, int) and 0 <= index < len(rules) else None
    return rule if isinstance(rule, Mapping) else None


def _x(action: Action) -> int | None:
    decisions = action.raw.get("decisions")
    value = decisions.get("xValue") if isinstance(decisions, Mapping) else None
    return int(value) if isinstance(value, (int, float)) else None


# -- contributions -------------------------------------------------------------------------------


def contributions(decision: Decision, action: Action, source: Card | None) -> Iterator[tuple[float, str]]:
    """(raw score, reason) for an activation whose parameter picks what a sweep hits."""
    if source is None or action.kind != "activateAbility":
        return
    rule = _rule(action, source)
    if rule is None:
        return
    for sweep in sweeps(rule):
        if sweep.parameter.kind == COUNTER:
            current = _counters(source, sweep.parameter.counter)
        else:
            x = _x(action)
            if x is None:
                continue
            current = x
        net = net_value(sweep, decision, source, current)
        if net is None:
            continue
        yield net, f"Sweep at {current}: takes {net:+.0f} in permanent value (theirs minus ours)."
    setter = counter_setter(rule)
    if setter is not None:
        yield from _setter_contributions(decision, action, source, setter)


def _setter_contributions(decision: Decision, action: Action, source: Card,
                          setter: tuple[str, int | None]) -> Iterator[tuple[float, str]]:
    counter, fixed = setter
    added = fixed if fixed is not None else _x(action)
    if added is None:
        return
    payoffs = [s for rule in source.rules if isinstance(rule, Mapping) for s in sweeps(rule)
               if s.parameter == Parameter(COUNTER, counter)]
    if not payoffs:
        return
    sweep = payoffs[0]
    current = _counters(source, counter)
    values = {}
    for k in _candidate_values(decision, current):
        net = net_value(sweep, decision, source, k)
        if net is None:
            return
        values[k] = net
    best = max(values, key=lambda k: (values[k], -k))
    after = current + added
    if values[best] <= 0 or best == current:
        yield -IDLE_PENALTY * added, f"No counter count beats {current}: adding {added} counters gains nothing."
        return
    gain = values[best] - values[current]
    if after == best:
        yield gain, f"{added} counters reach {best}, the best count: the sweep then nets {values[best]:+.0f}."
    elif after < best:
        yield gain * added / (best - current), f"Counters toward {best}, the best count ({after} after this)."
    else:
        landed = net_value(sweep, decision, source, after) or 0.0
        yield (landed - values[best] - OVERSHOOT_PENALTY * (after - best),
               f"{after} counters overshoot {best}, the best count; counters do not come back.")


def best_count(decision: Decision, source: Card, sweep: SweepByNumber, current: int) -> tuple[int, float] | None:
    """The best reachable count for a counter sweep and its net (None: unreadable filter)."""
    values = {}
    for k in _candidate_values(decision, current):
        net = net_value(sweep, decision, source, k)
        if net is None:
            return None
        values[k] = net
    best = max(values, key=lambda k: (values[k], -k))
    return best, values[best]


__all__: Sequence[str] = ("Parameter", "SweepByNumber", "best_count", "contributions", "counter_setter",
                          "net_value", "sweeps")
