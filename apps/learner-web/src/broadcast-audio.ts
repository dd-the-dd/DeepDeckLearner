// Contract 4: Pixi's director emits `broadcast-cue`; the `tension` and `sound`
// cues drive the match audio. Every other cue kind is ignored here.
import { useCallback, useState } from 'react';
import { BROADCAST_SOUNDS, type BroadcastSound } from './audio-engine';

/**
 * What the director asked of the audio for the current view:
 * - `tension` (0–1) replaces the life-based music heuristic once it arrives;
 * - `sound` is the latest stinger, with an id so each one plays once.
 */
export type BroadcastAudio = { tension: number | null; sound: { id: number; cue: BroadcastSound } | null };

export const NO_BROADCAST_AUDIO: BroadcastAudio = { tension: null, sound: null };

export type BroadcastAudioCue = { kind: 'tension'; level: number } | { kind: 'sound'; cue: BroadcastSound };

/** Reads one Pixi cue; null for kinds the audio does not handle or malformed payloads. */
export function broadcastAudioCue(payload: unknown): BroadcastAudioCue | null {
  if (!payload || typeof payload !== 'object') return null;
  const cue = payload as { kind?: unknown; level?: unknown; cue?: unknown };
  if (cue.kind === 'tension') {
    const level = Number(cue.level);
    return Number.isFinite(level) ? { kind: 'tension', level: Math.min(1, Math.max(0, level)) } : null;
  }
  if (cue.kind === 'sound' && BROADCAST_SOUNDS.includes(cue.cue as BroadcastSound)) return { kind: 'sound', cue: cue.cue as BroadcastSound };
  return null;
}

/** Applies one cue to the audio state. */
export function withBroadcastCue(state: BroadcastAudio, payload: unknown): BroadcastAudio {
  const cue = broadcastAudioCue(payload);
  if (!cue) return state;
  if (cue.kind === 'tension') return state.tension === cue.level ? state : { ...state, tension: cue.level };
  return { ...state, sound: { id: (state.sound?.id ?? 0) + 1, cue: cue.cue } };
}

/**
 * The director's audio for one view: `resetKey` names the view (game and
 * playback epoch); a new one forgets the previous tension, so the life
 * heuristic leads again until the director speaks.
 */
export function useBroadcastAudio(resetKey: string): [BroadcastAudio, (payload: unknown) => void] {
  const [state, setState] = useState({ key: resetKey, audio: NO_BROADCAST_AUDIO });
  const onCue = useCallback((payload: unknown) => setState(current => {
    const base = current.key === resetKey ? current.audio : { ...NO_BROADCAST_AUDIO, sound: current.audio.sound };
    const audio = withBroadcastCue(base, payload);
    return audio === base && current.key === resetKey ? current : { key: resetKey, audio };
  }), [resetKey]);
  const audio = state.key === resetKey ? state.audio : { ...NO_BROADCAST_AUDIO, sound: state.audio.sound };
  return [audio, onCue];
}
