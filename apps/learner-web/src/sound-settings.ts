import { useEffect, useState } from 'react';
import type { MusicThemeChoice } from '@deepdeck/pixi';
// The themes alone, not the whole table: Settings reads these before any table loads.
import { isMusicThemeId } from '../../../external/deepdeck-pixi/src/helpers/audio/musicThemes.mjs';

/**
 * Match sound preferences, shared by Settings and every table, kept in this
 * browser. `volume` is the master; `music` (the ambient layers) and
 * `effects` (the cues and broadcast stingers) are mixed under it, each
 * 0–100. `voice` is reserved for the future commentators. `theme` picks
 * the music: from the decks on the table, a new one each game, or one theme.
 */
export type SoundSettings = { enabled: boolean; volume: number; chimes: boolean; music: number; effects: number; voice: number; theme: MusicThemeChoice };

export const SOUND_SETTINGS_KEY = 'deepdeck.matchSound.v1';
const CHANGED = 'deepdeck-sound-settings';
/** Phase and turn chimes are off by default: they play many times per turn. Music starts low. */
export const DEFAULT_SOUND_SETTINGS: SoundSettings = { enabled: true, volume: 25, chimes: false, music: 20, effects: 100, voice: 100, theme: 'auto' };

/** Visitors who ask for less motion get no music unless they turn it up. */
function prefersQuiet(): boolean {
  try { return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false; } catch { return false; }
}

const percent = (value: unknown, fallback: number) => {
  const number = Number(value);
  return value !== undefined && value !== null && Number.isFinite(number) ? Math.min(100, Math.max(0, Math.round(number))) : fallback;
};

export function loadSoundSettings(): SoundSettings {
  try {
    const raw = JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}') as Partial<SoundSettings>;
    return {
      enabled: typeof raw.enabled === 'boolean' ? raw.enabled : DEFAULT_SOUND_SETTINGS.enabled,
      volume: percent(raw.volume, DEFAULT_SOUND_SETTINGS.volume),
      chimes: typeof raw.chimes === 'boolean' ? raw.chimes : DEFAULT_SOUND_SETTINGS.chimes,
      // Settings saved before music existed keep working, with the defaults.
      music: percent(raw.music, prefersQuiet() ? 0 : DEFAULT_SOUND_SETTINGS.music),
      effects: percent(raw.effects, DEFAULT_SOUND_SETTINGS.effects),
      voice: percent(raw.voice, DEFAULT_SOUND_SETTINGS.voice),
      theme: raw.theme === 'auto' || raw.theme === 'shuffle' || isMusicThemeId(raw.theme) ? raw.theme as MusicThemeChoice : DEFAULT_SOUND_SETTINGS.theme,
    };
  } catch {
    return { ...DEFAULT_SOUND_SETTINGS, music: prefersQuiet() ? 0 : DEFAULT_SOUND_SETTINGS.music };
  }
}

export function saveSoundSettings(next: SoundSettings): void {
  try { window.localStorage.setItem(SOUND_SETTINGS_KEY, JSON.stringify(next)); } catch { /* Private mode: keep it for this page only. */ }
  window.dispatchEvent(new CustomEvent<SoundSettings>(CHANGED, { detail: next }));
}

/** The current preferences and a setter; every mounted user follows changes made elsewhere. */
export function useSoundSettings(): [SoundSettings, (change: Partial<SoundSettings>) => void] {
  const [settings, setSettings] = useState<SoundSettings>(loadSoundSettings);
  useEffect(() => {
    const follow = (event: Event) => setSettings((event as CustomEvent<SoundSettings>).detail ?? loadSoundSettings());
    const storage = (event: StorageEvent) => { if (event.key === SOUND_SETTINGS_KEY) setSettings(loadSoundSettings()); };
    window.addEventListener(CHANGED, follow);
    window.addEventListener('storage', storage);
    return () => { window.removeEventListener(CHANGED, follow); window.removeEventListener('storage', storage); };
  }, []);
  const update = (change: Partial<SoundSettings>) => {
    const next = { ...loadSoundSettings(), ...change };
    setSettings(next);
    saveSoundSettings(next);
  };
  return [settings, update];
}
