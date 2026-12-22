"""deepdeck-effect-graph/v2: the card effect graph as an executable Petri net.

Places hold tokens: resources per side (cards by name and zone, mana by colour, life lost, poison,
cards removed from the library, ...), rule parameters (land drops left, hand-size limit, attacks
left, once-per-turn uses), permissions and prohibitions put there by static abilities, the phase
token of the control net, and the `Alive` / `Lost` / `Victory` places of the end of the game.

Transitions are casts, land plays, mana and activated abilities, triggers, draws, the control net's
passes and the state-based losses. An arc's weight is an expression of the marking (coloured-net
style): a cost reducer lowers the generic weight of a cast by the number of its tokens.

The net is read from the v1 graph (`graph.build_effect_graph`, which walks the Engine IR with
`walker.py`): its ability nodes and their consumes / produces / moves / targets edges become arcs.
A few IR fields the v1 graph does not keep are read from the rule itself: activation costs (tap,
sacrifice itself), mana colours and the statics' modifiers, which this module sorts into four
families (permission, prohibition, cost, timing). Nothing here names a card.

Rules of the end of the game (the user's design):

- each player starts with 1 `Alive` token; a loss resets the loser's `Alive` and gives +1 to every
  player still alive; a player trades n `Alive` tokens (n players) for the `Victory` token;
- "you win the game" makes every opponent lose, so the cascade gives the winner n tokens;
- if all remaining players lose at once nobody reaches n: a draw, with no special rule;
- losses are monotone thresholds on counters that only grow (life lost >= starting life + life
  gained, poison >= 10, cards removed from the library >= its size and then a draw), never zero
  tests, so a relaxation that never removes tokens can still reach them.

Losses are urgent transitions (state-based actions): while one is enabled, nothing else fires.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import combinations
from typing import Any

from .petri_build_attachments import AttachmentsBuilder
from .petri_build_attachments import _enchant_filter as _enchant_filter
from .petri_build_attachments import _enchants_land as _enchants_land
from .petri_build_attachments import _per_attached_count as _per_attached_count
from .petri_build_attachments import _per_attachment as _per_attachment
from .petri_build_attachments import _sacrifices_when_unattached as _sacrifices_when_unattached
from .petri_build_core import BOUND_COUNTS as BOUND_COUNTS
from .petri_build_core import FUSED as FUSED
from .petri_build_core import _aura_granted_abilities as _aura_granted_abilities
from .petri_build_core import _back_face as _back_face
from .petri_build_core import _bindings as _bindings
from .petri_build_core import _fused_definition as _fused_definition
from .petri_build_core import _granted_abilities as _granted_abilities
from .petri_build_core import _namespaced as _namespaced
from .petri_build_core import _paid_x as _paid_x
from .petri_build_core import _pips as _pips
from .petri_build_core import _starting_loyalty as _starting_loyalty
from .petri_build_core import _types_accept as _types_accept
from .petri_build_counters import _condition_guards as _condition_guards
from .petri_build_counters import _target_conditions as _target_conditions
from .petri_build_counters import _target_player_edict as _target_player_edict
from .petri_build_effects import TARGET_EFFECTS as TARGET_EFFECTS
from .petri_build_effects import X_GATE as X_GATE
from .petri_build_effects import _delayed as _delayed
from .petri_build_effects import _delayed_exile_step as _delayed_exile_step
from .petri_build_effects import _departed_condition as _departed_condition
from .petri_build_effects import _paths as _paths
from .petri_build_effects import _targets_a_player as _targets_a_player
from .petri_build_effects import _unless_discard as _unless_discard
from .petri_build_effects import _x_gate as _x_gate
from .petri_build_mana import _chosen_color_amount as _chosen_color_amount
from .petri_build_mana import _counts_colors_spent as _counts_colors_spent
from .petri_build_statics import CARD_TYPES as CARD_TYPES
from .petri_build_statics import CONTINUOUS as CONTINUOUS
from .petri_build_statics import COSTS as COSTS
from .petri_build_statics import PERMISSIONS as PERMISSIONS
from .petri_build_statics import PROHIBITIONS as PROHIBITIONS
from .petri_build_statics import TIMING as TIMING
from .petri_build_statics import _card_types as _card_types
from .petri_build_statics import _conjuncts as _conjuncts
from .petri_build_statics import _counted as _counted
from .petri_build_statics import _counter_grant as _counter_grant
from .petri_build_statics import _object_sources as _object_sources
from .petri_build_statics import _own_card_count_guards as _own_card_count_guards
from .petri_build_statics import _own_grant as _own_grant
from .petri_build_statics import _poison_condition as _poison_condition
from .petri_build_statics import _smaller_cant_block as _smaller_cant_block
from .petri_build_targets import COMBAT_STATES as COMBAT_STATES
from .petri_build_targets import MAX_X_PICKS as MAX_X_PICKS
from .petri_build_targets import MAX_X_VARIANTS as MAX_X_VARIANTS
from .petri_build_targets import PAIRED_EFFECTS as PAIRED_EFFECTS
from .petri_build_targets import _becomes as _becomes
from .petri_build_targets import _combat_zones as _combat_zones
from .petri_build_targets import _conditional_at as _conditional_at
from .petri_build_targets import _exile_returns as _exile_returns
from .petri_build_targets import _without_combat as _without_combat
from .petri_build_zones import _granted_returns as _granted_returns
from .petri_build_zones import _library_effects as _library_effects
from .petri_build_zones import _named_search as _named_search
from .petri_combat import FIRST_STRIKE_PASS as FIRST_STRIKE_PASS
from .petri_combat import _add_blocked_pair as _add_blocked_pair
from .petri_combat import _add_blocking_deaths as _add_blocking_deaths
from .petri_combat import _add_helper as _add_helper
from .petri_combat import _add_trample_over as _add_trample_over
from .petri_combat import _can_block as _can_block
from .petri_combat import _counter_damage as _counter_damage
from .petri_combat import _deaths as _deaths
from .petri_combat import _dies as _dies
from .petri_combat import _doom as _doom
from .petri_combat import _gains_life as _gains_life
from .petri_combat import _player_damage as _player_damage
from .petri_combat import _strike_steps as _strike_steps
from .petri_combat import _to_graveyard as _to_graveyard
from .petri_combat import add_combat as add_combat
from .petri_combat import block_requirements as block_requirements
from .petri_combat import combat_pass_arcs as combat_pass_arcs
from .petri_combat import defender_of as defender_of
from .petri_combat import first_strikers_in_combat as first_strikers_in_combat
from .petri_combat import lasting_counters as lasting_counters
from .petri_combat import shielded as shielded
from .petri_ir import COLOR_LETTERS as COLOR_LETTERS
from .petri_ir import EVENT_AMOUNTS as EVENT_AMOUNTS
from .petri_ir import GRAVEYARD_CASTS as GRAVEYARD_CASTS
from .petri_ir import LEAVE_EVENTS as LEAVE_EVENTS
from .petri_ir import OPTIONAL_EFFECTS as OPTIONAL_EFFECTS
from .petri_ir import OWN_COUNTERS_ELSEWHERE as OWN_COUNTERS_ELSEWHERE
from .petri_ir import OWN_REMOVALS as OWN_REMOVALS
from .petri_ir import PERMANENT_TYPES as PERMANENT_TYPES
from .petri_ir import X_DECISION as X_DECISION
from .petri_ir import _animation as _animation
from .petri_ir import _blocks_only_flyers as _blocks_only_flyers
from .petri_ir import _controller_of_self as _controller_of_self
from .petri_ir import _copies_for_each_target as _copies_for_each_target
from .petri_ir import _creature_count_guards as _creature_count_guards
from .petri_ir import _creatures_may_match as _creatures_may_match
from .petri_ir import _damage_lifegain as _damage_lifegain
from .petri_ir import _definition as _definition
from .petri_ir import _destroys_damaged as _destroys_damaged
from .petri_ir import _events_this_turn as _events_this_turn
from .petri_ir import _is_type as _is_type
from .petri_ir import _keyword_abilities as _keyword_abilities
from .petri_ir import _keywords as _keywords
from .petri_ir import _kicked_branch as _kicked_branch
from .petri_ir import _kicker as _kicker
from .petri_ir import _kicker_branch as _kicker_branch
from .petri_ir import _kind_matches as _kind_matches
from .petri_ir import _main as _main
from .petri_ir import _mana_added as _mana_added
from .petri_ir import _mentions_x as _mentions_x
from .petri_ir import _modal_effects as _modal_effects
from .petri_ir import _node_at as _node_at
from .petri_ir import _number as _number
from .petri_ir import _own_counter as _own_counter
from .petri_ir import _permanent_types as _permanent_types
from .petri_ir import _power as _power
from .petri_ir import _selection_mode as _selection_mode
from .petri_ir import _shrink as _shrink
from .petri_ir import _spell_x as _spell_x
from .petri_ir import _split_faces as _split_faces
from .petri_ir import _target_controllers as _target_controllers
from .petri_ir import _target_decision as _target_decision
from .petri_ir import _target_pump as _target_pump
from .petri_ir import _token_key as _token_key
from .petri_ir import _toughness as _toughness
from .petri_ir import _walk_effects as _walk_effects
from .petri_ir import _x_entering as _x_entering
from .petri_ir import _x_in_costs as _x_in_costs
from .petri_kinds import ALL_MUST_BLOCK as ALL_MUST_BLOCK
from .petri_kinds import ANIMATED as ANIMATED
from .petri_kinds import BLOCKS_ONLY_FLYERS as BLOCKS_ONLY_FLYERS
from .petri_kinds import COLOR_WORDS as COLOR_WORDS
from .petri_kinds import COMBAT_KEYWORDS as COMBAT_KEYWORDS
from .petri_kinds import COUNTER_DAMAGE as COUNTER_DAMAGE
from .petri_kinds import DESTROYS_DAMAGED as DESTROYS_DAMAGED
from .petri_kinds import GRANTED as GRANTED
from .petri_kinds import LIFE_ON_DAMAGE as LIFE_ON_DAMAGE
from .petri_kinds import MADE_TOKEN as MADE_TOKEN
from .petri_kinds import MUST_BE_BLOCKED as MUST_BE_BLOCKED
from .petri_kinds import PROTECTION as PROTECTION
from .petri_kinds import RESTRICTIONS as RESTRICTIONS
from .petri_kinds import SELF_PUMP_COPIES as SELF_PUMP_COPIES
from .petri_kinds import SHOWN_KEYWORDS as SHOWN_KEYWORDS
from .petri_kinds import STACKED_PROTECTIONS as STACKED_PROTECTIONS
from .petri_kinds import UNKNOWN_KIND as UNKNOWN_KIND
from .petri_kinds import UNKNOWN_KINDS as UNKNOWN_KINDS
from .petri_kinds import UNKNOWN_TOKEN as UNKNOWN_TOKEN
from .petri_kinds import UNTARGETABLE as UNTARGETABLE
from .petri_kinds import _keyword_kind as _keyword_kind
from .petri_kinds import _land_aura_kind as _land_aura_kind
from .petri_kinds import _lasting as _lasting
from .petri_kinds import _present as _present
from .petri_kinds import _protection_choices as _protection_choices
from .petri_kinds import counted_kind as counted_kind
from .petri_kinds import derive_kind as derive_kind
from .petri_kinds import has_keyword as has_keyword
from .petri_kinds import in_play_places as in_play_places
from .petri_kinds import is_combat_keyword as is_combat_keyword
from .petri_kinds import lineage as lineage
from .petri_kinds import merged_keywords as merged_keywords
from .petri_kinds import power_of as power_of
from .petri_kinds import protected_colors as protected_colors
from .petri_kinds import protection_keyword as protection_keyword
from .petri_kinds import pumped_kind as pumped_kind
from .petri_kinds import register_kind as register_kind
from .petri_kinds import same_kind as same_kind
from .petri_kinds import toughness_left as toughness_left
from .petri_kinds import toughness_of as toughness_of
from .petri_marking import ONCE_PER_TURN_FLAGS as ONCE_PER_TURN_FLAGS
from .petri_marking import _aura_kinds as _aura_kinds
from .petri_marking import _card_name as _card_name
from .petri_marking import _combat_progress as _combat_progress
from .petri_marking import _first_strikes_only as _first_strikes_only
from .petri_marking import _granted as _granted
from .petri_marking import _held_links as _held_links
from .petri_marking import _hidden_card as _hidden_card
from .petri_marking import _incarnation as _incarnation
from .petri_marking import _live_power as _live_power
from .petri_marking import _live_toughness as _live_toughness
from .petri_marking import _stolen_aura_kind as _stolen_aura_kind
from .petri_marking import _used_this_turn as _used_this_turn
from .petri_marking import known_library_depth as known_library_depth
from .petri_marking import marking_from_decision as marking_from_decision
from .petri_net import APPROX_PREFIX as APPROX_PREFIX
from .petri_net import BIG_GUARD as BIG_GUARD
from .petri_net import ORDER as ORDER
from .petri_net import SCHEMA as SCHEMA
from .petri_net import Expr as Expr
from .petri_net import Guard as Guard
from .petri_net import Least as Least
from .petri_net import Lin as Lin
from .petri_net import PetriNet as PetriNet
from .petri_net import Place as Place
from .petri_net import Transition as Transition
from .petri_net import Unless as Unless
from .petri_net import _arc_difference as _arc_difference
from .petri_net import _bind_arcs as _bind_arcs
from .petri_net import _bind_expr as _bind_expr
from .petri_net import _expr_dict as _expr_dict
from .petri_net import _guard_difference as _guard_difference
from .petri_net import _input_takes as _input_takes
from .petri_net import _move_key as _move_key
from .petri_net import _pay_generic as _pay_generic
from .petri_net import _summed as _summed
from .petri_net import _transition_key as _transition_key
from .petri_net import carried as carried
from .petri_net import carried_const as carried_const
from .petri_net import const as const
from .petri_net import dead_places as dead_places
from .petri_net import expr_reads as expr_reads
from .petri_net import mark_approximate as mark_approximate
from .petri_net import merge_duplicates as merge_duplicates
from .petri_net import net_summary as net_summary
from .petri_net import tokens as tokens
from .petri_turn import POISON as POISON
from .petri_turn import _set_phase as _set_phase
from .petri_turn import _step_pass as _step_pass
from .petri_turn import add_control_net as add_control_net
from .petri_turn import add_draws as add_draws
from .petri_turn import add_end_of_game as add_end_of_game
from .petri_turn import add_player_places as add_player_places
from .petri_turn import initial_marking as initial_marking
from .petri_turn import life_payable as life_payable
from .petri_turn import rules_net as rules_net
from .petri_zones import BATTLEFIELD_ZONES as BATTLEFIELD_ZONES
from .petri_zones import BIG as BIG
from .petri_zones import BONUS_ZONES as BONUS_ZONES
from .petri_zones import COLORS as COLORS
from .petri_zones import COMBAT_SCRATCH as COMBAT_SCRATCH
from .petri_zones import ENGINE_STEPS as ENGINE_STEPS
from .petri_zones import IDLE_ZONES as IDLE_ZONES
from .petri_zones import IN_PLAY_ZONES as IN_PLAY_ZONES
from .petri_zones import KNOWN_DEPTH as KNOWN_DEPTH
from .petri_zones import KNOWN_DEPTH_CAP as KNOWN_DEPTH_CAP
from .petri_zones import PRIORITY_MOVES as PRIORITY_MOVES
from .petri_zones import PRIORITY_STEPS as PRIORITY_STEPS
from .petri_zones import SACRIFICE_ZONES as SACRIFICE_ZONES
from .petri_zones import SORCERY_STEPS as SORCERY_STEPS
from .petri_zones import STEPS as STEPS
from .petri_zones import UNOFFERED_STEPS as UNOFFERED_STEPS
from .petri_zones import _mirrored_arcs as _mirrored_arcs
from .petri_zones import _mirrored_place as _mirrored_place
from .petri_zones import _other as _other
from .petri_zones import instant_window as instant_window
from .petri_zones import phase_place as phase_place
from .petri_zones import sorcery_window as sorcery_window

MAX_CHOSEN = 10
"""The largest number a variant chooses when only its controller's counters bound it."""
MAX_MODE_SETS = 16
"""The most casts of several modes at once read for a spell of "choose one or more" (`modal_casts`)."""
LAND_FILTER = {"kind": "cardTypeContains", "value": "Land"}


def _block_event(item: Any) -> tuple[str, Any, bool] | None:
    """A block event of this permanent's own (an `eventPattern` of the lemma "block" whose subject
    is the permanent itself): ("blockedBy", filter, once) for "whenever this becomes blocked by a
    creature" (one event per blocker, CR 509.3d; `once` for "by one or more"), ("blocks",
    filter, once) for "whenever this blocks (a creature)"; the filter is on the other creature.
    "Whenever this becomes blocked" (`permanentBecameBlocked` of itself, CR 509.3c: once, however
    many creatures block it) is ("blockedBy", None, True). None for another event."""
    if isinstance(item, Mapping) and item.get("kind") == "permanentBecameBlocked" and \
            (item.get("object") or {}).get("kind") == "self" and not item.get("where"):
        return "blockedBy", None, True
    if not isinstance(item, Mapping) or item.get("kind") != "eventPattern" or item.get("lemma") != "block":
        return None
    subject, counterpart = item.get("subject") or {}, item.get("counterpart") or {}
    if (subject.get("object") or {}).get("kind") != "self":
        return None
    if subject.get("role") == "attacker" and counterpart.get("role") == "blocker":
        return "blockedBy", counterpart.get("where"), bool(counterpart.get("oneOrMore"))
    if subject.get("role") == "blocker" and counterpart.get("role") in {None, "attacker"}:
        return "blocks", counterpart.get("where"), True
    return None


def _counterpart_as_player(node: Any, parent: Any = None) -> bool:
    """Whether every `combatCounterpart` in the effects is read for its player only ("that
    creature's controller"): the net does not name the creature."""
    if isinstance(node, Mapping):
        if node.get("kind") == "combatCounterpart":
            return isinstance(parent, Mapping) and parent.get("kind") in {"controllerOf", "ownerOf"}
        return all(_counterpart_as_player(v, node) for v in node.values())
    if isinstance(node, list):
        return all(_counterpart_as_player(v, parent) for v in node)
    return True


def _spell_target_sides(definition: Mapping[str, Any], caster: str) -> set[str]:
    """Whose creatures a spell's target may be (its `chooseTargets` candidates' controller)."""
    for rule in definition.get("rules") or []:
        for decision in ((rule.get("declaration") or {}).get("decisions") or []) if isinstance(rule, Mapping) else []:
            if isinstance(decision, Mapping) and decision.get("kind") == "chooseTargets":
                controller = (decision.get("candidates") or {}).get("controller")
                if not isinstance(controller, Mapping):
                    return {caster, _other(caster)}
                if controller.get("kind") in {"opponent", "opponentsOf"}:
                    return {_other(caster)}
                return {caster} if _controller_of_self(controller) else {caster, _other(caster)}
    return {caster, _other(caster)}


def _no_op(t: Transition) -> bool:
    """Whether firing `t` leaves every marking as it was: constant inputs and outputs that add up
    to the same tokens per place, nothing else moved."""
    if t.transfers or t.resets or t.max_fires is not None:
        return False
    taken, given = _summed(t.inputs), _summed(t.outputs)
    if any(w.constant() is None for _, w in (*taken, *given)):
        return False
    return {p: w.constant() for p, w in taken if w.constant()} == {p: w.constant() for p, w in given if w.constant()}


def _target_zones(variants: Sequence[Transition], base: Transition, q: str, kind: str,
                  pairs: Mapping[str, tuple[str, str]] | None = None) -> list[str]:
    """The battlefield places of the target `q:kind` that the variants of a move take or read, a
    blocked attacker's pair places (`pairs`, `PetriNet.pairs`) included."""
    present = {f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES} | \
        {pair for pair, attacker in (pairs or {}).items() if attacker == (q, kind)}
    return sorted({p for t in variants for p, _ in (*_arc_difference(t.inputs, base.inputs),
                                                     *_arc_difference(t.reads, base.reads)) if p in present})


def _zone_suffix(place: str, pairs: Mapping[str, tuple[str, str]]) -> str:
    """The id suffix of a move on a target found at `place`: none on the battlefield, else its
    zone, or the blockers of a blocked attacker's pair."""
    if place.startswith("bf:"):
        return ""
    return f"@blocked:{place.split(':', 3)[3]}" if place in pairs else f"@{place.split(':', 1)[0]}"


def _card_move_place(place: str, side: str, card: str) -> bool:
    """A place an instant's or sorcery's cast moves its own card through, not an effect of it: the
    spell count (storm), the zone it goes to and its card's place there."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name == card or name.startswith(card + "+") or not name and zone in {"gy", "exile", "adventure"}


def _own_place(place: str, side: str, card: str) -> bool:
    """A place of the move's own card (its zone, its counts, storm): what still happens when the
    move fizzles (CR 608.2b): a permanent enters, an instant goes to the graveyard."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name in {"", card} or bool(card) and name.startswith(card + "+")


