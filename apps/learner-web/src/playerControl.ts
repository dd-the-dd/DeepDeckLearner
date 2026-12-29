import type { EngineView } from './LocalPixiTable';

/** One player making another's decisions (Mindslaver, Opposition Agent), as the Engine's
 * docs/player-control.md says it: `playerId` is the player a decision is made for,
 * `decidedByPlayerId`, present only while that player is controlled, the one who answers. */
type Decided = { playerId?: string; decidedByPlayerId?: string } | null | undefined;

/** The seat that answers this decision. */
export function decidingPlayerId(decision: Decided): string | undefined {
  return decision?.decidedByPlayerId ?? decision?.playerId;
}

function directController(state: EngineView['state'], playerId: string): string | null {
  const playing = new Set((state?.players ?? []).filter(player => !player.hasLost).map(player => player.id));
  let newest: { controllerId: string; createdAt: number } | null = null;
  for (const modifier of state?.ruleModifiers ?? []) {
    if (modifier.kind !== 'playerControl' || modifier.playerId !== playerId || modifier.pending === true) continue;
    const controllerId = String(modifier.controllerId ?? '');
    const createdAt = Number(modifier.createdAt ?? 0);
    if (playing.has(controllerId) && (!newest || createdAt >= newest.createdAt)) newest = { controllerId, createdAt };
  }
  return newest?.controllerId ?? null;
}

/** Who makes this player's decisions now, through a chain of controls; null while they do. */
export function controllingPlayerId(state: EngineView['state'], playerId: string): string | null {
  const first = directController(state, playerId);
  const seen = new Set([playerId]);
  let decider = first;
  while (decider && !seen.has(decider)) {
    seen.add(decider);
    const next = directController(state, decider);
    if (!next) return decider;
    decider = next;
  }
  return first === playerId ? null : first;
}

/** Who answers the pending decision for another player, by name; null for a player's own decision. */
export function controlledDecision(view: EngineView): { deciderId: string; decider: string; other: string } | null {
  const decision = view.decision;
  const deciderId = decidingPlayerId(decision);
  if (!deciderId || !decision?.playerId || deciderId === decision.playerId) return null;
  const name = (id: string) => view.state?.players?.find(player => player.id === id)?.name ?? id;
  return { deciderId, decider: name(deciderId), other: name(decision.playerId) };
}
