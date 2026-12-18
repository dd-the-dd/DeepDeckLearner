// Original procedural match music themes, MIT licensed. No samples, no
// borrowed melodies: each theme is a set of numbers (mode, tempo, metre,
// chord progressions, figures, drum patterns and synth timbres) that the
// score (music-score.ts) and the synth (music-conductor.ts) read. They evoke
// the planes of the multiverse in general terms (forests, foundries,
// savannas, crypts…), never a piece of official music.
import type { Instrument, MusicLayer } from './music-score';

export type MusicThemeId = 'arena' | 'sylvan' | 'artifice' | 'savanna' | 'crypt' | 'dragonfire' | 'tides' | 'goblin' | 'celestial';

/**
 * A chord as `root:quality`: the root in semitones above the theme's tonic
 * (0–11) and a quality from CHORD_QUALITIES, e.g. `8:maj7` is the major
 * seventh chord on the minor sixth degree.
 */
export type ChordSpec = string;
/** A phrase: four bars, each one chord or two (half a bar each). */
export type Progression = readonly (readonly ChordSpec[])[];

/** Four intervals above the root; a pad voices every chord with four notes. */
export const CHORD_QUALITIES: Readonly<Record<string, readonly number[]>> = {
  M: [0, 4, 7, 12], m: [0, 3, 7, 12], 7: [0, 4, 7, 10], m7: [0, 3, 7, 10], maj7: [0, 4, 7, 11],
  m9: [0, 2, 3, 7], add9: [0, 2, 4, 7], sus2: [0, 2, 7, 12], sus4: [0, 5, 7, 12],
  dim: [0, 3, 6, 12], dim7: [0, 3, 6, 9], 5: [0, 7, 12, 19], mb6: [0, 3, 7, 8],
};

/** One drum hit: step in the bar, velocity, and a pitch (MIDI) for the toms. */
export type DrumHit = readonly [step: number, velocity: number, note?: number];
export type DrumKit = Partial<Record<'kick' | 'snare' | 'hat' | 'tom', readonly DrumHit[]>>;

/** What one layer of a theme plays. */
export type LayerArrangement = {
  /** Pad velocity (the pad always plays). */
  pad: number;
  /** The arpeggio figure, every `arpStride` steps. */
  arp?: boolean;
  /** Bass: one note per chord ('held'), or a note every N steps. */
  bass: 'held' | number;
  /** 'backbeat': the bass jumps an octave on beats 2 and 4; 'alternate': every other note (oom-pah). */
  bassOctave?: 'backbeat' | 'alternate';
  /** The ostinato, one note every N steps. */
  pulse?: number;
  /** Brass: short stabs on each chord, or a held swell. */
  brass?: 'stabs' | 'swell';
  /** A melody may play over the phrase (see `melody.every`). */
  melody?: boolean;
  drums?: DrumKit;
  /** The last bar of some phrases: a tom run, or a snare roll. */
  fill?: 'toms' | 'snare';
  /** A noise sweep through the last bar of a phrase. */
  riser?: boolean;
};

type Wave = OscillatorType;
/** How each instrument of the synth sounds in this theme. */
export type ThemeSound = {
  /** `choir`: the pad goes through two vowel formants with a slow vibrato. */
  pad: { wave: Wave; detune: number; cutoff: Record<MusicLayer, number>; choir?: boolean };
  /** `decay`: release in seconds; `hold`: the share of the note held before it. */
  arp: { wave: Wave; cutoff: number; decay: number; hold: number };
  /** `bell`: frequency modulation at this ratio (inharmonic for bells); `vibrato` in cents. */
  lead: { wave: Wave; cutoff: number; attack: number; release: number; vibrato: number; bell?: number };
  bass: { wave: Wave; cutoff: number };
  /** Ostinato lowpass base cutoff for [tension, climax], and its resonance. */
  pulse: { wave: Wave; cutoff: readonly [number, number]; q: number };
  brass: { wave: Wave; peak: number; attack: number };
  kick: { from: number; to: number; decay: number };
  tom: { decay: number };
  snare: { band: number; decay: number };
  hat: { band: number; decay: number };
  /** The echo: delay in steps, feedback, wet level and its lowpass. */
  echo: { steps: number; feedback: number; wet: number; tone: number };
  /** Level multipliers per instrument (1 when absent). */
  levels?: Partial<Record<Instrument, number>>;
};

export type MusicTheme = {
  id: MusicThemeId;
  name: string;
  /** What the theme evokes, for the sound menu. */
  evokes: string;
  tempo: number;
  /** Sixteenth-note steps per bar: 16 is 4/4, 12 is 3/4, 14 is 7/8. */
  stepsPerBar: number;
  /** Offbeat eighths come late by this share of a step (0 = straight). */
  swing: number;
  /** Pitch class of the tonic (C = 0). */
  tonic: number;
  /** The mode, as seven intervals above the tonic. */
  mode: readonly number[];
  progressions: Record<MusicLayer, readonly Progression[]>;
  /** Indexes into the pad voicing (4 = the lowest tone an octave up), null = rest. */
  arpeggios: readonly (readonly (number | null)[])[];
  arpStride: number;
  /** Ostinato figures over the chord tones (root, third, fifth, octave). */
  ostinati: Record<'tension' | 'climax', readonly (readonly number[])[]>;
  melody: {
    /** 1: every phrase of a melodic layer; 2: every other phrase. */
    every: 1 | 2;
    register: readonly [number, number];
    /** [step, steps] of each note, and the slower rhythm of the third bar. */
    rhythm: readonly (readonly [number, number])[];
    long: readonly (readonly [number, number])[];
    /** The mode degrees the melody uses (0–6), all when absent: e.g. a pentatonic. */
    degrees?: readonly number[];
  };
  layers: Record<MusicLayer, LayerArrangement>;
  /** The tom run of a fill, high to low. */
  fillToms?: readonly number[];
  sound: ThemeSound;
};

