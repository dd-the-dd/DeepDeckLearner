// Original procedural match music, MIT licensed. No samples or network requests.
//
// The conductor keeps the clock: it schedules whole bars a little ahead of
// time (a lookahead scheduler), changes layer only on a bar boundary, and
// hands each bar to an arrangement that makes the sound. The shipped
// arrangement is a small synth whose nodes are built once and reused for
// every note; recorded stems can implement MusicArrangement instead.
import type { AmbientLayer } from './match-audio';
import { AMBIENT_RANK } from './match-audio';
import type { SoundGraph } from './audio-engine';
import {
  BAR_SECONDS, BARS_PER_PHRASE, composeBar, createRandom, midiToFrequency, planPhrase, STEP_SECONDS,
  type Instrument, type MusicLayer, type NoteEvent, type PhrasePlan,
} from './music-score';

/** One bar, ready to play from `at` (audio time). */
export type ScheduledBar = {
  layer: MusicLayer;
  /** Bars since the music started. */
  index: number;
  barInPhrase: number;
  /** The first bar of a layer just entered. */
  entry: boolean;
  events: NoteEvent[];
  chords: string[];
  /** 0–1 within the layer: brightness and drive. */
  intensity: number;
};

/**
 * What makes the sound. The conductor calls `scheduleBar` once per bar,
 * ahead of time and in order; a recorded-stems arrangement would start the
 * matching loop of each layer's stems there and ignore `events`.
 */
export interface MusicArrangement {
  readonly output: AudioNode;
  scheduleBar(bar: ScheduledBar, at: number): void;
  /** Stops every source and disconnects every node. */
  dispose(): void;
}

export type ArrangementFactory = (context: BaseAudioContext, random: () => number) => MusicArrangement;

// ------------------------------------------------------------------- synth

const noiseBuffers = new WeakMap<BaseAudioContext, AudioBuffer>();
/** Two seconds of fixed pseudo-random noise, looped by the drums. */
function loopNoise(context: BaseAudioContext): AudioBuffer {
  let buffer = noiseBuffers.get(context);
  if (!buffer) {
    buffer = context.createBuffer(1, Math.max(1, Math.floor(context.sampleRate * 2)), context.sampleRate);
    const data = buffer.getChannelData(0);
    let seed = 0x1b873593;
    for (let index = 0; index < data.length; index += 1) {
      seed ^= seed << 13; seed ^= seed >>> 17; seed ^= seed << 5;
      data[index] = ((seed >>> 0) / 0xffffffff) * 2 - 1;
    }
    noiseBuffers.set(context, buffer);
  }
  return buffer;
}

/** Peak level of each instrument at velocity 1 (before the music bus). */
export const INSTRUMENT_LEVEL: Record<Instrument, number> = {
  pad: 0.05, arp: 0.09, bass: 0.1, pulse: 0.1, kick: 0.3, tom: 0.2, snare: 0.2,
  hat: 0.12, crash: 0.06, brass: 0.075, lead: 0.1, riser: 0.07,
};

/** Pad brightness (lowpass cutoff, Hz) per layer. */
const PAD_CUTOFF: Record<MusicLayer, number> = { calm: 1400, tension: 700, climax: 2400 };

/**
 * Every envelope uses setTargetAtTime: each segment starts from wherever the
 * previous one left the value, so retriggering never jumps (no clicks).
 */
function envelope(param: AudioParam, at: number, peak: number, attack: number, hold: number, release: number) {
  param.setTargetAtTime(peak, at, attack / 3);
  param.setTargetAtTime(0, at + hold, release / 3);
}

/**
 * The synth: about twenty oscillators and one looped noise source, all
 * started once. A note only moves frequencies and gains on nodes that exist.
 */
export class SynthArrangement implements MusicArrangement {
  readonly output: GainNode;
  private sources: AudioScheduledSourceNode[] = [];
  private nodes: AudioNode[] = [];
  private gates = {} as Record<Instrument, GainNode>;
  private padVoices: OscillatorNode[][] = [];
  private padFilter: BiquadFilterNode;
  private arp: OscillatorNode;
  private lead: OscillatorNode;
  private bass: OscillatorNode[];
  private pulse: OscillatorNode;
  private pulseFilter: BiquadFilterNode;
  private kick: OscillatorNode;
  private tom: OscillatorNode;
  private brass: OscillatorNode[];
  private brassFilter: BiquadFilterNode;
  private riserFilter: BiquadFilterNode;
  private snareBody: OscillatorNode;

