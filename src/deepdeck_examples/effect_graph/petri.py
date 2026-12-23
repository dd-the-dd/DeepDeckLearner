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
sacrifice itself), mana colours and the statics' modifiers, which the builder sorts into four
families (permission, prohibition, cost, timing). Nothing in these modules names a card.

Rules of the end of the game (the user's design):

- each player starts with 1 `Alive` token; a loss resets the loser's `Alive` and gives +1 to every
  player still alive; a player trades n `Alive` tokens (n players) for the `Victory` token;
- "you win the game" makes every opponent lose, so the cascade gives the winner n tokens;
- if all remaining players lose at once nobody reaches n: a draw, with no special rule;
- losses are monotone thresholds on counters that only grow (life lost >= starting life + life
  gained, poison >= 10, cards removed from the library >= its size and then a draw), never zero
  tests, so a relaxation that never removes tokens can still reach them.

Losses are urgent transitions (state-based actions): while one is enabled, nothing else fires.

This module only re-exports: the code lives in one module per responsibility.

- `petri_zones`: steps, zones and place names; `petri_net`: expressions, places, guards,
  transitions, `PetriNet` (marking, `enabled`, `fire`);
- the rules net no card changes: `petri_kinds` (creature kinds and keywords), `petri_combat`
  (attacks, blocks, damage), `petri_turn` (control net, draws, end of the game);
- `petri_ir`: readers of the Engine IR several families share;
- `NetBuilder`, one class cut into layers (`petri_build_core`, `_statics`, `_effects`, `_mana`,
  `_counters`, `_targets`, `_zones`, `_attachments`, `_casts`, `_abilities`, `_combat`,
  `_stack`, `_riot`), each a subclass of the one before, then `petri_builder` (the build order and
  `build_petri_net`);
- `petri_marking`: a marking from a live Engine decision.

Import from here: `from deepdeck_examples.effect_graph.petri import build_petri_net`.
"""

from __future__ import annotations

from .petri_build_abilities import COPY_EXCEPTIONS as COPY_EXCEPTIONS
from .petri_build_abilities import EVENT_OBJECTS as EVENT_OBJECTS
from .petri_build_abilities import LAND_FILTER as LAND_FILTER
from .petri_build_abilities import PLAYER_EVENTS as PLAYER_EVENTS
from .petri_build_abilities import _any_controller as _any_controller
from .petri_build_abilities import _attached_departure as _attached_departure
from .petri_build_abilities import _block_event as _block_event
from .petri_build_abilities import _counter_filter as _counter_filter
from .petri_build_abilities import _counterpart_as_player as _counterpart_as_player
from .petri_build_abilities import _delayed_return_step as _delayed_return_step
from .petri_build_abilities import _event_card_plan as _event_card_plan
from .petri_build_abilities import _on_event_controller as _on_event_controller
from .petri_build_abilities import _optional as _optional
from .petri_build_abilities import _returns_self_attached as _returns_self_attached
from .petri_build_attachments import _enchant_filter as _enchant_filter
from .petri_build_attachments import _enchants_land as _enchants_land
from .petri_build_attachments import _per_attached_count as _per_attached_count
from .petri_build_attachments import _per_attachment as _per_attachment
from .petri_build_attachments import _sacrifices_when_unattached as _sacrifices_when_unattached
from .petri_build_casts import HELPFUL_EFFECTS as HELPFUL_EFFECTS
from .petri_build_casts import MAX_CHOSEN as MAX_CHOSEN
from .petri_build_casts import MAX_MODE_SETS as MAX_MODE_SETS
from .petri_build_casts import _entry_copy as _entry_copy
from .petri_build_casts import _mode_choice as _mode_choice
from .petri_build_casts import _mode_player as _mode_player
from .petri_build_casts import _sacrificed_creature as _sacrificed_creature
from .petri_build_casts import _toughness_printed as _toughness_printed
from .petri_build_casts import _with_copies as _with_copies
from .petri_build_combat import _deathtouch_mark as _deathtouch_mark
from .petri_build_combat import _fight as _fight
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
from .petri_build_effects import _delayed_exile_step as _delayed_exile_step
from .petri_build_effects import _departed_condition as _departed_condition
from .petri_build_effects import _in_delayed_trigger as _in_delayed_trigger
from .petri_build_effects import _kind_nodes as _kind_nodes
from .petri_build_effects import _targets_a_player as _targets_a_player
from .petri_build_effects import _unless_discard as _unless_discard
from .petri_build_effects import _x_gate as _x_gate
from .petri_build_mana import _chosen_color_amount as _chosen_color_amount
from .petri_build_mana import _counts_colors_spent as _counts_colors_spent
from .petri_build_stack import _card_move_place as _card_move_place
from .petri_build_stack import _no_op as _no_op
from .petri_build_stack import _own_place as _own_place
from .petri_build_stack import _spell_target_sides as _spell_target_sides
from .petri_build_stack import _target_zones as _target_zones
from .petri_build_stack import _zone_suffix as _zone_suffix
from .petri_build_statics import CARD_TYPES as CARD_TYPES
from .petri_build_statics import CONTINUOUS as CONTINUOUS
from .petri_build_statics import COSTS as COSTS
from .petri_build_statics import PERMISSIONS as PERMISSIONS
from .petri_build_statics import PROHIBITIONS as PROHIBITIONS
from .petri_build_statics import TIMING as TIMING
from .petri_build_statics import _card_types as _card_types
from .petri_build_statics import _conjuncts as _conjuncts
from .petri_build_statics import _counter_grant as _counter_grant
from .petri_build_statics import _object_sources as _object_sources
from .petri_build_statics import _own_card_count_guards as _own_card_count_guards
from .petri_build_statics import _own_grant as _own_grant
from .petri_build_statics import _poison_condition as _poison_condition
from .petri_build_statics import _scaled_count as _scaled_count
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
from .petri_builder import KIND_PASSES as KIND_PASSES
from .petri_builder import NetBuilder as NetBuilder
from .petri_builder import _entering_power as _entering_power
from .petri_builder import build_petri_net as build_petri_net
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
from .petri_combat import close_other_blocks as close_other_blocks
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
from .petri_ir import _kicker as _kicker
from .petri_ir import _kicker_branch as _kicker_branch
from .petri_ir import _kind_matches as _kind_matches
from .petri_ir import _main_deck as _main_deck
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
from .petri_ir import _threshold_guards as _threshold_guards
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
from .petri_marking import _held_links as _held_links
from .petri_marking import _hidden_card as _hidden_card
from .petri_marking import _incarnation as _incarnation
from .petri_marking import _live_power as _live_power
from .petri_marking import _live_stat as _live_stat
from .petri_marking import _live_toughness as _live_toughness
from .petri_marking import _mark_granted_abilities as _mark_granted_abilities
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
from .petri_net import _renamed_arcs as _renamed_arcs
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
from .petri_net import unsure_places as unsure_places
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

# Earlier names of renamed private helpers, kept importable from here.
_main = _main_deck
_counted = _scaled_count
_granted = _mark_granted_abilities
_delayed = _in_delayed_trigger
_paths = _kind_nodes
