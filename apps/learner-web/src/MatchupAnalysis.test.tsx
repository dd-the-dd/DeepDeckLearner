import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as api from './api';
import MatchupAnalysis from './MatchupAnalysis';
import type { MatchupGraph, MatchupReport } from './matchup-report';

vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), analyzeMatchup: vi.fn(), analyzeMatchupReport: vi.fn(), analyzeLines: vi.fn() }));
vi.mock('./MatchupGraph', () => ({ default: () => <div>graph canvas</div> }));

const decks = [
  { id: 'a', name: 'Dune Bullies', version: 9, format: 'legacy' },
  { id: 'b', name: 'Lands', version: 2, format: 'legacy' },
] as unknown as api.DeckSummary[];
const reach = (share: number) => ({ share, points: share / 2, cut: 1, of: 4 });
const lethalCurve = [0, 0, 0, 0.3, 0.6, 0.7, 0.8, 0.85, 0.9, 0.9];
const plan = (id: string, label: string) => ({
  id, rank: 1, label, curve: [0, 0.3, 0.6, 0.7, 0.8, 0.9], firstTurn: 2, turn50: 3, typicalTurn: 3, method: 'exact', cards: [],
  steps: [{ phase: 'deploy' as const, text: 'cast it' }], mana: { setup: '', deploy: '{B}' }, notes: [], kind: 'clock' as const,
  lethal: { kind: 'clock' as const, goal: label, bodies: [], perTurn: 12, burn: 0, cards: 0, firstHit: 1, offset: 2, curve: lethalCurve,
            method: 'exact', turn50: 5, typicalTurn: 5, text: `${label}, 12 dmg/turn → lethal T5 unopposed (2 hits)` },
});
const verdictOf = (speed: number | null, curve: number[], bestLine: MatchupReport['verdict']['me']['bestLine'], share: number, exposed: number,
                   extra: Partial<MatchupReport['verdict']['me']> = {}) => ({
  speed, lethalCurve: curve, consistency: curve[curve.length - 1], goldfish: { speed, curve, method: 'monteCarlo' },
  deploy: { speed: 2, curve: [0, 0.6, 0.8, 0.9, 0.95, 0.97] }, bestLine, advantages: [], locks: [],
  interaction: reach(share), vulnerability: reach(exposed), ...extra,
});
function report(onThePlay: boolean): MatchupReport {
  return {
    decks: { me: { id: 'a', name: 'Dune Bullies' }, opponent: { id: 'b', name: 'Lands' } }, onThePlay, horizon: 10, earlyTurns: [2, 3, 4], deployHorizon: 6,
    verdict: {
      me: verdictOf(4, [0, 0, 0.2, 0.6, 0.8, 0.9, 0.93, 0.95, 0.96, 0.97], { id: 'm1', label: 'Dreadnought / Torpor Orb', kind: 'clock', p: 0.8, turn50: 4, text: '' }, 0.61, 0.2, {
        advantages: [{ kind: 'clock', line: 'm1', turn: 2, p: 0.9, text: 'clock installed T2: Phyrexian Dreadnought, 12 dmg/turn → lethal T4 unopposed (2 hits)' }],
        locks: [{ line: 'o9', label: 'Blood Moon', kind: 'lock', assembled: 0.3, wins: 0.12, outs: 0.4, outLines: [], text: 'Blood Moon: 4 of your 20 lands only make {R} — outs: Karn (40% still kill by T10)' }],
      }),
      opponent: verdictOf(null, [0, 0, 0.1, 0.2, 0.3, 0.35, 0.4, 0.42, 0.45, 0.48], null, 0.2, 0.61),
    },
    plans: { me: [plan('m1', 'Dreadnought / Torpor Orb')], opponent: [plan('o1', 'Mole Man, Moloid Master')] },
    cards: {
      me: [
        { card: 'Self-Destruct', copies: 3, dropEarly: [0, 0, 0], turnShift: 0, cutValue: 0.06, cutEarly: [0, 0.04, 0.05], lines: [], cuts: ['o1'], cutBy: [], tone: 'good', reason: 'kills Mole Man: −6 pts of their win chance by T10' },
        { card: 'Orcish Bowmasters', copies: 1, dropEarly: [0, 0, 0], turnShift: 0.5, cutValue: 0.01, lines: [], cuts: ['o1'], cutBy: [], tone: 'bad', reason: 'kills Mole Man, Moloid Master (1 copy) only' },
      ],
      opponent: [],
    },
    slots: { me: [{ cards: ['Karn, Argent Defender', 'Torpor Orb'], dropEarly: [0.01, 0.02, 0.03], lines: ['m1'] }], opponent: [] },
    cuts: [{ side: 'me', card: 'Self-Destruct', line: 'o1', lineLabel: 'Mole Man, Moloid Master', pieces: ['Mole Man, Moloid Master'], target: 'Mole Man', effect: 'damage', weight: 1, text: 'kills Mole Man (2/1)', castTurn: 2, lineTurn: 3, inTime: true }],
  };
}
const graph: MatchupGraph = {
  decks: [{ id: 'a', name: 'Dune Bullies', side: 'me' }, { id: 'b', name: 'Lands', side: 'opponent' }],
  view: { graph: { nodes: [], edges: [] }, details: [{ side: 'opponent', resource: 'Lands in play', from: ['Exploration'], to: ['Field of the Dead'], relations: ['feeds'] }], images: {} },
  analysis: { coverage: { bySide: { me: { cards: 10, mapped: 9, unmapped: 1, noRules: [] } } } },
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.analyzeMatchup).mockResolvedValue(graph);
  vi.mocked(api.analyzeMatchupReport).mockImplementation(async (_a, _b, _f, play) => report(play ?? true));
});
afterEach(cleanup);

