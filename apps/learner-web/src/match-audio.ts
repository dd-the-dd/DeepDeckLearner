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

/** Total life the players gained between two views of one game. */
export function lifeGain(previous: EngineView | null | undefined, next: EngineView | null | undefined): number {
  if (!previous || !next || previous.sessionId !== next.sessionId) return 0;
  const before = new Map((previous.state?.players ?? []).map(player => [player.id, player.life]));
  return (next.state?.players ?? []).reduce((total, player) => {
    const prior = before.get(player.id);
    return typeof prior === 'number' && typeof player.life === 'number' && player.life > prior
      ? total + player.life - prior
      : total;
  }, 0);
}

type EngineEvent = { sequence?: unknown; kind?: unknown; detail?: unknown };

/** The mana value the engine recorded for a cast: the event at `sequence`, else the newest cast since `previous`. */
export function castManaValue(previous: EngineView | null | undefined, next: EngineView | null | undefined, sequence?: number): number {
  const events = (next?.state?.events ?? []) as EngineEvent[];
  const after = Math.max(0, ...((previous?.state?.events ?? []) as EngineEvent[]).map(event => Number(event.sequence ?? 0)));
  const cast = (sequence !== undefined ? events.find(event => Number(event.sequence) === sequence && event.kind === 'spellCast') : undefined)
    ?? events.filter(event => event.kind === 'spellCast' && Number(event.sequence ?? 0) > after).at(-1);
  const value = Number((cast?.detail as { manaValue?: unknown } | undefined)?.manaValue);
  return Number.isFinite(value) && value > 0 ? value : 0;
}

/** The engine number that sizes a cue: life lost, life gained or mana value; 0 for the others. */
export function cueAmount(cue: string | null, previous: EngineView | null | undefined, next: EngineView | null | undefined, sequence?: number): number {
  if (cue === 'damage') return lifeLoss(previous, next);
  if (cue === 'lifeGain') return lifeGain(previous, next);
  if (cue === 'cast') return castManaValue(previous, next, sequence);
  return 0;
}

/** Broadcast tension (0–1, from the director) as a music layer. */
export const TENSION_THRESHOLD = 0.34;
export const CLIMAX_THRESHOLD = 0.7;
export function tensionLayer(level: number): AmbientLayer {
  if (!Number.isFinite(level)) return 'calm';
  if (level >= CLIMAX_THRESHOLD) return 'climax';
  if (level >= TENSION_THRESHOLD) return 'tension';
  return 'calm';
}

/** The layer to play: the director's tension when it has spoken, else the heuristic; a finished game stays silent. */
export function musicLayer(heuristic: AmbientLayer, tension: number | null | undefined): AmbientLayer {
  return heuristic !== 'silent' && typeof tension === 'number' ? tensionLayer(tension) : heuristic;
}