const AEOLIAN = [0, 2, 3, 5, 7, 8, 10];
const DORIAN = [0, 2, 3, 5, 7, 9, 10];
const PHRYGIAN = [0, 1, 3, 5, 7, 8, 10];
const LYDIAN = [0, 2, 4, 6, 7, 9, 11];
const MIXOLYDIAN = [0, 2, 4, 5, 7, 9, 10];
const IONIAN = [0, 2, 4, 5, 7, 9, 11];

/** Hits every `every` steps across a bar, accented on the beat. */
const steady = (steps: number, every: number, offbeat: number, onbeat: number, from = 0): DrumHit[] =>
  Array.from({ length: Math.ceil((steps - from) / every) }, (_, index) => {
    const step = from + index * every;
    return [step, step % 4 === 0 ? onbeat : offbeat] as const;
  });

/** The original piece: D minor at 96 BPM, a cinematic arena. */
const ARENA: MusicTheme = {
  id: 'arena', name: 'Arena', evokes: 'Cinematic strings and brass, the default',
  tempo: 96, stepsPerBar: 16, swing: 0, tonic: 2, mode: AEOLIAN,
  progressions: {
    // i – VI – III – VII, then i – iv – VI – V (sus), then III – VII – i – VI.
    calm: [
      [['0:m9'], ['8:maj7'], ['3:maj7'], ['10:add9']],
      [['0:m7'], ['5:m7'], ['8:maj7'], ['7:sus4', '7:M']],
      [['3:maj7'], ['10:add9'], ['0:m7'], ['8:maj7']],
    ],
    // The tonic held, then a dominant that wants to resolve; the Phrygian bII darkens it.
    tension: [
      [['0:m'], ['0:m'], ['8:M'], ['7:M']],
      [['0:m'], ['1:M'], ['0:m'], ['7:M']],
      [['5:m'], ['0:m'], ['8:M'], ['7:sus4', '7:M']],
    ],
    // The epic i – VI – VII – V, and a rising iv – VI – VII – i.
    climax: [
      [['0:m'], ['8:M'], ['10:M'], ['7:M']],
      [['0:m'], ['8:M'], ['3:M'], ['10:M']],
      [['5:m'], ['8:M'], ['10:M'], ['0:m']],
    ],
  },
  arpeggios: [[0, 1, 2, 3, 4, 3, 2, 1], [0, 2, 1, 3, 2, 4, 3, 1], [0, null, 2, null, 4, null, 3, 1]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 0, 2, 0, 3, 0, 2, 1], [0, 2, 0, 3, 0, 2, 1, 2]],
    climax: [
      [0, 1, 2, 1, 0, 1, 2, 3, 0, 1, 2, 1, 3, 2, 1, 2],
      [0, 2, 3, 2, 0, 2, 3, 2, 1, 2, 3, 2, 1, 2, 3, 3],
    ],
  },
  melody: { every: 2, register: [72, 84], rhythm: [[0, 8], [8, 4], [12, 4]], long: [[0, 12]] },
  layers: {
    calm: { pad: 0.8, arp: true, bass: 'held', melody: true },
    tension: {
      pad: 0.6, bass: 2, pulse: 2, riser: true, fill: 'toms',
      // A heartbeat: lub-dub on beats 1 and 3.
      drums: { kick: [[0, 0.9], [2, 0.55], [8, 0.8], [10, 0.5]], tom: [[14, 0.45, 41]] },
    },
    climax: {
      pad: 0.55, bass: 2, bassOctave: 'backbeat', pulse: 1, brass: 'stabs', fill: 'snare',
      drums: { kick: [[0, 1], [4, 0.85], [8, 0.85], [12, 0.85]], snare: [[4, 0.9], [12, 0.9]], hat: steady(16, 2, 0.7, 0.4) },
    },
  },
  sound: {
    pad: { wave: 'sawtooth', detune: 7, cutoff: { calm: 1400, tension: 700, climax: 2400 } },
    arp: { wave: 'triangle', cutoff: 3200, decay: 0.35, hold: 0.5 },
    lead: { wave: 'sine', cutoff: 8000, attack: 0.03, release: 0.6, vibrato: 0 },
    bass: { wave: 'sawtooth', cutoff: 420 },
    pulse: { wave: 'sawtooth', cutoff: [520, 1600], q: 4 },
    brass: { wave: 'sawtooth', peak: 3400, attack: 0.012 },
    kick: { from: 150, to: 52, decay: 0.32 }, tom: { decay: 0.4 },
    snare: { band: 1900, decay: 0.16 }, hat: { band: 7500, decay: 0.06 },
    echo: { steps: 3, feedback: 0.32, wet: 0.45, tone: 2400 },
  },
};

