// Original procedural music and effects, MIT licensed. No samples or network requests.
import { midiToFrequency } from './music-score';

export { AmbientMixer, LAYER_HOLD_SECONDS, LOOKAHEAD_SECONDS, type MusicArrangement, type ScheduledBar } from './music-conductor';

export type MatchCue =
  | 'cast' | 'land' | 'arrival' | 'attack' | 'block' | 'damage' | 'death' | 'removal' | 'lifeGain'
  | 'ability' | 'trigger' | 'counter' | 'draw' | 'mill' | 'shuffle' | 'phase' | 'turn' | 'finish';

/** Broadcast stingers the director asks for (Pixi `broadcast-cue`, kind `sound`). */
export type BroadcastSound = 'highlight' | 'lineCut' | 'lethal' | 'bigCast' | 'elimination' | 'victory';
export const BROADCAST_SOUNDS: readonly BroadcastSound[] = ['highlight', 'lineCut', 'lethal', 'bigCast', 'elimination', 'victory'];

/**
 * The mixing graph:
 *   cues, stingers → effects ─┐
 *   (commentary) → voice ─────┤
 *   music → duck → music ─────┴→ master → limiter → speakers
 */
export type SoundGraph = {
  context: AudioContext;
  master: GainNode;
  music: GainNode;
  effects: GainNode;
  /** Reserved for the future commentators; nothing plays on it yet. */
  voice: GainNode;
  duck: GainNode;
  limiter: DynamicsCompressorNode;
};

export type MixVolumes = { enabled: boolean; volume: number; music: number; effects: number; voice?: number };

/** Music sits under the effects: full music volume is this share of the master. */
export const MUSIC_HEADROOM = 0.5;
/** Music gain while a cue plays, and how long the dip lasts. */
export const DUCK_LEVEL = 0.35;
export const DUCK_SECONDS = 0.6;

export function createSoundGraph(context: AudioContext): SoundGraph {
  const master = context.createGain();
  const music = context.createGain();
  const effects = context.createGain();
  const voice = context.createGain();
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
  voice.connect(master);
  master.connect(limiter);
  limiter.connect(context.destination);
  const graph = { context, master, music, effects, voice, duck, limiter };
  liveGraphs.push(graph);
  return graph;
}

const liveGraphs: SoundGraph[] = [];
/** The newest graph still playing, so the video recorder can tap the mix (music, effects and voice all pass its limiter). */
export function currentSoundGraph(): SoundGraph | null {
  return liveGraphs.at(-1) ?? null;
}

/** Sets the bus levels from the 0–100 preferences; sound off silences the master. */
export function applyVolumes(graph: SoundGraph, volumes: MixVolumes): void {
  const now = graph.context.currentTime;
  const level = (value: number) => Math.min(1, Math.max(0, value / 100));
  graph.master.gain.setTargetAtTime(volumes.enabled ? level(volumes.volume) : 0, now, 0.03);
  graph.music.gain.setTargetAtTime(level(volumes.music) * MUSIC_HEADROOM, now, 0.08);
  graph.effects.gain.setTargetAtTime(level(volumes.effects), now, 0.03);
  graph.voice.gain.setTargetAtTime(level(volumes.voice ?? 100), now, 0.03);
}

/** Dips the music under a cue or a stinger, then lets it come back. */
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
  for (const node of [graph.duck, graph.music, graph.effects, graph.voice, graph.master, graph.limiter]) {
    try { node.disconnect(); } catch { /* Already disconnected. */ }
  }
}

// -------------------------------------------------------------- one-shots

