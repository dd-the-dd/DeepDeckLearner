// Original procedural match music, MIT licensed. No samples or network requests.
//
// The conductor keeps the clock: it schedules whole bars a little ahead of
// time (a lookahead scheduler), changes layer only on a bar boundary, and
// hands each bar to an arrangement that makes the sound. The shipped
// arrangement is a small synth whose nodes are built once and reused for
// every note; recorded stems can implement MusicArrangement instead. A theme
// (music-themes.ts) sets the score and the synth's sounds; changing theme
// crossfades to a new arrangement.
import type { AmbientLayer } from './match-audio';
import { AMBIENT_RANK } from './match-audio';
import type { SoundGraph } from './audio-engine';
import {
  barSeconds, BARS_PER_PHRASE, composeBar, createRandom, midiToFrequency, planPhrase, stepSeconds,
  type Instrument, type MusicLayer, type NoteEvent, type PhrasePlan,
} from './music-score';
import { DEFAULT_MUSIC_THEME, type MusicTheme } from './music-themes';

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

export type ArrangementFactory = (context: BaseAudioContext, random: () => number, theme: MusicTheme) => MusicArrangement;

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

/** Peak level of each instrument at velocity 1 (before the music bus and the theme's own levels). */
export const INSTRUMENT_LEVEL: Record<Instrument, number> = {
  pad: 0.05, arp: 0.09, bass: 0.1, pulse: 0.1, kick: 0.3, tom: 0.2, snare: 0.2,
  hat: 0.12, crash: 0.06, brass: 0.075, lead: 0.1, riser: 0.07,
};

