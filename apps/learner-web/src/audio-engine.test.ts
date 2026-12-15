import { describe, expect, test } from 'vitest';
import { AmbientMixer, applyVolumes, BROADCAST_SOUNDS, createSoundGraph, currentSoundGraph, disposeSoundGraph, DUCK_LEVEL, DUCK_SECONDS, duckMusic, MUSIC_HEADROOM, playCue, playStinger } from './audio-engine';
import { ambientLayer, castManaValue, cueAmount, lifeGain, lifeLoss, musicLayer, tensionLayer } from './match-audio';
import type { EngineView } from './LocalPixiTable';
import { createFakeAudioContext, reaches, type FakeNode, type FakeParam } from './fake-audio-context';

const graphOn = () => {
  const audio = createFakeAudioContext();
  const graph = createSoundGraph(audio as unknown as AudioContext);
  return { audio, graph };
};
const gainOf = (node: unknown) => (node as { gain: FakeParam }).gain;
const lastTarget = (param: FakeParam) => param.calls.filter(([method]) => method === 'setTargetAtTime').at(-1);

describe('ambientLayer: the music layer from engine values', () => {
  const view = (state: Record<string, unknown>, extra: Partial<EngineView> = {}) => ({ sessionId: 'g', revision: 1, state, ...extra }) as EngineView;
  const players = (a: number, b: number) => [{ id: 'a', life: a }, { id: 'b', life: b }];
  test('calm early on, silent without a game or once it is won', () => {
    expect(ambientLayer(null)).toBe('silent');
    expect(ambientLayer(view({ players: [] }))).toBe('silent');
    expect(ambientLayer(view({ players: players(20, 18) }))).toBe('calm');
    expect(ambientLayer(view({ players: players(3, 18), outcome: { winner: 'b' } }))).toBe('silent');
    expect(ambientLayer(view({ players: players(20, 18) }, { matchState: { winnerPlayerId: 'a' } }))).toBe('silent');
  });
  test('tension at low life, in combat or with a deep stack', () => {
    expect(ambientLayer(view({ players: players(10, 18) }))).toBe('tension');
    expect(ambientLayer(view({ players: players(20, 18), combat: { attackers: [{ attackerId: 'x' }] } }))).toBe('tension');
    expect(ambientLayer(view({ players: players(20, 18), stack: [{}] }))).toBe('calm');
    expect(ambientLayer(view({ players: players(20, 18), stack: [{}, {}] }))).toBe('tension');
  });
  test('climax near death, or an attack into a low-life player', () => {
    expect(ambientLayer(view({ players: players(5, 18) }))).toBe('climax');
    expect(ambientLayer(view({ players: players(9, 18), combat: { attackers: [{ attackerId: 'x' }] } }))).toBe('climax');
  });
  test('life loss sums what each player lost, within one game', () => {
    const before = view({ players: players(20, 18) });
    expect(lifeLoss(before, view({ players: players(17, 14) }))).toBe(7);
    expect(lifeLoss(before, view({ players: players(22, 18) }))).toBe(0);
    expect(lifeLoss(before, { ...view({ players: players(1, 1) }), sessionId: 'other' })).toBe(0);
    expect(lifeLoss(null, before)).toBe(0);
    expect(lifeGain(before, view({ players: players(24, 18) }))).toBe(4);
  });
  test('cue sizes come from engine numbers: life lost, life gained, mana value', () => {
    const before = view({ players: players(20, 18), events: [{ sequence: 1, kind: 'spellCast', detail: { manaValue: 1 } }] });
    const after = view({ players: players(17, 21), events: [
      { sequence: 1, kind: 'spellCast', detail: { manaValue: 1 } },
      { sequence: 2, kind: 'spellCast', detail: { manaValue: 6 } },
      { sequence: 3, kind: 'spellCast', detail: { manaValue: 2 } },
    ] });
    expect(cueAmount('damage', before, after)).toBe(3);
    expect(cueAmount('lifeGain', before, after)).toBe(3);
    expect(cueAmount('cast', before, after)).toBe(2);
    expect(castManaValue(before, after, 2)).toBe(6);
    expect(castManaValue(before, after, 99)).toBe(2);
    expect(cueAmount('draw', before, after)).toBe(0);
  });
  test('the director tension picks the layer, except once the game is over', () => {
    expect(tensionLayer(0.1)).toBe('calm');
    expect(tensionLayer(0.5)).toBe('tension');
    expect(tensionLayer(0.9)).toBe('climax');
    expect(musicLayer('climax', 0.1)).toBe('calm');
    expect(musicLayer('calm', 0.95)).toBe('climax');
    expect(musicLayer('tension', null)).toBe('tension');
    expect(musicLayer('silent', 0.9)).toBe('silent');
  });
});

