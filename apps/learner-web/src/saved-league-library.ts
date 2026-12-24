import type { DeckLibrary } from './api';

const KEY = 'deepdeck.leagueLibrary';

/** The last League listing read on this computer, so the Decks page never starts empty. */
export function savedLeagueLibrary(): DeckLibrary | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(KEY) ?? 'null') as DeckLibrary | null;
    return value && Array.isArray(value.decks) && Array.isArray(value.folders) ? value : null;
  } catch { return null; }
}

export function saveLeagueLibrary(value: DeckLibrary | null): void {
  try {
    if (value) window.localStorage.setItem(KEY, JSON.stringify(value)); else window.localStorage.removeItem(KEY);
  } catch { /* storage is optional */ }
}
