import { describe, expect, test, vi } from 'vitest';
import { createSoundGraph } from './audio-engine';
import { AmbientMixer, FADE_OUT_SECONDS, LAYER_HOLD_SECONDS, LOOKAHEAD_SECONDS, SynthArrangement, THEME_FADE_SECONDS, type ArrangementFactory, type ScheduledBar } from './music-conductor';
import { BAR_SECONDS, barSeconds } from './music-score';
import { MUSIC_THEME_IDS, MUSIC_THEMES } from './music-themes';
import { createFakeAudioContext, reaches, type FakeParam } from './fake-audio-context';

type Timer = { run: () => void; at: number };

function setup(factory?: ArrangementFactory) {
  const audio = createFakeAudioContext();
  const graph = createSoundGraph(audio as unknown as AudioContext);
  const timers: Timer[] = [];
  const bars: Array<ScheduledBar & { at: number }> = [];
  const disposed = vi.fn();
  const recording: ArrangementFactory = context => ({
    output: context.createGain(),
    scheduleBar: (bar, at) => { bars.push({ ...bar, at }); },
    dispose: disposed,
  });
  const mixer = new AmbientMixer(graph, {
    later: (run, ms) => { const timer = { run, at: audio.currentTime + ms / 1000 }; timers.push(timer); return timer; },
    cancel: handle => { const index = timers.indexOf(handle as Timer); if (index >= 0) timers.splice(index, 1); },
  }, factory ?? recording, 7);
  /** Moves the audio clock, running each timer at its own time (like the browser would). */
  const advance = (seconds: number) => {
    const end = audio.currentTime + seconds;
    for (;;) {
      const due = timers.filter(timer => timer.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      timers.splice(timers.indexOf(due), 1);
      audio.currentTime = Math.max(audio.currentTime, due.at);
      due.run();
    }
    audio.currentTime = end;
  };
  return { audio, graph, mixer, bars, advance, disposed, timers };
}

describe('the conductor', () => {
  test('schedules whole bars ahead with a lookahead, back to back on one grid', () => {
    const { mixer, bars, advance, audio } = setup();
    const start = audio.currentTime;
    mixer.request('calm');
    expect(bars.length).toBe(1);
    for (let second = 0; second < 30; second += 0.5) {
      advance(0.5);
      // Never more than the lookahead (plus one bar) in advance, never late.
      expect(bars.at(-1)!.at).toBeLessThan(audio.currentTime + LOOKAHEAD_SECONDS);
      expect(mixer.nextBarTime).toBeGreaterThanOrEqual(audio.currentTime);
    }
    bars.forEach((bar, index) => {
      expect(bar.at).toBeCloseTo(start + 0.05 + index * BAR_SECONDS, 6);
      expect(bar.index).toBe(index);
      expect(bar.barInPhrase).toBe(index % 4);
    });
    expect(bars.length).toBeGreaterThanOrEqual(12);
  });

  test('rising stakes switch on the next bar boundary, with an entry bar', () => {
    const { mixer, bars, advance, audio } = setup();
    mixer.request('calm');
    advance(3.7);
    const askedAt = audio.currentTime;
    mixer.request('climax');
    advance(6);
    const first = bars.findIndex(bar => bar.layer === 'climax');
    expect(first).toBeGreaterThan(0);
    expect(bars[first].at).toBeGreaterThanOrEqual(askedAt);
    expect(bars[first].at - askedAt).toBeLessThanOrEqual(BAR_SECONDS + LOOKAHEAD_SECONDS);
    expect(bars[first].at).toBeCloseTo(bars[0].at + first * BAR_SECONDS, 6);
    expect(bars[first].entry).toBe(true);
    expect(bars[first].barInPhrase).toBe(0);
    expect(bars.slice(0, first).every(bar => bar.layer === 'calm')).toBe(true);
    expect(bars.slice(first).every(bar => bar.layer === 'climax')).toBe(true);
    expect(mixer.layer).toBe('climax');
  });

  test('calming down waits for the hold, then lands on a bar boundary; going back up cancels it', () => {
    const { mixer, bars, advance } = setup();
    mixer.request('climax');
    advance(1);
    mixer.request('tension');
    advance(LAYER_HOLD_SECONDS - 3);
    expect(mixer.layer).toBe('climax');
    advance(6);
    expect(mixer.layer).toBe('tension');
    const first = bars.findIndex(bar => bar.layer === 'tension');
    expect(bars[first].at - bars[0].at).toBeGreaterThanOrEqual(LAYER_HOLD_SECONDS);
    expect(((bars[first].at - bars[0].at) / BAR_SECONDS) % 1).toBeCloseTo(0, 6);
    // Back up to climax, then a quick wish to calm: the hold starts over.
    mixer.request('climax');
    advance(3);
    mixer.request('calm');
    advance(3);
    expect(mixer.layer).toBe('climax');
  });

  test('the director intensity reaches the bars', () => {
    const { mixer, bars, advance } = setup();
    mixer.setIntensity(0.9);
    mixer.request('tension');
    advance(3);
    expect(bars.at(-1)!.intensity).toBe(0.9);
    mixer.setIntensity(Number.NaN);
    advance(3);
    expect(bars.at(-1)!.intensity).toBe(0.5);
  });

  test('the end of the game fades out, then releases the synth; a new game starts again', () => {
    const { mixer, bars, advance, disposed, audio, graph } = setup();
    mixer.request('tension');
    advance(4);
    mixer.request('silent');
    expect(mixer.layer).toBe('silent');
    const scheduled = bars.length;
    // The music bus fades to 0.
    const bus = audio.nodes.find(node => node.kind === 'gain' && node.connections.includes(graph.duck));
    expect((bus!.gain as FakeParam).calls.at(-1)).toEqual(['setTargetAtTime', 0, audio.currentTime]);
    advance(FADE_OUT_SECONDS + LOOKAHEAD_SECONDS + 1);
    expect(disposed).toHaveBeenCalledTimes(1);
    expect(bars.length).toBe(scheduled);
    mixer.request('calm');
    advance(3);
    expect(bars.length).toBeGreaterThan(scheduled);
    expect(bars.at(-1)!.layer).toBe('calm');
  });

  test('coming back during the fade keeps the same synth', () => {
    const { mixer, advance, disposed, bars } = setup();
    mixer.request('climax');
    advance(2);
    mixer.request('silent');
    advance(0.4);
    mixer.request('climax');
    advance(FADE_OUT_SECONDS + LOOKAHEAD_SECONDS + 2);
    expect(disposed).not.toHaveBeenCalled();
    expect(bars.at(-1)!.layer).toBe('climax');
  });

  test('a frozen tab does not burst through the missed bars', () => {
    const { mixer, bars, audio } = setup();
    mixer.request('calm');
    const before = bars.length;
    audio.currentTime += 60;
    mixer.pump();
    expect(bars.length - before).toBeLessThanOrEqual(1);
    expect(bars.at(-1)!.at).toBeGreaterThanOrEqual(audio.currentTime);
  });

  test('stop releases everything at once', () => {
    const { mixer, advance, disposed, timers } = setup();
    mixer.request('calm');
    advance(2);
    mixer.stop();
    expect(disposed).toHaveBeenCalledTimes(1);
    expect(timers).toHaveLength(0);
    expect(mixer.layer).toBe('silent');
  });
});

describe('the synth arrangement', () => {
  test('builds its nodes once: a minute of music creates no node per note', () => {
    const { mixer, advance, audio, graph } = setup((context, random) => new SynthArrangement(context, random));
    mixer.request('calm');
    const built = audio.nodes.length;
    const sources = audio.nodes.filter(node => node.kind === 'oscillator' || node.kind === 'bufferSource');
    expect(sources.length).toBeLessThanOrEqual(24);
    advance(20);
    mixer.request('climax');
    advance(20);
    mixer.request('tension');
    advance(20);
    expect(audio.nodes.length).toBe(built);
    // Every source reaches the ducked music bus, none the effects.
    // (The pad's slow LFO moves a filter frequency, not a signal path.)
    for (const source of sources.filter(node => node.kind === 'bufferSource' || (node.frequency as FakeParam).value >= 1)) {
      expect(reaches(source, graph.duck)).toBe(true);
      expect(reaches(source, graph.effects)).toBe(false);
    }
    mixer.stop();
    expect(sources.every(source => source.stopped)).toBe(true);
  });

  test('notes are envelopes on reused gates: every gain move is a smooth target, never a jump', () => {
    const { mixer, advance, audio } = setup((context, random) => new SynthArrangement(context, random));
    mixer.request('climax');
    advance(12);
    const gates = audio.nodes.filter(node => node.kind === 'gain').map(node => node.gain as FakeParam)
      .filter(param => param.calls.length > 4);
    expect(gates.length).toBeGreaterThan(5);
    for (const param of gates) {
      const [, ...later] = param.calls;
      expect(later.every(([method]) => method === 'setTargetAtTime')).toBe(true);
    }
  });
});

describe('the themes', () => {
  /** Sources that make sound, not the LFOs and modulators whose gain only moves a parameter. */
  const audible = (audio: ReturnType<typeof createFakeAudioContext>) => audio.nodes.filter(node => (node.kind === 'oscillator' || node.kind === 'bufferSource')
    && !node.connections.every(gain => ((gain as { connections?: unknown[] }).connections ?? []).every(target => (target as { kind?: string }).kind === undefined)));

  test.each(MUSIC_THEME_IDS)('%s builds a valid graph, plays every layer, and makes no node per note', id => {
    const theme = MUSIC_THEMES[id];
    const { mixer, advance, audio, graph } = setup((context, random, chosen) => new SynthArrangement(context, random, chosen));
    mixer.setTheme(theme);
    mixer.request('calm');
    expect(mixer.theme.id).toBe(id);
    const built = audio.nodes.length;
    const sources = audio.nodes.filter(node => node.kind === 'oscillator' || node.kind === 'bufferSource');
    expect(sources.length).toBeLessThanOrEqual(24);
    expect(sources.every(source => source.started)).toBe(true);
    for (const layer of ['tension', 'climax', 'calm'] as const) { mixer.request(layer); advance(LAYER_HOLD_SECONDS + 12); }
    expect(audio.nodes.length).toBe(built);
    expect(new Set(mixer.history.map(bar => bar.layer))).toEqual(new Set(['calm', 'tension', 'climax']));
    expect(mixer.history.every(bar => bar.theme === id)).toBe(true);
    // Bars follow the theme's own tempo and metre.
    const [first, second] = mixer.history.slice(-2);
    expect(second.at - first.at).toBeCloseTo(barSeconds(theme), 6);
    // Every sound source reaches the ducked music bus, none the effects.
    const sounding = audible(audio);
    expect(sounding.length).toBeGreaterThan(12);
    for (const source of sounding) {
      expect(reaches(source, graph.duck)).toBe(true);
      expect(reaches(source, graph.effects)).toBe(false);
    }
    // Every gain automated after its first value moves by smooth targets, and stays finite.
    const gates = audio.nodes.filter(node => node.kind === 'gain').map(node => node.gain as FakeParam).filter(param => param.calls.length > 4);
    expect(gates.length).toBeGreaterThan(5);
    for (const param of gates) {
      const [, ...later] = param.calls;
      expect(later.every(([method]) => method === 'setTargetAtTime' || method === 'cancelScheduledValues')).toBe(true);
      expect(param.calls.every(([, value, time]) => Number.isFinite(value) && Number.isFinite(time))).toBe(true);
    }
    for (const node of audio.nodes.filter(entry => entry.kind === 'oscillator')) {
      expect((node.frequency as FakeParam).calls.every(([, value]) => Number.isFinite(value) && value > 0)).toBe(true);
    }
    mixer.stop();
    expect(sources.every(source => source.stopped)).toBe(true);
  });

  test('changing theme mid-game crossfades: the old synth fades out, then is released', () => {
    const { mixer, advance, audio, graph } = setup((context, random, chosen) => new SynthArrangement(context, random, chosen));
    mixer.request('tension');
    advance(3);
    const buses = () => audio.nodes.filter(node => node.kind === 'gain' && node.connections.includes(graph.duck));
    const [old] = buses();
    const oldSources = audio.nodes.filter(node => node.kind === 'oscillator' && node.started);
    mixer.setTheme(MUSIC_THEMES.goblin);
    expect((old.gain as FakeParam).calls.at(-1)).toEqual(['setTargetAtTime', 0, audio.currentTime]);
    expect(buses()).toHaveLength(2);
    advance(THEME_FADE_SECONDS * 2 + LOOKAHEAD_SECONDS + 1);
    expect(oldSources.every(source => source.stopped)).toBe(true);
    expect(mixer.layer).toBe('tension');
    expect(mixer.history.at(-1)!.theme).toBe('goblin');
    // The same theme again changes nothing.
    const built = audio.nodes.length;
    mixer.setTheme(MUSIC_THEMES.goblin);
    expect(audio.nodes.length).toBe(built);
    mixer.stop();
  });

  test('a theme chosen while silent starts with the next game', () => {
    const { mixer, advance, bars } = setup();
    mixer.setTheme(MUSIC_THEMES.tides);
    mixer.request('calm');
    advance(6);
    expect(mixer.history.every(bar => bar.theme === 'tides')).toBe(true);
    expect(bars[1].at - bars[0].at).toBeCloseTo(barSeconds(MUSIC_THEMES.tides), 6);
  });
});
