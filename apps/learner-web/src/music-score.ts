// Original procedural score for the match music, MIT licensed.
//
// Pure functions only: what to play in each bar, as note events. The synth
// (music-conductor.ts) turns them into sound; recorded stems could replace it.
//
// The piece comes from a theme (music-themes.ts): its mode, tempo, metre,
// progressions, figures and drum patterns. The three layers are
// arrangements of the theme, not separate drones:
// - calm: sustained pads, an arpeggio, a held bass and, on some phrases, a
//   sparse melody;
// - tension: darker pads, an ostinato, a pulsing bass, drums, a riser that
//   opens the last bar of a phrase;
// - climax: a faster ostinato, octave bass, full drums, brass.
// A phrase is four bars. Each phrase draws its chord progression, arpeggio
// figure and ostinato from small sets with a seeded generator, so the music
// varies without repeating every few seconds, yet stays reproducible.
import type { AmbientLayer } from './match-audio';
import { CHORD_QUALITIES, DEFAULT_MUSIC_THEME, type ChordSpec, type DrumHit, type MusicTheme } from './music-themes';

export type MusicLayer = Exclude<AmbientLayer, 'silent'>;

export const STEPS_PER_BEAT = 4;
export const BARS_PER_PHRASE = 4;

/** Seconds per sixteenth-note step, per beat and per bar of a theme. */
export const stepSeconds = (theme: MusicTheme = DEFAULT_MUSIC_THEME) => 60 / theme.tempo / STEPS_PER_BEAT;
export const barSeconds = (theme: MusicTheme = DEFAULT_MUSIC_THEME) => stepSeconds(theme) * theme.stepsPerBar;

/** The default theme's clock (Arena: 96 BPM in 4/4). */
export const TEMPO_BPM = DEFAULT_MUSIC_THEME.tempo;
export const STEPS_PER_BAR = DEFAULT_MUSIC_THEME.stepsPerBar;
export const BEAT_SECONDS = 60 / TEMPO_BPM;
export const STEP_SECONDS = stepSeconds();
export const BAR_SECONDS = barSeconds();

export const midiToFrequency = (midi: number) => 440 * 2 ** ((midi - 69) / 12);

const pitchClass = (midi: number) => ((midi % 12) + 12) % 12;
const NOTE_NAMES = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B'];

/** The pitch classes of a theme's mode. */
export const scaleOf = (theme: MusicTheme): ReadonlySet<number> => new Set(theme.mode.map(step => pitchClass(theme.tonic + step)));

export type Chord = { name: string; bass: number; tones: readonly number[] };

const chordCache = new WeakMap<MusicTheme, Map<string, Chord>>();
/** A chord of a theme: a bass note (MIDI, octave 2) and four chord tones (around middle C). */
export function chordOf(theme: MusicTheme, spec: ChordSpec): Chord {
  let cache = chordCache.get(theme);
  if (!cache) { cache = new Map(); chordCache.set(theme, cache); }
  let chord = cache.get(spec);
  if (!chord) {
    const [rootText, quality = 'M'] = spec.split(':');
    const intervals = CHORD_QUALITIES[quality];
    const root = pitchClass(theme.tonic + Number(rootText));
    if (!intervals || !Number.isFinite(Number(rootText))) throw new Error(`Unknown chord ${spec} in ${theme.id}`);
    chord = { name: `${NOTE_NAMES[root]}${quality === 'M' ? '' : quality}`, bass: 36 + root, tones: intervals.map(step => 60 + root + step) };
    cache.set(spec, chord);
  }
  return chord;
}

export type PhrasePlan = {
  layer: MusicLayer;
  progression: number;
  arpeggio: number;
  ostinato: number;
  /** A melody over the phrase. */
  melody: boolean;
  /** A drum or tom fill in the last bar. */
  fill: boolean;
  /** Brass stab on the "and" of beat 2, climax only. */
  syncopated: boolean;
};

/** A small seeded generator (mulberry32): the same seed, the same music. */
export function createRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

const pick = (random: () => number, count: number, avoid?: number) => {
  if (count <= 1) return 0;
  const choice = Math.floor(random() * (avoid === undefined ? count : count - 1));
  return avoid !== undefined && choice >= avoid ? choice + 1 : choice;
};

/**
 * The next phrase. The progression never repeats twice in a row within one
 * layer, and the first phrase of a layer starts on its home progression.
 */
export function planPhrase(layer: MusicLayer, index: number, random: () => number, previous: PhrasePlan | null, theme: MusicTheme = DEFAULT_MUSIC_THEME): PhrasePlan {
  const sameLayer = previous?.layer === layer;
  const progression = sameLayer ? pick(random, theme.progressions[layer].length, previous.progression) : 0;
  const arrangement = theme.layers[layer];
  return {
    layer,
    progression,
    arpeggio: pick(random, theme.arpeggios.length, sameLayer && previous.arpeggio < theme.arpeggios.length ? previous.arpeggio : undefined),
    ostinato: layer === 'calm' ? 0 : pick(random, theme.ostinati[layer].length),
    melody: Boolean(arrangement.melody) && (theme.melody.every === 1 || index % 2 === 1),
    fill: Boolean(arrangement.fill) && (index % 2 === 1 || random() < 0.3),
    syncopated: arrangement.brass === 'stabs' && random() < 0.6,
  };
}

