import type { EngineView } from './LocalPixiTable';

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? value as Record<string, unknown> : {};
}

/** Local hot-seat presentation, not an authentication boundary for Engine's local API. */
export function viewForLocalSeat(view: EngineView, viewerId: string): EngineView {
  const modifiers = view.state?.ruleModifiers ?? [];
  const visible = new Set<string>();
  const revealed = new Set<string>();
  for (const modifier of modifiers) {
    if (modifier.viewerId && modifier.viewerId !== viewerId) continue;
    // knownHandCards: remembered hand cards; cardVisibility: what the engine shows this viewer now (a searched zone).
    if ((modifier.kind === 'knownHandCards' || modifier.kind === 'cardVisibility') && Array.isArray(modifier.cardInstanceIds)) {
      modifier.cardInstanceIds.forEach(id => visible.add(String(id)));
    }
    if (modifier.kind === 'revealedHand' && typeof modifier.playerId === 'string'
        && Number(modifier.expiresAfterTurn ?? view.state?.turnNumber) >= Number(view.state?.turnNumber ?? 0)) revealed.add(modifier.playerId);
  }
  const decision = view.decision?.playerId === viewerId ? view.decision : null;
  const choice = record(decision?.choice);
  for (const key of ['candidateCardInstanceIds', 'cardInstanceIds']) {
    if (Array.isArray(choice[key])) choice[key].forEach(id => visible.add(String(id)));
  }
  const conceal = (value: unknown) => {
    const card = record(value);
    // A raw Engine view may refer to another seat. Its knownToViewer flag is not
    // proof that this shared-screen viewer knows an opponent's private card.
    if (visible.has(String(card.instanceId))) return value;
    return {instanceId: card.instanceId, definition: {name: 'Hidden card', typeLine: 'Card'}, flags: {knownToViewer: false}};
  };
  // Cast costs, playable cards and target prompts describe the pending seat's options: only that seat sees them.
  return {...view, decision, castCosts: decision ? view.castCosts : undefined,
    playableCards: decision ? view.playableCards : undefined,
    targetPrompts: decision ? view.targetPrompts : undefined, state: {...view.state,
    ruleModifiers: modifiers.filter(modifier => !modifier.viewerId || modifier.viewerId === viewerId),
    players: view.state?.players?.map(player => ({...player,
      hand: player.id === viewerId || revealed.has(player.id) ? player.hand : player.hand?.map(conceal),
      library: player.library?.map(conceal),
      sideboard: player.id === viewerId ? player.sideboard : player.sideboard?.map(conceal),
    })),
  }};
}
