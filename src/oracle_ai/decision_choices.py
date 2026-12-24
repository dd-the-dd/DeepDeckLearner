from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

# Engine loop-shortcut protocol (external/deepdeck-engine/docs/loop-shortcut-protocol.md).
# The Engine detects loops and negotiates them; agents only answer its decisions.
PROPOSE_LOOP_SHORTCUT = "proposeLoopShortcut"
LOOP_SHORTCUT_ITERATIONS = "loopShortcutIterations"
LOOP_SHORTCUT_ACCEPTED_ITERATIONS = "loopShortcutAcceptedIterations"
LOOP_SHORTCUT_BREAKPOINTS = "loopShortcutBreakpoints"
# The `loopKind` of a shortcut that only passes, so the objects on the stack resolve.
RESOLVING_LOOP = "resolving"
# The iterations all ran, or the Engine stopped at one that achieved nothing more.
EXHAUSTED_STOPS = frozenset({"completed", "noFurtherEffect"})
# The older single-action "loopIterations" prompt keeps its existing handling.
LOOP_NUMBER_DECISIONS = frozenset({LOOP_SHORTCUT_ITERATIONS, LOOP_SHORTCUT_ACCEPTED_ITERATIONS})


def _options(decision: Mapping[str, Any]) -> list[dict[str, Any]]:
    options = decision.get("options", [])
    if not isinstance(options, list):
        return []
    return [option for option in options if isinstance(option, dict)]


def _breakpoint_count(option: Mapping[str, Any]) -> int:
    decisions = option.get("decisions")
    if not isinstance(decisions, dict):
        return -1
    values = decisions.get(LOOP_SHORTCUT_BREAKPOINTS)
    return len(values) if isinstance(values, list) else -1


def loop_shortcut_exhausted(state: Mapping[str, Any], player_id: str) -> bool:
    """Whether ``player_id`` already shortcut a loop to completion this turn.

    The Engine's ``loopShortcutCompleted`` event says the agreed iterations all
    ran (or stopped achieving anything) and the game went on, so repeating that
    loop does not win: proposing it again would only replay the same iterations.
    """
    turn = state.get("turnNumber")
    events = state.get("events")
    for event in reversed(events if isinstance(events, list) else []):
        if not isinstance(event, dict) or event.get("kind") != "loopShortcutCompleted":
            continue
        if turn is not None and event.get("turnNumber") not in (None, turn):
            return False
        detail = event.get("detail")
        detail = detail if isinstance(detail, dict) else {}
        negotiation = detail.get("negotiation")
        if isinstance(negotiation, dict) and negotiation.get("loopKind") == RESOLVING_LOOP:
            continue  # it resolved a pile, no loop
        looper = detail.get("loopingPlayerId", event.get("playerId"))
        if looper == player_id and detail.get("stopReason") in EXHAUSTED_STOPS:
            return True
    return False


