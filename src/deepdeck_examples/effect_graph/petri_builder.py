"""Net builder, top layer: the build order, and `build_petri_net`.

`NetBuilder.build` calls every rule family's passes in the order the net needs: card places,
statics (they change casts), triggers and abilities, casts, the control net.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .cast_steps import Classes, split
from .petri_build_batches import BatchBuilder
from .petri_ir import (
    _animation,
    _damage_lifegain,
    _is_type,
    _keywords,
    _power,
    _split_faces,
    _toughness,
    _x_entering,
)
from .petri_kinds import (
    ANIMATED,
    COMBAT_KEYWORDS,
    LIFE_ON_DAMAGE,
    UNKNOWN_KINDS,
    in_play_places,
    register_kind,
)
from .petri_net import BIG_GUARD, Lin, PetriNet, merge_duplicates
from .petri_turn import add_control_net


class NetBuilder(BatchBuilder):
    """Compiles two decklists (with their Engine `rules`) into a `PetriNet`, through the v1 graph."""

    unsplit: set[str]
    """The casts that could not be held as steps (`cast_steps.split`): the net lacks variants of theirs."""

    def build(self) -> PetriNet:
        """Order: card places, statics (they change casts), triggers and abilities, casts, control."""
        for side in ("me", "opponent"):
            for name in self.definitions[side]:
                self.card_places(side, name)
                definition = self.definitions[side][name]
                self.net.cards[f"{side}:{name}"] = {"presence": [], "power": _power(definition),
                                                    "creature": _is_type(definition, "Creature"),
                                                    "land": _is_type(definition, "Land"),
                                                    "rules": [r for r in definition.get("rules") or []
                                                              if isinstance(r, Mapping)]}
                if _is_type(definition, "Creature") and not _split_faces(definition) and \
                        name not in self.borrowed[side]:  # its faces are the kinds; a borrowed card has none
                    register_kind(self.net, side, name, power=_power(definition) if _x_entering(definition)
                                  else _entering_power(definition),
                                  toughness=_toughness(definition), keywords=_keywords(definition))
                    if definition.get("transformedFrom"):
                        self.net.kinds[(side, name)]["card"] = str(definition["transformedFrom"])  # dies as its card
                    elif name in self.pieces[side] or definition.get("isToken") or \
                            "Token" in str(definition.get("typeLine") or "").split():
                        # a token: no card goes to a zone, and it ceases to exist there (CR 111.7)
                        self.net.kinds[(side, name)].update(cardCopy=False, token=True)
                    elif name in self.faces[side]:
                        self.net.kinds[(side, name)]["card"] = self.faces[side][name]  # a face dies as its card
                elif (animation := _animation(definition)) is not None and name not in self.borrowed[side]:
                    # a land (or artifact) that becomes a creature until end of turn: a kind of its
                    # own, the permanent again in cleanup (`base`)
                    _, power, toughness, keywords = animation
                    creature = register_kind(self.net, side, name + ANIMATED, power=power, toughness=toughness,
                                             keywords=keywords, card=name)
                    self.net.kinds[(side, creature)].update(base=name, animated=True)
            for unknown in UNKNOWN_KINDS:
                register_kind(self.net, side, unknown, power=0.0, toughness=1.0)
        self.copy_token_kinds()
        self.base_kinds = frozenset(self.net.kinds)
        for (side, kind), info in self.seed_kinds.items():
            if (side, kind) not in self.net.kinds:
                register_kind(self.net, side, kind, power=info["power"], toughness=info["toughness"],
                              keywords=info["keywords"], card=info.get("card"))
                self.net.kinds[(side, kind)].update(info)
        self.etb = defaultdict(list)
        self.etb_if = defaultdict(list)
        self.untapped_lands = set()
        self.evoked = []
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                for rule in definition.get("rules") or []:
                    if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility":
                        self.statics.append((side, name, rule))
        self.classify_statics()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                if any(_damage_lifegain(r) for r in definition.get("rules") or []):
                    # "whenever enchanted creature deals damage, you gain that much life": a keyword
                    # of the creature it enchants (`LIFE_ON_DAMAGE`), read in combat as lifelink
                    self.net.families["attached:lifeOnDamage"] += 1
                    self.attached.setdefault(f"{side}:{name}", {"power": 0.0, "toughness": 0.0, "keywords": set()})[
                        "keywords"].add(LIFE_ON_DAMAGE)
        for key, attached in sorted(self.attached.items()):
            side, name = key.split(":", 1)
            if _is_type(self.definitions[side].get(name) or {}, "Equipment") and \
                    (attached["power"] or attached["toughness"]):
                self.net.equipment[(side, name)] = {
                    "power": attached["power"], "toughness": attached["toughness"],
                    # the combat keywords it gives move with it (haste only lifts summoning sickness)
                    "keywords": tuple(sorted(k for k in attached["keywords"] if k in COMBAT_KEYWORDS and k != "haste"))}
        self.watch_enters()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") == "triggeredAbility" and not _damage_lifegain(rule):
                        self.trigger(side, name, index, rule)
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    kind = rule.get("kind")
                    if kind == "manaAbility":
                        self.mana_ability(side, name, index, rule, definition)
                    elif kind == "activatedAbility":
                        self.activated(side, name, index, rule)
                    elif kind == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "equip":
                        self.equip(side, name, index, rule["ability"])
                    elif kind == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "cycling":
                        # an ability activated from the hand: its mana cost, discarding the card, its
                        # effects (CR 702.29a)
                        ability = rule["ability"]
                        self.activated(side, name, index, {
                            **ability, "kind": "activatedAbility",
                            "costs": [*([ability["cost"]] if isinstance(ability.get("cost"), Mapping) else []),
                                      *(ability.get("costs") or [])]})
                if _is_type(definition, "Land"):
                    self.basic_mana(side, name, definition, rules)
        self.casts()
        self.animated_variants()
        self.installed_triggers()
        self.owed_pick_moves()
        self.picked_enters()
        self.returned_auras()
        self.granted_abilities()
        self.granted_returns()
        self.copies_for_each_target()
        self.named_searches()
        self.derived_abilities()
        self.fights()
        self.untargetable_targets()
        self.blank_moves()
        self.prowess()
        self.equipment_moves()
        self.exile_instead()
        self.sweeps()
        self.destroy_each()
        self.add_land_untaps()
        self.poison_grants()
        self.kind_colors()
        self.graveyard_types()
        add_control_net(self.net)
        self.blocked_targets()
        self.sweep_fates()
        self.convoke_taps()
        self.blocked_attacker_shrinks()
        self.blocked_grants()
        self.proliferates()
        self.sagas()
        self.edicts()
        self.attack_restrictions()
        self.power_block_restrictions()
        self.regenerations()
        self.zero_toughness_dies()
        self.damage_leaves()
        self.damage_regenerations()
        self.dooms()
        self.aura_links()
        self.aura_abilities()
        self.attached_activation_prohibitions()
        self.auras_fall()
        self.auras_leave()
        self.count_bonuses()
        self.artifacts_leave()
        self.permanent_counters_leave()
        self.anthems_leave()
        self.suppressions_leave()
        self.left_this_turn()
        self.activation_gates()
        self.riots()
        keepable = self.keepable_spells()
        self.held_paid_activations()  # before a cost that sets off a trigger splits the move
        self.held_targets()
        self.kept_spells(keepable)
        self.copy_stack_items(keepable)
        self.held_activations()
        self.exile_returns()
        self.graveyard_enter_returns()
        self.until_returns()
        self.draws_at_once()
        self.evoke_waits()
        self.discard_requests()
        self.dredges()
        self.delayed_exile_moves()
        self.undying_returns()
        self.persist_returns()
        self.damage_signals()
        self.delayed_return_moves()
        self.leaving_kinds()
        self.zone_change_signals()
        self.attached_death_signals()
        self.granted_return_deaths()
        self.riots()  # the returns made since
        self.installed_signals()
        self.combat_signals()
        self.life_gain_bonuses()
        self.player_signals()
        self.library_seen_leaves()
        self.milled_names()
        self.known_library_order()
        self.unseen_draws()
        self.forced_triggers()
        self.attach_at_once()
        self.untaps_at_once()
        self.colors_spent_counters()
        self.own_discards_named()
        self.target_controller_draws()
        self.targeted_pumps()
        self.walkers_die()
        self.self_pumps_shared()
        self.turn_bonuses_leave()
        self.lost_players_triggers()
        self.delves()
        self.attacks_declared_first()
        self.conditions_read_after_costs()
        self.auras_follow()
        self.marks_follow()
        self.generic_splits()
        self.life_gain_prohibited()
        for guard, side, card, present in self._presence_guards:
            guard.rhs = self._presence_rhs(side, card, present)  # every kind of the card now known
        self.host_guards()
        for guard, side, kind, n in self._count_guards:
            # its creatures in play, blocked attackers in their pair places included
            others = [p for p in in_play_places(self.net, side, kind) if p != guard.place]
            guard.rhs = Lin(n, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD)
        self.draw_signals()
        self.holds_that_matter()
        self.stack_waits()
        self.draws_atomic()
        self.event_objects_kept()
        self.trigger_batches()
        self.bonuses_leave()
        self.unsplit = split(self.net, self.cast_plans)
        merge_duplicates(self.net)
        self.cost_asks()
        self.net.builder_base_kinds = self.base_kinds
        return self.net


def build_petri_net(deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = (),
                    *, zero_test_library: bool = False, known_depth: int = 0) -> PetriNet:
    """Pure function: two compiled decklists (with Engine `rules`) to an executable Petri net.
    `deck_a` is side "me", `deck_b` side "opponent".

    The creature kinds form a lattice: a card's kind, and the kinds derived from it (a keyword
    granted, an Aura's keywords, a stolen creature), each knowing its parents (`lineage`). A move
    that enumerates kinds (a target, a grant, a sweep) must see every kind of the lattice, but a
    derived kind is made while some move is expanded, possibly after a move that enumerated the
    kinds. So the net is built again with the kinds the last build made, until no build makes a
    new one (at most `KIND_PASSES` builds).

    `known_depth`: how many cards on top of a library the net keeps known in order, at least
    `KNOWN_DEPTH` and at most `KNOWN_DEPTH_CAP` (`known_library_depth` reads it from a decision)."""
    seed: dict[tuple[str, str], Mapping[str, Any]] | None = None
    whole: dict[str, str] = {}
    classes: dict[str, Classes] = {}
    tries: Counter[str] = Counter()
    again = KIND_PASSES - 1
    while True:
        builder = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, seed_kinds=seed,
                             known_depth=known_depth)
        builder.whole_casts, builder.cast_classes = frozenset(whole), dict(classes)
        net = builder.build()
        known = set(seed) if seed is not None else set(net.builder_base_kinds)
        classes.update({name: p.found for name, p in builder.cast_plans.items()})
        if again and not set(net.kinds) <= known:
            again -= 1
            seed = {key: dict(info) for key, info in net.kinds.items()}
        elif not builder.unsplit:
            net.whole_casts = whole
            return net
        else:
            # a cast that could not be held as steps: once more with the classes this build found,
            # if its variants were chosen by others, then with every variant of it
            tries.update(builder.unsplit)
            whole.update((name, builder.cast_plans[name].why) for name in sorted(builder.unsplit) if tries[name] > 2
                         or builder.cast_plans[name].classes == builder.cast_plans[name].found)


KIND_PASSES = 3
"""Builds of a net at most (`build_petri_net`): the first makes the derived kinds, the next see
them all; a third covers a kind derived from one only the second made."""


def _entering_power(definition: Mapping[str, Any]) -> float:
    """Printed power, plus the counters it enters with at its best X (as the v1 graph's clock)."""
    from .cast_profile import entering_options

    printed = _power(definition)
    options = entering_options(definition)
    return max(0.0, printed + max(float(o["power"]) for o in options)) if options else printed
