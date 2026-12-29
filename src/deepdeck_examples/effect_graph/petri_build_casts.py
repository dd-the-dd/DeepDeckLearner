"""Net builder, layer 9: casts and land plays.

Owns one transition per way to cast a card (its faces, an adventure, from the graveyard, its
modes, X, kicker, a copy) and per land play.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from itertools import combinations, combinations_with_replacement
from typing import Any

from .game_pieces import in_order
from .graph import other
from .numbers import OPEN, WRITTEN, compared
from .petri_build_attachments import AttachmentsBuilder
from .petri_build_statics import _conjuncts
from .petri_ir import (
    GIVEN,
    GRAVEYARD_CASTS,
    WAS_CAST,
    X_DECISION,
    _cascade,
    _controller_of_self,
    _counter_lock,
    _entry_discard,
    _event_cost,
    _exiled_to_play,
    _gives_free_casts,
    _is_type,
    _keyword_abilities,
    _keywords,
    _kicker,
    _mana_value,
    _mentions_x,
    _modal_effects,
    _number,
    _of_opponent,
    _selection_mode,
    _sends_itself,
    _spell_x,
    _split_faces,
    _toughness,
    _walk_effects,
    _x_counters,
    _x_entering,
    _x_in_costs,
)
from .petri_kinds import UNKNOWN_KINDS, _present
from .petri_net import (
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    Unless,
    _bind_arcs,
    _bind_expr,
    const,
    tokens,
)
from .petri_turn import life_payable
from .petri_zones import (
    IDLE_ZONES,
    PRIORITY_MOVES,
    RETURNING,
    instant_window,
    phase_place,
    sorcery_window,
)

EXILING = "~exiling:"
SACRIFICING = "~sacrificing:"
"""In a cast's name: the card of my hand its alternative cost exiles."""

ON_STACK = frozenset({"spells", "stackItems"})
"""Targets that are on the stack: a position of the net has none there."""
HELPFUL_EFFECTS = frozenset({"grantKeyword", "modifyPowerToughness", "putCounters", "untapPermanent"})
"""Effects on each permanent of a chosen player that help that player (a mode aimed at me)."""


def _mode_player(rules: Sequence[Mapping[str, Any]], mode: str) -> str | None:
    """The player a mode of a modal spell is aimed at when the mode chooses a target player whose
    permanents its effects reach (`eachPermanent` of that `chosenTarget`, a "possessor" target):
    the opponent when only an opponent may be chosen, or when the effect harms them (damage, a
    destruction); me for a grant, a pump, +1/+1 counters, an untap (the walker puts those on the
    caster's own permanents). None when the mode chooses no such player."""
    for rule in rules:
        for choice in (rule.get("declaration") or {}).get("decisions") or []:
            candidates = choice.get("candidates") if isinstance(choice, Mapping) else None
            if not isinstance(candidates, Mapping) or candidates.get("kind") != "players" or \
                    (choice.get("condition") or {}).get("value") != mode:
                continue
            if (candidates.get("where") or {}).get("kind") == "isOpponentOf":
                return "opponent"
            for effect in _walk_effects(rule.get("effects")):
                for key in ("object", "recipient", "permanent", "permanents"):
                    reached = effect.get(key)
                    player = reached.get("player") if isinstance(reached, Mapping) else None
                    if not isinstance(player, Mapping) or player.get("kind") != "chosenTarget" or \
                            player.get("id") != choice.get("id"):
                        continue
                    helps = effect.get("kind") in HELPFUL_EFFECTS and effect.get("counter") != "-1/-1" and \
                        all(_number((effect.get(k) or {}).get("value")) >= 0 for k in ("power", "toughness"))
                    return "me" if helps else "opponent"
    return None


def _mode_choice(rules: Sequence[Mapping[str, Any]]) -> tuple[str, list[str], int, int] | None:
    """A spell whose caster chooses one or more of its modes (a `chooseModes` of a maximum above
    1, its effects conditioned on the choice): the decision's id, its modes, and the fewest and
    most modes chosen (the most no more than the modes, none repeated), else None."""
    for rule in rules:
        if rule.get("kind") != "spellAbility":
            continue
        for decision in (rule.get("declaration") or {}).get("decisions") or []:
            if not isinstance(decision, Mapping) or decision.get("kind") != "chooseModes":
                continue
            maximum, minimum = decision.get("maximum"), decision.get("minimum")
            if isinstance(maximum, Mapping) and maximum.get("kind") == "conditionalValue":
                # "choose one; both instead if you control a commander": the net does not read the
                # condition, so the caster chooses the fewer of the two
                fewer, more = sorted(_number((maximum.get(k) or {}).get("value")) for k in ("ifTrue", "ifFalse"))
                options = [str(o) for o in decision.get("options") or []]
                if more > 1 and len(options) > 1 and fewer >= 1:
                    return str(decision.get("id")), options, 1, min(int(fewer), len(options))
            top = _number(maximum.get("value")) if isinstance(maximum, Mapping) else _number(maximum)
            low = _number(minimum.get("value")) if isinstance(minimum, Mapping) else _number(minimum)
            options = [str(o) for o in decision.get("options") or []]
            if top > 1 and len(options) > 1:
                return str(decision.get("id")), options, max(1, int(low)), min(int(top), len(options))
    return None


def _sacrificed_creature(definition: Mapping[str, Any]) -> tuple[Any, bool] | None:
    """A spell that sacrifices a permanent of its controller's as an additional cost, or one of
    its controller's creatures as an effect: (the filter, whether the source is excluded), or None."""
    from .walker import _types_in

    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        declaration = rule.get("declaration") or {}
        decisions = {str(d.get("id")): d for d in declaration.get("decisions") or [] if isinstance(d, Mapping)}
        for cost in declaration.get("additionalCosts") or []:
            chosen = cost.get("permanent") or {} if isinstance(cost, Mapping) else {}
            if isinstance(cost, Mapping) and cost.get("kind") == "sacrificePermanent" and chosen.get("kind") == "chosenObject":
                candidates = (decisions.get(str(chosen.get("id"))) or {}).get("candidates") or {}
                return candidates.get("where"), bool(candidates.get("excludeSource"))
        for effect in rule.get("effects") or []:
            player = (effect.get("player") or {}) if isinstance(effect, Mapping) else {}
            if isinstance(effect, Mapping) and effect.get("kind") == "sacrificePermanents" \
                    and player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self" \
                    and "Creature" in _types_in(effect.get("where")) \
                    and (effect.get("count") or {}).get("value", 1) == 1:
                return effect.get("where"), False
    return None


def _copies_only(weight: Expr, players: Iterable[str]) -> Expr | None:
    """What a storm spell's copies alone make of its effect `weight`: once per spell cast before it this turn.
    None when it cannot be written as a weight. A mill reads what the spell itself leaves in the library; a
    prevention takes its amount off each copy's damage (CR 615.7), so one worth the whole damage stops them all."""
    value = weight.constant()
    if value is not None:
        return Lin(0.0, tuple((value, f"storm:{side}", False) for side in players))
    if isinstance(weight, Least) and (each := weight.a.constant()) is not None and isinstance(weight.b, Lin):
        return Least(Lin(0.0, tuple((each, f"storm:{side}", False) for side in players)),
                     replace(weight.b, const=weight.b.const - each))
    if isinstance(weight, Lin) and weight.floor == 0 and all(c < 0 and not harmful and -c >= weight.const
                                                             for c, _, harmful in weight.terms):
        out: Expr = Lin(0.0, tuple((weight.const, f"storm:{side}", False) for side in players))
        for _, place, _ in weight.terms:
            out = Unless(place, out)
        return out
    return None


def _both(own: Expr, copies: Expr) -> Expr | None:
    """The sum of a storm spell's own weight and its copies' (`_copies_only` of it), None when it is no weight."""
    value = own.constant()
    if value is not None and isinstance(copies, Lin) and copies.floor <= 0:
        return replace(copies, const=copies.const + value)
    if isinstance(own, Least) and isinstance(copies, Least) and (each := own.a.constant()) is not None \
            and isinstance(copies.a, Lin):
        return Least(replace(copies.a, const=copies.a.const + each), own.b)
    return None


def _must_target(rules: Sequence[Mapping[str, Any]]) -> set[str]:
    """What the targets a spell cannot be cast without are ("spells", "stackItems", "permanents", ...):
    each `chooseTargets` of its declaration of one target or more, with no condition of its own."""
    return {str((d.get("candidates") or {}).get("kind")) for r in rules
            for d in (r.get("declaration") or {}).get("decisions") or []
            if isinstance(d, Mapping) and d.get("kind") == "chooseTargets" and not d.get("condition")
            and _number(d.get("minimum", 1)) >= 1}


def _with_bound(quantity: Any, bound: Mapping[str, Any]) -> Any:
    """A quantity with what the effects before it named ("where X is ...") in place of the names."""
    if isinstance(quantity, Mapping):
        if quantity.get("kind") == "boundValue" and str(quantity.get("id")) in bound:
            return _with_bound(bound[str(quantity.get("id"))], {})
        return {k: _with_bound(v, bound) for k, v in quantity.items()}
    return [_with_bound(v, bound) for v in quantity] if isinstance(quantity, list) else quantity


def _as_cast(condition: Mapping[str, Any], kicked: bool) -> bool | None:
    """Whether a condition on how the spell was cast holds: an optional cost only on the cast that paid it, a mode
    chosen once. None for any other condition."""
    kind, selection = condition.get("kind"), condition.get("selection") or {}
    if kind == "castChoiceMade" or selection.get("decisionId") == "additionalCostMode":
        return kicked
    if kind in {"selectionContains", "selectionCountAtLeast"} and selection.get("decisionId") == "chosenModes":
        least = (condition.get("minimum") or {}).get("value", 1)
        return isinstance(least, int) and least <= 1
    return None