/**
 * The chord tones placed in the pad range (E3–D5), each voice moving as
 * little as possible from the previous chord: smooth voice leading.
 */
export function voiceChord(chord: Chord, previous: readonly number[] | null): number[] {
  const low = 52;
  const high = 74;
  const candidates: number[][] = [];
  // Every inversion of the four tones, in every octave that fits the range.
  const base = [...chord.tones].sort((a, b) => a - b);
  for (let inversion = 0; inversion < base.length; inversion += 1) {
    const rotated = base.map((tone, index) => (index < inversion ? tone + 12 : tone)).sort((a, b) => a - b);
    for (let shift = -36; shift <= 24; shift += 12) {
      const voicing = rotated.map(tone => tone + shift);
      if (voicing[0] >= low && voicing[voicing.length - 1] <= high) candidates.push(voicing);
    }
  }
  if (!candidates.length) return base;
  if (!previous || previous.length !== base.length) {
    // Without a previous chord, the voicing centred on A3–A4.
    return candidates.reduce((best, voicing) => Math.abs(voicing[1] - 62) < Math.abs(best[1] - 62) ? voicing : best);
  }
  const distance = (voicing: number[]) => voicing.reduce((total, tone, index) => total + Math.abs(tone - previous[index]), 0);
  return candidates.reduce((best, voicing) => distance(voicing) < distance(best) ? voicing : best);
}

export type Instrument = 'pad' | 'arp' | 'bass' | 'pulse' | 'kick' | 'tom' | 'snare' | 'hat' | 'crash' | 'brass' | 'lead' | 'riser';

/** One note: `step` from the bar start, `steps` long, MIDI pitches (none for drums), velocity 0–1. */
export type NoteEvent = { instrument: Instrument; step: number; steps: number; notes: number[]; velocity: number };

export type BarInput = {
  plan: PhrasePlan;
  /** 0–3 within the phrase. */
  barInPhrase: number;
  /** First bar of a layer just entered: a crash marks the change. */
  entry: boolean;
  /** The previous pad voicing, for voice leading. */
  voicing: number[] | null;
  /** The previous melody note, so the line moves by steps. */
  melodyNote: number | null;
  random: () => number;
  theme?: MusicTheme;
};

export type ComposedBar = { events: NoteEvent[]; voicing: number[]; melodyNote: number | null; chords: string[] };

/** The chord tones of `chord` in the bass register, root first: root, third, fifth, octave. */
const chordTonesFrom = (root: number, chord: Chord) => {
  const intervals = new Set(chord.tones.map(tone => pitchClass(tone - chord.bass)));
  const third = [3, 4, 2, 5, 7].find(step => intervals.has(step)) ?? 7;
  const fifth = [7, 6, 8, 9, 10].find(step => intervals.has(step)) ?? third;
  return [root, root + third, root + fifth, root + 12];
};

const melodyScales = new WeakMap<MusicTheme, number[]>();
/** The notes a theme's melody may use, in its register. */
function melodyScale(theme: MusicTheme): number[] {
  let notes = melodyScales.get(theme);
  if (!notes) {
    const degrees = theme.melody.degrees ?? theme.mode.map((_, index) => index);
    const classes = new Set(degrees.map(degree => pitchClass(theme.tonic + theme.mode[degree])));
    const [low, high] = theme.melody.register;
    notes = [];
    for (let note = low; note <= high; note += 1) if (classes.has(pitchClass(note))) notes.push(note);
    melodyScales.set(theme, notes);
  }
  return notes;
}

