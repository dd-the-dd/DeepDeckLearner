import { describe, expect, test } from 'vitest';
import { AmbientMixer, applyVolumes, createSoundGraph, DUCK_LEVEL, DUCK_SECONDS, duckMusic, LAYER_HOLD_SECONDS, LAYER_LEVEL, MUSIC_HEADROOM, playCue } from './audio-engine';
import { ambientLayer, lifeLoss } from './match-audio';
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
    // Music never reaches the effects bus, nor the reverse.
    expect(reaches(graph.music, graph.effects)).toBe(false);
  });

  test('master, music and effects follow their own volumes; sound off silences the master', () => {
    const { graph } = graphOn();
    applyVolumes(graph, { enabled: true, volume: 50, music: 40, effects: 80 });
    expect(lastTarget(gainOf(graph.master))?.[1]).toBeCloseTo(0.5);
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
    for (const cue of ['cast', 'counter', 'attack', 'block', 'damage', 'death', 'finish', 'draw', 'phase'] as const) {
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
});

describe('AmbientMixer', () => {
  const setup = () => {
    const { audio, graph } = graphOn();
    let clock = 100;
    const timers: Array<{ run: () => void; at: number }> = [];
    const mixer = new AmbientMixer(graph, {
      now: () => clock,
      later: (run, ms) => { const timer = { run, at: clock + ms / 1000 }; timers.push(timer); return timer; },
      cancel: handle => { const index = timers.indexOf(handle as never); if (index >= 0) timers.splice(index, 1); },
    });
    const advance = (seconds: number) => {
      clock += seconds;
      for (const timer of timers.filter(entry => entry.at <= clock)) { timers.splice(timers.indexOf(timer), 1); timer.run(); }
    };
    const layerGains = () => audio.nodes.filter(node => node.kind === 'gain' && node.connections.includes(graph.duck));
    return { audio, graph, mixer, advance, layerGains };
  };

  test('builds a layer into the ducked music bus and fades it in', () => {
    const { mixer, layerGains, audio } = setup();
    mixer.request('calm');
    expect(mixer.layer).toBe('calm');
    const [calm] = layerGains();
    expect(lastTarget(gainOf(calm))).toEqual(['setTargetAtTime', LAYER_LEVEL.calm, audio.currentTime]);
    expect(audio.nodes.filter(node => node.kind === 'oscillator' && node.started).length).toBeGreaterThan(2);
  });

  test('rising stakes crossfade at once; calming down waits for the hold', () => {
    const { mixer, layerGains, advance } = setup();
    mixer.request('calm');
    advance(1);
    mixer.request('climax');
    expect(mixer.layer).toBe('climax');
    const [calm, climax] = layerGains();
    expect(lastTarget(gainOf(calm))?.[1]).toBe(0);
    expect(lastTarget(gainOf(climax))?.[1]).toBe(LAYER_LEVEL.climax);
    advance(2);
    mixer.request('tension');
    expect(mixer.layer).toBe('climax');
    advance(LAYER_HOLD_SECONDS);
    expect(mixer.layer).toBe('tension');
    // Back up before the hold ends: no change scheduled any more.
    mixer.request('calm');
    mixer.request('tension');
    advance(LAYER_HOLD_SECONDS);
    expect(mixer.layer).toBe('tension');
  });

  test('the game ending silences the music at once; stop releases every oscillator', () => {
    const { mixer, layerGains, audio } = setup();
    mixer.request('tension');
    mixer.request('silent');
    expect(mixer.layer).toBe('silent');
    expect(layerGains().every(gain => lastTarget(gainOf(gain))?.[1] === 0)).toBe(true);
    mixer.stop();
    const oscillators = audio.nodes.filter(node => node.kind === 'oscillator');
    expect(oscillators.length).toBeGreaterThan(0);
    expect(oscillators.every(node => node.stopped)).toBe(true);
  });
});
