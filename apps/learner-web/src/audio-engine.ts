// Original procedural music and effects, MIT licensed. No samples or network requests.
import type { AmbientLayer } from './match-audio';
import { AMBIENT_RANK } from './match-audio';

export type MatchCue = 'cast' | 'land' | 'arrival' | 'attack' | 'block' | 'damage' | 'death' | 'ability' | 'trigger' | 'counter' | 'draw' | 'mill' | 'shuffle' | 'phase' | 'turn' | 'finish';

/**
 * The mixing graph:
 *   stingers → effects ─┐
 *   ambient → duck → music ─┴→ master → limiter → speakers
 */
export type SoundGraph = {
  context: AudioContext;
  master: GainNode;
  music: GainNode;
  effects: GainNode;
  duck: GainNode;
  limiter: DynamicsCompressorNode;
};

export type MixVolumes = { enabled: boolean; volume: number; music: number; effects: number };

/** Music sits under the effects: full music volume is this share of the master. */
export const MUSIC_HEADROOM = 0.5;
/** Ambient gain while a stinger plays, and how long the dip lasts. */
export const DUCK_LEVEL = 0.35;
export const DUCK_SECONDS = 0.6;

export function createSoundGraph(context: AudioContext): SoundGraph {
  const master = context.createGain();
  const music = context.createGain();
  const effects = context.createGain();
  const duck = context.createGain();
  const limiter = context.createDynamicsCompressor();
  // A gentle limiter: stacked hits never clip.
  limiter.threshold.setValueAtTime(-10, context.currentTime);
  limiter.knee.setValueAtTime(6, context.currentTime);
  limiter.ratio.setValueAtTime(12, context.currentTime);
  limiter.attack.setValueAtTime(0.003, context.currentTime);
  limiter.release.setValueAtTime(0.25, context.currentTime);
  duck.connect(music);
  music.connect(master);
  effects.connect(master);
  master.connect(limiter);
  limiter.connect(context.destination);
  const graph = { context, master, music, effects, duck, limiter };
  liveGraphs.push(graph);
  return graph;
}

const liveGraphs: SoundGraph[] = [];
/** The newest graph still playing, so the video recorder can tap the mix. */
export function currentSoundGraph(): SoundGraph | null {
  return liveGraphs.at(-1) ?? null;
}

/** Sets the three bus levels from the 0–100 preferences; sound off silences the master. */
export function applyVolumes(graph: SoundGraph, volumes: MixVolumes): void {
  const now = graph.context.currentTime;
  const level = (value: number) => Math.min(1, Math.max(0, value / 100));
  graph.master.gain.setTargetAtTime(volumes.enabled ? level(volumes.volume) : 0, now, 0.03);
  graph.music.gain.setTargetAtTime(level(volumes.music) * MUSIC_HEADROOM, now, 0.08);
  graph.effects.gain.setTargetAtTime(level(volumes.effects), now, 0.03);
}

/** Dips the ambient music under a stinger, then lets it come back. */
export function duckMusic(graph: SoundGraph, seconds = DUCK_SECONDS): void {
  const now = graph.context.currentTime;
  const gain = graph.duck.gain;
  gain.cancelScheduledValues(now);
  gain.setTargetAtTime(DUCK_LEVEL, now, 0.015);
  gain.setTargetAtTime(1, now + seconds, 0.18);
}

export function disposeSoundGraph(graph: SoundGraph): void {
  const index = liveGraphs.indexOf(graph);
  if (index >= 0) liveGraphs.splice(index, 1);
  for (const node of [graph.duck, graph.music, graph.effects, graph.master, graph.limiter]) {
    try { node.disconnect(); } catch { /* Already disconnected. */ }
  }
}

// ---------------------------------------------------------------- stingers

const noiseBuffers = new WeakMap<BaseAudioContext, AudioBuffer>();
function noiseBuffer(context: AudioContext): AudioBuffer {
  let buffer = noiseBuffers.get(context);
  if (!buffer) {
    buffer = context.createBuffer(1, Math.max(1, Math.floor(context.sampleRate * 0.5)), context.sampleRate);
    const data = buffer.getChannelData(0);
    // A fixed pseudo-random sequence: the same hit every time.
    let seed = 0x2545f491;
    for (let index = 0; index < data.length; index += 1) {
      seed ^= seed << 13; seed ^= seed >>> 17; seed ^= seed << 5;
      data[index] = ((seed >>> 0) / 0xffffffff) * 2 - 1;
    }
    noiseBuffers.set(context, buffer);
  }
  return buffer;
}