class NetBuilder(AttachmentsBuilder):
    """Compiles two decklists (with their Engine `rules`) into a `PetriNet`, through the v1 graph."""

    def blocked_attacker_shrinks(self) -> None:
        """-X/-X that kills an attacking creature kills a blocked one too (CR 704.5f): a blocked
        attacker waits in its pair place (`pair:`, `add_combat`), not with the unblocked ones
        (`atk`). Per such lethal variant, one per pair place of its kind: it takes the pair (no
        more strikes from it) and one of the kind's blocked attackers, as its death of damage
        does. Run once combat is made."""
        for t in list(self.net.transitions.values()):
            if t.provenance.get("effect") != "modifyPowerToughness" or t.id not in self.target_bases:
                continue
            at = next((i for i, (p, _) in enumerate(t.inputs) if p.startswith("atk:")), None)
            if at is None:
                continue
            _, q, kind = t.inputs[at][0].split(":", 2)
            blocked = f"blockedKind:{q}:{kind}"
            for pair in sorted(p for p, attacker in self.net.pairs.items() if attacker == (q, kind)):
                variant = replace(
                    t, id=f"{t.id}#blocked:{pair.split(':', 3)[3]}", label=f"{t.label} (blocked)",
                    inputs=[*t.inputs[:at], (pair, const(1)), *t.inputs[at + 1:],
                            (blocked, Least(const(1), tokens(blocked)))],
                    reads=list(t.reads), guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets),
                    transfers=list(t.transfers), provenance={**t.provenance, "blocked": pair})
                self.net.add(variant)
                self.target_bases[variant.id] = self.target_bases[t.id]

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
                variants.append(("", [(window, const(1))], [], definition.get("manaCost")))
                if profile["timing"] != "instant":
                    for source, place in self.flash.get(side, []):
                        if self._matches(definition, source):
                            variants.append(("@flash", [(instant_window(side), const(1)), (place, const(1))], [],
                                             definition.get("manaCost")))
                            break
                for alt_index, alt in enumerate(profile.get("alternativeCosts") or []):
                    extra: list[tuple[str, Expr]] = []
                    if alt.get("exileFromHand"):
                        extra += [(f"hand:{side}", const(1))]
                    mana = alt.get("mana") or {}
                    cost = "".join(f"{{{c}}}" * n for c, n in (mana.get("pips") or {}).items())
                    cost += f"{{{mana.get('generic')}}}" if mana.get("generic") else ""
                    variants.append((f"@alt{alt_index}", [(window, const(1))], extra, cost or "{0}"))
                    if alt.get("life"):
                        variants[-1] = (variants[-1][0], variants[-1][1], variants[-1][2] +
                                        [("life", const(alt["life"]))], variants[-1][3])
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
        after (back to the graveyard with retrace). Escape's "exile N other cards" and a discard
        are extra inputs on the graveyard or hand counts."""
        single = ability.get("cost")
        costs: list[Mapping[str, Any]] = [single] if isinstance(single, Mapping) else []
        costs += [c for c in ability.get("costs") or [] if isinstance(c, Mapping)]
        mana_cost: Any = definition.get("manaCost")
        extra: list[tuple[str, Expr]] = []
        for cost in costs:
            if cost.get("kind") == "payMana":
                mana_cost = cost.get("manaCost")
            elif cost.get("kind") in {"exileCard", "exileCards"}:
                count = self.quantity(cost.get("count"), side) if cost.get("count") is not None else const(1)
                extra.append((f"gy:{side}", count))
                self.net.place(f"exile:{side}", "zone", side)
            elif cost.get("kind") in {"discardCard", "discardCards"}:
                extra.append((f"hand:{side}", const(1)))
            elif cost.get("kind") == "payLife":
                extra.append(("life", self.quantity(cost.get("amount"), side)))
        if kind in {"jumpStart", "graveyardCastWithDiscard"} and not any(p == f"hand:{side}" for p, _ in extra):
            extra.append((f"hand:{side}", const(1)))
        self.cast(side, name, definition, f"@{kind}", [(window, const(1))], extra, mana_cost, zone="gy",
                  after=GRAVEYARD_CASTS[kind])

    def modal_casts(self, side: str, name: str, definition: Mapping[str, Any], suffix: str,
                    reads: list[tuple[str, Expr]], extra: list[tuple[str, Expr]], mana_cost: Any,
                    choice: tuple[str, list[str], int, int], *, zone: str, after: str, card: str | None,
                    kicker: tuple[str, bool, Any] | None = None) -> None:
        """"Choose one or more" (CR 700.2): one cast per mode, with that mode's effects only, and
        one per set of several modes, up to the most the spell lets its caster choose, with the
        effects of each mode chosen. Escalate makes each mode beyond the first cost its cost once
        more (CR 702.120a), read from the IR. Branching stays bounded: a set joins only modes that
        change something the net reads (an effect the walker gives, a keyword granted), at most
        `MAX_MODE_SETS` sets. An escalate cost the net cannot pay leaves the one-mode casts only."""
        decision, options, least, most = choice
        sets: list[tuple[str, ...]] = [(mode,) for mode in options] if least <= 1 else []
        escalate = self._escalate_cost(side, definition)
        if escalate is not None:
            useful = [mode for mode in options if self._mode_reads(side, name, definition, decision, mode)]
            sets += [chosen for k in range(max(2, least), min(most, len(useful)) + 1)
                     for chosen in combinations(useful, k)][:MAX_MODE_SETS]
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
        choice = _mode_choice(rules) if self._only_mode is None else None
        if choice is not None:
            self.modal_casts(side, name, definition, suffix, reads, extra, mana_cost, choice,
                             zone=zone, after=after, card=card, kicker=kicker)
            return
        permanent = not (_is_type(definition, "Instant") or _is_type(definition, "Sorcery"))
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
                        **({"modes": sorted(self._only_mode[1])} if self._only_mode and len(self._only_mode[1]) > 1
                           else {}),
                        **({"faceOf": card} if card and card != name else {}),  # a face of the card `card`
                        **({"modePlayers": players} if players else {}),
                        **({"kicked": True} if self._kicked else {}),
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
        storm = "storm" in _keywords(definition)
        for index, rule in enumerate(rules):
            if rule.get("kind") == "spellAbility":
                ins, outs, more = self.effect_arcs(side, name, index)
                outs = [*outs, *self.land_untaps(side, rule)]
                t.inputs += ins
                if storm:
                    outs = [(place, _with_copies(weight, side)) for place, weight in outs]
                t.outputs += outs
                picks += more
        if permanent:
            t.outputs += self.enter_arcs(side, name, definition, cast=True)
            for place in [] if self._quiet or always else self.etb.get(f"{side}:{name}", []):
                ins, outs, more = place
                t.inputs += ins
                t.outputs += outs
                picks += more
        elif after == "exile":
            t.outputs.append((f"exile:{side}", const(1)))
        elif after == "adventure":
            t.outputs += [(f"exile:{side}", const(1)), (f"adventure:{side}:{card or name}", const(1)),
                          (f"adventure:{side}", const(1))]
        else:
            t.outputs += [(f"gy:{side}:{card or name}", const(1)), (f"gy:{side}", const(1))]
        t.outputs += self.cast_signal(side, definition)
        sacrificed = _sacrificed_creature(definition)
        spell_rules = [r for r in rules if r.get("kind") == "spellAbility"]
        # a spell's X: one cast per X, unless it picks X cards (`_x_picks` has a cast per X then)
        x_in_cost = str(definition.get("manaCost") or "").count("{X}") \
            if _spell_x(definition) and not any(_mentions_x(edge.get("quantity")) for edge, _, _ in picks) else 0
        for chosen, numbers in self.chosen_variants(t, side, spell_rules, x_in_cost=x_in_cost):
            self._chosen = numbers  # the targets' damage reads the chosen number too
            cases = [c for x_case in self.x_variants(chosen, side, name, definition)
                     for copy_case in self.copy_variants(x_case, side, name, definition)
                     for c in self.conditioned(copy_case, side, name, picks if copy_case is x_case else [], permanent)]
            for case, case_picks in cases:
                for transition in self.expand_picks(case, case_picks):
                    for variant in self.attach_variants(transition, side, name):
                        for aimed in (edict for player in self.player_variants(variant, side, name)
                                      for edict in self.target_player_edict(player, side, name, spell_rules)):
                            for paid in (self.own_sacrifices(aimed, side, name, *sacrificed) if sacrificed else [aimed]):
                                for kicked in self.kicker_sacrifices(paid, side, name, kicker):
                                    for countered in self._spell_counters(kicked, side, definition):
                                        self.net.add(countered)
            self._chosen = {}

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
                choices.append((X_DECISION, least, MAX_CHOSEN, None))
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
                    choices.append((str(effect["bind"]), least, MAX_CHOSEN, (f"counters:{side}", given)))
                else:
                    self.net.unclassified[f"chooseNumber:maximum:{high.get('kind')}"] += 1
                    choices.append((str(effect["bind"]), 1, 1, None))
        if x_in_cost and not choices:
            # a spell's X, announced as it is cast and paid with its mana cost (CR 107.3, 601.2b):
            # one cast per X
            choices.append((X_DECISION, 0, MAX_CHOSEN, None))
            x_cost = (x_in_cost, None)
        if not choices:
            return [(base, {})]
        if len(choices) > 1:
            self.net.unclassified["chooseNumber:several"] += 1
            choices = choices[:1]
        binding, least, most, offset = choices[0]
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
            approximate: dict[str, str] = {}
            if binding == X_DECISION and n == most == MAX_CHOSEN and side != "me":
                # the opponent's X stops at MAX_CHOSEN: a larger X it could pay is a reply the
                # net does not have, so a proof through its largest X is flagged (`approx` places)
                outputs = [*outputs, (self.net.place("approxXCap", "rule", None, conserved=False), const(1))]
                approximate = {"approximate": f"X stops at {MAX_CHOSEN}"}
            noop = generic is None and not base.resets and not base.transfers and \
                all(w.constant() == 0 for _, w in [*inputs, *outputs])
            (idle if noop else out).append((Transition(
                f"{base.id}:n{n}", base.kind, base.side, base.card, f"{base.label} (chooses {n})",
                inputs=inputs, reads=_bind_arcs(base.reads, stats),
                guards=[Guard(g.place, g.op, _bind_expr(g.rhs, stats), g.family) for g in base.guards],
                outputs=outputs, generic=generic, max_fires=base.max_fires,
                # an X paid in the cost is the `xValue` the Engine shows on each activation option
                provenance={**base.provenance, "chosen": n, **approximate,
                            **({"x": n} if binding == X_DECISION and x_cost is not None else {})},
            ), {binding: float(n)}))
        return out or idle

    def x_variants(self, base: Transition, side: str, name: str, definition: Mapping[str, Any]) -> list[Transition]:
        """A creature that enters with counters for the X paid (CR 107.3): one cast per useful X
        (`entering_options`), each paying X for every {X} of its cost, its counters added to its
        kind's lasting bonus. With no toughness left (CR 704.5f) it is put into its owner's
        graveyard as it enters: no creature of it stays, its enter signals still go. Its counters
        are counters too: its side's count (a cost that removes one) and its kind's (`ctr`, `mctr`).
        Its toughness is read over its kind's (at least 1), as the Engine's live toughness is
        (`zero_toughness_dies`)."""
        options = _x_entering(definition)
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
                provenance={**base.provenance, "x": x},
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
        stays = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES} | \
            {f"{count}:{side}" for count in ("perms", "creatures", "artifacts", "lands")} | \
            {place for place, _ in self.net.cards.get(f"{side}:{name}", {}).get("presence", [])}
        own = [arc for arc in base.outputs if arc[0] not in stays]
        out = [base]  # it copies nothing: it enters as itself (with no toughness, it dies: `zero_toughness_dies`)
        for (q, kind), info in sorted(self.net.kinds.items()):
            copied = self.definitions.get(side, {}).get(str(info.get("card") or kind))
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

    def zero_toughness_dies(self) -> None:
        """A creature with toughness 0 or less is put into its owner's graveyard (CR 704.5f), as a
        state-based check: an urgent move from each place of a kind whose printed toughness is 0
        or less, while its bonuses leave it there (a card whose toughness is not a number, `*`,
        is left out: its toughness is not read). It dies: its dies triggers fire. A kind an
        end-of-turn shrink or -1/-1 counters reach (`shrunk`) dies once that leaves it no toughness.

        The copies of a kind share their toughness, so they all die in the same check, in one
        event (CR 704.3): the net takes them one at a time, and each one that died counts in
        `dying:` until none of the kind is left, so a watcher of "another creature dies" still
        sees the copies that died with it (CR 603.10a, `zone_change_signals`)."""
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind)) or {}
            printed = str(definition.get("toughness", ""))
            if (q, kind) in self.shrunk and kind not in UNKNOWN_KINDS and (q, kind) not in self.zero_dies_done:
                # toughEot <= -(its body's toughness + its lasting bonuses)
                rhs = Lin(-float(info["toughness"]), tuple((-c, place, h) for c, place, h in _lasting(q, kind, info, "tough")),
                          floor=-1e9)
                self._zero_dies(q, kind, info, Guard(f"toughEot:{q}:{kind}", "<=", rhs))
                self.zero_dies_done.add((q, kind))
                continue
            if kind in UNKNOWN_KINDS or info.get("parents") or not printed.lstrip("-").isdigit() or float(printed) > 0:
                continue
            # tough + toughEot <= -printed; a creature entering with X counters has its toughness
            # read over its kind's (`x_variants`, as a live one's is): tough + toughEot <= -kind's
            base = float(info["toughness"]) if _x_entering(definition) else float(printed)
            left = Lin(-base, ((-1.0, f"toughEot:{q}:{kind}", False),), floor=-1e9)
            self._zero_dies(q, kind, info, Guard(f"tough:{q}:{kind}", "<=", left))

    def _zero_dies(self, q: str, kind: str, info: Mapping[str, Any], zero: Guard) -> None:
        """The urgent deaths of the copies of `kind` with no toughness (`zero`), one per zone they
        may be in, each counted in `dying:` while copies of the kind are left; once none is,
        the count is cleared (the event is over)."""
        dying = self.net.place(f"dying:{q}:{kind}", "counter", q, f"{kind} dying in this check")
        for zone in BATTLEFIELD_ZONES:
            self.net.add(Transition(
                f"zero:{q}:{kind}:dies{'' if zone == 'bf' else '@' + zone}", "die", q, info.get("card"),
                f"{kind} dies with no toughness", urgent=True, guards=[zero],
                inputs=[(f"{zone}:{q}:{kind}", const(1)), *_dies(q)],
                outputs=[*_to_graveyard(q, info), (dying, const(1))]))
        others = tuple((-1.0, f"{z}:{q}:{kind}", False) for z in BATTLEFIELD_ZONES if z != "bf")
        self.net.add(Transition(
            f"zero:{q}:{kind}:died", "clear", q, info.get("card"), f"every {kind} with no toughness died",
            urgent=True, guards=[Guard(dying, ">=", const(1)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others, floor=-1e9))],
            inputs=[(dying, tokens(dying))]))

    def _spell_counters(self, t: Transition, side: str, definition: Mapping[str, Any]) -> list[Transition]:
        out = [t]
        for rule in definition.get("rules") or []:
            if isinstance(rule, Mapping) and rule.get("kind") == "spellAbility":
                out = [variant for one in out for variant in self.counter_variants(one, side, rule)]
        return out

    def conditioned(self, t: Transition, side: str, name: str,
                    picks: list[tuple[Mapping[str, Any], str, str]], permanent: bool = True) -> list[
            tuple[Transition, list[tuple[Mapping[str, Any], str, str]]]]:
        """A permanent's enter triggers that check a condition (`etb_if`): one entering where the
        condition holds (guarded, with the trigger's arcs) and one where it does not (without)."""
        if not permanent or self._quiet:
            return [(t, picks)]
        cases = [(t, list(picks))]
        for (ins, outs, more), (place, least) in self.etb_if.get(f"{side}:{name}", []):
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

    def land_play(self, side: str, name: str, definition: Mapping[str, Any], *, card: str | None = None) -> None:
        sources: list[tuple[str, list[tuple[str, Expr]]]] = [("hand", [])]
        if self.permissions.get(f"landsFromGraveyard:{side}"):
            sources.append(("gy", [(self.permissions[f"landsFromGraveyard:{side}"], const(1))]))
        quiet, always = self._quiet_places(side, name, side, land=True) if \
            self.etb.get(f"{side}:{name}") or self.etb_if.get(f"{side}:{name}") else ([], False)
        for zone, extra_reads in sources:
            for silent in (False, True) if quiet and not always else (always,):
                t = Transition(
                    f"play:{side}:{name}{'' if zone == 'hand' else '@gy'}{'~quiet' if silent and not always else ''}",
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

    def activated(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        ins, outs, picks = self.effect_arcs(side, name, index)
        sorcery = any(c.get("kind") == "payLoyalty" for c in rule.get("costs") or [] if isinstance(c, Mapping))
        if not ins and not picks and all(isinstance(c, Mapping) and c.get("kind") == "payMana"
                                         for c in rule.get("costs") or []):
            self.holdable.add((side, name, index))
        t = Transition(
            f"act:{side}:{name}:{index}", "activate", side, name, f"{side} activates {name} ({index})",
            inputs=[*inputs, *ins], outputs=[*outputs, *outs],
            reads=[*reads, ((sorcery_window if sorcery else instant_window)(side), const(1))],
            generic=generic, provenance={"card": name, "ability": index, "path": f"rules[{index}]"},
        )
        t.guards += [Guard(p, "<=", const(0), "prohibition") for p in self.prohibited.get(f"activate:{side}", [])]
        t.guards += self.life_costs(side, rule)
        condition = rule.get("activationCondition")
        if isinstance(condition, Mapping):
            self.activation_conditions.append((side, name, index, condition))
        self.self_pumps(t, side, name, rule)
        added = _mana_added(rule)
        if len(added) == 1 and added[0][0] is None and not any(p.startswith(f"mana:{side}") for p, _ in t.outputs):
            # an ability that adds mana among other effects (it targets: not a mana ability, CR 605.1a)
            t.outputs += [*[(f"mana:{side}:{c}", const(n)) for c, n in added[0][1].items()],
                          (f"mana:{side}", const(sum(added[0][1].values())))]
        untaps = any(isinstance(e, Mapping) and e.get("kind") == "untapPermanent" for e in rule.get("effects") or [])
        if not t.outputs and not untaps:
            self.net.unclassified["activated:noProduct"] += 1
        seen: set[tuple[Any, ...]] = set()
        for chosen, numbers in self.chosen_variants(t, side, [rule], paid_x=True):
            self._chosen = numbers  # the targets' damage reads the chosen number too
            for transition in (each for picked in self.expand_picks(chosen, picks)
                               for aimed in self.player_variants(picked, side, name)
                               for each in self.each_target_player(aimed, side, name, rule)):
                for paid in self.sacrifice_variants(transition, side, name, rule):
                    for discarded in self.discard_variants(paid, side, rule):
                        for countered in self.counter_variants(discarded, side, rule):
                            for variant in (self.untap_variants(countered, side, rule) if untaps else [countered]):
                                for anywhere in self.sacrificed_itself(variant, side, name, rule):
                                    for source in self.untapped_source(anywhere, side, name):
                                        for tapped in self.tap_chosen_variants(source, side, name, rule):
                                            key = _move_key(tapped)
                                            if key in seen:
                                                continue  # the same move by other choices (sacrifices in another order)
                                            seen.add(key)
                                            self.net.add(tapped)
                                            self._derive_target_base(tapped, transition)
            self._chosen = {}

    def derived_abilities(self) -> None:
        """A creature moved to a derived kind (`kind+keyword`: a keyword it gained) keeps its
        activated and mana abilities: each one whose source is the card's own kind gets a copy
        whose source is the derived kind, on the derived kind's places (`^<derived>`). Run once
        every activation is built. Not a kind that lost all its abilities (`_blank_kind`)."""
        derived: dict[tuple[str, str], list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            if info.get("parents") and info.get("card") and kind != info.get("card") and not info.get("blank"):
                derived[(q, str(info["card"]))].append(kind)
        if not derived:
            return
        for t in list(self.net.transitions.values()):
            if t.kind not in {"activate", "mana"} or t.side is None or t.card is None or \
                    t.provenance.get("target") == t.card:
                continue
            side, card = str(t.side), str(t.card)
            own = {f"{zone}:{side}:{card}"
                   for zone in (*BATTLEFIELD_ZONES, "done", "struck", "blockedKind", "boostEot", "toughEot")}
            kinds = derived.get((side, card), [])
            if not any(p in own for p, _ in (*t.inputs, *t.reads)) or \
                    any(p.split(":", 2)[2:] == [k] for p, _ in (*t.inputs, *t.reads, *t.outputs) for k in kinds):
                continue  # not from its own kind, or a move that already reaches a derived kind (its grant)
            for kind in kinds:
                to = {p: f"{p.rsplit(':', 1)[0]}:{kind}" for p in own}

                def moved(arcs: list[tuple[str, Expr]], to: dict[str, str] = to) -> list[tuple[str, Expr]]:
                    return [(to.get(p, p), w) for p, w in arcs]

                self.net.add(Transition(
                    f"{t.id}^{kind}", t.kind, t.side, t.card, f"{t.label} ({kind})",
                    inputs=moved(t.inputs), reads=moved(t.reads), guards=list(t.guards), outputs=moved(t.outputs),
                    resets=list(t.resets), generic=t.generic, max_fires=t.max_fires, urgent=t.urgent,
                    provenance={**t.provenance, "sourceKind": kind}))

    def _derive_target_base(self, variant: Transition, targeted: Transition) -> None:
        """A targeted move's variant made after its targets (its source in another zone, a cost
        paid another way) has as its untargeted move the same variant of the move the target was
        added to: that move with the target's arcs taken out (`held_targets`, `target_bases`)."""
        base = self.target_bases.get(targeted.id)
        if base is None or variant.id == targeted.id or variant.id in self.target_bases or \
                not variant.id.startswith(targeted.id):
            return
        self.target_bases[variant.id] = replace(
            variant, id=f"{base.id}{variant.id[len(targeted.id):]}",
            inputs=_arc_difference(variant.inputs, _arc_difference(targeted.inputs, base.inputs)),
            reads=_arc_difference(variant.reads, _arc_difference(targeted.reads, base.reads)),
            outputs=_arc_difference(variant.outputs, _arc_difference(targeted.outputs, base.outputs)),
            guards=_guard_difference(variant.guards, _guard_difference(targeted.guards, base.guards)),
            provenance={k: v for k, v in variant.provenance.items() if k not in {"target", "effect", "targetId"}})

    def granted_abilities(self) -> None:
        """An activated ability a spell grants a target creature until end of turn (CR 613.1f):
        the cast has a variant per creature kind the target may be (its caster's, and the other
        player's when the candidates allow it), which leaves a `granted` token on the kind; the
        ability, walked as a piece of the creature's controller (who activates it, CR 113.6), is
        activated by a creature of that kind (its {T} taps it) and uses the token up. The tokens go
        at the cleanup step."""
        held: dict[tuple[str, str], list[tuple[str, list[str]]]] = defaultdict(list)
        for holder, granted in self.lent.items():
            for card, pieces in granted.items():
                held[(self.lent_by.get((holder, card), holder), card)].append((holder, pieces))
        for (caster, card), holders in sorted(held.items()):
            for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == caster
                      and t.card == card]:
                variants = []
                for holder, pieces in holders:
                    theirs = "" if holder == caster else ":theirs"
                    for kind in [k for (q, k) in sorted(self.net.kinds) if q == holder and k not in UNKNOWN_KINDS]:
                        for piece in pieces:
                            self.net.place(f"granted:{holder}:{piece}:{kind}", "rule", holder)
                        variants += [Transition(
                            f"{t.id}@granted:{kind}{'' if zone == 'bf' else '@' + zone}{theirs}", t.kind, t.side,
                            t.card, f"{t.label} -> {kind}", inputs=list(t.inputs),
                            reads=[*t.reads, (f"{zone}:{holder}:{kind}", const(1))], guards=list(t.guards),
                            outputs=[*t.outputs, *((f"granted:{holder}:{piece}:{kind}", const(1)) for piece in pieces)],
                            resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                            provenance={**t.provenance, "granted": kind}) for zone in BATTLEFIELD_ZONES]
                if variants:
                    del self.net.transitions[t.id]
                    for variant in variants:
                        self.net.add(variant)
        for side, granted in self.lent.items():
            kinds = [kind for (q, kind) in sorted(self.net.kinds) if q == side and kind not in UNKNOWN_KINDS]
            for pieces in granted.values():
                for piece in pieces:
                    for t in [t for t in self.net.transitions.values() if t.card == piece and t.side == side]:
                        del self.net.transitions[t.id]
                        for kind in kinds:
                            mine = {f"{zone}:{side}:{piece}": f"{zone}:{side}:{kind}" for zone in BATTLEFIELD_ZONES}

                            def moved(arcs: list[tuple[str, Expr]], to: dict[str, str] = mine) -> list[tuple[str, Expr]]:
                                return [(to.get(p, p), w) for p, w in arcs]

                            self.net.place(f"granted:{side}:{piece}:{kind}", "rule", side)
                            self.net.add(Transition(
                                f"{t.id}@by:{kind}", t.kind, t.side, t.card, f"{t.label} by {kind}",
                                inputs=[*moved(t.inputs), (f"granted:{side}:{piece}:{kind}", const(1))],
                                reads=moved(t.reads), guards=list(t.guards), outputs=moved(t.outputs),
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "grantedTo": kind}))

    def fights(self) -> None:
        """A spell that has a creature of its caster's fight a creature of another player's
        (`fightPermanents` of two chosen targets, CR 701.12): one variant per pair of kinds, both
        there. Each deals damage equal to its power to the other (a pump on the first target in
        the same spell counts, on its kind's end-of-turn bonus); the damage is marked on both
        kinds with a `fought` token, and `fought_deaths` then kills a creature whose marked damage
        reaches its toughness. A fighter whose damage gains life (lifelink, or an Aura's lifegain
        on it) gains its controller that much; one enchanted by another player's such Aura gains
        the Aura's controller that much, in a variant on a creature that Aura enchants (and the
        plain variant on one it doesn't). A deathtouch fighter's damage is lethal (CR 702.2b): it marks
        the other's toughness besides its power. Run once every kind is registered."""
        fought: set[tuple[str, str]] = set()
        foreign = self._foreign_lifegain()
        for side in ("me", "opponent"):
            foe = "opponent" if side == "me" else "me"
            for name, definition in sorted(self.definitions[side].items()):
                fight = _fight(definition)
                if fight is None:
                    continue
                pump = fight["pump"]
                mine = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == side and k not in UNKNOWN_KINDS]
                theirs = [(k, i) for (q, k), i in sorted(self.net.kinds.items()) if q == foe and k not in UNKNOWN_KINDS]
                for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == side
                          and t.card == name]:
                    if not mine or not theirs:
                        break
                    del self.net.transitions[t.id]
                    outputs = list(t.outputs)
                    if pump[0] and (f"powerEot:{side}", const(pump[0])) in outputs:
                        outputs.remove((f"powerEot:{side}", const(pump[0])))  # on the fighter's kind instead
                    # counters the spell puts on the fighter's target go on the fighter (the same
                    # decision): that kind fights, with them; a variant without them (a fighter
                    # that does not meet their condition) is for the kinds that would not get them
                    bound = t.provenance.get("countersTarget") == fight["first"]
                    on = (t.provenance.get("countersSide"), t.provenance.get("counters")) \
                        if bound and t.provenance.get("counters") else None
                    unmet = set(t.provenance.get("uncountered") or ()) if bound else set()
                    placed = float(t.provenance.get("countersPlaced") or 0.0) if on is not None else 0.0
                    for (a, a_info), (b, b_info) in ((x, y) for x in mine for y in theirs):
                        if on is not None and on != (side, a) or f"{side}:{a}" in unmet:
                            continue
                        # with its pump and its counters (the counters are put before the fight)
                        hit_b = Lin(a_info["power"] + pump[0] + placed, power_of(side, a, a_info).terms)
                        hit_a = power_of(foe, b, b_info)
                        marked_b = _deathtouch_mark(hit_b, a_info, toughness_of(foe, b, b_info))
                        marked_a = _deathtouch_mark(hit_a, b_info, toughness_of(side, a, a_info))
                        gains = [*([(f"lifeGained:{side}", hit_b)] if _gains_life(a_info["keywords"]) else []),
                                 *([(f"lifeGained:{foe}", hit_a)] if _gains_life(b_info["keywords"]) else [])]
                        for (a_aura, a_guards), (b_aura, b_guards) in (
                                (x, y) for x in self._enchanted_options(foreign, side, a)
                                for y in self._enchanted_options(foreign, foe, b)):
                            more = [*([(f"lifeGained:{a_aura[0]}", hit_b)] if a_aura else []),
                                    *([(f"lifeGained:{b_aura[0]}", hit_a)] if b_aura else [])]
                            suffix = "".join(f"@{aura[1]}" for aura in (a_aura, b_aura) if aura)
                            self.net.add(Transition(
                                f"{t.id}@fight:{a}:{b}{suffix}", t.kind, t.side, t.card,
                                f"{t.label}: {a} fights {b}",
                                inputs=list(t.inputs), reads=list(t.reads),
                                guards=[*t.guards, _present(side, a), _present(foe, b), *a_guards, *b_guards],
                                outputs=[*outputs, (f"boostEot:{side}:{a}", carried_const(pump[0])),
                                         (f"toughEot:{side}:{a}", carried_const(pump[1])),
                                         (f"dmg:{side}:{a}", marked_a), (f"dmg:{foe}:{b}", marked_b), *gains, *more,
                                         (self.net.place(f"fought:{side}:{a}", "rule", side), const(1)),
                                         (self.net.place(f"fought:{foe}:{b}", "rule", foe), const(1))],
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "fight": [a, b]}))
                        fought |= {(side, a), (foe, b)}
        for q, kind in sorted(fought):
            # the fight's damage is marked: lethal, the creature dies from the place it is in
            info = self.net.kinds[(q, kind)]
            mark, marked, toughness = f"fought:{q}:{kind}", f"dmg:{q}:{kind}", toughness_left(q, kind, info)
            for zone in BATTLEFIELD_ZONES:
                self.net.add(Transition(
                    f"fought:{q}:{kind}:dies{'' if zone == 'bf' else '@' + zone}", "die", q, info.get("card"),
                    f"{kind} dies of the fight", urgent=True,
                    guards=[Guard(mark, ">=", const(1)), Guard(marked, ">=", toughness)],
                    inputs=[(f"{zone}:{q}:{kind}", const(1)), *_dies(q), (marked, tokens(marked)), (mark, tokens(mark))],
                    outputs=_to_graveyard(q, info)))
            self.net.add(Transition(
                f"fought:{q}:{kind}:lives", "sweep", q, info.get("card"), f"{kind} survives the fight", urgent=True,
                guards=[Guard(mark, ">=", const(1)), Guard(marked, "<=", Lin(toughness.const - 1, toughness.terms,
                                                                              floor=-1e9))],
                inputs=[(mark, tokens(mark))]))

    def _foreign_lifegain(self) -> dict[tuple[str, str], list[tuple[str, str, str]]]:
        """The Auras whose controller gains the damage the creature they enchant deals
        (`LIFE_ON_DAMAGE`), on another player's creature kinds: (Aura side, Aura, link place) per
        kind. On their own side's creature the keyword is the kind's own."""
        out: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        for key, attached in sorted(getattr(self, "attached", {}).items()):
            if LIFE_ON_DAMAGE not in attached["keywords"]:
                continue
            side, name = key.split(":", 1)
            prefix = f"enchants:{side}:{name}:"
            for place in sorted(self.net.places):
                if place.startswith(prefix):
                    q, _, kind = place[len(prefix):].partition(":")
                    if q != side and kind:
                        out[(q, kind)].append((side, name, place))
        return out

    @staticmethod
    def _enchanted_options(foreign: Mapping[tuple[str, str], list[tuple[str, str, str]]], q: str,
                           kind: str) -> list[tuple[tuple[str, str] | None, list[Guard]]]:
        """The creature of a kind a fight takes: one another player's lifegain Aura enchants (that
        player gains its damage), or, when one of the kind is not enchanted by any, a plain one."""
        auras = foreign.get((q, kind)) or []
        if not auras:
            return [(None, [])]
        here = tuple((1.0, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES)
        plain = [Guard(place, "<=", Lin(-1.0, here, floor=-1e9)) for _, _, place in auras]
        return [(None, plain), *(((side, name), [Guard(place, ">=", const(1))]) for side, name, place in auras)]

    def damage_leaves(self) -> None:
        """Damage marked on a creature leaves with it (CR 120.6: a permanent that leaves the
        battlefield is a new object): once no creature of a kind is left on the battlefield, the
        kind's marked damage is spent, whatever took the last one away (a return to hand, an
        exile, a change of kind). Run after the combat net."""
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place, owner in self.net.pairs.items():
            pairs[owner].append(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            others = tuple((-1.0, p, False) for p in (*(f"{zone}:{q}:{kind}" for zone in (*BATTLEFIELD_ZONES, "struck", "done")
                                                         if zone != "bf"), *pairs.get((q, kind), [])))
            minus = f"mctr:{q}:{kind}"
            if kind not in UNKNOWN_KINDS and minus in self.net.places:
                # its -1/-1 counters leave with the last creature of the kind (a new object, CR 400.7)
                self.net.add(Transition(
                    f"mctr:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the counters on {kind} leave with it",
                    urgent=True, guards=[Guard(minus, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                          floor=-1e9))],
                    inputs=[(minus, tokens(minus))]))
            if kind not in UNKNOWN_KINDS:
                # so does the damage on each creature of the kind, with the last one
                each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
                self.net.add(Transition(
                    f"dmgEach:{q}:{kind}:leaves", "clear", q, info.get("card"),
                    f"the damage on each {kind} leaves with them", urgent=True,
                    guards=[Guard(each, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others, floor=-1e9))],
                    inputs=[(each, tokens(each))]))
            marked = f"dmg:{q}:{kind}"
            if kind in UNKNOWN_KINDS or marked not in self.net.places:
                continue
            self.net.add(Transition(
                f"dmg:{q}:{kind}:leaves", "clear", q, info.get("card"), f"the damage on {kind} leaves with it",
                urgent=True, guards=[Guard(marked, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", Lin(0.0, others,
                                                                                                         floor=-1e9))],
                inputs=[(marked, tokens(marked))]))

    def destroy_each(self) -> None:
        """"Destroy each permanent a filter accepts" (CR 701.7): every creature of each kind the
        filter accepts (keywords as granted) and every copy of each other permanent card it accepts,
        on each side it reaches, goes to its owner's graveyard at once (a token ceases to exist),
        the counts falling with them; a destroyed Aura keeps its links (`auras_leave`). A one-mode spell (at most
        one mode chosen) with such a destroy in more than one mode: one move per mode."""
        for t in list(self.net.transitions.values()):
            pending = [p for p, _ in t.outputs if p in self.each_destroys]
            if not pending:
                continue
            modes: list[str | None] = [] if t.provenance.get("mode") else \
                [*sorted({str(self.each_destroys[p][2]) for p in pending if self.each_destroys[p][2] is not None})]
            del self.net.transitions[t.id]
            for mode in modes or [None]:
                chosen = [p for p in pending if mode is None or self.each_destroys[p][2] in {None, mode}]
                variant = replace(t, id=t.id if mode is None else f"{t.id}#{mode}",
                                  inputs=list(t.inputs), outputs=[arc for arc in t.outputs if arc[0] not in pending],
                                  transfers=list(t.transfers), resets=list(t.resets),
                                  provenance={**t.provenance, **({"mode": mode} if mode else {})})
                for place in chosen:
                    self._destroy_each_arcs(variant, *self.each_destroys[place][:2])
                self.net.add(variant)

    def _destroy_each_arcs(self, t: Transition, sides: tuple[str, ...], where: Any) -> None:
        for q in sides:
            gone: dict[str, list[str]] = defaultdict(list)  # count place -> the places that leave
            cards: set[str] = set()
            for (k_side, kind), info in sorted(self.net.kinds.items()):
                # a token a card makes with no kind of its own (`token:card:i`) is a creature token,
                # not its maker
                made = kind.startswith("token:")
                definition = MADE_TOKEN if made else self.definitions.get(q, {}).get(str(info.get("card") or kind))
                if k_side != q or kind in UNKNOWN_KINDS or definition is None or \
                        not self.kind_accepts(definition, info, where):
                    continue
                for zone in BATTLEFIELD_ZONES:
                    place = f"{zone}:{q}:{kind}"
                    if place not in self.net.places:
                        continue
                    gone["creatures"].append(place)
                    if made or info.get("token") or not info.get("cardCopy"):
                        t.resets.append(place)
                    else:
                        gone["gy"].append(place)
                        t.transfers.append((place, f"gy:{q}:{info['card']}"))
                t.resets.append(f"dmg:{q}:{kind}")
                if not made:
                    cards.add(str(info.get("card")))
            for card, definition in sorted(self.definitions.get(q, {}).items()):
                if card in cards or _is_type(definition, "Creature") or _is_type(definition, "Instant") or \
                        _is_type(definition, "Sorcery") or not self._matches(definition, where):
                    continue
                for zone in ("bf", "tapped"):
                    place = f"{zone}:{q}:{card}"
                    if place not in self.net.places:
                        continue
                    gone["gy"].append(place)
                    t.transfers.append((place, f"gy:{q}:{card}"))
                    for card_type, count in (("Land", "lands"), ("Artifact", "artifacts")):
                        if _is_type(definition, card_type):
                            gone[count].append(place)
                # a destroyed Aura's links stay: `auras_leave` sees it gone and undoes its bonus
                gone["noncreature"] += [p for p in (f"bf:{q}:{card}", f"tapped:{q}:{card}") if p in self.net.places]
            counts = {key: Lin(0.0, tuple((1.0, p, False) for p in places)) for key, places in gone.items()}
            every = Lin(0.0, (*counts.get("creatures", Lin(0.0)).terms, *counts.get("noncreature", Lin(0.0)).terms))
            t.inputs += [(f"perms:{q}", every)] + [(f"{key}:{q}", w) for key, w in counts.items()
                                                   if key in {"creatures", "lands", "artifacts"}]
            if "gy" in counts:
                t.outputs.append((f"gy:{q}", counts["gy"]))

    def _same_object_moved(self, a: tuple[str, str], b: tuple[str, str]) -> bool:
        """Whether a creature leaving kind `a` for kind `b` is the same object changing kind: a
        keyword or an Aura, an Equipment or a static moving it along its lineage (either way), or
        a change of control moving it to or from a stolen kind. A new object (a card entering as
        another kind) is none of these."""
        first, second = self.net.kinds.get(a), self.net.kinds.get(b)
        if a == b or first is None or second is None or first.get("card") is None or \
                first.get("card") != second.get("card") or a[1] in UNKNOWN_KINDS or b[1] in UNKNOWN_KINDS:
            return False
        if a[0] == b[0]:
            return a[1] in lineage(b[1], second) or b[1] in lineage(a[1], first)
        return a[1].startswith("stolen:") != b[1].startswith("stolen:")

    def marks_follow(self) -> None:
        """A creature that changes kind stays the same object (CR 613: a grant, an Aura, an
        Equipment or a change of control does not make a new one): what is marked on it per kind
        goes with it. Its damage (`dmg`, and `wilt`, the part dealt as -1/-1 counters this combat)
        and its counters (`ctr`, `mctr`) leave its old kind for its new one. A move of one
        creature (arcs) takes the damage one creature of the old kind can hold alive, at most its
        toughness less 1 (CR 704.5g): all of it with one creature of the kind, never more than
        the moved one can carry with more; its share of the damage on each creature of the kind
        (`dmgEach`) goes with it as its own `dmg`, within the same bound, and stays on the old
        kind for the others. A move of every creature of a kind (transfers) takes all of it,
        `dmgEach` too. Its tapped or attacking state is its zone, which every kind move keeps; its
        lasting bonuses are read from the kinds it came from (`lineage`). Run once every move is
        made."""
        zones = (*BATTLEFIELD_ZONES, "struck", "done")

        def kind_of(place: str) -> tuple[str, str] | None:
            parts = place.split(":", 2)
            return (parts[1], parts[2]) if len(parts) == 3 and parts[0] in zones else None

        for t in list(self.net.transitions.values()):
            if t.kind == "die":
                continue
            touched = {p for p, _ in (*t.inputs, *t.outputs)} | set(t.resets) | \
                {p for pair in t.transfers for p in pair}
            taken = list(dict.fromkeys(k for p, _ in t.inputs if (k := kind_of(p)) is not None))
            put = list(dict.fromkeys(k for p, _ in t.outputs if (k := kind_of(p)) is not None))
            paired: set[tuple[str, str]] = set()
            for a in taken:
                b = next((k for k in put if k not in taken and k not in paired and self._same_object_moved(a, k)), None)
                if b is None:
                    continue
                paired.add(b)
                (q, kind), (to_q, to_kind) = a, b
                marked, carried_to = f"dmg:{q}:{kind}", f"dmg:{to_q}:{to_kind}"
                if marked in touched or carried_to in touched:
                    continue
                toughness = toughness_of(q, kind, self.net.kinds[a])
                alive = Lin(toughness.const - 1.0, toughness.terms, floor=0.0)
                for place, to_place in ((marked, carried_to), (f"wilt:{q}:{kind}", f"wilt:{to_q}:{to_kind}")):
                    if place not in self.net.places:
                        continue
                    weight = Least(tokens(place), alive)
                    self.net.place(to_place, self.net.places[place].kind, to_q)
                    t.inputs.append((place, weight))
                    t.outputs.append((to_place, weight))
                each = f"dmgEach:{q}:{kind}"
                if each in self.net.places and each not in touched:
                    # its share of the damage on each creature of the kind goes with it as damage
                    # on it alone; the others of the kind keep theirs (`dmgEach` stays). Bounded
                    # with what `dmg` carries: at most its toughness less 1 in all
                    share = Least(tokens(each), Lin(alive.const, (*alive.terms, (-1.0, marked, False)), floor=0.0))
                    self.net.place(carried_to, self.net.places[marked].kind if marked in self.net.places else "rule",
                                   to_q)
                    t.outputs.append((carried_to, share))
                for counter in ("ctr", "mctr"):
                    place, to_place = f"{counter}:{q}:{kind}", f"{counter}:{to_q}:{to_kind}"
                    if place in self.net.places and place not in touched and to_place not in touched:
                        self.net.place(to_place, "rule", to_q)
                        t.inputs.append((place, tokens(place)))
                        t.outputs.append((to_place, tokens(place)))
            moved: dict[tuple[str, str], tuple[str, str]] = {}
            for source, target in t.transfers:
                left, entered = kind_of(source), kind_of(target)
                if left is not None and entered is not None and self._same_object_moved(left, entered):
                    moved.setdefault(left, entered)
            sources = {p for p, _ in t.transfers}
            for (q, kind), (to_q, to_kind) in moved.items():
                for mark in ("dmg", "dmgEach", "wilt", "ctr", "mctr"):
                    place, to_place = f"{mark}:{q}:{kind}", f"{mark}:{to_q}:{to_kind}"
                    if place in self.net.places and place not in sources and place not in t.resets:
                        self.net.place(to_place, self.net.places[place].kind, to_q)
                        t.transfers.append((place, to_place))

    def sweeps(self) -> None:
        """Damage to each creature a filter accepts (CR 120.3): the pending amount of a move
        (`swept:side:card:n`) goes to each creature kind of that side that the filter accepts
        (its keywords, as granted, read for `hasKeyword`), as `swept:side:kind`. Then, at once:
        - the amount reaches the toughness each creature of the kind has left
          (`toughness_left`): each creature of the kind dies, one firing per creature, from the
          place it is in;
        - else, the creature that carries the kind's damage (`dmg`, on one creature) dies if the
          amount makes that lethal, and the amount is marked on each creature of the kind
          (`dmgEach`): two creatures of a kind each take it;
        - no creature of the kind is left: the amount is spent.
        The fates are added once combat exists (`sweep_fates`)."""
        from .graph import other

        spread: set[tuple[str, str]] = set()
        for t in list(self.net.transitions.values()):
            pending = [(p, w) for p, w in t.outputs if p in self.sweep_filters]
            if not pending:
                continue
            kept = [arc for arc in t.outputs if arc[0] not in self.sweep_filters]
            for place, weight in pending:
                q, where = place.split(":")[1], self.sweep_filters[place]
                for (side, kind), info in sorted(self.net.kinds.items()):
                    card = str(info.get("card") or kind)
                    definition = self.definitions[q].get(card) or self.definitions[other(q)].get(card)
                    if side != q or kind in UNKNOWN_KINDS or definition is None or \
                            not _kind_matches(definition, info["keywords"], where, self._matches):
                        continue
                    kept.append((self.net.place(f"swept:{q}:{kind}", "rule", q), weight))
                    spread.add((q, kind))
            t.outputs = kept
        self.swept_kinds = sorted(spread)

    def sweep_fates(self) -> None:
        """The fates of the damage a sweep marks on each kind (`sweeps`), as `swept:side:kind`
        holds it. A creature of the kind takes it wherever it is on the battlefield: a battlefield
        zone, an unblocked attacker between or after its strikes (`struck`, `done`), or a blocked
        attacker in its pair place (`pair:`, CR 506.4: it is still on the battlefield). Dying from
        its pair, it leaves the kind's blocked attackers (`blockedKind`), as its death of combat
        damage does (`add_combat`). Run once combat exists."""
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for pair, owner in sorted(self.net.pairs.items()):
            pairs[owner].append(pair)
        for q, kind in self.swept_kinds:
            info = self.net.kinds[(q, kind)]
            swept, marked = f"swept:{q}:{kind}", f"dmg:{q}:{kind}"
            each = self.net.place(f"dmgEach:{q}:{kind}", "rule", q)
            toughness = toughness_left(q, kind, info)
            under = Lin(toughness.const - 1, toughness.terms, floor=-1e9)  # the amount, not lethal alone
            rest = Lin(toughness.const, (*toughness.terms, (-1.0, swept, False)), floor=-1e9)
            blocked = f"blockedKind:{q}:{kind}"
            wheres: list[tuple[str, str, list[tuple[str, Expr]]]] = [
                (f"{zone}:{q}:{kind}", "" if zone == "bf" else f"@{zone}", []) for zone in BATTLEFIELD_ZONES]
            wheres += [(f"{zone}:{q}:{kind}", f"@{zone}", []) for zone in ("struck", "done")
                       if f"{zone}:{q}:{kind}" in self.net.places]
            wheres += [(pair, f"@blocked:{pair.split(':', 3)[3]}", [(blocked, Least(const(1), tokens(blocked)))])
                       for pair in pairs.get((q, kind), [])]
            for place, suffix, leaves in wheres:
                # the amount stays for the others once the creature with the kind's damage died
                for fate, guards in (
                        ("dies", [Guard(swept, ">=", toughness), Guard(swept, ">=", const(1e-9))]),
                        ("finished", [Guard(swept, "<=", under), Guard(swept, ">=", const(1e-9)),
                                      Guard(marked, ">=", rest)])):
                    self.net.add(Transition(
                        f"swept:{q}:{kind}:{fate}{suffix}", "die", q, info.get("card"),
                        f"{kind} dies of the damage to each creature", urgent=True, guards=guards,
                        inputs=[(place, const(1)), *_dies(q), (marked, tokens(marked)), *leaves],
                        outputs=_to_graveyard(q, info)))
            gone = Lin(0.0, tuple((-1.0, place, False) for place, suffix, _ in wheres if suffix), floor=-1e9)
            self.net.add(Transition(
                f"swept:{q}:{kind}:marked", "sweep", q, info.get("card"), f"{kind} survives the damage", urgent=True,
                guards=[Guard(swept, "<=", under), Guard(swept, ">=", const(1e-9)),
                        Guard(marked, "<=", Lin(rest.const - 1, rest.terms, floor=-1e9)),
                        Guard(f"bf:{q}:{kind}", ">=", Lin(1.0, gone.terms, floor=-1e9))],
                inputs=[(swept, tokens(swept))], outputs=[(each, tokens(swept))]))
            self.net.add(Transition(
                f"swept:{q}:{kind}:spent", "sweep", q, info.get("card"), f"no {kind} left to take the damage",
                urgent=True, guards=[Guard(swept, ">=", const(1e-9)), Guard(f"bf:{q}:{kind}", "<=", gone)],
                inputs=[(swept, tokens(swept))]))

    def prowess(self) -> None:
        """Prowess (CR 702.108): each noncreature spell its controller casts gives each creature
        with it +1/+1 until end of turn, on its kind's `boostEot` and `toughEot` while one is on the
        battlefield. Run once every kind is registered (the derived ones included)."""
        kinds: dict[str, list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("base") or kind)) or \
                self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if definition is not None and any(a.get("kind") == "prowess" for a in _keyword_abilities(definition)):
                kinds[q].append(kind)
        for t in self.net.transitions.values():
            side = str(t.side)
            definition = self.definitions.get(side, {}).get(str(t.card)) if t.kind == "cast" else None
            if definition is None or _is_type(definition, "Creature"):
                continue
            for kind in kinds.get(side, []):
                there = Lin(0.0, tuple((1.0, f"{zone}:{side}:{kind}", False) for zone in BATTLEFIELD_ZONES))
                t.outputs += [(f"boostEot:{side}:{kind}", Least(const(1.0), there)),
                              (f"toughEot:{side}:{kind}", Least(const(1.0), there))]

    def graveyard_entry(self, place: str, side: str, name: str, index: int, where: Any, sides: list[str],
                        optional: bool) -> None:
        """"Whenever a creature <filter> enters, (you may) return this from your graveyard to the
        battlefield attached to it": the trigger is split per creature kind of the watched sides
        that the filter accepts (`trig:...@kind`, `per_kind`); a kind it refuses fills nothing
        (`filtered`). `graveyard_enter_returns` builds the resolutions."""
        self.per_kind.add(place)
        self.filtered.add(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if q not in sides or kind in UNKNOWN_KINDS or info.get("parents") or kind.startswith("stolen:") or \
                    definition is None or (where and not self.kind_accepts(definition, info, where)):
                continue
            self.net.place(f"{place}@{kind}", "event", side, f"{kind} enters")
        self.graveyard_entries.append((side, name, index, place, where, optional))

    def blocked_grants(self) -> None:
        """A keyword until end of turn on my attacker once it is blocked (it stays blocked, CR
        509.1h): each grant made on an attacker (`expand_grant`'s `@atk` move) gets a variant per
        block pair of the kind (`pair:`), which moves the pair to the derived kind's pair with
        the same blockers, and the attacker's combat bookkeeping with it: the strikes still owed
        (`owedA`, `owedB`), the count of blocked attackers of the kind (`blockedKind`), and any
        other combat place keyed by the attacker kind (its helpers, assignments, pool). Bounded
        approximation: that bookkeeping is shared by the kind's blocked attackers, so with two of
        one kind blocked it moves with the first; a pair the derived kind has no place for (the
        keyword would have kept that block from being made: flying, protection from a blocker's
        colour) gets no variant. Run right after the combat net."""
        scratch = {*COMBAT_SCRATCH, "pair", "firstB", "helpTough"}
        per_pair = {"pair", "owedA", "owedB"}
        places = sorted(self.net.places)
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("kind")
            if not t.provenance.get("grant") or not isinstance(kind, str) or not t.id.endswith("@atk"):
                continue
            attacking = next((p for p, _ in t.inputs if p.startswith("atk:") and p.split(":", 2)[2] == kind), None)
            ending = next((p for p, _ in t.outputs if p.startswith("atk:") and p != attacking), None)
            if attacking is None or ending is None:
                continue
            q, derived = ending.split(":", 2)[1:]
            base = f"{q}:{kind}"
            for pair in [p for p in places if p.startswith(f"pair:{base}:")]:
                rest = pair[len(f"pair:{base}:"):]
                moved = f"pair:{q}:{derived}:{rest}"
                if moved not in self.net.places:
                    continue
                transfers: list[tuple[str, str]] = []
                for place in places:
                    prefix, _, tail = place.partition(":")
                    if prefix not in scratch or prefix in {"pair", "blockedKind"} or \
                            not (tail == base or tail.startswith(f"{base}:")):
                        continue
                    after = tail[len(base) + 1:]
                    if prefix in per_pair and not (after == rest or after.startswith(f"{rest}:")):
                        continue  # another pair's strikes
                    target = f"{prefix}:{q}:{derived}{tail[len(base):]}"
                    if target in self.net.places:
                        transfers.append((place, target))
                self.net.add(Transition(
                    f"{t.id[:-len('@atk')]}@blocked@{rest.replace(':', '@')}", t.kind, t.side, t.card,
                    f"{t.label} (blocked)",
                    inputs=[*(arc for arc in t.inputs if arc[0] != attacking), (pair, const(1)),
                            (f"blockedKind:{base}", const(1))],
                    reads=list(t.reads), guards=list(t.guards),
                    outputs=[*(arc for arc in t.outputs if arc[0] != ending), (moved, const(1)),
                             (f"blockedKind:{q}:{derived}", const(1))],
                    resets=list(t.resets), transfers=[*t.transfers, *transfers], generic=t.generic,
                    max_fires=t.max_fires, provenance={**t.provenance, "blocked": rest}))

    def regenerations(self) -> None:
        """Destruction of a creature whose kind has a regeneration shield (CR 701.15b): the
        shield is used up and the creature stays, tapped, its damage removed and out of combat
        (its block pairs and the strikes owed to or by it are dropped); from any battlefield
        zone, my own attacking or blocking creature included. A plain destruction of that kind
        waits for no shield. Read on targeted destroy moves; run once combat exists."""
        shielded = {tuple(place.split(":", 2)[1:]) for place in self.net.places if place.startswith("shield:")}
        if not shielded:
            return
        scratch = (*COMBAT_SCRATCH, "pair")

        def involved(place: str, q: str, kind: str) -> bool:
            parts = place.split(":")
            return parts[0] in scratch and any(parts[i:i + 2] == [q, kind] for i in range(1, len(parts) - 1))

        # a blocked attacker sits in its pair place: a shield may go on it there too
        for t in list(self.net.transitions.values()):
            shielded_kind = t.provenance.get("shield")
            attacking = [p for p, _ in t.reads if p.startswith("atk:") and p.split(":", 2)[2] == shielded_kind]
            if shielded_kind is None or not attacking or not t.id.endswith("@atk"):
                continue
            owner = attacking[0].split(":")[1]
            for place in [p for p in self.net.places if p.startswith(f"pair:{owner}:{shielded_kind}:")]:
                self.net.add(replace(
                    t, id=f"{t.id[:-len('@atk')]}@{place.split(':', 3)[3].replace(':', '@')}",
                    inputs=list(t.inputs), outputs=list(t.outputs), guards=list(t.guards),
                    reads=[(place if p == attacking[0] else p, w) for p, w in t.reads]))
        done: set[tuple[str, str, str]] = set()
        for t in list(self.net.transitions.values()):
            kind = t.provenance.get("target")
            base = self.target_bases.get(t.id)
            if t.provenance.get("effect") != "destroyPermanent" or kind is None or base is None:
                continue
            q = next((p.split(":")[1] for p, _ in t.inputs
                      if p.split(":")[0] in BATTLEFIELD_ZONES and p.split(":", 2)[2:] == [kind]), None)
            if q is None or (q, kind) not in shielded:
                continue
            shield = f"shield:{q}:{kind}"
            t.guards.append(Guard(shield, "<=", const(0)))
            if (base.id, q, kind) in done:
                continue
            done.add((base.id, q, kind))
            out = [place for place in self.net.places if involved(place, q, kind)]
            # where the creature is: a battlefield zone, or a blocked attacker's pair place
            pairs = [place for place in out if place.startswith(f"pair:{q}:{kind}:")]
            wheres = [(zone, f"{zone}:{q}:{kind}") for zone in BATTLEFIELD_ZONES] + \
                [(place.split(":", 3)[3].replace(":", "@"), place) for place in pairs]
            for zone, place in wheres:
                # the attacker leaves combat: its blocker no longer blocks and returns to the
                # battlefield, untapped (the Engine's reading)
                blocker = place.split(":")[3:5] if place.startswith("pair:") else []
                back = [(f"blocking:{blocker[0]}:{blocker[1]}", f"bf:{blocker[0]}:{blocker[1]}")] if blocker else []
                regenerated = Transition(
                    f"{base.id}@{kind}:regenerated{'' if zone == 'bf' else '@' + zone}", base.kind, base.side,
                    base.card, f"{base.label} -> {kind} (regenerates)",
                    inputs=[*base.inputs, (shield, const(1)), (place, const(1))],
                    reads=list(base.reads), guards=list(base.guards),
                    outputs=[*base.outputs, (f"tapped:{q}:{kind}", const(1))],
                    resets=[*base.resets, f"dmg:{q}:{kind}", *(out if zone not in IDLE_ZONES else [])],
                    transfers=[*base.transfers, *back],
                    generic=base.generic, max_fires=base.max_fires,
                    provenance={**t.provenance, "regenerated": True})
                self.net.add(regenerated)
                self.target_bases[regenerated.id] = base

    def _regenerate(self, t: Transition, q: str, kind: str, where: str, suffix: str = "#regenerated") -> Transition:
        """`t` where a regeneration shield replaces the creature's destruction (CR 701.15b): the
        shield is used, the creature (taken from `where`) stays, tapped, its damage removed and
        out of combat, instead of dying."""
        scratch = (*COMBAT_SCRATCH, "pair")
        out = [place for place in self.net.places if place.split(":")[0] in scratch and any(
            place.split(":")[i:i + 2] == [q, kind] for i in range(1, len(place.split(":")) - 1))]
        kept = [(p, w) for p, w in t.inputs if p in {where, f"doom:{q}:{kind}"} or p.startswith("blockedKind:")]
        return replace(t, id=f"{t.id}{suffix}", label=f"{t.label} (regenerates)",
                       inputs=[*kept, (f"shield:{q}:{kind}", const(1))],
                       outputs=[(f"tapped:{q}:{kind}", const(1))],
                       guards=[g for g in t.guards if not g.place.startswith("shield:")],
                       resets=[*t.resets, f"dmg:{q}:{kind}", *(out if where.split(":")[0] not in IDLE_ZONES else [])],
                       provenance={**t.provenance, "regenerated": kind})

    def damage_regenerations(self) -> None:
        """A creature that dies of lethal damage (CR 704.5g) is destroyed: a regeneration shield
        on its kind replaces that (`_regenerate`), the damage removed."""
        for t in list(self.net.transitions.values()):
            if t.kind != "die" or not t.urgent:
                continue
            marked = next((p for p, _ in t.inputs if p.startswith("dmg:")), None)
            if marked is None:
                continue
            _, q, kind = marked.split(":", 2)
            shield = f"shield:{q}:{kind}"
            where = next((p for p, _ in t.inputs if p.split(":")[0] in (*BATTLEFIELD_ZONES, "pair")
                          and p.split(":")[1:3] == [q, kind]), None)
            if shield not in self.net.places or where is None:
                continue
            t.guards.append(Guard(shield, "<=", const(0)))
            self.net.add(self._regenerate(t, q, kind, where))

    def dooms(self) -> None:
        """A pending destruction (`doom:side:kind`, a `DESTROYS_DAMAGED` strike): once the combat
        damage and its deaths are done, the creature hit is destroyed (a shield regenerates it,
        `_regenerate`); one already gone owes nothing."""
        for place in sorted(p for p in self.net.places if p.startswith("doom:")):
            _, q, kind = place.split(":", 2)
            info = self.net.kinds.get((q, kind))
            if info is None:
                continue
            shield = f"shield:{q}:{kind}"
            wheres = [f"{zone}:{q}:{kind}" for zone in BATTLEFIELD_ZONES] + \
                [p for p in self.net.places if p.startswith(f"pair:{q}:{kind}:")]
            for where in wheres:
                blocked = [(f"blockedKind:{q}:{kind}", Least(const(1), tokens(f"blockedKind:{q}:{kind}")))] \
                    if where.startswith("pair:") else []
                at = f"pair:{where.split(':', 3)[3]}" if where.startswith("pair:") else where.split(":")[0]
                destroyed = Transition(
                    f"{place}@{at}",
                    "die", q, info["card"], f"{kind} is destroyed (the damage it was dealt)", urgent=True, priority=-1,
                    inputs=[(place, const(1)), (where, const(1)), *blocked, *_dies(q)],
                    guards=[Guard(shield, "<=", const(0))] if shield in self.net.places else [],
                    outputs=list(_to_graveyard(q, info)), provenance={"card": kind, "doom": True})
                self.net.add(destroyed)
                if shield in self.net.places:
                    self.net.add(self._regenerate(destroyed, q, kind, where))
            others = tuple((-1.0, p, False) for p in wheres[1:])
            self.net.add(Transition(
                f"{place}:gone", "clear", q, info["card"], f"no {kind} left to destroy", urgent=True, priority=-1,
                guards=[Guard(place, ">=", const(1)), Guard(wheres[0], "<=", Lin(0.0, others, floor=-BIG_GUARD))],
                inputs=[(place, tokens(place))]))

    def watch_enters(self) -> None:
        """Every "whenever a <filter> enters" trigger listens (`enter_listeners`) before any move
        is built, so a token a trigger makes fires the triggers read after it too; what enters is
        matched by its card types (`enters_signal`). "Whenever you play a land" listens to lands."""
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") != "triggeredAbility" or _damage_lifegain(rule):
                        continue
                    event = rule.get("event") or {}
                    for item in (event.get("events") if event.get("kind") == "oneOf" else [event]) or []:
                        kind = item.get("kind") if isinstance(item, Mapping) else None
                        if kind not in {"landPlayed", "permanentEntered"}:
                            continue
                        places = self._enter_places(side, name, index, item, rule)
                        if rule.get("triggerZone") == "graveyard":
                            # it works while the card is in its owner's graveyard (CR 113.6k): one token per
                            # copy there
                            self.from_graveyard.update(places.values())
                        where = LAND_FILTER if kind == "landPlayed" else item.get("where")
                        for s, there in places.items():
                            self.enter_listeners[s].append((there, side, name, where))

    def trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        """Enter triggers fold into the card's entering; step and event triggers get a token place
        the control net or the signalling transitions fill, and a transition that resolves it."""
        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        dying = any(isinstance(e, Mapping) and e.get("kind") in LEAVE_EVENTS and
                    (e.get("object") or {}).get("kind") == "self" for e in events or [])
        self._dying = (side, name) if dying else None
        try:
            self._trigger(side, name, index, rule)
        finally:
            self._dying = None
        if dying:
            self.leaving_triggers.append((f"trig:{side}:{name}:{index}", side, name))

    def leaving_kinds(self) -> None:
        """A leave trigger of a card with several creature kinds that reads its own power or
        toughness (`bound:self:...`, "deals damage equal to its power"): its last-known value
        (CR 608.2h) is that of the kind that left. The trigger's place is split per kind
        (`trig:...@kind`, filled by `zone_change_signals`), and each move that resolves it gets a
        variant per kind reading that kind's power and toughness (its body, boosts and counters).
        Run once every kind exists, before `zone_change_signals`."""
        for place, side, name in self.leaving_triggers:
            self._per_leaving_kind(place, side, name)

    def _per_leaving_kind(self, place: str, side: str, name: str) -> None:
        if place not in self.net.places:
            return
        made = [t for t in self.net.transitions.values() if any(p == place for p, _ in t.inputs)]
        stats_places = {"bound:self:power", "bound:self:toughness"}

        def reads(t: Transition) -> bool:
            return any(stats_places & w.places() for _, w in [*t.inputs, *t.outputs]) or \
                any(stats_places & g.rhs.places() for g in t.guards)

        if not any(reads(t) for t in made):
            return
        own = [kind for (q, kind), info in sorted(self.net.kinds.items())
               if q == side and kind not in UNKNOWN_KINDS and info.get("card") == name]
        if len(own) == 1:
            # one kind: the trigger reads it, no split
            info = self.net.kinds[(side, own[0])]
            stats = {"bound:self:power": power_of(side, own[0], info),
                     "bound:self:toughness": toughness_of(side, own[0], info)}
            for t in made:
                t.inputs, t.outputs = _bind_arcs(t.inputs, stats), _bind_arcs(t.outputs, stats)
                t.guards = [replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards]
            return
        kinds = {kind: self.net.place(f"{place}@{kind}", "event", side, self.net.places[place].label) for kind in own}
        for watcher in self.watchers:
            if watcher["place"] == place and watcher["self"]:
                watcher["kinds"] = kinds
        for t in made:
            del self.net.transitions[t.id]
            for kind, split in kinds.items():
                info = self.net.kinds[(side, kind)]
                stats = {"bound:self:power": power_of(side, kind, info),
                         "bound:self:toughness": toughness_of(side, kind, info)}
                self.net.add(replace(
                    t, id=f"{t.id}@{kind}", label=f"{t.label} ({kind})",
                    inputs=[(split if p == place else p, w) for p, w in _bind_arcs(t.inputs, stats)],
                    outputs=_bind_arcs(t.outputs, stats), reads=list(t.reads),
                    guards=[replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards],
                    resets=list(t.resets), transfers=list(t.transfers),
                    provenance={**t.provenance, "left": kind}))

    def _trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        from .graph import other

        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        # an enter trigger's arcs fold into the move that brings the permanent in, which reads
        # them before it is there: what counts the permanent counts it too (`devotion`)
        self._entering = (side, name) if any(
            isinstance(e, Mapping) and e.get("kind") == "enterBattlefield" and (e.get("object") or {}).get("kind") == "self"
            for e in events or []) else None
        arcs = self.effect_arcs(side, name, index)
        self._entering = None
        plan = _event_card_plan(rule)
        if plan is None and any(node.get("kind") == "triggeringCard" for node in _walk_effects(rule.get("effects"))):
            # the card its event names, with effects the per-card resolution does not read
            self.net.unclassified["trigger:eventCard:effects"] += 1
        for item in events or []:
            kind = item.get("kind")
            obj = (item.get("object") or {}).get("kind")
            departure = _attached_departure(item)
            block: tuple[str, Any, bool] | None = None
            if kind == "enterBattlefield" and obj == "self":
                added = _mana_added(rule)
                if len(added) == 1:
                    # mana it adds as it enters (CR 106.4: it stays in the pool until the step ends)
                    units = added[0][1]
                    arcs = (arcs[0], [*arcs[1], *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                                      (f"mana:{side}", const(sum(units.values())))], arcs[2])
                elif added:
                    # one mana of a colour chosen as it resolves: the entering leaves the trigger
                    # waiting (`trig:`, put on the stack before its controller acts, CR 603.3),
                    # and one resolution per colour adds that mana (as an "any colour" mana
                    # ability has one move per colour)
                    arcs = (arcs[0], [*arcs[1], (self._enter_mana(side, name, index, added), const(1))], arcs[2])
                condition = rule.get("condition")
                if condition is None:
                    self.etb[f"{side}:{name}"].append(arcs)
                elif (check := _events_this_turn(condition, side)) is not None:
                    self.etb_if[f"{side}:{name}"].append((arcs, check))
                else:
                    # a condition the net does not read: the trigger may do nothing
                    self.net.unclassified[f"condition:{condition.get('kind')}"] += 1
                    self.etb_if[f"{side}:{name}"].append((arcs, (f"unread:{side}:{name}:{index}", 1.0)))
                continue
            # "whenever a player ...": the Engine says it with the event's own flag (`anyPlayer`)
            player = "anyPlayer" if item.get("anyPlayer") else (item.get("player") or {}).get("kind")
            sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) else [side]
            if kind == "spellCast" and isinstance(item.get("targets"), Mapping):
                # "whenever a player casts a spell that targets only this creature": read on the
                # casts aimed at its kind (`copies_for_each_target`), not as a place
                if _copies_for_each_target(rule) is None:
                    self.net.unclassified["trigger:spellCast:targets"] += 1
                else:
                    self.target_cast_triggers.append((side, name, sides, item, rule))
                continue
            if kind == "stepBegan":
                step = ENGINE_STEPS.get(str(item.get("step")), str(item.get("step")))
                label = f"step:{step}"
            elif kind in {"spellCast", "landPlayed"} or (kind == "permanentEntered"):
                label = None
            elif kind in LEAVE_EVENTS and not item.get("damagedBySourceThisTurn"):
                label = "dies" if kind == "permanentDied" else "leaves the battlefield"
            elif kind in PLAYER_EVENTS:
                label = PLAYER_EVENTS[kind]
                if item.get("opponentOfSourceController"):
                    sides = [other(side)]
            elif kind == "declaredAttacker" and obj == "self":
                label = "attacks"
            elif kind == "combatDamageToPlayer" and (item.get("source") or {}).get("kind") == "self":
                label = "deals combat damage to a player"
            elif kind == "attachedPermanentDied":
                label = "the creature it is attached to dies"
            elif departure is not None:
                label = "the creature it is attached to leaves"
            elif (block := _block_event(item)) is not None and _counterpart_as_player(rule.get("effects")):
                label = "becomes blocked" if block[0] == "blockedBy" else "blocks"
            elif kind == "permanentDealtDamage" and obj == "self" and not item.get("firstTimeEachTurn"):
                label = "is dealt damage"
            elif _destroys_damaged(rule):
                continue  # read as its kind's keyword in combat (`DESTROYS_DAMAGED`)
            elif kind == "sagaChapterReached" and obj == "self":
                chapters = {int(_number(c.get("value"))) for c in item.get("chapters") or [] if isinstance(c, Mapping)}
                label = "chapter " + ", ".join(str(c) for c in sorted(chapters))
            else:
                self.net.unclassified[f"trigger:{kind}"] += 1
                continue
            place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, label or str(kind))
            attached = kind == "attachedPermanentDied" or departure is not None
            per_card = plan is not None and obj != "self" and (attached or kind in LEAVE_EVENTS)
            if per_card:
                # it acts on the card that left: one trigger place per card (`card_trigger`)
                self.card_triggers[place] = {"side": side, "card": name, "index": index, "plan": plan}
            if attached:
                zones = self.attached_zones.setdefault(place, set())
                first = not zones
                if first:
                    self.attached_deaths.append((place, side, name))  # `attached_death_signals`
                zones.update(departure or ("gy",))
                if per_card or not first:
                    continue  # its resolution is per card, or made with the first event read
            places = {s: place for s in sides}
            if kind in {"declaredAttacker", "combatDamageToPlayer"}:
                self.combat_triggers.append((place, side, name, str(kind)))
            elif block is not None:
                self.block_triggers.append((place, side, name, block))
            elif kind in PLAYER_EVENTS:
                for s in sides:
                    self.listeners[f"{kind}:{s}"].append((place, side, name))
            elif kind == "spellCast":
                for s in sides:
                    self.listeners[f"spellCast:{s}"].append((place, side, name))
                if item.get("where"):
                    self.cast_filters[place] = item["where"]  # the spells it watches (`cast_signal`)
            elif kind in {"landPlayed", "permanentEntered"}:
                # listening since `watch_enters` (a graveyard trigger zone, `from_graveyard`, too)
                from .walker import _types_in

                places = self._enter_places(side, name, index, item, rule)
                creature_event = kind != "landPlayed" and "Land" not in _types_in(item.get("where"))
                if place in self.from_graveyard and creature_event and _returns_self_attached(rule):
                    if item.get("anyController"):
                        sides = [side, other(side)]
                    optional = _optional(rule) or any(isinstance(e, Mapping) and e.get("kind") == "optionalEffects"
                                                      for e in rule.get("effects") or [])
                    self.graveyard_entry(place, side, name, index, item.get("where"), sides, optional)
                    continue  # resolved by `graveyard_enter_returns`, once the casts made the attachments
            elif attached:
                pass  # registered above
            elif kind == "permanentDealtDamage":
                self.damage_triggers.append((place, side, name, item))  # `damage_signals`
            elif kind == "sagaChapterReached":
                self.saga_chapters[(side, name)] += [(chapter, place) for chapter in sorted(chapters)]  # `sagas`
            elif kind in LEAVE_EVENTS:
                watched = None if obj == "self" else \
                    ([other(side)] if player in {"opponent", "opponentsOf"} else [side] if player in {"controllerOf", "you"}
                     else [side, other(side)])
                self.watchers.append({"place": place, "side": side, "card": name, "self": obj == "self",
                                      "sides": watched, "where": item.get("where"), "another": bool(item.get("excludeSource")),
                                      "died": kind == "permanentDied"})
                if per_card:
                    continue
            inputs, outputs, picks = arcs
            # an effect on "that creature's controller": the trigger of each player's creature
            # entering (its own place) does it to that player only
            aimed = (self._event_arcs.get(f"ability:{side}:{name}:{index}") or []) if len(set(places.values())) > 1 else []
            whose: dict[str, str] = {}
            for s, there in places.items():
                whose.setdefault(there, s)
            for there, s in whose.items():
                kept = [arc for arc in outputs if not any(arc is a for _, a in aimed)
                        or any(arc is a for o, a in aimed if o == s)]
                self._trigger_moves(side, name, index, rule, item, there, label, (inputs, kept, picks),
                                    "" if there == place else f":{s}")

    def _trigger_moves(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                       place: str, label: str | None, arcs: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                                    list[tuple[Mapping[str, Any], str, str]]],
                       suffix: str = "") -> None:
        """The moves that resolve a trigger waiting on `place`: its effects (a variant per target,
        player and payment), declining it, its condition failing."""
        kind = item.get("kind")
        inputs, outputs, picks = arcs
        t = Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name, f"{name} trigger ({label or kind})",
            inputs=[(place, const(1)), *inputs], outputs=list(outputs),
            provenance={"card": name, "ability": index, "path": f"rules[{index}].event"},
        )
        self.self_pumps(t, side, name, rule)  # "this creature gets +N/+N": on its own kind
        returns = _delayed_return_step(rule)
        if returns is not None:
            # "return it to its owner's hand at the beginning of the next end step": owed
            # until that step comes (`delayed_return_moves`)
            self.delayed_returns.add((side, name, returns))
            t.outputs.append((self.net.place(f"returns:{side}:{name}:{returns}", "rule", side), const(1)))
        counted = _creature_count_guards(rule.get("condition"), side)
        if counted is not None:
            # "if <a player> controls no creatures" (an intervening if, CR 603.4): the trigger
            # resolves only while it holds, and otherwise does nothing
            t.guards += counted[0]
            self.net.add(Transition(
                f"{t.id}:unmet", "trigger", side, name, f"{name} trigger (its condition fails)",
                inputs=[(place, const(1))], guards=counted[1],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].condition"}))
        from .cast_profile import _walk

        attach = [node for node in _walk(rule.get("effects")) if node.get("kind") == "attachPermanent"
                  and (node.get("attachment") or {}).get("kind") == "self"]
        if attach:
            t.outputs += self._attach_request(side, name)  # an Equipment's "attach this to it"
        if attach and kind == "permanentEntered" and (side, name) in self.net.equipment and \
                all((node.get("to") or {}).get("kind") == "observedEventObject" for node in attach):
            self.attach_to_entered(t, place, side, name, index, item.get("where"), _optional(rule))
        if _optional(rule):
            # "you may (pay to) ...": the trigger resolves doing nothing when its controller declines
            self.net.add(Transition(
                f"trigger:{side}:{name}:{index}{suffix}:declined", "trigger", side, name,
                f"{name} trigger declined", inputs=[(place, const(1))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].effects", "declined": True},
            ))
        # mana a trigger adds (CR 106.4: it stays in the pool until the step ends), one
        # transition per colour of an "any colour" choice
        colored = [t] if not (added := _mana_added(rule)) else [Transition(
            f"{t.id}{'' if choice is None else ':' + choice}", t.kind, t.side, t.card, t.label,
            inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
            outputs=[*t.outputs, *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                     (f"mana:{side}", const(sum(units.values())))],
            provenance=dict(t.provenance)) for choice, units in added]
        amount = EVENT_AMOUNTS.get(str(kind))
        for one in colored:
            for transition in self.expand_picks(one, picks):
                for aimed in self.player_variants(transition, side, name):
                    for countered in self.counter_variants(aimed, side, rule):
                        self.net.add(self._event_amount(countered, place, amount))

    def _enter_places(self, side: str, name: str, index: int, item: Mapping[str, Any],
                      rule: Mapping[str, Any]) -> dict[str, str]:
        """"Whenever a creature (a land, a <filter>) enters": the players whose permanents entering
        it watches, each with the trigger place it feeds. Under anyone's control (`anyController`,
        or a graveyard trigger's) both players; a trigger whose effect is on "that creature's
        controller" has a place per player (`{place}:{player}` for the other one), so each does
        its effect to the right player."""
        from .graph import other

        player = (item.get("player") or {}).get("kind")
        graveyard = rule.get("triggerZone") == "graveyard"
        sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
            [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) or \
            graveyard and item.get("anyController") else [side]
        place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, str(item.get("kind")))
        split = len(sides) > 1 and _on_event_controller(rule.get("effects"))
        return {s: place if s == side or not split else
                self.net.place(f"{place}:{s}", "event", side, f"{item.get('kind')} ({s})") for s in sides}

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
        keepable = self.keepable_spells()
        self.held_targets()
        self.kept_spells(keepable)
        self.copy_stack_items(keepable)
        self.held_activations()
        self.exile_returns()
        self.graveyard_enter_returns()
        self.until_returns()
        self.draws_at_once()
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
        self.lost_players_triggers()
        self.delves()
        self.attacks_declared_first()
        self.conditions_read_after_costs()
        self.marks_follow()
        self.generic_splits()
        self.life_gain_prohibited()
        for guard, side, card, present in self._presence_guards:
            guard.rhs = self._presence_rhs(side, card, present)  # every kind of the card now known
        for guard, side, kind, n in self._count_guards:
            # its creatures in play, blocked attackers in their pair places included
            others = [p for p in in_play_places(self.net, side, kind) if p != guard.place]
            guard.rhs = Lin(n, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD)
        self.draw_signals()
        self.stack_waits()
        self.draws_atomic()
        merge_duplicates(self.net)
        self.net.builder_base_kinds = self.base_kinds
        return self.net

    def walkers_die(self) -> None:
        """A planeswalker with no loyalty goes to its owner's graveyard (CR 704.5i), as a
        state-based check, once its loyalty is known (read from its counters, or printed and put
        on it as it enters: the Engine's card has no printed loyalty)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                loyalty = f"loyalty:{side}:{name}"
                if not _is_type(definition, "Planeswalker") or loyalty not in self.net.places:
                    continue
                known = self.net.place(f"loyaltyKnown:{side}:{name}", "rule", side)
                self.net.add(Transition(
                    f"walkerDies:{side}:{name}", "die", side, name, f"{name} has no loyalty left", urgent=True,
                    guards=[Guard(known, ">=", const(1)), Guard(loyalty, "<=", const(0))],
                    inputs=[(f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1)), (known, const(1))],
                    outputs=[(self.net.place(f"gy:{side}:{name}", "card", side), const(1)), (f"gy:{side}", const(1))]))

    def lost_players_triggers(self) -> None:
        """A player who lost has left the game with everything they control (CR 800.4a): their
        triggered abilities no longer resolve. Losses are state-based actions, checked before any
        trigger, so a creature dying in the damage that kills its opponent does not drain its
        controller through the loser's trigger."""
        for t in self.net.transitions.values():
            if t.kind == "trigger" and t.side in self.net.players:
                t.guards = [*t.guards, Guard(f"Lost:{t.side}", "<=", const(0))]

    def attacks_declared_first(self) -> None:
        """Attackers are declared as the declare-attackers step begins, before any player gets
        priority (CR 508.1, 508.2): a move made at instant speed in that step comes after the
        declaration, so it ends the attacks its player has left (`attacks:<side>`, filled as the
        step begins and emptied as it ends: 0 in every other step, where the reset does nothing).
        A move meant before the attacks is made in the beginning of combat. Mana abilities need
        no priority and keep them."""
        for t in self.net.transitions.values():
            if t.kind not in {"cast", "activate"} or t.side not in self.net.players or \
                    any(p == sorcery_window(t.side) for p, _ in (*t.inputs, *t.reads)):
                continue
            place = f"attacks:{t.side}"
            if place not in t.resets:
                t.resets.append(place)

    def held_targets(self) -> None:
        """A targeted move whose target the other player can take at instant speed waits on the
        stack (CR 601.2, 608.2b): the answer comes between the cast and the resolution. Each such
        variant becomes three transitions, read from the untargeted move it was made from:
        `~cast` pays its costs while the target is there and marks `held:{side}:{move}@{target}`;
        `~resolve` (kind `resolve`) takes the held mark and does the rest, the target included;
        `~fizzle` (kind `resolve`) takes it once no resolution can reach its target, and
        only the move's own card moves (a permanent still enters; an instant goes to the graveyard;
        nothing of its effects). One move waits at a time, and only mine. `PetriNet.resolve_held` fires them;
        the search answers at the AND node after `~cast`. A target nobody can take stays atomic."""
        from .graph import other

        takers: set[tuple[str, str]] = set()  # (side, kind) an instant-speed move of the other player takes
        for u in self.net.transitions.values():
            if u.side is None or u.kind == "resolve" or \
                    not any(p == f"window:instant:{u.side}" for p, _ in (*u.reads, *u.inputs)):
                continue
            for place, _ in u.inputs:
                zone, _, rest = place.partition(":")
                q, _, kind = rest.partition(":")
                if zone in BATTLEFIELD_ZONES and kind and q in self.net.players:
                    takers.add((f"{u.side}>{q}", kind))
        held: dict[tuple[str, str, str], list[Transition]] = defaultdict(list)
        # every targeted variant as built, the held ones included: an enter trigger's new target
        originals = {tid: t for tid, t in self.net.transitions.items() if tid in self.target_bases}
        retarget: dict[str, tuple[Transition, str]] = {}
        for t in list(self.net.transitions.values()):
            found = self._held_mark(t)
            if found is None:
                continue
            mark, q, aimed = found
            if (f"{other(str(t.side))}>{q}", aimed) not in takers:
                continue
            held[(mark, q, aimed)].append(t)
        for (mark, q, kind), variants in held.items():
            first = variants[0]
            base = self.target_bases[first.id]
            side = str(first.side)
            lock = f"stack:{side}"
            for t in variants:
                del self.net.transitions[t.id]
            # the cast: the costs, the target there now (any zone a variant reads it in)
            zones = _target_zones(variants, base, q, kind, self.net.pairs)
            for place in zones:
                self.net.add(Transition(
                    f"{base.id}@{kind}~cast{_zone_suffix(place, self.net.pairs)}",
                    first.kind, first.side, first.card, f"{base.label} -> {kind} (on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER)],
                    outputs=[(mark, const(1)), (lock, const(1))], generic=base.generic, max_fires=base.max_fires,
                    urgent=first.urgent, priority=first.priority,
                    provenance={**first.provenance, "held": mark}))
            steps = self._resolutions(mark, variants, base)
            card = str(first.card or "")
            own = [(p, w) for p, w in base.outputs if _own_place(p, side, card)]
            # once no resolution can take its target: gone, or somewhere the move cannot reach it
            # (its worst case for me, so a proof that holds with it holds)
            gone = [Guard(place, "<=", const(0)) for place in zones]
            if base.id in self.enter_targets:
                again = f"retarget:{side}:{base.id}"
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", first.side, first.card,
                    f"{base.label}: it enters, its trigger needs another target",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=[*own, (again, const(1))],
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
                retarget.setdefault(again, (base, side))
            else:
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", first.side, first.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=own,
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
            for step in steps:
                self.net.add(step)
            self.net.resolvers[mark] = steps
        # a step does not end while a move waits on the stack (CR 117.4, 500.2): it resolves or
        # fizzles first (`resolve_held`, or its `~resolve` and `~fizzle` moves)
        for lock in sorted({f"stack:{first.side}" for (_, _, _), (first, *_) in held.items()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))
        self._retargets(retarget, originals)

    def held_activations(self) -> None:
        """An activated ability whose own effects can reach its source (damage to each creature
        on a creature) may be activated again while it waits on the stack (CR 117.3c: its
        controller holds priority), and it resolves even once its source is gone (CR 113.7a).
        Next to the immediate move (now only while nothing waits), each such activation of mine
        (`holdable`: mana its only cost, no target) gets two transitions:
        `~hold` pays the costs, reads the source and the window as the move does, and adds a token
        to `pending:{side}:{card}:{index}[:n{X}]` (and to the `stack:{side}` lock);
        `~resolve` (kind `resolve`, a choice of mine: `Mover`) takes one token and gives the move's
        outputs, without reading the source. Several may wait at once, and any of them may resolve
        next (the stack's order is the order they were held in: a line holds them in the reverse
        of the order it resolves them). No step ends, and no sorcery-speed move is made, while one
        waits (CR 117.4, 307.1). An ability that cannot hit its own source stays atomic."""
        sources: dict[tuple[str, str], set[str]] = defaultdict(set)  # each card's kinds
        for (q, kind), info in self.net.kinds.items():
            sources[(q, str(info.get("card") or kind))].add(kind)
        made: dict[str, list[tuple[Transition, str]]] = defaultdict(list)
        for t in list(self.net.transitions.values()):
            side, card, index = t.side, t.card, t.provenance.get("ability")
            if t.kind != "activate" or side != "me" or card is None or not isinstance(index, int) or \
                    (side, card, index) not in self.holdable or t.provenance.get("target") is not None:
                continue
            kinds = sources.get((side, str(card)), set())
            hits = [p for p, w in t.outputs if p.split(":", 1)[0] in {"swept", "dmg"}
                    and p.split(":", 2)[1:2] == [side] and p.split(":", 2)[2:] and p.split(":", 2)[2] in kinds
                    and not (isinstance(w, Lin) and not w.terms and w.const <= 0)]
            if not hits:
                continue
            chosen = t.provenance.get("chosen")
            pending = f"pending:{side}:{card}:{index}" + (f":n{chosen}" if chosen is not None else "")
            outputs = sorted(t.outputs, key=repr)
            group = made[pending]
            known = next((p for u, p in group if sorted(u.outputs, key=repr) == outputs), None)
            if known is None:  # the same activation with other effects (a derived kind's self-pump)
                known = pending if not group else f"{pending}#{len(group)}"
            group.append((t, known))
        lock = ""
        for group in made.values():
            resolved: set[str] = set()
            for t, pending in group:
                side = str(t.side)
                lock = f"stack:{side}"
                self.net.place(pending, "rule", side)
                self.net.place(lock, "rule", side)
                # on top of one that waits, it is held too (the same as its immediate move, and
                # each step is one the Engine shows: an activation, then a pass that resolves it)
                t.guards.append(Guard(lock, "<=", const(0), ORDER))
                self.net.add(Transition(
                    f"{t.id}~hold", "activate", t.side, t.card, f"{t.label} (on the stack)",
                    inputs=list(t.inputs), reads=list(t.reads), guards=t.guards[:-1],
                    outputs=[(pending, const(1)), (lock, const(1))], generic=t.generic, max_fires=t.max_fires,
                    priority=t.priority, provenance={**t.provenance, "pending": pending, "hold": True}))
                if pending in resolved:
                    continue
                resolved.add(pending)
                self.net.add(Transition(
                    f"act:{pending.split(':', 1)[1]}~resolve", "resolve",
                    t.side, t.card, f"{t.label} (resolves)", inputs=[(pending, const(1)), (lock, const(1))],
                    outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
                    provenance={**t.provenance, "pending": pending}))
        if not lock:
            return
        sorcery = sorcery_window(lock.split(":", 1)[1])
        for t in self.net.transitions.values():
            # nothing ends the step and no sorcery-speed move is made while an activation waits
            if t.side == lock.split(":", 1)[1] and (t.kind in {"pass", "attack", "land"} or any(
                    p == sorcery for p, _ in (*t.inputs, *t.reads))) and \
                    not any(g.place == lock and g.op == "<=" for g in t.guards):
                t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def copies_for_each_target(self) -> None:
        """"Whenever a player casts an instant or sorcery spell that targets only this creature,
        that player copies that spell for each other creature [a player] controls that the spell
        could target; each copy targets a different one" (`target_cast_triggers`, CR 707.10c). A
        cast of one target aimed at a creature of a kind with that trigger does the copies too,
        with it: its effect on each other creature of the copies' side (the caster's, as the Engine
        does it) that the spell and the copy's filter accept. A change of control takes every such
        creature not the caster's already over (their places
        moved to their stolen kinds, their counts with them); any other effect the spell's own
        single-target variants resolve (damage marked or lethal, a pump, a removal, ...) is one
        copy per other kind, resolved as that kind's variant (`_copy_each`); a spell with no
        variant aimed at any other kind is not built (`copyForEach:` unclassified)."""
        from .graph import other

        for side, name, casters, item, rule in self.target_cast_triggers:
            alternatives = _copies_for_each_target(rule) or []
            only = item.get("targets") or {}
            if not only.get("only") or [a.get("kind") for a in only.get("anyOf") or []] != ["self"]:
                self.net.unclassified["trigger:spellCast:targets"] += 1
                continue
            for t in list(self.net.transitions.values()):
                base = self.target_bases.get(t.id)
                kind = t.provenance.get("target")
                spell = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
                if t.kind != "cast" or base is None or kind is None or t.provenance.get("targets") or \
                        t.side not in casters or not any(p == f"{z}:{side}:{kind}" for p, _ in (*t.inputs, *t.reads)
                                                         for z in BATTLEFIELD_ZONES) or \
                        str((self.net.kinds.get((side, str(kind))) or {}).get("card") or kind) != name or \
                        item.get("where") and not self._matches(spell, item["where"]):
                    continue
                caster = str(t.side)
                allowed = _spell_target_sides(spell, caster)
                copies: list[tuple[str, str, list[str]]] = []  # (side, kind, its battlefield places)
                for alternative in alternatives:
                    controller = alternative.get("controller")
                    # "each other creature that player controls": the Engine aims the copies at
                    # the casting player's creatures (the copies' controller), whatever player the
                    # IR names (the trigger's controller included); no controller: either side
                    holders = [caster] if isinstance(controller, Mapping) else [side, other(side)]
                    for (q, k), info in sorted(self.net.kinds.items()):
                        definition = self.definitions.get(q, {}).get(str(info.get("card")))
                        if q not in holders or q not in allowed or k in UNKNOWN_KINDS or \
                                alternative.get("where") and not self.kind_accepts(definition, info, alternative["where"]):
                            continue
                        zones = [f"{z}:{q}:{k}" for z in BATTLEFIELD_ZONES if f"{z}:{q}:{k}" in self.net.places]
                        if zones and (q, k) not in [(c[0], c[1]) for c in copies]:
                            copies.append((q, k, zones))
                if not copies:
                    continue
                effect = str(t.provenance.get("effect"))
                if t.provenance.get("pumpedKind") and (side, kind) in [(c[0], c[1]) for c in copies]:
                    # the other creatures of the target's kind get a copy too: the pump is on
                    # each of them, the kind's bonus (the target stays in its kind)
                    self._pump_on_kind(t, side, str(kind), str(t.provenance["pumpedKind"]))
                if effect == "gainControlPermanent":
                    self._steal_each(t, caster, copies)
                elif not self._copy_each(t, base, caster, (side, str(kind)), copies):
                    self.net.unclassified[f"copyForEach:{effect}"] += 1
                    continue
                t.provenance = {**t.provenance, "copiesForEach": name}

    def _pump_on_kind(self, t: Transition, q: str, kind: str, into: str) -> None:
        """A move that pumps one creature of `q`'s `kind` alone (it moves to its pumped kind `into`,
        `_pump_variants`) made a pump on every creature of the kind: the creature stays where it
        is (read, not taken) and the pump goes on the kind's end-of-turn bonus."""
        info, pumped = self.net.kinds[(q, kind)], self.net.kinds[(q, into)]
        at = next((i for i, (p, _) in enumerate(t.inputs) if p.split(":", 2)[1:] == [q, kind]
                   and p.split(":", 1)[0] in BATTLEFIELD_ZONES), None)
        if at is None:
            return
        place = t.inputs[at][0]
        zone = place.split(":", 1)[0]
        t.inputs = [*t.inputs[:at], *t.inputs[at + 1:]]
        t.reads = [*t.reads, (place, const(1))]
        t.outputs = [arc for arc in t.outputs if arc[0] != f"{zone}:{q}:{into}"] + \
            [(f"boostEot:{q}:{kind}", carried_const(pumped["power"] - info["power"])),
             (f"toughEot:{q}:{kind}", carried_const(pumped["toughness"] - info["toughness"]))]
        t.provenance = {**{k: v for k, v in t.provenance.items() if k != "pumpedKind"}, "targetKind": (q, kind)}

    def _kind_wide_copy(self, v: Transition, q: str, kind: str) -> Transition:
        """A pump variant that moves one creature of `kind` to its pumped kind, as the pump on
        every creature of the kind (`_pump_on_kind`), `v` left as it is."""
        w = replace(v, inputs=list(v.inputs), reads=list(v.reads), outputs=list(v.outputs),
                    guards=list(v.guards), provenance=dict(v.provenance))
        self._pump_on_kind(w, q, kind, str(v.provenance["pumpedKind"]))
        return w

    def _copy_each(self, t: Transition, base: Transition, caster: str, aimed: tuple[str, str],
                   copies: Sequence[tuple[str, str, list[str]]]) -> bool:
        """The copies of a cast `t` of one target (`copies_for_each_target`), each its spell's own
        effect on one other creature: per other kind of `copies` that a variant of the same spell
        (`target_bases`) is aimed at, `t` puts a pending copy `copy:{caster}:{base.id}@{q}:{k}`
        while a creature of that kind is there (CR 707.10c), which resolves at once (urgent) as
        one of those variants does on its target: its target arcs and what it adds to its base
        (damage marked or lethal, a pump, a removal, ...), not the spell's costs nor its card's
        moves (a copy is not cast, CR 707.10). One copy per kind: what the net tracks of a kind
        (its marked damage, its bonus) is one creature's. With its target gone, the copy fizzles
        (CR 608.2b). False when no other kind has a variant."""
        variants = [v for v in self.net.transitions.values()
                    if self.target_bases.get(v.id) is base and v.kind == base.kind
                    and not v.provenance.get("targets") and not v.provenance.get("copiesForEach")]
        made = False
        for q, k, zones in copies:
            if (q, k) == aimed:
                continue  # the creature it targets, and the others of its kind with it
            own = [v for v in variants if v.provenance.get("target") == k and any(
                p in zones for p, _ in (*_arc_difference(v.inputs, base.inputs), *_arc_difference(v.reads, base.reads)))]
            if not own:
                continue
            # a pump moves one creature to its pumped kind (`_pump_variants`): every creature of
            # the kind gets a copy, so the copy is the kind's bonus
            own = [self._kind_wide_copy(v, q, k) if v.provenance.get("pumpedKind") else v for v in own]
            pending = f"copy:{caster}:{base.id}@{q}:{k}"
            t.outputs.append((pending, Least(const(1), Lin(0.0, tuple((BIG_GUARD, z, False) for z in zones)))))
            made = True
            if pending in self.net.places:
                continue  # its resolutions made for another variant of the same cast
            self.net.place(pending, "rule", caster)
            for v in own:
                self.net.add(Transition(
                    f"{v.id}~copy", "resolve", caster, base.card, f"{v.label} (a copy)",
                    inputs=[(pending, const(1)), *_arc_difference(v.inputs, base.inputs)],
                    reads=_arc_difference(v.reads, base.reads), guards=_guard_difference(v.guards, base.guards),
                    outputs=_arc_difference(v.outputs, base.outputs),
                    transfers=[m for m in v.transfers if m not in base.transfers],
                    resets=[r for r in v.resets if r not in base.resets], urgent=True,
                    provenance={**v.provenance, "copyOf": base.id}))
            self.net.add(Transition(
                f"{base.id}@{q}:{k}~copy~fizzle", "resolve", caster, base.card, f"{base.label} -> {k} (a copy fizzles)",
                inputs=[(pending, const(1))], guards=[Guard(z, "<=", const(0)) for z in zones], urgent=True,
                provenance={"card": base.card, "copyOf": base.id, "fizzle": True}))
        return made

    def _steal_each(self, t: Transition, caster: str, copies: Sequence[tuple[str, str, list[str]]]) -> None:
        """The copies of a change of control: each other creature of `copies` not the caster's
        goes to the caster's stolen kind, where the cast puts its own target."""
        arrived = next((p.split(":", 1)[0] for p, _ in t.outputs if p.startswith(tuple(
            f"{z}:{caster}:stolen:" for z in BATTLEFIELD_ZONES))), "bf")
        moved: list[tuple[float, str, bool]] = []
        for q, k, zones in copies:
            if q == caster:
                continue  # its controller's already
            stolen = self.stolen_kind(caster, q, k)
            self.net.place(f"{arrived}:{caster}:{stolen}", "zone", caster)
            t.transfers += [(z, f"{arrived}:{caster}:{stolen}") for z in zones]
            moved += [(1.0, z, False) for z in zones]
        if not moved:
            return
        # the counts of the others: all of them, but the target the cast takes itself
        q = next(c[0] for c in copies if c[0] != caster)
        others = Lin(-1.0, tuple(moved), floor=0.0)
        t.inputs += [(f"creatures:{q}", others), (f"perms:{q}", others)]
        t.outputs += [(f"creatures:{caster}", others), (f"perms:{caster}", others)]

    def _held_mark(self, t: Transition) -> tuple[str, str, str] | None:
        """The `held:` mark of a targeted move of mine that may wait on the stack (`held_targets`,
        `kept_spells`): (the mark, the target's side, its kind), or None. Mine only: the search
        answers for the opponent between my move and its resolution; it has no point where I
        answer theirs."""
        base = self.target_bases.get(t.id)
        aimed = t.provenance.get("target")
        if base is None or aimed is None or t.side != "me" or t.kind not in {"cast", "activate", "trigger"}:
            return None
        target = next((p for p, _ in (*_arc_difference(t.inputs, base.inputs), *_arc_difference(t.reads, base.reads))
                       if p.split(":", 2)[2:] == [str(aimed)] and p.split(":", 1)[0] in BATTLEFIELD_ZONES
                       or self.net.pairs.get(p, ("", ""))[1] == str(aimed)), None)  # a blocked attacker
        if target is None:
            return None
        q = target.split(":", 2)[1]
        return f"held:{t.side}:{base.id}@{q}:{aimed}", q, str(aimed)

    def _resolutions(self, mark: str, variants: Sequence[Transition], base: Transition) -> list[Transition]:
        """A waiting move's resolutions, one per variant: the held mark and the stack's lock
        taken, then what the variant does beyond its base (its target), and all it outputs."""
        lock = f"stack:{base.side}"
        return [Transition(
            f"{t.id}~resolve", "resolve", t.side, t.card, f"{t.label} (resolves)",
            inputs=[(mark, const(1)), (lock, const(1)), *_arc_difference(t.inputs, base.inputs)],
            reads=_arc_difference(t.reads, base.reads), guards=_guard_difference(t.guards, base.guards),
            outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
            provenance={**t.provenance, "held": mark}) for t in variants]

    def keepable_spells(self) -> dict[str, tuple[str, str, list[Transition], Transition]]:
        """The targeted casts of mine a copy effect of mine may copy (`stack_copies`): per `held:`
        mark, (the target's side, its kind, the variants, their base). Read before
        `held_targets` takes the variants whose target the opponent may answer."""
        if not self.stack_copies:
            return {}
        groups: dict[str, tuple[str, str, list[Transition], Transition]] = {}
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or (found := self._held_mark(t)) is None:
                continue
            base = self.target_bases[t.id]
            definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            if base.id in self.enter_targets or not self._copy_sources(str(t.side), definition):
                continue
            mark, q, aimed = found
            groups.setdefault(mark, (q, aimed, [], base))[2].append(t)
        return groups

    def _copy_sources(self, side: str, definition: Mapping[str, Any]) -> list[str]:
        """The copy trigger places (`stack_copies`) of `side` whose filter accepts a spell of `definition`."""
        return [place for place, (s, _, where, _) in sorted(self.stack_copies.items())
                if s == side and (not where or self._matches(definition, where))]

    def kept_spells(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """A spell of mine I keep on the stack while I go on acting (CR 117.3c: its caster gets
        priority first), so that a copy effect of mine copies it (`stack_copies`). `~keep` pays its
        costs with its target there and marks `kept:{side}:{move}@{target}` and the lock
        `kept:{side}`; `~release` (my move) turns it into the `held:` mark of the same move, which
        resolves once the opponent passes, as a held move does (`held_targets`, `resolve_held`).
        No step ends while it is kept. Giving the opponent a window between the keep and my next
        move only adds answers of theirs, so a proof through it holds.

        The bound: a keep is offered only for a targeted spell of mine that a copy effect of mine
        accepts (`keepable_spells`), only while a card with that copy effect is in my hand or on
        the battlefield, and one spell kept at a time."""
        for mark, (q, kind, variants, base) in groups.items():
            side = str(base.side)
            kept, lock = mark.replace("held:", "kept:", 1), f"kept:{side}"
            self.net.place(kept, "rule", side)
            self.net.place(lock, "rule", side)
            if mark not in self.net.resolvers:
                # its target nobody answers: atomic casts as before, and the resolutions of the
                # kept one once released
                steps = self._resolutions(mark, variants, base)
                zones = _target_zones(variants, base, q, kind, self.net.pairs)
                own = [(p, w) for p, w in base.outputs if _own_place(p, side, str(base.card or ""))]
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", side, base.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (f"stack:{side}", const(1))],
                    guards=[Guard(place, "<=", const(0)) for place in zones], outputs=own,
                    provenance={**variants[0].provenance, "held": mark, "fizzle": True}))
                for step in steps:
                    self.net.add(step)
                self.net.resolvers[mark] = steps
            definition = self.definitions.get(side, {}).get(str(base.card)) or {}
            cards = sorted({str(self.stack_copies[place][1]) for place in self._copy_sources(side, definition)})
            near = [f"{zone}:{side}:{card}" for card in cards for zone in ("hand", *BATTLEFIELD_ZONES)
                    if f"{zone}:{side}:{card}" in self.net.places]
            if not near:
                continue
            source = Guard(near[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in near[1:]), floor=-BIG_GUARD))
            for place in _target_zones(variants, base, q, kind, self.net.pairs):
                self.net.add(Transition(
                    f"{base.id}@{kind}~keep{_zone_suffix(place, self.net.pairs)}",
                    base.kind, side, base.card, f"{base.label} -> {kind} (kept on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER), source],
                    outputs=[(kept, const(1)), (lock, const(1))], generic=base.generic, max_fires=base.max_fires,
                    provenance={**variants[0].provenance, "kept": kept}))
            self.net.add(Transition(
                f"{base.id}@{kind}~release", "activate", side, base.card, f"{base.label} -> {kind} (let it resolve)",
                inputs=[(kept, const(1)), (lock, const(1))],
                guards=[Guard(f"stack:{side}", "<=", const(0), ORDER)],
                outputs=[(mark, const(1)), (self.net.place(f"stack:{side}", "rule", side), const(1))],
                provenance={"card": base.card, "release": kept, "held": mark}))
        for lock in sorted({f"kept:{base.side}" for _, _, _, base in groups.values()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def copy_stack_items(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """"Copy target instant or sorcery spell you control" (`copyStackItem`; its trigger's place
        `trig:{side}:{card}:copy{i}`, `stack_copies`): it copies a spell of mine kept on the stack
        (`kept_spells`), which stays there. One move per kept mark it may read and per variant of
        that spell (a new target, when the copy may choose one; else the kept one's): the variant's
        target arcs and the spell's effects, not its card's own moves (a copy is not cast and goes
        to no zone, CR 707.10, 707.12). The copy resolves as the trigger does. With no kept spell
        it accepts, the trigger does nothing (no target, CR 603.3d)."""
        for place, (side, card, where, new_targets) in sorted(self.stack_copies.items()):
            marks: list[str] = []
            for mark, (_, _, variants, base) in sorted(groups.items()):
                definition = self.definitions.get(side, {}).get(str(base.card)) or {}
                if base.side != side or where and not self._matches(definition, where):
                    continue
                kept = mark.replace("held:", "kept:", 1)
                marks.append(kept)
                cast = {p for p, _, _ in self.listeners.get(f"spellCast:{side}", [])}
                effects = [(p, w) for p, w in base.outputs
                           if p.split("@", 1)[0] not in cast and not _card_move_place(p, side, str(base.card))]
                choices = [v for _, _, vs, b in groups.values() if b is base for v in vs] if new_targets else variants
                for v in {v.id: v for v in choices}.values():
                    copy = Transition(
                        f"trigger:{side}:{card}:copy~{v.id}~{kept}", "trigger", side, card,
                        f"{card} copies {v.label}",
                        inputs=[(place, const(1)), *_arc_difference(v.inputs, base.inputs)],
                        reads=[(kept, const(1)), *_arc_difference(v.reads, base.reads)],
                        guards=_guard_difference(v.guards, base.guards),
                        outputs=[*effects, *_arc_difference(v.outputs, base.outputs)],
                        transfers=list(v.transfers), resets=list(v.resets),
                        provenance={**v.provenance, "card": card, "copies": kept, "path": "copyStackItem"})
                    if not _no_op(copy):  # a copy that gives back all it takes (its own source
                        self.net.add(copy)  # flickered from where it is, for nothing): a cycle
            self.net.add(Transition(
                f"trigger:{side}:{card}:copy~none~{place}", "trigger", side, card, f"{card} has no spell to copy",
                inputs=[(place, const(1))], guards=[Guard(m, "<=", const(0)) for m in marks],
                provenance={"card": card, "path": "copyStackItem", "declined": True}))

    def stack_waits(self) -> None:
        """No step ends while a move of a player waits on the stack (CR 117.4, 500.2), whatever put
        it there: a held move (`held_targets`), a kept spell let go (`kept_spells`), a held
        activation (`held_activations`). Each `stack:{side}` lock guards every pass, so a waiting
        move none of whose resolutions can fire is a line that cannot go on, not a spell that
        stays on the stack, its effect never done, while the turn goes by."""
        locks = sorted(p for p in self.net.places if p.startswith("stack:"))
        if not locks:
            return
        for t in self.net.transitions.values():
            if t.kind != "pass":
                continue
            guarded = {g.place for g in t.guards if g.op == "<="}
            t.guards += [Guard(lock, "<=", const(0), ORDER) for lock in locks if lock not in guarded]

    def _retargets(self, retarget: Mapping[str, tuple[Transition, str]], originals: Mapping[str, Transition]) -> None:
        """An enter trigger whose first target left before it was put on the stack takes another
        (CR 603.3d): one choice of mine per target its card's variants name, the permanent already
        there. It is not optional while one is left (my passes wait for it); with none left, it
        is removed from the stack."""
        for again, (base, side) in retarget.items():
            variants = [t for tid, t in originals.items() if self.target_bases.get(tid) is base]
            places: list[str] = []
            for t in variants:
                taken = _arc_difference(t.inputs, base.inputs)
                read = _arc_difference(t.reads, base.reads)
                places += [p for p, _ in (*taken, *read) if p.split(":", 1)[0] in BATTLEFIELD_ZONES
                           and p.split(":", 2)[2:] == [str(t.provenance.get("target"))]]
                self.net.add(Transition(
                    f"{t.id}~retarget", "trigger", t.side, t.card, f"{t.label} (its trigger's new target)",
                    inputs=[(again, const(1)), *taken], reads=read, guards=_guard_difference(t.guards, base.guards),
                    outputs=_arc_difference(t.outputs, base.outputs), transfers=list(t.transfers),
                    resets=list(t.resets), provenance={**t.provenance, "retarget": again}))
            self.net.add(Transition(
                f"{base.id}~notarget", "trigger", side, base.card, f"{base.label}: its trigger has no target",
                inputs=[(again, const(1))], guards=[Guard(p, "<=", const(0)) for p in sorted(set(places))],
                provenance={"retarget": again}))
            for t in self.net.transitions.values():
                if t.kind == "pass" and t.side == side:
                    t.guards.append(Guard(again, "<=", const(0)))

    def forced_triggers(self) -> None:
        """A triggered ability with nothing to choose (one way to resolve it: no target, no
        "you may", no mode) resolves without its controller's say: its transition is urgent, so
        no search can leave it pending (an opponent's "when this dies, each player loses 4 life"
        hits me in the middle of my turn; my own "when this dies, I lose 2" costs me even when a
        plan would rather skip it). Run last, once every transition exists."""
        consumers: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            for place, _ in t.inputs:
                if place.startswith("trig:"):
                    consumers[place].append(t)
        for ts in consumers.values():
            ts = [t for t in ts if not t.provenance.get("noTarget")]  # its no-target removal waits on none
            # the card a discard takes (`_named_discards`) is no choice of the trigger's: the
            # discarding player's, which the net leaves to the hand's order
            if len({t.id.split("~discard:", 1)[0] for t in ts}) == 1 and \
                    all(t.kind == "trigger" and t.id.startswith("trigger:") for t in ts):
                for t in ts:
                    t.urgent = True

    def _event_amount(self, t: Transition, place: str, amount: str | None) -> Transition:
        """A trigger that reads its event's value ("whenever you gain life, ... that much") takes
        it from a place the event fills with that value beside the trigger's token (`player_signals`):
        the trigger spends what is there. Two copies of the listener: the first takes all of it."""
        placeholder = f"bound:event:{amount}"
        if amount is None or not any(placeholder in w.places() for _, w in [*t.inputs, *t.outputs]):
            return t
        pooled = self.net.place(f"{place}:amount", "event", t.side)
        self.event_amounts[place] = pooled
        stats = {placeholder: tokens(pooled)}
        t.inputs = [*_bind_arcs(t.inputs, stats), (pooled, tokens(pooled))]
        t.outputs = _bind_arcs(t.outputs, stats)
        return t

    def draw_signals(self) -> None:
        """Each card a player draws (CR 121.2) fires the triggers that listen to that player's
        draws: one token per copy of the listening card on the battlefield. Every draw move gets
        it, whichever pass made it (an unseen card, a known top card), and once. Run last."""
        for t in self.net.transitions.values():
            if t.kind != "draw" or t.side not in self.net.players:
                continue
            fed = self.signal(f"cardDrawn:{t.side}")
            if not {p for p, _ in fed} & {p for p, _ in t.outputs}:
                t.outputs += fed

    def player_signals(self) -> None:
        """A player's life gain (each event, CR 119.9) and discard (each card discarded, CR
        701.9a) fire the triggers that listen to that player: one token per copy of the
        listening card on the battlefield, per card discarded. Draws: `draw_signals`."""
        for t in self.net.transitions.values():
            for side in self.net.players:
                gained = [w for p, w in t.outputs if p == f"lifeGained:{side}" and w.constant() != 0]
                if gained:
                    t.outputs += self.signal(f"lifeGained:{side}")
                    # the value, while a listener is there to take it (its trigger token's place)
                    t.outputs += [(self.event_amounts[place], Least(w, Lin(0.0, tuple((1e6, p, h) for _, p, h in self.on_battlefield(s, card).terms))))
                                  for place, s, card in self.listeners.get(f"lifeGained:{side}", [])
                                  if place in self.event_amounts for w in gained]
                for p, w in list(t.outputs):
                    if p != f"discarded:{side}":
                        continue
                    cards = w.constant() if w.constant() is not None else \
                        w.a.constant() if isinstance(w, Least) else None
                    if cards != 0:
                        t.outputs += [(place, Lin(0.0, tuple((c * (cards or 1.0), q, h) for c, q, h in weight.terms)))
                                      if isinstance(weight, Lin) else (place, weight)
                                      for place, weight in self.signal(f"playerDiscardedCard:{side}")]

    def combat_signals(self) -> None:
        """A creature's own combat triggers (CR 508.1m: when it attacks; CR 510.3a: when it deals
        combat damage to a player) get a token from its attack, from each of its unblocked
        hits (one per combat damage step) and from a strike that tramples over its blockers
        (when the excess is not 0); its block triggers from the blocks (`block_signals`)."""
        for place, side, name, event in self.combat_triggers:
            for t in self.net.transitions.values():
                if t.side != side or t.card != name:
                    continue
                if event == "declaredAttacker" and t.kind == "attack" or \
                        event == "combatDamageToPlayer" and t.kind == "hit" and t.id.startswith(f"hit:{side}:"):
                    t.outputs.append((place, const(1)))
                elif event == "combatDamageToPlayer" and t.kind == "strike":
                    # a blocked trampler's excess, or what it tramples over several blockers
                    excess = [w for p, w in t.outputs if p.startswith("lifeLost:") and p != f"lifeLost:{side}"]
                    if excess:
                        t.outputs.append((place, Least(const(1), excess[0])))
        self.block_signals()

    def block_signals(self) -> None:
        """A creature's own block triggers (`_block_event`) get tokens from the blocks: "whenever
        this becomes blocked by a creature" one per creature blocking it (CR 509.3d), from the
        first block (one creature, two with menace) and from each creature that joins it
        (`#help`), "by one or more" once, from the first block; "whenever this blocks" one per
        creature of the card that blocks. A filter on the
        other creature counts only the blockers (or the attacker) it accepts."""
        for place, side, name, (role, where, once) in self.block_triggers:
            for t in self.net.transitions.values():
                if t.kind != "block":
                    continue
                attacker = next((p.split(":", 2) for p, _ in (*t.inputs, *t.reads)
                                 if p.startswith(("atk:", "blockedKind:"))), None)
                if attacker is None:
                    continue
                _, p, a = attacker
                blockers = [(p_b.split(":", 2)[1], p_b.split(":", 2)[2], w.constant() or 0.0)
                            for p_b, w in t.inputs if p_b.startswith("bf:")]
                if role == "blockedBy":
                    if p != side or self.net.kinds.get((p, a), {}).get("card") != name:
                        continue
                    count = sum(n for q, b, n in blockers if self._block_partner(q, b, where))
                    if once:
                        count = min(count, 0.0 if t.id.endswith("#help") else 1.0)
                else:
                    count = sum(n for q, b, n in blockers if q == side and
                                self.net.kinds.get((q, b), {}).get("card") == name)
                    count = count if self._block_partner(p, a, where) else 0.0
                if count:
                    t.outputs.append((place, const(count)))

    def _block_partner(self, side: str, kind: str, where: Any) -> bool:
        """Whether the creature of `kind` passes a block trigger's filter on the other creature
        (no filter: any creature; a kind no list defines: only with no filter)."""
        if not where:
            return True
        info = self.net.kinds.get((side, kind), {})
        definition = self.definitions.get(side, {}).get(str(info.get("card") or kind))
        return definition is not None and self.kind_accepts(definition, info, where)

    def zone_change_signals(self) -> None:
        """A permanent leaving the battlefield fires the dies / leaves triggers that watch it.

        Read once every transition is built, from its arcs: a transition that takes a permanent
        off a side's count (`perms`, not given back) moves the permanent it consumes from a
        battlefield place (or, for a combat death, the creature whose damage it reads) to the
        zone its outputs name: the graveyard (a creature there "dies"; a token too), exile, hand
        or library. Each trigger watching that permanent gets a token: its own trigger (one per
        leaving copy) or a watcher (one per copy of the watching card in play; "another" leaves
        the watcher out when it is the one leaving)."""
        if not self.watchers:
            return
        for t in list(self.net.transitions.values()):
            for side, kind, zone in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature")
                died = zone == "gy" and creature
                for w in self.watchers:
                    if w["died"] and not died:
                        continue
                    leaving_self = side == w["side"] and card == w["card"]
                    if w.get("bare") and info is not None and (info.get("counted") or 0) * (1 if w["bare"] == "+1/+1" else -1) > 0:
                        continue  # it had +1/+1 counters (undying) or -1/-1 counters (persist) on it
                    if w["self"]:
                        if leaving_self:  # split per kind when it reads the kind that left
                            held = f"mctr:{side}:{kind}"
                            t.outputs.append(((w.get("kinds") or {}).get(kind, w["place"]), Unless(held, const(1))
                                              if w.get("bare") == "-1/-1" and held in self.net.places else const(1)))
                        continue
                    where, counter = _counter_filter(w["where"])
                    if side not in w["sides"] or not self._watched(side, card, creature, where):
                        continue
                    # the watcher's copies there as the event began: those that died with it in
                    # the same check too (`dying:`, CR 603.10a)
                    dying = f"dying:{w['side']}:{w['card']}"
                    presence: Expr = Lin(-1.0 if (w["another"] and leaving_self) else 0.0,
                                         tuple((1.0, f"{z}:{w['side']}:{w['card']}", False) for z in BATTLEFIELD_ZONES) +
                                         (((1.0, dying, False),) if dying in self.net.places else ()),
                                         floor=0.0)
                    if counter is not None:
                        # "a creature with a counter on it": its kind's counters (`ctr:`, `mctr:`)
                        held = f"{'ctr' if counter == '+1/+1' else 'mctr'}:{side}:{kind}"
                        if held not in self.net.places:
                            continue
                        presence = Least(presence, Lin(0.0, ((BIG_GUARD, held, False),), floor=0.0))
                    fired = w["place"]
                    if fired in self.card_triggers:
                        # it acts on the card that left: none for a token (it ceases to exist)
                        if info is not None and (info.get("token") or not info.get("cardCopy")):
                            continue
                        fired = self.card_trigger(fired, side, card, zone)
                        if fired is None:
                            continue
                    t.outputs.append((fired, presence))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def damage_signals(self) -> None:
        """"Whenever this creature is dealt damage" (CR 120.3, 603.2): a token on its trigger
        place from each move that deals damage to a creature of its card's kinds on its side:
        combat strikes and assigned shares and fights (marked on `dmg:`), pings and burn (marked,
        or lethal: the variant that takes the creature away), damage to each creature (its fates).
        A `combatOnly` trigger reads only combat damage (`strike`), a `noncombatOnly` one the rest.
        Damage of 0 is no damage dealt (CR 120.8). Run once every move that deals damage is built."""
        for place, side, card, event in self.damage_triggers:
            kinds = {kind for (s, kind), info in self.net.kinds.items()
                     if s == side and str(info.get("card") or kind) == card}
            for t in list(self.net.transitions.values()):
                combat = t.kind == "strike"
                if event.get("combatOnly") and not combat or event.get("noncombatOnly") and combat:
                    continue
                dealt = self._damage_dealt(t, side, kinds)
                if dealt is not None:
                    t.outputs.append((place, dealt))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), place]}

    def _damage_dealt(self, t: Transition, side: str, kinds: set[str]) -> Expr | None:
        """One when `t` deals damage to a creature of `kinds` of `side` (at most one per move;
        read on the amount when it may be 0), else None."""
        for place, weight in t.outputs:
            zone, _, rest = place.partition(":")
            q, _, kind = rest.partition(":")
            if zone == "dmg" and q == side and kind in kinds:
                amount = weight.constant()
                if amount is not None:
                    return const(1) if amount > 0 else None
                return Least(const(1), weight)
        target = t.provenance.get("target")
        if t.provenance.get("effect") == "dealDamage" and target in kinds and \
                any(p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":", 2)[1:] == [side, str(target)]
                    for p, _ in t.inputs):
            return const(1)  # lethal: the creature it takes away was dealt the damage
        if any(t.id.startswith(f"swept:{side}:{kind}:{fate}") for kind in kinds for fate in ("dies", "finished")):
            return const(1)  # damage to each creature, lethal
        return None

    def sagas(self) -> None:
        """Sagas (CR 714): `lore:side:Saga:n` counts the Sagas of a kind with n lore counters. One
        enters with a counter (its chapter 1 triggers); each precombat main phase of its
        controller adds one (the next chapter triggers); once its last chapter has triggered and
        left the stack, it is sacrificed (CR 714.4)."""
        for (side, name), chapters in sorted(self.saga_chapters.items()):
            definition = self.definitions.get(side, {}).get(name) or {}
            final = max([int(_number((rule.get("finalChapter") or {}).get("value")))
                         for rule in definition.get("rules") or [] if isinstance(rule, Mapping)
                         and rule.get("marker") == "sagaProgression"] or [max(c for c, _ in chapters)])
            lore = [f"lore:{side}:{name}:{n}" for n in range(final + 1)]
            for place in lore[1:]:
                self.net.place(place, "counter", side)

            def fills(n: int, weight: Expr, chapters: list[tuple[int, str]] = chapters) -> list[tuple[str, Expr]]:
                return [(place, weight) for chapter, place in chapters if chapter == n]

            here = {f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES}
            for t in list(self.net.transitions.values()):
                if any(p in here for p, _ in t.inputs) or t.kind == "pass":
                    continue
                entered = [w for p, w in t.outputs if p in here]
                for weight in entered:  # it enters with its first lore counter
                    t.outputs += [(lore[1], weight), *fills(1, weight)]
            passed = self.net.transitions.get(f"pass:{side}:draw")
            if passed is not None:
                # precombat main: a lore counter on each (CR 714.3b), last chapter first so a
                # Saga moves one chapter only
                for n in range(final - 1, 0, -1):
                    passed.outputs += fills(n + 1, tokens(lore[n]))
                    passed.transfers.append((lore[n], lore[n + 1]))
            last = [place for chapter, place in chapters if chapter == final]
            self.net.add(Transition(
                f"saga:{side}:{name}:sacrificed", "sacrifice", side, name, f"{name} is sacrificed (last chapter)",
                urgent=True, guards=[Guard(place, "<=", const(0)) for place in last],
                inputs=[(lore[final], const(1)), (f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1))],
                outputs=[(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))],
                provenance={"card": name, "saga": final}))

    def attached_death_signals(self) -> None:
        """"When the creature this is attached to dies": every move that puts a creature of a kind
        into the graveyard fires the trigger of each Aura (`enchants:`) or Equipment (`carry:`) of
        that name linked to the kind, once. Which creature of a kind dies is not told apart: with
        a link to the kind, the one that dies may be the one it is attached to. Run once every move
        that takes a creature away is built."""
        if not self.attached_deaths:
            return
        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                if (q, kind) not in self.net.kinds:
                    continue
                info = self.net.kinds[(q, kind)]
                for place, side, name in self.attached_deaths:
                    if zone not in self.attached_zones.get(place, {"gy"}):
                        continue
                    links = [p for p in (f"enchants:{side}:{name}:{q}:{kind}",
                                         *([f"carry:{side}:{name}:{kind}"] if q == side else []))
                             if p in self.net.places]
                    if not links:
                        continue
                    fired = place
                    if place in self.card_triggers:
                        # "return that card": the card the creature was (none for a token)
                        split = None if info.get("token") or not info.get("cardCopy") else \
                            self.card_trigger(place, q, str(info.get("card")), zone)
                        if split is None:
                            continue
                        fired = split
                    t.outputs.append((fired, Least(const(1), Lin(0.0, tuple((1.0, p, False) for p in links)))))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def copy_token_kinds(self) -> None:
        """The kinds of the token copies a trigger makes of the card its event names ("create a
        token that's a copy of it, except it's 1/1", `_event_card_plan`): one per creature card of
        its controller's the event may name, registered with the cards' own kinds so every move
        that enumerates kinds sees them."""
        for side in ("me", "opponent"):
            for definition in self.definitions[side].values():
                for rule in definition.get("rules") or []:
                    plan = _event_card_plan(rule) if isinstance(rule, Mapping) and \
                        rule.get("kind") == "triggeredAbility" else None
                    if plan is None or not plan["copied"]:
                        continue
                    event = rule.get("event") or {}
                    events = event.get("events") if event.get("kind") == "oneOf" else [event]
                    filters = [item.get("where") for item in events or [] if isinstance(item, Mapping)]
                    for card, copied in self.definitions[side].items():
                        info = self.net.kinds.get((side, card))
                        if info is None or info.get("token") or not _is_type(copied, "Creature") or \
                                not any(not where or self._matches(copied, where) for where in filters or [None]):
                            continue
                        self.copy_kind(side, card, plan["copy"])

    def _enter_triggers(self, side: str, card: str) -> tuple[list[tuple[str, Expr]], list[tuple[str, Expr]]]:
        """The enter triggers of `card` as it enters by a move that is not its cast (as
        `picked_enters` reads them): the arcs of those with nothing to choose, and a place on the
        stack for each with a target or a condition (`_pending_enter`)."""
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        for k, (ins, outs, more) in enumerate(self.etb.get(f"{side}:{card}", [])):
            if more:
                outputs.append((self._pending_enter(side, card, k, ins, outs, more), const(1)))
                continue
            inputs += list(ins)
            outputs += list(outs)
        for k, ((ins, outs, more), (place, least)) in enumerate(self.etb_if.get(f"{side}:{card}") or []):
            outputs.append((self._pending_enter(side, card, f"if{k}", ins, outs, more, condition=(place, least)),
                            const(1)))
        return inputs, outputs

    def card_trigger(self, place: str, q: str, card: str, zone: str) -> str | None:
        """The trigger place of `place` (a trigger acting on the card its event names,
        `card_triggers`) for the card `card` of `q` that left the battlefield to `zone`, and its
        resolution, built once: the card moves from that zone ("exile it", "return that card to
        the battlefield" with its enter triggers, "return it to its owner's hand"), then a token
        copy of it enters ("If you do, create a token that's a copy of it", with the card's enter
        triggers, CR 707.2). A move needs the card still there; with it gone the trigger does
        nothing. None (not built) for another player's card, a card in another zone than the
        graveyard or exile, or a copy of a noncreature card."""
        spec = self.card_triggers[place]
        side, name, index, plan = spec["side"], spec["card"], spec["index"], spec["plan"]
        definition = self.definitions.get(q, {}).get(card)
        copy = bool(plan["copied"])
        if q != side or definition is None or zone not in {"gy", "exile"} or \
                (copy and not _is_type(definition, "Creature")):
            self.net.unclassified["trigger:eventCard:notBuilt"] += 1
            return None
        at = f"{place}@{card}" + ("" if zone == "gy" else f":{zone}")
        if at in self.net.places:
            return at
        self.net.place(at, "event", side, f"{self.net.places[place].label} ({card})")
        held = [(f"gy:{q}:{card}", const(1)), (f"gy:{q}", const(1))] if zone == "gy" else [(f"exile:{q}", const(1))]
        inputs: list[tuple[str, Expr]] = [(at, const(1))]
        outputs: list[tuple[str, Expr]] = []
        to = plan["to"]
        if to is not None:
            inputs += held
            if to == "exile":
                outputs.append((f"exile:{q}", const(1)))
            elif to == "hand":
                outputs += [(f"hand:{q}:{card}", const(1)), (f"hand:{q}", const(1))]
            else:  # the battlefield, under its controller's control: it enters as itself
                ins, outs = self._enter_triggers(q, card)
                inputs += ins
                outputs += [*self.enter_arcs(q, card, definition), *outs]
        if copy:
            token = self.copy_kind(q, card, plan["copy"])
            info = self.net.kinds[(q, token)]
            ready = "haste" in info["keywords"]
            outputs += [(f"creatures:{q}", const(1)), (f"perms:{q}", const(1)),
                        (f"{'bf' if ready else 'new'}:{q}:{token}", const(1)),
                        *([(f"artifacts:{q}", const(1))] if _is_type(definition, "Artifact") else []),
                        *self._tokens_enter(q, token, const(1), {"Creature", *_permanent_types(definition)})]
            ins, outs = self._enter_triggers(q, card)
            inputs += ins
            outputs += outs
        suffix = f"@{card}" + ("" if zone == "gy" else f":{zone}")
        provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects", "eventCard": card}
        t = self.net.add(Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name,
            f"{name} trigger ({card}{'' if zone == 'gy' else ', ' + zone})", inputs=inputs, outputs=outputs,
            urgent=not plan["optional"], provenance=provenance))
        if plan["optional"]:
            self.net.add(Transition(
                f"{t.id}:declined", "trigger", side, name, f"{name} trigger declined ({card})",
                inputs=[(at, const(1))], provenance={**provenance, "declined": True}))
        elif to is not None:
            # the card has left the zone it was put into: the trigger does nothing (CR 400.7)
            self.net.add(Transition(
                f"{t.id}:gone", "trigger", side, name, f"{name} trigger ({card} gone)", urgent=True,
                inputs=[(at, const(1))], guards=[Guard(held[0][0], "<=", const(0))],
                provenance={**provenance, "declined": True}))
        return at

    def installed_triggers(self) -> None:
        """The resolution of each trigger an effect created (`_installs`): its effects' arcs (a
        -1/-1 on each other creature shrinks their kinds, `_team_pump`), one variant per target."""
        for listener, spec in list(self.installed.items()):
            side, name, index = spec["side"], spec["card"], spec["index"]
            self._only_path = f"{spec['path']}.effects"
            try:
                inputs, outputs, picks = self.effect_arcs(side, name, index)
            finally:
                self._only_path = None
            provenance = {"card": name, "ability": index, "path": spec["path"], "installed": listener}
            base = Transition(
                f"trigger:{side}:{name}:{index}:{spec['pending'].rsplit(':', 1)[1]}", "trigger", side, name,
                f"{name} created trigger ({self.net.places[spec['pending']].label})",
                inputs=[(spec["pending"], const(1)), *inputs], outputs=list(outputs), provenance=provenance)
            for variant in self.expand_picks(base, picks):
                self.net.add(variant)
            if _optional(spec["effects"]):
                self.net.add(Transition(f"{base.id}:declined", "trigger", side, name, f"{base.label} declined",
                                        inputs=[(spec["pending"], const(1))],
                                        provenance={**provenance, "declined": True}))

    def installed_signals(self) -> None:
        """A permanent leaving the battlefield (a creature dying: destroyed, sacrificed, in combat
        or with no toughness left, `zero_toughness_dies`) fires each created trigger whose event
        it matches, once per listener set (`_installs`). Run once every move that takes a
        permanent away is built."""
        from .graph import other

        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                info = self.net.kinds.get((q, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(q, {}).get(card, {}), "Creature")
                for listener, spec in self.installed.items():
                    event, side = spec["event"], spec["side"]
                    if event.get("kind") == "permanentDied" and not (zone == "gy" and creature):
                        continue
                    player = (event.get("player") or {}).get("kind")
                    sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                        [side] if player in {"controllerOf", "you"} else [side, other(side)]
                    where, _ = _counter_filter(event.get("where"))
                    if q not in sides or not self._watched(q, card, creature, where) or \
                            (event.get("excludeSource") and q == side and card == spec["card"]):
                        continue
                    t.outputs.append((spec["pending"], tokens(listener)))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), spec["pending"]]}

    def blocked_targets(self) -> None:
        """A move aimed at an attacking creature (its `:attacking` target variant, taken or read
        from `atk:`: "target attacking creature", or removal aimed at an attacker) may aim at it
        once blocked (its pair place), between its strikes (`struck`) or once it has struck
        (`done`): it is still an attacking creature on the battlefield (CR 506.4) until combat
        ends. Taken from its pair, it leaves its blockers blocking nothing (as `dooms` does). Run
        once combat exists. Damage marked on an attacker is not read there (more moves)."""
        for t in list(self.net.transitions.values()):
            base = self.target_bases.get(t.id)
            target = t.provenance.get("target")
            if base is None or target is None or ":attacking" not in t.id:
                continue
            at = next(((i, p) for i, (p, _) in enumerate([*t.inputs, *t.reads])
                       if p.startswith("atk:") and p.split(":", 2)[2] == str(target)
                       and p.split(":")[1] in self.net.players), None)
            if at is None:
                continue
            index, place = at
            q = place.split(":")[1]
            wheres = [f"{zone}:{q}:{target}" for zone in ("struck", "done")] + \
                [pair for pair, held in sorted(self.net.pairs.items()) if held == (q, str(target))]
            for where in wheres:
                if where not in self.net.places:
                    continue
                blocked = [(f"blockedKind:{q}:{target}", Least(const(1), tokens(f"blockedKind:{q}:{target}")))] \
                    if where in self.net.pairs else []
                inputs, reads = list(t.inputs), list(t.reads)
                if index < len(inputs):
                    inputs[index] = (where, inputs[index][1])
                else:
                    reads[index - len(inputs)] = (where, reads[index - len(inputs)][1])
                tag = where.split(":", 3)[3].replace(":", "@") if where in self.net.pairs else where.split(":")[0]
                variant = self.net.add(replace(
                    t, id=f"{t.id}@{tag}", label=f"{t.label} ({tag})", inputs=[*inputs, *blocked], reads=reads,
                    outputs=list(t.outputs), guards=list(t.guards), resets=list(t.resets),
                    transfers=list(t.transfers), provenance=dict(t.provenance)))
                self.target_bases[variant.id] = base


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
    net = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, known_depth=known_depth).build()
    for _ in range(KIND_PASSES - 1):
        known = set(seed) if seed is not None else set(net.builder_base_kinds)
        if set(net.kinds) <= known:
            break
        seed = {key: dict(info) for key, info in net.kinds.items()}
        net = NetBuilder(deck_a, deck_b, zero_test_library=zero_test_library, seed_kinds=seed,
                         known_depth=known_depth).build()
    return net