  constructor(private context: BaseAudioContext, private random: () => number = Math.random) {
    const now = context.currentTime;
    this.output = this.gain(1);
    // A tempo-synced echo (dotted eighth) for space, much cheaper than a reverb.
    const send = this.gain(1);
    const delay = context.createDelay(1);
    delay.delayTime.setValueAtTime(STEP_SECONDS * 3, now);
    const feedback = this.gain(0.32);
    const tone = this.filter('lowpass', 2400, 0.5);
    const wet = this.gain(0.45);
    this.nodes.push(delay);
    send.connect(delay); delay.connect(tone); tone.connect(feedback); feedback.connect(delay); delay.connect(wet); wet.connect(this.output);

    const bus = (instrument: Instrument, pan = 0, echo = 0) => {
      const gate = this.gain(0);
      let tail: AudioNode = gate;
      if (pan) {
        const panner = context.createStereoPanner();
        panner.pan.setValueAtTime(pan, now);
        this.nodes.push(panner);
        gate.connect(panner);
        tail = panner;
      }
      tail.connect(this.output);
      if (echo) { const amount = this.gain(echo); tail.connect(amount); amount.connect(send); }
      this.gates[instrument] = gate;
      return gate;
    };

    // Pad: four voices of two detuned saws, spread in stereo, under one moving lowpass.
    const pad = bus('pad', 0, 0.25);
    this.padFilter = this.filter('lowpass', PAD_CUTOFF.calm, 0.6);
    this.padFilter.connect(pad);
    this.lfo(0.07, 220, this.padFilter.frequency);
    for (let voice = 0; voice < 4; voice += 1) {
      const panner = context.createStereoPanner();
      panner.pan.setValueAtTime([-0.35, 0.15, -0.15, 0.35][voice], now);
      panner.connect(this.padFilter);
      this.nodes.push(panner);
      this.padVoices.push([-7, 7].map(detune => this.osc('sawtooth', 220, panner, 1, detune)));
    }
    // Arpeggio and bell melody: soft triangles with the echo.
    this.arp = this.osc('triangle', 440, this.filtered(bus('arp', -0.3, 0.45), 'lowpass', 3200));
    this.lead = this.osc('sine', 660, bus('lead', 0.3, 0.6));
    // Bass: a saw and a sine on the same note, under a low lowpass (no sub-octave: small speakers waste it).
    const bass = this.filtered(bus('bass'), 'lowpass', 420);
    this.bass = [this.osc('sawtooth', 73, bass, 0.6), this.osc('sine', 73, bass, 0.7)];
    // Ostinato: a saw whose lowpass opens through the phrase.
    this.pulseFilter = this.filter('lowpass', 700, 4);
    this.pulseFilter.connect(bus('pulse', 0.15, 0.2));
    this.pulse = this.osc('sawtooth', 147, this.pulseFilter);
    // Drums: a pitched sine for the kick, one for the toms, noise for the rest.
    this.kick = this.osc('sine', 48, bus('kick'));
    this.tom = this.osc('sine', 90, bus('tom', -0.2, 0.15));
    const noise = context.createBufferSource();
    noise.buffer = loopNoise(context);
    noise.loop = true;
    noise.start(now);
    this.sources.push(noise);
    const snare = bus('snare', 0, 0.12);
    noise.connect(this.filtered(snare, 'bandpass', 1900, 0.7));
    this.snareBody = this.osc('triangle', 185, snare, 0.5);
    noise.connect(this.filtered(bus('hat', 0.3), 'highpass', 7500, 0.7));
    noise.connect(this.filtered(bus('crash', -0.1, 0.2), 'highpass', 4200, 0.4));
    this.riserFilter = this.filter('bandpass', 400, 2.5);
    noise.connect(this.riserFilter);
    this.riserFilter.connect(bus('riser', 0, 0.3));
    // Brass: three saws under a lowpass that opens on each stab.
    this.brassFilter = this.filter('lowpass', 500, 1.5);
    this.brassFilter.connect(bus('brass', 0, 0.15));
    this.brass = [0, 1, 2].map(index => this.osc('sawtooth', 220, this.brassFilter, 1, (index - 1) * 6));
  }

  private gain(value: number): GainNode {
    const node = this.context.createGain();
    node.gain.setValueAtTime(value, this.context.currentTime);
    this.nodes.push(node);
    return node;
  }

  private filter(type: BiquadFilterType, frequency: number, q = 1): BiquadFilterNode {
    const node = this.context.createBiquadFilter();
    node.type = type;
    node.frequency.setValueAtTime(frequency, this.context.currentTime);
    node.Q.setValueAtTime(q, this.context.currentTime);
    this.nodes.push(node);
    return node;
  }

