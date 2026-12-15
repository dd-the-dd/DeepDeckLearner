import { describe, expect, test, vi } from 'vitest';
import { createSoundGraph } from './audio-engine';
import { AmbientMixer, FADE_OUT_SECONDS, LAYER_HOLD_SECONDS, LOOKAHEAD_SECONDS, SynthArrangement, type ArrangementFactory, type ScheduledBar } from './music-conductor';
import { BAR_SECONDS } from './music-score';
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