KIND_PASSES = 3
"""Builds of a net at most (`build_petri_net`): the first makes the derived kinds, the next see
them all; a third covers a kind derived from one only the second made."""


def _any_controller(event: Mapping[str, Any]) -> bool:
    """"Whenever a creature enters", under anyone's control (`anyController`, CR 603.2)."""
    return event.get("kind") == "permanentEntered" and bool(event.get("anyController")) and not event.get("player")


def _on_event_controller(effects: Any) -> bool:
    """Effects done to the controller (or owner) of the object the event names ("deals 1 damage
    to that creature's controller")."""
    from .cast_profile import _walk
    from .walker import TRIGGERING_OBJECTS

    return any(node.get("kind") in {"controllerOf", "ownerOf"} and
               (node.get("object") or {}).get("kind") in TRIGGERING_OBJECTS for node in _walk(effects))


PLAYER_EVENTS = {"cardDrawn": "a card drawn", "lifeGained": "life gained", "playerDiscardedCard": "a card discarded"}
"""Player events the net signals (`player_signals`), with their trigger label."""


def _fight(definition: Mapping[str, Any]) -> dict[str, Any] | None:
    """A spell's fight between a chosen creature of its caster's and a chosen creature of
    another player's, and the fixed +X/+Y the spell gives the first (0, 0 if none)."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
        fight = next((e for e in effects if e.get("kind") == "fightPermanents"), None)
        first, second = ((fight or {}).get(k) or {} for k in ("first", "second"))
        if fight is None or first.get("kind") != "chosenTarget" or second.get("kind") != "chosenTarget":
            continue
        pump = (0.0, 0.0)
        for e in effects:
            values = [e.get(k) or {} for k in ("power", "toughness")]
            if e.get("kind") == "modifyPowerToughness" and (e.get("object") or {}).get("id") == first.get("id") and \
                    all(v.get("kind") == "integer" for v in values):
                pump = (_number(values[0].get("value")), _number(values[1].get("value")))
        return {"pump": pump, "first": str(first.get("id"))}
    return None


def _deathtouch_mark(dealt: Lin, info: Mapping[str, Any], toughness: Lin) -> Lin:
    """The damage a fighter marks: its power, and for a deathtouch one the other's toughness too
    (any damage it deals is lethal, CR 702.2b), so the marked damage reaches it."""
    if "deathtouch" not in info["keywords"]:
        return dealt
    return Lin(dealt.const + toughness.const, (*dealt.terms, *toughness.terms), floor=dealt.floor)


def _counter_filter(where: Any) -> tuple[Any, str | None]:
    """A filter with "a +1/+1 (or -1/-1) counter on it" (`hasCounter`) split into the filter
    without that test, read on the card, and the counter, read on the kind's counters."""
    if not isinstance(where, Mapping):
        return where, None
    if where.get("kind") == "hasCounter" and where.get("counter") in {"+1/+1", "-1/-1"}:
        return None, str(where.get("counter"))
    if where.get("kind") == "and":
        rest, counter = [], None
        for operand in where.get("operands") or []:
            if isinstance(operand, Mapping) and operand.get("kind") == "hasCounter" and \
                    operand.get("counter") in {"+1/+1", "-1/-1"} and counter is None:
                counter = str(operand.get("counter"))
            else:
                rest.append(operand)
        if counter is not None:
            return ({**where, "operands": rest} if len(rest) > 1 else rest[0] if rest else None), counter
    return where, None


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
            top = _number(maximum.get("value")) if isinstance(maximum, Mapping) else _number(maximum)
            low = _number(minimum.get("value")) if isinstance(minimum, Mapping) else _number(minimum)
            options = [str(o) for o in decision.get("options") or []]
            if top > 1 and len(options) > 1:
                return str(decision.get("id")), options, max(1, int(low)), min(int(top), len(options))
    return None