  /** A filter feeding `into`; returns the filter, the input of the chain. */
  private filtered(into: AudioNode, type: BiquadFilterType, frequency: number, q = 1): BiquadFilterNode {
    const node = this.filter(type, frequency, q);
    node.connect(into);
    return node;
  }

  private osc(type: OscillatorType, frequency: number, into: AudioNode, level = 1, detune = 0): OscillatorNode {
    const now = this.context.currentTime;
    const node = this.context.createOscillator();
    node.type = type;
    node.frequency.setValueAtTime(frequency, now);
    node.detune.setValueAtTime(detune, now);
    if (level === 1) node.connect(into);
    else { const amount = this.gain(level); node.connect(amount); amount.connect(into); }
    node.start(now);
    this.sources.push(node);
    return node;
  }

  private lfo(rate: number, depth: number, target: AudioParam) {
    const node = this.context.createOscillator();
    node.frequency.setValueAtTime(rate, this.context.currentTime);
    const amount = this.gain(depth);
    node.connect(amount);
    amount.connect(target);
    node.start(this.context.currentTime);
    this.sources.push(node);
  }

  scheduleBar(bar: ScheduledBar, at: number): void {
    const drive = 0.85 + bar.intensity * 0.3;
    // The pad brightens or darkens over the first beat of a new layer.
    this.padFilter.frequency.setTargetAtTime(PAD_CUTOFF[bar.layer] * (0.8 + bar.intensity * 0.4), at, 0.4);
    // The ostinato's filter rises through the phrase: tension builds to the next downbeat.
    const rise = 2 ** (bar.barInPhrase * 0.45);
    const cutoff = (bar.layer === 'climax' ? 1600 : 520) * rise * (0.8 + bar.intensity * 0.5);
    this.pulseFilter.frequency.setTargetAtTime(Math.min(6000, cutoff), at, BAR_SECONDS / 3);
    for (const event of bar.events) this.play(event, at + event.step * STEP_SECONDS, event.steps * STEP_SECONDS, drive);
  }

  private play(event: NoteEvent, at: number, length: number, drive: number) {
    const gate = this.gates[event.instrument].gain;
    const level = INSTRUMENT_LEVEL[event.instrument] * event.velocity * (event.instrument === 'pad' ? 1 : drive);
    const [first = 0] = event.notes;
    switch (event.instrument) {
      case 'pad':
        // Legato: the voices glide to the new chord, the level follows the layer.
        event.notes.forEach((note, voice) => {
          for (const osc of this.padVoices[voice] ?? []) osc.frequency.setTargetAtTime(midiToFrequency(note), at, 0.05);
        });
        gate.setTargetAtTime(level, at, 0.5);
        break;
      case 'arp':
        this.arp.frequency.setValueAtTime(midiToFrequency(first), at);
        envelope(gate, at, level, 0.01, length * 0.5, 0.35);
        break;
      case 'lead':
        this.lead.frequency.setTargetAtTime(midiToFrequency(first), at, 0.01);
        envelope(gate, at, level, 0.03, length * 0.8, 0.6);
        break;
      case 'bass':
        this.bass[0].frequency.setTargetAtTime(midiToFrequency(first), at, 0.008);
        this.bass[1].frequency.setTargetAtTime(midiToFrequency(first), at, 0.008);
        envelope(gate, at, level, 0.015, length * 0.85, 0.08);
        break;
      case 'pulse':
        this.pulse.frequency.setValueAtTime(midiToFrequency(first), at);
        envelope(gate, at, level, 0.006, length * 0.55, 0.05);
        break;
      case 'kick':
        this.kick.frequency.setValueAtTime(150, at);
        this.kick.frequency.exponentialRampToValueAtTime(52, at + 0.12);
        envelope(gate, at, level, 0.003, 0.03, 0.32);
        break;
      case 'tom':
        this.tom.frequency.setValueAtTime(midiToFrequency(first) * 1.5, at);
        this.tom.frequency.exponentialRampToValueAtTime(midiToFrequency(first), at + 0.08);
        envelope(gate, at, level, 0.004, 0.04, 0.4);
        break;
      case 'snare':
        this.snareBody.frequency.setValueAtTime(200, at);
        this.snareBody.frequency.exponentialRampToValueAtTime(160, at + 0.06);
        envelope(gate, at, level, 0.002, 0.02, 0.16);
        break;
      case 'hat':
        envelope(gate, at, level, 0.001, 0.005, 0.06);
        break;
      case 'crash':
        envelope(gate, at, level, 0.003, 0.05, 2.2);
        break;
      case 'riser':
        // Noise whose band sweeps up across the bar, cut just before the downbeat.
        this.riserFilter.frequency.setValueAtTime(300, at);
        this.riserFilter.frequency.exponentialRampToValueAtTime(5000, at + length * 0.97);
        gate.setTargetAtTime(level, at, length / 2.5);
        gate.setTargetAtTime(0, at + length * 0.97, 0.01);
        break;
      case 'brass':
        event.notes.slice(0, this.brass.length).forEach((note, index) => this.brass[index].frequency.setValueAtTime(midiToFrequency(note), at));
        this.brassFilter.frequency.setTargetAtTime(3400, at, 0.012);
        this.brassFilter.frequency.setTargetAtTime(700, at + 0.06, 0.12);
        envelope(gate, at, level, 0.012, length * 0.8, 0.12);
        break;
    }
  }