describe('the mixing graph', () => {
  test('routes music through the duck, both buses through master and the limiter', () => {
    const { audio, graph } = graphOn();
    expect(reaches(graph.duck, graph.music)).toBe(true);
    expect(reaches(graph.music, graph.master)).toBe(true);
    expect(reaches(graph.effects, graph.master)).toBe(true);
    expect((graph.master as unknown as FakeNode).connections).toEqual([graph.limiter]);
    expect((graph.limiter as unknown as FakeNode).connections).toEqual([audio.destination]);
    expect(reaches(graph.voice, graph.master)).toBe(true);
    // Music never reaches the effects bus, nor the reverse.
    expect(reaches(graph.music, graph.effects)).toBe(false);
  });

  test('the video recorder finds the live graph, and its limiter tap hears the music, the cues and the stingers', () => {
    const { audio, graph } = graphOn();
    expect(currentSoundGraph()).toBe(graph);
    const mixer = new AmbientMixer(graph, { later: () => null, cancel: () => {} }, undefined, 1);
    mixer.request('climax');
    const music = audio.nodes.filter(node => node.kind === 'oscillator' && node.started);
    expect(music.length).toBeGreaterThan(10);
    for (const source of music.filter(node => (node.frequency as FakeParam).value >= 1)) expect(reaches(source, graph.limiter)).toBe(true);
    for (const voice of [...playCue(graph, 'cast', 5), ...playStinger(graph, 'victory')]) expect(reaches(voice, graph.limiter)).toBe(true);
    expect(reaches(graph.voice, graph.limiter)).toBe(true);
    mixer.stop();
    disposeSoundGraph(graph);
    expect(currentSoundGraph()).not.toBe(graph);
  });

  test('master, music and effects follow their own volumes; sound off silences the master', () => {
    const { graph } = graphOn();
    applyVolumes(graph, { enabled: true, volume: 50, music: 40, effects: 80, voice: 60 });
    expect(lastTarget(gainOf(graph.master))?.[1]).toBeCloseTo(0.5);
    expect(lastTarget(gainOf(graph.voice))?.[1]).toBeCloseTo(0.6);
    expect(lastTarget(gainOf(graph.music))?.[1]).toBeCloseTo(0.4 * MUSIC_HEADROOM);
    expect(lastTarget(gainOf(graph.effects))?.[1]).toBeCloseTo(0.8);
    applyVolumes(graph, { enabled: false, volume: 50, music: 40, effects: 80 });
    expect(lastTarget(gainOf(graph.master))?.[1]).toBe(0);
    applyVolumes(graph, { enabled: true, volume: 150, music: -5, effects: 100 });
    expect(lastTarget(gainOf(graph.master))?.[1]).toBe(1);
    expect(lastTarget(gainOf(graph.music))?.[1]).toBe(0);
  });

  test('a stinger ducks the music, then lets it come back', () => {
    const { audio, graph } = graphOn();
    duckMusic(graph);
    expect(gainOf(graph.duck).calls).toEqual([
      ['cancelScheduledValues', 0, audio.currentTime],
      ['setTargetAtTime', DUCK_LEVEL, audio.currentTime],
      ['setTargetAtTime', 1, audio.currentTime + DUCK_SECONDS],
    ]);
  });
});