def _delayed_return_step(rule: Mapping[str, Any]) -> str | None:
    """The step of "when this dies, return this card to its owner's hand at the beginning of the
    next <step>": a dies trigger of its own whose one effect installs a delayed step trigger that
    moves the card itself (`self`) to its owner's hand. None otherwise.

    A return of the card that died named as the event's card (`triggeringCard`) is not read: the
    Engine installs that delayed trigger and resolves it, but moves no card (the card stays in the
    graveyard), so a line that counts on the card in hand would not hold there. Read it again once
    the Engine moves the triggering card."""
    event = rule.get("event") or {}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if event.get("kind") != "permanentDied" or (event.get("object") or {}).get("kind") != "self" or \
            len(effects) != 1 or effects[0].get("kind") != "installDelayedStepTrigger":
        return None
    inner = [e for e in effects[0].get("effects") or [] if isinstance(e, Mapping)]
    if len(inner) != 1 or inner[0].get("kind") != "moveCards" or \
            (inner[0].get("cards") or {}).get("kind") != "self" or \
            (inner[0].get("to") or {}).get("kind") != "hand":
        return None  # (`triggeringCard`: the Engine gap above)
    return ENGINE_STEPS.get(str(effects[0].get("step")), str(effects[0].get("step")))


def _sacrificed_creature(definition: Mapping[str, Any]) -> tuple[Any, bool] | None:
    """A spell that sacrifices one of its controller's creatures, as an additional cost or as an
    effect: (the filter, whether the source is excluded), or None."""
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
                if "Creature" in _types_in(candidates.get("where")):
                    return candidates.get("where"), bool(candidates.get("excludeSource"))
        for effect in rule.get("effects") or []:
            player = (effect.get("player") or {}) if isinstance(effect, Mapping) else {}
            if isinstance(effect, Mapping) and effect.get("kind") == "sacrificePermanents" \
                    and player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self" \
                    and "Creature" in _types_in(effect.get("where")) \
                    and (effect.get("count") or {}).get("value", 1) == 1:
                return effect.get("where"), False
    return None


