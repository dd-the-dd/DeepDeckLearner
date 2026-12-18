import { describe, expect, test } from 'vitest';
import {
  BAR_SECONDS, BEAT_SECONDS, barSeconds, chordOf, composeBar, createRandom, planPhrase, scaleOf,
  STEPS_PER_BAR, TEMPO_BPM, voiceChord, type MusicLayer, type NoteEvent, type PhrasePlan,
} from './music-score';
import { MUSIC_THEME_IDS, MUSIC_THEMES, type MusicTheme } from './music-themes';

const LAYERS: MusicLayer[] = ['calm', 'tension', 'climax'];
const THEMES = MUSIC_THEME_IDS.map(id => MUSIC_THEMES[id]);
const ARENA = MUSIC_THEMES.arena;
const pitchClass = (midi: number) => ((midi % 12) + 12) % 12;

/** Every bar of every progression of a layer, with each figure, as one long piece. */
function everyBar(layer: MusicLayer, theme: MusicTheme = ARENA) {
  const random = createRandom(1);
  const bars: Array<{ events: NoteEvent[]; chords: string[]; specs: readonly string[]; plan: PhrasePlan }> = [];
  let voicing: number[] | null = null;
  let melodyNote: number | null = null;
  theme.progressions[layer].forEach((progression, index) => {
    for (const melody of [false, true]) {
      const plan: PhrasePlan = { layer, progression: index, arpeggio: index % theme.arpeggios.length, ostinato: index % 2, melody, fill: melody, syncopated: melody };
      for (let barInPhrase = 0; barInPhrase < 4; barInPhrase += 1) {
        const bar = composeBar({ plan, barInPhrase, entry: barInPhrase === 0, voicing, melodyNote, random, theme });
        voicing = bar.voicing;
        melodyNote = bar.melodyNote;
        bars.push({ events: bar.events, chords: bar.chords, specs: progression[barInPhrase], plan });
      }
    }
  });
  return bars;
}

describe('the score', () => {
  test('the Arena theme keeps one tempo and metre: 96 BPM in 4/4, a bar of 2.5 s', () => {
    expect(TEMPO_BPM).toBe(96);
    expect(BEAT_SECONDS).toBeCloseTo(0.625);
    expect(BAR_SECONDS).toBeCloseTo(2.5);
    expect(STEPS_PER_BAR).toBe(16);
  });

  test.each(THEMES.map(theme => [theme.id, theme] as const))('%s: every chord is known, and every phrase is four bars', (_, theme) => {
    for (const layer of LAYERS) {
      expect(theme.progressions[layer].length).toBeGreaterThanOrEqual(3);
      for (const progression of theme.progressions[layer]) {
        expect(progression).toHaveLength(4);
        for (const spec of progression.flat()) expect(() => chordOf(theme, spec)).not.toThrow();
      }
    }
    // The calm layer starts at home, on the tonic.
    expect(theme.progressions.calm[0][0][0].split(':')[0]).toBe('0');
    expect(barSeconds(theme)).toBeGreaterThan(1.5);
    expect(barSeconds(theme)).toBeLessThan(4);
  });

  test.each(THEMES.map(theme => [theme.id, theme] as const))('%s: every note played is in the mode or in its chord, and fits inside its bar', (_, theme) => {
    const scale = scaleOf(theme);
    for (const layer of LAYERS) {
      for (const { events, specs } of everyBar(layer, theme)) {
        const chordClasses = new Set(specs.flatMap(spec => { const chord = chordOf(theme, spec); return [chord.bass, ...chord.tones].map(pitchClass); }));
        for (const event of events) {
          expect(event.step).toBeGreaterThanOrEqual(0);
          expect(event.step + event.steps).toBeLessThanOrEqual(theme.stepsPerBar);
          expect(event.velocity).toBeGreaterThan(0);
          expect(event.velocity).toBeLessThanOrEqual(1);
          if (event.instrument === 'tom') continue;
          for (const midi of event.notes) {
            const ok = scale.has(pitchClass(midi)) || chordClasses.has(pitchClass(midi));
            expect(ok, `${theme.id} ${layer} ${event.instrument} ${midi} over ${specs}`).toBe(true);
          }
        }
      }
    }
  });

  test.each(THEMES.map(theme => [theme.id, theme] as const))('%s: the pad, ostinato, bass and brass play the tones of the chord of the moment', (_, theme) => {
    for (const layer of LAYERS) {
      for (const { events, specs } of everyBar(layer, theme)) {
        const segment = theme.stepsPerBar / specs.length;
        for (const event of events.filter(entry => ['pad', 'pulse', 'bass', 'brass'].includes(entry.instrument))) {
          const chord = chordOf(theme, specs[Math.floor(event.step / segment)]);
          const classes = new Set([chord.bass, ...chord.tones].map(pitchClass));
          for (const midi of event.notes) expect(classes.has(pitchClass(midi)), `${theme.id} ${layer} ${event.instrument} ${midi} in ${chord.name}`).toBe(true);
        }
      }
    }
  });

  test.each(THEMES.map(theme => [theme.id, theme] as const))('%s: the layers build up, from calm to climax', (_, theme) => {
    const notes = (layer: MusicLayer) => everyBar(layer, theme).reduce((total, bar) => total + bar.events.length, 0);
    const drums = (layer: MusicLayer) => everyBar(layer, theme).flatMap(bar => bar.events).filter(event => ['kick', 'snare', 'hat', 'tom'].includes(event.instrument)).length;
    expect(notes('tension')).toBeGreaterThan(notes('calm') * 0.8);
    expect(notes('climax')).toBeGreaterThan(notes('calm'));
    expect(drums('climax')).toBeGreaterThan(drums('calm'));
    for (const layer of ['tension', 'climax'] as const) {
      const instruments = new Set(everyBar(layer, theme).flatMap(bar => bar.events.map(event => event.instrument)));
      expect(instruments.has('pulse'), `${theme.id} ${layer} ostinato`).toBe(true);
      expect(instruments.has('crash')).toBe(true);
    }
  });

  test('themes sound different: tempo, metre, mode, tonic and timbres are not all the same', () => {
    const fingerprint = (theme: MusicTheme) => JSON.stringify([theme.tempo, theme.stepsPerBar, theme.tonic, theme.mode, theme.sound.pad.wave, theme.sound.arp.wave, theme.sound.lead.wave]);
    expect(new Set(THEMES.map(fingerprint)).size).toBe(THEMES.length);
    expect(new Set(THEMES.map(theme => theme.tempo)).size).toBeGreaterThanOrEqual(7);
    expect(new Set(THEMES.map(theme => theme.stepsPerBar)).size).toBeGreaterThanOrEqual(3);
    expect(THEMES.length).toBeGreaterThanOrEqual(9);
  });

  test('each layer of the Arena theme has its own arrangement', () => {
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

  test.each(THEMES.map(theme => [theme.id, theme] as const))('%s voice leading: each pad voice moves by at most a fourth between chords', (_, theme) => {
    for (const layer of LAYERS) {
      for (const progression of theme.progressions[layer]) {
        let previous: number[] | null = null;
        for (const spec of [...progression.flat(), ...progression.flat()]) {
          const voicing = voiceChord(chordOf(theme, spec), previous);
          expect(voicing[0]).toBeGreaterThanOrEqual(52);
          expect(voicing.at(-1)).toBeLessThanOrEqual(74);
          if (previous) voicing.forEach((tone, index) => expect(Math.abs(tone - previous![index]), `${theme.id} ${spec}`).toBeLessThanOrEqual(7));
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