/** Elves and forests: E Dorian in 3/4, harp, flute and plucked strings. */
const SYLVAN: MusicTheme = {
  id: 'sylvan', name: 'Sylvan Grove', evokes: 'Elves and forests: harp, flute, plucked strings in 3/4',
  tempo: 84, stepsPerBar: 12, swing: 0, tonic: 4, mode: DORIAN,
  progressions: {
    // Dorian's bright IV (A major in E) is the colour of the forest.
    calm: [
      [['0:m9'], ['5:add9'], ['3:maj7'], ['10:add9']],
      [['0:m7'], ['10:M'], ['5:M'], ['7:m7']],
      [['3:maj7'], ['5:M'], ['0:m9'], ['10:sus2']],
    ],
    tension: [
      [['0:m'], ['0:m'], ['10:M'], ['7:sus4', '7:m']],
      [['0:m'], ['5:M'], ['0:m'], ['10:M']],
      [['8:M'], ['10:M'], ['0:m'], ['0:sus2']],
    ],
    climax: [
      [['0:m'], ['10:M'], ['5:M'], ['0:m']],
      [['3:M'], ['10:M'], ['5:M'], ['7:m']],
      [['0:m'], ['3:M'], ['10:M'], ['5:M']],
    ],
  },
  arpeggios: [[0, 2, 4, 3, 2, 1], [0, 1, 2, 4, 2, 1], [0, 2, 3, 4, 3, 2]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 2, 3, 2, 1, 2], [0, 1, 2, 3, 2, 1]],
    climax: [[0, 1, 2, 3, 2, 1, 0, 1, 2, 3, 2, 1], [0, 2, 3, 2, 0, 2, 1, 2, 3, 2, 1, 2]],
  },
  melody: { every: 2, register: [76, 88], rhythm: [[0, 6], [6, 3], [9, 3]], long: [[0, 9]] },
  layers: {
    calm: { pad: 0.7, arp: true, bass: 'held', melody: true },
    tension: {
      pad: 0.6, arp: true, bass: 4, pulse: 2, fill: 'toms',
      // A frame drum on the downbeat and a soft shaker.
      drums: { tom: [[0, 0.55, 45], [6, 0.3, 50], [8, 0.35, 50]], hat: [[3, 0.22], [9, 0.22]] },
    },
    climax: {
      pad: 0.6, bass: 2, bassOctave: 'alternate', pulse: 1, brass: 'swell', fill: 'toms',
      drums: { kick: [[0, 0.85], [6, 0.55]], tom: [[4, 0.5, 48], [8, 0.55, 45], [10, 0.4, 43]], hat: steady(12, 2, 0.3, 0.2) },
    },
  },
  fillToms: [52, 50, 47, 45],
  sound: {
    pad: { wave: 'sawtooth', detune: 5, cutoff: { calm: 900, tension: 750, climax: 1600 } },
    arp: { wave: 'triangle', cutoff: 4000, decay: 0.9, hold: 0.05 },
    lead: { wave: 'triangle', cutoff: 2600, attack: 0.09, release: 0.45, vibrato: 12 },
    bass: { wave: 'triangle', cutoff: 520 },
    pulse: { wave: 'triangle', cutoff: [1300, 2400], q: 1 },
    brass: { wave: 'sawtooth', peak: 1500, attack: 0.25 },
    kick: { from: 110, to: 50, decay: 0.4 }, tom: { decay: 0.5 },
    snare: { band: 1200, decay: 0.12 }, hat: { band: 6000, decay: 0.08 },
    echo: { steps: 3, feedback: 0.4, wet: 0.5, tone: 3000 },
    levels: { arp: 1.1, lead: 0.9 },
  },
};

