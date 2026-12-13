import { useEffect, useState } from 'react';

/** Match sound preferences, shared by Settings and every table, kept in this browser. */
export type SoundSettings = { enabled: boolean; volume: number; chimes: boolean };

export const SOUND_SETTINGS_KEY = 'deepdeck.matchSound.v1';
const CHANGED = 'deepdeck-sound-settings';
/** Phase and turn chimes are off by default: they play many times per turn. */
export const DEFAULT_SOUND_SETTINGS: SoundSettings = { enabled: true, volume: 25, chimes: false };

export function loadSoundSettings(): SoundSettings {
  try {
    const raw = JSON.parse(window.localStorage.getItem(SOUND_SETTINGS_KEY) ?? '{}') as Partial<SoundSettings>;
    const volume = Number(raw.volume);
    return {
      enabled: typeof raw.enabled === 'boolean' ? raw.enabled : DEFAULT_SOUND_SETTINGS.enabled,
      volume: Number.isFinite(volume) ? Math.min(100, Math.max(0, Math.round(volume))) : DEFAULT_SOUND_SETTINGS.volume,
      chimes: typeof raw.chimes === 'boolean' ? raw.chimes : DEFAULT_SOUND_SETTINGS.chimes,
    };
  } catch {
    return { ...DEFAULT_SOUND_SETTINGS };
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