type Voice = AudioScheduledSourceNode;
type Tone = { frequency: number; to?: number; type?: OscillatorType; start?: number; duration: number; gain: number; attack?: number };

function tone(graph: SoundGraph, at: number, spec: Tone): Voice {
  const { context } = graph;
  const oscillator = context.createOscillator();
  const envelope = context.createGain();
  const start = at + (spec.start ?? 0);
  const end = start + spec.duration;
  oscillator.type = spec.type ?? 'sine';
  oscillator.frequency.setValueAtTime(spec.frequency, start);
  if (spec.to) oscillator.frequency.exponentialRampToValueAtTime(spec.to, end);
  envelope.gain.setValueAtTime(0, start);
  envelope.gain.linearRampToValueAtTime(spec.gain, start + (spec.attack ?? 0.02));
  envelope.gain.exponentialRampToValueAtTime(0.0001, end);
  oscillator.connect(envelope);
  envelope.connect(graph.effects);
  oscillator.start(start);
  oscillator.stop(end + 0.02);
  oscillator.onended = () => { oscillator.disconnect(); envelope.disconnect(); };
  return oscillator;
}

type Burst = { start?: number; duration: number; gain: number; filter: BiquadFilterType; frequency: number; to?: number; q?: number };
function noise(graph: SoundGraph, at: number, spec: Burst): Voice {
  const { context } = graph;
  const source = context.createBufferSource();
  const filter = context.createBiquadFilter();
  const envelope = context.createGain();
  const start = at + (spec.start ?? 0);
  const end = start + spec.duration;
  source.buffer = noiseBuffer(context);
  filter.type = spec.filter;
  filter.frequency.setValueAtTime(spec.frequency, start);
  if (spec.to) filter.frequency.exponentialRampToValueAtTime(spec.to, end);
  filter.Q.setValueAtTime(spec.q ?? 1, start);
  envelope.gain.setValueAtTime(0, start);
  envelope.gain.linearRampToValueAtTime(spec.gain, start + 0.008);
  envelope.gain.exponentialRampToValueAtTime(0.0001, end);
  source.connect(filter);
  filter.connect(envelope);
  envelope.connect(graph.effects);
  source.start(start);
  source.stop(end + 0.02);
  source.onended = () => { source.disconnect(); filter.disconnect(); envelope.disconnect(); };
  return source;
}

/** The plain cues the table always had: two or three short sine notes. */
const NOTES: Record<MatchCue, number[]> = {cast:[440,660],land:[170,255],arrival:[262,392],attack:[155,196],block:[196,147],damage:[110,82],death:[165,110,73],ability:[330,494],trigger:[587,784],counter:[494,247],draw:[740,880],mill:[220,147],shuffle:[260,330,293],phase:[523],turn:[392,523],finish:[392,494,587,784]};

/** Cues that get a full stinger, and dip the music under it. */
export const STINGER_CUES: ReadonlySet<MatchCue> = new Set(['cast', 'counter', 'attack', 'block', 'damage', 'death', 'finish']);

/**
 * Plays one cue on the effects bus and returns its voices (to cut them
 * short). `amount` scales the life-loss hit: the life lost, from the engine.
 */