/** Artifacts and constructs: C minor, sixteenth-note arpeggios, beeps and a metronome. */
const ARTIFICE: MusicTheme = {
  id: 'artifice', name: 'Artifice Foundry', evokes: 'Artifacts and constructs: mechanical arpeggios, beeps, a metronome',
  tempo: 112, stepsPerBar: 16, swing: 0, tonic: 0, mode: AEOLIAN,
  progressions: {
    calm: [
      [['0:sus2'], ['8:maj7'], ['3:sus2'], ['10:sus2']],
      [['0:m7'], ['5:m7'], ['0:m7'], ['7:sus4', '7:m']],
      [['8:maj7'], ['10:sus2'], ['0:sus2'], ['0:m7']],
    ],
    tension: [
      [['0:5'], ['0:5'], ['8:5'], ['10:5']],
      [['0:m'], ['1:M'], ['0:m'], ['10:M']],
      [['5:m'], ['0:m'], ['8:M'], ['7:sus4', '7:M']],
    ],
    climax: [
      [['0:m'], ['8:M'], ['10:M'], ['0:m']],
      [['0:5'], ['3:5'], ['8:5'], ['10:5']],
      [['5:m'], ['8:M'], ['10:M'], ['7:M']],
    ],
  },
  arpeggios: [[0, 2, 4, 2, 1, 3, 4, 3], [0, 4, 0, 3, 0, 2, 0, 1], [0, 1, 2, null, 4, null, 2, 1]],
  arpStride: 1,
  ostinati: {
    tension: [[0, 0, 3, 0, 0, 2, 0, 1], [0, 3, 0, 2, 0, 3, 1, 2]],
    climax: [
      [0, 0, 2, 0, 3, 0, 2, 0, 0, 0, 2, 0, 3, 2, 1, 2],
      [0, 3, 2, 3, 0, 3, 2, 3, 1, 3, 2, 3, 1, 3, 2, 3],
    ],
  },
  // Beeps: short notes on the minor pentatonic.
  melody: { every: 2, register: [84, 96], rhythm: [[0, 2], [3, 1], [6, 2], [10, 2], [12, 1], [14, 1]], long: [[0, 2], [8, 2]], degrees: [0, 2, 3, 4, 6] },
  layers: {
    calm: { pad: 0.45, arp: true, bass: 4, melody: true, drums: { hat: [[0, 0.35], [4, 0.3], [8, 0.35], [12, 0.3]] } },
    tension: {
      pad: 0.45, arp: true, bass: 2, pulse: 2, riser: true, fill: 'toms',
      drums: { kick: [[0, 0.8], [4, 0.6], [8, 0.8], [12, 0.6]], hat: [[2, 0.4], [6, 0.4], [10, 0.4], [14, 0.4]], tom: [[14, 0.35, 64]] },
    },
    climax: {
      pad: 0.45, bass: 2, bassOctave: 'backbeat', pulse: 1, brass: 'stabs', fill: 'snare',
      drums: { kick: [[0, 1], [4, 0.85], [8, 0.85], [12, 0.85]], snare: [[4, 0.8], [12, 0.8]], hat: steady(16, 1, 0.25, 0.45) },
    },
  },
  fillToms: [76, 72, 69, 64],
  sound: {
    pad: { wave: 'sawtooth', detune: 3, cutoff: { calm: 900, tension: 650, climax: 1800 } },
    arp: { wave: 'square', cutoff: 2600, decay: 0.08, hold: 0.3 },
    lead: { wave: 'square', cutoff: 3500, attack: 0.005, release: 0.08, vibrato: 0 },
    bass: { wave: 'square', cutoff: 350 },
    pulse: { wave: 'square', cutoff: [700, 1800], q: 6 },
    brass: { wave: 'square', peak: 2800, attack: 0.008 },
    kick: { from: 180, to: 45, decay: 0.2 }, tom: { decay: 0.12 },
    snare: { band: 3000, decay: 0.08 }, hat: { band: 9000, decay: 0.03 },
    echo: { steps: 2, feedback: 0.25, wet: 0.35, tone: 3500 },
    levels: { arp: 0.6, lead: 0.55, pulse: 0.7, brass: 0.7, tom: 0.6 },
  },
};

/** Cats and savannas: F major with a pentatonic melody, swung hand drums and a kalimba. */
const SAVANNA: MusicTheme = {
  id: 'savanna', name: 'Savanna Pride', evokes: 'Cats and savannas: warm hand drums, kalimba, pentatonic',
  tempo: 100, stepsPerBar: 16, swing: 0.22, tonic: 5, mode: IONIAN,
  progressions: {
    calm: [
      [['0:add9'], ['5:add9'], ['0:add9'], ['7:sus4']],
      [['9:m7'], ['5:add9'], ['0:add9'], ['7:sus2']],
      [['2:m7'], ['7:sus4'], ['0:add9'], ['0:add9']],
    ],
    tension: [
      [['9:m'], ['9:m'], ['5:M'], ['7:M']],
      [['9:m'], ['7:M'], ['5:M'], ['7:sus4', '7:M']],
      [['2:m'], ['9:m'], ['5:M'], ['7:M']],
    ],
    climax: [
      [['0:M'], ['7:M'], ['9:m'], ['5:M']],
      [['5:M'], ['7:M'], ['0:M'], ['0:M']],
      [['9:m'], ['5:M'], ['0:M'], ['7:M']],
    ],
  },
  arpeggios: [[0, 2, 1, 3, 2, 4, 3, 2], [0, null, 2, 1, null, 3, 2, null], [4, 2, 3, 1, 2, 0, 1, 2]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 2, 0, 3, 0, 2, 1, 2], [0, 0, 2, 0, 3, 2, 0, 1]],
    climax: [
      [0, 2, 1, 2, 0, 3, 2, 1, 0, 2, 1, 2, 3, 2, 1, 2],
      [0, 1, 2, 3, 2, 1, 0, 1, 2, 3, 2, 1, 0, 2, 3, 2],
    ],
  },
  melody: { every: 2, register: [72, 84], rhythm: [[0, 4], [4, 2], [6, 4], [10, 6]], long: [[0, 6], [8, 8]], degrees: [0, 1, 2, 4, 5] },
  layers: {
    calm: {
      pad: 0.6, arp: true, bass: 'held', melody: true,
      drums: { tom: [[0, 0.4, 43], [6, 0.28, 50], [10, 0.3, 50], [12, 0.25, 47]], hat: [[2, 0.2], [6, 0.15], [10, 0.2], [14, 0.15]] },
    },
    tension: {
      pad: 0.5, bass: 4, pulse: 2, fill: 'toms',
      drums: {
        kick: [[0, 0.7], [10, 0.5]],
        tom: [[0, 0.55, 43], [3, 0.35, 50], [6, 0.45, 50], [8, 0.5, 43], [11, 0.35, 50], [14, 0.45, 47]],
        hat: steady(16, 2, 0.25, 0.18),
      },
    },
    climax: {
      pad: 0.5, bass: 2, bassOctave: 'backbeat', pulse: 1, fill: 'toms',
      drums: {
        kick: [[0, 0.9], [6, 0.6], [8, 0.85]],
        tom: [[2, 0.45, 50], [3, 0.35, 50], [6, 0.5, 47], [10, 0.45, 50], [11, 0.35, 50], [14, 0.5, 43]],
        snare: [[4, 0.5], [12, 0.5]],
        hat: steady(16, 2, 0.3, 0.2),
      },
    },
  },
  fillToms: [52, 50, 47, 43],
  sound: {
    pad: { wave: 'sawtooth', detune: 6, cutoff: { calm: 1500, tension: 1000, climax: 2400 } },
    arp: { wave: 'sine', cutoff: 5000, decay: 0.5, hold: 0.05 },
    lead: { wave: 'triangle', cutoff: 3000, attack: 0.04, release: 0.3, vibrato: 8 },
    bass: { wave: 'triangle', cutoff: 600 },
    pulse: { wave: 'triangle', cutoff: [2000, 3200], q: 1 },
    brass: { wave: 'sawtooth', peak: 2000, attack: 0.02 },
    kick: { from: 120, to: 55, decay: 0.3 }, tom: { decay: 0.25 },
    snare: { band: 1500, decay: 0.1 }, hat: { band: 5500, decay: 0.09 },
    echo: { steps: 3, feedback: 0.25, wet: 0.3, tone: 2500 },
    levels: { arp: 1.2, tom: 1.2, pad: 0.85 },
  },
};

