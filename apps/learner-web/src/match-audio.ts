// What the match sounds like right now, read only from engine values.
import type { EngineView } from './LocalPixiTable';

/** Ambient music layer: calm early on, tension when life runs low or a fight is on, climax near the end. */
export type AmbientLayer = 'silent' | 'calm' | 'tension' | 'climax';

export const AMBIENT_RANK: Record<AmbientLayer, number> = { silent: 0, calm: 1, tension: 2, climax: 3 };

type AudibleState = NonNullable<EngineView['state']> & {
  stack?: unknown[];
  combat?: { attackers?: unknown[] } | null;
};

/** Life at or below which the table turns tense, and the climax threshold. */
export const TENSION_LIFE = 10;
export const CLIMAX_LIFE = 5;

/**
 * The ambient layer for one engine view. Every input is an engine value:
 * the players' life totals, declared attackers, the stack and the outcome.
 * - silent: no game, or the game is over (the finish stinger plays instead).
 * - climax: a player at CLIMAX_LIFE or less, or attackers declared while a
 *   player is at TENSION_LIFE or less.
 * - tension: a player at TENSION_LIFE or less, attackers declared, or two
 *   or more objects on the stack.
 * - calm: otherwise.
 */
export function ambientLayer(view: EngineView | null | undefined): AmbientLayer {
  const state = view?.state as AudibleState | undefined;
  if (!state) return 'silent';
  if (state.outcome?.winner || view?.matchState?.winnerPlayerId) return 'silent';
  const lives = (state.players ?? []).map(player => player.life).filter((life): life is number => typeof life === 'number');
  if (!lives.length) return 'silent';
  const lowest = Math.min(...lives);
  const attacking = (state.combat?.attackers?.length ?? 0) > 0;
  const stackDepth = state.stack?.length ?? 0;
  if (lowest <= CLIMAX_LIFE || (attacking && lowest <= TENSION_LIFE)) return 'climax';
  if (lowest <= TENSION_LIFE || attacking || stackDepth >= 2) return 'tension';
  return 'calm';
}

/** Total life the players lost between two views of one game, as the engine reports it. */
export function lifeLoss(previous: EngineView | null | undefined, next: EngineView | null | undefined): number {
  if (!previous || !next || previous.sessionId !== next.sessionId) return 0;
  const before = new Map((previous.state?.players ?? []).map(player => [player.id, player.life]));
  return (next.state?.players ?? []).reduce((total, player) => {
    const prior = before.get(player.id);
    return typeof prior === 'number' && typeof player.life === 'number' && player.life < prior
      ? total + prior - player.life
      : total;
  }, 0);
}