const noiseBuffers = new WeakMap<BaseAudioContext, AudioBuffer>();
function noiseBuffer(context: BaseAudioContext): AudioBuffer {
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
type Tone = { frequency: number; to?: number; type?: OscillatorType; start?: number; duration: number; gain: number; attack?: number; detune?: number };

function tone(graph: SoundGraph, at: number, spec: Tone): Voice {
  const { context } = graph;
  const oscillator = context.createOscillator();
  const envelope = context.createGain();
  const start = at + (spec.start ?? 0);
  const end = start + spec.duration;
  oscillator.type = spec.type ?? 'sine';
  oscillator.frequency.setValueAtTime(spec.frequency, start);
  if (spec.detune) oscillator.detune.setValueAtTime(spec.detune, start);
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

type Burst = { start?: number; duration: number; gain: number; filter: BiquadFilterType; frequency: number; to?: number; q?: number; attack?: number };
function noise(graph: SoundGraph, at: number, spec: Burst): Voice {
  const { context } = graph;
  const source = context.createBufferSource();
  const filter = context.createBiquadFilter();
  const envelope = context.createGain();
  const start = at + (spec.start ?? 0);
  const end = start + spec.duration;
  source.buffer = noiseBuffer(context);
  source.loop = spec.duration > 0.45;
  filter.type = spec.filter;
  filter.frequency.setValueAtTime(spec.frequency, start);
  if (spec.to) filter.frequency.exponentialRampToValueAtTime(spec.to, end);
  filter.Q.setValueAtTime(spec.q ?? 1, start);
  envelope.gain.setValueAtTime(0, start);
  envelope.gain.linearRampToValueAtTime(spec.gain, start + (spec.attack ?? 0.008));
  envelope.gain.exponentialRampToValueAtTime(0.0001, end);
  source.connect(filter);
  filter.connect(envelope);
  envelope.connect(graph.effects);
  source.start(start);
  source.stop(end + 0.02);
  source.onended = () => { source.disconnect(); filter.disconnect(); envelope.disconnect(); };
  return source;
}

/** Notes in D minor, so every cue sits in the key of the music. */
const note = (midi: number) => midiToFrequency(midi);
/** A chord of detuned triangles or saws, held. */
const chord = (graph: SoundGraph, at: number, notes: number[], spec: Omit<Tone, 'frequency' | 'to'> & { fall?: number }) =>
  notes.flatMap(midi => [-6, 6].map(detune => tone(graph, at, { ...spec, frequency: note(midi), to: spec.fall ? note(midi) * spec.fall : undefined, detune })));

/** Small cues: two or three short sine notes, in the key. */
const NOTES: Partial<Record<MatchCue, number[]>> = {
  arrival: [62, 69], ability: [69, 74], trigger: [74, 81], mill: [57, 50], shuffle: [64, 67, 65], phase: [74], turn: [69, 74],
};

/** Cues that dip the music under them. */
export const STINGER_CUES: ReadonlySet<MatchCue> = new Set(['cast', 'counter', 'removal', 'attack', 'block', 'damage', 'death', 'finish']);

/**
 * Plays one cue on the effects bus and returns its voices (to cut them
 * short). `amount` is an engine number: the life lost (damage), the life
 * gained (lifeGain) or the spell's mana value (cast).
 */
export function playCue(graph: SoundGraph, cue: MatchCue, amount = 0): Voice[] {
  const at = graph.context.currentTime;
  switch (cue) {
    case 'cast': { // A rising shimmer; bigger spells climb higher and land on a low swell.
      const size = Math.min(7, Math.max(0, Math.round(amount)));
      const steps = [74, 77, 81, 84, 86, 89].slice(0, 2 + Math.min(4, Math.ceil(size / 1.5)));
      const voices = steps.map((midi, index) => tone(graph, at, { frequency: note(midi), to: note(midi) * 1.01, type: 'triangle', start: index * 0.04, duration: 0.45 + size * 0.04, gain: 0.035 + size * 0.004, attack: 0.02 }));
      voices.push(noise(graph, at, { duration: 0.3 + size * 0.04, gain: 0.02 + size * 0.003, filter: 'highpass', frequency: 5000, to: 9000 }));
      if (size >= 4) voices.push(tone(graph, at, { frequency: note(38), to: note(38) * 1.5, type: 'sawtooth', duration: 0.5 + size * 0.06, gain: 0.03 + size * 0.004, attack: 0.15 }));
      return voices;
    }
    case 'counter': // The shimmer stopped dead: a falling, detuned zap and a dry snap.
      return [
        ...[81, 77, 74].map((midi, index) => tone(graph, at, { frequency: note(midi), to: note(midi) * 0.6, type: 'square', start: index * 0.04, duration: 0.3, gain: 0.04, detune: index * 12 })),
        noise(graph, at, { duration: 0.12, gain: 0.12, filter: 'bandpass', frequency: 3200, to: 800, q: 2 }),
      ];
    case 'removal': // A slice: a bright downward sweep and a low cut.
      return [
        noise(graph, at, { duration: 0.28, gain: 0.09, filter: 'bandpass', frequency: 7000, to: 600, q: 4 }),
        tone(graph, at, { frequency: note(69), to: note(50), type: 'triangle', duration: 0.35, gain: 0.07, attack: 0.004 }),
        tone(graph, at, { frequency: note(38), to: note(26), start: 0.05, duration: 0.4, gain: 0.1, attack: 0.005 }),
      ];
    case 'attack': // A swell into the fight.
      return [
        tone(graph, at, { frequency: note(38), to: note(45), type: 'sawtooth', duration: 0.4, gain: 0.05, attack: 0.18 }),
        noise(graph, at, { duration: 0.4, gain: 0.04, filter: 'bandpass', frequency: 300, to: 1600, q: 0.8, attack: 0.2 }),
      ];
    case 'block': // The combat clash: a metallic crack over a thud.
      return [
        noise(graph, at, { duration: 0.22, gain: 0.12, filter: 'bandpass', frequency: 2200, to: 900, q: 3 }),
        tone(graph, at, { frequency: 140, to: 55, duration: 0.3, gain: 0.14, attack: 0.005 }),
        tone(graph, at, { frequency: 1180, to: 1100, type: 'square', duration: 0.12, gain: 0.025, attack: 0.002 }),
      ];
    case 'damage': { // A low impact, deeper and longer the more life is lost.
      const hit = Math.min(8, Math.max(1, amount));
      return [
        tone(graph, at, { frequency: 130 - hit * 5, to: 38, duration: 0.25 + hit * 0.05, gain: 0.1 + hit * 0.015, attack: 0.004 }),
        noise(graph, at, { duration: 0.18 + hit * 0.03, gain: 0.05 + hit * 0.01, filter: 'lowpass', frequency: 900, to: 120 }),
      ];
    }
    case 'death': // A short, dark down-sweep.
      return [
        tone(graph, at, { frequency: note(57), to: note(38), type: 'triangle', duration: 0.55, gain: 0.07 }),
        tone(graph, at, { frequency: note(50), to: note(33), duration: 0.6, gain: 0.05, start: 0.03 }),
      ];
    case 'lifeGain': { // A bright, rising chime: an open fifth with a sparkle.
      const size = Math.min(10, Math.max(1, amount));
      return [
        ...[74, 81, 86].map((midi, index) => tone(graph, at, { frequency: note(midi), type: 'sine', start: index * 0.06, duration: 0.5 + size * 0.03, gain: 0.04 + size * 0.003, attack: 0.01 })),
        noise(graph, at, { duration: 0.35, gain: 0.015, filter: 'highpass', frequency: 8000, start: 0.1 }),
      ];
    }
    case 'draw': // A card flick: a quick high noise brush and a tick.
      return [
        noise(graph, at, { duration: 0.09, gain: 0.05, filter: 'highpass', frequency: 3500, to: 6000 }),
        tone(graph, at, { frequency: note(93), duration: 0.06, gain: 0.02, attack: 0.002, start: 0.02 }),
      ];
    case 'land': // A soft, woody thump.
      return [
        tone(graph, at, { frequency: note(45), to: note(38), duration: 0.22, gain: 0.11, attack: 0.004 }),
        noise(graph, at, { duration: 0.07, gain: 0.04, filter: 'bandpass', frequency: 1200, q: 1.5 }),
      ];
    case 'finish': // A fanfare: arpeggio up, then the chord held.
      return [
        ...[62, 66, 69, 74].map((midi, index) => tone(graph, at, { frequency: note(midi), type: 'triangle', start: index * 0.11, duration: 0.3, gain: 0.07 })),
        ...[62, 66, 69].map(midi => tone(graph, at, { frequency: note(midi), type: 'triangle', start: 0.45, duration: 1.6, gain: 0.04, attack: 0.08 })),
      ];
    default: {
      const gain = cue === 'phase' ? 0.03 : cue === 'turn' ? 0.045 : 0.07;
      const duration = cue === 'phase' ? 0.09 : 0.15;
      return (NOTES[cue] ?? [69]).map((midi, index) => tone(graph, at, { frequency: note(midi), start: index * 0.045, duration, gain }));
    }
  }
}

/** How long each broadcast stinger keeps the music ducked. */
export const STINGER_SECONDS: Record<BroadcastSound, number> = {
  highlight: 1.1, lineCut: 0.9, lethal: 1.6, bigCast: 1.4, elimination: 2.2, victory: 2.8,
};

/**
 * The broadcast stingers: longer and fuller than the event cues, in the key
 * of the music; the victory resolves D minor to D major.
 */
export function playStinger(graph: SoundGraph, sound: BroadcastSound): Voice[] {
  const at = graph.context.currentTime;
  switch (sound) {
    case 'highlight': // A whoosh into a bell chord.
      return [
        noise(graph, at, { duration: 0.35, gain: 0.05, filter: 'bandpass', frequency: 800, to: 6000, q: 1.2, attack: 0.25 }),
        ...[74, 77, 81, 84].map((midi, index) => tone(graph, at, { frequency: note(midi), type: 'sine', start: 0.3 + index * 0.025, duration: 1.1, gain: 0.05, attack: 0.005 })),
        tone(graph, at, { frequency: note(98), type: 'sine', start: 0.3, duration: 0.6, gain: 0.015, attack: 0.003 }),
      ];
    case 'lineCut': // A hard cut: a dissonant stab sliced by a falling sweep, then a thud.
      return [
        ...chord(graph, at, [62, 63, 69], { type: 'sawtooth', duration: 0.35, gain: 0.03, attack: 0.004 }),
        noise(graph, at, { duration: 0.4, gain: 0.08, filter: 'bandpass', frequency: 6000, to: 300, q: 3 }),
        tone(graph, at, { frequency: note(38), to: note(26), start: 0.08, duration: 0.5, gain: 0.14, attack: 0.004 }),
      ];
    case 'lethal': // Two timpani hits under a swelling minor chord: the clock is ticking.
      return [
        tone(graph, at, { frequency: note(38), to: note(36), duration: 0.6, gain: 0.16, attack: 0.004 }),
        tone(graph, at, { frequency: note(33), to: note(31), start: 0.32, duration: 0.8, gain: 0.16, attack: 0.004 }),
        ...chord(graph, at, [50, 57, 62, 65], { type: 'sawtooth', start: 0.1, duration: 1.5, gain: 0.018, attack: 0.9 }),
        noise(graph, at, { duration: 1.3, gain: 0.03, filter: 'bandpass', frequency: 300, to: 3000, q: 1.5, attack: 1 }),
      ];
    case 'bigCast': // A low boom, an upward rush and a held bright chord.
      return [
        tone(graph, at, { frequency: note(26) * 2, to: note(26), duration: 1.1, gain: 0.18, attack: 0.005 }),
        noise(graph, at, { duration: 0.6, gain: 0.06, filter: 'bandpass', frequency: 400, to: 8000, q: 1, attack: 0.1 }),
        ...chord(graph, at, [62, 69, 74, 77], { type: 'triangle', start: 0.12, duration: 1.3, gain: 0.035, attack: 0.05 }),
      ];
    case 'elimination': // A heavy impact, a long low boom and a falling minor chord.
      return [
        noise(graph, at, { duration: 0.5, gain: 0.12, filter: 'lowpass', frequency: 2400, to: 100 }),
        tone(graph, at, { frequency: note(38), to: note(14), duration: 2, gain: 0.2, attack: 0.004 }),
        ...chord(graph, at, [57, 62, 65], { type: 'sawtooth', start: 0.15, duration: 1.8, gain: 0.02, attack: 0.02, fall: 0.75 }),
      ];
    case 'victory': // The resolution theme: D minor's fanfare lands on D major.
      return [
        ...[57, 62, 65, 69].map((midi, index) => tone(graph, at, { frequency: note(midi), type: 'sawtooth', start: index * 0.14, duration: 0.3, gain: 0.03, attack: 0.01 })),
        ...chord(graph, at, [62, 66, 69, 74], { type: 'triangle', start: 0.6, duration: 2.2, gain: 0.022, attack: 0.06 }),
        ...[74, 78, 81].map(midi => tone(graph, at, { frequency: note(midi), type: 'triangle', start: 0.6, duration: 2.2, gain: 0.03, attack: 0.04 })),
        tone(graph, at, { frequency: note(38), duration: 2.4, gain: 0.12, start: 0.6, attack: 0.01 }),
        noise(graph, at, { start: 0.6, duration: 1.8, gain: 0.03, filter: 'highpass', frequency: 5000 }),
      ];
  }
}
