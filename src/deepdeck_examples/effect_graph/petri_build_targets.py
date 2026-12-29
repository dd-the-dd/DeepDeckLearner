"""Net builder, layer 6: targets, grants and pumps.

Owns the expansion of a move by the card it picks and by the creature kind it targets, keyword
grants and pumps until end of turn (the target moves to a derived kind), and a creature's pump
on itself.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_core import TARGET_POWER
from .petri_build_counters import CountersBuilder
from .petri_build_effects import _delayed_leave
from .petri_combat import defender_of
from .petri_ir import (
    OPTIONAL_EFFECTS,
    OWN_REMOVALS,
    Swap,
    _castable_from_exile,
    _counted_value,
    _counters_put_before,
    _flicker,
    _is_type,
    _keywords,
    _mana_value,
    _mentions_x,
    _node_at,
    _number,
    _permanent_types,
    _shrink,
    _target_controllers,
    _target_decision,
    _target_pump,
    _walk_effects,
)
from .petri_kinds import (
    PROTECTION,
    RESTRICTIONS,
    SELF_PUMP_COPIES,
    STACKED_PROTECTIONS,
    UNKNOWN_KINDS,
    _present,
    derive_kind,
    has_keyword,
    owner_of,
    power_of,
    protected_colors,
    pumped_kind,
    register_kind,
    toughness_left,
    toughness_of,
)
from .petri_net import (
    BIG_GUARD,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    _arc_difference,
    _summed,
    carried,
    carried_const,
    const,
    tokens,
)
from .petri_zones import BATTLEFIELD_ZONES, ENGINE_STEPS, IDLE_ZONES, _other

MAX_X_PICKS = 6
"""The most cards a spell that moves X chosen cards is read moving (`_x_picks`)."""
MAX_X_VARIANTS = 128
"""The most casts read for a spell that moves X chosen cards (`_x_picks`)."""


def _conditional_at(definition: Mapping[str, Any], path: str) -> bool:
    """Is the effect at `path` done only on a condition or a choice: under a conditional, an
    optional effect, or with a condition of its own (it may do nothing to its target)?"""
    parts = path.split(".")
    for depth in range(1, len(parts) + 1):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        if isinstance(node, Mapping) and (node.get("condition") or {}).get("kind") == "wasKicked":
            continue  # each cast does one branch of it, always (`_kicker_branch`)
        if isinstance(node, Mapping) and (node.get("condition") or node.get("kind") in
                                          {"conditional", "conditionalEffect", "optionalEffects", *OPTIONAL_EFFECTS}):
            return True
    return False


COMBAT_STATES: Mapping[str, tuple[str, ...]] = {"isAttacking": ("atk",), "isBlocking": ("blocking",)}
"""A target filter's combat state atoms to the battlefield places of a creature in that state."""


def _combat_zones(where: Any) -> frozenset[str] | None:
    """The places a target must be in when its filter asks for an attacking or blocking creature
    (`isAttacking`, `isBlocking`, an `or` of them, within an `and`); None when it asks for no
    combat state, or mixes one with other alternatives the net does not split."""
    if not isinstance(where, Mapping):
        return None
    kind = where.get("kind")
    if kind in COMBAT_STATES:
        return frozenset(COMBAT_STATES[str(kind)])
    operands = [o for o in where.get("operands") or [] if isinstance(o, Mapping)]
    if kind == "or" and operands:
        parts = [_combat_zones(o) for o in operands]
        if any(p is None for p in parts):
            return None
        return frozenset(zone for p in parts if p is not None for zone in p)
    if kind == "and":
        found = [p for p in (_combat_zones(o) for o in operands) if p is not None]
        return frozenset.intersection(*found) if found else None
    return None


def _without_combat(where: Any) -> Any:
    """A filter with its combat state atoms read as true (the places carry them, `_combat_zones`)."""
    if not isinstance(where, Mapping):
        return where
    if where.get("kind") in COMBAT_STATES:
        return {"kind": "any"}
    if where.get("kind") in {"and", "or"}:
        return {**where, "operands": [_without_combat(o) for o in where.get("operands") or []]}
    return where


def _becomes(definition: Mapping[str, Any], path: str) -> tuple[str | None, float | None, float | None] | None:
    """What a target creature becomes with "loses all abilities" until end of turn (the
    `installLoseAllAbilities` at `path`), read on the effects beside it on the same target: its
    new colours (`setColors`, mana letters; None: its own) and base power and toughness
    (`setBasePowerToughness`, constants; None: its own). None when the loss lasts otherwise, or
    a change beside it is not one the net reads."""
    effect = _node_at(definition.get("rules"), path)
    siblings = _node_at(definition.get("rules"), path.rsplit("[", 1)[0]) if "[" in path else None
    if not isinstance(effect, Mapping) or not isinstance(siblings, list) or \
            (effect.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
        return None
    colors: str | None = None
    power: float | None = None
    toughness: float | None = None
    for other in siblings:
        if not isinstance(other, Mapping) or other is effect or other.get("object") != effect.get("object"):
            continue
        if (other.get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
            return None
        if other.get("kind") == "setColors" and isinstance(other.get("colors"), list):
            colors = "".join(c for c in "WUBRG" if c in {str(x) for x in other["colors"]})
        elif other.get("kind") == "setBasePowerToughness":
            values = [other.get(key) or {} for key in ("power", "toughness")]
            if not all(isinstance(v, Mapping) and v.get("kind") == "integer" for v in values):
                return None
            power, toughness = _number(values[0].get("value")), _number(values[1].get("value"))
        elif other.get("kind") not in {"modifySubtypeSet", "setCardTypes", "addCardType"}:
            return None  # another change on the same creature: not read with this one
    return colors, power, toughness


PAIRED_EFFECTS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "tapPermanent"})
"""The effects an "up to N targets" move may take two creatures with (`_target_pairs`)."""


def _target_id(definition: Mapping[str, Any], path: str) -> str | None:
    """The id of the chosen target the effect at `path` is done to."""
    node = _node_at(definition.get("rules"), path)
    objects = [node.get(key) for key in ("permanent", "object", "recipient")] if isinstance(node, Mapping) else []
    return next((str(o.get("id")) for o in objects if isinstance(o, Mapping) and o.get("kind") == "chosenTarget"), None)


def _tested_target(definition: Mapping[str, Any], path: str, target: Any) -> list[Any]:
    """The filters the chosen `target` must meet for the effect at `path` to be done ("destroy it if it's blue"),
    read on the conditionals over it; the number of colours spent is not one of them (`converge_targets`)."""
    parts = path.split(".")
    out: list[Any] = []
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        condition = (node or {}).get("condition") or {} if isinstance(node, Mapping) else {}
        aimed = condition.get("object") or {}
        if condition.get("kind") != "objectMatchesFilter" or aimed.get("kind") != "chosenTarget" or \
                target is not None and str(aimed.get("id")) != str(target) or not condition.get("where") or \
                "colorsOfManaSpentToCastSource" in str(condition["where"]):
            continue
        branch = parts[depth].split("[", 1)[0]
        if branch == "then":
            out.append(condition["where"])
        elif branch == "else":
            out.append({"kind": "not", "operand": condition["where"]})
    return out