export function playCue(graph: SoundGraph, cue: MatchCue, amount = 0): Voice[] {
  const at = graph.context.currentTime;
  const hit = Math.min(8, Math.max(1, amount));
  switch (cue) {
    case 'cast': // A rising shimmer.
      return [
        ...[660, 990, 1320].map((frequency, index) => tone(graph, at, { frequency, to: frequency * 1.06, type: 'triangle', start: index * 0.035, duration: 0.55, gain: 0.05, attack: 0.03 })),
        noise(graph, at, { duration: 0.35, gain: 0.03, filter: 'highpass', frequency: 5000, to: 9000 }),
      ];
    case 'counter': // The same shimmer, falling away.
      return [660, 495, 330].map((frequency, index) => tone(graph, at, { frequency, to: frequency * 0.7, type: 'triangle', start: index * 0.05, duration: 0.4, gain: 0.06 }));
    case 'attack': // A swell.
      return [
        tone(graph, at, { frequency: 98, to: 147, type: 'sawtooth', duration: 0.4, gain: 0.05, attack: 0.18 }),
        noise(graph, at, { duration: 0.4, gain: 0.04, filter: 'bandpass', frequency: 300, to: 1600, q: 0.8 }),
      ];
    case 'block': // The combat clash: a metallic crack over a thud.
      return [
        noise(graph, at, { duration: 0.22, gain: 0.12, filter: 'bandpass', frequency: 2200, to: 900, q: 3 }),
        tone(graph, at, { frequency: 140, to: 55, duration: 0.3, gain: 0.14, attack: 0.005 }),
        tone(graph, at, { frequency: 1180, to: 1100, type: 'square', duration: 0.12, gain: 0.025, attack: 0.002 }),
      ];
    case 'damage': // A low impact, deeper and longer the more life is lost.
      return [
        tone(graph, at, { frequency: 130 - hit * 5, to: 38, duration: 0.25 + hit * 0.05, gain: 0.1 + hit * 0.015, attack: 0.004 }),
        noise(graph, at, { duration: 0.18 + hit * 0.03, gain: 0.05 + hit * 0.01, filter: 'lowpass', frequency: 900, to: 120 }),
      ];
    case 'death': // A short down-sweep.
      return [tone(graph, at, { frequency: 330, to: 82, type: 'triangle', duration: 0.5, gain: 0.07 })];
    case 'finish': // A fanfare: arpeggio up, then the chord held.
      return [
        ...[392, 494, 587, 784].map((frequency, index) => tone(graph, at, { frequency, type: 'triangle', start: index * 0.11, duration: 0.3, gain: 0.07 })),
        ...[392, 494, 587].map(frequency => tone(graph, at, { frequency, type: 'triangle', start: 0.45, duration: 1.6, gain: 0.04, attack: 0.08 })),
      ];
    default: {
      const gain = cue === 'phase' ? 0.03 : cue === 'turn' ? 0.045 : 0.09;
      const duration = cue === 'phase' ? 0.09 : 0.15;
      return NOTES[cue].map((frequency, index) => tone(graph, at, { frequency, start: index * 0.045, duration, gain }));
    }
  }
}

// ----------------------------------------------------------------- ambient

type LayerVoice = { gain: GainNode; sources: AudioScheduledSourceNode[]; nodes: AudioNode[] };

/** Builds one ambient layer: a few detuned oscillators, filtered, with slow movement. */
function buildLayer(graph: SoundGraph, layer: Exclude<AmbientLayer, 'silent'>): LayerVoice {
  const { context } = graph;
  const now = context.currentTime;
  const gain = context.createGain();
  gain.gain.setValueAtTime(0, now);
  gain.connect(graph.duck);
  const filter = context.createBiquadFilter();
  filter.type = 'lowpass';
  filter.connect(gain);
  const sources: AudioScheduledSourceNode[] = [];
  const nodes: AudioNode[] = [gain, filter];
  const oscillator = (frequency: number, type: OscillatorType, level: number, detune = 0) => {
    const node = context.createOscillator();
    const amp = context.createGain();
    node.type = type;
    node.frequency.setValueAtTime(frequency, now);
    node.detune.setValueAtTime(detune, now);
    amp.gain.setValueAtTime(level, now);
    node.connect(amp);
    amp.connect(filter);
    node.start(now);
    sources.push(node);
    nodes.push(amp);
    return node;
  };
  // A slow LFO moving `target` by `depth` around its value.
  const lfo = (rate: number, depth: number, target: AudioParam) => {
    const node = context.createOscillator();
    const amount = context.createGain();
    node.frequency.setValueAtTime(rate, now);
    amount.gain.setValueAtTime(depth, now);
    node.connect(amount);
    amount.connect(target);
    node.start(now);
    sources.push(node);
    nodes.push(amount);
  };
  if (layer === 'calm') {
    // A soft open fifth on A, breathing slowly.
    filter.frequency.setValueAtTime(700, now);
    oscillator(110, 'triangle', 0.22, -4);
    oscillator(110, 'triangle', 0.22, 5);
    oscillator(164.81, 'sine', 0.16);
    oscillator(220, 'sine', 0.06, 3);
    lfo(0.07, 250, filter.frequency);
  } else if (layer === 'tension') {
    // A dark D drone with a rubbing minor second and a heartbeat pulse.
    filter.frequency.setValueAtTime(420, now);
    oscillator(73.42, 'sawtooth', 0.12, -6);
    oscillator(77.78, 'sawtooth', 0.07, 4);
    oscillator(110, 'triangle', 0.1);
    lfo(0.11, 160, filter.frequency);
    const pulse = context.createGain();
    pulse.gain.setValueAtTime(0.5, now);
    filter.disconnect();
    filter.connect(pulse);
    pulse.connect(gain);
    nodes.push(pulse);
    lfo(1.4, 0.45, pulse.gain);
  } else {
    // Climax: the drone opens up, a fifth above, a faster pulse.
    filter.frequency.setValueAtTime(900, now);
    oscillator(73.42, 'sawtooth', 0.12, -7);
    oscillator(110, 'sawtooth', 0.09, 6);
    oscillator(146.83, 'triangle', 0.1);
    oscillator(220, 'triangle', 0.05, -3);
    lfo(0.2, 400, filter.frequency);
    const pulse = context.createGain();
    pulse.gain.setValueAtTime(0.55, now);
    filter.disconnect();
    filter.connect(pulse);
    pulse.connect(gain);
    nodes.push(pulse);
    lfo(2.3, 0.45, pulse.gain);
  }
  return { gain, sources, nodes };
}