/** The undead and the swamp: C# Phrygian at 66 BPM, beating pads and distant bells. */
const CRYPT: MusicTheme = {
  id: 'crypt', name: 'Crypt & Bog', evokes: 'Undead and swamps: low, dissonant, distant bells',
  tempo: 66, stepsPerBar: 16, swing: 0, tonic: 1, mode: PHRYGIAN,
  progressions: {
    calm: [
      [['0:m'], ['1:maj7'], ['0:m'], ['8:M']],
      [['0:mb6'], ['10:m'], ['1:M'], ['0:m']],
      [['8:M'], ['1:M'], ['0:m'], ['7:dim']],
    ],
    tension: [
      [['0:m'], ['1:M'], ['0:m'], ['1:M']],
      [['0:dim7'], ['0:m'], ['8:M'], ['7:dim']],
      [['5:m'], ['1:M'], ['0:mb6'], ['0:m']],
    ],
    climax: [
      [['0:m'], ['8:M'], ['1:M'], ['0:m']],
      [['0:m'], ['10:m'], ['8:M'], ['1:M']],
      [['5:m'], ['1:M'], ['7:dim'], ['0:m']],
    ],
  },
  arpeggios: [[0, 2, 1, null], [0, null, 3, 2], [4, 2, null, 1]],
  arpStride: 4,
  ostinati: {
    tension: [[0, 1, 0, 2], [0, 0, 1, 0]],
    climax: [[0, 1, 0, 2, 0, 1, 3, 2], [0, 0, 1, 0, 2, 1, 0, 1]],
  },
  // Bells on the tonic, the semitone above it, the fifth and the sixth.
  melody: { every: 1, register: [67, 80], rhythm: [[0, 8], [10, 6]], long: [[0, 16]], degrees: [0, 1, 4, 5] },
  layers: {
    calm: { pad: 0.7, arp: true, bass: 'held', melody: true },
    tension: {
      pad: 0.6, bass: 4, pulse: 4, riser: true, fill: 'toms', melody: true,
      drums: { kick: [[0, 0.8], [3, 0.5]], tom: [[8, 0.4, 36]] },
    },
    climax: {
      pad: 0.6, bass: 2, pulse: 2, brass: 'swell', fill: 'toms',
      drums: { kick: [[0, 0.9], [3, 0.5], [8, 0.8]], tom: [[4, 0.6, 38], [12, 0.6, 36], [14, 0.4, 41]], snare: [[12, 0.4]] },
    },
  },
  fillToms: [43, 41, 38, 36],
  sound: {
    pad: { wave: 'sawtooth', detune: 12, cutoff: { calm: 700, tension: 520, climax: 1100 } },
    arp: { wave: 'triangle', cutoff: 1500, decay: 1.2, hold: 0.1 },
    lead: { wave: 'sine', cutoff: 6000, attack: 0.005, release: 2.4, vibrato: 0, bell: 3.5 },
    bass: { wave: 'sawtooth', cutoff: 260 },
    pulse: { wave: 'triangle', cutoff: [420, 900], q: 3 },
    brass: { wave: 'sawtooth', peak: 900, attack: 0.5 },
    kick: { from: 90, to: 38, decay: 0.6 }, tom: { decay: 0.7 },
    snare: { band: 900, decay: 0.3 }, hat: { band: 6000, decay: 0.05 },
    echo: { steps: 6, feedback: 0.5, wet: 0.55, tone: 1500 },
    levels: { lead: 0.6, arp: 0.8 },
  },
};