describe('cues', () => {
  test('every cue plays on the effects bus, never into the music', () => {
    const { graph } = graphOn();
    for (const cue of ['cast', 'counter', 'removal', 'attack', 'block', 'damage', 'death', 'lifeGain', 'finish', 'draw', 'land', 'phase', 'trigger'] as const) {
      const voices = playCue(graph, cue, 3);
      expect(voices.length).toBeGreaterThan(0);
      for (const voice of voices) {
        expect(reaches(voice, graph.effects)).toBe(true);
        expect(reaches(voice, graph.duck)).toBe(false);
      }
    }
  });

  test('a bigger life loss is a louder, longer hit', () => {
    const peak = (amount: number) => {
      const { audio, graph } = graphOn();
      playCue(graph, 'damage', amount);
      const envelopes = audio.nodes.filter(node => node.kind === 'gain' && gainOf(node).calls.some(([method]) => method === 'linearRampToValueAtTime'));
      const levels = envelopes.map(node => gainOf(node).calls.find(([method]) => method === 'linearRampToValueAtTime')?.[1] ?? 0);
      const ends = envelopes.map(node => gainOf(node).calls.find(([method]) => method === 'exponentialRampToValueAtTime')?.[2] ?? 0);
      return { level: Math.max(...levels), end: Math.max(...ends) };
    };
    expect(peak(6).level).toBeGreaterThan(peak(1).level);
    expect(peak(6).end).toBeGreaterThan(peak(1).end);
  });

  test('a bigger spell is a bigger cast: more notes, and a low swell from mana value 4', () => {
    const voices = (manaValue: number) => { const { graph } = graphOn(); return playCue(graph, 'cast', manaValue).length; };
    expect(voices(1)).toBeLessThan(voices(3));
    expect(voices(3)).toBeLessThan(voices(6));
  });

  test('event families sound distinct: no two cues share the same first pitches', () => {
    const signature = (cue: Parameters<typeof playCue>[1]) => {
      const { audio, graph } = graphOn();
      playCue(graph, cue, 3);
      return audio.nodes.filter(node => node.kind === 'oscillator').map(node => Math.round((node.frequency as FakeParam).calls[0]?.[1] ?? 0)).join(',')
        + '|' + audio.nodes.filter(node => node.kind === 'filter').map(node => (node.type as string)).join(',');
    };
    const cues = ['cast', 'counter', 'removal', 'attack', 'block', 'damage', 'death', 'lifeGain', 'draw', 'land'] as const;
    expect(new Set(cues.map(signature)).size).toBe(cues.length);
  });

  test('broadcast stingers play on the effects bus, each distinct, never into the music', () => {
    const signatures = new Set<string>();
    for (const sound of BROADCAST_SOUNDS) {
      const { audio, graph } = graphOn();
      const voices = playStinger(graph, sound);
      expect(voices.length).toBeGreaterThan(1);
      for (const voice of voices) {
        expect(reaches(voice, graph.effects)).toBe(true);
        expect(reaches(voice, graph.duck)).toBe(false);
      }
      signatures.add(audio.nodes.filter(node => node.kind === 'oscillator').map(node => Math.round((node.frequency as FakeParam).calls[0]?.[1] ?? 0)).join(','));
    }
    expect(signatures.size).toBe(BROADCAST_SOUNDS.length);
  });

  test('the victory stinger climbs D minor and resolves to D major (F then F#); the elimination stays minor', () => {
    const pitchClasses = (sound: Parameters<typeof playStinger>[1]) => {
      const { audio, graph } = graphOn();
      playStinger(graph, sound);
      return new Set(audio.nodes.filter(node => node.kind === 'oscillator')
        .map(node => Math.round(12 * Math.log2(((node.frequency as FakeParam).calls[0]?.[1] ?? 440) / 440) + 69) % 12));
    };
    expect(pitchClasses('victory').has(5)).toBe(true);
    expect(pitchClasses('victory').has(6)).toBe(true);
    expect(pitchClasses('elimination').has(5)).toBe(true);
    expect(pitchClasses('elimination').has(6)).toBe(false);
  });
});