test('shows the side-by-side verdict and the server-computed card values', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  const verdict = await screen.findByRole('region', { name: 'Verdict' });
  expect(within(verdict).getByText('T4')).toBeInTheDocument();
  expect(within(verdict).getByText('not by T10')).toBeInTheDocument();
  expect(within(verdict).getByText(/clock installed T2: Phyrexian Dreadnought/)).toBeInTheDocument();
  expect(within(verdict).getByText(/Blood Moon: 4 of your 20 lands only make/)).toBeInTheDocument();
  expect(within(verdict).getAllByText('61%')).toHaveLength(2);
  expect(api.analyzeMatchupReport).toHaveBeenCalledWith('a', 'b', 'legacy', true);
  fireEvent.click(screen.getByRole('tab', { name: 'Cards' }));
  expect(screen.getAllByText('kills Mole Man, Moloid Master (1 copy) only').length).toBeGreaterThan(0);
  expect(screen.getByText(/Interchangeable cards/)).toBeInTheDocument();
  expect(screen.getAllByRole('columnheader', { name: 'T4' }).length).toBeGreaterThan(0);
  expect(screen.queryByText(/Lethal T/)).toBeNull();
  expect(screen.getAllByText('their T4 plan −5 pts').length).toBeGreaterThan(0);
  expect(screen.getAllByText('+0.5 turns').length).toBeGreaterThan(0);
});