  dispose(): void {
    for (const source of this.sources) { try { source.stop(); } catch { /* Already stopped. */ } source.disconnect(); }
    for (const node of this.nodes) node.disconnect();
    this.sources = [];
    this.nodes = [];
  }
}

// --------------------------------------------------------------- conductor

/** How far ahead bars are scheduled, and how often the scheduler wakes up. */
export const LOOKAHEAD_SECONDS = 0.6;
export const TICK_MS = 150;
/** Fade in when the music starts, and fade out when the game ends. */
export const FADE_IN_SECONDS = 0.6;
export const FADE_OUT_SECONDS = 1.2;
/** The minimum time a layer holds before calming down (rising is never held). */
export const LAYER_HOLD_SECONDS = 8;

export type Scheduler = { later: (run: () => void, ms: number) => unknown; cancel: (handle: unknown) => void };
const realScheduler: Scheduler = {
  later: (run, ms) => window.setTimeout(run, ms),
  cancel: handle => window.clearTimeout(handle as number),
};

const synth: ArrangementFactory = (context, random) => new SynthArrangement(context, random);

/**
 * The adaptive score. `request` names the layer the game calls for:
 * rising stakes take the next bar boundary, calming down waits until the
 * layer has held LAYER_HOLD_SECONDS (also on a bar boundary), and silence
 * (the game is over) fades out at once. Bars are scheduled LOOKAHEAD_SECONDS
 * ahead, so a busy main thread never makes the music stutter.
 */
export class AmbientMixer {
  private arrangement: MusicArrangement | null = null;
  private bus: GainNode | null = null;
  private wanted: AmbientLayer = 'silent';
  private current: AmbientLayer = 'silent';
  private changedAt = -Infinity;
  private nextBar = 0;
  private barIndex = 0;
  private barInPhrase = 0;
  private phraseIndex = 0;
  private plan: PhrasePlan | null = null;
  private voicing: number[] | null = null;
  private melodyNote: number | null = null;
  private entry = false;
  private intensity = 0.5;
  private timer: unknown = null;
  private release: unknown = null;
  private random: () => number;
  /** Every bar handed to the arrangement, newest last (kept short: for tests and tooling). */
  readonly history: Array<{ at: number; layer: MusicLayer; chords: string[]; phrase: string }> = [];

  constructor(
    private graph: SoundGraph,
    private scheduler: Scheduler = realScheduler,
    private createArrangement: ArrangementFactory = synth,
    seed = Date.now(),
  ) {
    this.random = createRandom(seed);
  }

  /** The layer of the bars being scheduled now ('silent' while stopped or fading out). */
  get layer(): AmbientLayer { return this.current; }

  /** Start time of the next bar not yet scheduled. */
  get nextBarTime(): number { return this.nextBar; }

  /** 0–1: brightness and drive inside the layer (broadcast tension, when given). */
  setIntensity(value: number): void {
    this.intensity = Math.min(1, Math.max(0, Number.isFinite(value) ? value : 0.5));
  }

  request(layer: AmbientLayer): void {
    this.wanted = layer;
    if (layer === 'silent') { this.fadeOut(); return; }
    if (!this.arrangement || !this.bus) this.start(layer);
    else if (this.release !== null) {
      // Back before the fade-out finished: keep the same music going.
      this.scheduler.cancel(this.release);
      this.release = null;
      this.rampBus(1, FADE_IN_SECONDS);
      this.current = layer;
      this.changedAt = this.nextBar;
      this.restartPhrase();
      this.loop();
    }
    this.pump();
  }

