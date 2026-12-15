// Original procedural score for the match music, MIT licensed.
//
// Pure functions only: what to play in each bar, as note events. The synth
// (music-conductor.ts) turns them into sound; recorded stems could replace it.
//
// One piece in D minor at 96 BPM, 4/4. The three layers are arrangements of
// that piece, not separate drones:
// - calm: sustained pads, a soft eighth-note arpeggio, whole-note bass and,
//   every other phrase, a sparse bell melody;
// - tension: darker pads, an eighth-note ostinato, a pulsing bass, a
//   heartbeat kick with toms, and a riser that opens the last bar of a phrase;
// - climax: a sixteenth-note ostinato, octave bass, full drums, brass stabs.
// A phrase is four bars. Each phrase draws its chord progression, arpeggio
// figure and ostinato from small sets with a seeded generator, so the music
// varies without repeating every few seconds, yet stays reproducible.
import type { AmbientLayer } from './match-audio';

export type MusicLayer = Exclude<AmbientLayer, 'silent'>;

export const TEMPO_BPM = 96;
export const BEATS_PER_BAR = 4;
export const STEPS_PER_BEAT = 4;
export const STEPS_PER_BAR = BEATS_PER_BAR * STEPS_PER_BEAT;
export const BARS_PER_PHRASE = 4;
export const BEAT_SECONDS = 60 / TEMPO_BPM;
export const STEP_SECONDS = BEAT_SECONDS / STEPS_PER_BEAT;
export const BAR_SECONDS = BEAT_SECONDS * BEATS_PER_BAR;

/** D natural minor, as pitch classes (C = 0). */
export const KEY_PITCH_CLASSES: ReadonlySet<number> = new Set([2, 4, 5, 7, 9, 10, 0]);
/**
 * The only notes outside the key, each owned by one borrowed chord: the A
 * major dominant's leading tone (C#) and the Phrygian bII's E flat (tension).
 */
export const BORROWED_TONES: Readonly<Record<string, number>> = { A: 1, Eb: 3 };

export const midiToFrequency = (midi: number) => 440 * 2 ** ((midi - 69) / 12);

export type Chord = { name: string; bass: number; tones: readonly number[] };

/** Chords as a bass note (MIDI, octave 2) and four chord tones (MIDI, around middle C). */
export const CHORDS: Record<string, Chord> = Object.fromEntries(([
  ['Dm', 38, [62, 65, 69, 74]],
  ['Dm7', 38, [62, 65, 69, 72]],
  ['Dm9', 38, [62, 64, 65, 69]],
  ['Bb', 46, [58, 62, 65, 70]],
  ['Bbmaj7', 46, [58, 62, 65, 69]],
  ['C', 36, [60, 64, 67, 72]],
  ['Cadd9', 36, [60, 62, 64, 67]],
  ['Eb', 39, [63, 67, 70, 75]],
  ['F', 41, [65, 69, 72, 77]],
  ['Fmaj7', 41, [64, 65, 69, 72]],
  ['Gm', 43, [67, 70, 74, 79]],
  ['Gm7', 43, [65, 67, 70, 74]],
  ['A', 45, [57, 61, 64, 69]],
  ['Asus4', 45, [57, 62, 64, 69]],
] as const).map(([name, bass, tones]) => [name, { name, bass, tones }]));

/** A phrase: four bars, each one chord or two (half a bar each). */
export type Progression = readonly (readonly string[])[];

export const PROGRESSIONS: Record<MusicLayer, readonly Progression[]> = {
  // i – VI – III – VII, then i – iv – VI – V (sus), then III – VII – i – VI.
  calm: [
    [['Dm9'], ['Bbmaj7'], ['Fmaj7'], ['Cadd9']],
    [['Dm7'], ['Gm7'], ['Bbmaj7'], ['Asus4', 'A']],
    [['Fmaj7'], ['Cadd9'], ['Dm7'], ['Bbmaj7']],
  ],
  // The tonic held, then a dominant that wants to resolve; the Phrygian bII darkens it.
  tension: [
    [['Dm'], ['Dm'], ['Bb'], ['A']],
    [['Dm'], ['Eb'], ['Dm'], ['A']],
    [['Gm'], ['Dm'], ['Bb'], ['Asus4', 'A']],
  ],
  // The epic i – VI – VII – V, and a rising iv – VI – VII – i.
  climax: [
    [['Dm'], ['Bb'], ['C'], ['A']],
    [['Dm'], ['Bb'], ['F'], ['C']],
    [['Gm'], ['Bb'], ['C'], ['Dm']],
  ],
};