/** Peak gain of each layer at full music volume. */
export const LAYER_LEVEL: Record<Exclude<AmbientLayer, 'silent'>, number> = { calm: 0.5, tension: 0.55, climax: 0.6 };
/** Crossfade time constant (about 3 s to settle) and the minimum time a layer holds before calming down. */
export const CROSSFADE_SECONDS = 1;
export const LAYER_HOLD_SECONDS = 8;

type Scheduler = { now: () => number; later: (run: () => void, ms: number) => unknown; cancel: (handle: unknown) => void };
const realScheduler: Scheduler = {
  now: () => performance.now() / 1000,
  later: (run, ms) => window.setTimeout(run, ms),
  cancel: handle => window.clearTimeout(handle as number),
};

/**
 * Three looping layers that crossfade into each other. Stakes rising
 * (calm → tension → climax) or the game ending (silent) switch at once;
 * calming down waits until the current layer has held LAYER_HOLD_SECONDS,
 * so the music never flaps between two states.
 */
export class AmbientMixer {
  private layers = new Map<Exclude<AmbientLayer, 'silent'>, LayerVoice>();
  private shown: AmbientLayer = 'silent';
  private wanted: AmbientLayer = 'silent';
  private changedAt = -Infinity;
  private timer: unknown = null;

  constructor(private graph: SoundGraph, private scheduler: Scheduler = realScheduler) {}

  get layer(): AmbientLayer { return this.shown; }

  request(layer: AmbientLayer): void {
    this.wanted = layer;
    if (layer === this.shown) { this.clearTimer(); return; }
    const rising = AMBIENT_RANK[layer] > AMBIENT_RANK[this.shown];
    const held = this.scheduler.now() - this.changedAt;
    if (rising || layer === 'silent' || this.shown === 'silent' || held >= LAYER_HOLD_SECONDS) {
      this.show(layer);
      return;
    }
    if (this.timer === null) {
      this.timer = this.scheduler.later(() => { this.timer = null; this.request(this.wanted); }, (LAYER_HOLD_SECONDS - held) * 1000);
    }
  }

  private show(layer: AmbientLayer): void {
    this.clearTimer();
    this.shown = layer;
    this.changedAt = this.scheduler.now();
    const now = this.graph.context.currentTime;
    if (layer !== 'silent' && !this.layers.has(layer)) this.layers.set(layer, buildLayer(this.graph, layer));
    for (const [name, voice] of this.layers) {
      voice.gain.gain.cancelScheduledValues(now);
      voice.gain.gain.setTargetAtTime(name === layer ? LAYER_LEVEL[name] : 0, now, CROSSFADE_SECONDS);
    }
  }

  private clearTimer(): void {
    if (this.timer !== null) this.scheduler.cancel(this.timer);
    this.timer = null;
  }

  /** Stops every layer's oscillators; the mixer can start again later. */
  stop(): void {
    this.clearTimer();
    for (const voice of this.layers.values()) {
      for (const source of voice.sources) { try { source.stop(); } catch { /* Already stopped. */ } source.disconnect(); }
      for (const node of voice.nodes) node.disconnect();
    }
    this.layers.clear();
    this.shown = 'silent';
    this.changedAt = -Infinity;
  }
}