test('the play / draw toggle refetches the report and the tabs switch views', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole('region', { name: 'Verdict' });
  fireEvent.click(screen.getByRole('radio', { name: 'On the draw' }));
  await waitFor(() => expect(api.analyzeMatchupReport).toHaveBeenLastCalledWith('a', 'b', 'legacy', false));
  expect(await screen.findByText(/Me · on the draw/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Interactions' }));
  expect(screen.getByText('kills Mole Man')).toBeInTheDocument();
  expect(screen.getByText('Takes 5 points off their chance to be ready by T4.')).toBeInTheDocument();
  expect(screen.getByText('In time: castable T2, the line comes T3.')).toBeInTheDocument();
  expect(screen.getByText('kills Mole Man (2/1)')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Synergies' }));
  expect(screen.getByText('Lands in play')).toBeInTheDocument();
  expect(screen.getByText(/counts or uses your lands/)).toBeInTheDocument();
  expect(screen.getByText(/puts lands into play/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Graph' }));
  expect(screen.getByText('graph canvas')).toBeInTheDocument();
  expect(screen.getByText(/9\/10 cards fully read/)).toBeInTheDocument();
});

test('opens on Plans and hides the Hands tab until it reads the opponent', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole('region', { name: 'Verdict' });
  expect(screen.getAllByRole('tab').map(t => t.textContent)).toEqual(['Plans', 'Cards', 'Interactions', 'Synergies', 'Graph']);
  expect(screen.getByRole('tab', { name: 'Plans' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.queryByRole('tab', { name: 'Hands' })).toBeNull();
  expect(api.analyzeLines).not.toHaveBeenCalled();
});

test('a Plans line card shows when the line is in play, the delay, and when the opponent is dead', async () => {
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  await screen.findByRole('region', { name: 'Verdict' });
  const card = screen.getAllByRole('listitem').find(li => li.textContent?.includes('Line in play'))!;
  expect(within(card).getByText('T2 · 30%')).toBeInTheDocument();
  expect(within(card).getByText('+2 turns')).toBeInTheDocument();
  expect(within(card).getByText('T4 · 30%')).toBeInTheDocument();
  // Ten turn columns: in play is searched up to T6, then shows a dash.
  expect(within(card).getAllByText('—')).toHaveLength(4);
  expect(within(card).getByText(/searched up to T6/)).toBeInTheDocument();
});

test('swapping the decks goes through the URL', async () => {
  const change = vi.fn();
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={change} onBack={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Swap decks' }));
  expect(change).toHaveBeenCalledWith('b', 'a');
});

test('with plan.versus, Plans lists the lines against the answers and opens one line card', async () => {
  const withVersus = report(true);
  const swords = { card: 'Swords to Plowshares', target: 'Phyrexian Dreadnought', timing: 'after' as const, outcome: 'big' as const, curve: [0, 0.2, 0.3, 0.4, 0.5], text: 'exiles Dreadnought' };
  const daze = { card: 'Daze', target: 'Karn, Argent Defender', timing: 'before' as const, outcome: 'slow' as const, curve: [0, 0.05, 0.1, 0.1, 0.1], text: 'counters Karn' };
  const thoughtseize = { card: 'Thoughtseize', target: 'Phyrexian Dreadnought', timing: 'before' as const, outcome: 'small' as const, curve: [0, 0.01, 0.016, 0.026, 0.033], text: 'Thoughtseize takes Phyrexian Dreadnought from your hand before it is cast' };
  // Science's real values (PR #189, f543847): Mono red bullies vs Mono-Black Tempo, on the play, line 1.
  withVersus.plans.me[0].versus = {
    horizon: 5, drop: [0.026, 0.146, 0.246, 0.316, 0.383], fatal: [0, 0, 0.011, 0.057, 0.076], cut: [0, 0.056, 0.155, 0.222, 0.283], bigCut: [0, 0.027, 0.058, 0.082, 0.104],
    delay: 2, delayText: 'Dreadnought attacks twice', cuts: [swords, daze, thoughtseize],
    misses: [{ card: 'Orcish Bowmasters', reason: "1 damage can't kill Karn, Argent Defender (1/3)" }],
    protections: [{ cards: ['Force of Will'], text: 'counters the removal', curve: [0.1, 0.2, 0.3, 0.3, 0.4], converts: 'big>slow' }],
  };
  withVersus.plans.me.push({ ...withVersus.plans.me[0], id: 'm2', rank: 2, label: 'Blood Moon', versus: {
    ...withVersus.plans.me[0].versus, fatal: null, delay: null, delayText: '', cut: [0, 0, 0, 0, 0], cuts: [], misses: [], protections: [],
  } });
  withVersus.versus = { me: { horizon: 5, anyFatal: [0, 0.013, 0.030, 0.075, 0.106], allCut: [0, 0.063, 0.117, 0.153, 0.178], samples: 4000,
    unread: [{ card: 'Massacre', reason: 'sweepers are not read yet' }] } };
  vi.mocked(api.analyzeMatchupReport).mockResolvedValue(withVersus);
  render(<MatchupAnalysis decks={decks} deckA="a" deckB="b" onChange={vi.fn()} onBack={vi.fn()} />);
  const row = await screen.findByRole('button', { name: /Dreadnought \/ Torpor Orb/ });
  // Lines that kill come before the ones with no kill of their own, whatever the margin.
  expect(within(screen.getByRole('list', { name: 'Your lines' })).getAllByRole('button')[0]).toBe(row);
  expect(row).toHaveTextContent('In play T1 earliest · T3 typical → +2 turns → Fatal T3 earliest · T4 typical');
  expect(row).toHaveTextContent('−21 pts');
  expect(within(row).getByTitle('Dreadnought attacks twice')).toHaveTextContent('+2 turns');
  expect(row).toHaveTextContent('Swords to Plowshares · 50%');
  expect(screen.getByRole('button', { name: /Blood Moon/ })).toHaveTextContent('no kill of its own by T5');
  expect(screen.getByText(/Some line is fatal by T5/)).toHaveTextContent('Some line is fatal by T5: 11%. Every line that lands is cut by T5: 18%.');
  expect(screen.getByRole('table')).toHaveTextContent('not read yet: sweepers are not read yet');
  expect(screen.getByRole('table')).toHaveTextContent('big cut · 50%');
  expect(screen.getByRole('table')).toHaveTextContent('no cut');
  expect(row).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(row);
  expect(row).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('button', { name: /^T5: in play 38%, fatal 7.6%, cut 28%, big cut 10%/ })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText("1 damage can't kill Karn, Argent Defender (1/3)")).toBeInTheDocument();
  expect(screen.getAllByText('before the next piece is cast')).toHaveLength(2);
  expect(screen.getAllByTitle(/Thoughtseize takes Phyrexian Dreadnought/).map(e => e.textContent)).toEqual(expect.arrayContaining([expect.stringContaining('small cut · 3.3%')]));
  expect(screen.getByText('big cut → slowed')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^T2:/ }));
  expect(screen.getByText('Their answers by T2')).toBeInTheDocument();
});