/** Dragons and fire: E minor, horn calls, taiko-like toms and brass stabs. */
const DRAGONFIRE: MusicTheme = {
  id: 'dragonfire', name: 'Dragonfire', evokes: 'Dragons and fire: horn calls, heavy drums, brass',
  tempo: 104, stepsPerBar: 16, swing: 0, tonic: 4, mode: AEOLIAN,
  progressions: {
    calm: [
      [['0:m'], ['8:M'], ['3:M'], ['10:M']],
      [['0:m'], ['5:m'], ['8:M'], ['7:M']],
      [['8:maj7'], ['10:M'], ['0:m'], ['0:sus4', '0:m']],
    ],
    tension: [
      [['0:5'], ['0:5'], ['1:5'], ['0:5']],
      [['0:m'], ['8:M'], ['5:m'], ['7:M']],
      [['0:5'], ['10:5'], ['8:5'], ['7:M']],
    ],
    climax: [
      [['0:m'], ['8:M'], ['10:M'], ['7:M']],
      [['0:5'], ['8:5'], ['10:5'], ['0:5']],
      [['5:m'], ['8:M'], ['10:M'], ['0:m']],
    ],
  },
  arpeggios: [[0, 1, 2, 3, 4, 3, 2, 1]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 0, 2, 0, 3, 0, 2, 0], [0, 1, 0, 2, 0, 1, 3, 2]],
    climax: [
      [0, 0, 3, 0, 2, 0, 3, 0, 0, 0, 3, 0, 1, 2, 3, 2],
      [0, 1, 2, 3, 0, 1, 2, 3, 0, 1, 2, 3, 3, 2, 1, 0],
    ],
  },
  // Horn calls in the middle register.
  melody: { every: 1, register: [64, 76], rhythm: [[0, 6], [6, 2], [8, 8]], long: [[0, 12]] },
  layers: {
    calm: { pad: 0.7, bass: 'held', melody: true, drums: { tom: [[0, 0.5, 36], [8, 0.35, 38], [11, 0.3, 38]] } },
    tension: {
      pad: 0.55, bass: 2, pulse: 2, brass: 'swell', riser: true, fill: 'toms',
      drums: { kick: [[0, 0.9], [3, 0.6], [8, 0.85]], tom: [[6, 0.5, 40], [12, 0.55, 38], [14, 0.5, 36]] },
    },
    climax: {
      pad: 0.5, bass: 2, bassOctave: 'backbeat', pulse: 1, brass: 'stabs', fill: 'snare',
      drums: { kick: [[0, 1], [3, 0.7], [8, 1], [11, 0.7]], snare: [[4, 0.9], [12, 0.9]], tom: [[14, 0.6, 36]], hat: steady(16, 2, 0.5, 0.3) },
    },
  },
  fillToms: [43, 40, 38, 36],
  sound: {
    pad: { wave: 'sawtooth', detune: 8, cutoff: { calm: 1200, tension: 800, climax: 2200 } },
    arp: { wave: 'sawtooth', cutoff: 2000, decay: 0.3, hold: 0.4 },
    lead: { wave: 'sawtooth', cutoff: 1500, attack: 0.08, release: 0.4, vibrato: 6 },
    bass: { wave: 'sawtooth', cutoff: 500 },
    pulse: { wave: 'sawtooth', cutoff: [600, 1800], q: 5 },
    brass: { wave: 'sawtooth', peak: 4200, attack: 0.012 },
    kick: { from: 120, to: 40, decay: 0.45 }, tom: { decay: 0.6 },
    snare: { band: 1600, decay: 0.2 }, hat: { band: 7000, decay: 0.06 },
    echo: { steps: 3, feedback: 0.3, wet: 0.4, tone: 2000 },
    levels: { tom: 1.15, brass: 1.05, lead: 0.75, kick: 0.85 },
  },
};

