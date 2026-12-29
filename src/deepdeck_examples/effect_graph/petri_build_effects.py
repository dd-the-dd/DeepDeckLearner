"""Net builder, layer 3: an ability's effects as arcs.

Owns `effect_arcs` (the inputs and outputs of one ability, read from the v1 graph's edges and
from the rule), the keywords an ability grants, and the variants of an effect on a target player.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any

from .petri_build_core import CREATURES, TARGET_POWER
from .petri_build_statics import StaticsBuilder
from .petri_combat import shielded
from .petri_ir import (
    FLAG_KEYWORDS,
    LEAVE_EVENTS,
    OWN_REMOVALS,
    X_DECISION,
    Dig,
    _amassed,
    _animation,
    _army_counters,
    _bends_earth,
    _copied_keywords,
    _counter_unless,
    _counters_put_before,
    _dig,
    _earthbent,
    _effect_paths,
    _exiled_to_play,
    _flashback_grants,
    _found_by,
    _gives,
    _graveyard_keyword,
    _is_type,
    _keywords,
    _kicker,
    _kicker_branch,
    _looked_cards,
    _modal_effects,
    _node_at,
    _number,
    _optional_cost,
    _own_counter,
    _permanent_types,
    _read_in_flicker,
    _sacrifices_itself,
    _sacrifices_linked,
    _searches,
    _selection_mode,
    _sends_itself,
    _shrink,
    _swap,
    _target_controllers,
    _target_decision,
    _target_power_life,
    _target_pump,
    _token_key,
    _unless_escaped,
    _walk_effects,
)
from .petri_kinds import ANIMATED, GRANTED, _protection_choices, is_combat_keyword, register_kind
from .petri_net import (
    APPROX_PREFIX,
    BIG_GUARD,
    Expr,
    Least,
    Lin,
    Transition,
    carried_const,
    const,
    tokens,
)
from .petri_zones import BATTLEFIELD_ZONES, ENGINE_STEPS
from .repeated_process import processes, read_process

TARGET_EFFECTS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "dealDamage",
                            "tapPermanent", "gainControlPermanent", "damageByPower", "installLoseAllAbilities"})
"""Effects on a targeted creature the net plays (`NetBuilder.expand_targets`)."""


def _departed_condition(definition: Mapping[str, Any], path: str) -> tuple[str, Any] | None:
    """(target id, filter) of a conditional over the effect at `path` that holds when the chosen
    target, as it last existed, matched a filter ("if it was a ...", `departedObjectMatches`)."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = node.get("condition") if isinstance(node, Mapping) and node.get("kind") == "conditional" else None
        if isinstance(condition, Mapping) and condition.get("kind") == "departedObjectMatches":
            target = condition.get("object") or {}
            if target.get("kind") == "chosenTarget" and target.get("id"):
                return str(target["id"]), condition.get("where")
    return None


X_GATE = 1e6
"""Larger than any arc an X-conditional branch gates (`_x_gate`)."""


def _x_gate(definition: Mapping[str, Any], path: str) -> Expr | None:
    """The effect at `path` in a branch of a conditional comparing the X paid with a number ("if
    X is 5 or more"): an expression of X, `X_GATE` or more where the branch is taken and 0 where it
    is not (X a whole number), to cap the branch's arcs with; None outside such a branch."""
    parts = path.split(".")
    gates: list[Expr] = []
    x = f"bound:chosen:{X_DECISION}"
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        if not isinstance(node, Mapping) or node.get("kind") != "conditional" or condition.get("kind") != "compare":
            continue
        left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
        if not (left.get("kind") == "decisionResult" and left.get("decisionId") == X_DECISION
                and right.get("kind") == "integer" and op in {">=", ">", "<=", "<"}):
            continue
        branch = parts[depth].split("[", 1)[0]
        if branch not in {"then", "else"}:
            continue
        n = _number(right.get("value"))
        least = {">=": n, ">": n + 1}.get(str(op))  # the branch "X >= least" ...
        most = {"<=": n, "<": n - 1}.get(str(op))  # ... or "X <= most"
        if branch == "else":
            least, most = (None, least - 1) if least is not None else (most + 1 if most is not None else None, None)
        if least is not None:
            gates.append(Lin(-X_GATE * (least - 1), ((X_GATE, x, False),), floor=0.0))
        elif most is not None:
            gates.append(Lin(X_GATE * (most + 1), ((-X_GATE, x, False),), floor=0.0))
    if not gates:
        return None
    gate = gates[0]
    for more in gates[1:]:
        gate = Least(gate, more)
    return gate