/** Everything one bar plays. Pure: the same input gives the same bar. */
export function composeBar(input: BarInput): ComposedBar {
  const { plan, barInPhrase, entry, random } = input;
  const theme = input.theme ?? DEFAULT_MUSIC_THEME;
  const layer = plan.layer;
  const arrangement = theme.layers[layer];
  const steps = theme.stepsPerBar;
  const progressions = theme.progressions[layer];
  const bar = progressions[plan.progression % progressions.length][barInPhrase];
  const segment = steps / bar.length;
  const events: NoteEvent[] = [];
  const add = (instrument: NoteEvent['instrument'], step: number, length: number, notes: number[], velocity: number) =>
    events.push({ instrument, step, steps: Math.min(length, steps - step), notes, velocity: Math.min(1, Math.max(0, velocity)) });
  // Gentle humanising: a few percent of velocity, never timing on the grid.
  const human = (velocity: number) => velocity * (0.94 + random() * 0.08);
  const lastBar = barInPhrase === BARS_PER_PHRASE - 1;
  let voicing = input.voicing;
  let melodyNote = input.melodyNote;

  bar.forEach((spec, part) => {
    const chord = chordOf(theme, spec);
    const start = Math.round(part * segment);
    const end = Math.round((part + 1) * segment);
    voicing = voiceChord(chord, voicing);
    const tones = chordTonesFrom(layer === 'calm' ? chord.bass : chord.bass + 12, chord);
    add('pad', start, end - start, voicing, arrangement.pad);

    if (arrangement.arp) {
      const figure = theme.arpeggios[plan.arpeggio % theme.arpeggios.length];
      const stride = theme.arpStride;
      const arpTones = [...voicing.map(tone => tone + 12), voicing[0] + 24];
      for (let step = start; step < end; step += stride) {
        const index = figure[Math.floor(step / stride) % figure.length];
        if (index === null) continue;
        add('arp', step, stride, [arpTones[index]], human(step % (stride * 4) === 0 ? 0.75 : 0.5));
      }
    }
    if (arrangement.pulse && layer !== 'calm') {
      const ostinati = theme.ostinati[layer];
      const ostinato = ostinati[plan.ostinato % ostinati.length];
      const stride = arrangement.pulse;
      for (let step = start; step < end; step += stride) {
        add('pulse', step, stride, [tones[ostinato[Math.floor(step / stride) % ostinato.length]]], human(step % 4 === 0 ? 0.85 : 0.6));
      }
    }
    if (arrangement.bass === 'held') add('bass', start, end - start, [chord.bass], 0.7);
    else {
      const stride = arrangement.bass;
      for (let step = start, hit = 0; step < end; step += stride, hit += 1) {
        const up = arrangement.bassOctave === 'backbeat' ? step % 8 === 4 : arrangement.bassOctave === 'alternate' && hit % 2 === 1;
        add('bass', step, stride, [chord.bass + (up ? 12 : 0)], human(step % 8 === 0 ? 0.9 : 0.65));
      }
    }
    if (arrangement.brass === 'stabs') {
      add('brass', start, 3, voicing.slice(1), 0.9);
      if (plan.syncopated && bar.length === 1) add('brass', 6, 2, voicing.slice(1), 0.7);
    } else if (arrangement.brass === 'swell') add('brass', start, end - start, voicing.slice(1), 0.7);
  });

  if (arrangement.melody && plan.melody && !lastBar) {
    // A line on chord tones (strong beats) and their neighbours.
    const chord = chordOf(theme, bar[0]);
    const chordClasses = new Set(chord.tones.map(pitchClass));
    const rhythm = barInPhrase === 2 ? theme.melody.long : theme.melody.rhythm;
    const scale = melodyScale(theme);
    const [low, high] = theme.melody.register;
    for (const [step, length] of rhythm) {
      const strong = step === 0;
      const onChord = scale.filter(note => chordClasses.has(pitchClass(note)));
      const candidates = strong && onChord.length ? onChord : scale;
      const target = melodyNote !== null && melodyNote >= low && melodyNote <= high ? melodyNote : candidates[Math.floor(candidates.length / 2)];
      const near = candidates.filter(note => Math.abs(note - target) <= (strong ? 5 : 2) && note !== target);
      const choices = near.length ? near : candidates;
      melodyNote = choices[Math.floor(random() * choices.length)];
      add('lead', step, length, [melodyNote], strong ? 0.75 : 0.55);
    }
  }

  const kit = arrangement.drums ?? {};
  const fill = lastBar && plan.fill ? arrangement.fill : undefined;
  const play = (instrument: 'kick' | 'snare' | 'hat' | 'tom', hits: readonly DrumHit[] | undefined, keep: (step: number) => boolean = () => true) => {
    for (const [step, velocity, note] of hits ?? []) if (step < steps && keep(step)) add(instrument, step, instrument === 'tom' ? 1 : 2, note === undefined ? [] : [note], human(velocity));
  };
  play('kick', kit.kick);
  if (fill === 'snare') {
    // The first half as usual, then a snare roll that grows into the downbeat.
    const half = Math.floor(steps / 2);
    play('snare', kit.snare, step => step < half);
    play('tom', kit.tom, step => step < half);
    for (let step = half; step < steps; step += 1) add('snare', step, 1, [], 0.45 + (step - half) * (0.52 / half));
  } else {
    play('snare', kit.snare);
    play('hat', kit.hat);
    if (fill === 'toms') {
      // A tom run down the last four steps.
      play('tom', kit.tom, step => step < steps - 4);
      const toms = theme.fillToms ?? [45, 43, 41, 38];
      toms.forEach((note, index) => add('tom', steps - 4 + index, 1, [note], human(0.84 + index * 0.02)));
    } else play('tom', kit.tom);
  }
  if (arrangement.riser && lastBar) add('riser', 0, steps, [], 0.7);
  if (entry && layer !== 'calm') add('crash', 0, steps, [], layer === 'climax' ? 0.9 : 0.5);

  events.sort((a, b) => a.step - b.step);
  return { events, voicing: voicing ?? [], melodyNote, chords: bar.map(spec => chordOf(theme, spec).name) };
}