/** Arpeggio figures: indexes into the chord voicing (4 = the lowest tone an octave up), null = rest. */
export const ARPEGGIOS: readonly (readonly (number | null)[])[] = [
  [0, 1, 2, 3, 4, 3, 2, 1],
  [0, 2, 1, 3, 2, 4, 3, 1],
  [0, null, 2, null, 4, null, 3, 1],
];

/** Ostinato figures over the chord tones (root, third, fifth, octave), one entry per step played. */
export const OSTINATI: Record<'tension' | 'climax', readonly (readonly number[])[]> = {
  tension: [
    [0, 0, 2, 0, 3, 0, 2, 1],
    [0, 2, 0, 3, 0, 2, 1, 2],
  ],
  climax: [
    [0, 1, 2, 1, 0, 1, 2, 3, 0, 1, 2, 1, 3, 2, 1, 2],
    [0, 2, 3, 2, 0, 2, 3, 2, 1, 2, 3, 2, 1, 2, 3, 3],
  ],
};

export type PhrasePlan = {
  layer: MusicLayer;
  progression: number;
  arpeggio: number;
  ostinato: number;
  /** Calm only: a bell melody over the phrase. */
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
export function planPhrase(layer: MusicLayer, index: number, random: () => number, previous: PhrasePlan | null): PhrasePlan {
  const sameLayer = previous?.layer === layer;
  const progression = sameLayer ? pick(random, PROGRESSIONS[layer].length, previous.progression) : 0;
  return {
    layer,
    progression,
    arpeggio: pick(random, ARPEGGIOS.length, sameLayer ? previous.arpeggio : undefined),
    ostinato: layer === 'calm' ? 0 : pick(random, OSTINATI[layer].length),
    melody: layer === 'calm' && index % 2 === 1,
    fill: layer !== 'calm' && (index % 2 === 1 || random() < 0.3),
    syncopated: layer === 'climax' && random() < 0.6,
  };
}

/**
 * The chord tones placed in the pad range (C3–C5), each voice moving as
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
    for (let shift = -24; shift <= 24; shift += 12) {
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
};

export type ComposedBar = { events: NoteEvent[]; voicing: number[]; melodyNote: number | null; chords: string[] };

const SCALE = [62, 64, 65, 67, 69, 70, 72, 74, 76, 77, 79, 81, 82, 84];

/** The chord tones of `chord` in the bass register, root first. */
const chordTonesFrom = (root: number, chord: Chord) => {
  const classes = chord.tones.map(tone => ((tone % 12) + 12) % 12);
  const third = classes.find(value => [3, 4].includes((value - (root % 12) + 12) % 12)) ?? (root + 5) % 12;
  const fifth = classes.find(value => (value - (root % 12) + 12) % 12 === 7) ?? (root + 7) % 12;
  const above = (pitchClass: number) => root + ((pitchClass - (root % 12) + 12) % 12);
  return [root, above(third), above(fifth), root + 12];
};

/** Everything one bar plays. Pure: the same input gives the same bar. */
export function composeBar(input: BarInput): ComposedBar {
  const { plan, barInPhrase, entry, random } = input;
  const layer = plan.layer;
  const bar = PROGRESSIONS[layer][plan.progression][barInPhrase];
  const segment = STEPS_PER_BAR / bar.length;
  const events: NoteEvent[] = [];
  const add = (instrument: Instrument, step: number, steps: number, notes: number[], velocity: number) =>
    events.push({ instrument, step, steps, notes, velocity: Math.min(1, Math.max(0, velocity)) });
  // Gentle humanising: a few percent of velocity, never timing on the grid.
  const human = (velocity: number) => velocity * (0.94 + random() * 0.08);
  const lastBar = barInPhrase === BARS_PER_PHRASE - 1;
  let voicing = input.voicing;
  let melodyNote = input.melodyNote;

  bar.forEach((name, part) => {
    const chord = CHORDS[name];
    const start = part * segment;
    voicing = voiceChord(chord, voicing);
    const tones = chordTonesFrom(layer === 'calm' ? chord.bass : chord.bass + 12, chord);
    add('pad', start, segment, voicing, layer === 'calm' ? 0.8 : layer === 'tension' ? 0.6 : 0.55);

    if (layer === 'calm') {
      add('bass', start, segment, [chord.bass], 0.7);
      const figure = ARPEGGIOS[plan.arpeggio];
      const arpTones = [...voicing.map(tone => tone + 12), voicing[0] + 24];
      for (let step = start; step < start + segment; step += 2) {
        const index = figure[(step / 2) % figure.length];
        if (index === null) continue;
        add('arp', step, 2, [arpTones[index]], human(step % 8 === 0 ? 0.75 : 0.5));
      }
    } else {
      const ostinato = OSTINATI[layer][plan.ostinato];
      const stride = layer === 'climax' ? 1 : 2;
      for (let step = start; step < start + segment; step += stride) {
        add('pulse', step, stride, [tones[ostinato[(step / stride) % ostinato.length]]], human(step % 4 === 0 ? 0.85 : 0.6));
      }
      for (let step = start; step < start + segment; step += 2) {
        const octave = layer === 'climax' && step % 8 === 4 ? 12 : 0;
        add('bass', step, 2, [chord.bass + octave], human(step % 8 === 0 ? 0.9 : 0.65));
      }
      if (layer === 'climax') {
        add('brass', start, 3, voicing.slice(1), 0.9);
        if (plan.syncopated && segment === STEPS_PER_BAR) add('brass', 6, 2, voicing.slice(1), 0.7);
      }
    }
  });

  if (layer === 'calm' && plan.melody && !lastBar) {
    // A slow line on chord tones and their neighbours: half, quarter, quarter.
    const chord = CHORDS[bar[0]];
    const chordClasses = new Set(chord.tones.map(tone => tone % 12));
    const rhythm: Array<[number, number]> = barInPhrase === 2 ? [[0, 12]] : [[0, 8], [8, 4], [12, 4]];
    for (const [step, steps] of rhythm) {
      const strong = step === 0;
      const candidates = SCALE.filter(note => note >= 72 && note <= 84 && (!strong || chordClasses.has(note % 12)));
      const target = melodyNote ?? 77;
      const near = candidates.filter(note => Math.abs(note - target) <= (strong ? 5 : 2) && note !== target);
      const choices = near.length ? near : candidates;
      melodyNote = choices[Math.floor(random() * choices.length)];
      add('lead', step, steps, [melodyNote], strong ? 0.75 : 0.55);
    }
  }

  if (layer === 'tension') {
    // A heartbeat: lub-dub on beats 1 and 3.
    for (const [step, velocity] of [[0, 0.9], [2, 0.55], [8, 0.8], [10, 0.5]] as const) add('kick', step, 2, [], human(velocity));
    if (lastBar && plan.fill) for (const [step, note] of [[12, 45], [13, 43], [14, 41], [15, 38]] as const) add('tom', step, 1, [note], human(0.6 + step * 0.02));
    else add('tom', 14, 2, [41], human(0.45));
    if (lastBar) add('riser', 0, STEPS_PER_BAR, [], 0.7);
  }

  if (layer === 'climax') {
    for (const step of [0, 4, 8, 12]) add('kick', step, 2, [], human(step === 0 ? 1 : 0.85));
    if (lastBar && plan.fill) {
      add('snare', 4, 2, [], human(0.85));
      for (let step = 8; step < STEPS_PER_BAR; step += 1) add('snare', step, 1, [], 0.45 + (step - 8) * 0.065);
    } else {
      add('snare', 4, 2, [], human(0.9));
      add('snare', 12, 2, [], human(0.9));
      for (let step = 0; step < STEPS_PER_BAR; step += 2) add('hat', step, 1, [], human(step % 4 === 2 ? 0.7 : 0.4));
    }
  }

  if (entry && layer !== 'calm') add('crash', 0, STEPS_PER_BAR, [], layer === 'climax' ? 0.9 : 0.5);

  events.sort((a, b) => a.step - b.step);
  return { events, voicing: voicing ?? [], melodyNote, chords: [...bar] };
}
