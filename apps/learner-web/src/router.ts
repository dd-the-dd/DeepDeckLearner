import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * A tiny History API router: every main screen and important sub-view has a
 * URL that survives reload, back/forward and bookmarks. Navigating only
 * changes what is displayed; it never starts or stops a job by itself.
 */

export type MainPage = 'play' | 'decks' | 'agents' | 'league' | 'competitions' | 'replays' | 'insights' | 'lab';

export type Route =
  | { page: 'play' | 'league' | 'insights' | 'settings' }
  /** The playbook lab: each step of the playbook agent, run by hand and timed. */
  | { page: 'lab' }
  | { page: 'decks'; deckId?: string }
  | { page: 'agents'; agentId?: string }
  | { page: 'competitions'; competitionId?: string }
  | { page: 'replays'; replayId?: string }
  /** Matchup analysis (Insights): the effect graph of two decks. */
  | { page: 'matchup'; deckA?: string; deckB?: string }
  /** A playable table, reconnected from its job; competitionId when opened from a competition. */
  | { page: 'table'; jobId: string; competitionId?: string }
  /** The read-only live viewer of a background batch. */
  | { page: 'live'; jobId: string };

const SIMPLE = new Set(['play', 'league', 'insights', 'settings', 'lab']);

function segment(value: string): string | null {
  try {
    const decoded = decodeURIComponent(value);
    return decoded && decoded.length <= 200 && !/[/\\]/.test(decoded) ? decoded : null;
  } catch { return null; }
}

/** Unknown or malformed paths fall back to Play. */
export function parseRoute(pathname: string): Route {
  const parts = pathname.split('/').filter(Boolean);
  const ids = parts.slice(1).map(segment);
  if (ids.some(id => id === null)) return { page: 'play' };
  const [head] = parts;
  const [a, b, c] = ids as string[];
  if (!head) return { page: 'play' };
  if (SIMPLE.has(head) && parts.length === 1) return { page: head as 'play' };
  if (head === 'insights' && parts[1] === 'matchup') {
    if (parts.length === 2) return { page: 'matchup' };
    if (parts.length === 4) return { page: 'matchup', deckA: b, deckB: c };
  }
  switch (head) {
    case 'decks': if (parts.length <= 2) return a ? { page: 'decks', deckId: a } : { page: 'decks' }; break;
    case 'agents': if (parts.length <= 2) return a ? { page: 'agents', agentId: a } : { page: 'agents' }; break;
    case 'replays': if (parts.length <= 2) return a ? { page: 'replays', replayId: a } : { page: 'replays' }; break;
    case 'competitions':
      if (parts.length <= 2) return a ? { page: 'competitions', competitionId: a } : { page: 'competitions' };
      if (parts.length === 4 && b === 'matches' && c) return { page: 'table', jobId: c, competitionId: a };
      break;
    case 'tables': if (parts.length === 2) return { page: 'table', jobId: a }; break;
    case 'live': if (parts.length === 2) return { page: 'live', jobId: a }; break;
  }
  return { page: 'play' };
}

const enc = encodeURIComponent;

export function routePath(route: Route): string {
  switch (route.page) {
    case 'decks': return route.deckId ? `/decks/${enc(route.deckId)}` : '/decks';
    case 'agents': return route.agentId ? `/agents/${enc(route.agentId)}` : '/agents';
    case 'competitions': return route.competitionId ? `/competitions/${enc(route.competitionId)}` : '/competitions';
    case 'replays': return route.replayId ? `/replays/${enc(route.replayId)}` : '/replays';
    case 'table': return route.competitionId ? `/competitions/${enc(route.competitionId)}/matches/${enc(route.jobId)}` : `/tables/${enc(route.jobId)}`;
    case 'live': return `/live/${enc(route.jobId)}`;
    case 'matchup': return route.deckA && route.deckB ? `/insights/matchup/${enc(route.deckA)}/${enc(route.deckB)}` : '/insights/matchup';
    default: return `/${route.page}`;
  }
}

/** The main screen a route belongs to (tables and the live viewer overlay Play or Competitions). */
export function routeMainPage(route: Route): MainPage | null {
  if (route.page === 'table') return route.competitionId ? 'competitions' : null;
  if (route.page === 'live' || route.page === 'settings') return null;
  if (route.page === 'matchup') return 'insights';
  return route.page;
}

export type Navigate = (route: Route, options?: { replace?: boolean }) => void;

type HistoryHost = Pick<Window, 'location' | 'history' | 'addEventListener' | 'removeEventListener'>;

/**
 * Current route plus a navigate function. Back/forward call `onPop` with the
 * route being left and the new one; returning false keeps the current URL
 * (for example when the user refuses to discard an unsaved draft).
 */
export function useRoute(onPop?: (next: Route, previous: Route) => boolean | void, host: HistoryHost = window): [Route, Navigate] {
  const [route, setRoute] = useState<Route>(() => parseRoute(host.location.pathname));
  const current = useRef(route);
  current.current = route;
  const navigate = useCallback<Navigate>((next, options) => {
    const path = routePath(next);
    if (path !== host.location.pathname) {
      if (options?.replace) host.history.replaceState(null, '', path);
      else host.history.pushState(null, '', path);
    }
    const parsed = parseRoute(path);
    current.current = parsed;
    setRoute(parsed);
  }, [host]);
  useEffect(() => {
    // Normalise unknown or legacy paths (for example "/") without adding history.
    const canonical = routePath(parseRoute(host.location.pathname));
    if (canonical !== host.location.pathname) host.history.replaceState(null, '', canonical);
  }, [host]);
  useEffect(() => {
    const pop = () => {
      const previous = current.current;
      const next = parseRoute(host.location.pathname);
      if (onPop?.(next, previous) === false) {
        // Refused (unsaved draft): put the address bar back where it was.
        host.history.pushState(null, '', routePath(previous));
        return;
      }
      current.current = next;
      setRoute(next);
    };
    host.addEventListener('popstate', pop);
    return () => host.removeEventListener('popstate', pop);
  }, [host, onPop]);
  return [route, navigate];
}