class TargetsBuilder(CountersBuilder):
    """The expansion of a move by its picked cards and targets; grants and pumps."""

    def expand_picks(self, base: Transition, picks: list[tuple[Mapping[str, Any], str, str]]) -> list[Transition]:
        """A move that takes a card by name: one transition per card of the side's list that
        matches its filter (all outcomes kept), the other arcs shared. Then a move that targets
        an opponent's creature: `expand_targets`."""
        targets = [p for p in picks if p[1] == "target"]
        grants = [p for p in picks if p[1] == "grant"]
        out = self._expand_alternatives(base, [p for p in picks if p[1] not in {"target", "grant", "ownLand", "discard"}])
        if any(p[1] == "ownLand" for p in picks):
            out = [variant for t in out for variant in self._own_land_returns(t)]
        for owner in sorted({p[2] for p in picks if p[1] == "discard"}):
            out = [variant for t in out for variant in self._named_discards(t, owner)]
        # a pump that comes with a keyword lands on my creature through the grant (`expand_grant`),
        # from the untargeted base: the target variants leave both to it
        self._grant_pump = any(effect.get("pump") for effect, _, _ in grants[:2])
        self._bare_pumps = set()
        if targets and base.provenance.get("fused"):
            # a fused split spell: each half's target chosen as its own (CR 702.102c); the first
            # target edge of each half's rule. The cast takes the first half's target; each later
            # half's is a choice of its own right after (`_fused_half`): the variants add up,
            # one per target of each half, where a variant per pair would multiply them
            halves: dict[str, Mapping[str, Any]] = {}
            for edge, _, _ in targets:
                head = re.match(r"rules\[\d+\]", str(edge.get("provenance", {}).get("path", "")))
                halves.setdefault(head.group(0) if head else "", edge)
            first, *later = halves.values()
            out = [variant for t in out for variant in self.expand_targets(t, first)]
            for index, edge in enumerate(later, 1):
                out = self._fused_half(base, out, edge, index)
        elif targets:
            edges = self._modal_target_edges(base, [p[0] for p in targets])
            # each mode's variants; the base once. A creature two modes may target (destroy it or
            # return it) gets a variant per mode: the later mode's carries its name. Two targeted
            # effects of one mode ("3 damage to target player, 3 to up to one target creature")
            # each keep theirs: the later effect's carries its place among them
            by_id: dict[str, Transition] = {}
            for e, edge in enumerate(edges):
                mode = self._edge_mode(base, edge)
                for variant in (v for t in out for v in self.expand_targets(t, edge)):
                    if variant.id in by_id and by_id[variant.id] is not variant and \
                            any(arc not in by_id[variant.id].outputs for arc in variant.outputs):
                        renamed = replace(variant, id=f"{variant.id}#{mode if mode is not None else f'e{e}'}")
                        if variant.id in self.target_bases:
                            self.target_bases[renamed.id] = self.target_bases[variant.id]
                        variant = renamed
                    by_id.setdefault(variant.id, variant)
            out = list(by_id.values())
            if len(edges) == 1:
                out += self._instead_targets(base, targets, out)
        for effect, _, keyword in grants[:2]:
            if effect.get("choices"):
                # one keyword chosen as it resolves (a colour): a variant per choice, the moves
                # every choice shares (the base kept) once. On its own source, again on each kind
                # the choices made, until no new kind: one creature may gain a second colour
                chosen: dict[str, Transition] = {}
                while True:
                    known = len(self.net.kinds)
                    for t in out:
                        for choice in effect["choices"]:
                            for variant in self.expand_grant(t, effect, choice):
                                chosen.setdefault(variant.id, variant)
                    if len(self.net.kinds) == known or (effect.get("object") or {}).get("kind") != "self":
                        break
                out = list(chosen.values())
                continue
            out = [variant for t in out for variant in self.expand_grant(t, effect, keyword)]
        kept = [t for t in out if t.id not in self._bare_pumps]
        self._grant_pump, self._bare_pumps = False, set()
        return kept or out

    def _exile_link(self, base: Transition, edge: Mapping[str, Any], effect: str, q: str,
                    card: str) -> list[tuple[str, Lin]]:
        """An exile linked to its source: a `held:` token for the card. With `linkToSource`, the
        source's own leave trigger returns it (`exile_returns`); with `until` the source leaves
        the battlefield (CR 610.3), it returns as soon as the source has left (`until_returns`)."""
        if effect != "exilePermanent":
            return []
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        node = _node_at(source.get("rules"), str((edge.get("provenance") or {}).get("path", "")))
        if not isinstance(node, Mapping):
            return []
        until = (node.get("until") or {}).get("kind") == "sourceLeavesBattlefield"
        if not node.get("linkToSource") and not until:
            return []
        place = self.net.place(f"held:{base.side}:{base.card}:{q}:{card}", "rule", str(base.side))
        if until:
            self.until_links.add(place)
        return [(place, const(1))]

    def _named_discards(self, base: Transition, owner: str) -> list[Transition]:
        """A discard of one card (an effect's, not a cost's): which card the discarding player
        chooses. One variant per card of the owner's list, from `hand:{owner}:{card}` to its
        graveyard by name; the unnamed move stays for an empty hand, or one holding a card the
        net does not name (a hidden one), so the named hand never outlives the count."""
        names = sorted(name for name in self.definitions.get(owner, {}) if name not in self.returned_as.get(owner, {}))
        if not names:
            return [base]
        named = tuple((1.0, f"hand:{owner}:{card}", False) for card in names)
        # every variant is marked (`discardNamed`): `own_discards_named` leaves them as they are
        marked = {**base.provenance, "discardNamed": owner}
        out = [
            replace(base, guards=[*base.guards, Guard(f"hand:{owner}", ">=", Lin(1.0, named))],
                    provenance=marked),  # an unnamed one
            replace(base, id=f"{base.id}~discard:none", guards=[*base.guards, Guard(f"hand:{owner}", "<=", const(0))],
                    provenance=marked),
        ]
        for card in names:
            out.append(replace(base, id=f"{base.id}~discard:{card}", inputs=[*base.inputs, (f"hand:{owner}:{card}", const(1))],
                               outputs=[*base.outputs, (f"gy:{owner}:{card}", const(1))],
                               provenance={**marked, "discards": card}))
        return out

    def _own_land_returns(self, base: Transition) -> list[Transition]:
        """A land its controller returns to hand ("return a land you control to its owner's
        hand", a bounce land's enter trigger): one variant per land card of the side, ready or
        tapped; the move's own land as it enters is one of them (it goes back at once)."""
        side, card = str(base.side), str(base.card)
        out: list[Transition] = []
        for name, definition in sorted(self.definitions.get(side, {}).items()):
            if not _is_type(definition, "Land"):
                continue
            back = [(f"hand:{side}:{name}", const(1)), (f"hand:{side}", const(1))]
            if name == card:
                # itself, as it enters: its entering arcs give way to the hand
                entering = next((p for p, _ in base.outputs if p.split(":", 2)[2:] == [name]
                                 and p.split(":", 1)[0] in BATTLEFIELD_ZONES), None)
                if entering is not None:
                    gone = {entering, f"lands:{side}", f"perms:{side}"}
                    out.append(replace(base, id=f"{base.id}^itself", outputs=[
                        *[(p, w) for p, w in base.outputs if p not in gone], *back],
                        provenance={**base.provenance, "returns": name}))
            for zone in ("bf", "tapped"):
                out.append(replace(base, id=f"{base.id}^{name}{'' if zone == 'bf' else '@' + zone}", inputs=[
                    *base.inputs, (f"{zone}:{side}:{name}", const(1)), (f"lands:{side}", const(1)),
                    (f"perms:{side}", const(1))], outputs=[*base.outputs, *back],
                    provenance={**base.provenance, "returns": name}))
        return out or [base]

    def _either_damage(self, side: str, name: str, path: str) -> Lin | None:
        """"Deals 2 damage to target creature; 6 instead if there are four or more card types among cards in your
        graveyard": the amount as it resolves. None for another effect."""
        above = _node_at((self.definitions.get(side, {}).get(name) or {}).get("rules"), re.sub(r"\.(then|else)\[\d+\]$", "", path))
        if not isinstance(above, Mapping) or above.get("kind") not in {"conditional", "conditionalEffect"}:
            return None
        one, two = (above.get(key) or [] for key in ("then", "else"))
        if len(one) != 1 or len(two) != 1 or one[0].get("kind") != "dealDamage" or \
                {**one[0], "amount": None} != {**two[0], "amount": None} or \
                any((e.get("amount") or {}).get("kind") != "integer" for e in (one[0], two[0])):
            return None
        enough = self.types_from(side, above.get("condition"))
        if enough is None:
            return None
        then, other_wise = (_number(e["amount"].get("value")) for e in (one[0], two[0]))
        return Lin(other_wise, ((then - other_wise, enough, False),))

    def _instead_targets(self, base: Transition, targets: list[tuple[Mapping[str, Any], str, str]],
                         made: list[Transition]) -> list[Transition]:
        """"Destroy it if its mana value is 4 or less instead if a permanent left this turn": the targets only a
        later ability of the spell reaches, each under that ability's condition."""
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        first = targets[0][0]
        out: list[Transition] = []
        seen = {t.id for t in made}
        for edge, _, _ in targets[1:]:
            path = str(edge.get("provenance", {}).get("path", ""))
            head = re.match(r"rules\[(\d+)\]\.effects\[\d+\]", path)
            effect = _node_at(source.get("rules"), head.group(0)) if head else None
            if head is None or edge.get("effect") != first.get("effect") or not isinstance(effect, Mapping) or \
                    effect.get("kind") not in {"conditional", "conditionalEffect"} or \
                    (effect.get("condition") or {}).get("kind") == "selectionContains" or \
                    _target_id(source, path) != _target_id(source, str(first.get("provenance", {}).get("path", ""))):
                continue
            if self._either_damage(str(base.side), str(base.card), path) is not None:
                continue  # one amount or the other to the same target: read with the first
            read = self.condition_read(effect.get("condition"), str(base.side), str(base.card), int(head.group(1)))
            if read is None:
                self.net.unclassified["target:condition"] += 1
                continue
            for variant in self.expand_targets(base, edge):
                if variant.id not in seen:
                    seen.add(variant.id)
                    variant.guards = [*variant.guards, *read[0]]
                    out.append(variant)
        return out

    def _edge_mode(self, base: Transition, edge: Mapping[str, Any]) -> str | None:
        """The mode (a `selectionContains` value) whose conditional holds the effect of `edge`."""
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        head = re.match(r"rules\[\d+\]\.effects\[\d+\]", str(edge.get("provenance", {}).get("path", "")))
        effect = _node_at(source.get("rules"), head.group(0)) if head else None
        condition = effect.get("condition") or {} if isinstance(effect, Mapping) else {}
        return str(condition["value"]) if condition.get("kind") == "selectionContains" and "value" in condition else None

    def _modal_target_edges(self, base: Transition, edges: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        """The target edges whose variants are expanded: the first one; or, for a spell whose
        caster chooses one mode (a `chooseModes` of at most 1) with a target in each mode's
        effect, the first edge of each mode, as one mode or the other happens (CR 700.2)."""
        source = self.definitions.get(str(base.side), {}).get(str(base.card)) or {}
        modes: dict[str, Mapping[str, Any]] = {}
        for edge in edges:
            path = str(edge.get("provenance", {}).get("path", ""))
            head = re.match(r"(rules\[\d+\])\.effects\[\d+\]", path)
            effect = _node_at(source.get("rules"), head.group(0)) if head else None
            condition = (effect or {}).get("condition") or {} if isinstance(effect, Mapping) else {}
            rule = _node_at(source.get("rules"), head.group(1)) if head else None
            chosen = (condition.get("selection") or {}).get("decisionId")
            decisions = ((rule or {}).get("declaration") or {}).get("decisions") or [] if isinstance(rule, Mapping) else []
            choose = next((d for d in decisions if isinstance(d, Mapping) and d.get("id") == chosen
                           and d.get("kind") == "chooseModes"), None)
            if (effect or {}).get("kind") != "conditional" or condition.get("kind") != "selectionContains" or \
                    choose is None or _number((choose.get("maximum") or {}).get("value")) != 1:
                return edges[:1]
            modes.setdefault(str(condition.get("value")), edge)
        return list(modes.values())

    def expand_grant(self, base: Transition, effect: Mapping[str, Any], keyword: str) -> list[Transition]:
        """A keyword until end of turn: one variant per creature kind that may get it (the
        source's own kind, or any creature of mine; "can't block" any creature of the
        opponent's). Haste readies a summoning-sick creature; "can't block" puts the creature
        out of the blocks, as tapped; any other keyword moves one creature to a derived kind
        `kind+keyword` (the same body with the keyword), which is its base kind again in the
        cleanup step. A chosen target keeps the base move too (no target, or another use)."""
        target = effect.get("object") or {}
        if target.get("kind") == "chosenTarget" and target.get("id") and \
                base.provenance.get("targetId") == str(target.get("id")):
            return self._grant_on_target(base, keyword)
        side = base.side or str(effect["from"]).split(":")[1]
        if keyword == "indestructible":
            return self._grant_indestructible(base, side, effect)
        if effect.get("object", {}).get("kind") == "eachPermanent":
            return [self._grant_each(base, side, effect, keyword)]
        own = effect.get("object", {}).get("kind") == "self"
        granted = base.provenance.get("granted")
        if own and isinstance(granted, str) and granted in {p for p, _ in base.outputs}:
            return [self._grant_again(base, granted, keyword)]
        other = defender_of(self.net, side)
        out = [] if own else [base]
        pump = effect.get("pump")
        for (q, kind), info in sorted(self.net.kinds.items()):
            if kind in UNKNOWN_KINDS:
                continue
            if has_keyword(info["keywords"], keyword):
                continue  # it has it already (a protection merged with others included)
            if q == side and own and keyword != "cantBlock" and (info.get("base") or kind) == effect.get("source"):
                # the source itself, ready, tapped or just arrived: it keeps its place (a kind of
                # it that has the keyword already: below; one that lost its abilities has none)
                if not info.get("blank") and not has_keyword(info["keywords"], keyword):
                    out += self._grant_self(base, q, kind, info, keyword, pump)
                continue
            moved = list(base.outputs)
            if keyword == "cantBlock":
                if q != other:
                    continue
                inputs, outputs = [(f"bf:{q}:{kind}", const(1))], [(f"tapped:{q}:{kind}", const(1))]
            elif q != side or own:
                continue
            elif keyword == "haste":
                inputs, outputs = [(f"new:{q}:{kind}", const(1))], [(f"bf:{q}:{kind}", const(1))]
            elif info.get("blank"):
                continue  # one that lost its abilities this turn gains no kind of its own (`_blank_kind`)
            elif keyword.startswith(PROTECTION) and \
                    len(protected_colors([*info["keywords"], keyword])) > STACKED_PROTECTIONS:
                continue  # past the colours the net stacks (`STACKED_PROTECTIONS`), as on the source
            else:
                derived = self._keyword_derived(q, kind, info, keyword)
                inputs, outputs = [(f"bf:{q}:{kind}", const(1))], [(f"bf:{q}:{derived}", const(1))]
                # the same ability's pump on it follows it; its lasting bonuses are read from its
                # parent kinds (`lineage`), not copied: a copy adds up on each move, and the relaxed
                # h then overrates every grant
                pumped = {f"{zone}:{q}:{kind}": f"{zone}:{q}:{derived}" for zone in ("boostEot", "toughEot")}
                moved = [(pumped.get(place, place), weight) for place, weight in moved] if own else moved
                if pump and keyword != "cantBlock":
                    # the same chosen creature gets the pump: on its kind, in place of the side-wide
                    # power the base gives my creatures, toughness included
                    wide = next((arc for arc in moved if arc[0] == f"powerEot:{side}"
                                 and arc[1].constant() == pump[0]), None)
                    moved = [arc for arc in moved if arc is not wide]
                    derived_info = self.net.kinds[(q, derived)]
                    if self._several(q, derived, derived_info) and not derived_info.get("pumped") and \
                            tuple(pump) != (0.0, 0.0):
                        # on that creature alone (CR 613.1), not on the others of its derived kind:
                        # its pumped kind, the body raised until cleanup (`pumped_kind`)
                        derived = pumped_kind(self.net, q, derived, (float(pump[0]), float(pump[1])))
                        outputs = [(f"bf:{q}:{derived}", const(1))]
                    else:
                        moved += [(f"boostEot:{q}:{derived}", carried_const(pump[0])),
                                  (f"toughEot:{q}:{derived}", carried_const(pump[1]))]
            out.append(Transition(
                f"{base.id}+{keyword}@{kind}", base.kind, base.side, base.card, f"{base.label}: {kind} gets {keyword}",
                inputs=[*base.inputs, *inputs], reads=list(base.reads), guards=list(base.guards),
                outputs=[*moved, *outputs], generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "grant": keyword, "kind": kind},
            ))
            if keyword not in {"cantBlock", "haste"} and not own and q == side:
                # the creature of mine it goes on may be tapped, just arrived, or attacking and not
                # blocked yet: it keeps its place, as its derived kind (a blocked attacker and a
                # blocker are paired by kind, `pair:`, and keep theirs)
                for zone in ("tapped", "new", "atk"):
                    out.append(Transition(
                        f"{base.id}+{keyword}@{kind}@{zone}", base.kind, base.side, base.card,
                        f"{base.label}: {kind} gets {keyword}",
                        inputs=[*base.inputs, (f"{zone}:{q}:{kind}", const(1))], reads=list(base.reads),
                        guards=list(base.guards), outputs=[*moved, (f"{zone}:{q}:{derived}", const(1))],
                        generic=base.generic, max_fires=base.max_fires,
                        provenance={**base.provenance, "grant": keyword, "kind": kind}))
        if own:
            # a kind of the source that has the keyword already (an earlier activation made it,
            # or it has it printed): the ability may still be activated, its costs paid, with
            # nothing to move; its pump lands on that kind
            for (q, kind), info in sorted(self.net.kinds.items()):
                if q != side or kind in UNKNOWN_KINDS or not has_keyword(info["keywords"], keyword) or \
                        info.get("blank") or (info.get("base") or kind) != effect.get("source"):
                    continue
                source_kind = str(info.get("base") or kind)
                # the source is this kind now: its presence, its tap and its pump read this kind
                here = {f"{zone}:{q}:{source_kind}": f"{zone}:{q}:{kind}"
                        for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")}
                reads = [(here.get(p, p), w) for p, w in base.reads]
                if not any(p == f"bf:{q}:{kind}" for p, _ in reads):
                    reads.append((f"bf:{q}:{kind}", const(1)))
                out.append(Transition(
                    f"{base.id}+{keyword}@{kind}", base.kind, base.side, base.card,
                    f"{base.label}: {kind} has {keyword} already",
                    inputs=[(here.get(p, p), w) for p, w in base.inputs], reads=reads,
                    guards=list(base.guards), outputs=[(here.get(p, p), w) for p, w in base.outputs],
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**base.provenance, "grant": keyword, "kind": kind, "again": True},
                ))
        return out or [base]

    def _grant_self(self, base: Transition, q: str, kind: str, info: Mapping[str, Any], keyword: str,
                    pump: Any = None) -> list[Transition]:
        """A keyword the source gives itself until end of turn, from wherever it is out of combat
        (ready, tapped, or just arrived, as a trigger may find it): haste readies it when it just
        arrived and leaves it where it is otherwise; another keyword moves it to its derived kind
        in the same zone, the ability's pump on it following. The place it ends in is recorded
        (`granted`), so a second keyword from the same ability acts on it (`_grant_again`). A kind
        derived from the source (a keyword it gained before) is the source now: the move's reads
        of the source (its presence, its tap, its pump) read that kind, as a kind that has the
        keyword already does in `expand_grant`."""
        source_kind = str(info.get("base") or kind)
        if keyword.startswith(PROTECTION) and \
                len(protected_colors([*info["keywords"], keyword])) > STACKED_PROTECTIONS:
            return []  # past the colours the net stacks (`STACKED_PROTECTIONS`)
        here = {f"{zone}:{q}:{source_kind}": f"{zone}:{q}:{kind}"
                for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")} if source_kind != kind else {}
        unmoved = base
        out = []
        for zone in IDLE_ZONES:
            place = f"{zone}:{q}:{kind}"
            if here:
                # its presence is read where it is (the base kind's, `untapped_source`)
                present = {**here, f"bf:{q}:{source_kind}": place}
                base = replace(unmoved, inputs=[(here.get(p, p), w) for p, w in unmoved.inputs],
                               reads=[(present.get(p, p), w) for p, w in unmoved.reads],
                               outputs=[(here.get(p, p), w) for p, w in unmoved.outputs])
            moved = list(base.outputs)
            if keyword == "haste":
                ending = f"bf:{q}:{kind}" if zone == "new" else place
            else:
                derived = self._keyword_derived(q, kind, info, keyword)
                ending = f"{zone}:{q}:{derived}"
                pumped = {f"{eot}:{q}:{kind}": f"{eot}:{q}:{derived}" for eot in ("boostEot", "toughEot")}
                moved = [(pumped.get(p, p), w) for p, w in moved]
                if pump:
                    # the ability's pump lands on it, toughness included, in place of the side-wide power
                    wide = next((arc for arc in moved if arc[0] == f"powerEot:{q}" and arc[1].constant() == pump[0]),
                                None)
                    moved = [arc for arc in moved if arc is not wide] + \
                        [(f"boostEot:{q}:{derived}", carried_const(pump[0])),
                         (f"toughEot:{q}:{derived}", carried_const(pump[1]))]
            out.append(Transition(
                f"{base.id}+{keyword}@{kind}{'' if zone == 'bf' else '@' + zone}", base.kind, base.side, base.card,
                f"{base.label}: {kind} gets {keyword}",
                inputs=[*base.inputs, (place, const(1))], reads=list(base.reads), guards=list(base.guards),
                outputs=[*moved, (ending, const(1))], generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "grant": keyword, "kind": kind, "granted": ending}))
        return out

    def _grant_indestructible(self, base: Transition, side: str, effect: Mapping[str, Any]) -> list[Transition]:
        """Indestructible until end of turn: a flag on the creature's kind (`indestEot:side:kind`,
        `read_flags`), with no kind of its own: on the source's kinds, on each creature kind a
        filter accepts, or one variant per kind of its controller's a target may be. A second
        creature of the kind has it too (an over-approximation)."""
        target = effect.get("object") or {}
        where, but, only = target.get("where"), None, None
        if target.get("kind") == "self":
            only = effect.get("source")
        elif target.get("kind") == "chosenTarget":
            name, index = str(effect["from"]).split(":", 2)[2].rsplit(":", 1)
            rule = (self.definitions.get(side, {}).get(name) or {}).get("rules", [])[int(index)]
            decision = next((d for d in (rule.get("declaration") or {}).get("decisions") or []
                             if isinstance(d, Mapping) and d.get("id") == target.get("id")), {})
            candidates = decision.get("candidates") or {}
            where, but = candidates.get("where"), name if candidates.get("excludeSource") else None
        flags: list[tuple[str, str]] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definition_of(q, kind, info)
            if q != side or kind in UNKNOWN_KINDS or only is not None and info.get("card") != only or \
                    info.get("card") == but or where and definition is not None and \
                    not self.kind_accepts(definition, info, where):
                continue
            flags.append((kind, self.net.place(f"indestEot:{side}:{kind}", "rule", side, conserved=False)))
        provenance = {**base.provenance, "grant": "indestructible"}
        if target.get("kind") != "chosenTarget":
            return [replace(base, inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                            outputs=[*base.outputs, *((place, const(1)) for _, place in flags)], provenance=provenance)]
        return [replace(base, id=f"{base.id}+indestructible@{kind}", label=f"{base.label}: {kind} is indestructible",
                        inputs=list(base.inputs), reads=list(base.reads),
                        guards=[*base.guards, self._count_guard(side, kind, ">=", 1.0)],
                        outputs=[*base.outputs, (place, const(1))], provenance={**provenance, "kind": kind})
                for kind, place in flags] or [base]

    def _grant_again(self, base: Transition, granted: str, keyword: str) -> Transition:
        """A second keyword the same ability gives its source: it acts on the creature the first
        one moved (`granted`), in place of another creature of the kind."""
        zone, q, kind = granted.split(":", 2)
        info = self.net.kinds.get((q, kind)) or {"power": 0.0, "toughness": 0.0, "keywords": set()}
        ending = granted
        moved = list(base.outputs)
        if keyword == "haste":
            ending = f"bf:{q}:{kind}" if zone == "new" else granted
        elif not has_keyword(info.get("keywords", ()), keyword):
            derived = self._keyword_derived(q, kind, info, keyword)
            ending = f"{zone}:{q}:{derived}"
            pumped = {f"{eot}:{q}:{kind}": f"{eot}:{q}:{derived}" for eot in ("boostEot", "toughEot")}
            moved = [(pumped.get(p, p), w) for p, w in moved]
        moved = [(ending if p == granted else p, w) for p, w in moved]
        return Transition(
            f"{base.id}+{keyword}", base.kind, base.side, base.card, f"{base.label}: it gets {keyword}",
            inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards), outputs=moved,
            generic=base.generic, max_fires=base.max_fires,
            provenance={**base.provenance, "grant": keyword, "kind": ending.split(":", 2)[2], "granted": ending})

    def _grant_each(self, base: Transition, side: str, effect: Mapping[str, Any], keyword: str) -> Transition:
        """A keyword until end of turn for each creature a filter accepts (CR 611.2c: the creatures
        there now): every creature of each such kind out of combat moves to its derived kind
        `kind+keyword` (haste readies the summoning-sick ones), with its damage and its bonuses
        until end of turn, the same ability's pump included. A creature in combat keeps its kind."""
        from .graph import other

        target = effect.get("object") or {}
        player = (target.get("player") or {}).get("kind")
        if player == "chosenTarget":
            # "creatures target player controls": the player the keyword serves, the caster for a
            # combat keyword, the other player for a restriction ("can't attack")
            player = "opponent" if keyword in RESTRICTIONS else "you"
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        transfers = list(base.transfers)
        moves: dict[str, str] = {}
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definition_of(q, kind, info)
            if q not in sides or kind in UNKNOWN_KINDS or has_keyword(info["keywords"], keyword) or \
                    (target.get("where") and definition is not None and not self.kind_accepts(definition, info, target["where"])):
                continue
            if keyword == "haste":
                transfers.append((f"new:{q}:{kind}", f"bf:{q}:{kind}"))
                continue
            if info.get("blank"):
                continue  # it keeps its blank kind (`_blank_kind`)
            derived = self._keyword_derived(q, kind, info, keyword)
            moves.update({f"{zone}:{q}:{kind}": f"{zone}:{q}:{derived}"
                          for zone in (*IDLE_ZONES, "dmg", "dmgEach", "boostEot", "toughEot")})
        transfers += list(moves.items())
        # outputs are added after the transfers: the pump lands where its creatures went (the other
        # arcs kept as they are: `player_variants` knows the arcs aimed at a player by identity)
        outputs = [(moves[arc[0]], arc[1]) if arc[0].startswith(("boostEot:", "toughEot:")) and arc[0] in moves
                   else arc for arc in base.outputs]
        return replace(base, inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                       outputs=outputs, transfers=transfers, provenance={**base.provenance, "grant": keyword})

    def _grant_on_target(self, base: Transition, keyword: str) -> list[Transition]:
        """A keyword granted to the creature the move already targets (`_follow_target`): it goes
        to the kind that creature is in after the move, and to no other. A creature the move
        brings in (a stolen one, ready) gets it on arrival; one that stays gets it where it is.
        Haste on a creature that arrives ready changes nothing; on one that left, nothing."""
        where = base.provenance.get("targetKind")
        if not where:
            return [base]
        q, kind = str(where[0]), str(where[1])
        info = self.net.kinds.get((q, kind))
        if info is None or has_keyword(info["keywords"], keyword) or info.get("blank") and keyword not in {"haste", "cantBlock"}:
            return [base]  # it has it already; one that lost its abilities keeps its kind (`_blank_kind`)

        def mine(place: str) -> bool:
            # where the creature is (not its pump or bookkeeping places)
            return place.split(":", 2)[1:] == [q, kind] and place.split(":", 1)[0] in BATTLEFIELD_ZONES

        made = next((p for p, _ in base.outputs if mine(p)), None)
        held = next((p for p, _ in (*base.reads, *base.inputs) if mine(p)), None)
        zone = (made or held or f"bf:{q}:{kind}").split(":", 1)[0]
        if keyword == "haste":
            if zone != "new":
                return [base]  # ready already: haste lifts summoning sickness only
            destination = f"bf:{q}:{kind}"
        elif keyword == "cantBlock":
            if zone not in IDLE_ZONES:
                return [base]
            destination = f"tapped:{q}:{kind}"  # out of the blocks, as tapped
        else:
            # a creature the same move pumped alone (`_pump_variants`) is in its pumped kind: the
            # keyword kind of the kind it came from, pumped alike
            origin = str(base.provenance.get("target")) if base.provenance.get("pumpedKind") == kind and \
                info.get("pumped") and (q, str(base.provenance.get("target"))) in self.net.kinds else kind
            first = self.net.kinds[(q, origin)]
            derived = derive_kind(self.net, q, origin, [keyword], power=first["power"], toughness=first["toughness"])
            self.net.kinds[(q, derived)].setdefault("base", first.get("base") or origin)
            if origin != kind:
                derived = pumped_kind(self.net, q, derived, (info["power"] - first["power"],
                                                             info["toughness"] - first["toughness"]))
            destination = f"{zone}:{q}:{derived}"
        source = f"{zone}:{q}:{kind}"
        if made is not None:
            outputs = [(destination if p == made else p, w) for p, w in base.outputs]
            inputs = list(base.inputs)
        else:
            inputs, outputs = [*base.inputs, (source, const(1))], [*base.outputs, (destination, const(1))]
        return [Transition(
            f"{base.id}+{keyword}", base.kind, base.side, base.card, f"{base.label}: it gets {keyword}",
            inputs=inputs, reads=list(base.reads), guards=list(base.guards), outputs=outputs,
            generic=base.generic, max_fires=base.max_fires,
            provenance={**base.provenance, "grant": keyword,
                        "kind": str(base.provenance.get("target")) if base.provenance.get("pumpedKind") == kind
                        else kind},
        )]

    def _pump_variants(self, base: Transition, q: str, kind: str, info: Mapping[str, Any],
                       pump: tuple[float, float], kept: list[tuple[str, Expr]], ident: tuple[str, str],
                       provenance: Mapping[str, Any]) -> list[Transition]:
        """+X/+Y until end of turn on one target creature of `q`'s `kind` (CR 611.2c, 613.1: on that
        object alone), one variant per place it may be in (`ident`: its id before and after the place), `kept` the
        base move's other outputs:

        - a kind its side holds once: the kind's end-of-turn bonus (`boostEot`, `toughEot`) is
          that creature's;
        - a kind that may have several: the creature moves to its pumped kind (`pumped_kind`), its
          body raised until cleanup, the others of the kind as they were. A blocker stays in its
          block (paired by kind), and a creature pumped already is in a pumped kind: for those the
          kind's bonus, only while the kind has no other creature in play; for a move of the
          opponent's on their own creature, also with more of the kind (every one of them pumped:
          more than the real effect, on the opponent's side only).
        """
        bonus = [(f"boostEot:{q}:{kind}", carried_const(pump[0])), (f"toughEot:{q}:{kind}", carried_const(pump[1]))]
        several = self._several(q, kind, info)
        movable = several and pump != (0.0, 0.0) and not info.get("pumped") and not info.get("animated")
        out: list[Transition] = []
        for zone in (*IDLE_ZONES, "atk", "blocking"):
            place = f"{zone}:{q}:{kind}"
            if place not in self.net.places:
                continue
            label = f"{base.label} -> {kind}"
            name = f"{ident[0]}{'' if zone == 'bf' else '@' + zone}{ident[1]}"
            if movable and zone != "blocking":
                into = pumped_kind(self.net, q, kind, pump)
                out.append(Transition(
                    name, base.kind, base.side, base.card, f"{label} (that one pumped)",
                    inputs=[*base.inputs, (place, const(1))], reads=list(base.reads), guards=list(base.guards),
                    outputs=[*kept, (f"{zone}:{q}:{into}", const(1))], generic=base.generic,
                    max_fires=base.max_fires, provenance={**provenance, "pumpedKind": into}))
                continue
            alone = [self._count_guard(q, kind, "<=", 1.0)] if several else []
            out.append(Transition(
                name, base.kind, base.side, base.card, label,
                inputs=list(base.inputs), reads=[*base.reads, (place, const(1))], guards=[*base.guards, *alone],
                outputs=[*kept, *bonus], generic=base.generic, max_fires=base.max_fires, provenance=dict(provenance)))
            if several and base.side != "me" and q == base.side:
                out.append(Transition(
                    f"{name}:kind", base.kind, base.side, base.card, f"{label} (each of the kind)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, self._count_guard(q, kind, ">=", 2.0)],
                    outputs=[*kept, *bonus], generic=base.generic, max_fires=base.max_fires,
                    provenance=dict(provenance)))
        return out

    def _fused_half(self, base: Transition, casts: list[Transition], edge: Mapping[str, Any],
                    index: int) -> list[Transition]:
        """A later half of a fused split spell (`_fused_definition`) whose target is chosen as its
        own: the cast leaves a waiting choice (`trig:side:card:fuse<index>`, its controller's to
        make before anything else, as a trigger waiting to go on the stack), and one move per
        target of that half (`expand_targets`) takes it and does that half's part on the target.
        The half's damage to a player (its face arc) moves from the cast to that choice, where a
        creature variant drops it. The variants grow with the sum of the halves' targets, not
        their product. Bounded approximation: the second target is chosen once the first half's
        target moved (its new kind, as it would be once the first half resolved), not as the
        spell is cast (CR 601.2c); with no legal target left for it, the choice is to do
        nothing. The planner maps the cast to the Engine's fused cast, which asks for both."""
        side = str(base.side)
        ability, path = str(edge["from"]), str(edge.get("provenance", {}).get("path", ""))
        face = self._face.get((ability, path))
        place = self.net.place(f"trig:{side}:{base.card}:fuse{index}", "event", side,
                               f"{base.card}: half {index + 1}'s target")
        self._fuse_choices.add(place)
        out = [replace(t, inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
                       outputs=[*(arc for arc in t.outputs if face is None or arc is not face), (place, const(1))])
               for t in casts]
        choice = Transition(
            f"trigger:{side}:{base.card}:fuse{index}", "trigger", side, base.card,
            f"{base.card}: half {index + 1}'s target", inputs=[(place, const(1))],
            outputs=[face] if face is not None else [],
            provenance={"card": base.card, "path": path, "fused": base.provenance.get("fused"), "fuseHalf": index})
        variants = self.expand_targets(choice, edge)
        aimed = {p for t in variants if t is not choice
                 for p, _ in (*_arc_difference(t.inputs, choice.inputs), *t.reads)
                 if p.split(":", 1)[0] in BATTLEFIELD_ZONES}
        if choice not in variants:
            # a target it must have: none left, the half does nothing (no stuck choice)
            variants.append(replace(choice, id=f"{choice.id}~none", outputs=[],
                                    guards=[Guard(p, "<=", const(0)) for p in sorted(aimed)]))
        for t in variants:
            # a choice the cast made: not held on the stack apart (`held_targets`)
            self.target_bases.pop(t.id, None)
            if t.id not in self.net.transitions:
                self.net.add(t)
        return out

    def expand_targets(self, base: Transition, edge: Mapping[str, Any]) -> list[Transition]:
        """The base move (no creature targeted: its other effects, or its damage to the player),
        plus one variant per creature kind of the target side that the IR's target filter
        accepts. Destroy, exile, bounce, sacrifice and lethal damage take an untapped creature of
        that kind off the battlefield (it no longer blocks); tap taps it; a temporary gain of
        control moves it to my side as a creature of mine (ready, as a threaten effect's haste
        makes it). The variant drops the move's damage to the player from the same target."""
        if base.provenance.get("untargeted"):
            return [base]  # the other effects of a trigger that has no target
        _, owner, resource = str(edge["to"]).split(":", 2)
        effect = str(edge.get("effect"))
        ability = str(edge["from"])
        side = base.side or ability.split(":")[1]
        face = self._face.get((ability, str(edge.get("provenance", {}).get("path"))))
        damage: float | None = None
        variable: Lin | None = None
        if effect == "dealDamage":
            self._scope = (side, str(base.card))
            self._put_before = _counters_put_before((self.definitions.get(side, {}).get(str(base.card)) or {}).get("rules"),
                                                    str(edge.get("provenance", {}).get("path", "")))
            try:
                amount = self.quantity(edge.get("quantity"), side) if edge.get("quantity") is not None else const(1)
            finally:
                self._scope, self._put_before = None, {}
            damage = amount.constant()
            either = self._either_damage(side, str(base.card), str(edge.get("provenance", {}).get("path", "")))
            if either is not None:
                damage, amount = None, either
            if damage is None and isinstance(amount, Lin):
                variable = amount  # counted as it resolves: lethal or marked, by guards
            elif damage is None:
                self.net.unclassified["target:damageNotConstant"] += 1
                return [base]
        if any(TARGET_POWER in w.places() for _, w in base.outputs):
            # "its controller gains life equal to its power": per target below, none without one
            base = replace(base, outputs=[arc for arc in base.outputs if TARGET_POWER not in arc[1].places()])
            power_life = True
        else:
            power_life = False
        out = [base]
        # whose creatures the target may be (CR 115.1: any the candidates accept); a removal
        # aimed at its controller's own creature is a variant too
        source = self.definitions.get(side, {}).get(str(base.card)) or {}
        path = str(edge.get("provenance", {}).get("path", ""))
        controllers = _target_controllers(source, path)
        decision = _target_decision(source, path, "permanent", "object", "recipient") or {}
        another = bool((decision.get("candidates") or {}).get("excludeSource"))
        owned = (decision.get("candidates") or {}).get("ownership") == "owned"
        # a target it must have (a creature or other permanent, chosen as it is cast, in no mode of
        # its own), and an effect on it that always happens: no move without one, its damage on its
        # own controller's creatures too
        mandatory = decision.get("kind") == "chooseTargets" and _number(decision.get("minimum", 1)) >= 1 and \
            (decision.get("candidates") or {}).get("kind") == "permanents" and not decision.get("condition") and \
            not _conditional_at(source, path)
        # damage to "any target" (CR 115.4): a creature of its controller's is one too
        any_target = (decision.get("candidates") or {}).get("kind") == "anyTarget"
        foe = "opponent" if side == "me" else "me"
        sides = {s for s, allowed in ((foe, "foe" in controllers),
                                      (side, "own" in controllers and (effect in OWN_REMOVALS
                                                                       or (mandatory or any_target)
                                                                       and effect == "dealDamage")))
                 if allowed}
        # "target attacking or blocking creature": only a creature in combat, in that place
        combat = _combat_zones(edge.get("filter"))
        accepted = _without_combat(edge.get("filter")) if combat is not None else edge.get("filter")
        tested = _tested_target(source, path, decision.get("id"))
        if tested:
            # "destroy it if its mana value is 2 or less": nothing happens to another target
            accepted = {"kind": "and", "operands": [*([accepted] if accepted else []), *tested]}
        pump: tuple[float, float] | None = None
        if effect == "modifyPowerToughness":
            # -X/-X until end of turn: the creature dies when X reaches its toughness (CR 704.5f)
            damage = _shrink(source, path)
            pump = _target_pump(source, path) if damage is None else None
            if damage is None and pump is None:
                return [base]
            if pump is not None:
                # on either side's creature the filter accepts: its kind's end-of-turn bonus (mine
                # through the grant when a keyword comes with it)
                grant = self._grant_pump
                sides = {s for s, allowed in ((foe, "foe" in controllers),
                                              (side, "own" in controllers and not grant)) if allowed}
                if mandatory and grant:
                    self._bare_pumps.add(base.id)  # the grant's base: gone once the grant is made
        becomes: tuple[str | None, float | None, float | None] | None = None
        attack_trigger = False
        if effect == "installLoseAllAbilities":
            becomes = _becomes(source, path)
            if becomes is None:
                self.net.unclassified["target:loseAllAbilities"] += 1
                return [base]
            rule = _node_at(source.get("rules"), path.split(".", 1)[0])
            attack_trigger = isinstance(rule, Mapping) and rule.get("kind") == "triggeredAbility" and \
                (rule.get("event") or {}).get("kind") == "declaredAttacker"
        if not sides:
            return [base]
        # an "any target" ping on a creature of its controller's own: one variant per kind, on
        # any creature of the kind there (its place is not read), to keep the branching bounded
        own_ping = any_target and not mandatory and effect == "dealDamage"

        def marked_zones(q: str) -> tuple[str, ...]:
            return ("bf",) if own_ping and q == side else (*IDLE_ZONES, "atk", "blocking")

        def marked_read(zone: str, q: str, kind: str) -> list[tuple[str, Expr]]:
            return [] if own_ping and q == side else [(f"{zone}:{q}:{kind}", const(1))]

        def marked_guard(q: str, kind: str) -> list[Guard]:
            return [_present(q, kind)] if own_ping and q == side else []

        # the opponent's creatures a variant takes, untapped or tapped, for "up to N targets" pairs
        # (and any creature a flicker exiles and returns, with the card it returns)
        singles: list[tuple[str, str, list[tuple[str, Expr]], list[tuple[str, Expr]], str | None]] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            returned: str | None = None
            if q not in sides or kind in UNKNOWN_KINDS or another and q == side and info.get("card") == base.card:
                continue
            if owned and kind.startswith("stolen:"):
                continue  # "target creature you own": not one its owner lost control of to me
            definition = self.definition_of(q, kind, info)
            if accepted and not self.kind_accepts(definition, info, accepted):
                continue
            if becomes is not None:
                # it loses all abilities and becomes the colour and body given until end of turn:
                # it moves to a kind of its own (`_blank_kind`), where it is, its base kind again
                # in the cleanup step. Only a creature it may target (not one that has hexproof
                # from its foe, or shroud), and not one blanked alike already (nothing changes)
                if "shroud" in info["keywords"] or q != side and "hexproof" in info["keywords"]:
                    continue
                blank = self._blank_kind(q, kind, info, *becomes)
                if blank == kind:
                    continue
                # on an attack trigger, the defending player's creature is not attacking, and it
                # stays blank only in this turn, past its attackers: it may block, never attack
                # (its kind gets no attack in `add_combat`); otherwise it may do both
                defending = q != side and attack_trigger
                blank_info = self.net.kinds[(q, blank)]
                blank_info["mayAttack"] = bool(blank_info.get("mayAttack")) or not defending
                # whose turn it is blank in: the attacking player's, or any (`blank_moves`)
                blank_info["turnOf"] = side if attack_trigger and blank_info.get("turnOf", side) == side else None
                for zone in IDLE_ZONES if defending else (*IDLE_ZONES, "atk"):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind}",
                        inputs=[*base.inputs, (f"{zone}:{q}:{kind}", const(1))], reads=list(base.reads),
                        guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"{zone}:{q}:{blank}", const(1))],
                        provenance={**base.provenance, "target": kind, "effect": effect,
                                    **({"targetId": str(decision["id"]), "targetKind": (q, blank)}
                                       if decision.get("id") else {})}))
                continue
            if effect == "damageByPower":
                # the creature stays; its controller loses life equal to its power
                for zone in BATTLEFIELD_ZONES:
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}", base.kind, base.side, base.card,
                        f"{base.label} -> {kind} (its power to its controller)",
                        inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
                        guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"lifeLost:{q}", power_of(q, kind, info))],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                continue
            if pump is not None:
                # +X/+Y on a creature until end of turn: on that creature (`_pump_variants`), in
                # place of the side-wide power the walker gives its controller's creatures
                own = next((arc for arc in base.outputs if arc[0] == f"powerEot:{side}"), None)
                out += self._pump_variants(
                    base, q, kind, info, pump, [arc for arc in base.outputs if arc is not own],
                    (f"{base.id}@{kind}", ":mine" if q == side else ""),
                    {**base.provenance, "target": kind, "effect": effect})
                continue
            finish: list[Guard] = []
            # -X/-X on one of the opponent's creatures of a kind that may have several: that
            # creature's own toughness, not the kind's (CR 613.1: the effect is on one object). Read
            # as damage marked on one creature of the kind is (`dmg`), lethal from the same point
            # (CR 704.5f, 704.5g); its power is left as it was (a smaller effect than the real one
            # on the opponent's creature, never a larger one on the other creatures of the kind)
            apart = damage is not None and effect == "modifyPowerToughness" and q != "me" and \
                self._several(q, kind, info)
            if damage is not None and effect == "modifyPowerToughness" and not apart:
                # -X/-X kills it when X reaches its toughness, its bonuses included (counters, an
                # Aura, a pump: CR 704.5f); below, it survives smaller until end of turn: the
                # kind's end-of-turn bonus, like a pump
                bonus = toughness_of(q, kind, info).terms
                kept_alive = [] if damage < info["toughness"] else \
                    [Guard(bonus[0][1], ">=", Lin(damage - info["toughness"] + 1.0, tuple((-c, p, h) for c, p, h in bonus[1:]),
                                                  floor=-BIG_GUARD))]
                for zone in (*IDLE_ZONES, "atk", "blocking"):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}{':mine' if q == side else ''}"
                        f"{':survives' if kept_alive else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind}",
                        inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
                        guards=[*base.guards, *kept_alive], generic=base.generic, max_fires=base.max_fires,
                        outputs=[*base.outputs, (f"boostEot:{q}:{kind}", carried_const(-damage)),
                                 (f"toughEot:{q}:{kind}", carried_const(-damage))],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                if not kept_alive:
                    continue
                finish = [Guard(bonus[0][1], "<=", Lin(damage - info["toughness"], tuple((-c, p, h) for c, p, h in bonus[1:]),
                                                       floor=-BIG_GUARD))]
            hit = variable if variable is not None else \
                const(damage) if damage is not None and (effect == "dealDamage" or apart) else None
            if variable is not None and effect != "dealDamage":
                continue
            if hit is not None:
                # damage it survives is marked on its kind until the cleanup step (CR 120.3e,
                # 514.2): marked while it stays below what its toughness has left (its body's and
                # its bonuses: +1/+1 counters, an Aura, a pump; less the damage marked on each
                # creature of the kind, `dmgEach`), lethal from there (CR 704.5g). An amount
                # counted as it resolves (CR 608.2h) is read then
                toughness = toughness_left(q, kind, info)
                left = Lin(toughness.const - hit.const, (*toughness.terms, *((-c, p, h) for c, p, h in hit.terms)),
                           floor=-BIG_GUARD)
                kept = [arc for arc in base.outputs if face is None or arc is not face]
                below = Lin(left.const - 1.0, left.terms, floor=-BIG_GUARD)
                for zone in marked_zones(q):
                    out.append(Transition(
                        f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}:marked{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {kind} (damage marked)",
                        inputs=list(base.inputs), reads=[*base.reads, *marked_read(zone, q, kind)],
                        guards=[*base.guards, Guard(f"dmg:{q}:{kind}", "<=", below), *marked_guard(q, kind)],
                        generic=base.generic,
                        max_fires=base.max_fires, outputs=[*kept, (f"dmg:{q}:{kind}", hit)],
                        provenance={**base.provenance, "target": kind, "effect": effect}))
                finish = [Guard(f"dmg:{q}:{kind}", ">=", left)]
                if apart:
                    out += self._shrink_another(base, kept, q, kind, info, hit, effect)
            ready = f"bf:{q}:{kind}"
            leave = [(ready, const(1)), (f"creatures:{q}", const(1)), (f"perms:{q}", const(1))]
            outputs: list[tuple[str, Expr]]
            if effect == "tapPermanent":
                inputs, outputs = [(ready, const(1))], [(f"tapped:{q}:{kind}", const(1))]
            elif effect == "gainControlPermanent":
                stolen = self.stolen_kind(side, q, kind)
                inputs = leave
                # the creature comes over with what modifies it (counters, Auras, effects): the
                # kind's live bonus or malus goes with it
                outputs = [(f"bf:{side}:{stolen}", const(1)), (f"creatures:{side}", const(1)), (f"perms:{side}", const(1)),
                           (f"boost:{side}:{stolen}", carried(f"boost:{q}:{kind}")),
                           (f"tough:{side}:{stolen}", carried(f"tough:{q}:{kind}"))]
            else:
                inputs = leave
                zone = {"exilePermanent": "exile", "returnToOwnersHand": "hand"}.get(effect, "gy")
                owner = owner_of(q, kind)
                outputs = [] if info.get("token") else [(f"{zone}:{owner}", const(1))]
                if info.get("cardCopy") and zone != "exile":
                    outputs.append((f"{zone}:{owner}:{info['card']}", const(1)))
                back = self._returned_from_exile(source, path, effect, q, kind, info)
                if back is not None:
                    outputs, returned = back
                elif effect == "exilePermanent" and not info.get("token"):
                    outputs += self._owed_from_exile(source, path, side, str(base.card), owner,
                                                     str(info.get("card") or kind))
                    outputs += self._castable_again(source, path, owner, str(info.get("card") or kind))
                if not info.get("token"):
                    outputs += self._exile_link(base, edge, effect, owner, str(info.get("card") or kind))
            arcs = [arc for arc in base.outputs if face is None or arc is not face]
            # its damage leaves with it, from whichever place it is taken
            marked = [(f"dmg:{q}:{kind}", tokens(f"dmg:{q}:{kind}"))] if finish else []
            variants = [("", inputs)]
            if inputs is leave and q != side:
                # an attacking creature removed deals no combat damage: the instant-speed answer
                variants.append((":attacking", [(f"atk:{q}:{kind}", const(1)), *leave[1:]]))
                if effect != "gainControlPermanent":
                    # removed while tapped (it attacked on its controller's turn) or just arrived
                    variants += [(f":{zone}", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                                 for zone in IDLE_ZONES if zone != "bf"]
            elif inputs is leave:
                # one of my own, ready, tapped or just arrived
                variants = [(f"{'' if zone == 'bf' else '@' + zone}:mine", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                            for zone in IDLE_ZONES]
            if combat is not None and inputs is leave:
                # an attacking or blocking creature only, taken from that place (CR 506.4)
                variants = [(f"{':attacking' if zone == 'atk' else ':' + zone}{':mine' if q == side else ''}",
                             [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]]) for zone in sorted(combat)]
            elif inputs is leave and (q != side or effect == "modifyPowerToughness"):
                # a blocker is taken out of combat as one at rest is, and deals no damage; the creature it
                # blocked stays blocked (CR 506.4, 509.1h). -X/-X kills a creature in combat as it kills one
                # at rest (CR 704.5f): a blocker stops blocking as one that dies of its damage does
                # (`fallen`), an attacker of mine stops attacking (a blocked one: `blocked_attacker_shrinks`)
                variants += [(f"@{zone}:mine" if q == side else f":{zone}", [(f"{zone}:{q}:{kind}", const(1)), *leave[1:]])
                             for zone in (("atk", "blocking") if q == side else ("blocking",))]
            for suffix, taken in variants:
                if q != side and suffix in {"", ":tapped"} and not finish and effect in PAIRED_EFFECTS \
                        and returned is None or returned is not None and not finish:
                    singles.append((kind, suffix, list[tuple[str, Expr]](taken), outputs, returned))
                made = Transition(
                    f"{base.id}@{kind}{suffix}", base.kind, base.side, base.card,
                    f"{base.label} -> {kind}{' (' + suffix.lstrip(':@') + ')' if suffix else ''}",
                    inputs=[*base.inputs, *taken, *marked], reads=list(base.reads), guards=[*base.guards, *finish],
                    outputs=[*arcs, *outputs, *self._fell(taken[0][0], q, kind)], generic=base.generic,
                    max_fires=base.max_fires,
                    provenance={**base.provenance, "target": kind, "effect": effect,
                                **({"picks": returned} if returned else {})},
                )
                out += self._new_controller_statics(made, side, q, kind, info) \
                    if effect == "gainControlPermanent" and q != side else [made]
        if combat is not None:
            out = [base, *(t for t in out[1:] if (self._target_place(base, t) or ("", "", ""))[0] in combat)]
        self._follow_target(out[1:], decision, effect, sides, side)
        out += self._target_pairs(base, decision, effect, side, singles, face)
        for t in out[1:] if power_life else ():
            aimed = self._target_place(base, t)
            if aimed is not None and (aimed[1], aimed[2]) in self.net.kinds:
                t.outputs.append((f"lifeGained:{aimed[1]}", power_of(aimed[1], aimed[2], self.net.kinds[(aimed[1], aimed[2])])))
        if resource in {"permanents", "artifacts", "lands"} and effect in {"destroyPermanent", "exilePermanent", "returnToOwnersHand"}:
            out += self._noncreature_targets(base, edge, effect, sides, side, another)
        out = [base, *self._departed_variants(base, ability, decision, out[1:])]
        out = [base, *(v for t in out[1:] for v in self._until_source_there(base, t))]
        rule = _node_at(source.get("rules"), path.split(".", 1)[0])
        alone: Transition | None = None
        if base.kind == "cast" and isinstance(rule, Mapping) and rule.get("kind") == "triggeredAbility" and \
                (rule.get("event") or {}).get("kind") == "enterBattlefield":
            # a permanent spell whose target is its enter trigger's: chosen once it is on the
            # battlefield (CR 603.3d), another one when the first is gone
            self.enter_targets.add(base.id)
            if mandatory and len(out) > 1:
                alone = self._enters_without_target(base, face, rule, out[1:], effect, controllers,
                                                    (accepted, another, resource == "creatures"))
        for t in out[1:]:
            # the untargeted move it was made from: its costs, and what happens if it fizzles
            self.target_bases[t.id] = base
        # a target it must have: no move without one (a pump's side-wide base included, whose
        # bonus would land on no creature the Engine lets it choose)
        if mandatory and len(out) > 1 and not (pump is not None and self._grant_pump):
            return [*([alone] if alone is not None else []), *out[1:]]
        return out

    def _enters_without_target(self, base: Transition, face: Any, rule: Mapping[str, Any], variants: list[Transition],
                               effect: str, controllers: set[str], legal: tuple[Any, bool, bool]) -> Transition | None:
        """The cast of a permanent whose enter trigger must have a target, while there is none: it enters and the trigger
        does nothing (CR 603.3d). `legal`: the filter, whether it says "another", whether it takes creatures only. Every
        permanent the filter accepts keeps this move from being made, those no variant takes too: such a cast stays
        unread rather than lose its effect. A permanent that is a target of its own trigger always has one: reported.
        Tapping is apart: a permanent already tapped, or itself, may be the one chosen."""
        from .petri_build_stack import _own_place

        accepted, another, creatures = legal
        side, card = str(base.side), str(base.card)
        definition = self.definitions.get(side, {}).get(card) or {}
        targets = {(q, kind) for t in variants for p, _ in (*_arc_difference(t.inputs, base.inputs),
                                                            *_arc_difference(t.reads, base.reads))
                   for zone, _, rest in [p.partition(":")] for q, _, kind in [rest.partition(":")] if zone in BATTLEFIELD_ZONES}
        allowed = [q for q in self.net.players if ("own" if q == side else "foe") in controllers]
        info = self.net.kinds.get((side, card))
        itself = side in allowed and not another and (
            not accepted or self.kind_accepts(definition, info, accepted) if info is not None
            else not creatures and (not accepted or self._matches(definition, accepted)))
        zones: tuple[str, ...] = BATTLEFIELD_ZONES
        if effect == "tapPermanent":
            targets, zones = set() if itself else targets, ("bf", "new")
        elif itself:
            self.net.unclassified["target:itself"] += 1
            return None
        else:
            targets |= {(q, kind) for (q, kind), of in self.net.kinds.items() if q in allowed and (
                kind in UNKNOWN_KINDS or not accepted or self.kind_accepts(self.definition_of(q, kind, of), of, accepted))}
            targets |= {(q, name) for q in allowed for name, d in self.definitions.get(q, {}).items() if not creatures
                        and _permanent_types(d) and not _is_type(d, "Creature") and (not accepted or self._matches(d, accepted))}
        places = sorted(f"{zone}:{q}:{kind}" for q, kind in targets for zone in zones)
        none = [Guard(places[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD))] if places else []
        outputs = [arc for arc in base.outputs if face is None or arc is not face]
        if len(rule.get("effects") or []) != 1:  # its other effects go with the target
            outputs = [arc for arc in outputs if _own_place(arc[0], side, card)]
        return replace(base, id=f"{base.id}@untargeted", label=f"{base.label} (nothing to target)", outputs=outputs,
                       inputs=list(base.inputs), reads=list(base.reads), resets=list(base.resets), transfers=list(base.transfers),
                       guards=[*base.guards, *none],
                       provenance={**base.provenance, "untargeted": True})

    def _shrink_another(self, base: Transition, kept: list[tuple[str, Expr]], q: str, kind: str,
                        info: Mapping[str, Any], hit: Lin, effect: str) -> list[Transition]:
        """-X/-X on a creature of the opponent's kind other than the one already shrunk or damaged
        (`dmg` is on one creature only, CR 613.1): it needs a second creature of the kind and
        survives when X is below the kind's toughness. The kind's places track one creature, so
        this one's loss is not kept: it reads as bigger than it is, never smaller (a proof over
        it holds)."""
        zones = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES]
        toughness = toughness_left(q, kind, info)
        first, rest = toughness.terms[0], toughness.terms[1:]
        # the kind's toughness above X: first bonus place >= X + 1 - body - the other terms
        lives = Guard(first[1], ">=", Lin((hit.const + 1.0 - toughness.const) / first[0],
                                          tuple((-c / first[0], p, h) for c, p, h in rest), floor=-BIG_GUARD))
        out: list[Transition] = []
        for zone in (*IDLE_ZONES, "atk", "blocking"):
            place = f"{zone}:{q}:{kind}"
            two = Guard(place, ">=", Lin(2.0, tuple((-1.0, z, False) for z in zones if z != place), floor=-BIG_GUARD))
            out.append(Transition(
                f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}:another", base.kind, base.side, base.card,
                f"{base.label} -> another {kind}", inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                guards=[*base.guards, Guard(f"dmg:{q}:{kind}", ">=", const(1)), two, lives], generic=base.generic,
                max_fires=base.max_fires, outputs=list(kept),
                provenance={**base.provenance, "target": kind, "effect": effect}))
        return out

    def _fell(self, taken: str, q: str, kind: str) -> list[tuple[str, Expr]]:
        """A blocker taken off the battlefield (`taken`, the place it is taken from) has fallen
        for the attacking player's combat, as one that dies of its damage (`add_combat`): it takes
        no more of a trampler's damage."""
        from .graph import other

        if not taken.startswith("blocking:"):
            return []
        return [(self.net.place(f"fallen:{other(q)}:{q}:{kind}", "combat", other(q)), const(1))]

    def _target_pairs(self, base: Transition, decision: Mapping[str, Any], effect: str, side: str,
                      singles: list[tuple[str, str, list[tuple[str, Expr]], list[tuple[str, Expr]], str | None]],
                      face: Any) -> list[Transition]:
        """"Up to N target creatures" (a `chooseTargets` of a maximum of 2 or more): beside the
        single targets, one move per pair of the opponent's creatures it takes, untapped or tapped
        (two of one kind while the kind has two), their arcs added up; a flicker's pair may be any
        two creatures it exiles, both returned with their enter triggers (`picks`: both cards,
        `picked_enters`). Two at most: a cap that only
        narrows the caster's options. For my own spells that loses proofs and never makes a false
        one. On the opponent's, with more than two, it narrows their answers, so the moves count
        `approxTargets`, for a proof to say it rests on that (CR 115.1, 601.2c)."""
        most = decision.get("maximum")
        most = most.get("value") if isinstance(most, Mapping) else most
        if decision.get("kind") != "chooseTargets" or not isinstance(most, int | float) or most < 2 or len(singles) < 1:
            return []
        capped = most > 2 and side != "me"
        arcs = [arc for arc in base.outputs if face is None or arc is not face]
        out: list[Transition] = []
        for i, (k1, s1, taken1, outs1, back1) in enumerate(singles):
            for k2, s2, taken2, outs2, back2 in singles[i:]:
                if (back1 is None) != (back2 is None):
                    continue  # a flicker's pair returns both
                picks = {"picks": f"{back1}+{back2}"} if back1 is not None and back2 is not None else {}
                out.append(Transition(
                    f"{base.id}@{k1}{s1}+{k2}{s2}", base.kind, base.side, base.card,
                    f"{base.label} -> {k1}{s1} and {k2}{s2}",
                    inputs=[*base.inputs, *_summed([*taken1, *taken2])], reads=list(base.reads),
                    guards=list(base.guards), generic=base.generic, max_fires=base.max_fires,
                    outputs=[*arcs, *_summed([*outs1, *outs2]),
                             *([(self.net.place("approxTargets", "rule", None, conserved=False), const(1))]
                               if capped else [])],
                    provenance={**base.provenance, "target": k1, "targets": [k1, k2], "effect": effect, **picks}))
        if capped:
            for t in out:
                t.provenance["approx"] = "targets"
        return out

    def _target_place(self, base: Transition, t: Transition) -> tuple[str, str, str] | None:
        """(zone, side, kind or card) of the battlefield place the variant `t` takes or reads its
        target from (an arc its base move does not have)."""
        target = t.provenance.get("target")
        if target is None:
            return None
        for place, _ in (*_arc_difference(t.inputs, base.inputs), *_arc_difference(t.reads, base.reads)):
            zone, _, rest = place.partition(":")
            q, _, held = rest.partition(":")
            if zone in BATTLEFIELD_ZONES and q in self.net.players and held == str(target):
                return zone, q, held
        return None

    def _departed_variants(self, base: Transition, ability: str, decision: Mapping[str, Any],
                           variants: list[Transition]) -> list[Transition]:
        """"If it was a <filter>" after the target left (`departedObjectMatches`, read on the
        object as it last existed, CR 608.2h): its effects on each variant whose target's card the
        filter accepts, none on the others (nor on a move with no target)."""
        entries = [(where, arcs) for tid, where, arcs in self._departed_arcs.get(ability, [])
                   if tid == str(decision.get("id"))]
        if not entries:
            return variants
        out = []
        for t in variants:
            where = self._target_place(base, t)
            info = self.net.kinds.get((where[1], where[2])) or {} if where else {}
            card = str(info.get("card") or (where[2] if where else ""))
            definition = self.definitions.get(where[1], {}).get(card) if where else None
            if definition is None and where is not None:
                definition = self.definitions.get(_other(where[1]), {}).get(card)  # a stolen card
            extra = [arc for filt, arcs in entries if definition is not None and self._matches(definition, filt)
                     for arc in arcs]
            out.append(replace(t, outputs=[*t.outputs, *extra]) if extra else t)
        return out

    def _until_source_there(self, base: Transition, t: Transition) -> list[Transition]:
        """An exile until its source leaves, by a move that resolves after its source may have
        left (a trigger, an ability): it exiles only while the source is there; once it has left,
        the move resolves exiling nothing (CR 610.3c), its other effects done. A spell's own enter
        trigger, folded in its cast, finds it there."""
        if base.kind == "cast" or not any(p in self.until_links for p, _ in t.outputs):
            return [t]
        side, card = str(base.side), str(base.card)
        there = replace(t, guards=[*t.guards, self._presence_guard(side, card, True)])
        where = self._target_place(base, t)
        if where is None:
            return [there]
        zone, q, kind = where
        kept = [arc for arc in base.outputs if not any(arc is o for o in self._face.values())]
        gone = Transition(
            f"{t.id}:sourceGone", t.kind, t.side, t.card, f"{t.label} (its source has left: nothing exiled)",
            inputs=list(base.inputs), reads=[*base.reads, (f"{zone}:{q}:{kind}", const(1))],
            guards=[*base.guards, self._presence_guard(side, card, False)], outputs=kept, generic=base.generic,
            max_fires=base.max_fires,
            provenance={**t.provenance, "sourceGone": True,
                        **({"targetKind": (q, kind)} if "targetId" in t.provenance else {})})
        return [there, gone]

    def _returned_from_exile(self, source: Mapping[str, Any], path: str, effect: str, q: str, kind: str,
                             info: Mapping[str, Any]) -> tuple[list[tuple[str, Expr]], str] | None:
        """A creature exiled, then returned to the battlefield by the same effect (`moveCards` of
        the exiled object): it comes back under its owner's control as a new object (CR 400.7),
        untapped and just arrived, as its card's own kind (what modified it is gone), and its
        enter triggers fire (`picked_enters`, through the `picks` it is given). A token does not
        come back (CR 111.7). The +1/+1 counters it returns with go on its card's kind (its lasting
        bonus, shared by the creatures of the kind, as any counter: `_counters_on_kinds`)."""
        from .graph import other

        found = _flicker(source, path) if effect == "exilePermanent" and not info.get("token") else None
        if found is None or found.step is not None:
            return None
        card = str(info.get("card") or kind)
        owner = other(q) if kind.startswith("stolen:") else q
        if (owner, card) not in self.net.kinds:
            return None
        types = {"Creature", *_permanent_types(self.definitions.get(owner, {}).get(card) or {})}
        counters = [] if not found.counters else [
            (f"boost:{owner}:{card}", carried_const(found.counters)),
            (f"tough:{owner}:{card}", carried_const(found.counters)),
            (self.net.place(f"ctr:{owner}:{card}", "rule", owner), const(found.counters))]
        return [(self.net.place(f"new:{owner}:{card}", "zone", owner), const(1)),
                (f"creatures:{owner}", const(1)), (f"perms:{owner}", const(1)), *counters,
                *self.enters_signal(owner, types, card)], card

    def _owed_from_exile(self, source: Mapping[str, Any], path: str, side: str, by: str, owner: str,
                         card: str) -> list[tuple[str, Expr]]:
        """A permanent card exiled until a later step returns it ("return it at the beginning of
        the next end step", `_flicker` with a step): a token owed, `back:<step>:<owner>:<card>`,
        that `delayed_flickers` turns into the card entering once that step comes. A return under
        another control than its owner's is owed only for a card of that player's own; with a
        reward for the source, the place names the source too."""
        found = _flicker(source, path)
        definition = self.definitions.get(owner, {}).get(card)
        if found is None or found.step is None or definition is None or not found.owner and owner != side or \
                "Aura" in str(definition.get("typeLine") or ""):
            return []
        step = ENGINE_STEPS.get(found.step, found.step)
        rewarded = bool(found.source_counters) and owner == side
        place = f"back:{step}:{owner}:{card}" + (f"#{by}" if rewarded else "")
        self.delayed_flickers[place] = (owner, card, step, by if rewarded else None,
                                        found.source_counters if rewarded else 0.0)
        return [(self.net.place(place, "rule", owner), const(1))]

    def _castable_again(self, source: Mapping[str, Any], path: str, owner: str, card: str) -> list[tuple[str, Expr]]:
        """An exiled permanent card its owner may cast for a given cost while it stays exiled
        (`_castable_from_exile`): a token `recast:<owner>:<card>` (`recast_casts` casts it)."""
        cost = _castable_from_exile(source, path)
        if cost is None or card not in self.definitions.get(owner, {}) or card in self.pieces[owner]:
            return []
        place = self.net.place(f"recast:{owner}:{card}", "card", owner)
        self.recasts[place] = (owner, card, cost)
        return [(place, const(1))]

    def _follow_target(self, variants: list[Transition], decision: Mapping[str, Any], effect: str,
                       sides: set[str], side: str) -> None:
        """Lineage of a target: each variant aimed at a creature kind records the target's id (its
        decision) and the kind that creature is in once the move is made (`targetKind`: a stolen
        kind on my side, its kind where it stays; none when it left the battlefield). The move's
        other effects on that same target follow it there (`expand_grant`), not every kind."""
        target_id = decision.get("id")
        if not target_id:
            return
        for t in variants:
            kind = t.provenance.get("target")
            if kind is None or "targetId" in t.provenance:
                continue
            q = next((s for s in sorted(sides) for p, _ in (*t.inputs, *t.reads)
                      if p.split(":", 2)[1:] == [s, kind]), None)
            if q is None:
                continue
            if effect == "gainControlPermanent":
                where: tuple[str, str] | None = next(
                    ((side, p.split(":", 2)[2]) for p, _ in t.outputs if p.startswith(f"bf:{side}:stolen:")), None)
            elif t.provenance.get("pumpedKind"):
                where = (q, str(t.provenance["pumpedKind"]))  # pumped alone: in its pumped kind
            elif any(p.split(":", 2)[1:] == [q, kind] for p, _ in t.outputs) or \
                    not any(p.split(":", 2)[1:] == [q, kind] for p, _ in t.inputs):
                where = (q, kind)  # tapped, damaged, pumped: it stays
            else:
                where = None  # destroyed, exiled, bounced
            t.provenance = {**t.provenance, "targetId": str(target_id), "targetKind": where}

    def _noncreature_targets(self, base: Transition, edge: Mapping[str, Any], effect: str, sides: set[str],
                             side: str, another: bool) -> list[Transition]:
        """A permanent that is no creature (a land, an artifact, an enchantment) as the target of
        a destroy, exile or bounce: one variant per card the filter accepts and place it may be in
        (ready or tapped), off its counts, to its owner's graveyard, exile or hand. One the same
        effect returns from exile (`_flicker`) enters again: untapped (a land may be tapped for
        mana once more), its enter triggers fired (`picked_enters`); one a later step returns is
        owed (`_owed_from_exile`). An Aura is not returned (it would be attached as it enters)."""
        source = self.definitions.get(side, {}).get(str(base.card)) or {}
        path = str((edge.get("provenance") or {}).get("path", ""))
        found = _flicker(source, path) if effect == "exilePermanent" else None
        filters = [edge.get("filter"), *_tested_target(source, path, _target_id(source, path))]
        out: list[Transition] = []
        for q in sorted(sides):
            for name, definition in sorted(self.definitions.get(q, {}).items()):
                card = self.returned_as.get(q, {}).get(name, name)
                if _is_type(definition, "Creature") or name in self.pieces.get(q, set()) and card == name or \
                        not any(_is_type(definition, t) for t in ("Land", "Artifact", "Enchantment", "Planeswalker")):
                    continue
                if another and q == side and name == base.card or \
                        any(where and not self._matches(definition, where) for where in filters):
                    continue
                counts = [(f"{place}:{q}", const(1)) for card_type, place in (("Land", "lands"), ("Artifact", "artifacts"))
                          if _is_type(definition, card_type)]
                zone = {"exilePermanent": "exile", "returnToOwnersHand": "hand"}.get(effect, "gy")
                gone: list[tuple[str, Expr]] = [
                    (f"{zone}:{q}", const(1)), *([] if zone == "exile" else [(f"{zone}:{q}:{card}", const(1))]),
                        *self._exile_link(base, edge, effect, q, card),
                        *(self._owed_from_exile(source, path, side, str(base.card), q, card) if found is not None else [])]
                again = found is not None and found.step is None and "Aura" not in str(definition.get("typeLine") or "")
                if again:
                    # it never stops being counted: what its statics add while it is there stays too
                    presence = self.net.cards.get(f"{q}:{name}", {}).get("presence", [])
                    gone = [arc for arc in self.enter_arcs(q, card, self.definitions[q][card])
                            if arc not in presence and not arc[0].startswith(("loyalty", "loose:"))]
                for where in ("bf", "tapped"):
                    if f"{where}:{q}:{name}" not in self.net.places:
                        continue
                    out.append(Transition(
                        f"{base.id}@{name}{'' if where == 'bf' else '@' + where}{':mine' if q == side else ''}",
                        base.kind, base.side, base.card, f"{base.label} -> {name}",
                        inputs=[*base.inputs, (f"{where}:{q}:{name}", const(1)), (f"perms:{q}", const(1)), *counts],
                        reads=list(base.reads), guards=list(base.guards), generic=base.generic,
                        max_fires=base.max_fires, outputs=[*base.outputs, *gone],
                        provenance={**base.provenance, "target": name, "effect": effect,
                                    **({"picks": card} if again else {})}))
        return out

    def swap_variants(self, base: Transition, swap: Swap) -> list[Transition]:
        """A swap (`_swap`): a variant per permanent of a player's the filter keeps, wherever it is on the battlefield,
        and per card of that player's graveyard, which enters under its control. No move without both (CR 602.2b)."""
        out: list[Transition] = []
        for q in self.net.players:
            leaving: list[tuple[str, str, str, list[tuple[str, Expr]], list[tuple[str, Expr]]]] = []
            for (owner, kind), info in sorted(self.net.kinds.items()):
                if owner != q or kind in UNKNOWN_KINDS or not self.kind_accepts(self.definition_of(q, kind, info), info, swap.leaves):
                    continue
                to = owner_of(q, kind)
                buried: list[tuple[str, Expr]] = [(f"gy:{to}", const(1)), (f"gy:{to}:{info['card']}", const(1))] if info.get("cardCopy") else []
                leaving += [(kind, zone, str(info.get("card") or kind), [(f"creatures:{q}", const(1))], buried)
                            for zone in BATTLEFIELD_ZONES]
            for name, definition in sorted(self.definitions[q].items()):
                if _is_type(definition, "Creature") or not self._matches(definition, swap.leaves):
                    continue
                counts: list[tuple[str, Expr]] = [(f"{place}:{q}", const(1)) for card_type, place in (("Land", "lands"), ("Artifact", "artifacts"))
                          if _is_type(definition, card_type)]
                buried = [] if name in self.pieces[q] else [(f"gy:{q}", const(1)), (f"gy:{q}:{name}", const(1))]
                leaving += [(name, zone, name, counts, buried) for zone in ("bf", "tapped")]
            entering = [(name, definition) for name, definition in sorted(self.definitions[q].items())
                        if name not in self.pieces[q] and not _is_type(definition, "Instant") and not _is_type(definition, "Sorcery")
                        and self._matches(definition, swap.enters)]
            for kind, zone, gone, counts, buried in leaving:
                if f"{zone}:{q}:{kind}" not in self.net.places:
                    continue
                for name, definition in entering:
                    out.append(replace(
                        base, id=f"{base.id}@{kind}{'' if zone == 'bf' else '@' + zone}:{name}{'' if q == base.side else ':theirs'}",
                        label=f"{base.label}: {gone} for {name}", reads=list(base.reads), guards=list(base.guards),
                        resets=list(base.resets), transfers=list(base.transfers),
                        inputs=[*base.inputs, (f"{zone}:{q}:{kind}", const(1)), (f"perms:{q}", const(1)), *counts,
                                (f"gy:{q}:{name}", const(1)), (f"gy:{q}", const(1))],
                        outputs=[*base.outputs, *buried, *self.enter_arcs(q, name, definition)],
                        provenance={**base.provenance, "target": kind, "effect": "sacrificePermanent", "picks": f"{gone}+{name}"}))
        return out

    def _expand_alternatives(self, base: Transition, picks: list[tuple[Mapping[str, Any], str, str]]) -> list[Transition]:
        """The cards one choice may take from more than one player's zone ("a creature card from a graveyard",
        Reanimate): a variant per card of each, mine first. Another choice of the same move is not taken, and said."""
        def where_from(pick: tuple[Mapping[str, Any], str, str]) -> tuple[str, str, str]:
            return str(pick[0].get("provenance", {}).get("path", "")), pick[1], pick[2]

        ways = [p for p in picks if where_from(p) == where_from(picks[0])]
        for _, source, target in picks:
            if len(ways) < len(picks) and (source, target) not in {p[1:] for p in ways}:
                self.net.unclassified[f"pick:{source}->{target}:another"] += 1
        if len(ways) < 2 or ways[0][1] not in {"graveyard", "exile"}:
            return self._expand_picked(base, picks)
        said = Counter(self.net.unclassified)
        found: dict[str, Transition] = {}
        for way in ways:
            owner = str(way[0]["from"]).split(":")[1]
            for t in self._expand_picked(base, [way]):
                if t.id == base.id:
                    continue  # no card of that player's matches
                found[t.id if t.id not in found else f"{t.id}:{owner}"] = t if t.id not in found else \
                    replace(t, id=f"{t.id}:{owner}")
        if not found:
            return [base]
        for key in [k for k in self.net.unclassified if k.endswith(":noMatch")]:
            self.net.unclassified[key] = said[key]  # one of the players has such a card
        self.net.unclassified += Counter()
        return list(found.values())

    def _expand_picked(self, base: Transition, picks: list[tuple[Mapping[str, Any], str, str]]) -> list[Transition]:

        if not picks:
            return [base]
        edge, source, target = picks[0]
        owner = str(edge["from"]).split(":")[1]
        zone = {"library": "lib", "graveyard": "gy", "hand": "hand", "sideboard": "side"}[source]
        wanted = {"lands": "Land", "creatures": "Creature", "artifacts": "Artifact"}.get(target)
        hasty = self._moved_with_haste(base, edge)
        counted = _counted_value(edge.get("filter"))
        accepted = counted[1] if counted is not None else edge.get("filter")
        out: list[Transition] = []
        for name, definition in sorted(self.definitions.get(owner, {}).items()):
            if wanted and not _is_type(definition, wanted):
                continue
            if target == "permanents" and (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")):
                continue
            if accepted and not self._matches(definition, accepted):
                continue
            if zone == "side" and name not in self.wished[owner]:
                continue
            t = Transition(
                f"{base.id}:{name}", base.kind, base.side, base.card, f"{base.label} -> {name}",
                inputs=[*base.inputs, (f"{zone}:{owner}:{name}", const(1)),
                        *([] if zone == "side" else [(f"{zone}:{owner}", const(1))])],
                reads=list(base.reads), guards=list(base.guards), outputs=list(base.outputs),
                generic=base.generic, max_fires=base.max_fires, provenance=dict(base.provenance),
            )
            if counted is not None:  # "with mana value equal to the number of charge counters on this"
                counters = self.net.place(f"pctr:{base.side}:{base.card}:{counted[0]}", "counter", base.side)
                t.guards += [Guard(counters, op, const(_mana_value(definition))) for op in (">=", "<=")]
            if zone == "lib" and target != "library":
                t.outputs.append((f"libOut:{owner}", const(1)))
            controller = str(edge["to"]).split(":")[1]
            if edge.get("give") is not None and name in self._givable(owner, edge["give"].where):
                t.outputs += [(f"exile:{owner}", const(1)), *((self.net.place(f"{edge['give'].zone}:{place}", "rule", owner), const(1))
                                                              for place in (owner, f"{owner}:{name}"))]  # cast, or left (`given_casts`)
            elif target == "exile":
                t.outputs.append((f"exile:{owner}", const(1)))
            elif target == "hand":
                t.outputs += [(f"hand:{owner}:{name}", const(1)), (f"hand:{owner}", const(1))]
            elif target == "library":
                t.outputs += [(f"lib:{owner}:{name}", const(1)), (f"lib:{owner}", const(1))]
                moved = _node_at((self.definitions.get(str(base.side), {}).get(str(base.card)) or {}).get("rules"),
                                 str(edge.get("provenance", {}).get("path", "")))
                if isinstance(moved, Mapping) and (moved.get("to") or {}).get("position") == "top":
                    t.provenance["toTop"] = name  # on top: the known order (`known_library_order`)
                    t.provenance["shuffled"] = zone == "lib"
            elif controller != owner:
                # another player's card under my control: a creature of mine of a stolen kind, as
                # the reader reads a creature whose owner does not control it
                if not _is_type(definition, "Creature"):
                    continue
                info = self.net.kinds.get((owner, name)) or {}
                stolen = register_kind(self.net, controller, f"stolen:{name}",
                                       power=info.get("power", _number(definition.get("power"))),
                                       toughness=info.get("toughness", _number(definition.get("toughness"))),
                                       keywords=info.get("keywords", _keywords(definition)), card=name)
                t.outputs += [(f"{'bf' if hasty else 'new'}:{controller}:{stolen}", const(1)),
                              (f"creatures:{controller}", const(1)), (f"perms:{controller}", const(1)),
                              *self.enters_signal(controller, _permanent_types(definition), stolen)]
            else:
                t.outputs += self.enter_arcs(owner, name, definition)
                if hasty:
                    t.outputs = [(f"bf:{owner}:{name}", w) if p == f"new:{owner}:{name}" else (p, w)
                                 for p, w in t.outputs]
                if zone == "lib":
                    self._found_tapped(t, edge, owner, name)
                self._leaves_later(t, edge, controller, name if controller == owner else f"stolen:{name}")
            t.provenance["picks"] = name
            out.append(t)
        if zone == "side" and out:
            return [*out, replace(base, provenance={**base.provenance, "picks": None})]  # "you may": it takes none
        if zone == "hand" and base.kind in {"cast", "trigger"} and self._may_choose_none(base, edge):
            # "you may put a land card from your hand onto the battlefield": the rest is done without one
            return [*out, replace(base, inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                                  outputs=list(base.outputs), resets=list(base.resets), transfers=list(base.transfers),
                                  provenance={**base.provenance, "picks": None})]
        if not out:
            self.net.unclassified[f"pick:{source}->{target}:noMatch"] += 1
            return [base]
        if zone == "gy" and base.kind == "trigger":
            self._no_card_picked(base, out, zone, owner)
        if zone != "lib" and _mentions_x(edge.get("quantity")):
            return self._x_picks(base, out, owner)
        if zone == "lib":
            # a library whose cards are not all known (the opponent's): a search may find one of the
            # unknown ones (to the hand: a card, no name); an empty library: it finds nothing, and
            # the costs are still paid
            named = tuple((1.0, f"lib:{owner}:{name}", False) for name in sorted(self.definitions.get(owner, {}))
                          if f"lib:{owner}:{name}" in self.net.places)
            if target == "hand":
                out.append(Transition(
                    f"{base.id}:unknown", base.kind, base.side, base.card, f"{base.label} -> an unknown card",
                    inputs=[*base.inputs, (f"lib:{owner}", const(1))], reads=list(base.reads),
                    guards=[*base.guards, Guard(f"lib:{owner}", ">=", Lin(1.0, named))], generic=base.generic,
                    outputs=[*base.outputs, (f"libOut:{owner}", const(1)), (f"hand:{owner}", const(1))],
                    max_fires=base.max_fires, provenance={**base.provenance, "picks": None}))
            out.append(Transition(
                f"{base.id}:nothing", base.kind, base.side, base.card, f"{base.label} -> nothing (an empty library)",
                inputs=list(base.inputs), reads=list(base.reads), guards=[*base.guards, Guard(f"lib:{owner}", "<=", const(0))],
                outputs=list(base.outputs), generic=base.generic, max_fires=base.max_fires,
                provenance={**base.provenance, "picks": None}))
        return out

    def _may_choose_none(self, base: Transition, edge: Mapping[str, Any]) -> bool:
        """The cards the move at `edge` takes are a choice of none or more ("you may")."""
        rules = (self.definitions.get(str(base.side), {}).get(str(base.card)) or {}).get("rules") or []
        path = str(edge.get("provenance", {}).get("path", ""))
        moved = _node_at(rules, path)
        chosen = (moved.get("cards") or {}).get("decisionId") if isinstance(moved, Mapping) else None
        choice = next((e for e in _walk_effects((_node_at(rules, path.split(".")[0]) or {}).get("effects"))
                       if chosen is not None and e.get("kind") == "chooseCards" and e.get("id") == chosen), None)
        return choice is not None and (choice.get("minimum") or {}) == {"kind": "integer", "value": 0}

    def _found_tapped(self, t: Transition, edge: Mapping[str, Any], side: str, name: str) -> None:
        """The card a search puts onto the battlefield tapped, unless the same rule untaps it on a count ("then if you
        control four or more lands, untap that land", Fabled Passage: read with the land there)."""
        path = str(edge.get("provenance", {}).get("path", ""))
        rules = next((c.get("rules") for q in (str(t.side), _other(str(t.side)))
                      if (c := self.definitions.get(q, {}).get(str(t.card))) is not None), None) or []
        moved = _node_at(rules, path)
        if not isinstance(moved, Mapping) or not (moved.get("to") or {}).get("tapped"):
            return
        found = (moved.get("cards") or {}).get("decisionId")
        untaps = next((e for e in _walk_effects((_node_at(rules, path.split(".")[0]) or {}).get("effects"))
                       if e.get("kind") == "conditionalEffect" and found is not None
                       and any(n.get("kind") == "untapPermanents" and (n.get("objects") or {}).get("decisionId") == found
                               for n in e.get("then") or [])), None)
        ready: list[tuple[str, Expr]] = []
        asleep: list[tuple[str, Expr]] = [(f"tapped:{side}:{name}", const(1))]
        if untaps is not None:
            # the lands after the move: those there before it, one fewer sacrificed to pay for it, the one found
            met = self._when(untaps.get("condition"), side)
            if isinstance(met, Least) and isinstance(met.b, Lin):
                ready = [(f"bf:{side}:{name}", met)]
                fewer = Lin(1.0 - met.b.const, tuple((-c, p, h) for c, p, h in met.b.terms), floor=0.0)
                asleep = [(f"tapped:{side}:{name}", Least(const(1), fewer))]
            else:
                self.net.unclassified["found:untaps"] += 1
        t.outputs = [(p, w) for p, w in t.outputs if p not in {f"bf:{side}:{name}", f"new:{side}:{name}"}] + ready + asleep

    def _leaves_later(self, t: Transition, edge: Mapping[str, Any], controller: str, kind: str) -> None:
        """The creature the move at `edge` puts onto the battlefield is exiled or sacrificed at a step to come
        (`_delayed_leave`): `t` owes it (`delayed_exile_moves`)."""
        definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
        leaves = _delayed_leave(definition, str(edge.get("provenance", {}).get("path", "")))
        if leaves is None:
            return
        if (controller, kind) not in self.net.kinds:
            self.net.unclassified["delayed:notACreature"] += 1
            return
        step, how = leaves
        t.outputs.append((self.net.place(f"delayed:{controller}:{kind}:{step}", "rule", controller), const(1)))
        self.delayed_exiles.add((controller, kind, step))
        self.delayed_how[(controller, kind, step)] = how

    def _no_card_picked(self, base: Transition, picked: list[Transition], zone: str, owner: str) -> None:
        """A trigger that picks a card from a graveyard, with no card there its filter accepts: it
        has no legal target, so it is removed as it would be put on the stack (CR 603.3d). An
        urgent move that takes only its `trig:` token while none of those cards is there; left
        pending, the token would let it fire on a card that reached the graveyard later."""
        trig = next((arc for arc in base.inputs if arc[0].startswith("trig:")), None)
        if trig is None or f"{base.id}:nothing" in self.net.transitions:
            return
        names = sorted({str(t.provenance["picks"]) for t in picked})
        self.net.add(Transition(
            f"{base.id}:nothing", base.kind, base.side, base.card, f"{base.label}: no card to pick, removed",
            inputs=[trig], guards=[Guard(f"{zone}:{owner}:{name}", "<=", const(0)) for name in names],
            urgent=True, provenance={**base.provenance, "picks": None, "noTarget": True}))

    def _x_picks(self, base: Transition, singles: list[Transition], owner: str) -> list[Transition]:
        """A spell that moves X chosen cards, X paid in its cost (CR 107.3, 601.2b): one cast
        per value of X and per multiset of X cards of the names its filter accepts (no more of a
        name than the deck has), each paying X for every {X} of its cost, its cards moved
        together. Bounded by `MAX_X_PICKS` cards and `MAX_X_VARIANTS` casts, the smaller X first."""
        from itertools import combinations_with_replacement

        side = str(base.side)
        definition = self.definitions.get(side, {}).get(str(base.card)) or {}
        per_x = str(definition.get("manaCost") or "").count("{X}")
        if not per_x:
            return singles
        owner_deck = Counter(str(card.get("name")) for card in self.decks.get(owner, []))
        out: list[Transition] = []
        for x in range(1, MAX_X_PICKS + 1):
            for chosen in combinations_with_replacement(singles, x):
                names = Counter(str(t.provenance["picks"]) for t in chosen)
                if any(count > max(1, owner_deck.get(name, 1)) for name, count in names.items()):
                    continue
                if len(out) >= MAX_X_VARIANTS:
                    return out
                taken: dict[str, float] = defaultdict(float)
                outputs = list(base.outputs)
                for t in chosen:
                    for place, weight in t.inputs[len(base.inputs):]:
                        taken[place] += weight.constant() or 1.0  # one card of a name, one of the zone's count
                    outputs += t.outputs[len(base.outputs):]
                generic = base.generic
                paid = float(per_x * x)
                if generic is None:
                    generic = (side, const(paid))
                elif isinstance(generic[1], Lin):
                    generic = (generic[0], Lin(generic[1].const + paid, generic[1].terms, generic[1].floor))
                label = "+".join(f"{name}" if count == 1 else f"{count}x{name}" for name, count in sorted(names.items()))
                out.append(Transition(
                    f"{base.id}:x{x}:{label}", base.kind, base.side, base.card, f"{base.label} (X={x}) -> {label}",
                    inputs=[*base.inputs, *((place, const(amount)) for place, amount in taken.items())],
                    reads=list(base.reads), guards=list(base.guards), outputs=outputs, generic=generic,
                    max_fires=base.max_fires, provenance={**base.provenance, "x": x, "picks": label}))
        return out

    def _moved_with_haste(self, base: Transition, edge: Mapping[str, Any]) -> bool:
        """The card the move at `edge` puts onto the battlefield gains haste from the same
        ability (`grantKeyword` haste on the move's binding): it may attack at once."""
        from .cast_profile import _walk

        path = str(edge.get("provenance", {}).get("path", ""))
        side = base.side or str(edge["from"]).split(":")[1]
        definition = self.definitions.get(side, {}).get(str(base.card)) or {}
        move = _node_at(definition.get("rules"), path)
        rule = _node_at(definition.get("rules"), path.split(".", 1)[0])
        bind = move.get("bind") if isinstance(move, Mapping) else None
        if not bind or not isinstance(rule, Mapping):
            return False
        return any(e.get("kind") == "grantKeyword" and e.get("keyword") == "haste"
                   and (e.get("object") or {}).get("binding") == bind for e in _walk(rule.get("effects")))

    def blank_moves(self) -> None:
        """Moves on a creature that lost its abilities by an attack trigger (`_blank_kind`) the
        game never offers: it is blank only in the attacking player's turn, past the declaration
        of attackers. Not attacking, when its controller defends (`mayAttack`); and a move made
        only as a sorcery (`window:sorcery:<side>`) by the other player (CR 307.1) does not take
        or read it. Run once the targets and fights are expanded."""
        timed = {(q, kind): info for (q, kind), info in self.net.kinds.items() if info.get("blank")}
        if not timed:
            return
        for t in list(self.net.transitions.values()):
            sorcery = f"window:sorcery:{t.side}"
            slow = any(p == sorcery for p, _ in t.reads) or any(g.place == sorcery and g.op == ">=" for g in t.guards)
            for place, _ in (*t.inputs, *t.reads, *t.outputs):
                parts = place.split(":", 2)
                info = timed.get((parts[1], parts[2])) if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES else None
                if info is None:
                    continue
                if parts[0] == "atk" and not info.get("mayAttack", True) or \
                        slow and info.get("turnOf") not in (None, t.side):
                    del self.net.transitions[t.id]
                    break

    def self_pumps(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> None:
        """A pump on the ability's own creature until end of turn (`+N/+M`, a minus included):
        its kind's `boostEot` and `toughEot`, in place of the side-wide `powerEot` the edge gave;
        counters it puts on itself: its kind's lasting `boost` and `tough`."""
        if (side, name) not in self.net.kinds:
            return
        for effect in rule.get("effects") or []:
            count = (effect.get("count") or {}) if isinstance(effect, Mapping) else {}
            count = count if isinstance(count, Mapping) else {}
            doubled = count.get("kind") == "counterCountOf" and count.get("counter") == "+1/+1" and \
                (count.get("object") or {}).get("kind") == "self"
            if isinstance(effect, Mapping) and effect.get("kind") == "putCounters" and \
                    (effect.get("permanent") or {}).get("kind") == "self" and \
                    effect.get("counter") == "+1/+1" and (count.get("kind") == "countEventsThisTurn" or doubled):
                # as many +1/+1 counters as something counts as it resolves
                self._scope = (side, name)
                try:
                    counted_now = tokens(self.net.place(f"ctr:{side}:{name}", "rule", side)) if doubled else self.quantity(count, side)
                finally:
                    self._scope = None
                t.outputs = [arc for arc in t.outputs if arc[0] != f"counters:{side}"]
                t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}
                t.outputs += [(f"boost:{side}:{name}", counted_now), (f"tough:{side}:{name}", counted_now),
                              (self.net.place(f"ctr:{side}:{name}", "rule", side), counted_now)]
                continue
            if isinstance(effect, Mapping) and effect.get("kind") == "putCounters" and \
                    (effect.get("permanent") or {}).get("kind") == "self" and \
                    effect.get("counter") in {"+1/+1", "-1/-1"} and count.get("kind") == "integer":
                # +1/+1 (or -1/-1) counters on itself: its kind's lasting bonus, in place of the
                # side's counter count (a derived kind reads it through its lineage)
                amount = _number(count.get("value")) * (1 if effect.get("counter") == "+1/+1" else -1)
                counted = next((arc for arc in t.outputs if arc[0] == f"counters:{side}"), None)
                if counted is not None:
                    t.outputs.remove(counted)
                t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}
                if amount < 0:
                    self.shrunk.add((side, name))  # -1/-1 counters on itself may leave it no toughness
                t.outputs += [(f"boost:{side}:{name}", carried_const(amount)),
                              (f"tough:{side}:{name}", carried_const(amount)),
                              *([(self.net.place(f"ctr:{side}:{name}", "rule", side), const(amount))] if amount > 0 else
                                [(self.net.place(f"mctr:{side}:{name}", "rule", side), const(-amount))])]
                continue
            if isinstance(effect, Mapping) and effect.get("kind") == "removeCounters" and \
                    (effect.get("permanent") or {}).get("kind") == "self" and effect.get("counter") in {"+1/+1", "-1/-1"}:
                # those it has, one or more at a time: its size grows back (or shrinks)
                off = _number(effect["count"].get("value") if isinstance(effect.get("count"), Mapping) else effect.get("count"))
                grows = effect["counter"] == "-1/-1"
                held = self.net.place(f"{'mctr' if grows else 'ctr'}:{side}:{name}", "rule", side)
                gone: Expr = Least(const(off), tokens(held))
                changed: Expr = gone if grows else Lin(0.0, ((-1.0, held, False),), floor=-off)
                t.inputs = [*(arc for arc in t.inputs if arc[0] != f"counters:{side}"), (held, gone)]
                t.outputs += [(f"boost:{side}:{name}", changed), (f"tough:{side}:{name}", changed)]
                t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}
                if not grows:
                    self.shrunk.add((side, name))
                continue
            if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
                    (effect.get("object") or {}).get("kind") != "self" or not effect.get("duration"):
                continue
            values = [effect.get(key) or {} for key in ("power", "toughness")]
            if any(value.get("kind") != "integer" for value in values):
                self.net.unclassified["selfPump:notConstant"] += 1
                continue
            amounts = [_number(value.get("value")) for value in values]
            side_wide = next((arc for arc in t.outputs if arc[0] == f"powerEot:{side}"), None)
            if side_wide is not None:
                t.outputs.remove(side_wide)
            t.outputs += [(f"boostEot:{side}:{name}", carried_const(amounts[0])),
                          (f"toughEot:{side}:{name}", carried_const(amounts[1]))]
            t.provenance = {**t.provenance, "selfPump": f"{side}:{name}"}

    def targeted_pumps(self) -> None:
        """"Target creature you control gets +X/+Y until end of turn" (a `modifyPowerToughness` on a
        `chosenTarget` among its controller's creatures): one move per creature kind of theirs and
        place the creature is in, the pump on that one creature (toughness included,
        `_pump_variants`: the kind's bonus when it is the kind's only creature, else its pumped
        kind), in place of the side-wide power the edge gave. A move that already put it on a kind
        (a keyword grant) is left as it is."""
        for t in list(self.net.transitions.values()):
            side = t.side
            if side is None or t.provenance.get("grant") or t.provenance.get("selfPump"):
                continue
            wide = [(p, w) for p, w in t.outputs if p == f"powerEot:{side}" and w.constant() is not None]
            if len(wide) != 1:
                continue
            rules = (self.definitions.get(side, {}).get(str(t.card)) or {}).get("rules") or []
            rule = _node_at(rules, str(t.provenance.get("path") or ""))
            found = [rule] if isinstance(rule, Mapping) and "effects" in rule else \
                [r for r in rules if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] if t.kind == "cast" else []
            pump: tuple[float, float] | None = None
            for r in found:
                decisions = {str(d.get("id")): d for d in ((r.get("declaration") or {}).get("decisions") or [])
                             if isinstance(d, Mapping)}
                for e in r.get("effects") or []:
                    target = (e.get("object") or {}) if isinstance(e, Mapping) else {}
                    if e.get("kind") != "modifyPowerToughness" or not e.get("duration") or \
                            target.get("kind") != "chosenTarget":
                        continue
                    decision = decisions.get(str(target.get("id"))) or {}
                    controller = ((decision.get("candidates") or {}).get("controller") or {})
                    values = [e.get(key) or {} for key in ("power", "toughness")]
                    if controller.get("kind") == "controllerOf" and \
                            (controller.get("object") or {}).get("kind") == "self" and \
                            all(v.get("kind") == "integer" for v in values):
                        pump = (_number(values[0].get("value")), _number(values[1].get("value")))
            if pump is None or wide[0][1].constant() != pump[0]:
                continue
            kinds = [kind for (q, kind), info in sorted(self.net.kinds.items())
                     if q == side and kind not in UNKNOWN_KINDS and not kind.startswith("token:")]
            if not kinds:
                continue
            del self.net.transitions[t.id]
            kept = [arc for arc in t.outputs if arc is not wide[0] and arc != wide[0]]
            for kind in kinds:
                for variant in self._pump_variants(
                        t, side, kind, self.net.kinds[(side, kind)], pump, kept, (f"{t.id}@pump:{kind}", ""),
                        {**t.provenance, "target": kind, "pumped": kind}):
                    # its resets and transfers kept (`_pump_variants` makes a target's variant)
                    self.net.add(replace(variant, resets=list(t.resets), transfers=list(t.transfers)))

    def self_pumps_shared(self) -> None:
        """A creature's pump or counters on itself (`self_pumps`) go on its kind, whose bonus places
        are one creature's bonus (the kind's creatures share one power): with N creatures of the
        kind on the battlefield, one creature's +X is +X/N on each (the kind's average, as an
        observation reads it). One move per count, up to `SELF_PUMP_COPIES` and more."""
        families = ("boostEot", "toughEot", "boost", "tough")
        for t in list(self.net.transitions.values()):
            holder = t.provenance.get("selfPump")
            if not holder:
                continue
            side, name = str(holder).split(":", 1)
            # the kind the bonus goes on: the creature's own, or the kind a keyword it gains moves
            # it to (a derived kind)
            name = next((place.split(":", 2)[2] for place, _ in t.outputs
                         if place.split(":", 1)[0] in families and place.count(":") >= 2
                         and place.split(":", 2)[1] == side), name)
            own = {f"{zone}:{side}:{name}" for zone in families}
            zones = [f"{zone}:{side}:{name}" for zone in (*BATTLEFIELD_ZONES, "struck", "done")
                     if f"{zone}:{side}:{name}" in self.net.places]
            if not zones:
                continue
            first, rest = zones[0], tuple((-1.0, z, False) for z in zones[1:])
            joins = any(place.split(":", 1)[0] in BATTLEFIELD_ZONES and place.split(":", 2)[1:] == [side, name]
                        for place, _ in t.outputs) and \
                not any(place.split(":", 1)[0] in BATTLEFIELD_ZONES and place.split(":", 2)[1:] == [side, name]
                        for place, _ in t.inputs)
            if joins:
                # it joins N creatures of the kind: each bonus place, their average, becomes
                # (N * b + its own) / (N + 1), its own the pump (none on the other places)
                given = {p: (w.constant() or 0.0) for p, w in t.outputs if p in own}
                kept = [arc for arc in t.outputs if arc[0] not in own]
                t.guards = [*t.guards, Guard(first, "<=", Lin(0.0, rest, floor=-1e9))]  # the first of its kind
                for n in range(1, SELF_PUMP_COPIES):
                    last = n == SELF_PUMP_COPIES - 1
                    shared = [(p, Lin(given.get(p, 0.0) / (n + 1), ((-1.0 / (n + 1), p, False),), floor=-1e9))
                              for p in sorted(own) if p in self.net.places or p in given]
                    self.net.add(replace(
                        t, id=f"{t.id}@joins{n}", label=f"{t.label} (joining {n} of its kind)",
                        inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets),
                        transfers=list(t.transfers), outputs=[*kept, *shared],
                        guards=[*t.guards[:-1], Guard(first, ">=", Lin(float(n), rest, floor=-1e9)),
                                *([] if last else [Guard(first, "<=", Lin(float(n), rest, floor=-1e9))])],
                        provenance={**t.provenance, "joins": n}))
                continue
            t.guards = [*t.guards, Guard(first, "<=", Lin(1.0, rest, floor=-1e9))]  # alone (or gone)
            for n in range(2, SELF_PUMP_COPIES + 1):
                self.net.add(replace(
                    t, id=f"{t.id}@copies{n}", label=f"{t.label} ({n} of its kind)",
                    inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards[:-1], Guard(first, ">=", Lin(float(n), rest, floor=-1e9)),
                            *([] if n == SELF_PUMP_COPIES else [Guard(first, "<=", Lin(float(n), rest, floor=-1e9))])],
                    outputs=[(p, carried_const((w.constant() or 0.0) / n)) if p in own and w.constant() is not None
                             else (p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "copies": n}))