/** The sea and the stars: F Lydian at 72 BPM, wide pads and long echoes. */
const TIDES: MusicTheme = {
  id: 'tides', name: 'Tides & Stars', evokes: 'Merfolk, the deep sea and the cosmos: wide pads, long echoes',
  tempo: 72, stepsPerBar: 16, swing: 0, tonic: 5, mode: LYDIAN,
  progressions: {
    // The Lydian I – II sway.
    calm: [
      [['0:maj7'], ['2:add9'], ['9:m7'], ['7:sus2']],
      [['4:m7'], ['2:add9'], ['0:maj7'], ['0:maj7']],
      [['0:add9'], ['2:M'], ['11:m'], ['9:m7']],
    ],
    tension: [
      [['9:m'], ['9:m'], ['2:M'], ['4:m']],
      [['9:m7'], ['7:sus4'], ['2:M'], ['4:sus4', '4:m']],
      [['4:m'], ['9:m'], ['2:M'], ['7:sus2']],
    ],
    climax: [
      [['0:M'], ['2:M'], ['9:m'], ['7:M']],
      [['0:maj7'], ['2:M'], ['4:m'], ['9:m']],
      [['9:m'], ['2:M'], ['0:M'], ['7:M']],
    ],
  },
  arpeggios: [[0, null, 2, null, 4, null, 3, null], [0, 2, 4, 3, null, 2, null, 1], [4, null, 3, 2, null, 1, null, 0]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 2, 3, 2, 0, 2, 3, 2], [0, 3, 2, 3, 1, 3, 2, 3]],
    climax: [[0, 2, 3, 2, 1, 2, 3, 2], [0, 3, 1, 3, 2, 3, 1, 3]],
  },
  melody: { every: 2, register: [74, 86], rhythm: [[0, 10], [10, 6]], long: [[0, 16]] },
  layers: {
    calm: { pad: 0.9, arp: true, bass: 'held', melody: true },
    tension: {
      pad: 0.75, arp: true, bass: 4, pulse: 2, riser: true,
      drums: { kick: [[0, 0.5], [10, 0.35]], hat: [[4, 0.15], [12, 0.15]] },
    },
    climax: {
      pad: 0.7, bass: 2, pulse: 2, brass: 'swell', fill: 'toms',
      drums: { kick: [[0, 0.75], [6, 0.45], [8, 0.7]], snare: [[12, 0.35]], hat: steady(16, 2, 0.2, 0.15) },
    },
  },
  sound: {
    pad: { wave: 'triangle', detune: 10, cutoff: { calm: 2200, tension: 1400, climax: 3000 } },
    arp: { wave: 'sine', cutoff: 4000, decay: 1.4, hold: 0.05 },
    lead: { wave: 'sine', cutoff: 5000, attack: 0.3, release: 1.2, vibrato: 10 },
    bass: { wave: 'sine', cutoff: 300 },
    pulse: { wave: 'triangle', cutoff: [900, 1800], q: 2 },
    brass: { wave: 'triangle', peak: 2500, attack: 0.6 },
    kick: { from: 100, to: 45, decay: 0.5 }, tom: { decay: 0.5 },
    snare: { band: 1400, decay: 0.4 }, hat: { band: 8000, decay: 0.15 },
    echo: { steps: 6, feedback: 0.55, wet: 0.55, tone: 2200 },
    levels: { pad: 0.8, arp: 0.8, brass: 1.1 },
  },
};

/** Goblins and chaos: G Mixolydian in a lopsided 7/8, oom-pah bass, woodblocks and a kazoo. */
const GOBLIN: MusicTheme = {
  id: 'goblin', name: 'Goblin Ruckus', evokes: 'Goblins and chaos: a lopsided 7/8, oom-pah bass, woodblocks, kazoo',
  tempo: 126, stepsPerBar: 14, swing: 0, tonic: 7, mode: MIXOLYDIAN,
  progressions: {
    calm: [
      [['0:M'], ['10:M'], ['5:M'], ['0:M']],
      [['0:7'], ['5:M'], ['6:dim7'], ['7:7']],
      [['2:m'], ['10:M'], ['0:M'], ['7:sus4', '7:7']],
    ],
    // A half-step wobble: comic menace.
    tension: [
      [['0:M'], ['1:M'], ['0:M'], ['1:M']],
      [['9:m'], ['10:M'], ['0:7'], ['0:7']],
      [['5:M'], ['6:dim7'], ['0:M'], ['7:7']],
    ],
    climax: [
      [['0:M'], ['10:M'], ['5:M'], ['7:7']],
      [['0:7'], ['5:7'], ['0:7'], ['7:7']],
      [['10:M'], ['5:M'], ['0:M'], ['6:dim7', '7:7']],
    ],
  },
  arpeggios: [[0, 2, 1, 3, 4, null, 2], [0, 4, 2, 4, 1, 4, 3], [3, null, 1, null, 4, 2, 0]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 2, 0, 3, 0, 2, 1], [0, 3, 2, 1, 0, 1, 2]],
    climax: [[0, 1, 2, 3, 2, 1, 0, 1, 2, 3, 2, 1, 0, 3], [0, 2, 1, 3, 2, 0, 1, 0, 2, 1, 3, 2, 0, 3]],
  },
  melody: { every: 2, register: [72, 84], rhythm: [[0, 3], [4, 2], [6, 4], [10, 4]], long: [[0, 4], [6, 8]] },
  layers: {
    // 7/8 grouped 2 + 2 + 3: the beats fall on steps 0, 4 and 8.
    calm: { pad: 0.45, arp: true, bass: 2, bassOctave: 'alternate', melody: true, drums: { tom: [[2, 0.22, 76], [6, 0.22, 76], [11, 0.25, 79]] } },
    tension: {
      pad: 0.45, bass: 2, bassOctave: 'alternate', pulse: 2, riser: true, fill: 'toms',
      drums: { kick: [[0, 0.8], [4, 0.6], [8, 0.7]], snare: [[6, 0.45], [12, 0.4]], tom: [[13, 0.3, 79]] },
    },
    climax: {
      pad: 0.45, bass: 2, bassOctave: 'alternate', pulse: 1, brass: 'stabs', fill: 'snare',
      drums: { kick: [[0, 0.9], [4, 0.7], [8, 0.85]], snare: [[2, 0.45], [6, 0.75], [12, 0.75]], hat: steady(14, 2, 0.45, 0.3) },
    },
  },
  fillToms: [81, 79, 76, 72],
  sound: {
    pad: { wave: 'square', detune: 15, cutoff: { calm: 1000, tension: 800, climax: 1600 } },
    arp: { wave: 'square', cutoff: 1400, decay: 0.12, hold: 0.3 },
    lead: { wave: 'square', cutoff: 2200, attack: 0.02, release: 0.12, vibrato: 25 },
    bass: { wave: 'square', cutoff: 450 },
    pulse: { wave: 'square', cutoff: [800, 1800], q: 3 },
    brass: { wave: 'square', peak: 2400, attack: 0.01 },
    kick: { from: 140, to: 50, decay: 0.25 }, tom: { decay: 0.08 },
    snare: { band: 2200, decay: 0.12 }, hat: { band: 8000, decay: 0.05 },
    echo: { steps: 2, feedback: 0.2, wet: 0.25, tone: 2400 },
    levels: { pad: 0.6, arp: 0.7, lead: 0.6, brass: 0.7, tom: 0.8, bass: 0.9 },
  },
};