def _optional(rule: Mapping[str, Any]) -> bool:
    """A triggered ability whose effects start with a choice to do them ("you may", "you may
    pay"), with nothing done on a refusal."""
    return any(isinstance(e, Mapping) and e.get("kind") in OPTIONAL_EFFECTS and not e.get("declineEffects")
               for e in rule.get("effects") or [])


def _returns_self_attached(rule: Mapping[str, Any]) -> bool:
    """A trigger whose effects move its own card from the graveyard to the battlefield and attach
    it to the permanent whose entering triggered it."""
    from .cast_profile import _walk

    nodes = list(_walk(rule.get("effects")))
    return any(n.get("kind") == "moveCards" and (n.get("cards") or {}).get("kind") == "self"
               and (n.get("from") or {}).get("kind") == "graveyard" and (n.get("to") or {}).get("kind") == "battlefield"
               for n in nodes) and \
        any(n.get("kind") == "attachPermanent" and (n.get("to") or {}).get("kind") == "observedEventObject"
            for n in nodes)


COPY_EXCEPTIONS = frozenset({"setBasePowerToughness", "removeSupertype", "removeManaCost", "addSubtypes",
                             "addCardTypes"})
"""The exceptions of a token copy the net reads (CR 707.9b): its body, not legendary, no mana cost;
a type or subtype added changes nothing the net reads."""