def _unless_discard(definition: Mapping[str, Any], path: str) -> tuple[Any] | None:
    """The effect at `path` in the branch taken when an offered discard was not made ("discard
    two cards unless you discard a land": a `tryPayCost` of `discardCard`, then a conditional on
    `costWasPaid` false): the filter of the one card discarded instead, in a 1-tuple (None for
    any card); None outside such a branch."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        if not isinstance(node, Mapping) or node.get("kind") != "conditional" or \
                condition.get("kind") != "costWasPaid":
            continue
        branch = parts[depth].split("[", 1)[0]
        if (branch == "then") != (condition.get("value") is False):
            continue  # the branch of a paid cost
        siblings = _node_at(definition.get("rules"), ".".join(parts[:depth - 1]) + "." +
                            parts[depth - 1].split("[", 1)[0]) if depth > 1 else None
        for effect in [e for e in siblings if isinstance(e, Mapping)] if isinstance(siblings, list) else []:
            cost = effect.get("cost") or {}
            if effect.get("kind") == "tryPayCost" and effect.get("id") == condition.get("decisionId") \
                    and cost.get("kind") == "discardCard":
                return (cost.get("where"),)
    return None


def _targets_a_player(definition: Mapping[str, Any], path: str) -> bool:
    """Is the effect at `path` aimed at a chosen target that may be either player (its
    candidates are players or any target, not only opponents)?"""
    decision = _target_decision(definition, path, "player", "recipient")
    if decision is None:
        return False
    candidates = decision.get("candidates") or {}
    kinds = {candidates.get("kind")} | {part.get("kind") for part in candidates.get("sets") or []
                                        if isinstance(part, Mapping)}
    if (candidates.get("where") or {}).get("kind") == "isOpponentOf" and candidates.get("kind") == "players":
        return False  # "target opponent": players filtered to the opponents
    return bool(kinds & {"players", "anyTarget"})


def _delayed_exile_step(definition: Mapping[str, Any], path: str) -> str | None:
    """The step at whose beginning the tokens the `createTokens` at `path` makes are exiled, by a
    delayed trigger the same ability installs (it captures their binding and moves them to
    exile, CR 603.7); None otherwise."""
    from .cast_profile import _walk

    made = _node_at(definition.get("rules"), path)
    head = re.match(r"rules\[\d+\]", path)
    if not isinstance(made, Mapping) or made.get("kind") != "createTokens" or not made.get("bind") or not head:
        return None
    bind = str(made["bind"])
    for node in _walk(_node_at(definition.get("rules"), head.group(0))):
        if node.get("kind") != "installDelayedStepTrigger" or bind not in (node.get("captureBindings") or []):
            continue
        if any(e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "exile" and
               (e.get("cards") or {}).get("binding") == bind for e in _walk(node.get("effects"))):
            return ENGINE_STEPS.get(str(node.get("step")), str(node.get("step")))
    return None


def _delayed_leave(definition: Mapping[str, Any], path: str) -> tuple[str, str] | None:
    """(the step, "exile" or "sacrifice") at whose beginning the card the `moveCards` at `path` puts onto the
    battlefield leaves it again, by a delayed trigger the same ability installs (it captures their binding,
    CR 603.7: "exile it at the beginning of the next end step"); None when it stays."""
    from .cast_profile import _walk

    moved = _node_at(definition.get("rules"), path)
    head = re.match(r"rules\[\d+\]", path)
    if not isinstance(moved, Mapping) or moved.get("kind") != "moveCards" or not moved.get("bind") or not head:
        return None
    bind = str(moved["bind"])
    for node in _walk(_node_at(definition.get("rules"), head.group(0))):
        if node.get("kind") != "installDelayedStepTrigger" or bind not in (node.get("captureBindings") or []):
            continue
        for e in node.get("effects") or []:
            how = {"exilePermanent": "exile", "sacrificePermanent": "sacrifice"}.get(str(e.get("kind")))
            if how is not None and (e.get("permanent") or {}).get("binding") == bind:
                return ENGINE_STEPS.get(str(node.get("step")), str(node.get("step"))), how
    return None


def _in_delayed_leave(definition: Mapping[str, Any], path: str) -> bool:
    """The effect at `path` is the leaving `_delayed_leave` reads on the move it follows."""
    node = _node_at(definition.get("rules"), path)
    bind = (node.get("permanent") or {}).get("binding") if isinstance(node, Mapping) else None
    head = path.split(".", 1)[0]
    return bind is not None and any(
        effect.get("kind") == "moveCards" and effect.get("bind") == bind and _delayed_leave(definition, at) is not None
        for at, effect in _effect_paths(_node_at(definition.get("rules"), head), head))


def _later_step(node: Any) -> tuple[str, bool] | None:
    """(the step, its controller's only) of a delayed trigger that stands on its own (CR 603.7: "draw a card at the
    beginning of the next turn's upkeep"): it captures nothing and waits for no turn of its own; None otherwise."""
    if not isinstance(node, Mapping) or node.get("kind") != "installDelayedStepTrigger" or any(
            node.get(key) for key in ("captureBindings", "captureReferences", "gameTurnOrdinal", "duringTurn")):
        return None
    turn = (node.get("turnOf") or {}).get("kind")
    if turn not in {None, "controllerOf"}:
        return None
    return ENGINE_STEPS.get(str(node.get("step")), str(node.get("step"))), turn is not None


def _pay_or_lose(node: Any) -> Any:
    """The mana cost of "pay {3}{U}{U}. If you don't, you lose the game" (the Pacts), a delayed trigger's only effect."""
    effects = (node.get("effects") or []) if isinstance(node, Mapping) else []
    if len(effects) != 1 or effects[0].get("kind") != "optionalPayCostPerformEffects" or effects[0].get("effects"):
        return None
    cost, declined = effects[0].get("cost") or {}, effects[0].get("declineEffects") or []
    if cost.get("kind") != "payMana" or [e.get("kind") for e in declined] != ["loseGame"] or \
            (declined[0].get("player") or {}).get("kind") != "controllerOf":
        return None
    return cost.get("manaCost")


def _in_later_trigger(definition: Mapping[str, Any], path: str) -> bool:
    """The effect at `path` is one of a delayed trigger the net plays at its step (`later_triggers`)."""
    parts = path.split(".")
    return len(parts) > 2 and _later_step(_node_at(definition.get("rules"), ".".join(parts[:2]))) is not None


def _put_back(quantity: Any) -> float | None:
    """How many cards of a hand go into the library: a fixed count, as many as the hand holds."""
    if not isinstance(quantity, Mapping):
        return None
    if quantity.get("kind") == "integer":
        return float(quantity.get("value") or 0)
    if quantity.get("kind") == "minimum":
        fixed = [float(o.get("value") or 0) for o in quantity.get("operands") or [] if o.get("kind") == "integer"]
        rest = [o for o in quantity.get("operands") or [] if o.get("kind") != "integer"]
        if len(fixed) == 1 and all((o.get("objects") or {}).get("kind") == "cardsInZone" and
                                   ((o["objects"].get("zone") or {}).get("kind")) == "hand" for o in rest):
            return fixed[0]
    return None


def _in_delayed_trigger(definition: Mapping[str, Any], path: str) -> bool:
    """The effect at `path` lies inside a delayed trigger an ability installs (CR 603.7)."""
    head = re.match(r"rules\[\d+\](?:\.effects\[\d+\])+", path)
    if not head:
        return False
    steps = re.findall(r"\.effects\[\d+\]", head.group(0))
    at = head.group(0)[: head.group(0).index(".effects")]
    for step in steps[:-1] if path == head.group(0) else steps:
        at += step
        node = _node_at(definition.get("rules"), at)
        if isinstance(node, Mapping) and node.get("kind") in {"installDelayedStepTrigger", "installCreatedTrigger"}:
            return True
    return False


def _created_trigger_read(node: Any) -> bool:
    """A trigger an effect creates that the net plays (`_installs`): until end of turn, each time a
    permanent leaves the battlefield or a spell is cast."""
    event = (node.get("event") or {}) if isinstance(node, Mapping) else {}
    return isinstance(node, Mapping) and node.get("kind") == "installCreatedTrigger" and not node.get("oneShot") and \
        (node.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn" and \
        event.get("kind") in {*LEAVE_EVENTS, "spellCast"} and not (event.get("object") or {}).get("kind") and \
        not event.get("targets")


def _in_created_trigger(definition: Mapping[str, Any], path: str) -> bool:
    """The effect at `path` is one of a created trigger the net plays, with moves of its own
    (`installed_triggers`)."""
    parts = path.split(".")
    return any(_created_trigger_read(_node_at(definition.get("rules"), ".".join(parts[:depth])))
               for depth in range(1, len(parts)))


def _taps_itself(rules: Any, edge: Mapping[str, Any]) -> bool:
    """"Tap it": a `tapPermanent` of the ability's own source."""
    node = _node_at(rules, str(edge.get("provenance", {}).get("path", "")))
    return isinstance(node, Mapping) and (node.get("permanent") or {}).get("kind") == "self"


def _returns_itself(rules: Any, index: int) -> bool:
    """An ability activated from the graveyard whose effect moves its own card from there."""
    rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
    return rule.get("activationZone") == "graveyard" and [
        (e.get("cards") or {}).get("kind") for e in rule.get("effects") or [] if e.get("kind") == "moveCards"] == ["self"]


OPPOSITE = {">=": "<", "<": ">=", ">": "<=", "<=": ">", "==": "!=", "!=": "=="}


def _times(weight: Expr, by: float) -> Expr:
    """A weight of `Lin` and `Least`, multiplied by a positive number."""
    if isinstance(weight, Least):
        return Least(_times(weight.a, by), _times(weight.b, by))
    if isinstance(weight, Lin):
        return Lin(weight.const * by, tuple((c * by, p, h) for c, p, h in weight.terms), floor=weight.floor * by)
    return weight


def _off_the_hand(weight: Expr, hand: str) -> Expr:
    """A weight read as a spell cast from the hand resolves: the spell itself is no longer in the hand."""
    if isinstance(weight, Least):
        return Least(_off_the_hand(weight.a, hand), _off_the_hand(weight.b, hand))
    if isinstance(weight, Lin):
        return replace(weight, const=weight.const - sum(c for c, p, _ in weight.terms if p == hand))
    return weight


HALVED = 20
"""The life points of a rounded half that have an arc each (`_half_life`): exact up to twice as much life."""


def _half_life(quantity: Any, owner: str) -> list[tuple[str, Expr]]:
    """"Loses half their life, rounded up" (or down) as arcs of one loss, whole life points only: the k-th point is
    lost while more than 2k life is left (2k + 1 when rounded down). Past `HALVED` points the rest is a plain half.
    Empty when the quantity is not half the loser's life."""
    if not isinstance(quantity, Mapping) or quantity.get("kind") != "divide" or quantity.get("round") not in {"up", "down"}:
        return []
    life, by = quantity.get("left") or {}, quantity.get("right") or {}
    if life.get("kind") != "lifeTotal" or (life.get("player") or {}).get("kind") != "triggeringPlayer" or \
            by.get("kind") != "integer" or by.get("value") != 2:
        return []
    first = 0.0 if quantity["round"] == "up" else 1.0

    def above(least: float, share: float = 1.0) -> Lin:
        return Lin(-least * share, ((share, f"startLife:{owner}", False), (share, f"lifeGained:{owner}", False),
                                    (-share, f"lifeLost:{owner}", False)), floor=0.0)

    lost = f"lifeLost:{owner}"
    return [*((lost, Least(const(1), above(first + 2 * k))) for k in range(HALVED)), (lost, above(first + 2 * HALVED, 0.5))]


class EffectsBuilder(StaticsBuilder):
    """An ability's effects as input and output arcs."""

    def effect_arcs(self, side: str, name: str, index: int) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[Mapping[str, Any], str, str]]]:
        """Inputs and outputs from the v1 edges of one ability; the moves that pick a card by name
        (a tutor, a fetch, a reanimation) are returned apart, to expand by card."""
        self._scope = (side, name)
        try:
            return self._effect_arcs(side, name, index)
        finally:
            self._scope, self._put_before = None, {}

    def _unless_controls(self, amount: Expr, owner: str, where: Any) -> Expr:
        """A player's loss for "each opponent who controls no <permanent>" (a `filterPlayers`
        whose filter counts that player's matching permanents below 1): nothing while a creature
        of a matching kind of that player is on the battlefield. Constant amounts only; another
        filter is not read (the loss stays)."""
        if not where:
            return amount
        value = amount.constant()
        operand = where.get("operand") or {} if isinstance(where, Mapping) and where.get("kind") == "not" else {}
        left, right = operand.get("left") or {}, operand.get("right") or {}
        if value is None or operand.get("kind") != "compare" or operand.get("operator") != ">=" or \
                left.get("kind") != "countPermanents" or right.get("kind") != "integer" or _number(right.get("value")) != 1:
            self.net.unclassified["playerFilter:unread"] += 1
            return amount
        terms = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("base") or kind)) or \
                self.definition_of(q, kind, info)
            if q == owner and definition is not None and (not left.get("where") or self._matches(definition, left["where"])):
                terms += [(-value, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES]
        return Lin(value, tuple(terms), 0.0) if terms else amount

    def _team_pump(self, side: str, name: str, path: str) -> list[tuple[str, Expr]]:
        """+X/+Y until end of turn on each creature of a side (each permanent the filter accepts):
        each creature kind of that side gets it on its own `boostEot` and `toughEot`, weighted by
        its presence, as the creatures there now are the ones affected (CR 611.2c). A constant or a
        count ("+X/+X, where X is the number of creatures you control"), the count of that moment;
        else nothing (the side-wide pump stays). A negative toughness (-1/-1 on each
        nonwhite creature) may leave a kind with none: it dies then (`zero_toughness_dies`)."""
        from .graph import other

        effect = _node_at((self.definitions.get(side, {}).get(name) or {}).get("rules"), path)
        if not isinstance(effect, Mapping) or not effect.get("duration") or \
                (effect.get("object") or {}).get("kind") != "eachPermanent":
            return []
        values = [effect.get(key) or {} for key in ("power", "toughness")]
        amounts = [carried_const(_number(v.get("value")) or 0.0) if v.get("kind") == "integer" else self.quantity(v, side) for v in values]
        if any(v.get("kind") != "integer" and (not isinstance(w, Lin) or not w.terms or w.const < 0 or
                                               any(coef < 0 for coef, _, _ in w.terms)) for v, w in zip(values, amounts, strict=True)):
            return []
        toughness = amounts[1].constant()
        target = effect["object"]
        player = (target.get("player") or {}).get("kind")
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        arcs: list[tuple[str, Expr]] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definition_of(q, kind, info)
            if q not in sides or (target.get("where") and definition is not None
                                  and not self._matches(definition, target["where"])):
                continue
            if target.get("excludeSource") and q == side and info.get("card") == name and not info.get("token"):
                # "each other creature": the source's kind keeps its toughness (another creature of
                # the same card shares the kind's places, so it keeps it too)
                continue
            for place, weight in ((f"boostEot:{q}:{kind}", amounts[0]), (f"toughEot:{q}:{kind}", amounts[1])):
                amount = weight.constant()
                if amount is None:  # a count: the whole of it where a creature of the kind is
                    arcs.append((place, Least(weight, Lin(0.0, tuple((BIG_GUARD, f"{zone}:{q}:{kind}", False)
                                                                     for zone in BATTLEFIELD_ZONES)))))
                elif amount:
                    # the amount once, if any creature of the kind is there (at most it, at least it
                    # when it is negative)
                    there = Lin(0.0, tuple((amount, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES),
                                floor=min(amount, 0.0))
                    arcs.append((place, Least(const(amount), there) if amount > 0 else there))
            if toughness is not None and toughness < 0:
                self.shrunk.add((q, kind))
        return arcs

    def _effect_arcs(self, side: str, name: str, index: int) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[Mapping[str, Any], str, str]]]:
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        ability = f"ability:{side}:{name}:{index}"
        edges = self.edges.get(ability, [])
        other_side = "opponent" if side == "me" else "me"
        draw_paths = {(e["from"], e["provenance"].get("path")) for e in edges
                      if e["type"] == "consumes" and str(e["from"]).endswith(":library")}
        ability_card = self.definitions.get(side, {}).get(name) or {}
        self._departed_arcs[ability] = []  # this reading's, not an earlier one's
        self._event_arcs[ability] = []

        def gated_edges() -> Iterator[Mapping[str, Any]]:
            # an effect under "if X is N or more" (a conditional comparing the X paid with a
            # number): its arcs count only for the X that meet it, once X is bound (`chosen_variants`)
            for edge in edges:
                at = str(edge.get("provenance", {}).get("path", ""))
                gate = _x_gate(ability_card, at) or self._branch_taken(ability_card, at, side)
                n_in, n_out = len(inputs), len(outputs)
                self._put_before = _counters_put_before(ability_card.get("rules"), at)
                yield edge
                if gate is not None:
                    inputs[n_in:] = [(p, Least(w, gate)) for p, w in inputs[n_in:]]
                    outputs[n_out:] = [(p, Least(w, gate)) for p, w in outputs[n_out:]]
                departed = _departed_condition(ability_card, at)
                if departed is not None and outputs[n_out:]:
                    # "if it was a <filter>": done on the target variants whose card matches
                    self._departed_arcs[ability].append((departed[0], departed[1], outputs[n_out:]))
                    del outputs[n_out:]
                if edge.get("eventController"):
                    # on "that creature's controller": the player whose permanent the event names
                    owner = str(edge["to"] if edge["type"] == "targets" else edge["from"]).split(":")[1]
                    self._event_arcs[ability] += [(owner, arc) for arc in outputs[n_out:]]

        own_rules = ability_card.get("rules") or []
        copied_keywords = 0 <= index < len(own_rules) and isinstance(own_rules[index], Mapping) and \
            _copied_keywords(own_rules[index]) is not None
        own_rule = own_rules[index] if 0 <= index < len(own_rules) and isinstance(own_rules[index], Mapping) else {}
        amassed, earth, dig, give = _amassed(own_rule), _earthbent(own_rule), _dig(own_rule), _gives(own_rule)
        exiled, swapped = _exiled_to_play(own_rule), _swap(own_rule) is not None
        for edge in gated_edges():
            kind = edge["type"]
            q = edge.get("quantity")
            if self._other_mode(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                continue  # an effect of a mode this move does not choose
            done = _node_at(own_rules, str(edge.get("provenance", {}).get("path", "")))
            if amassed is not None and isinstance(done, Mapping) and (done.get("kind") == "createTokens" or _army_counters(done)):
                continue  # amass: one request (`amasses`)
            if dig is not None and id(done) in dig.nodes:
                continue  # looked at, taken, the rest put away: one request (`dig_requests`)
            if swapped and ".costs[" not in str(edge.get("provenance", {}).get("path", "")):
                continue  # a permanent for a card of a graveyard: `swap_variants`
            if give is not None and id(done) in give.nodes:
                continue  # a card given to cast for free: one request (`given_casts`)
            if exiled is not None and id(done) in exiled.nodes:
                continue  # exiled, to be played from there: `play_exiled`
            if edge.get("flip") and name in self.backs[side]:
                continue  # its other face enters (`_other_face`)
            if earth is not None and _bends_earth(done):
                continue  # earthbend: one request (`earthbends`)
            if kind == "protects" and edge.get("everything"):
                # protection from everything until my next turn: no damage reaches me, nothing targets me
                outputs += [(place, const(BIG_GUARD)) for place in self.protections(side)]
                continue
            option = _optional_cost(ability_card)
            if option is not None and str(edge.get("provenance", {}).get("path", "")).startswith(option.path):
                continue  # a cost its caster may decline: the cast that pays it does (`kicker_sacrifices`)
            branch = _kicker_branch(ability_card, str(edge.get("provenance", {}).get("path", "")))
            if branch is not None and (branch == "then") != self._kicked:
                # "if this spell was kicked": the cast with its kicker paid (`@kicked`, `casts`)
                # does the `then` branch, the other cast the `else` branch
                if branch == "then" and _kicker(ability_card) is None:
                    self.net.unclassified[f"kicked:{edge.get('effect')}"] += 1  # a kicker no cast pays
                continue
            if self._only_path is not None:
                if not str(edge.get("provenance", {}).get("path", "")).startswith(self._only_path):
                    continue  # another effect of the ability than the created trigger's
            elif _in_delayed_trigger(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                if _read_in_flicker(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                    continue  # the exiled target's return at that step (`delayed_flickers`)
                if _in_created_trigger(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                    continue  # done each time the created trigger fires (`installed_triggers`)
                if _in_later_trigger(ability_card, str(edge.get("provenance", {}).get("path", ""))) or \
                        _in_delayed_leave(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                    continue  # done at its step (`later_triggers`, `delayed_exile_moves`)
                # a delayed trigger's effect ("at the beginning of the next end step, sacrifice
                # it"): not done as the ability resolves, so the next main phase and combat do not see it
                self.net.unclassified[f"delayed:{edge.get('effect')}"] += 1
                continue
            if kind == "produces" and edge["from"] == ability:
                _, owner, resource = str(edge["to"]).split(":", 2)
                if resource == "hand" and isinstance(q, Mapping) and q.get("kind") == "revealUntil" and \
                        q.get("count") == 1:
                    if "track" not in q:  # (the lands among them are the same cards) one, then more: `hunts_go_on`
                        hunt = self.net.place(f"hunt:{owner}:{name}", "rule", owner)
                        self.hunts[hunt] = (owner, q.get("stop"))
                        outputs += [(f"drawReq:{owner}", const(1)), (hunt, const(1))]
                    continue
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource == "hand":
                    arc = (f"drawReq:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness" and \
                        _shrink(self.definitions.get(side, {}).get(name) or {},
                                str(edge.get("provenance", {}).get("path", ""))) is not None:
                    picks.append((edge, "target", resource))  # -X/-X on a target creature
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness" and \
                        (team := self._team_pump(side, name, str(edge.get("provenance", {}).get("path", "")))):
                    outputs += team  # each creature of a side: on each kind there
                elif resource == "creatures" and edge.get("effect") == "modifyPowerToughness":
                    # a pump: its power lands with my first unblocked hit (`self_pumps` puts a pump
                    # on the ability's own creature on that creature)
                    outputs.append((f"powerEot:{owner}", amount))
                    at = str(edge.get("provenance", {}).get("path", ""))
                    card = self.definitions.get(side, {}).get(name) or {}
                    if _target_pump(card, at) is not None and "foe" in _target_controllers(card, at):
                        picks.append((edge, "target", resource))  # or on an opponent's creature
                elif resource == "creatures" and edge.get("effect") == "setBasePowerToughness" and \
                        ((_node_at((self.definitions.get(side, {}).get(name) or {}).get("rules"),
                                   str(edge.get("provenance", {}).get("path", ""))) or {}).get("object")
                         or {}).get("kind") == "chosenTarget":
                    continue  # a target's new body: the kind it becomes (`_becomes`, `expand_targets`)
                elif resource == "creatures":
                    power = edge.get("power")
                    power_expr = self.quantity(power, owner) if power is not None else const(0)
                    animation = _animation(self.definitions.get(side, {}).get(name) or {})
                    if edge.get("untilEndOfTurn") and animation is not None and animation[0] == index and \
                            (side, name + ANIMATED) in self.net.kinds:
                        # it becomes a creature: the untapped permanent moves to its creature kind
                        inputs.append((f"bf:{side}:{name}", const(1)))
                        outputs += [(f"bf:{side}:{name}{ANIMATED}", const(1)), (f"creatures:{side}", const(1))]
                    elif edge.get("untilEndOfTurn"):
                        outputs.append((f"powerEot:{owner}", power_expr))
                    elif str(edge.get("provenance", {}).get("path", "")).startswith("typeLine"):
                        continue  # the creature's own body: its cast adds it
                    else:
                        made = _node_at(self.definitions.get(side, {}).get(name, {}).get("rules"),
                                        str(edge.get("provenance", {}).get("path", "")))
                        token = self.token_kinds.get((owner, _token_key((made or {}).get("token")))) \
                            if isinstance(made, Mapping) else None
                        if token is None or (owner, token) not in self.net.kinds:
                            token = f"token:{name}:{index}"
                            value = power_expr.constant() or 0.0
                            register_kind(self.net, owner, token, power=value, toughness=max(1.0, value), card=name)
                        # a token with haste may attack at once: it enters ready
                        ready = "haste" in self.net.kinds[(owner, token)]["keywords"]
                        entered = [(f"creatures:{owner}", amount), (f"perms:{owner}", amount),
                                   (f"{'atk' if (made or {}).get('attacking') else 'bf' if ready else 'new'}"
                                    f":{owner}:{token}", amount)]
                        spec = (made or {}).get("token") if isinstance(made, Mapping) else None
                        types = {"Creature", *_permanent_types(self.definitions.get(owner, {}).get(token) or {}),
                                 *((spec.get("types") or []) if isinstance(spec, Mapping) else [])}
                        if "Artifact" in types:
                            entered.append((f"artifacts:{owner}", amount))  # an artifact creature token
                        entered += self._tokens_enter(owner, token, amount, types)
                        step = _delayed_exile_step(ability_card, str(edge.get("provenance", {}).get("path", "")))
                        if step is not None:
                            # "exile them at the beginning of the next end step": the tokens owed (`delayed_exiles`)
                            place = self.net.place(f"delayed:{owner}:{token}:{step}", "rule", owner)
                            self.delayed_exiles.add((owner, token, step))
                            entered.append((place, amount))
                        outputs += self.times_tokens(owner, entered)
                elif resource == "counters" and (own := _own_counter(
                        _node_at(ability_card.get("rules"), str(edge.get("provenance", {}).get("path", ""))))):
                    if copied_keywords:
                        continue  # those the target has (`_keyword_copies`)
                    # counters put on the ability's own permanent: its counters, not its controller's
                    outputs.append((self.net.place(f"pctr:{side}:{name}:{own}", "counter", side), amount))
                elif resource == "counters":
                    counter = str(edge.get("counter") or "")
                    outputs.append((f"poison:{owner}" if counter == "poison" else f"counters:{owner}", amount))
                elif resource == "life" and _target_power_life(ability_card):
                    # the life of the target's controller: each target's variant gives it
                    outputs.append((f"lifeGained:{owner}", tokens(TARGET_POWER)))
                elif resource == "life":
                    outputs.append((f"lifeGained:{owner}", amount))
                elif resource == "win":
                    outputs.append((f"wins:{owner}", const(1)))
                elif resource == "landDrops":
                    outputs.append((f"landDrops:{owner}", amount))
                elif resource in {"artifacts", "permanents", "lands"}:
                    short = {"artifacts": "artifacts", "permanents": "perms", "lands": "lands"}[resource]
                    piece = str(edge.get("tokenName") or "")
                    count = amount if piece in self.pieces[owner] else const(1)
                    entered = [(f"{short}:{owner}", count), (f"perms:{owner}", count)] \
                        if short != "perms" else [(f"perms:{owner}", count)]
                    if piece in self.pieces[owner]:
                        entered.append((f"bf:{owner}:{piece}", amount))  # its abilities can be used
                    # it enters (a Treasure fires "whenever an artifact enters"): its types, the
                    # predefined token's or the inline one's, else the resource's
                    made = _node_at(self.definitions.get(side, {}).get(name, {}).get("rules"),
                                    str(edge.get("provenance", {}).get("path", "")))
                    spec = made.get("token") if isinstance(made, Mapping) else None
                    types = set(_permanent_types(self.definitions[owner].get(piece) or {})) if piece in self.pieces[owner] \
                        else {str(t) for t in spec.get("types") or []} if isinstance(spec, Mapping) and spec.get("types") \
                        else {"Artifact"} if short == "artifacts" else {"Land"} if short == "lands" else set()
                    entered += self._tokens_enter(owner, piece or f"token:{name}:{index}", count, types)
                    outputs += self.times_tokens(owner, entered) if isinstance(spec, Mapping) else entered
                elif resource == "mana":
                    continue  # mana abilities are read with their colours; reducers are statics
                elif resource == "stack" and (copied := self._copied_spells(ability_card, edge)) is not None:
                    # "copy target spell you control": a trigger place its copies take (`copy_stack_items`)
                    place = self.net.place(f"trig:{side}:{name}:copy{index}", "event", side, "copies a spell")
                    self.stack_copies[place] = (side, name, *copied)
                    outputs.append((place, const(1)))
                else:
                    self.net.unclassified[f"edge:produces:{resource}"] += 1
            elif kind == "targets" and edge["from"] == ability:
                _, owner, resource = str(edge["to"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource == "life" and edge.get("effect") is None and not edge.get("playerWhere") and \
                        (halves := _half_life(q, owner)):
                    outputs += halves
                elif resource == "life" and edge.get("effect") in (None, "dealDamage"):
                    # damage to a player is life lost; "any target" also has a creature edge,
                    # whose variants drop this arc (`expand_targets`)
                    if edge.get("effect") == "dealDamage":
                        amount = shielded(self.net, amount, owner, side, False)
                    arc = (f"lifeLost:{owner}", self._unless_controls(amount, owner, edge.get("playerWhere")))
                    outputs.append(arc)
                    self._face[(ability, str(edge.get("provenance", {}).get("path")))] = arc
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "creatures" and edge.get("effect") == "dealDamageEach":
                    # damage to each creature of a filter: an amount pending on the side, which
                    # `sweeps` spreads over the kinds the filter accepts once all are registered
                    place = self.net.place(f"swept:{owner}:{name}:{index}", "rule", owner)
                    self.sweep_filters[place] = edge.get("filter")
                    outputs.append((place, amount))
                elif resource in {"creatures", "permanents"} and edge.get("effect") == "destroyPermanent" and \
                        (each := self._each_destroyed(side, name, str(edge.get("provenance", {}).get("path", ""))))\
                        is not None:
                    # "destroy each permanent a filter accepts": no target; `destroy_each` moves them
                    # once every kind is registered (one placeholder per effect, whatever its edges)
                    place = self.net.place(f"eachDestroy:{side}:{name}:{index}:{len(self.each_destroys)}", "rule", side)
                    if not any(self.each_destroys.get(p) == each for p, _ in outputs):
                        self.each_destroys[place] = each
                        outputs.append((place, const(1)))
                elif edge.get("effect") == "tapPermanent" and _taps_itself(own_rules, edge):
                    continue  # its own source, no target (`activated`)
                elif resource == "lands" and edge.get("effect") in {"destroyPermanent", "exilePermanent"} and \
                        _target_decision(ability_card, str(edge.get("provenance", {}).get("path", "")), "permanent"):
                    # "destroy target nonbasic land": one edge per player, one set of variants
                    path = edge.get("provenance", {}).get("path")
                    if owner != side or not any(
                            e["type"] == "targets" and e.get("provenance", {}).get("path") == path
                            and str(e["to"]).startswith(f"res:{other_side}:") for e in edges):
                        picks.append((edge, "target", resource))
                elif resource in {"creatures", "permanents", "artifacts"} and owner != side and \
                        edge.get("effect") in TARGET_EFFECTS and not self.own_choice(side, name, index):
                    picks.append((edge, "target", resource))
                elif resource in {"creatures", "permanents", "artifacts"} and edge.get("effect") in OWN_REMOVALS:
                    # a removal of its controller's own creature: the opponent's edge of the same
                    # effect has its variants on my creatures too (`expand_targets`); alone, it is
                    # "target creature you control"
                    path = edge.get("provenance", {}).get("path")
                    if not any(e["type"] == "targets" and e.get("provenance", {}).get("path") == path
                               and str(e["to"]).startswith(f"res:{other_side}:") for e in edges):
                        picks.append((edge, "target", resource))
                elif resource == "hand" and (f"res:{owner}:library", edge["provenance"].get("path")) in draw_paths:
                    arc = (f"drawReq:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "hand" and edge.get("effect") == "discardCards":
                    # a target player discards as the effect resolves, after its draws ("draw
                    # three, then discard two"): a request on that player, which `discard_requests`
                    # resolves card by card; "unless they discard a land" has a request of its own
                    path = str(edge.get("provenance", {}).get("path", ""))
                    unless = _unless_discard(self.definitions.get(side, {}).get(name) or {}, path)
                    # each player's place: the variant aimed at the other player mirrors the arc
                    # (`player_variants`)
                    for q in self.net.players:
                        if unless is None:
                            self.net.place(f"discardReq:{q}", "rule", q)
                        else:
                            here = self.net.place(f"discardUnless:{name}@{path}:{q}", "rule", q)
                            self.discard_unless[here] = (q, amount, unless[0])
                    arc = (f"discardReq:{owner}" if unless is None else f"discardUnless:{name}@{path}:{owner}", amount)
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource == "lands" and edge.get("effect") == "returnToOwnersHand" and owner == side:
                    picks.append((edge, "ownLand", resource))  # a land of mine back to my hand
                elif resource == "counters":
                    outputs.append((f"poison:{owner}" if str(edge.get("counter")) == "poison"
                                    else f"counters:{owner}", amount))
                elif _counter_unless(own_rule) is None:  # (else: paid by the move that targets it, `targeting_paid`)
                    self.net.unclassified[f"edge:targets:{resource}"] += 1
            elif kind == "consumes" and edge["to"] == ability:
                _, owner, resource = str(edge["from"]).split(":", 2)
                amount = self.quantity(q, owner) if q is not None else const(1)
                if resource in {"life", "counters"} and ".costs[" in str(edge.get("provenance", {}).get("path", "")):
                    continue  # a life or counter cost: the rule's costs pay it, with its amount
                if resource == "life" and (halves := _half_life(q, owner)) and not edge.get("playerWhere"):
                    outputs += halves
                elif resource == "life":
                    arc = (f"lifeLost:{owner}", self._unless_controls(amount, owner, edge.get("playerWhere")))
                    outputs.append(arc)
                    self._note_player_arc(ability, side, name, edge, owner, arc)
                elif resource in {"library", "mana"}:
                    continue  # draws are the draw transitions; mana costs come from the rule
                elif resource == "counters" and ".costs[" in str(edge.get("provenance", {}).get("path", "")):
                    continue  # a counter cost (loyalty, "remove three counters"): the rule's costs pay it
                elif resource == "counters" and (removed := _node_at(
                        own_rules, str(edge.get("provenance", {}).get("path", "")))) and (taken_off := _own_counter(removed)):
                    # "remove an ice counter from this": from its own counters
                    place = self.net.place(f"pctr:{side}:{name}:{taken_off}", "counter", side)
                    self.spent_counters.add(place)
                    count = removed.get("count")
                    inputs.append((place, const(float(count)) if isinstance(count, int) else amount))
                elif resource == "counters":
                    inputs.append((f"counters:{owner}", amount))
                elif resource in {"creatures", "permanents"} and index < len(own_rules) and \
                        own_rules[index].get("kind") == "triggeredAbility" and _sacrifices_itself(
                            _node_at(own_rules, str(edge.get("provenance", {}).get("path", "")))):
                    # it sacrifices itself, wherever it is on the battlefield: `sacrifices_asked`
                    place = self.net.place(f"sacReq:{side}:{name}", "rule", side)
                    if not any(p == place for p, _ in outputs):
                        outputs.append((place, const(1)))
                    if _unless_escaped(own_rules, str(edge.get("provenance", {}).get("path", ""))):
                        self.unless_escaped.add((side, name, index))
                elif isinstance(done, Mapping) and (done.get("permanent") or {}).get("kind") == "linkedObject" and \
                        _sacrifices_linked(ability_card):
                    continue  # the creature it was on, asked as the Aura leaves (`auras_leave`)
                elif resource in {"creatures", "permanents"} and not edge.get("selfLoss"):
                    inputs.append((f"{'creatures' if resource == 'creatures' else 'perms'}:{owner}", const(1)))
                else:
                    self.net.unclassified[f"edge:consumes:{resource}"] += 1
            elif kind == "moves" and edge.get("via") == ability and edge.get("eventCard"):
                # the card a trigger's event names: moved by its trigger split per card
                # (`card_trigger`), never by a pick among the cards of the zone
                continue
            elif kind == "moves" and edge.get("via") == ability:
                _, owner, source = str(edge["from"]).split(":", 2)
                _, owner_to, target = str(edge["to"]).split(":", 2)
                if source == "exile" and _read_in_flicker(ability_card, str(edge.get("provenance", {}).get("path", ""))):
                    continue  # the exiled target comes back: read on each of its variants (`expand_targets`)
                at = str(edge.get("provenance", {}).get("path", ""))
                if source == "library" and _looked_cards(own_rules, at):
                    continue  # surveil, scry: its player chooses among the cards looked at (`_library_seen`)
                if source == "hand" and target == "lands" and (q or {}).get("kind") == "all" and owner == owner_to:
                    self._lands_enter(owner, inputs, outputs)
                    continue
                whole_hand = source == "hand" and target == "graveyard" and (q or {}).get("kind") == "all" and \
                    (".costs[" in at or (_node_at(own_rules, at) or {}).get("kind") == "discardHand")
                every = whole_hand or (q or {}).get("kind") == "all" and (
                    source == "graveyard" and target == "exile" or source in {"hand", "graveyard"} and target == "library")
                # (a whole graveyard exiled: `graveyards_exiled` takes every card of it)
                amount = self.quantity(q, owner) if q is not None and not every else const(1)
                if source == "graveyard" and target == "hand" and _returns_itself(own_rules, index):
                    # "return this card from your graveyard to your hand": the card itself
                    inputs += [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
                    outputs += [(f"hand:{side}:{name}", const(1)), (f"hand:{side}", const(1))]
                    continue
                if source == "graveyard" and target in {"exile", "library", "hand"} and index < len(own_rules) and \
                        _sends_itself([own_rules[index]]) == target and \
                        ((_node_at(own_rules, str(edge.get("provenance", {}).get("path", ""))) or {})
                         .get("cards") or {}).get("kind") == "self":
                    continue  # the spell sends itself there instead of going to the graveyard (`cast`)
                if source == "library" and target in {"hand", "lands", "creatures", "permanents", "artifacts"} and \
                        ((finder := _found_by(own_rules, at)) is not None or owner == owner_to != side):
                    # "its controller may search their library" (Ghost Quarter), "each player searches": the other
                    # player's search, or that of the target's controller (`searches_of_the_target`)
                    if owner == owner_to:
                        owed = self.net.place(f"owed:{owner}:pick:{name}:{index}", "rule", owner)
                        if not any(p == owed for p, _ in outputs):
                            outputs.append((owed, const(1)))
                        self.owed_picks[owed] = (edge, source, target, name)
                        if finder is not None:
                            self.finders[owed] = owner
                    continue
                if edge.get("chooser") not in {None, side} and owner == owner_to == edge.get("chooser") and \
                        source == "graveyard" and target in {"creatures", "permanents"}:
                    # the other player's own pick ("each player returns a creature card from their
                    # graveyard"): theirs to make as the move resolves (`owed_pick_moves`)
                    owed = self.net.place(f"owed:{owner}:pick:{name}:{index}", "rule", owner)
                    outputs.append((owed, const(1)))
                    self.owed_picks[owed] = (edge, source, target, name)
                    continue
                if source == "library" and target == "graveyard":
                    # mill: cards removed from the library, a counter that only grows
                    taken = Least(amount, tokens(f"lib:{owner}"))
                    left, *there = [(place, taken) for place in (f"lib:{owner}", f"libOut:{owner}", f"gy:{owner}")]
                    inputs.append(left)
                    outputs += there
                    for arc in (left, *there):
                        self._note_player_arc(ability, side, name, edge, owner, arc)
                elif source == "sideboard" and target == "hand" and owner == owner_to:
                    if self.wished[owner]:  # a wish; with nothing to take, the spell does the rest
                        picks.append((edge, source, target))
                elif source == "graveyard" and target in {"lands", "creatures", "permanents", "artifacts"} and \
                        _returns_itself(own_rules, index):
                    picks.append(({**edge, "filter": {"kind": "self", "name": name}}, source, target))  # the card itself (unearth)
                elif source in {"library", "graveyard", "hand"} and \
                        target in {"hand", "lands", "creatures", "permanents", "artifacts"} and owner == owner_to:
                    if edge.get("endOf"):
                        self.net.unclassified["pick:graveyardOrder"] += 1  # the top one: here, any the filter keeps
                    picks.append((edge, source, target))
                elif source == "graveyard" and target in {"creatures", "permanents"} and owner != owner_to:
                    picks.append((edge, source, target))  # another player's card, onto my battlefield
                elif source == target == "library":
                    if owner == side:  # a card found and put on top (which one the other player takes is theirs)
                        picks.append((edge, source, target))
                elif source in {"hand", "graveyard"} and target == "library" and owner == owner_to and \
                        (q or {}).get("kind") == "all":
                    # a whole hand or graveyard shuffled into the library: every card, by name
                    whole = "hand" if source == "hand" else "gy"
                    outputs.append((f"lib:{owner}", tokens(f"{whole}:{owner}")))
                    inputs.append((f"{whole}:{owner}", tokens(f"{whole}:{owner}")))
                    for held in sorted(self.definitions[owner]):
                        if held not in self.pieces[owner] and held not in self.faces[owner]:
                            at_name = self.net.place(f"{whole}:{owner}:{held}", "card", owner)
                            outputs.append((self.net.place(f"lib:{owner}:{held}", "card", owner), tokens(at_name)))
                            inputs.append((at_name, tokens(at_name)))
                elif source == "hand" and target == "library" and owner == owner_to and \
                        (back := _put_back(q)) is not None:
                    # "put two cards from your hand on top of your library": asked as the effect
                    # resolves, after its draws, card by card (`put_back_requests`)
                    where = "bottom" if edge.get("position") == "bottom" else "top"
                    outputs.append((self.net.place(f"putBackReq:{owner}:{where}", "rule", owner), const(back)))
                elif source == "graveyard" and target == "library" and owner == owner_to:
                    picks.append((edge, source, target))  # a card of the graveyard put into the library
                elif source == "hand" and target == "graveyard" and edge.get("keyword") == "cycling":
                    continue  # the card cycled: discarding it is the ability's cost (`costs`)
                elif source == "hand" and target == "graveyard" and \
                        ".costs[" in str(edge.get("provenance", {}).get("path", "")) and \
                        ((_node_at(ability_card.get("rules"), str(edge["provenance"]["path"])) or {})
                         .get("card") or {}).get("kind") == "self":
                    continue  # the card discards itself (channel): the ability's cost (`costs`)
                elif source == "hand" and target == "graveyard" and any(
                        e["type"] == "targets" and e.get("effect") == "discardCards"
                        and e.get("provenance", {}).get("path") == edge.get("provenance", {}).get("path")
                        for e in edges):
                    continue  # a target player's discard: their request (`discard_requests`)
                elif source == "hand" and target == "graveyard":
                    # a discard: as many as the hand holds, up to the count (none from an empty hand);
                    # as a cost (an ability's `costs`, an optional payment's `cost`, a spell's
                    # additional cost), the whole count, or it cannot be paid (CR 601.2h)
                    at = str(edge.get("provenance", {}).get("path", ""))
                    paid = ".costs[" in at or at.endswith(".cost") or ".cost." in at or ".additionalCosts[" in at
                    if whole_hand:
                        # "discard your hand" as the cost of a permanent's ability (Lion's Eye
                        # Diamond): every card there, by name; an empty hand pays it too
                        moved = [p for p, _ in inputs if p.startswith(f"hand:{owner}:")]  # (`_lands_enter`)
                        rest = Lin(0.0, ((1.0, f"hand:{owner}", False), *((-1.0, p, False) for p in moved)))
                        inputs.append((f"hand:{owner}", tokens(f"hand:{owner}")))  # (what the arcs before it left)
                        outputs += [(place, rest) for place in (f"gy:{owner}", f"discarded:{owner}")]
                        for held in sorted(self.definitions[owner]):
                            if held not in self.pieces[owner] and held not in self.faces[owner] and \
                                    f"hand:{owner}:{held}" not in moved:
                                inputs.append((f"hand:{owner}:{held}", tokens(f"hand:{owner}:{held}")))
                                outputs.append((f"gy:{owner}:{held}", tokens(f"hand:{owner}:{held}")))
                        continue
                    discard: Expr = amount if paid else Least(amount, tokens(f"hand:{owner}"))
                    inputs.append((f"hand:{owner}", discard))
                    outputs += [(f"gy:{owner}", discard), (f"discarded:{owner}", discard)]
                    if not paid and amount == const(1):
                        picks.append((edge, "discard", owner))  # which card: `_named_discards`
                elif target == "exile":
                    zone = {"graveyard": "gy", "hand": "hand", "library": "lib"}.get(source)
                    if zone:
                        inputs.append((f"{zone}:{owner}", Least(amount, tokens(f"{zone}:{owner}"))))
                        outputs.append((f"exile:{owner}", amount))
                        if zone == "lib":
                            outputs.append((f"libOut:{owner}", amount))
                elif target != "stack" or not any(at == (edge.get("provenance") or {}).get("path")
                                                  for at, *_ in _flashback_grants(ability_card, index)):
                    self.net.unclassified[f"edge:moves:{source}->{target}"] += 1
        if self._only_path is not None:
            return inputs, outputs, picks
        picks += self.grants(side, name, index)
        outputs += self._library_seen(side, name, index)
        if any(i == index and read_process(whole) is None for i, whole in processes(ability_card)):
            self.net.unclassified["repeatProcess"] += 1  # its effects are done once: a first pass, never more than the game does
        if amassed is not None:
            army = self.token_kinds.get((side, _token_key(amassed[1])))
            if army is None:
                self.net.unclassified["amass:token"] += 1
            else:
                outputs.append((self.net.place(f"amassReq:{side}:{army}", "rule", side), const(amassed[0])))
        if earth is not None:
            outputs += [(self.net.place(f"earthReq:{side}", "rule", side), const(1)),
                        (self.net.place(f"earthSize:{side}", "rule", side), self.quantity(earth, side))]
        if dig is not None:
            outputs += self._dig_asked(dig, side, name, index)
        if give is not None and give.source == "search":
            path = next(at for at, node in _effect_paths(own_rules, "rules") if id(node) == give.cast)
            branch = _kicker_branch(ability_card, path)
            free = branch is None or (branch == "then") == self._kicked
            if branch == "then" and _kicker(ability_card) is None:
                self.net.unclassified["kicked:castAnyNumber"] += 1  # an additional cost no cast pays
            if free:
                self.gives[f"search:{side}:{name}:{index}"] = (side, name, give)
            picks.append(({"from": f"resource:{side}:library", "to": f"resource:{side}:{give.declined}", "filter": give.found,
                           "give": give if free else None, "provenance": {"path": path}}, "library", give.declined))
        elif give is not None:
            path = next(at for at, node in _effect_paths(own_rules, "rules") if id(node) == give.cast)
            gate = self._branch_taken(ability_card, path, side)
            request = self.net.place(f"giveReq:{side}:{name}:{index}", "rule", side)
            self.gives[request] = (side, name, give)
            outputs.append((request, const(1) if gate is None else Least(const(1), gate)))
        for path, where, every, mark in _flashback_grants(ability_card, index) or []:
            if not self._other_mode(ability_card, path):
                gate = self._branch_taken(ability_card, path, side)
                request = self.net.place(f"flashReq:{side}:{name}:{path}", "rule", side)
                self.flash_requests[request] = (side, where, every, mark)
                outputs.append((request, const(1) if gate is None else Least(const(1), gate)))
        if exiled is not None:
            granted = next(at for at, node in _effect_paths(own_rules, "rules") if id(node) == exiled.grant)
            if not self._other_mode(ability_card, granted):
                gate = self._branch_taken(ability_card, granted, side)
                entire = exiled.count is None
                request = self.net.place(f"exileReq:{side}:{'hand' if entire else 'top'}:{'next' if exiled.lasts else 'now'}", "rule", side)
                amount = const(1) if entire else self.quantity(exiled.count, side)
                outputs.append((request, amount if gate is None else Least(amount, _times(gate, BIG_GUARD))))
        if self.searches_matter and index < len(own_rules) and isinstance(own_rules[index], Mapping):
            outputs += [(self.net.place(f"searched:{q}", "counter", q, conserved=False), const(1))
                        for q in _searches(own_rules[index], side, other_side)]
        outputs += self._proliferate(side, name, index)
        outputs += self._installs(side, name, index)
        for k, effect in enumerate(own_rules[index].get("effects") or [] if 0 <= index < len(own_rules)
                                   and isinstance(own_rules[index], Mapping) else []):
            if (later := _later_step(effect)) is not None:
                path = f"rules[{index}].effects[{k}]"
                place = self.net.place(f"later:{side}:{name}:{path}", "rule", side)
                self.later[place] = (side, name, index, path, *later)
                outputs.append((place, const(1)))
        outputs += self._team_keywords(side, name, index)
        return inputs, outputs, picks

    def _copied_spells(self, definition: Mapping[str, Any], edge: Mapping[str, Any]) -> tuple[Any, bool] | None:
        """A `copyStackItem` of a chosen target spell its controller controls: (the spell filter,
        whether the copy may choose new targets), or None (a copy of something else: a resolving
        ability, the opponent's spell, one copy per other target, `forEachOtherTarget`)."""
        effect = _node_at(definition.get("rules"), str(edge.get("provenance", {}).get("path", "")))
        if edge.get("effect") != "copyStackItem" or not isinstance(effect, Mapping) or \
                effect.get("forEachOtherTarget") or effect.get("times"):
            return None
        decision = _target_decision(definition, str(edge.get("provenance", {}).get("path", "")), "object")
        candidates = (decision or {}).get("candidates") or {}
        if candidates.get("kind") != "spells":
            return None
        controller = candidates.get("controller")
        if isinstance(controller, Mapping) and not (
                controller.get("kind") in {"you", "controllerOf"} and
                (controller.get("object") or {"kind": "self"}).get("kind") == "self"):
            return None
        return candidates.get("where"), bool(effect.get("mayChooseNewTargets"))

    def _chosen_effects(self, rule: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        """A rule's effects as the move being built does them: those of each mode it chooses
        (`self._only_mode`) in place of their conditional, none of the modes it does not choose.
        Built for no mode in particular, a modal conditional stays whole."""
        out: list[Mapping[str, Any]] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping):
                continue
            selection = _selection_mode([{"effects": [effect]}], "rules[0].effects[0]")
            if selection is None or self._only_mode is None or selection[0] != self._only_mode[0]:
                out.append(effect)
            elif selection[1] in self._only_mode[1]:
                out += [e for e in effect.get("then") or [] if isinstance(e, Mapping)]
        return out

    def _proliferate(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """Proliferate (CR 701.27): a request `prolif:side`, which `proliferates` turns into one
        more of each kind of counter its controller chooses."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
        count = sum(1 for effect in self._chosen_effects(rule) for e in _walk_effects(effect)
                    if e.get("kind") == "proliferate")
        return [(self.net.place(f"prolif:{side}", "event", side), const(float(count)))] if count else []

    def _team_keywords(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """"Creatures you control gain flying until end of turn if a creature card in your graveyard
        has flying. The same is true for ...": per keyword, a flag on the team until cleanup
        (`team:side:keyword`, `read_flags`; hexproof keeps the other player's targets off,
        `untargetable_targets`), set while such a card is in the graveyard. A creature that arrives
        later in the turn has it too (an over-approximation, CR 611.2c). A keyword no flag reads is
        left out, and an opponent's fills `approxKeywords`."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
        out: list[tuple[str, Expr]] = []
        for effect in rule.get("effects") or []:
            found = _graveyard_keyword(effect)
            if found is None:
                continue
            keyword, held = found
            cards = tuple((1.0, f"gy:{side}:{card}", False) for card, definition in sorted(self.definitions[side].items())
                          if f"gy:{side}:{card}" in self.net.places and _is_type(definition, "Creature") and
                          held in _keywords(definition))
            if not cards:
                continue
            place = f"team:{side}:{keyword}"
            if keyword not in FLAG_KEYWORDS and keyword != "hexproof":
                if side == "me":
                    continue
                place = f"{APPROX_PREFIX}Keywords"
            elif place not in self.net.places and keyword == "hexproof":
                self.untargetable.append((side, place, CREATURES, None))
            elif place not in self.net.places:
                self.keyword_flags.append((place, keyword, side, CREATURES, None, None))
            self.net.place(place, "rule", side if place.startswith("team:") else None, conserved=False)
            out.append((place, Least(const(1), Lin(0.0, cards))))
        return out

    def _lands_enter(self, side: str, inputs: list[tuple[str, Expr]], outputs: list[tuple[str, Expr]]) -> None:
        """Every land card of a hand enters at once (Manabond): each name as many times as the hand holds
        it, with the "whenever a land enters" triggers in play, and those of a land that enters with them
        (Field of the Dead sees each of them, itself included). Their own other enter triggers and the
        cards of the hand the net cannot name are left out."""
        lands = [n for n, d in sorted(self.definitions[side].items()) if _is_type(d, "Land")
                 and n not in self.pieces[side] and n not in self.faces[side] and f"hand:{side}:{n}" in self.net.places]
        for name in lands:
            held = tokens(f"hand:{side}:{name}")
            inputs += [(f"hand:{side}:{name}", held), (f"hand:{side}", held)]
            for place, weight in self.enter_arcs(side, name, self.definitions[side][name]):
                if (each := weight.constant()) is not None:
                    outputs.append((place, tokens(f"hand:{side}:{name}", each)))
                elif isinstance(weight, Lin):  # as many as the hand holds while its listener is there
                    outputs.append((place, Least(held, Lin(weight.const * 1e6, tuple(
                        (c * 1e6, p, h) for c, p, h in weight.terms)))))
        every = Lin(0.0, tuple((1.0, f"hand:{side}:{n}", False) for n in lands))
        for place, owner, card, _ in self.enter_listeners.get(side, []):
            if owner == side and card in lands:
                outputs.append((place, Least(every, tokens(f"hand:{side}:{card}", 1e6))))

    def _dig_asked(self, dig: Dig, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """The requests of a dig (`dig_requests`): the cards still looked at, and what each choice takes."""
        key = f"{side}:{name}:{index}"
        self.digs[key] = dig
        out: list[tuple[str, Expr]] = [
            (self.net.place(f"digLeft:{key}", "rule", side), Least(self.quantity(dig.look, side), tokens(f"lib:{side}")))]
        for j, take in enumerate(dig.takes):
            place = self.net.place(f"digReq:{key}:{j}", "rule", side)
            out.append((place, const(take.most)))
            if take.more is not None:
                if (met := self._when(take.more[1], side)) is None:
                    self.net.unclassified["dig:condition"] += 1
                else:
                    out += [(place, met)] * take.more[0]
        return out

    def _when(self, condition: Any, side: str, holds: bool = True) -> Expr | None:
        """1 while a condition on counts holds (or does not, `holds` false) as the move is made, else 0; None for one
        the net does not read."""
        if not isinstance(condition, Mapping):
            return None
        kind = condition.get("kind")
        if kind == "not":
            return self._when(condition.get("operand"), side, not holds)
        if kind in {"and", "or"}:
            tests = [self._when(c, side, holds) for c in condition.get("operands") or []]
            if len(tests) > 1 and (kind == "and") != holds:
                return None  # (one of them is enough: no weight says it)
            met: Expr = const(1)
            for test in tests:
                if test is None:
                    return None
                met = Least(met, test)
            return met
        if kind != "compare" or condition.get("operator") not in OPPOSITE:
            return None
        op = str(condition["operator"]) if holds else OPPOSITE[str(condition["operator"])]
        left, right = self._counted(condition.get("left"), side), self._counted(condition.get("right"), side)
        if left is None or right is None or not (left.terms or right.terms) or op == "!=":
            return None

        def least(a: Lin, b: Lin, more: float) -> Expr:
            """1 while `a` is at least `b` + `more`."""
            return Least(const(1), Lin(a.const - b.const - more + 1, (*a.terms, *((-c, p, h) for c, p, h in b.terms)), floor=0.0))
        if op == "==":
            return Least(least(left, right, 0), least(right, left, 0))
        return least(left, right, float(op == ">")) if op in {">=", ">"} else least(right, left, float(op == "<"))

    def _branch_taken(self, card: Mapping[str, Any], path: str, side: str) -> Expr | None:
        """A weight that holds nothing back (`BIG_GUARD`) while the effect at `path` is on the branch its conditions on counts choose ("then if your library has
        no card, you win the game"); None when no such condition stands above it."""
        gate: Expr | None = None
        rules = card.get("rules") or []
        for found in re.finditer(r"\.(then|else)\[\d+\]", path):
            node = _node_at(rules, path[:found.start()])
            if not isinstance(node, Mapping) or node.get("kind") not in {"conditional", "conditionalEffect"}:
                continue
            met = self._when(node.get("condition"), side, found.group(1) == "then")
            if met is not None and _node_at(rules, path.split(".")[0]).get("kind") == "spellAbility":
                met = _off_the_hand(met, f"hand:{side}")
            if met is not None:
                gate = met if gate is None else Least(gate, met)
        return None if gate is None else _times(gate, BIG_GUARD)

    def _library_seen(self, side: str, name: str, index: int) -> list[tuple[str, Expr]]:
        """An ability that looks at the top cards of its controller's library and puts them back
        in the order its controller chooses (`lookAtTopCards` then a `chooseOrder` over the cards
        it looked at): that many cards on top are seen and ordered (`libSeen`), no more than the
        library holds. The proof search then chooses the next draws (CR 401.2: the order is known)."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        rule = rules[index] if 0 <= index < len(rules) and isinstance(rules[index], Mapping) else {}
        effects = self._chosen_effects(rule)
        out: list[tuple[str, Expr]] = []
        drawn = any(e.get("kind") == "drawCards" for r in rules[:index] if isinstance(r, Mapping) and
                    r.get("kind") == rule.get("kind") == "spellAbility" for e in _walk_effects(r.get("effects")))
        for effect in effects:
            drawn = drawn or effect.get("kind") == "drawCards"
            which = next((w for w in ("surveil", "scry") if str(effect.get("bind") or "").endswith(f"{w}LookedCards")), None)
            player = ((effect.get("zone") or {}).get("player") or {}).get("kind")
            if effect.get("kind") == "lookAtTopCards" and which and player in {"controllerOf", "you"} and \
                    (effect.get("count") or {}).get("kind") == "integer":
                # surveil, scry: how many cards its player looks at, then chooses for (`look_requests`)
                place = self.net.place(f"lookReq:{side}:{which}:{'then' if drawn else 'first'}", "rule", side)
                out.append((place, const(_number(effect["count"].get("value")))))
        for look in effects:
            count, zone = look.get("count") or {}, look.get("zone") or {}
            player = (zone.get("player") or {}).get("kind")
            ordered = any(e.get("kind") == "chooseOrder" and
                          ((e.get("objects") or {}).get("binding") == look.get("bind")) for e in effects)
            if look.get("kind") != "lookAtTopCards" or count.get("kind") != "integer" or not ordered or \
                    zone.get("kind") != "library" or player not in {"controllerOf", "you"}:
                continue
            seen = f"libSeen:{side}"
            room = Lin(0.0, ((1.0, f"lib:{side}", False), (-1.0, seen, False)))
            out.append((seen, Least(const(_number(count.get("value"))), room)))
            shuffles = any(e.get("kind") == "optionalEffects" and any(
                x.get("kind") == "shuffleZone" for x in _walk_effects(e.get("effects"))) for e in effects)
            place = self.net.place(f"lookReq:{side}:{'orderOrShuffle' if shuffles else 'order'}:first", "rule", side)
            out.append((place, const(_number(count.get("value")))))
        return out

    def _note_player_arc(self, ability: str, side: str, name: str, edge: Mapping[str, Any], owner: str,
                         arc: tuple[str, Expr]) -> None:
        path = str(edge.get("provenance", {}).get("path", ""))
        definition = self.definitions.get(side, {}).get(name) or {}
        if _targets_a_player(definition, path):
            # the effects aimed at one chosen player (its life loss, its draws) move together
            decision = _target_decision(definition, path, "player", "recipient") or {}
            key = f"{path.split('.', 1)[0]}#{decision.get('id', path)}"
            self._player_arcs[ability].setdefault(key, {}).setdefault(owner, []).append(arc)

    def player_variants(self, t: Transition, side: str, name: str) -> list[Transition]:
        """An effect on a target player (damage to any target, "target player loses life",
        "target player draws") reaches the one player chosen (CR 115.1): the move hits the
        opponent, and a variant hits its controller instead. The walker gives the opponent's arc,
        and both players' when it reads the target as either: the variant keeps one of them. The
        effects aimed at one chosen player move together (one variant, not one per effect)."""
        out = [t]
        prefix = f"ability:{side}:{name}"
        groups = [group for ability, paths in self._player_arcs.items() if ability.rsplit(":", 1)[0] == prefix
                  for group in paths.values()]
        for group in groups:
            foes = group.get("opponent" if side == "me" else "me") or []
            if not foes:
                continue
            owns = group.get(side) or []
            variants = []
            for base in out:
                there = [f for f in foes if any(arc is f for arc in base.outputs)]
                if all(any(f is copies for copies in self._copy_arcs) for f in there):
                    # a variant aimed at a creature dropped the player's arc, not its storm copies'
                    variants.append(base)
                    continue
                kept = [arc for arc in base.outputs if not any(arc is o for o in owns)]
                aimed = [arc for arc in base.outputs if not any(arc is f for f in foes)]
                # a mill also takes the cards from the library of the player it is aimed at
                kept_in = [arc for arc in base.inputs if not any(arc is o for o in owns)]
                aimed_in = [arc for arc in base.inputs if not any(arc is f for f in foes)]
                for foe in there:
                    # the same effect on its controller: the walker's own arc, else the foe's mirrored
                    place = f"{foe[0].rsplit(':', 1)[0]}:{side}"
                    if not any(arc[0] == place and any(arc is o for o in owns) for arc in base.outputs):
                        aimed.append((place, foe[1]))
                # a keyword granted to a team (its transfers) and the resets go with each variant
                variants.append(Transition(
                    base.id, base.kind, base.side, base.card, base.label, inputs=kept_in,
                    reads=list(base.reads), guards=list(base.guards), outputs=kept, generic=base.generic,
                    resets=list(base.resets), transfers=list(base.transfers),
                    max_fires=base.max_fires, provenance={**base.provenance, "targetPlayer": "opponent"}))
                variants.append(Transition(
                    f"{base.id}^self", base.kind, base.side, base.card, f"{base.label}, aimed at its controller",
                    inputs=aimed_in, reads=list(base.reads), guards=list(base.guards), outputs=aimed,
                    resets=list(base.resets), transfers=list(base.transfers),
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**base.provenance, "targetPlayer": "me"}))
            out = variants
        return out

    def own_choice(self, side: str, name: str, index: int) -> bool:
        """The ability's objects are chosen among its controller's own permanents (an IR
        `choosePermanents` whose candidates the source's controller controls): no removal."""
        rules = [r for r in self.definitions.get(side, {}).get(name, {}).get("rules") or [] if isinstance(r, Mapping)]
        if index >= len(rules):
            return False
        for effect in rules[index].get("effects") or []:
            if isinstance(effect, Mapping) and str(effect.get("kind", "")).startswith("choose"):
                controller = (effect.get("candidates") or {}).get("controller") or {}
                if controller.get("kind") in {"you", "controllerOf"} and \
                        (controller.get("object") or {"kind": "self"}).get("kind") == "self":
                    return True
        return False

    def grants(self, side: str, name: str, index: int) -> list[tuple[Mapping[str, Any], str, str]]:
        """Keywords an ability grants until end of turn, read from the rule's effects (the v1
        graph keeps no edge for them): to a chosen creature or to the source itself. A grant in the
        branch of a chosen mode counts when the move being built chooses that mode
        (`self._only_mode`), with the pumps of its branch."""
        rules = [r for r in self.definitions.get(side, {}).get(name, {}).get("rules") or [] if isinstance(r, Mapping)]
        if index >= len(rules):
            return []
        out: list[tuple[Mapping[str, Any], str, str]] = []
        animation = _animation(self.definitions.get(side, {}).get(name) or {})
        if animation is not None and animation[0] == index and (side, name + ANIMATED) in self.net.kinds:
            return out  # the keywords it gives itself as it becomes a creature are its kind's
        effects = list(_modal_effects(rules[index].get("effects")))
        for effect, selection in effects:
            if effect.get("kind") not in {"grantKeyword", "grantAbility"}:
                continue
            if selection is not None and (self._only_mode is None or selection[0] != self._only_mode[0] or
                                          selection[1] not in self._only_mode[1]):
                continue  # a mode this move does not choose (or a modal ability the net does not split)
            target = str((effect.get("object") or {}).get("kind"))
            choices: list[str] | None = None
            if effect.get("kind") == "grantAbility":
                ability = effect["ability"] if isinstance(effect.get("ability"), Mapping) else {}
                if ability.get("kind") != "keywordAbility":
                    continue  # an activated or mana ability: `granted_abilities`, `sagas`
                inner = ability["ability"] if isinstance(ability.get("ability"), Mapping) else {}
                # protection from a colour, or from the colour chosen as it resolves: one
                # keyword per colour that may be chosen (`expand_picks` makes one variant each)
                choices = _protection_choices(inner, [e for e, _ in effects])
                if not choices or (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn" or \
                        target not in {"chosenTarget", "self", "eachPermanent"}:
                    self.net.unclassified[f"grant:{inner.get('kind')}:{target}"] += 1
                    continue
                keyword = choices[0]
            else:
                keyword = GRANTED.get(str(effect.get("keyword")), str(effect.get("keyword")))
            if (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn" or \
                    target not in {"chosenTarget", "self", "eachPermanent"} or \
                    (not is_combat_keyword(keyword) and keyword not in {"cantBlock", "indestructible"}) or \
                    (target == "eachPermanent" and keyword == "cantBlock"):
                self.net.unclassified[f"grant:{keyword}:{target}"] += 1
                continue
            same = [e for e, mode in effects if mode in {None, selection} and
                    e.get("kind") == "modifyPowerToughness" and target == "chosenTarget" and
                    (e.get("object") or {}).get("id") == (effect.get("object") or {}).get("id") and
                    (e.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn"]
            values = [(same[0].get(key) or {}) for key in ("power", "toughness")] if len(same) == 1 else []
            pump = tuple(_number(v.get("value")) for v in values) \
                if values and all(v.get("kind") == "integer" for v in values) and _number(values[1].get("value")) >= 0 \
                else None  # +X/+Y on the same chosen creature
            out.append(({**effect, "from": f"ability:{side}:{name}:{index}", "source": name,
                         **({"pump": pump} if pump else {}),
                         **({"choices": choices} if choices and len(choices) > 1 else {})}, "grant", keyword))
        return out

    def _other_mode(self, definition: Mapping[str, Any], path: str) -> bool:
        """The effect at `path` belongs to a mode other than those the move being built chooses
        (`self._only_mode`: the decision and the modes), under its `selectionContains` condition."""
        if self._only_mode is None:
            return False
        head = re.match(r"(rules\[\d+\]\.effects\[\d+\])", path)
        node = _node_at(definition.get("rules"), head.group(1)) if head else None
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        selection = condition.get("selection") or {}
        return condition.get("kind") == "selectionContains" and \
            selection.get("decisionId") == self._only_mode[0] and str(condition.get("value")) not in self._only_mode[1]

    def _each_destroyed(self, side: str, name: str, path: str) -> tuple[tuple[str, ...], Any, str | None, tuple[Any, bool, int] | None] | None:
        """A `destroyPermanent` of each permanent a filter accepts (`eachPermanent`): the sides it
        reaches (both, unless a player or controller is named), its filter, and the mode of a
        one-mode spell it belongs to (its `selectionContains` condition), else None; and any other condition it is
        behind, whether it must hold (`then`) or not (`else`), with its rule's index."""
        from .graph import other

        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules")
        effect = _node_at(rules, path)
        target = (effect or {}).get("permanent") if isinstance(effect, Mapping) else None
        if not isinstance(target, Mapping) or target.get("kind") != "eachPermanent":
            return None
        player = ((target.get("player") or target.get("controller")) or {}).get("kind")
        sides = (side,) if player in {"controllerOf", "you"} else (other(side),) if player in {"opponentsOf", "opponent"} \
            else (side, other(side))
        head = re.match(r"(rules\[(\d+)\]\.effects\[\d+\])\.(then|else)\[\d+\]$", path)
        parent = _node_at(rules, head.group(1)) if head else None
        condition = (parent or {}).get("condition") or {} if isinstance(parent, Mapping) else {}
        if head and condition.get("kind") == "selectionContains" and head.group(3) == "then":
            return sides, target.get("where"), str(condition.get("value")), None
        return sides, target.get("where"), None, (condition, head.group(3) == "then", int(head.group(2))) if head and condition else None

    def watch_created_triggers(self) -> None:
        """Every created trigger the net reads is known (`installed`) before any cast is built: a
        "whenever you cast a creature spell this turn" fires on the casts built before the one that
        creates it (`cast_signal`)."""
        for side in self.net.players:
            for name, definition in self.definitions[side].items():
                for index in range(len(definition.get("rules") or [])):
                    self._installs(side, name, index, report=False)

    def _installs(self, side: str, name: str, index: int, *, report: bool = True) -> list[tuple[str, Expr]]:
        """The triggers an ability creates until end of turn ("whenever a creature dies this turn,
        ...", `installCreatedTrigger`, CR 603.7): each one it resolves sets a listener place
        `installed:` (cleared at cleanup, `add_control_net`), whose events fire the created
        trigger once per listener (`installed_signals`, a spell cast: `cast_signal`;
        `installed_triggers`). Another lifetime or a trigger that fires once is not built (and is
        `report`ed as unclassified)."""
        rules = (self.definitions.get(side, {}).get(name) or {}).get("rules") or []
        if not 0 <= index < len(rules):
            return []
        out: list[tuple[str, Expr]] = []
        for n, (path, node) in enumerate(p for p in _effect_paths(rules[index], f"rules[{index}]")
                                         if p[1].get("kind") == "installCreatedTrigger"):
            event = node.get("event") or {}
            if not _created_trigger_read(node):
                if report:
                    self.net.unclassified[f"installCreatedTrigger:{event.get('kind')}"] += 1
                continue
            listener = f"installed:{side}:{name}:{index}:{n}"
            if listener not in self.installed:
                self.net.place(listener, "rule", side, "a created trigger until end of turn", conserved=False)
                pending = self.net.place(f"trig:{side}:{name}:{index}:installed{n}", "event", side,
                                         {"permanentDied": "dies", "spellCast": "casts a spell"}.get(
                                             str(event.get("kind")), "leaves the battlefield"))
                self.installed[listener] = {"side": side, "card": name, "index": index, "path": path,
                                            "pending": pending, "event": event, "effects": node}
            out.append((listener, const(1)))
        return out