/** Angels and plains: D major at 80 BPM, a synthesized choir, celesta and trumpets. */
const CELESTIAL: MusicTheme = {
  id: 'celestial', name: 'Celestial Plains', evokes: 'Angels and plains: a synthesized choir, bright major chords, trumpets',
  tempo: 80, stepsPerBar: 16, swing: 0, tonic: 2, mode: IONIAN,
  progressions: {
    calm: [
      [['0:add9'], ['7:sus4'], ['9:m7'], ['5:maj7']],
      [['5:maj7'], ['0:add9'], ['7:sus4', '7:M'], ['0:add9']],
      [['9:m7'], ['5:maj7'], ['0:add9'], ['7:sus2']],
    ],
    tension: [
      [['9:m'], ['5:M'], ['9:m'], ['7:sus4', '7:M']],
      [['2:m'], ['9:m'], ['5:M'], ['7:M']],
      [['9:m7'], ['4:m'], ['5:M'], ['7:sus4']],
    ],
    climax: [
      [['0:M'], ['7:M'], ['9:m'], ['5:M']],
      [['5:M'], ['7:M'], ['0:M'], ['0:M']],
      [['0:M'], ['4:m'], ['5:M'], ['7:M']],
    ],
  },
  arpeggios: [[0, 1, 2, 3, 4, 3, 2, 1], [0, 2, 4, 2, 1, 3, 4, 3], [4, 3, 2, 1, 0, 1, 2, 3]],
  arpStride: 2,
  ostinati: {
    tension: [[0, 2, 3, 2, 0, 2, 3, 2], [0, 3, 2, 3, 1, 3, 2, 3]],
    climax: [
      [0, 2, 3, 2, 0, 2, 3, 2, 1, 2, 3, 2, 1, 2, 3, 2],
      [0, 1, 2, 3, 2, 1, 2, 3, 0, 1, 2, 3, 3, 2, 3, 2],
    ],
  },
  melody: { every: 2, register: [74, 86], rhythm: [[0, 8], [8, 4], [12, 4]], long: [[0, 12]] },
  layers: {
    calm: { pad: 0.9, arp: true, bass: 'held', melody: true },
    tension: {
      pad: 0.7, bass: 4, pulse: 2, riser: true, fill: 'toms',
      // Timpani.
      drums: { tom: [[0, 0.5, 38], [8, 0.4, 38], [14, 0.35, 43]] },
    },
    climax: {
      pad: 0.7, bass: 2, bassOctave: 'backbeat', pulse: 1, brass: 'stabs', fill: 'toms',
      drums: { kick: [[0, 0.8], [8, 0.75]], tom: [[4, 0.5, 43], [12, 0.5, 38], [14, 0.4, 43]], snare: [[12, 0.35]] },
    },
  },
  fillToms: [45, 43, 40, 38],
  sound: {
    pad: { wave: 'sawtooth', detune: 9, cutoff: { calm: 2100, tension: 1700, climax: 3000 }, choir: true },
    arp: { wave: 'triangle', cutoff: 5000, decay: 0.8, hold: 0.05 },
    lead: { wave: 'triangle', cutoff: 4000, attack: 0.06, release: 0.8, vibrato: 6 },
    bass: { wave: 'triangle', cutoff: 400 },
    pulse: { wave: 'triangle', cutoff: [1200, 2600], q: 1.5 },
    brass: { wave: 'sawtooth', peak: 4500, attack: 0.03 },
    kick: { from: 100, to: 45, decay: 0.5 }, tom: { decay: 0.8 },
    snare: { band: 1800, decay: 0.2 }, hat: { band: 9000, decay: 0.1 },
    echo: { steps: 4, feedback: 0.4, wet: 0.55, tone: 3000 },
    levels: { pad: 1.3, arp: 0.7, tom: 1.2 },
  },
};

export const MUSIC_THEMES: Readonly<Record<MusicThemeId, MusicTheme>> = {
  arena: ARENA, sylvan: SYLVAN, artifice: ARTIFICE, savanna: SAVANNA, crypt: CRYPT,
  dragonfire: DRAGONFIRE, tides: TIDES, goblin: GOBLIN, celestial: CELESTIAL,
};
export const MUSIC_THEME_IDS = Object.keys(MUSIC_THEMES) as MusicThemeId[];
export const DEFAULT_MUSIC_THEME = ARENA;

export const isMusicThemeId = (value: unknown): value is MusicThemeId => typeof value === 'string' && value in MUSIC_THEMES;