EVENT_OBJECTS = frozenset({"triggeringCard", "triggeringPermanent"})
"""The object an event names: the card, or the permanent it was as it left (CR 400.7, 707.2: a
copy of the permanent that died is a copy of that card)."""


def _event_card_plan(rule: Any) -> dict[str, Any] | None:
    """A trigger whose every effect acts on the card its event names (`triggeringCard`, CR 400.7):
    it moves the card ("exile it", "return that card to the battlefield", "return it to its
    owner's hand") and/or makes a token copy of it ("create a token that's a copy of it, except
    it's 1/1"), maybe as a choice ("you may ..., if you do ..."). Its plan: where the card goes
    (`to`, None: it stays), the copy's body (`copy`: (power, toughness), None for the card's own
    or for no copy, `copied` telling which), and whether its controller may decline. None for a
    trigger with any other effect (its arcs are read from the effect graph)."""
    if not isinstance(rule, Mapping):
        return None
    plan: dict[str, Any] = {"to": None, "copy": None, "copied": False, "optional": False}

    def visit(effects: Any) -> bool:
        for effect in effects or []:
            if not isinstance(effect, Mapping):
                return False
            kind = effect.get("kind")
            if kind in {"optionalAction", "optionalEffects", "performAction"}:
                if effect.get("declineEffects"):
                    return False
                plan["optional"] = plan["optional"] or kind != "performAction"
                inner = [*(effect.get("effects") or effect.get("actions") or []),
                         *([effect["action"]] if isinstance(effect.get("action"), Mapping) else []),
                         *(effect.get("onPerformed") or [])]
                if not visit(inner):
                    return False
            elif kind == "moveCards" and (effect.get("cards") or {}).get("kind") in EVENT_OBJECTS and \
                    plan["to"] is None and (effect.get("to") or {}).get("kind") in {"exile", "battlefield", "hand"}:
                plan["to"] = (effect.get("to") or {}).get("kind")
            elif kind == "createTokens" and not plan["copied"]:
                token = effect.get("token") or {}
                quantity = effect.get("quantity") or {"kind": "integer", "value": 1}
                if token.get("kind") != "copyOf" or (token.get("object") or {}).get("kind") not in EVENT_OBJECTS or \
                        quantity.get("kind") != "integer" or _number(quantity.get("value")) != 1:
                    return False
                for change in token.get("except") or []:
                    if not isinstance(change, Mapping) or change.get("kind") not in COPY_EXCEPTIONS:
                        return False
                    if change.get("kind") == "setBasePowerToughness":
                        body = [change.get(key) or {} for key in ("power", "toughness")]
                        if any(v.get("kind") != "integer" for v in body):
                            return False
                        plan["copy"] = (_number(body[0].get("value")), _number(body[1].get("value")))
                plan["copied"] = True
            else:
                return False
        return True

    if not visit(rule.get("effects")) or (plan["to"] is None and not plan["copied"]):
        return None
    return plan


