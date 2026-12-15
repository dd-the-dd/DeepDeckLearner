import { act, renderHook } from '@testing-library/react';
import { describe, expect, test } from 'vitest';
import { broadcastAudioCue, NO_BROADCAST_AUDIO, useBroadcastAudio, withBroadcastCue } from './broadcast-audio';

describe('director cues for the audio (Contract 4)', () => {
  test('reads tension and sound cues, ignores everything else', () => {
    expect(broadcastAudioCue({ kind: 'tension', level: 0.7 })).toEqual({ kind: 'tension', level: 0.7 });
    expect(broadcastAudioCue({ kind: 'tension', level: 4 })).toEqual({ kind: 'tension', level: 1 });
    expect(broadcastAudioCue({ kind: 'tension', level: 'high' })).toBeNull();
    expect(broadcastAudioCue({ kind: 'sound', cue: 'lethal' })).toEqual({ kind: 'sound', cue: 'lethal' });
    expect(broadcastAudioCue({ kind: 'sound', cue: 'airhorn' })).toBeNull();
    expect(broadcastAudioCue({ kind: 'stinger', text: 'Cut!', tone: 'cut' })).toBeNull();
    expect(broadcastAudioCue({ kind: 'caster', role: 'color', text: 'Wow' })).toBeNull();
    expect(broadcastAudioCue(null)).toBeNull();
  });

  test('each sound gets a new id; the same tension keeps the same state', () => {
    const tense = withBroadcastCue(NO_BROADCAST_AUDIO, { kind: 'tension', level: 0.5 });
    expect(withBroadcastCue(tense, { kind: 'tension', level: 0.5 })).toBe(tense);
    expect(withBroadcastCue(tense, { kind: 'intro' })).toBe(tense);
    const first = withBroadcastCue(tense, { kind: 'sound', cue: 'highlight' });
    const second = withBroadcastCue(first, { kind: 'sound', cue: 'highlight' });
    expect(first.sound).toEqual({ id: 1, cue: 'highlight' });
    expect(second.sound).toEqual({ id: 2, cue: 'highlight' });
    expect(second.tension).toBe(0.5);
  });

  test('a new view forgets the tension, so the life heuristic leads again; sound ids keep counting', () => {
    const { result, rerender } = renderHook(({ key }) => useBroadcastAudio(key), { initialProps: { key: 'game:0' } });
    act(() => result.current[1]({ kind: 'tension', level: 0.9 }));
    act(() => result.current[1]({ kind: 'sound', cue: 'lethal' }));
    expect(result.current[0]).toEqual({ tension: 0.9, sound: { id: 1, cue: 'lethal' } });
    rerender({ key: 'game:1' });
    expect(result.current[0].tension).toBeNull();
    act(() => result.current[1]({ kind: 'sound', cue: 'victory' }));
    expect(result.current[0]).toEqual({ tension: null, sound: { id: 2, cue: 'victory' } });
  });
});
