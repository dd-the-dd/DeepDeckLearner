import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { parseRoute, routeMainPage, routePath, useRoute, type Route } from './router';

afterEach(() => { cleanup(); });

describe('route parsing', () => {
  const routes: Array<[string, Route]> = [
    ['/play', { page: 'play' }],
    ['/decks', { page: 'decks' }],
    ['/decks/localdeck-1', { page: 'decks', deckId: 'localdeck-1' }],
    ['/agents', { page: 'agents' }],
    ['/agents/programmatic-a', { page: 'agents', agentId: 'programmatic-a' }],
    ['/league', { page: 'league' }],
    ['/competitions', { page: 'competitions' }],
    ['/competitions/c1', { page: 'competitions', competitionId: 'c1' }],
    ['/competitions/c1/matches/job-9', { page: 'table', jobId: 'job-9', competitionId: 'c1' }],
    ['/tables/job-9', { page: 'table', jobId: 'job-9' }],
    ['/live/job-3', { page: 'live', jobId: 'job-3' }],
    ['/replays', { page: 'replays' }],
    ['/replays/batch-1-0001', { page: 'replays', replayId: 'batch-1-0001' }],
    ['/insights', { page: 'insights' }],
    ['/insights/matchup', { page: 'matchup' }],
    ['/insights/matchup/d1/d2', { page: 'matchup', deckA: 'd1', deckB: 'd2' }],
    ['/settings', { page: 'settings' }],
  ];

  it.each(routes)('%s round-trips', (path, route) => {
    expect(parseRoute(path)).toEqual(route);
    expect(routePath(route)).toBe(path);
  });

  it('encodes ids and falls back to Play for unknown or malformed paths', () => {
    expect(routePath({ page: 'decks', deckId: 'a b/c' })).toBe('/decks/a%20b%2Fc');
    expect(parseRoute('/decks/a%20b')).toEqual({ page: 'decks', deckId: 'a b' });
    for (const path of ['/', '', '/nope', '/decks/a/b', '/decks/%E0%A4%A', '/decks/a%2Fb', '/competitions/c1/oops/j', '/tables']) {
      expect(parseRoute(path)).toEqual({ page: 'play' });
    }
  });

  it('knows which main screen a route belongs to', () => {
    expect(routeMainPage({ page: 'decks', deckId: 'x' })).toBe('decks');
    expect(routeMainPage({ page: 'matchup', deckA: 'a', deckB: 'b' })).toBe('insights');
    expect(routeMainPage({ page: 'table', jobId: 'j', competitionId: 'c' })).toBe('competitions');
    expect(routeMainPage({ page: 'table', jobId: 'j' })).toBeNull();
    expect(routeMainPage({ page: 'settings' })).toBeNull();
  });
});

function Probe({ onPop, expose }: { onPop?: (next: Route, previous: Route) => boolean | void; expose: (go: ReturnType<typeof useRoute>[1]) => void }) {
  const [route, go] = useRoute(onPop);
  expose(go);
  return <p>{routePath(route)}</p>;
}

describe('useRoute', () => {
  it('normalises the URL, pushes and replaces entries, and follows back/forward', () => {
    window.history.replaceState(null, '', '/unknown');
    let go!: ReturnType<typeof useRoute>[1];
    render(<Probe expose={value => { go = value; }} />);
    expect(window.location.pathname).toBe('/play');
    const length = window.history.length;
    act(() => go({ page: 'decks', deckId: 'd1' }));
    expect(window.location.pathname).toBe('/decks/d1');
    expect(window.history.length).toBe(length + 1);
    act(() => go({ page: 'decks' }, { replace: true }));
    expect(window.history.length).toBe(length + 1);
    act(() => { window.history.replaceState(null, '', '/agents/a1'); window.dispatchEvent(new PopStateEvent('popstate')); });
    expect(screen.getByText('/agents/a1')).toBeInTheDocument();
  });

  it('keeps the current screen when back/forward is refused', () => {
    window.history.replaceState(null, '', '/decks');
    const onPop = vi.fn(() => false);
    render(<Probe onPop={onPop} expose={() => undefined} />);
    act(() => { window.history.replaceState(null, '', '/agents'); window.dispatchEvent(new PopStateEvent('popstate')); });
    expect(onPop).toHaveBeenCalledWith({ page: 'agents' }, { page: 'decks' });
    expect(screen.getByText('/decks')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/decks');
  });
});