def _attached_departure(event: Any) -> tuple[str, ...] | None:
    """"When enchanted creature is put into exile" (a `move` event pattern whose subject is the
    permanent the source is attached to, from the battlefield, CR 603.10a): the zones it fires
    for, as the net names them; None for another event."""
    if not isinstance(event, Mapping) or event.get("kind") != "eventPattern" or event.get("lemma") != "move":
        return None
    moved = (event.get("subject") or {}).get("object") or {}
    if moved.get("kind") != "attachedPermanent" or ((moved.get("attachment") or {"kind": "self"}).get("kind") != "self") \
            or event.get("from") not in (None, "battlefield"):
        return None
    zones = {"graveyard": "gy", "exile": "exile", "hand": "hand", "library": "lib"}
    to = event.get("to")
    if to is None:
        return tuple(zones.values())
    return (zones[str(to)],) if to in zones else None


def _with_copies(weight: Expr, side: str) -> Expr:
    """A storm spell's effect: once for the spell, once per copy (the storm count)."""
    value = weight.constant()
    if value is None:
        return weight
    return Lin(value, ((value, f"storm:{side}", False),))


def _entry_copy(definition: Mapping[str, Any]) -> Any:
    """The filter of the creature a permanent may enter as a copy of, among its controller's:
    a replacement of its own entering that copies a chosen permanent. None otherwise."""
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
            if decision is not None and decision.get("kind") == "chooseBattlefieldPermanent" and \
                    decision.get("controlledByEnteringController"):
                return decision.get("where") or {"kind": "cardTypeContains", "value": "Creature"}
    return None


def _toughness_printed(definition: Mapping[str, Any]) -> float:
    toughness = str(definition.get("toughness", ""))
    return float(toughness) if toughness.lstrip("-").isdigit() else _toughness(definition)


def _entering_power(definition: Mapping[str, Any]) -> float:
    """Printed power, plus the counters it enters with at its best X (as the v1 graph's clock)."""
    from .cast_profile import entering_options

    printed = _power(definition)
    options = entering_options(definition)
    return max(0.0, printed + max(float(o["power"]) for o in options)) if options else printed