def _entry_copy(definition: Mapping[str, Any]) -> Any:
    """The filter of the creature a permanent may enter as a copy of: a replacement of its own
    entering that copies a chosen permanent. None otherwise."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "replacementEffect" or \
                (rule.get("event") or {}).get("kind") != "wouldEnterBattlefield" or \
                ((rule.get("event") or {}).get("object") or {}).get("kind") != "self":
            continue
        for replacement in rule.get("replacement") or []:
            if not isinstance(replacement, Mapping) or replacement.get("kind") != "copyEnteringPermanent":
                continue
            decision = next((d for d in rule.get("decisions") or [] if isinstance(d, Mapping)
                             and d.get("id") == replacement.get("decisionId")), None)
            if decision is not None and decision.get("kind") == "chooseBattlefieldPermanent":
                return decision.get("where") or {"kind": "cardTypeContains", "value": "Creature"}
    return None


def _entry_copy_unread(definition: Mapping[str, Any]) -> list[str]:
    """What `copy_variants` leaves aside of a permanent that enters as a copy: the creatures of the other players, and
    what the copy has besides ("except it's an artifact in addition to its other types")."""
    rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping) and r.get("kind") == "replacementEffect"]
    copies = [(r, e) for r in rules for e in r.get("replacement") or [] if isinstance(e, Mapping) and e.get("kind") == "copyEnteringPermanent"]
    return [*(["theirs"] if any(not d.get("controlledByEnteringController") for r, _ in copies for d in r.get("decisions") or []) else []),
            *(["except"] if any(e.get("except") or e.get("grantKeywords") for _, e in copies) else [])]


def _toughness_printed(definition: Mapping[str, Any]) -> float:
    toughness = str(definition.get("toughness", ""))
    return float(toughness) if toughness.lstrip("-").isdigit() else _toughness(definition)

PLAYED_FROM = {"hand": "", "gy": "@gy", "playable": "@exiled"}
"""What the name of a land play says of the zone it comes from."""


class CastsBuilder(AttachmentsBuilder):
    _cost_sacrifice: tuple[Any] | None = None
    """The filter of the creature the graveyard cast being built sacrifices, when its cost does."""
    _entry_paid: str | None = None
    """The card the cast being built discards as its permanent enters (`entry_discard_casts`), "" for none; None outside it."""

    """Casts and land plays."""

    def casts(self) -> None:
        from .cast_profile import cast_profile

        for side in ("me", "opponent"):
            for name, definition in sorted(self.definitions[side].items()):
                if name in self.pieces[side] or name in self.faces[side]:
                    continue  # a predefined token is made, never cast; a face is cast as its card
                if _split_faces(definition):
                    continue  # played by its faces
                if _is_type(definition, "Land"):
                    self.land_play(side, name, definition)
                    continue
                if not definition.get("manaCost") and not definition.get("rules"):
                    continue
                profile = cast_profile(definition)
                variants: list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]], Any]] = []
                window = instant_window(side) if profile["timing"] == "instant" else sorcery_window(side)
                payable = bool(definition.get("manaCost")) or any(f.get("manaCost") for f in definition.get("faces") or [])
                if payable:  # a card with no mana cost cannot be cast for it (CR 118.6): for free, or for another cost
                    variants.append(("", [(window, const(1))], [], definition.get("manaCost")))
                self.suspend(side, name, definition, window)
                if payable and profile["timing"] != "instant":
                    for source, place in self.flash.get(side, []):
                        if self._matches(definition, source):
                            variants.append(("@flash", [(instant_window(side), const(1)), (place, const(1))], [],
                                             definition.get("manaCost")))
                            break
                variants += self._free_casts(side, definition, window)
                for alt_index, alt in enumerate(profile.get("alternativeCosts") or []):
                    extra: list[tuple[str, Expr]] = []
                    if alt.get("exileFromHand"):
                        extra += [(f"hand:{side}", const(1))]
                    mana = alt.get("mana") or {}
                    cost = "".join(f"{{{c}}}" * n for c, n in (mana.get("pips") or {}).items())
                    cost += f"{{{mana.get('generic')}}}" if mana.get("generic") else ""
                    if alt.get("life"):
                        extra += [("life", const(alt["life"]))]
                    # my hand is known: one cast per card that may pay, so the plan knows which one it keeps
                    paying = [c for c, d in sorted(self.definitions[side].items())
                              if c not in self.pieces[side] and c not in self.faces[side]
                              and self._matches(d, alt["exileFromHand"])] if side == "me" and alt.get("exileFromHand") else [None]
                    asked = _event_cost(alt.get("when"), other(side))
                    when = [(self.net.place(asked[0], "counter", other(side), conserved=False), const(asked[1]))] if asked else []
                    ways: list[Any] = [(f"@alt{alt_index}" + (f"{EXILING}{c}" if c else ""), [(window, const(1)), *when],
                             [*extra, *([(f"hand:{side}:{c}", const(1))] if c else [])], cost or "{0}") for c in paying]
                    if alt.get("returnLand"):
                        ways = self._returning(side, alt["returnLand"], ways)
                    if alt.get("sacrifice"):
                        given = alt["sacrifice"]
                        if any(self._matches(d, given["where"]) for d in self.definitions[side].values() if _is_type(d, "Land")):
                            ways = self._sacrificing(side, given["where"], given["count"], ways)
                        elif given["count"] == 1:
                            self._cost_sacrifice = (given["where"],)
                            try:
                                for way in ways:
                                    self.cast(side, name, definition, *way)
                            finally:
                                self._cost_sacrifice = None
                            continue
                        else:
                            self.net.unclassified["alternativeCost:sacrifices"] += 1
                            continue
                    if isinstance(alt.get("when"), Mapping) and not asked:
                        self.free_when.append((side, name, f"cast:{side}:{name}@alt{alt_index}", alt["when"]))
                    variants += ways
                kicker = _kicker(definition)
                for suffix, reads, extra, mana_cost in variants:
                    self.cast(side, name, definition, suffix, reads, extra, mana_cost)
                    if kicker is not None and suffix in {"", "@flash"}:
                        # its kicker paid too: its mana with the spell's, the permanent it
                        # sacrifices (`cast`), the kicked branch of its effects (CR 702.33d)
                        self.cast(side, name, definition, f"{suffix}@kicked", reads, extra,
                                  f"{mana_cost or ''}{kicker[0]}", kicker=kicker)
                for ability in _keyword_abilities(definition):
                    kind = str(ability.get("kind"))
                    if kind in GRAVEYARD_CASTS:
                        self.graveyard_cast(side, name, definition, kind, ability, window)
            for adventure, card in sorted(self.adventures[side].items()):
                self.adventure_casts(side, adventure, card)
            for face, card in sorted(self.faces[side].items()):
                if face not in self.adventures[side]:
                    self.face_play(side, face, card)

    def _sacrificing(self, side: str, where: Any, count: int, ways: list[Any]) -> list[Any]:
        """The casts that sacrifice `count` lands (Fireblast: two Mountains): one per set of lands the filter accepts,
        untapped or tapped, the tapped ones first of two sets that differ by nothing else."""
        lands = [f"{zone}:{side}:{c}" for c, d in sorted(self.definitions[side].items()) if _is_type(d, "Land") and self._matches(d, where)
                 for zone in ("tapped", "bf")]
        return [(f"{suffix}{SACRIFICING}{'+'.join(p.split(':', 2)[2] + ('' if p.startswith('bf:') else '@tapped') for p in chosen)}", reads,
                 [*extra, *((p, const(1)) for p in chosen), (f"lands:{side}", const(count)), (f"perms:{side}", const(count))], cost)
                for suffix, reads, extra, cost in ways for chosen in combinations_with_replacement(lands, count)]

    def free_cost_gates(self) -> None:
        """An alternative cost with a condition ("if it's not your turn", "if you control a Swamp", "if this is the first spell
        you've cast this game") is only there while it holds. Run once every kind is registered. A condition the net does not
        read is counted, and left open."""
        for side, name, prefix, condition in self.free_when:
            guards: list[Guard] = []
            for part in _conjuncts(condition):
                if part.get("kind") == "spellCastOrdinal" and part.get("period") == "game":
                    cast_before = self.count_casts(side, "game", None)
                    guards.append(Guard(cast_before, "<=", const(_number(part.get("ordinal")) - 1)))
                    continue
                if part.get("kind") == "playerQuantifier" and part.get("quantifier") == "some" and \
                        (part.get("players") or {}).get("kind") == "opponentsOf":
                    part = _of_opponent(part.get("condition") or {})
                guard = self._activation_gate(side, name, -1, part)
                read = ([guard], []) if guard is not None else self.condition_read(part, side, name, -1)
                if read is None:
                    self.net.unclassified[f"alternativeCost:{part.get('kind')}"] += 1
                else:
                    guards += read[0]
            for t in self.net.transitions.values():
                if t.kind == "cast" and t.id.startswith(prefix):
                    t.guards.extend(guards)
        for place, (side, _, names) in self.net.cast_counts.items():
            for t in self.net.transitions.values():
                if t.kind == "cast" and t.side == side and (names is None or str(t.card) in names):
                    t.outputs.append((place, const(1)))

    def _returning(self, side: str, where: Any, ways: list[Any]) -> list[Any]:
        """The casts that return a permanent of `side`'s to its hand (Daze: an Island): one per land the filter
        accepts, untapped or tapped, which leaves play for the hand (`cast` puts it there). As they were for an
        opponent of whom no such land is known."""
        lands = [c for c, d in sorted(self.definitions[side].items()) if _is_type(d, "Land") and self._matches(d, where)]
        if not lands and side != "me":
            return ways
        return [(f"{suffix}{RETURNING}{land}" + ("" if zone == "bf" else f"@{zone}"), reads,
                 [*extra, (f"{zone}:{side}:{land}", const(1)), (f"lands:{side}", const(1)), (f"perms:{side}", const(1))], cost)
                for suffix, reads, extra, cost in ways for land in lands for zone in ("bf", "tapped")]

    def _free_casts(self, side: str, definition: Mapping[str, Any], window: str) -> list[
            tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]], Any]]:
        """The casts a permanent in play gives for no mana ("you may cast spells from your hand
        without paying their mana costs", Omniscience; Aluren, for both players and as though they
        had flash): one per such card, read on the battlefield. Not a spell with {X}: its X would be 0."""
        if "{X}" in str(definition.get("manaCost") or ""):
            return []
        out: dict[str, tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]], Any]] = {}
        for owner, source, rule in self.statics:
            for modifier in rule.get("modifiers") or []:
                if not isinstance(modifier, Mapping) or not _gives_free_casts(modifier) or rule.get("condition"):
                    continue
                everyone = (modifier.get("players") or {}).get("kind") == "eachPlayer"
                if (owner != side and not everyone) or not self._matches(definition, modifier.get("where")):
                    continue
                when = instant_window(side) if modifier.get("asThoughFlash") else window
                whose = source if owner == side else f"{source} ({owner})"
                out[whose] = (f"@free:{whose}", [(when, const(1)), (f"bf:{owner}:{source}", const(1))], [], "{0}")
        return list(out.values())

    def given_casts(self) -> None:
        """The cards an effect gives to cast without paying ("cascade", "you may play the exiled card", a copy of an
        imprinted card): `giveReq:` asks for one. Which card it is comes from the exile it is held in, or from chance
        (the first card of the library the filter accepts, one at random of the graveyard), as a draw does. The card
        waits (`given:side:card`, `copied:` for a copy) until it is cast or left, before anyone does anything else."""
        waits: list[str] = []
        for side in self.net.players:
            timed = {c: "givenReady" if _is_type(self.definitions[side][c], "Creature") else "given" for q, c in self.suspended if q == side}
            for zone, after in sorted({(g.zone, "nowhere" if g.copy else g.after) for q, _, g in self.gives.values() if q == side} |
                                      {(zone, "graveyard") for zone in timed.values()}):
                self.net.place(f"{zone}:{side}", "rule", side)
                waits.append(f"{zone}:{side}")
                names = {c for request, (q, _, g) in self.gives.items() if q == side and g.zone == zone for c in self._given_by(request)}
                built = set(self.net.transitions)
                for card in sorted(names | {c for c, to in timed.items() if to == zone}):
                    self.net.place(f"{zone}:{side}:{card}", "rule", side)
                    self.cast(side, card, self.definitions[side][card], f"@{zone}", [],
                              [] if zone == "copied" else [(f"exile:{side}", const(1))], "{0}", zone=zone, after=after)
                    kicker = _kicker(self.definitions[side][card])
                    if kicker is not None:  # its additional costs may still be paid (CR 601.2f-h)
                        self.cast(side, card, self.definitions[side][card], f"@{zone}@kicked", [],
                                  [] if zone == "copied" else [(f"exile:{side}", const(1))], kicker[0] or "{0}",
                                  zone=zone, after=after, kicker=kicker)
                for t in self.net.transitions.values() if zone == "givenReady" else ():
                    if t.id not in built:  # haste until its controller loses it: ready from now on, as if it had been there
                        t.outputs = [(f"bf:{p[4:]}" if p.startswith(f"new:{side}:") else p, w) for p, w in t.outputs]
            for card, zone in sorted(timed.items()):
                due = self.net.place(f"suspendDue:{side}:{card}", "rule", side)
                waits.append(due)
                self.net.add(Transition(
                    f"give:suspend:{side}:{card}", "clear", side, card, f"{card} has no time counter left", urgent=True,
                    inputs=[(due, const(1))], outputs=[(f"{zone}:{side}", const(1)), (f"{zone}:{side}:{card}", const(1))],
                    guards=[Guard(f"{z}:{side}", "<=", const(0), ORDER) for z in sorted(set(timed.values()))],
                    provenance={"card": card, "suspended": True}))
        for request, (side, name, give) in sorted(self.gives.items()):
            if give.source == "search":
                continue  # the move that searches takes the card (`_expand_picked`)
            waits.append(request)
            zone = give.zone
            prov = {"card": name, "gives": request, "rest": give.rest, "source": give.source}
            wait = [Guard(f"{zone}:{side}", "<=", const(0), ORDER)]
            origins = []
            for card in self._given_by(request):
                out: list[tuple[str, Expr]] = [(f"{zone}:{side}", const(1)), (f"{zone}:{side}:{card}", const(1))]
                origin = {"held": f"held:{side}:{name}:{side}:{card}", "until": f"lib:{side}:{card}",
                          "random": f"gy:{side}:{card}"}[give.source]
                if give.source != "held" and origin not in self.net.places:
                    continue
                origins.append(self.net.place(origin, "rule", side))
                if give.source == "held":
                    self.net.add(Transition(
                        f"give:{request[8:]}:{card}", "clear", side, name, f"{name} gives {card} to cast", urgent=True,
                        inputs=[(request, const(1)), *([] if give.copy else [(origin, const(1))])],
                        reads=[(origin, const(1))] if give.copy else [], outputs=out, guards=list(wait), provenance={**prov, "given": card}))
                    continue
                whole = f"{origin.split(':', 1)[0]}:{side}"
                self.net.add(Transition(
                    f"give:{request[8:]}:{card}", "draw", side, card, f"{name} finds {card}",
                    inputs=[(request, const(1)), (whole, const(1)), (origin, const(1))], guards=list(wait),
                    outputs=[(f"exile:{side}", const(1)), *([(f"libOut:{side}", const(1))] if give.source == "until" else []), *out],
                    provenance={**prov, "given": card}))
            self.net.add(Transition(
                f"give:{request[8:]}:none", "clear", side, name, f"{name} finds no card", urgent=True, inputs=[(request, tokens(request))],
                guards=[Guard(request, ">=", const(1)), *(Guard(p, "<=", const(0)) for p in origins)], provenance=dict(prov)))
        for place in [p for p in self.net.places if p.startswith(GIVEN) and p.count(":") >= 2]:
            zone, side, card = place.split(":", 2)
            kept = zone == "givenKept"
            self.net.add(Transition(
                f"leave:{place}", "trigger", side, card, f"{card} is not cast",
                inputs=[(place, const(1)), (f"{zone}:{side}", const(1)), *([(f"exile:{side}", const(1))] if kept else [])],
                outputs=[(f"hand:{side}", const(1)), (f"hand:{side}:{card}", const(1))] if kept else [],
                provenance={"card": card, "declined": True}))
        self.given_waits = [Guard(p, "<=", const(0), ORDER) for p in waits]

    def suspend(self, side: str, name: str, definition: Mapping[str, Any], window: str) -> None:
        """Suspend (CR 702.62): whenever its owner could begin to cast the card from hand, they may pay its cost and exile
        it with N time counters (`suspended:side:card:n`, the cards that have n left), a special action: nobody answers
        it. One counter goes at each of their upkeeps (`time_counters`); with the last, the card is cast without paying
        for it, or stays in exile (`given_casts`)."""
        for index, rule in enumerate(definition.get("rules") or []):
            ability = rule.get("ability") if isinstance(rule, Mapping) and rule.get("kind") == "keywordAbility" else None
            if not isinstance(ability, Mapping) or ability.get("kind") != "suspend":
                continue
            cost, counters = ability.get("cost") or {}, ability.get("timeCounters")
            if cost.get("kind") != "payMana" or "{X}" in str(cost.get("manaCost")) or not isinstance(counters, int) or counters < 1 \
                    or (side, name) in self.suspended:
                self.net.unclassified["keyword:suspend"] += 1
                continue
            self.suspended[side, name] = counters
            left = [self.net.place(f"suspended:{side}:{name}:{n}", "rule", side) for n in range(1, counters + 1)]
            mana, generic = self.mana_cost_arcs(side, cost.get("manaCost"))
            self.net.add(Transition(
                f"suspend:{side}:{name}", "activate", side, name, f"{side} suspends {name}",
                inputs=[(f"hand:{side}", const(1)), (f"hand:{side}:{name}", const(1)), *mana], reads=[(window, const(1))],
                outputs=[(self.net.place(f"exile:{side}", "zone", side), const(1)), (left[-1], const(1))], generic=generic,
                guards=[Guard(p, "<=", const(0), "prohibition") for p in self.prohibited.get(f"cast:{side}", [])],
                provenance={"card": name, "ability": index, "special": True}))

    def time_counters(self) -> None:
        """Each suspended card loses a time counter as its owner's upkeep begins. Run once the passes are built."""
        for (side, card), counters in sorted(self.suspended.items()):
            places = [f"suspendDue:{side}:{card}", *(f"suspended:{side}:{card}:{n}" for n in range(1, counters + 1))]
            for t in self.net.transitions.values():
                if t.kind == "pass" and any(p == phase_place(side, "upkeep") for p, _ in t.outputs):
                    t.transfers += [(places[n], places[n - 1]) for n in range(1, counters + 1)]

    def play_exiled(self) -> None:
        """Cards exiled that their owner may play from there (`_exiled_to_play`: "exile the top two cards of your library, until
        the end of your next turn you may play those cards"): not in hand, they are played at their cost and their timing
        from exile (`playable:side:card`), or stay there once the turn is over (`pass_transition`; `playableNext:` those that
        have one more turn). The cards of the top are named by chance, as draws are, but are no draws."""
        from .cast_profile import cast_profile

        for side in self.net.players:
            rules = [r for d in self.definitions[side].values() for r in d.get("rules") or []]
            if not any(_exiled_to_play(r) is not None for r in rules):
                continue
            built = set(self.net.transitions)
            cards = [c for c, d in sorted(self.definitions[side].items()) if c not in self.pieces[side]
                     and c not in self.faces[side] and c not in self.borrowed[side] and not _split_faces(d)]
            for card in cards:
                definition = self.definitions[side][card]
                self.net.place(f"playable:{side}:{card}", "rule", side)
                self.net.place(f"playableNext:{side}:{card}", "rule", side)
                if _is_type(definition, "Land"):
                    self.land_play(side, card, definition, zone="playable")
                elif definition.get("manaCost"):
                    window = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
                    self.cast(side, card, definition, "@exiled", [(window, const(1))], [], definition["manaCost"], zone="playable")
            for t in self.net.transitions.values():
                if t.id not in built:  # exile counts them
                    t.inputs = [(f"exile:{side}" if p == f"playable:{side}" else p, w) for p, w in t.inputs]
            for when in ("now", "next"):
                kept = [("playableNext", when == "next"), ("playable", True)]
                request = self.net.place(f"exileReq:{side}:top:{when}", "rule", side)
                library, prov = f"lib:{side}", {"exiles": request}
                self.net.add(Transition(
                    f"exile:{side}:top:{when}:none", "clear", side, None, f"{side} has no card left to exile", urgent=True,
                    inputs=[(request, tokens(request))], guards=[Guard(request, ">=", const(1)), Guard(library, "<=", const(0))],
                    provenance=dict(prov)))
                for card in cards:
                    if f"{library}:{card}" in self.net.places:
                        self.net.add(Transition(
                            f"exile:{side}:top:{when}:{card}", "draw", side, card, f"{side} exiles {card}, to be played from there",
                            inputs=[(request, const(1)), (library, const(1)), (f"{library}:{card}", const(1))],
                            outputs=[(f"exile:{side}", const(1)), (f"libOut:{side}", const(1)),
                                     *((f"{zone}:{side}:{card}", const(1)) for zone, yes in kept if yes)], provenance=dict(prov)))
                request = self.net.place(f"exileReq:{side}:hand:{when}", "rule", side)
                hand = f"hand:{side}"
                held = [c for c in cards if f"{hand}:{c}" in self.net.places]
                self.net.add(Transition(
                    f"exile:{side}:hand:{when}", "clear", side, None, f"{side} exiles their hand, to be played from there, and draws",
                    urgent=True, inputs=[(request, const(1)), (hand, tokens(hand)), *((f"{hand}:{c}", tokens(f"{hand}:{c}")) for c in held)],
                    outputs=[(f"exile:{side}", tokens(hand)), (self.net.place(f"drawReq:{side}", "rule", side), tokens(hand)),
                             *((f"{zone}:{side}:{c}", tokens(f"{hand}:{c}")) for zone, yes in kept if yes for c in held)],
                    provenance={"exiles": request}))

    def exiled_first(self) -> None:
        """Nobody does anything else while cards are being exiled (CR 608.2). Run once every move is built."""
        waits = [Guard(p, "<=", const(0), ORDER) for p in sorted(self.net.places) if p.startswith("exileReq:")]
        for t in self.net.transitions.values() if waits else ():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                t.guards.extend(waits)

    def _given_by(self, request: str) -> list[str]:
        """The cards a request may give: those its filter accepts, or those its source may hold (an imprint names them)."""
        side, name, give = self.gives[request]
        mark = f"held:{side}:{name}:{side}:"
        imprinted = {p[len(mark):] for p in self.net.places if p.startswith(mark)} if give.copy else set()
        return [c for c in self._givable(side, give.where) if not imprinted or c in imprinted]

    def given_first(self) -> None:
        """Nobody does anything else while a card given to cast waits for its answer. Run once every move is built."""
        for t in self.net.transitions.values() if self.given_waits else ():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None and \
                    not any(p.startswith(GIVEN) for p, _ in t.inputs):
                t.guards.extend(self.given_waits)

    def recast_casts(self) -> None:
        """A card exiled so that its owner may cast it from there for a given cost ("its owner may
        cast it for {2} rather than its mana cost", `_castable_again`): that cast, at the card's
        own timing; its enter triggers with a target wait on the stack (`picked_enters`)."""
        from .cast_profile import cast_profile

        for place, (side, card, cost) in sorted(self.recasts.items()):
            definition = self.definitions[side][card]
            window = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
            reducers = tuple(r for card_filter, r in self.reducers.get(side, []) if self._matches(definition, card_filter))
            mana, generic = self.mana_cost_arcs(side, cost, reducers)
            self.net.add(Transition(
                f"cast:{side}:{card}@recast", "cast", side, card, f"{side} casts {card} from exile",
                inputs=[(place, const(1)), (f"exile:{side}", const(1)), *mana], reads=[(window, const(1))], generic=generic,
                guards=[Guard(p, "<=", const(0), "prohibition") for p in self.prohibited.get(f"cast:{side}", [])],
                outputs=[(f"storm:{side}", const(1)), *self.enter_arcs(side, card, definition, cast=True),
                         *self.cast_signal(side, definition)],
                provenance={"card": card, "path": "manaCost", "picks": card, "from": "exile"}))

    def face_play(self, side: str, face: str, card: str) -> None:
        """One face of a split or modal double-faced card in the hand: a land face is played as a
        land, any other face cast for its own cost and timing, with its own rules (CR 709.3, 712.12)."""
        from .cast_profile import cast_profile

        definition = self.definitions[side][face]
        if _is_type(definition, "Land"):
            self.land_play(side, face, definition, card=card)
            return
        window = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, face, definition, "", [(window, const(1))], [], definition.get("manaCost"), card=card)

    def adventure_casts(self, side: str, adventure: str, card: str) -> None:
        """An Adventure is cast from the hand with its card, for its own cost and timing; the card
        then goes to exile on an adventure (`adventure:side:card`), from where its creature or
        permanent may be cast for the card's own cost (CR 715.3, 715.4)."""
        from .cast_profile import cast_profile

        spell = self.definitions[side][adventure]
        definition = self.definitions[side].get(card) or {}
        window = instant_window(side) if cast_profile(spell)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, adventure, spell, "", [(window, const(1))], [], spell.get("manaCost"), card=card,
                  after="adventure")
        own = str(definition.get("manaCost") or "").split(" // ")[0]
        timing = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
        self.cast(side, card, definition, "@adventure", [(timing, const(1))], [(f"exile:{side}", const(1))], own,
                  zone="adventure")

    def graveyard_cast(self, side: str, name: str, definition: Mapping[str, Any], kind: str,
                       ability: Mapping[str, Any], window: str) -> None:
        """Flashback and kin: cast from the graveyard for the keyword's cost; the spell is exiled
        after (back to the graveyard with retrace). A discard is an extra input on the hand count; escape's
        "exile N other cards" is asked card by card, as delve's (`delves`), and "any number of other cards with N
        card types among them" by type (`_escape_types`); a creature it sacrifices has a variant per
        creature (`_cost_sacrifice`). A cost of several sacrifices alike, and nothing else, is given up
        one by one before the cast (`offered_sacrifices`); another cost of several is not read: no
        cast then, rather than one that pays nothing."""
        single = ability.get("cost")
        costs: list[Mapping[str, Any]] = [single] if isinstance(single, Mapping) else []
        costs += [c for c in ability.get("costs") or [] if isinstance(c, Mapping)]
        costs = [part for c in costs for part in (c.get("costs") or [] if c.get("kind") == "compositeCost" else [c])]
        given = [c for c in costs if c.get("kind") == "sacrificePermanent"]
        if len(given) > 1:
            if len(given) == len(costs) and all(c.get("where") == given[0].get("where") for c in given):
                offered = self.net.place(f"offered:{side}:{name}", "rule", side)
                self.offered[offered] = (side, name, given[0].get("where"), len(given))
                self.cast(side, name, definition, f"@{kind}", [(window, const(1))], [(offered, const(len(given)))], "{0}",
                          zone="gy", after=GRAVEYARD_CASTS[kind])
                return
            self.net.unclassified[f"{kind}:sacrifices"] += 1
            return
        mana_cost: Any = definition.get("manaCost")
        extra: list[tuple[str, Expr]] = []
        reads: list[tuple[str, Expr]] = [(window, const(1))]
        asked_out: list[tuple[str, Expr]] = []
        types = 0
        for cost in costs:
            if cost.get("kind") == "payMana":
                mana_cost = cost.get("manaCost")
            elif cost.get("kind") in {"exileCard", "exileCards"}:
                count = self.quantity(cost.get("count"), side) if cost.get("count") is not None else const(1)
                extra.append((f"gy:{side}", count))
                self.net.place(f"exile:{side}", "zone", side)
            elif cost.get("kind") == "exileGraveyardCards":
                self.net.place(f"exile:{side}", "zone", side)
                asked, among = (cost.get("quantity") or {}).get("count"), cost.get("aggregateCondition") or {}
                number = self.quantity(asked, side).constant() if asked is not None else None
                if among.get("kind") == "distinctCardTypesAtLeast" and not cost.get("where"):
                    types = int(self.quantity(among.get("count"), side).constant() or 0)
                elif number is not None and not among and not cost.get("where"):
                    asked_out.append((self.net.place(f"delveReq:{side}", "rule", side), const(number)))
                    reads.append((f"gy:{side}", const(number + 1)))  # (and the card itself)
                else:
                    self.net.unclassified[f"{kind}:exileGraveyardCards"] += 1
                    extra.append((f"gy:{side}", const(number or 1)))
            elif cost.get("kind") in {"discardCard", "discardCards"}:
                extra.append((f"hand:{side}", const(1)))
            elif cost.get("kind") == "payLife":
                extra.append(("life", self.quantity(cost.get("amount"), side)))
        if kind in {"jumpStart", "graveyardCastWithDiscard"} and not any(p == f"hand:{side}" for p, _ in extra):
            extra.append((f"hand:{side}", const(1)))
        if given and not any(c.get("kind") == "payMana" for c in costs):
            mana_cost = "{0}"  # the sacrifice is the whole cost
        self._cost_sacrifice = (given[0].get("where"),) if given else None
        try:
            if types:
                self._escape_types(side, name, definition, kind, reads, extra, mana_cost, types, asked_out)
            else:
                self.cast(side, name, definition, f"@{kind}", reads, extra, mana_cost, zone="gy", after=GRAVEYARD_CASTS[kind],
                          paid_out=asked_out)
        finally:
            self._cost_sacrifice = None

    def _escape_types(self, side: str, name: str, definition: Mapping[str, Any], kind: str, reads: list[tuple[str, Expr]],
                      extra: list[tuple[str, Expr]], mana_cost: Any, least: int, paid_out: list[tuple[str, Expr]]) -> None:
        """"Exile any number of other cards from your graveyard with four or more card types among them" (CR 702.138): one
        cast per set of four types, each asking the exile of a card that has it (`delveReq:side:type`, `delves`). It needs
        another card of each of these types there."""
        by_type = self.graveyard_cards_by_type(side)
        for chosen in combinations(sorted(by_type), least):
            before = set(self.net.transitions)
            self.cast(side, name, definition, f"@{kind}:{'+'.join(chosen)}", reads, extra, mana_cost, zone="gy",
                      after=GRAVEYARD_CASTS[kind], paid_out=[*paid_out, *(
                          (self.net.place(f"delveReq:{side}:{t}", "rule", side), const(1)) for t in chosen)])
            for card_type in chosen:
                first, *rest = by_type[card_type]
                there = Guard(first, ">=", Lin(1.0 + (f"gy:{side}:{name}" in by_type[card_type]),
                                               tuple((-1.0, p, False) for p in rest), floor=-BIG_GUARD))
                for tid in set(self.net.transitions) - before:
                    self.net.transitions[tid].guards = [*self.net.transitions[tid].guards, there]

    def entry_discard_casts(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
                            reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any, where: Any, *,
                            zone: str, after: str, card: str | None) -> None:
        """A permanent whose controller discards a card as it enters, or it goes to the graveyard instead
        (`_entry_discard`): one cast per card of my hand it accepts (any card of the opponent's), and one that discards
        none, whose permanent never enters."""
        cards = [c for c, d in sorted(self.definitions[side].items()) if c not in self.pieces[side] and c not in self.faces[side]
                 and self._matches(d, where)] if side == "me" else ["a card"]
        gone = self.net.place(f"discarded:{side}", "event", side)
        try:
            for given in cards:
                self._entry_paid = given
                named = [(f"hand:{side}:{given}", const(1))] if side == "me" else []
                self.cast(side, name, definition, f"{suffix}+discard:{given}", reads, [*extra, (f"hand:{side}", const(1)), *named],
                          mana_cost, zone=zone, after=after, card=card,
                          paid_out=[(f"gy:{side}", const(1)), (gone, const(1)), *([(f"gy:{side}:{given}", const(1))] if named else [])])
            self._entry_paid = ""
            self.cast(side, name, definition, f"{suffix}+discard:none", reads, extra, mana_cost, zone=zone, after=after, card=card)
        finally:
            self._entry_paid = None

    def modal_casts(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
                    reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any,
                    choice: tuple[str, list[str], int, int], *, zone: str, after: str, card: str | None,
                    kicker: tuple[str, bool, Any] | None = None) -> None:
        """"Choose one or more" (CR 700.2): one cast per mode, with that mode's effects only, and
        one per set of several modes, up to the most the spell lets its caster choose, with the
        effects of each mode chosen. Escalate makes each mode beyond the first cost its cost once
        more (CR 702.120a), read from the IR. A set joins only modes that change something the net
        reads (an effect the walker gives, a keyword granted). An escalate
        cost the net cannot pay leaves the one-mode casts only."""
        decision, options, least, most = choice
        sets: list[tuple[str, ...]] = [(mode,) for mode in options] if least <= 1 else []
        escalate = self._escalate_cost(side, definition)
        if escalate is not None:
            useful = [mode for mode in options if self._mode_reads(side, name, definition, decision, mode)]
            sets += [chosen for k in range(max(2, least), min(most, len(useful)) + 1)
                     for chosen in combinations(useful, k) if in_order(chosen)]
        for chosen in sets:
            more = float(len(chosen) - 1)
            mana, paid, discarded = escalate if escalate is not None and more else ("", [], [])
            self._only_mode = (decision, frozenset(chosen))
            try:
                self.cast(side, name, definition, f"{suffix}#{'+'.join(chosen)}", reads,
                          [*extra, *((place, const(n * more)) for place, n in paid)],
                          f"{mana_cost or ''}{mana * int(more)}" if mana else mana_cost,
                          zone=zone, after=after, card=card, kicker=kicker,
                          paid_out=[(place, const(n * more)) for place, n in discarded])
            finally:
                self._only_mode = None

    def _escalate_cost(self, side: str, definition: Mapping[str, Any]) -> tuple[
            str, list[tuple[str, float]], list[tuple[str, float]]] | None:
        """What each mode beyond the first costs: nothing without escalate; with it, the cost of
        its `keywordAbility` (CR 702.120a): mana (`payMana`), life (`payLife`, a constant), a card
        discarded from the hand (`discardCard`), or several of them (`compositeCost`). As (mana
        symbols, input arcs, output arcs); None for a cost the net does not read."""
        costs = [(r.get("ability") or {}).get("cost") for r in definition.get("rules") or []
                 if isinstance(r, Mapping) and r.get("kind") == "keywordAbility"
                 and (r.get("ability") or {}).get("kind") == "escalate"]
        if not costs:
            return "", [], []
        mana, ins, outs = "", [], []
        parts: list[Any] = [costs[0]]
        while parts:
            cost = parts.pop(0)
            if not isinstance(cost, Mapping):
                self.net.unclassified["escalate:unread"] += 1
                return None
            kind = cost.get("kind")
            if kind == "compositeCost":
                parts += list(cost.get("costs") or [])
            elif kind == "payMana" and isinstance(cost.get("manaCost"), str):
                mana += cost["manaCost"]
            elif kind == "payLife" and (cost.get("amount") or {}).get("kind") == "integer":
                ins.append(("life", _number(cost["amount"].get("value"))))
            elif kind == "discardCard":
                ins.append((f"hand:{side}", 1.0))
                outs += [(f"gy:{side}", 1.0), (f"discarded:{side}", 1.0)]
            else:
                self.net.unclassified[f"escalate:{kind}"] += 1
                return None
        return mana, ins, outs

    def _mode_reads(self, side: str, name: str, definition: Mapping[str, Any], decision: str, mode: str) -> bool:
        """A mode changes something the net reads: an effect under its `selectionContains`
        condition gives an edge of the walker, or grants a keyword `grants` reads."""
        rules = definition.get("rules") or []
        for index, rule in enumerate(rules):
            if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
                continue
            for edge in self.edges.get(f"ability:{side}:{name}:{index}", []):
                if _selection_mode(rules, str(edge.get("provenance", {}).get("path", ""))) == (decision, mode):
                    return True
            if any(selection == (decision, mode) and effect.get("kind") == "grantKeyword"
                   for effect, selection in _modal_effects(rule.get("effects"))):
                return True
        return False

    def cast(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
             reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any, *,
             zone: str = "hand", after: str = "graveyard", card: str | None = None,
             paid_out: Sequence[tuple[str, Expr]] = (), kicker: tuple[str, bool, Any] | None = None) -> None:
        """One way to cast a card: from `zone` (hand or graveyard), then to `after` if it is no
        permanent; `paid_out` are what paying its additional costs makes (a discarded card's
        graveyard). With storm, each effect of the spell repeats once per spell cast before it this
        turn (the copies), read on the storm count before this cast adds to it. With `kicker`
        (`_kicker`), the cast pays it: its effects are the kicked branch's, and a kicker that
        sacrifices a permanent has a variant per permanent it may take."""
        if kicker is not None and not self._kicked:
            self._kicked = True
            try:
                self.cast(side, name, definition, suffix, reads, extra, mana_cost, zone=zone, after=after,
                          card=card, paid_out=paid_out, kicker=kicker)
            finally:
                self._kicked = False
            return
        rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
        if after == "graveyard":
            after = _sends_itself(rules) or after
        choice = _mode_choice(rules) if self._only_mode is None else None
        if choice is not None:
            self.modal_casts(side, name, definition, suffix, reads, extra, mana_cost, choice,
                             zone=zone, after=after, card=card, kicker=kicker)
            return
        discards = _entry_discard(definition)
        if discards is not None and self._entry_paid is None:
            self.entry_discard_casts(side, name, definition, suffix, reads, extra, mana_cost, discards, zone=zone, after=after, card=card)
            return
        permanent = not (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")) and self._entry_paid != ""
        quiet, always = self._quiet_places(side, name, side) if permanent and (
            self.etb.get(f"{side}:{name}") or self.etb_if.get(f"{side}:{name}")) else ([], False)
        if quiet and not always and not self._quiet:
            # its enter triggers stopped while a suppression is there (`_quiet_places`): a cast of
            # its own, where they do nothing
            self._quiet = True
            try:
                self.cast(side, name, definition, f"{suffix}~quiet", reads, extra, mana_cost,
                          zone=zone, after=after, card=card, kicker=kicker)
            finally:
                self._quiet = False
        reducers = tuple(r for card_filter, r in self.reducers.get(side, []) if self._matches(definition, card_filter))
        convoke = any(a.get("kind") == "convoke" for a in _keyword_abilities(definition))
        mana_arcs, generic = self.mana_cost_arcs(side, mana_cost, reducers, convoke=convoke)
        life = [a for a in extra if a[0] == "life"]
        extra = [a for a in extra if a[0] != "life"]
        returned = [p.split(":", 2)[2] for p, _ in extra if RETURNING in suffix and p.startswith((f"bf:{side}:", f"tapped:{side}:"))]
        paid_out = [*paid_out, *((p, const(1)) for land in returned for p in (f"hand:{side}:{land}", f"hand:{side}"))]
        lands_given = [p.split(":", 2)[2] for p, _ in extra if SACRIFICING in suffix and p.startswith((f"bf:{side}:", f"tapped:{side}:"))]
        paid_out = [*paid_out, *((p, const(1)) for land in lands_given for p in (f"gy:{side}:{land}", f"gy:{side}"))]
        # the player each chosen mode is aimed at, when it chooses one (`_mode_player`)
        players = {m: p for m in sorted(self._only_mode[1]) if (p := _mode_player(rules, m)) is not None} \
            if self._only_mode else {}
        t = Transition(
            f"cast:{side}:{name}{suffix}", "cast", side, name, f"{side} casts {name}{suffix}",
            inputs=[(f"{zone}:{side}:{card or name}", const(1)), (f"{zone}:{side}", const(1)), *mana_arcs, *extra],
            reads=reads, generic=generic,
            outputs=[(f"storm:{side}", const(1)), *[(f"lifeLost:{side}", w) for _, w in life], *paid_out],
            provenance={"card": name, "path": "manaCost",
                        **({"mode": "+".join(sorted(self._only_mode[1]))} if self._only_mode else {}),
                        **({"modes": sorted(mode.split("*")[0] for mode in self._only_mode[1])} if self._only_mode and len(self._only_mode[1]) > 1
                           else {}),
                        **({"faceOf": card} if card and card != name else {}),  # a face of the card `card`
                        **({"modePlayers": players} if players else {}),
                        **({"kicked": True} if self._kicked else {}),
                        **({"discardNamed": side, "entryPaid": True} if self._entry_paid else {}),
                        **({"discards": self._entry_paid} if self._entry_paid and side == "me" else {}),
                        **({"free": suffix.split("@free:", 1)[1].split("#")[0]} if "@free:" in suffix else {}),
                        **({"pitches": suffix.split(EXILING, 1)[1].removesuffix("~quiet")} if EXILING in suffix else {}),
                        **({"returns": returned} if returned else {}),
                        **({"landsGiven": lands_given} if lands_given else {}),
                        **({"convoke": True} if convoke else {}),
                        **({"fused": definition["fusedFrom"]} if definition.get("fusedFrom") else {})},
            resets=self.convoke_resets(side) if convoke else [],
        )
        t.guards += [Guard(place, "<=", const(0), "prohibition") for place in self.prohibited.get(f"cast:{side}", [])]
        t.guards += life_payable(side, [w for _, w in life])
        if convoke:
            t.guards += self.convoke_guards(side, mana_cost, reducers)
        if quiet and not always:
            t.guards.append(self._quiet_guards(quiet)[1 if self._quiet else 0])
        picks: list[tuple[Mapping[str, Any], str, str]] = []
        acts = False  # whether the spell does something with no target chosen
        storm = "storm" in _keywords(definition)
        for index, rule in enumerate(rules):
            if rule.get("kind") == "spellAbility":
                ins, outs, more = self.effect_arcs(side, name, index)
                outs = [*outs, *self.land_untaps(side, rule)]
                acts = acts or bool(ins or outs)
                t.inputs += ins
                if storm:
                    outs = self._stormed(f"ability:{side}:{name}", outs)
                    library = [arc for arc in ins if arc[0].startswith("lib:")]  # the cards they mill
                    t.inputs += self._stormed(f"ability:{side}:{name}", library)[len(library):]
                t.outputs += outs
                picks += more
        if permanent:
            t.outputs += self.enter_arcs(side, name, definition, cast=True)
            if (charged := _x_counters(definition)) is not None:
                t.outputs.append((self.net.place(f"pctr:{side}:{name}:{charged}", "counter", side), tokens(f"bound:chosen:{X_DECISION}")))
            for place in [] if self._quiet or always else self.etb.get(f"{side}:{name}", []):
                ins, outs, more = place
                t.inputs += ins
                t.outputs += outs
                picks += more
        elif after == "exile":
            t.outputs.append((f"exile:{side}", const(1)))
        elif after in {"library", "hand"}:  # it shuffles itself in, or comes back
            zone_id = "lib" if after == "library" else "hand"
            t.outputs += [(f"{zone_id}:{side}:{card or name}", const(1)), (f"{zone_id}:{side}", const(1))]
        elif after == "nowhere":
            pass  # a copy of a card: it ceases to exist
        elif after == "adventure":
            t.outputs += [(f"exile:{side}", const(1)), (f"adventure:{side}:{card or name}", const(1)),
                          (f"adventure:{side}", const(1))]
        else:
            t.outputs += [(f"gy:{side}:{card or name}", const(1)), (f"gy:{side}", const(1))]
        t.outputs += self.cast_signal(side, definition)
        for _ in range(sum(a.get("kind") == "cascade" for a in _keyword_abilities(definition))):
            request = self.net.place(f"giveReq:{side}:{name}:cascade", "rule", side)
            self.gives[request] = (side, name, _cascade(_mana_value(definition)))
            t.outputs.append((request, const(1)))
        sacrificed = _sacrificed_creature(definition)
        spell_rules = [r for r in rules if r.get("kind") == "spellAbility"]
        aims = _must_target(spell_rules) if not permanent and self._only_mode is None else set()
        aimless = bool(aims & ON_STACK) or "permanents" in aims and not acts
        # a spell's X: one cast per X, unless it picks X cards (`_x_picks` has a cast per X then)
        x_in_cost = str(definition.get("manaCost") or "").count("{X}") \
            if _spell_x(definition) and not any(_mentions_x(edge.get("quantity")) for edge, _, _ in picks) else 0
        # the mana it adds: one cast per choice of its colours
        made_mana = [(tag, self._stormed(f"ability:{side}:{name}", arcs) if storm else arcs, guards)
                     for tag, arcs, guards in self.spell_mana_arcs(side, card or name, spell_rules)]
        bases = [replace(t, id=t.id + tag, outputs=[*t.outputs, *arcs], guards=[*t.guards, *guards], provenance={
                     **t.provenance, **({"colours": tag.rsplit(":", 1)[1]} if ":" in tag else {})})  # those chosen as it resolves
                 for tag, arcs, guards in made_mana]
        aimless = aimless and not any(arcs for _, arcs, _ in made_mana)
        for chosen, numbers in [case for base in bases
                                for case in self.chosen_variants(base, side, spell_rules, x_in_cost=x_in_cost)]:
            self._chosen = numbers  # the targets' damage reads the chosen number too
            asked = self.asked_to_pay(side, spell_rules, storm)
            cases = [c for x_case in self.x_variants(chosen, side, name, definition)
                     for copy_case in self.copy_variants(x_case, side, name, definition)
                     for c in self.conditioned(copy_case, side, name, picks if copy_case is x_case else [], permanent)]
            for case, case_picks in cases:
                for transition in self.expand_picks(case, case_picks):
                    for variant in self.attach_variants(transition, side, name):
                        for aimed in (edict for player in self.player_variants(variant, side, name)
                                      for edict in self.target_player_edict(player, side, name, spell_rules)):
                            for paid in (self.cost_sacrifices(aimed, side, name, *sacrificed) if sacrificed else [aimed]):
                                given = self._cost_sacrifice
                                for kicked in (self.own_sacrifices(paid, side, name, given[0], False, counted=False)
                                               if given else self.kicker_sacrifices(paid, side, name, kicker)):
                                    for countered in self._spell_counters(kicked, side, definition):
                                        plain = countered.id == t.id  # no target, no copy, no other choice
                                        made = self.net.add(self._copies_joined(countered) if storm else countered)
                                        if asked:
                                            self.net.asks[made.id] = asked
                                        if aimless and plain:
                                            self.net.aimless.add(made.id)
                                            if aims & ON_STACK:
                                                self.net.needs_stack.add(made.id)
                                                self.net.unclassified["target:ownSpell"] += 1  # (its caster's own, to be counted)
            self._chosen = {}

    def asked_to_pay(self, side: str, rules: Sequence[Mapping[str, Any]], storm: bool = False) -> list[
            tuple[list[tuple[Expr, str, Expr, bool]], Expr | None, Expr]]:
        """What a spell that counters asks the other player to pay ("unless its controller pays {X}"), for the
        number chosen as it is cast: `PetriNet.asks`. With storm, each spell cast before it this turn brings a copy
        that asks for its own payment (CR 702.40a), all of them on the same spell. An amount or a condition the net does not read is said on it."""
        if not any(e.get("kind") in {"counterSpell", "counterStackObject"} for r in rules for e in _walk_effects(r.get("effects"))):
            return []
        out: list[tuple[list[tuple[Expr, str, Expr, bool]], Expr | None, Expr]] = []
        times = Lin(1.0, tuple((1.0, f"storm:{q}", False) for q in self.net.players)) if storm else const(1)
        bound: dict[str, Any] = {}

        def read(quantity: Any) -> Expr | None:
            before = self.net.unclassified.copy()
            found = self.quantity(_with_bound(quantity, bound), side)
            if self.net.unclassified == before:
                return found
            self.net.unclassified["counter:amountAsked"] += 1
            return None

        def walk(effects: Any, under: list[tuple[Expr, str, Expr, bool]], known: bool) -> None:
            for effect in effects if isinstance(effects, list) else []:
                kind = effect.get("kind") if isinstance(effect, Mapping) else None
                if kind == "bind":
                    bound[str(effect.get("id"))] = effect.get("value")
                elif kind == "tryPayCost" and (effect.get("cost") or {}).get("kind") == "payMana":
                    cost = effect["cost"]
                    printed = _mana_value(cost) if cost.get("manaCost") else None
                    amount = const(printed) if printed is not None else read(cost.get("genericAmount"))
                    out.append((under, amount if known else None, times))
                elif kind == "conditional":
                    condition = effect.get("condition") or {}
                    if condition.get("kind") == "costWasPaid":
                        continue  # (what paying, or not, brings)
                    if (chosen := _as_cast(condition, bool(self._kicked))) is not None:
                        walk(effect.get("then") if chosen else effect.get("else"), under, known)
                        continue
                    left, right = (read(condition.get(k)) for k in ("left", "right")) \
                        if condition.get("kind") == "compare" else (None, None)
                    if left is None or right is None:
                        walk(effect.get("then"), under, False)
                        walk(effect.get("else"), under, False)
                        continue
                    for branch, holds in (("then", True), ("else", False)):
                        walk(effect.get(branch), [*under, (left, str(condition.get("operator")), right, holds)], known)

        for rule in rules:
            walk(rule.get("effects"), [], True)
        return out

    def _stormed(self, ability: str, outs: list[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
        """A storm spell's outputs with those of its copies, each in an arc of its own. The copies may choose
        new targets (CR 702.40a): what the spell does to a chosen player, its copies do to the same one
        (`player_variants` moves both arcs together); when the spell itself is aimed at a creature
        (`expand_targets` drops its arc), its copies still aim at the player."""
        groups = [group for key, paths in self._player_arcs.items() if key.rsplit(":", 1)[0] == ability
                  for group in paths.values()]
        out = list(outs)
        for arc in outs:
            weight = _copies_only(arc[1], self.net.players)
            if weight is None:
                self.net.unclassified["storm:copies"] += 1
                continue
            copies = (arc[0], weight)
            out.append(copies)
            self._copy_arcs.append(copies)
            for arcs in (arcs for group in groups for arcs in group.values()):
                if any(arc is known for known in arcs):
                    arcs.append(copies)
        return out

    def _copies_joined(self, t: Transition) -> Transition:
        """The storm spell's own arcs and its copies' (`_stormed`) as one arc each, where one weight says both."""
        def joined(arcs: list[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
            out: list[tuple[str, Expr]] = []
            for arc in arcs:
                own = next((i for i, (p, _) in enumerate(out) if p == arc[0]), None) \
                    if any(arc is copies for copies in self._copy_arcs) else None
                both = _both(out[own][1], arc[1]) if own is not None else None
                if own is not None and both is not None:
                    out[own] = (arc[0], both)
                else:
                    out.append(arc)
            return out

        return replace(t, inputs=joined(t.inputs), outputs=joined(t.outputs))

    def chosen_variants(self, base: Transition, side: str, rules: Sequence[Mapping[str, Any]],
                        paid_x: bool = False, x_in_cost: int = 0) -> list[tuple[Transition, dict[str, float]]]:
        """A number its controller chooses as the ability resolves (`chooseNumber`, "pay any
        amount of energy, deal that much"): one variant per number from the minimum to the maximum,
        each with the number in place of `bound:chosen:<binding>` (and in the damage its targets
        take: the builder reads the number while their variants are made). A maximum that counts
        its controller's counters is reached by what it holds then: the counters the ability gave
        before the choice, then those it already had; paying for the number takes the counters
        given first (CR 107.14: energy is paid as the effect says). An unread maximum keeps the
        number at 1."""
        choices: list[tuple[str, int, int, tuple[str, float] | None]] = []
        x_cost: tuple[int, str | None] | None = None
        for rule in rules:
            effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
            per_x = _x_in_costs(rule) if paid_x else 0
            declared = [d for d in (rule.get("declaration") or {}).get("decisions") or [] if isinstance(d, Mapping)
                        and d.get("kind") == "chooseNumber" and d.get("id") == X_DECISION]
            if per_x and declared:
                # an X announced as the ability is activated and paid in its cost (CR 107.3, 602.2b),
                # with mana of one colour only when the ability says so
                low = declared[0].get("minimum")
                least = int(_number(low.get("value") if isinstance(low, Mapping) else low))
                choices.append((X_DECISION, least, self.written(rules), None))
                x_cost = (per_x, (rule.get("xManaRestriction") or {}).get("mana"))
            for at, effect in enumerate(effects):
                if effect.get("kind") != "chooseNumber" or not effect.get("bind"):
                    continue
                low = effect.get("minimum") or {}
                high = effect.get("maximum") or {}
                least = int(_number(low.get("value"))) if low.get("kind") == "integer" else 0
                if high.get("kind") == "integer":
                    choices.append((str(effect["bind"]), least, int(_number(high.get("value"))), None))
                elif high.get("kind") == "countPlayerCounters" and _controller_of_self(high.get("player")):
                    # counters the ability gave its controller before the choice offset the payment
                    given = sum(_number((e.get("count") or {}).get("value"))
                                for e in effects[:at] if e.get("kind") == "addPlayerCounters"
                                and e.get("counter") == high.get("counter") and _controller_of_self(e.get("player"))
                                and (e.get("count") or {}).get("kind") == "integer")
                    choices.append((str(effect["bind"]), least, self.written(rules), (f"counters:{side}", given)))
                else:
                    self.net.unclassified[f"chooseNumber:maximum:{high.get('kind')}"] += 1
                    choices.append((str(effect["bind"]), 1, 1, None))
        if x_in_cost and not choices:
            # a spell's X, announced as it is cast and paid with its mana cost (CR 107.3, 601.2b):
            # one cast per X
            choices.append((X_DECISION, 0, self.written(rules), None))
            x_cost = (x_in_cost, None)
        if not choices:
            return [(base, {})]
        if len(choices) > 1:
            self.net.unclassified["chooseNumber:several"] += 1
            choices = choices[:1]
        binding, least, most, offset = choices[0]
        free = x_cost is not None or offset is not None  # no maximum but what pays for it (`numbers`)
        placeholder = f"bound:chosen:{binding}"
        out: list[tuple[Transition, dict[str, float]]] = []
        idle: list[tuple[Transition, dict[str, float]]] = []
        """Choices that take and make nothing (X = 0 of an ability with no other cost): a free move
        back to the same position, a cycle the proof numbers grow on without end, and never better
        than not acting. Left out, unless every choice is one."""
        for n in range(least, most + 1):
            stats = {placeholder: const(float(n))}
            inputs = _bind_arcs(base.inputs, stats)
            outputs = _bind_arcs(base.outputs, stats)
            if offset is not None:
                place, given = offset
                paid = [i for i, (p, w) in enumerate(base.inputs) if p == place and placeholder in w.places()]
                gained = [i for i, (p, w) in enumerate(base.outputs) if p == place and w.constant() == given]
                if given and len(paid) == 1 and len(gained) == 1:
                    left = given - n
                    inputs = [arc for i, arc in enumerate(inputs) if i != paid[0]] + \
                        ([(place, const(-left))] if left < 0 else [])
                    outputs = [arc for i, arc in enumerate(outputs) if i != gained[0]] + \
                        ([(place, const(left))] if left > 0 else [])
            generic = base.generic
            if binding == X_DECISION and x_cost is not None and n:
                x_paid = float(x_cost[0] * n)
                if x_cost[1]:
                    inputs = [*inputs, (f"mana:{side}:{x_cost[1]}", const(x_paid)), (f"mana:{side}", const(x_paid))]
                elif generic is None:
                    generic = (side, const(x_paid))
                elif isinstance(generic[1], Lin):
                    generic = (generic[0], Lin(generic[1].const + x_paid, generic[1].terms, generic[1].floor))
            # a "destroy each" under an X condition the X does not meet is not done
            outputs = [(p, w) for p, w in outputs
                       if not (p in self.each_destroys and not w.places() and w.value({}) <= 0)]
            noop = generic is None and not base.resets and not base.transfers and \
                all(w.constant() == 0 for _, w in [*inputs, *outputs])
            (idle if noop else out).append((Transition(
                f"{base.id}:n{n}", base.kind, base.side, base.card, f"{base.label} (chooses {n})",
                inputs=inputs, reads=_bind_arcs(base.reads, stats),
                guards=[Guard(g.place, g.op, _bind_expr(g.rhs, stats), g.family) for g in base.guards],
                outputs=outputs, generic=generic, max_fires=base.max_fires,
                # an X paid in the cost is the `xValue` the Engine shows on each activation option
                provenance={**base.provenance, "chosen": n, **({OPEN: "n"} if free else {}),
                            **({"x": n} if binding == X_DECISION and x_cost is not None else {})},
            ), {binding: float(n)}))
        return out or idle

    def written(self, rules: Any) -> int:
        """The largest number written out for a choice with no maximum: past every number of the cards it is
        compared with, from where its moves grow evenly (`numbers`)."""
        from .cast_profile import _walk

        cards = [d for side in self.definitions.values() for d in side.values()]
        if self._locked is None:  # a permanent that counters the spells of one mana value
            self._locked = any(_counter_lock(r) is not None for d in cards for r in d.get("rules") or [] if isinstance(r, Mapping))
        if not self._locked and not compared(rules):
            return WRITTEN
        if self._highest is None:
            values = [_number(d.get(key)) for d in cards for key in ("power", "toughness")]
            self._highest = int(max([*map(_mana_value, cards), *values], default=0.0))
        printed = [int(n["value"]) for n in _walk(rules) if n.get("kind") == "integer" and isinstance(n.get("value"), int)]
        return max(WRITTEN, 3 + max([self._highest, *printed]))

    def x_variants(self, base: Transition, side: str, name: str, definition: Mapping[str, Any]) -> list[Transition]:
        """A creature that enters with counters for the X paid (CR 107.3): one cast per useful X
        (`entering_options`), each paying X for every {X} of its cost, its counters added to its
        kind's lasting bonus. With no toughness left (CR 704.5f) it is put into its owner's
        graveyard as it enters: no creature of it stays, its enter signals still go. Its counters
        are counters too: its side's count (a cost that removes one) and its kind's (`ctr`, `mctr`).
        Its toughness is read over its kind's (at least 1), as the Engine's live toughness is
        (`zero_toughness_dies`)."""
        options = _x_entering(definition, self.written(definition.get("rules")))
        if not options:
            return [base]
        info = self.net.kinds.get((side, name))
        if info is None:
            return [base]
        per_x = str(definition.get("manaCost") or "").count("{X}")
        printed = _toughness_printed(definition)
        stays = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES} | \
            {f"{count}:{side}" for count in ("perms", "creatures", "artifacts", "lands")} | \
            {place for place, _ in self.net.cards.get(f"{side}:{name}", {}).get("presence", [])}
        out = []
        for option in options:
            x = int(option["x"])
            counters = option.get("counters") or {}
            plus, minus = float(counters.get("+1/+1", 0)), float(counters.get("-1/-1", 0))
            grow = plus - minus
            paid = float(per_x * x)
            generic = base.generic
            if paid and generic is None:
                generic = (side, const(paid))
            elif paid and generic is not None and isinstance(generic[1], Lin):
                generic = (generic[0], Lin(generic[1].const + paid, generic[1].terms, generic[1].floor))
            if printed + grow <= 0:
                outputs = [arc for arc in base.outputs if arc[0] not in stays] + \
                    [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
            else:
                outputs = [*base.outputs,
                           *([(f"boost:{side}:{name}", const(grow))] if grow else []),
                           *([(f"tough:{side}:{name}", const(printed + grow - info["toughness"]))]
                             if printed + grow != info["toughness"] else []),
                           *([(f"counters:{side}", const(plus + minus))] if plus + minus else []),
                           *([(self.net.place(f"ctr:{side}:{name}", "rule", side), const(plus))] if plus else []),
                           *([(self.net.place(f"mctr:{side}:{name}", "rule", side), const(minus))] if minus else [])]
            out.append(Transition(
                f"{base.id}:x{x}", base.kind, base.side, base.card, f"{base.label} (X={x})",
                inputs=list(base.inputs), reads=list(base.reads), guards=list(base.guards),
                outputs=outputs, generic=generic, max_fires=base.max_fires,
                provenance={**base.provenance, "x": x, **({OPEN: "x"} if option.get("open") else {})},
            ))
        return out

    def copy_variants(self, base: Transition, side: str, name: str, definition: Mapping[str, Any]) -> list[
            Transition]:
        """A creature that may enter as a copy of a creature its controller has (a replacement
        `copyEnteringPermanent` on its entering, with an optional choice of the creature): one
        cast per creature kind of mine its filter accepts, which enters as one more creature of
        that kind (its body, its enter triggers' arcs; the triggers' choices are left out); and
        the cast that copies nothing, which enters as itself. A copy that dies goes to the
        graveyard as the card it copied: not told apart."""
        choice = _entry_copy(definition)
        if choice is None or (side, name) not in self.net.kinds:
            return [base]
        for part in _entry_copy_unread(definition):
            self.net.unclassified[f"entersAsCopy:{part}"] += 1
        stays = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES} | \
            {f"{count}:{side}" for count in ("perms", "creatures", "artifacts", "lands")} | \
            {place for place, _ in self.net.cards.get(f"{side}:{name}", {}).get("presence", [])}
        own = [arc for arc in base.outputs if arc[0] not in stays]
        out = [base]  # it copies nothing: it enters as itself (with no toughness, it dies: `zero_toughness_dies`)
        for (q, kind), info in sorted(self.net.kinds.items()):
            copied = self.definition_of(side, kind, info)
            if q != side or kind in (*UNKNOWN_KINDS, name) or info.get("parents") or copied is None or \
                    not self._matches(copied, choice):
                continue
            enters, taken = self.enter_arcs(side, kind, copied), list[tuple[str, Expr]]()
            for ins, outs, _ in [] if self._quiet else self.etb.get(f"{side}:{kind}", []):
                enters, taken = [*enters, *outs], [*taken, *ins]
            out.append(Transition(
                f"{base.id}~copy:{kind}", base.kind, base.side, base.card, f"{base.label}, as a copy of {kind}",
                inputs=[*base.inputs, *taken], reads=list(base.reads),
                guards=[*base.guards, _present(side, kind)], outputs=[*own, *enters],
                generic=base.generic, max_fires=base.max_fires, provenance={**base.provenance, "copies": kind}))
        return out

    def _spell_counters(self, t: Transition, side: str, definition: Mapping[str, Any]) -> list[Transition]:
        out = [t]
        for rule in definition.get("rules") or []:
            if isinstance(rule, Mapping) and rule.get("kind") == "spellAbility" and self._puts_on_creatures(rule):
                out = [variant for one in out for variant in self.counter_variants(one, side, rule)]
        return out

    def _puts_on_creatures(self, rule: Mapping[str, Any]) -> bool:
        """Whether `counter_variants` may change a move of `rule`: its effects put counters or a
        regeneration shield. Read once per rule (asked for each of a spell's moves)."""
        from .cast_profile import _walk

        known = self._putting.get(id(rule))
        if known is None:
            puts = any(e.get("kind") in {"putCounters", "installRegenerationShield"} for e in _walk(rule.get("effects")))
            known = self._putting[id(rule)] = (rule, puts)  # (the rule kept: its id stays its own)
        return known[1]

    def conditioned(self, t: Transition, side: str, name: str,
                    picks: list[tuple[Mapping[str, Any], str, str]], permanent: bool = True) -> list[
            tuple[Transition, list[tuple[Mapping[str, Any], str, str]]]]:
        """A permanent's enter triggers that check a condition (`etb_if`): one entering where the
        condition holds (guarded, with the trigger's arcs) and one where it does not (without)."""
        if not permanent or self._quiet:
            return [(t, picks)]
        cases = [(t, list(picks))]
        for (ins, outs, more), (place, least) in self.etb_if.get(f"{side}:{name}", []):
            if place == WAS_CAST:
                # "if you cast it": what the card's own cast does, and no other way in
                if t.kind == "cast" and t.card == name:
                    for case, case_picks in cases:
                        case.inputs += ins
                        case.outputs += outs
                        case_picks += more
                continue
            split = []
            for case, case_picks in cases:
                met = Transition(
                    f"{case.id}+if", case.kind, case.side, case.card, f"{case.label} (condition met)",
                    inputs=[*case.inputs, *ins], reads=list(case.reads),
                    guards=[*case.guards, Guard(place, ">=", const(least))],
                    outputs=[*case.outputs, *outs], generic=case.generic, max_fires=case.max_fires,
                    provenance={**case.provenance, "condition": place},
                )
                case.guards.append(Guard(place, "<=", const(least - 1)))
                split += [(case, case_picks), (met, [*case_picks, *more])]
            cases = split
        return cases

    def land_play(self, side: str, name: str, definition: Mapping[str, Any], *, card: str | None = None,
                  zone: str = "hand") -> None:
        sources: list[tuple[str, list[tuple[str, Expr]]]] = [(zone, [])]
        if zone == "hand" and self.permissions.get(f"landsFromGraveyard:{side}"):
            sources.append(("gy", [(self.permissions[f"landsFromGraveyard:{side}"], const(1))]))
        quiet, always = self._quiet_places(side, name, side, land=True) if \
            self.etb.get(f"{side}:{name}") or self.etb_if.get(f"{side}:{name}") else ([], False)
        for zone, extra_reads in sources:
            for silent in (False, True) if quiet and not always else (always,):
                t = Transition(
                    f"play:{side}:{name}{PLAYED_FROM[zone]}{'~quiet' if silent and not always else ''}",
                    "land", side, name, f"{side} plays {name}",
                    inputs=[(f"{zone}:{side}:{card or name}", const(1)), (f"{zone}:{side}", const(1)),
                            (f"landDrops:{side}", const(1))],
                    reads=[(sorcery_window(side), const(1)), *extra_reads],
                    outputs=self.enter_arcs(side, name, definition),
                    provenance={"card": name, "path": "typeLine",
                                **({"faceOf": card} if card and card != name else {})},
                )
                if quiet and not always:
                    # its enter triggers fire only while no suppression is there (`_quiet_places`)
                    t.guards.append(self._quiet_guards(quiet)[1 if silent else 0])
                picks: list[tuple[Mapping[str, Any], str, str]] = []
                for ins, outs, more in [] if silent else self.etb.get(f"{side}:{name}", []):
                    t.inputs += ins
                    t.outputs += outs
                    picks += more
                self._quiet = silent
                try:
                    cases = self.conditioned(t, side, name, picks)
                finally:
                    self._quiet = False
                for case, case_picks in cases:
                    for transition in self.expand_picks(case, case_picks):
                        self.net.add(transition)