  /** Schedules every bar that starts within the lookahead window. Called by the timer, and by offline renders. */
  pump(): void {
    if (!this.arrangement || this.current === 'silent') return;
    const now = this.graph.context.currentTime;
    // After a long stall (a frozen tab), restart the grid instead of bursting through missed bars.
    if (this.nextBar < now) this.nextBar = now + 0.05;
    while (this.nextBar < now + LOOKAHEAD_SECONDS) this.scheduleBar();
  }

  private start(layer: AmbientLayer): void {
    const context = this.graph.context;
    this.arrangement = this.createArrangement(context, this.random);
    this.bus = context.createGain();
    this.bus.gain.setValueAtTime(0, context.currentTime);
    this.arrangement.output.connect(this.bus);
    this.bus.connect(this.graph.duck);
    this.rampBus(1, FADE_IN_SECONDS);
    this.current = layer;
    this.nextBar = context.currentTime + 0.05;
    this.changedAt = this.nextBar;
    this.barIndex = 0;
    this.phraseIndex = 0;
    this.plan = null;
    this.voicing = null;
    this.restartPhrase();
    this.loop();
  }

  private restartPhrase(): void {
    this.barInPhrase = 0;
    this.entry = true;
  }

  private rampBus(level: number, seconds: number): void {
    if (!this.bus) return;
    const now = this.graph.context.currentTime;
    this.bus.gain.cancelScheduledValues(now);
    this.bus.gain.setTargetAtTime(level, now, seconds / 3);
  }

  private loop(): void {
    if (this.timer !== null) return;
    this.timer = this.scheduler.later(() => {
      this.timer = null;
      if (!this.arrangement || this.current === 'silent') return;
      this.pump();
      this.loop();
    }, TICK_MS);
  }

  private scheduleBar(): void {
    const at = this.nextBar;
    const wanted = this.wanted;
    if (wanted !== 'silent' && wanted !== this.current) {
      const rising = AMBIENT_RANK[wanted] > AMBIENT_RANK[this.current];
      if (rising || at - this.changedAt >= LAYER_HOLD_SECONDS) {
        this.current = wanted;
        this.changedAt = at;
        this.restartPhrase();
      }
    }
    const layer = this.current as MusicLayer;
    if (this.barInPhrase === 0 || !this.plan || this.plan.layer !== layer) {
      this.plan = planPhrase(layer, this.phraseIndex, this.random, this.plan);
      this.phraseIndex += 1;
    }
    const composed = composeBar({
      plan: this.plan, barInPhrase: this.barInPhrase, entry: this.entry,
      voicing: this.voicing, melodyNote: this.melodyNote, random: this.random,
    });
    this.voicing = composed.voicing;
    this.melodyNote = composed.melodyNote;
    this.arrangement?.scheduleBar({
      layer, index: this.barIndex, barInPhrase: this.barInPhrase, entry: this.entry,
      events: composed.events, chords: composed.chords, intensity: this.intensity,
    }, at);
    const { progression, arpeggio, ostinato, melody, fill } = this.plan;
    this.history.push({ at, layer, chords: composed.chords, phrase: `${progression}.${arpeggio}.${ostinato}.${melody ? 'm' : '-'}${fill ? 'f' : '-'}` });
    if (this.history.length > 64) this.history.shift();
    this.entry = false;
    this.barIndex += 1;
    this.barInPhrase = (this.barInPhrase + 1) % BARS_PER_PHRASE;
    this.nextBar = at + BAR_SECONDS;
  }

  private fadeOut(): void {
    if (!this.arrangement || this.current === 'silent') { this.current = 'silent'; return; }
    this.current = 'silent';
    this.clearTimer();
    this.rampBus(0, FADE_OUT_SECONDS);
    // Once silent, release the oscillators: no CPU spent on a finished game.
    this.release = this.scheduler.later(() => { this.release = null; this.dispose(); }, (FADE_OUT_SECONDS + LOOKAHEAD_SECONDS) * 1000);
  }

  private clearTimer(): void {
    if (this.timer !== null) this.scheduler.cancel(this.timer);
    this.timer = null;
  }

  private dispose(): void {
    this.arrangement?.dispose();
    this.bus?.disconnect();
    this.arrangement = null;
    this.bus = null;
  }

  /** Stops at once and releases every node; the mixer can start again later. */
  stop(): void {
    this.clearTimer();
    if (this.release !== null) this.scheduler.cancel(this.release);
    this.release = null;
    this.dispose();
    this.current = 'silent';
    this.wanted = 'silent';
    this.changedAt = -Infinity;
  }
}
