"""Net builder, top layer: the build order, and `build_petri_net`.

`NetBuilder.build` calls every rule family's passes in the order the net needs: card places,
statics (they change casts), triggers and abilities, casts, the control net.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from . import numbers
from .graph import other
from .petri_build_core import _counters_entered_with
from .petri_build_legends import LegendsBuilder
from .petri_build_locks import LocksBuilder
from .petri_ir import (
    _animation,
    _counter_lock,
    _damage_lifegain,
    _earthbent,
    _effect_paths,
    _free_lock,
    _is_type,
    _keywords,
    _own_counter,
    _power,
    _split_faces,
    _toughness,
    _untaps_entered,
    _x_entering,
)
from .petri_kinds import (
    ANIMATED,
    COMBAT_KEYWORDS,
    EARTH,
    LIFE_ON_DAMAGE,
    UNKNOWN_KINDS,
    in_play_places,
    register_kind,
)
from .petri_net import BIG_GUARD, Least, Lin, PetriNet, Transition, merge_duplicates
from .petri_turn import add_control_net
from .petri_zones import COMBAT_ZONES


class NetBuilder(LocksBuilder, LegendsBuilder):
    """Compiles two decklists (with their Engine `rules`) into a `PetriNet`, through the v1 graph."""

    def graveyards_exiled(self) -> None:
        """A whole graveyard exiled ("exile all graveyards", "exile target player's graveyard"): every card of it
        leaves, however many there are, on the move that resolves the ability."""
        for t in self.net.transitions.values():
            if t.side is None or t.card is None or t.kind not in {"activate", "trigger", "cast", "resolve"}:
                continue
            rules = (self.definitions.get(t.side, {}).get(t.card) or {}).get("rules") or []
            players = _graveyards_exiled(rules, t)
            for read in [arc for arc in t.inputs if arc[0] in {f"gy:{q}" for q in self.net.players}
                         and isinstance(arc[1], Least)] if players else []:
                # the graph reads the effect as one card exiled from each graveyard it may be (a
                # cost's arc is no `Least`)
                t.inputs.remove(read)
                one = next((arc for arc in t.outputs if arc[0] == read[0].replace("gy:", "exile:")), None)
                if one is not None:
                    t.outputs.remove(one)
            for player in players:
                sides = {"eachPlayer": ("me", "opponent"), "controllerOf": (t.side,),
                         "opponentsOf": (other(t.side),)}.get(player) or (t.provenance.get("targetPlayer") or other(t.side),)
                for q in sides:
                    held = [p for p in self.net.places if p.startswith(f"gy:{q}:")]
                    t.resets += [p for p in held if p not in t.resets]
                    if (move := (f"gy:{q}", f"exile:{q}")) not in t.transfers and all(p in self.net.places for p in move):
                        t.transfers.append(move)

    def combat_is_over(self) -> None:
        """Drop the moves that can never be made: a sorcery on an attacking or a blocking creature."""
        for name in [name for name, t in self.net.transitions.items() if _never_in_a_main_phase(t)]:
            del self.net.transitions[name]

    def build(self) -> PetriNet:
        """Order: card places, statics (they change casts), triggers and abilities, casts, control."""
        for side in ("me", "opponent"):
            for name in self.definitions[side]:
                self.card_places(side, name)
                definition = self.definitions[side][name]
                for _, node in _effect_paths(definition.get("rules") or [], "rules"):
                    # its own counters, there before any ability counts them (a trigger may come before the ability
                    # that puts them)
                    if (own := _own_counter(node)) is not None:
                        self.net.place(f"pctr:{side}:{name}:{own}", "counter", side)
                    if node.get("kind") == "grantPlayerProtection" and node.get("from") == ["everything"]:
                        self.protections(side)  # (there before any damage is read)
                self.net.cards[f"{side}:{name}"] = {"presence": [], "power": _power(definition),
                                                    "creature": _is_type(definition, "Creature"),
                                                    "land": _is_type(definition, "Land"),
                                                    "rules": [r for r in definition.get("rules") or []
                                                              if isinstance(r, Mapping)]}
                if _is_type(definition, "Creature") and not _split_faces(definition) and \
                        name not in self.borrowed[side]:  # its faces are the kinds; a borrowed card has none
                    register_kind(self.net, side, name, power=_power(definition) if _x_entering(definition)
                                  else _entering_power(definition),
                                  toughness=_toughness(definition) + sum(n if c == "+1/+1" else -n for c, n in
                                                                         _counters_entered_with(definition, sizes=True)),
                                  keywords=_keywords(definition))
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
            if any(_earthbent(rule) is not None for definition in self.definitions[side].values()
                   for rule in definition.get("rules") or [] if isinstance(rule, Mapping)):
                for name, definition in self.definitions[side].items():
                    if _is_type(definition, "Land") and not _is_type(definition, "Creature") and name not in self.borrowed[side]:
                        register_kind(self.net, side, name + EARTH, power=0.0, toughness=0.0, keywords=("haste",), card=name)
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
                    (attached["power"] or attached["toughness"] or attached["keywords"]):
                self.net.equipment[(side, name)] = {
                    "power": attached["power"], "toughness": attached["toughness"],
                    # the combat keywords it gives move with it (haste only lifts summoning sickness)
                    "keywords": tuple(sorted(k for k in attached["keywords"] if k in COMBAT_KEYWORDS and k != "haste")),
                    "hasty": "haste" in attached["keywords"]}
        self.watch_enters()
        self.watch_created_triggers()
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") == "triggeredAbility" and not _damage_lifegain(rule) and \
                            _counter_lock(rule) is None and _free_lock(rule) is None and not _untaps_entered(rule):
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
        self.given_land_types()
        self.casts()
        self.granted_flashbacks()
        self.given_casts()
        self.play_exiled()
        self.entry_discards()
        self.animated_variants()
        self.installed_triggers()
        self.owed_pick_moves()
        self.recast_casts()
        self.picked_enters()
        self.granted_abilities()
        self.granted_returns()
        self.copies_for_each_target()
        self.named_searches()
        self.derived_abilities()
        self.fights()
        self.untargetable_targets()
        self.searches_of_the_target()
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
        self.turn_draws()
        add_control_net(self.net)
        self.time_counters()
        self.later_triggers()
        self.target_mana_values()
        self.converge_targets()
        self.blocked_targets()
        self.sweep_fates()
        self.convoke_taps()
        self.blocked_attacker_shrinks()
        self.blocked_grants()
        self.proliferates()
        self.sagas()
        self.land_copies()
        self.amasses()
        self.earthbends()
        self.tapped_creature_mana()
        self.sacrifices_asked()
        self.edicts()
        self.offered_sacrifices()
        self.attack_restrictions()
        self.power_block_restrictions()
        self.regenerations()
        self.zero_toughness_dies()
        self.damage_leaves()
        self.damage_regenerations()
        self.dooms()
        self.legend_rule()
        self.aura_links()
        self.aura_abilities()
        self.attached_activation_prohibitions()
        self.chosen_names()
        self.auras_fall()
        self.auras_leave()
        self.count_bonuses()
        self.artifacts_leave()
        self.permanent_counters_leave()
        self.anthems_leave()
        self.suppressions_leave()
        self.chosen_names_leave()
        self.left_this_turn()
        self.activation_gates()
        self.free_cost_gates()
        self.mana_while()
        self.mana_counted()
        self.emptied_sources()
        self.stay_tapped()
        keepable = self.keepable_spells()
        self.held_targets()
        self.kept_spells(keepable)
        self.copy_stack_items(keepable)
        self.held_activations()
        self.exile_returns()
        self.graveyard_enter_returns()
        self.until_returns()
        self.draws_at_once()
        self.targeting_paid()
        self.discard_requests()
        self.put_back_requests()
        self.look_requests()
        self.dig_requests()
        self.turned_by_digs()
        self.given_first()
        self.exiled_first()
        self.damage_dealt()
        self.own_entries()
        self.counted_entries()
        self.enters_attached()
        self.owed_picks_first()
        self.player_protection()
        self.dredges()
        self.delayed_exile_moves()
        self.undying_returns()
        self.persist_returns()
        self.targeted_signals()
        self.damage_signals()
        self.delayed_return_moves()
        self.delayed_flicker_moves()
        self.earth_returns()
        self.leaving_kinds()
        self.zone_change_signals()
        self.attached_death_signals()
        self.granted_return_deaths()
        self.installed_signals()
        self.combat_signals()
        self.life_gain_bonuses()
        self.player_signals()
        self.repeated_processes()
        self.library_seen_leaves()
        self.milled_names()
        self.known_library_order()
        self.from_elsewhere()
        self.graveyard_arrivals()
        self.unseen_draws()
        self.triggered_untaps()
        self.forced_triggers()
        self.countered_triggers()
        self.attach_at_once()
        self.untaps_at_once()
        self.annihilators()
        self.symbol_ways()
        self.colors_spent_counters()
        self.sunbursts()
        self.own_discards_named()
        self.target_controller_draws()
        self.targeted_pumps()
        self.walkers_die()
        self.self_pumps_shared()
        self.lost_players_triggers()
        self.flashback_targets()
        self.offers_paid()
        self.delves()
        self.manaless_casts()
        self.graveyard_leave_counters()
        self.attacks_declared_first()
        self.conditions_read_after_costs()
        self.marks_follow()
        self.read_flags()
        self.enters_tapped()
        self.untaps_entered()
        self.life_gain_prohibited()
        for guard, side, card, present in self._presence_guards:
            guard.rhs = self._presence_rhs(side, card, present)  # every kind of the card now known
        for guard, side, kind, n in self._count_guards:
            # its creatures in play, blocked attackers in their pair places included
            others = [p for p in in_play_places(self.net, side, kind) if p != guard.place]
            guard.rhs = Lin(n, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD)
        for guard, tally_side, tally_card, where, least in self._tally_guards:
            guard.rhs = self._tally_rhs(guard.place, tally_side, tally_card, where, least)
        self.draws_replaced()
        self.draw_signals()
        self.hunts_go_on()
        self.land_names()
        self.restricted_mana()
        self.mana_kept()
        self.searches_forgotten()
        self.counter_locks()
        self.locks()
        self.land_mana_replaced()
        self.free_locks()
        self.untap_locks()
        self.draw_locks()
        self.sources_in_play()
        self.legend_arrivals()
        self.stack_waits()
        self.draws_atomic()
        for side in self.net.players:
            # what a player gave up by its own plays, for a reading several turns long (`turn_tree`): no move reads it
            for own in ("paid", "drew"):
                self.net.place(f"{own}:{side}", "rule", side)
        self.graveyards_exiled()
        self.exiles_counted()
        self.own_attacks_counted()
        self.combat_is_over()
        self.whole_zones_left()
        merge_duplicates(self.net)
        numbers.attach(self.net)
        self.net.share_arcs()
        self.net.builder_base_kinds = self.base_kinds
        return self.net


def _graveyards_exiled(rules: Sequence[Any], t: Transition) -> list[str]:
    """Whose graveyards the ability this move resolves exiles whole: the kinds of player its rule names."""
    spell = t.kind in {"cast", "resolve"}
    if spell and (t.provenance.get("held") and t.kind == "cast" or t.provenance.get("ability") is not None):
        return []  # (a spell that waits on the stack does it as it resolves)
    found = []
    for index, rule in enumerate(rules):
        if not isinstance(rule, Mapping) or (rule.get("kind") != "spellAbility" if spell else
                                             str(t.provenance.get("ability")) != str(index)):
            continue
        chosen = str(t.provenance.get("mode"))
        for effect in [e for whole in rule.get("effects") or [] if isinstance(whole, Mapping) for e in (
                [whole] if (whole.get("condition") or {}).get("kind") != "selectionContains" else
                whole.get("then") or [] if str(whole["condition"].get("value")) == chosen else [])]:
            cards = effect.get("cards") if isinstance(effect, Mapping) and effect.get("kind") == "moveCards" else None
            if not isinstance(cards, Mapping) or cards.get("kind") != "cardsInZone":
                continue
            zone = cards.get("zone") or {}
            if zone.get("kind") == "graveyard" and not cards.get("where") and (effect.get("to") or {}).get("kind") == "exile":
                found.append(str((zone.get("players") or zone.get("player") or {}).get("kind")))
    return found


def _never_in_a_main_phase(t: Transition) -> bool:
    """A move made only in a main phase that takes a creature from where it is only during a combat."""
    return any(p.startswith("window:sorcery:") for p, _ in (*t.reads, *t.inputs)) and \
        any(p.split(":", 1)[0] in COMBAT_ZONES for p, _ in t.inputs)


def build_petri_net(deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = (),
                    *, zero_test_library: bool = False, known_depth: int = 0,
                    most: int | None = None) -> PetriNet:
    """Pure function: two compiled decklists (with Engine `rules`) to an executable Petri net.
    `deck_a` is side "me", `deck_b` side "opponent".

    The creature kinds form a lattice: a card's kind, and the kinds derived from it (a keyword
    granted, an Aura's keywords, a stolen creature), each knowing its parents (`lineage`). A move
    that enumerates kinds (a target, a grant, a sweep) must see every kind of the lattice, but a
    derived kind is made while some move is expanded, possibly after a move that enumerated the
    kinds. So the net is built again with the kinds the last build made, until no build makes a
    new one (at most `KIND_PASSES` builds).

    `known_depth`: how many cards on top of a library the net keeps known in order, at least
    `KNOWN_DEPTH` and at most `KNOWN_DEPTH_CAP` (`known_library_depth` reads it from a decision).
    `most`: `NetTooLarge` is raised as soon as a build has more transitions (before the duplicates merge)."""
    seed: dict[tuple[str, str], Mapping[str, Any]] | None = None
    builder = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, known_depth=known_depth)
    builder.net.most = most
    net = builder.build()
    for _ in range(KIND_PASSES - 1):
        known = set(seed) if seed is not None else set(net.builder_base_kinds)
        if set(net.kinds) <= known:
            break
        seed = {key: dict(info) for key, info in net.kinds.items()}
        graph = builder.graph
        net.transitions.clear()  # only its kinds are kept: its moves leave before the next ones are made
        del net, builder
        builder = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, seed_kinds=seed,
                             known_depth=known_depth, graph=graph)
        builder.net.most = most
        net = builder.build()
    from .petri_unread import answers, text_gaps, unmapped

    net.most = None
    net.unread = text_gaps([*deck_a, *deck_b])
    for told in (unmapped(builder.graph), answers([*deck_a, *deck_b])[0]):
        for name, parts in told.items():
            net.unread[name] = [*net.unread.get(name, []), *(part for part in parts if part not in net.unread.get(name, []))]
    return net


KIND_PASSES = 3
"""Builds of a net at most (`build_petri_net`): the first makes the derived kinds, the next see
them all; a third covers a kind derived from one only the second made."""


def _entering_power(definition: Mapping[str, Any]) -> float:
    """Printed power, plus the counters it enters with at its best X (as the v1 graph's clock)."""
    from .cast_profile import entering_options

    printed = _power(definition)
    options = entering_options(definition)
    return max(0.0, printed + max(float(o["power"]) for o in options)) if options else printed