/** Three vowel formants ("ah"): the choir pad sings through them. */
const CHOIR_FORMANTS = [[700, 6, 1], [1150, 7, 0.6], [2600, 8, 0.12]] as const;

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
 * The theme sets the waveforms, filters, envelopes and echo.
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
  private bell: { modulator: OscillatorNode; depth: GainNode } | null = null;
  private bass: OscillatorNode[];
  private pulse: OscillatorNode;
  private pulseFilter: BiquadFilterNode;
  private kick: OscillatorNode;
  private tom: OscillatorNode;
  private brass: OscillatorNode[];
  private brassFilter: BiquadFilterNode;
  private riserFilter: BiquadFilterNode;
  private snareBody: OscillatorNode;
  private step: number;

  constructor(private context: BaseAudioContext, private random: () => number = Math.random, readonly theme: MusicTheme = DEFAULT_MUSIC_THEME) {
    const now = context.currentTime;
    const sound = theme.sound;
    this.step = stepSeconds(theme);
    this.output = this.gain(1);
    // A tempo-synced echo for space, much cheaper than a reverb.
    const send = this.gain(1);
    const delay = context.createDelay(2);
    delay.delayTime.setValueAtTime(Math.min(1.9, this.step * sound.echo.steps), now);
    const feedback = this.gain(sound.echo.feedback);
    const tone = this.filter('lowpass', sound.echo.tone, 0.5);
    const wet = this.gain(sound.echo.wet);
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

    // Pad: four voices of two detuned oscillators, spread in stereo, under one moving lowpass.
    const pad = bus('pad', 0, 0.25);
    this.padFilter = this.filter('lowpass', sound.pad.cutoff.calm, 0.6);
    if (sound.pad.choir) {
      // The choir: the pad sings through vowel formants, a little dry signal under them.
      for (const [frequency, q, level] of CHOIR_FORMANTS) this.padFilter.connect(this.filtered(this.level(level * 2.2, pad), 'bandpass', frequency, q));
      this.padFilter.connect(this.level(0.35, pad));
    } else this.padFilter.connect(pad);
    this.lfo(0.07, 220, this.padFilter.frequency);
    // One slow vibrato shared by the choir and the lead.
    const vibrato = sound.pad.choir || sound.lead.vibrato ? this.lfo(5.2, 1) : null;
    const padVibrato = vibrato && sound.pad.choir ? this.level(9, null, vibrato) : null;
    for (let voice = 0; voice < 4; voice += 1) {
      const panner = context.createStereoPanner();
      panner.pan.setValueAtTime([-0.35, 0.15, -0.15, 0.35][voice], now);
      panner.connect(this.padFilter);
      this.nodes.push(panner);
      this.padVoices.push([-sound.pad.detune, sound.pad.detune].map(detune => {
        const osc = this.osc(sound.pad.wave, 220, panner, 1, detune);
        padVibrato?.connect(osc.detune);
        return osc;
      }));
    }
    // Arpeggio and melody, with the echo.
    this.arp = this.osc(sound.arp.wave, 440, this.filtered(bus('arp', -0.3, 0.45), 'lowpass', sound.arp.cutoff));
    this.lead = this.osc(sound.lead.wave, 660, this.filtered(bus('lead', 0.3, 0.6), 'lowpass', sound.lead.cutoff));
    if (vibrato && sound.lead.vibrato) this.level(sound.lead.vibrato, this.lead.detune, vibrato);
    if (sound.lead.bell) {
      // A bell: the lead's frequency modulated at an inharmonic ratio.
      const modulator = this.osc('sine', 660 * sound.lead.bell, null);
      const depth = this.gain(0);
      modulator.connect(depth);
      depth.connect(this.lead.frequency);
      this.bell = { modulator, depth };
    }
    // Bass: the theme's wave and a sine on the same note, under a low lowpass (no sub-octave: small speakers waste it).
    const bass = this.filtered(bus('bass'), 'lowpass', sound.bass.cutoff);
    this.bass = [this.osc(sound.bass.wave, 73, bass, 0.6), this.osc('sine', 73, bass, 0.7)];
    // Ostinato: a voice whose lowpass opens through the phrase.
    this.pulseFilter = this.filter('lowpass', sound.pulse.cutoff[0], sound.pulse.q);
    this.pulseFilter.connect(bus('pulse', 0.15, 0.2));
    this.pulse = this.osc(sound.pulse.wave, 147, this.pulseFilter);
    // Drums: a pitched sine for the kick, one for the toms, noise for the rest.
    this.kick = this.osc('sine', 48, bus('kick'));
    this.tom = this.osc('sine', 90, bus('tom', -0.2, 0.15));
    const noise = context.createBufferSource();
    noise.buffer = loopNoise(context);
    noise.loop = true;
    noise.start(now);
    this.sources.push(noise);
    const snare = bus('snare', 0, 0.12);
    noise.connect(this.filtered(snare, 'bandpass', sound.snare.band, 0.7));
    this.snareBody = this.osc('triangle', 185, snare, 0.5);
    noise.connect(this.filtered(bus('hat', 0.3), 'highpass', sound.hat.band, 0.7));
    noise.connect(this.filtered(bus('crash', -0.1, 0.2), 'highpass', 4200, 0.4));
    this.riserFilter = this.filter('bandpass', 400, 2.5);
    noise.connect(this.riserFilter);
    this.riserFilter.connect(bus('riser', 0, 0.3));
    // Brass: three voices under a lowpass that opens on each note.
    this.brassFilter = this.filter('lowpass', 500, 1.5);
    this.brassFilter.connect(bus('brass', 0, 0.15));
    this.brass = [0, 1, 2].map(index => this.osc(sound.brass.wave, 220, this.brassFilter, 1, (index - 1) * 6));
  }

  private gain(value: number): GainNode {
    const node = this.context.createGain();
    node.gain.setValueAtTime(value, this.context.currentTime);
    this.nodes.push(node);
    return node;
  }

  /** A fixed gain feeding `into` (a node or a parameter); `from` feeds it when given. */
  private level(value: number, into: AudioNode | AudioParam | null, from?: AudioNode): GainNode {
    const node = this.gain(value);
    if (into) node.connect(into as AudioNode);
    from?.connect(node);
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

  private osc(type: OscillatorType, frequency: number, into: AudioNode | null, level = 1, detune = 0): OscillatorNode {
    const now = this.context.currentTime;
    const node = this.context.createOscillator();
    node.type = type;
    node.frequency.setValueAtTime(frequency, now);
    node.detune.setValueAtTime(detune, now);
    if (into) {
      if (level === 1) node.connect(into);
      else { const amount = this.gain(level); node.connect(amount); amount.connect(into); }
    }
    node.start(now);
    this.sources.push(node);
    return node;
  }

  /** A slow oscillator moving `target` by ±depth; returns its depth gain (or the raw LFO without a target). */
  private lfo(rate: number, depth: number, target?: AudioParam): AudioNode {
    const node = this.context.createOscillator();
    node.frequency.setValueAtTime(rate, this.context.currentTime);
    node.start(this.context.currentTime);
    this.sources.push(node);
    if (!target) return node;
    const amount = this.gain(depth);
    node.connect(amount);
    amount.connect(target);
    return amount;
  }

  /** When a step starts: offbeat eighths come late by the theme's swing. */
  private stepTime(at: number, step: number): number {
    return at + step * this.step + (step % 4 === 2 ? this.theme.swing * this.step : 0);
  }

  scheduleBar(bar: ScheduledBar, at: number): void {
    const drive = 0.85 + bar.intensity * 0.3;
    const sound = this.theme.sound;
    // The pad brightens or darkens over the first beat of a new layer.
    this.padFilter.frequency.setTargetAtTime(sound.pad.cutoff[bar.layer] * (0.8 + bar.intensity * 0.4), at, 0.4);
    // The ostinato's filter rises through the phrase: tension builds to the next downbeat.
    const rise = 2 ** (bar.barInPhrase * 0.45);
    const cutoff = sound.pulse.cutoff[bar.layer === 'climax' ? 1 : 0] * rise * (0.8 + bar.intensity * 0.5);
    this.pulseFilter.frequency.setTargetAtTime(Math.min(6000, cutoff), at, barSeconds(this.theme) / 3);
    for (const event of bar.events) this.play(event, this.stepTime(at, event.step), event.steps * this.step, drive);
  }

  private play(event: NoteEvent, at: number, length: number, drive: number) {
    const sound = this.theme.sound;
    const gate = this.gates[event.instrument].gain;
    const level = INSTRUMENT_LEVEL[event.instrument] * (sound.levels?.[event.instrument] ?? 1) * event.velocity * (event.instrument === 'pad' ? 1 : drive);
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
        envelope(gate, at, level, 0.01, length * sound.arp.hold, sound.arp.decay);
        break;
      case 'lead': {
        const frequency = midiToFrequency(first);
        this.lead.frequency.setTargetAtTime(frequency, at, sound.lead.bell ? 0.002 : 0.01);
        if (this.bell && sound.lead.bell) {
          // The strike is bright, then mellows as the modulation fades.
          this.bell.modulator.frequency.setValueAtTime(frequency * sound.lead.bell, at);
          this.bell.depth.gain.setTargetAtTime(frequency * 1.2, at, 0.002);
          this.bell.depth.gain.setTargetAtTime(frequency * 0.15, at + 0.02, 0.5);
        }
        envelope(gate, at, level, sound.lead.attack, sound.lead.bell ? 0.02 : length * 0.8, sound.lead.release);
        break;
      }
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
        this.kick.frequency.setValueAtTime(sound.kick.from, at);
        this.kick.frequency.exponentialRampToValueAtTime(sound.kick.to, at + 0.12);
        envelope(gate, at, level, 0.003, 0.03, sound.kick.decay);
        break;
      case 'tom':
        this.tom.frequency.setValueAtTime(midiToFrequency(first) * 1.5, at);
        this.tom.frequency.exponentialRampToValueAtTime(midiToFrequency(first), at + 0.08);
        envelope(gate, at, level, 0.004, 0.04, sound.tom.decay);
        break;
      case 'snare':
        this.snareBody.frequency.setValueAtTime(200, at);
        this.snareBody.frequency.exponentialRampToValueAtTime(160, at + 0.06);
        envelope(gate, at, level, 0.002, 0.02, sound.snare.decay);
        break;
      case 'hat':
        envelope(gate, at, level, 0.001, 0.005, sound.hat.decay);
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
        this.brassFilter.frequency.setTargetAtTime(sound.brass.peak, at, Math.max(0.012, sound.brass.attack));
        this.brassFilter.frequency.setTargetAtTime(sound.brass.peak * 0.2, at + Math.max(0.06, sound.brass.attack * 3), 0.12 + sound.brass.attack);
        envelope(gate, at, level, sound.brass.attack, length * 0.8, 0.12 + sound.brass.attack);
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
/** A theme change crossfades over this long. */
export const THEME_FADE_SECONDS = 1.5;

export type Scheduler = { later: (run: () => void, ms: number) => unknown; cancel: (handle: unknown) => void };
const realScheduler: Scheduler = {
  later: (run, ms) => window.setTimeout(run, ms),
  cancel: handle => window.clearTimeout(handle as number),
};

const synth: ArrangementFactory = (context, random, theme) => new SynthArrangement(context, random, theme);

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
  /** Arrangements of a previous theme, fading out. */
  private fading: Array<{ arrangement: MusicArrangement; bus: GainNode; timer: unknown }> = [];
  /** Every bar handed to the arrangement, newest last (kept short: for tests and tooling). */
  readonly history: Array<{ at: number; layer: MusicLayer; chords: string[]; phrase: string; theme: string }> = [];

  constructor(
    private graph: SoundGraph,
    private scheduler: Scheduler = realScheduler,
    private createArrangement: ArrangementFactory = synth,
    seed = Date.now(),
    private currentTheme: MusicTheme = DEFAULT_MUSIC_THEME,
  ) {
    this.random = createRandom(seed);
  }

  get theme(): MusicTheme { return this.currentTheme; }

  /**
   * Plays another theme. While music plays, the old arrangement fades out
   * under the new one, which starts on the next bar with a fresh phrase.
   */
  setTheme(theme: MusicTheme): void {
    if (theme.id === this.currentTheme.id) return;
    this.currentTheme = theme;
    if (this.release !== null) {
      // Fading out at the end of a game: the next game starts with the new theme.
      this.scheduler.cancel(this.release);
      this.release = null;
      this.dispose();
      return;
    }
    if (!this.arrangement || !this.bus || this.current === 'silent') return;
    const context = this.graph.context;
    const old = { arrangement: this.arrangement, bus: this.bus, timer: null as unknown };
    old.bus.gain.cancelScheduledValues(context.currentTime);
    old.bus.gain.setTargetAtTime(0, context.currentTime, THEME_FADE_SECONDS / 3);
    old.timer = this.scheduler.later(() => {
      this.fading = this.fading.filter(entry => entry !== old);
      old.arrangement.dispose();
      old.bus.disconnect();
    }, (THEME_FADE_SECONDS * 2 + LOOKAHEAD_SECONDS) * 1000);
    this.fading.push(old);
    this.arrangement = null;
    this.bus = null;
    this.connectArrangement();
    this.plan = null;
    this.voicing = null;
    this.melodyNote = null;
    this.restartPhrase();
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

  /** A new arrangement of the current theme on its own bus, fading in. */
  private connectArrangement(): void {
    const context = this.graph.context;
    this.arrangement = this.createArrangement(context, this.random, this.currentTheme);
    this.bus = context.createGain();
    this.bus.gain.setValueAtTime(0, context.currentTime);
    this.arrangement.output.connect(this.bus);
    this.bus.connect(this.graph.duck);
    this.rampBus(1, FADE_IN_SECONDS);
  }

  private start(layer: AmbientLayer): void {
    const context = this.graph.context;
    this.connectArrangement();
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
    const theme = this.currentTheme;
    if (this.barInPhrase === 0 || !this.plan || this.plan.layer !== layer) {
      this.plan = planPhrase(layer, this.phraseIndex, this.random, this.plan, theme);
      this.phraseIndex += 1;
    }
    const composed = composeBar({
      plan: this.plan, barInPhrase: this.barInPhrase, entry: this.entry,
      voicing: this.voicing, melodyNote: this.melodyNote, random: this.random, theme,
    });
    this.voicing = composed.voicing;
    this.melodyNote = composed.melodyNote;
    this.arrangement?.scheduleBar({
      layer, index: this.barIndex, barInPhrase: this.barInPhrase, entry: this.entry,
      events: composed.events, chords: composed.chords, intensity: this.intensity,
    }, at);
    const { progression, arpeggio, ostinato, melody, fill } = this.plan;
    this.history.push({ at, layer, chords: composed.chords, phrase: `${progression}.${arpeggio}.${ostinato}.${melody ? 'm' : '-'}${fill ? 'f' : '-'}`, theme: theme.id });
    if (this.history.length > 64) this.history.shift();
    this.entry = false;
    this.barIndex += 1;
    this.barInPhrase = (this.barInPhrase + 1) % BARS_PER_PHRASE;
    this.nextBar = at + barSeconds(theme);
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
    for (const old of this.fading) { this.scheduler.cancel(old.timer); old.arrangement.dispose(); old.bus.disconnect(); }
    this.fading = [];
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