def loop_shortcut_policy_action(
    decision: Mapping[str, Any], state: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """Return the fixed answer to a loop-shortcut decision, or ``None``.

    The rule is deliberately simple and never learned: propose the shortcut
    when the Engine offers it (unless the Engine says its iterations make no
    progress, or this player's shortcut already ran to completion this turn in
    ``state``; passing on a pile is always proposed), ask for or accept the maximum count,
    and keep every breakpoint. The returned action uses the expanded-action
    shape (``_engineActionId``/``_numberValue``) of :func:`expand_policy_actions`.
    """
    options = _options(decision)
    if not options:
        return None
    proposal = next(
        (option for option in options if option.get("kind") == PROPOSE_LOOP_SHORTCUT), None
    )
    if proposal is not None:
        player_id = str(proposal.get("playerId", decision.get("playerId", "")))
        details = proposal.get("decisions")
        details = details if isinstance(details, dict) else {}
        if details.get("loopKind") != RESOLVING_LOOP and (
            details.get("loopMakesProgress") is False
            or state is not None
            and loop_shortcut_exhausted(state, player_id)
        ):
            return None
        return dict(proposal)
    choice = decision.get("choice")
    if not isinstance(choice, dict):
        return None
    decision_id = str(choice.get("decisionId", ""))
    if choice.get("kind") == "numberSelection" and decision_id in LOOP_NUMBER_DECISIONS:
        engine_action = options[0]
        try:
            value = int(choice.get("maximum", choice.get("minimum", 0)))
        except (TypeError, ValueError):
            return None
        return {
            **engine_action,
            "id": f"{engine_action.get('id', '')}:value:{value}",
            "decisions": {**dict(engine_action.get("decisions") or {}), decision_id: value},
            "_engineActionId": engine_action.get("id", ""),
            "_numberValue": value,
        }
    if choice.get("kind") == "optionSelection" and decision_id == LOOP_SHORTCUT_BREAKPOINTS:
        # Keep every breakpoint: the Engine lists that subset first.
        best = max(options, key=_breakpoint_count)
        return dict(best if _breakpoint_count(best) > _breakpoint_count(options[0]) else options[0])
    return None


def _definition_id(instance_id: str) -> str:
    parts = instance_id.split(":")
    return ":".join(parts[1:-1]) if len(parts) >= 3 else instance_id


def _expand_sideboard_actions(
    decision: dict[str, Any],
    actions: list[dict[str, Any]],
    card_names_by_definition_id: dict[str, str],
    sideboard_target_card_names: tuple[str, ...],
    sideboard_cut_card_names: tuple[str, ...],
    maximum_actions: int = 256,
) -> list[dict[str, Any]]:
    choice = decision.get("choice") or {}
    if len(actions) != 1:
        return actions
    engine_action = actions[0]
    engine_decisions = dict(engine_action.get("decisions") or {})
    initial = [str(value) for value in engine_decisions.get("initialMainDeckIds", [])]
    candidates = [str(value) for value in choice.get("candidateCardInstanceIds", [])]
    decision_id = str(choice.get("decisionId", ""))
    if not initial or not candidates or not decision_id:
        return actions

    initial_set = set(initial)
    sideboard = [value for value in candidates if value not in initial_set]
    if not sideboard:
        return actions

    grouped_main: dict[str, list[str]] = defaultdict(list)
    grouped_sideboard: dict[str, list[str]] = defaultdict(list)
    for instance_id in initial:
        grouped_main[_definition_id(instance_id)].append(instance_id)
    for instance_id in sideboard:
        grouped_sideboard[_definition_id(instance_id)].append(instance_id)

    def label(definition_id: str) -> str:
        return card_names_by_definition_id.get(definition_id, definition_id)

    def policy_action(
        action_id: str,
        action_label: str,
        final_main: list[str],
    ) -> dict[str, Any]:
        return {
            **engine_action,
            "id": action_id,
            "label": action_label,
            "decisions": {
                **engine_decisions,
                decision_id: final_main,
            },
            "_engineActionId": engine_action["id"],
            "_cardInstanceIds": final_main,
        }

    expanded = [
        policy_action(
            f"{engine_action['id']}:keep",
            "Keep the current main deck",
            initial,
        )
    ]
    target_names = set(sideboard_target_card_names)
    target_instances = [
        instance_id
        for definition_id, instances in sorted(grouped_sideboard.items())
        if label(definition_id) in target_names
        for instance_id in instances
    ]
    main_groups = list(sorted(grouped_main.items()))
    if target_instances and len(initial) >= len(target_instances):
        preferred_cut_instances = [
            instance_id
            for cut_name in sideboard_cut_card_names
            for definition_id, instances in main_groups
            if label(definition_id) == cut_name
            for instance_id in instances
        ][: len(target_instances)]
        seen_known_plans: set[tuple[str, ...]] = set()
        for offset in range(min(16, len(main_groups))):
            rotated = main_groups[offset:] + main_groups[:offset]
            removed = list(preferred_cut_instances)
            for _, instances in rotated:
                needed = len(target_instances) - len(removed)
                if needed <= 0:
                    break
                chosen = [value for value in instances if value not in removed][:needed]
                if chosen:
                    removed.extend(chosen)
            if len(removed) != len(target_instances):
                continue
            cut_names = list(
                dict.fromkeys(label(_definition_id(instance_id)) for instance_id in removed)
            )
            removed_set = set(removed)
            final_main = [value for value in initial if value not in removed_set]
            final_main.extend(target_instances)
            plan_key = tuple(sorted(final_main))
            if plan_key in seen_known_plans:
                continue
            seen_known_plans.add(plan_key)
            expanded.append(
                policy_action(
                    f"{engine_action['id']}:known-plan:{offset}",
                    (
                        f"Known matchup plan: bring in {len(target_instances)} cards; "
                        f"cut {', '.join(cut_names)}"
                    ),
                    final_main,
                )
            )
    for side_definition_id, side_instances in sorted(grouped_sideboard.items()):
        for main_definition_id, main_instances in sorted(grouped_main.items()):
            swap_count = min(len(side_instances), len(main_instances))
            removed = set(main_instances[:swap_count])
            final_main = [value for value in initial if value not in removed]
            final_main.extend(side_instances[:swap_count])
            expanded.append(
                policy_action(
                    f"{engine_action['id']}:swap:{len(expanded)}",
                    (
                        f"Sideboard {swap_count} {label(side_definition_id)} "
                        f"for {label(main_definition_id)}"
                    ),
                    final_main,
                )
            )
            if len(expanded) >= maximum_actions:
                return expanded
    return expanded


def expand_policy_actions(
    decision: dict[str, Any],
    card_names_by_definition_id: dict[str, str] | None = None,
    sideboard_target_card_names: tuple[str, ...] = (),
    sideboard_cut_card_names: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    # Loop-shortcut answers follow a fixed rule rather than the model: a single
    # legal choice keeps model shapes unchanged and avoids a 1,000-value
    # expansion. Models never propose a shortcut themselves (this function sees
    # no game state to tell a winning loop from an idle one); SDK agents
    # propose through deepdeck_examples.loop_shortcut before reaching here.
    loop_answer = loop_shortcut_policy_action(decision)
    if loop_answer is not None and loop_answer.get("kind") != PROPOSE_LOOP_SHORTCUT:
        return [loop_answer]
    actions = [
        dict(action)
        for action in decision.get("options", [])
        if not (isinstance(action, dict) and action.get("kind") == PROPOSE_LOOP_SHORTCUT)
    ]
    choice = decision.get("choice")
    if (
        isinstance(choice, dict)
        and choice.get("kind") == "cardSelection"
        and str(decision.get("kind", "")).casefold() in {"sideboard", "sideboarding"}
    ):
        return _expand_sideboard_actions(
            decision,
            actions,
            card_names_by_definition_id or {},
            sideboard_target_card_names,
            sideboard_cut_card_names,
        )
    if not isinstance(choice, dict) or choice.get("kind") != "numberSelection":
        return actions
    if len(actions) != 1:
        raise ValueError("number selection must expose exactly one engine action")
    minimum = int(choice.get("minimum", 0))
    maximum = int(choice.get("maximum", minimum))
    if maximum < minimum or maximum - minimum > 1_000:
        raise ValueError("number selection range is invalid or too large")
    decision_id = str(choice.get("decisionId", "numberValue"))
    engine_action = actions[0]
    return [
        {
            **engine_action,
            "id": f"{engine_action['id']}:value:{number_value}",
            "label": f"{engine_action.get('label', 'Choose a number')}: {number_value}",
            "decisions": {
                **dict(engine_action.get("decisions") or {}),
                decision_id: number_value,
            },
            "_engineActionId": engine_action["id"],
            "_numberValue": number_value,
        }
        for number_value in range(minimum, maximum + 1)
    ]
