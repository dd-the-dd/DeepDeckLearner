import { useCallback, useEffect, useRef, useState } from 'react';
import { loadCompetitionPart } from './api';

export type Part<T> = { value?: T; error: string; retry: () => void };

/** One part of a competition, read only while it is open and only when its version changed. The
 * last answer stays on screen during a new read, and a failure touches this part alone. */
export function useCompetitionPart<T>(id: string, part: string, version: string | undefined, open = true): Part<T> {
  const [value, setValue] = useState<T>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const loaded = useRef('');
  useEffect(() => {
    const wanted = `${part} ${version}`;
    if (!open || !version || loaded.current === wanted) return;
    let active = true;
    loadCompetitionPart<T>(id, part).then(answer => {
      if (!active) return;
      loaded.current = wanted;
      setValue(answer); setError('');
    }, (reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : 'This part could not be loaded.'); });
    return () => { active = false; };
  }, [id, part, version, open, attempt]);
  const retry = useCallback(() => { setError(''); setAttempt(n => n + 1); }, []);
  return { value, error, retry };
}

const KEY = 'deepdeck.competition.sections';
const REMEMBERED = 20;
type Sections = Record<string, boolean>;
function readAll(): Record<string, Sections> {
  try { const value: unknown = JSON.parse(localStorage.getItem(KEY) ?? '{}'); return value && typeof value === 'object' ? value as Record<string, Sections> : {}; } catch { return {}; }
}

/** The sections a person opened or closed, remembered for each competition (the last twenty). */
export function useSections(id: string): { isOpen: (section: string, byDefault?: boolean) => boolean; toggle: (section: string, open: boolean) => void } {
  const [sections, setSections] = useState<Sections>(() => readAll()[id] ?? {});
  const toggle = useCallback((section: string, open: boolean) => setSections(current => {
    const next = { ...current, [section]: open };
    const { [id]: _previous, ...others } = readAll();
    try { localStorage.setItem(KEY, JSON.stringify(Object.fromEntries([...Object.entries(others).slice(1 - REMEMBERED), [id, next]]))); } catch { /* remembered for this visit */ }
    return next;
  }), [id]);
  const isOpen = useCallback((section: string, byDefault = false) => sections[section] ?? byDefault, [sections]);
  return { isOpen, toggle };
}
