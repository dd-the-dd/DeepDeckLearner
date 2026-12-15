import { describe, expect, test } from 'vitest';
import {
  BAR_SECONDS, BEAT_SECONDS, BORROWED_TONES, CHORDS, composeBar, createRandom, KEY_PITCH_CLASSES, planPhrase, PROGRESSIONS,
  STEPS_PER_BAR, TEMPO_BPM, voiceChord, type MusicLayer, type NoteEvent, type PhrasePlan,
} from './music-score';

const LAYERS: MusicLayer[] = ['calm', 'tension', 'climax'];
const pitchClass = (midi: number) => ((midi % 12) + 12) % 12;

/** Every bar of every progression of a layer, with each figure, as one long piece. */
function everyBar(layer: MusicLayer) {
  const random = createRandom(1);
  const bars: Array<{ events: NoteEvent[]; chords: string[]; plan: PhrasePlan }> = [];
  let voicing: number[] | null = null;
  let melodyNote: number | null = null;
  PROGRESSIONS[layer].forEach((_, progression) => {
    for (const melody of [false, true]) {
      const plan: PhrasePlan = { layer, progression, arpeggio: progression % 3, ostinato: progression % 2, melody, fill: melody, syncopated: melody };
      for (let barInPhrase = 0; barInPhrase < 4; barInPhrase += 1) {
        const bar = composeBar({ plan, barInPhrase, entry: barInPhrase === 0, voicing, melodyNote, random });
        voicing = bar.voicing;
        melodyNote = bar.melodyNote;
        bars.push({ events: bar.events, chords: bar.chords, plan });
      }
    }
  });
  return bars;
}

describe('the score', () => {
  test('one tempo and metre: 96 BPM in 4/4, a bar of 2.5 s', () => {
    expect(TEMPO_BPM).toBe(96);
    expect(BEAT_SECONDS).toBeCloseTo(0.625);
    expect(BAR_SECONDS).toBeCloseTo(2.5);
  });

  test('every chord stays in D minor, except the leading tone of A major (C#) and the Phrygian E flat', () => {
    for (const chord of Object.values(CHORDS)) {
      for (const tone of [chord.bass, ...chord.tones]) {
        const inKey = KEY_PITCH_CLASSES.has(pitchClass(tone));
        expect(inKey || BORROWED_TONES[chord.name] === pitchClass(tone), `${chord.name} ${tone}`).toBe(true);
      }
    }
    // Every layer starts its home phrase on the tonic or the subdominant.
    for (const layer of LAYERS) expect(['Dm', 'Dm7', 'Dm9', 'Fmaj7', 'Gm']).toContain(PROGRESSIONS[layer][0][0][0]);
  });

  test('every note played is in the key (or the borrowed tone of its chord), and fits inside its bar', () => {
    for (const layer of LAYERS) {
      for (const { events, chords } of everyBar(layer)) {
        for (const event of events) {
          expect(event.step).toBeGreaterThanOrEqual(0);
          expect(event.step + event.steps).toBeLessThanOrEqual(STEPS_PER_BAR);
          expect(event.velocity).toBeGreaterThan(0);
          expect(event.velocity).toBeLessThanOrEqual(1);
          for (const midi of event.notes) {
            const ok = KEY_PITCH_CLASSES.has(pitchClass(midi)) || chords.some(name => BORROWED_TONES[name] === pitchClass(midi));
            expect(ok, `${layer} ${event.instrument} ${midi} over ${chords}`).toBe(true);
          }
        }
      }
    }
  });

  test('the pad, ostinato and bass play the tones of the chord of the moment', () => {
    for (const layer of LAYERS) {
      for (const { events, chords } of everyBar(layer)) {
        const segment = STEPS_PER_BAR / chords.length;
        for (const event of events.filter(entry => ['pad', 'pulse', 'bass', 'brass'].includes(entry.instrument))) {
          const chord = CHORDS[chords[Math.floor(event.step / segment)]];
          const classes = new Set([chord.bass, ...chord.tones].map(pitchClass));
          for (const midi of event.notes) expect(classes.has(pitchClass(midi)), `${layer} ${event.instrument} ${midi} in ${chord.name}`).toBe(true);
        }
      }
    }
  });

  test('each layer has its own arrangement', () => {
    const instruments = (layer: MusicLayer) => new Set(everyBar(layer).flatMap(bar => bar.events.map(event => event.instrument)));
    const calm = instruments('calm');
    const tension = instruments('tension');
    const climax = instruments('climax');
    expect([...calm].sort()).toEqual(['arp', 'bass', 'lead', 'pad']);
    for (const drum of ['kick', 'snare', 'hat', 'brass']) expect(calm.has(drum as never)).toBe(false);
    for (const part of ['pad', 'pulse', 'bass', 'kick', 'tom', 'riser']) expect(tension.has(part as never)).toBe(true);
    expect(tension.has('snare')).toBe(false);
    for (const part of ['pad', 'pulse', 'bass', 'kick', 'snare', 'hat', 'brass', 'crash']) expect(climax.has(part as never)).toBe(true);
    // The ostinato doubles its speed at the climax: eighths, then sixteenths.
    const pulses = (layer: MusicLayer) => everyBar(layer)[0].events.filter(event => event.instrument === 'pulse').length;
    expect(pulses('tension')).toBe(8);
    expect(pulses('climax')).toBe(16);
  });

  test('voice leading: each pad voice moves by at most a fourth between chords', () => {
    for (const layer of LAYERS) {
      for (const progression of PROGRESSIONS[layer]) {
        let previous: number[] | null = null;
        for (const name of [...progression.flat(), ...progression.flat()]) {
          const voicing = voiceChord(CHORDS[name], previous);
          expect(voicing[0]).toBeGreaterThanOrEqual(52);
          expect(voicing.at(-1)).toBeLessThanOrEqual(74);
          if (previous) voicing.forEach((tone, index) => expect(Math.abs(tone - previous![index]), `${name}`).toBeLessThanOrEqual(5));
          previous = voicing;
        }
      }
    }
  });

  test('phrases vary: never the same progression twice in a row, many combinations, reproducible from the seed', () => {
    const run = (seed: number) => {
      const random = createRandom(seed);
      const plans: PhrasePlan[] = [];
      for (let index = 0; index < 24; index += 1) plans.push(planPhrase('calm', index, random, plans.at(-1) ?? null));
      return plans;
    };
    const plans = run(42);
    for (let index = 1; index < plans.length; index += 1) expect(plans[index].progression).not.toBe(plans[index - 1].progression);
    expect(new Set(plans.map(plan => `${plan.progression}/${plan.arpeggio}/${plan.melody}`)).size).toBeGreaterThanOrEqual(8);
    expect(run(42)).toEqual(plans);
    expect(run(43)).not.toEqual(plans);
    // A layer entered fresh starts on its home progression.
    expect(planPhrase('climax', 9, createRandom(1), plans.at(-1)!).progression).toBe(0);
  });

  test('a layer entry is marked by a crash, only for tension and climax', () => {
    const random = createRandom(3);
    const bar = (layer: MusicLayer, entry: boolean) => composeBar({ plan: planPhrase(layer, 0, random, null), barInPhrase: 0, entry, voicing: null, melodyNote: null, random })
      .events.filter(event => event.instrument === 'crash').length;
    expect(bar('climax', true)).toBe(1);
    expect(bar('climax', false)).toBe(0);
    expect(bar('calm', true)).toBe(0);
  });
});
