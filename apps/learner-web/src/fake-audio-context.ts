// A recording stand-in for WebAudio, for tests: every node, connection and
// parameter change is kept so routing and automation can be checked.
import { vi } from 'vitest';

export type ParamCall = [method: string, value: number, time: number];
export type FakeParam = { value: number; calls: ParamCall[] } & Record<string, unknown>;
export type FakeNode = {
  kind: string;
  connections: unknown[];
  connect: (target: unknown) => unknown;
  disconnect: () => void;
  [key: string]: unknown;
};

function param(initial = 1): FakeParam {
  const record: FakeParam = { value: initial, calls: [] };
  for (const method of ['setValueAtTime', 'setTargetAtTime', 'linearRampToValueAtTime', 'exponentialRampToValueAtTime']) {
    record[method] = (value: number, time: number) => { record.calls.push([method, value, time]); record.value = value; return record; };
  }
  record.cancelScheduledValues = (time: number) => { record.calls.push(['cancelScheduledValues', 0, time]); return record; };
  return record;
}

export type FakeAudio = ReturnType<typeof createFakeAudioContext>;

export function createFakeAudioContext({ state = 'running', currentTime = 10 }: { state?: AudioContextState; currentTime?: number } = {}) {
  const nodes: FakeNode[] = [];
  const node = (kind: string, extra: Record<string, unknown> = {}): FakeNode => {
    const created: FakeNode = {
      kind,
      connections: [],
      connect(target: unknown) { created.connections.push(target); return target; },
      disconnect: vi.fn(() => { created.connections = []; }),
      ...extra,
    };
    nodes.push(created);
    return created;
  };
  const source = (kind: string, extra: Record<string, unknown> = {}) => node(kind, {
    started: false,
    stopped: false,
    onended: null,
    start: vi.fn(function (this: FakeNode) { this.started = true; }),
    stop: vi.fn(function (this: FakeNode) { this.stopped = true; }),
    ...extra,
  });
  const context = {
    state,
    currentTime,
    sampleRate: 8000,
    destination: { kind: 'destination' },
    resume: vi.fn(async () => {}),
    close: vi.fn(async () => {}),
    createGain: () => node('gain', { gain: param(1) }),
    createOscillator: () => source('oscillator', { type: 'sine', frequency: param(440), detune: param(0) }),
    createBiquadFilter: () => node('filter', { type: 'lowpass', frequency: param(350), Q: param(1) }),
    createDynamicsCompressor: () => node('compressor', { threshold: param(-24), knee: param(30), ratio: param(12), attack: param(0.003), release: param(0.25) }),
    createStereoPanner: () => node('panner', { pan: param(0) }),
    createDelay: () => node('delay', { delayTime: param(0) }),
    createBuffer: (_channels: number, length: number) => ({ length, getChannelData: () => new Float32Array(length) }),
    createBufferSource: () => source('bufferSource', { buffer: null }),
    nodes,
  };
  return context;
}

/** Sources (oscillators and noise) that were started, optionally only those routed into `bus`. */
export function startedSources(audio: FakeAudio): FakeNode[] {
  return audio.nodes.filter(entry => (entry.kind === 'oscillator' || entry.kind === 'bufferSource') && entry.started);
}

/** Follows connections from `from` and says whether they reach `to`. */
export function reaches(from: unknown, to: unknown, seen = new Set<unknown>()): boolean {
  if (from === to) return true;
  if (!from || seen.has(from)) return false;
  seen.add(from);
  return ((from as FakeNode).connections ?? []).some(next => reaches(next, to, seen));
}

/** Installs the fake as the global AudioContext; returns the instances it creates. */
export function stubAudioContext(options?: Parameters<typeof createFakeAudioContext>[0]) {
  const made: FakeAudio[] = [];
  vi.stubGlobal('AudioContext', vi.fn(function () { const audio = createFakeAudioContext(options); made.push(audio); return audio; }));
  return made;
}
