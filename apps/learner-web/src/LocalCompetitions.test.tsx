import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import CompetitionHistory, { CompetitionBuilder } from './LocalCompetitions';
import { BracketStage, RoundRobinMatrix } from './CompetitionBracket';
import { cardOf, partOf } from './competition-test-parts';
import * as api from './api';
import type { DeckSummary, LocalCompetition, ProgrammaticAgent } from './api';
import { agentChoices } from './agent-choices';

vi.mock('./api', async original => ({...await original<typeof import('./api')>(), createLocalCompetition: vi.fn(), loadCompetitionCards: vi.fn(), loadCompetitionPart: vi.fn(), loadLocalCompetition: vi.fn(), controlLocalCompetition: vi.fn(), retryCompetitionMatch: vi.fn(), endCompetitionMatch: vi.fn(), disqualifyCompetitionEntrant: vi.fn(), setCompetitionParallelMatches: vi.fn(), setCompetitionMatchLimit: vi.fn(), deleteLocalCompetition: vi.fn(), planLocalCompetition: vi.fn(), loadJob: vi.fn(), loadStatus: vi.fn(), loadDeckFolders: vi.fn(async () => ({similarity: 0.75, formats: []}))}));
/** The entrant's compact DeckPicker: open its typeahead and click the deck. */
function chooseDeck(label: string, name: string) { fireEvent.focus(screen.getByRole('combobox', {name: label})); fireEvent.click(screen.getByRole('option', {name: new RegExp(`^${name}`)})); }
/** Enter just the two plain pilots (Add all agents also enters their Playbook variants). */
function addTwo() { for (const id of ['pilot-a', 'pilot-b']) fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: id}}); }
/** Enter the two pilots and their Playbook variants (four entrants, no Playbook v2). */
function addFour() { for (const id of ['pilot-a', 'pilot-a::playbook', 'pilot-b', 'pilot-b::playbook']) fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: id}}); }
const agents = [{id: 'pilot-a', name: 'Tempo pilot', format: 'legacy', deckVersionIds: ['deck-a'], decks: [{id: 'deck-a', name: 'Delver', format: 'legacy', version: 1}]}, {id: 'pilot-b', name: 'Combo pilot', format: 'legacy', deckVersionIds: ['deck-b'], decks: [{id: 'deck-b', name: 'Sneak', format: 'legacy', version: 1}]}] as ProgrammaticAgent[];
const competition = {id: 'c1', name: 'My tournament', type: 'double', status: 'running', createdAt: '2026-10-19T00:00:00Z', entrants: [{id: 'p1', name: 'Tempo pilot', seed: 1}, {id: 'p2', name: 'Combo pilot', seed: 2}], matches: [{id: 'm1', stage: 'winners', round: 1, players: ['p1', 'p2'], status: 'playing', winner: null, score: null, jobId: 'j1', attempts: []}], activeJobId: 'j1', playSettings: {firstSeed: 0}, standings: [], parameters: {}, error: null} as unknown as LocalCompetition;
const plan: api.CompetitionPlan = {entrants: 13, format: 'legacy', matches: {min: 397, max: 397}, encounters: {min: 397, max: 397}, playoffMatchWins: 1, byes: 65,
  gamesPerMatch: {min: 2, max: 3}, games: {min: 794, max: 1191}, parallelMatches: 4,
  duration: {secondsPerMatch: 178, source: 'recent', sampleSize: 50, minSeconds: 17666, maxSeconds: 17666}};
/** The server's competitions; the page reads their parts. */
const whole = vi.fn<() => Promise<LocalCompetition>>();
const wholeList = vi.fn<() => Promise<LocalCompetition[]>>();
let lastWhole = competition;
const overviewReads = () => whole.mock.calls.length;
/** An action whose confirmed answer is also what the server says from then on. */
const answers = (updated: LocalCompetition) => async () => { whole.mockResolvedValue(updated); return updated; };
const open = (panel: 'Settings' | 'Details') => screen.findByRole('button', {name: panel}).then(button => fireEvent.click(button));
beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(api.loadCompetitionCards).mockImplementation(async () => (await wholeList()).map(cardOf));
  vi.mocked(api.loadCompetitionPart).mockImplementation(async (_id, part) => { if (part === 'overview') lastWhole = await whole(); return partOf(lastWhole, part) as never; });
  vi.mocked(api.createLocalCompetition).mockResolvedValue(competition);
  wholeList.mockResolvedValue([competition]);
  whole.mockResolvedValue(competition);
  vi.mocked(api.planLocalCompetition).mockResolvedValue(plan);
});

test('Swiss → playoffs asks for Swiss rounds and a top cut, and checks both', async () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: 'swiss_cut'}});
  expect(within(screen.getByLabelText('Competition format')).getByRole('option', {name: 'Swiss → playoffs'})).toBeInTheDocument();
  expect(screen.getByText(/Swiss standings seed a single-elimination bracket/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Swiss rounds'), {target: {value: '15'}});
  // Add all agents enters 14 entrants (two pilots, each plain and in six Playbook variants): at most 14 rounds.
  expect(screen.getAllByText('Choose a whole number of Swiss rounds from 1 to 14.').length).toBeGreaterThan(0);
  fireEvent.change(screen.getByLabelText('Swiss rounds'), {target: {value: '3'}});
  fireEvent.change(screen.getByLabelText('Playoff qualifiers'), {target: {value: '4'}});
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({type: 'swiss_cut', rounds: 3, cut: 4, playoff_wins: 1, reseed: true, seed_advantage: true});
});

test('group playoffs explain first-to-four and submit reseeding and opening advantage', async () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: 'groups_cut'}});
  fireEvent.change(screen.getByLabelText('Playoff match wins to advance'), {target: {value: '4'}});
  expect(screen.getByText('Best of 7 matches')).toBeInTheDocument();
  const help = screen.getByRole('button', {name: 'Help: Playoff match wins to advance'});
  fireEvent.keyDown(help, {key: 'Enter'});
  expect(screen.getByRole('tooltip')).toHaveTextContent('four wins means a best-of-seven');
  fireEvent.keyDown(help, {key: 'Escape'});
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({type: 'groups_cut', groups: 2, qualifiers_per_group: 1, playoff_wins: 4, reseed: true, seed_advantage: true});
});

test('player entries use local decks, allow another human, and preserve AI mastered pools', async () => {
  const decks = agents.flatMap(a => a.decks) as DeckSummary[];
  render(<CompetitionBuilder agents={agents} decks={decks} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  fireEvent.click(screen.getAllByRole('button', {name: 'Player'})[0]);
  expect(screen.getAllByRole('button', {name: 'Player'})[1]).toBeEnabled();
  expect(screen.getByRole('button', {name: 'Browse'})).toBeInTheDocument();
  chooseDeck('Entrant 1 deck', 'Delver');
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {kind: 'human', agent_id: '', deck_id: 'deck-a', name: 'You'},
    {agent_id: 'pilot-b', deck_id: 'random', name: 'Combo pilot'},
  ]);
});

test('an all-human competition needs no agent and retains each player name and deck',async()=>{
  const decks=agents.flatMap(agent=>agent.decks) as DeckSummary[];
  render(<CompetitionBuilder agents={[]} decks={decks} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()}/>);
  for(let index=1;index<=2;index++){
    fireEvent.change(screen.getByLabelText('Add an entrant'),{target:{value:'human'}});
    fireEvent.change(screen.getByLabelText(`Entrant ${index} name`),{target:{value:index===1?'Dérick':'Alex'}});
    chooseDeck(`Entrant ${index} deck`, index===1?'Delver':'Sneak');
  }
  expect(screen.getAllByRole('button',{name:'Player'})).toHaveLength(2);
  fireEvent.click(screen.getByRole('button',{name:'Start competition'}));
  await waitFor(()=>expect(api.createLocalCompetition).toHaveBeenCalledOnce());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {kind:'human',agent_id:'',deck_id:'deck-a',name:'Dérick'},
    {kind:'human',agent_id:'',deck_id:'deck-b',name:'Alex'},
  ]);
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].match_timeout_seconds).toBeNull();
});

test('human competition defaults are untimed while explicit limits survive participant changes',()=>{
  render(<CompetitionBuilder agents={agents} decks={agents.flatMap(a=>a.decks) as DeckSummary[]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button',{name:'Add all agents'}));
  const limit=()=>screen.getByLabelText('Match safety limit');
  expect(limit()).toHaveValue('1200');
  fireEvent.click(screen.getAllByRole('button',{name:'Player'})[0]);
  expect(limit()).toHaveValue('');
  fireEvent.change(limit(),{target:{value:'180'}});
  fireEvent.click(screen.getAllByRole('button',{name:'AI'})[0]);
  expect(limit()).toHaveValue('180');
  fireEvent.click(screen.getAllByRole('button',{name:'Player'})[0]);
  expect(limit()).toHaveValue('180');
  fireEvent.change(limit(),{target:{value:''}});
  fireEvent.click(screen.getAllByRole('button',{name:'AI'})[0]);
  expect(limit()).toHaveValue('1200');
  fireEvent.click(screen.getAllByRole('button',{name:'Player'})[0]);
  expect(limit()).toHaveValue('');
});

test('preparing a match explains the cold start without offering another launch',async()=>{
  whole.mockResolvedValue({...competition,matches:[{...competition.matches[0],status:'dispatching'}],activeJobId:null});
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>);
  expect(within(await screen.findByRole('region', {name: 'Now playing'})).getByText('Preparing table…')).toBeInTheDocument();
  expect(screen.getByText(/Preparing decks and Oracle rules/)).toHaveAttribute('role','status');
  expect(screen.queryByRole('button',{name:/Play match/})).toBeNull();
});

test('interrupted attempts retain a direct replay link after the competition pauses',async()=>{
  const replay=vi.fn();
  whole.mockResolvedValue({...competition,status:'paused',activeJobId:null,matches:[{...competition.matches[0],status:'error',attempts:[{replayId:'partial-game',error:'The table was closed.'}]}]});
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={replay}/>);
  const attention = within(await screen.findByRole('region', {name: 'Needs attention'}));
  expect(attention.getByText('The table was closed.')).toBeInTheDocument();
  fireEvent.click(attention.getByText('Interrupted attempts & recordings'));
  fireEvent.click(attention.getByRole('button',{name:'Replay interrupted attempt 1'}));
  expect(replay).toHaveBeenCalledWith('partial-game');
  expect(api.controlLocalCompetition).not.toHaveBeenCalled();
});

test('Commander uses four-player compatible formats and a real Commander agent pool', async () => {
  // Pilots with their own playbook: "Add all agents" adds no "· Playbook" variant next to them.
  const commander = agents.map(agent => ({...agent, format: 'commander', strategyGraph: {playbook: {enabled: true}}, decks: agent.decks.map(deck => ({...deck, format: 'commander'}))})) as unknown as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={commander} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Game format'), {target: {value: 'commander'}});
  expect(screen.getByLabelText('Competition format').querySelectorAll('option')).toHaveLength(4);
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  expect(screen.getByRole('alert')).toHaveTextContent('Commander needs at least four');
  expect(api.createLocalCompetition).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({format: 'commander', type: 'single'});
});

test.each([false, true])('five-player Commander season supports equal real matches or optional three-point byes: %s', async flexible => {
  const commander = Array.from({length:5}, (_, index) => ({...agents[0], id:`commander-${index}`, name:`Commander ${index}`, format:'commander', strategyGraph:{playbook:{enabled:true}}, decks:agents[0].decks.map(deck=>({...deck,format:'commander'}))})) as unknown as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={commander} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Game format'), {target:{value:'commander'}});
  fireEvent.change(screen.getByLabelText('Competition format'), {target:{value:'random_season'}});
  fireEvent.click(screen.getByRole('button', {name:'Add all agents'}));
  expect(screen.getByLabelText('Season matches per player')).toHaveValue(4);
  expect(screen.getByLabelText('Commander season plan')).toHaveTextContent('5 four-player matches · 0 awarded byes');
  if (flexible) {
    fireEvent.change(screen.getByLabelText('Season matches per player'), {target:{value:'3'}});
    fireEvent.click(screen.getByRole('button', {name:'Start competition'}));
    expect(screen.getByRole('alert')).toHaveTextContent('choose a multiple of 4');
    expect(api.createLocalCompetition).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('Allow season byes'));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByLabelText('Commander season plan')).toHaveTextContent('3 four-player matches · 3 awarded byes');
  }
  fireEvent.click(screen.getByRole('button', {name:'Start competition'}));
  await waitFor(()=>expect(api.createLocalCompetition).toHaveBeenCalledOnce());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({format:'commander', type:'random_season', rounds:flexible?3:4, allow_season_byes:flexible});
});

test('competition setup offers Engine start without launching a competition', async () => {
  const start = vi.fn().mockResolvedValue(undefined);
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready={false} onStartEngine={start} onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'Start game engine'}));
  await waitFor(() => expect(start).toHaveBeenCalledOnce());
  expect(api.createLocalCompetition).not.toHaveBeenCalled();
  expect(screen.getByRole('button', {name: 'Start competition'})).toBeEnabled();
});

test.each([true,false])('a pending Engine status is checked before creating a competition: healthy=%s',async healthy=>{
  vi.mocked(api.loadStatus).mockResolvedValue({engine:{healthy,url:'http://127.0.0.1:8787'}} as api.CapabilityStatus);
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready={false} onCreated={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button',{name:'Add all agents'}));
  fireEvent.click(screen.getByRole('button',{name:'Start competition'}));
  await waitFor(()=>expect(api.loadStatus).toHaveBeenCalledOnce());
  if(healthy) await waitFor(()=>expect(api.createLocalCompetition).toHaveBeenCalledOnce());
  else {
    expect(await screen.findByRole('alert')).toHaveTextContent('No competition was created.');
    expect(api.createLocalCompetition).not.toHaveBeenCalled();
  }
});
afterEach(() => {cleanup(); vi.useRealTimers();});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => {resolve = done;});
  return {promise, resolve};
}

test('round-robin matrix reverses scores by row, separates legs and excludes playoffs and byes', () => {
  const replay = vi.fn();
  const match = {...competition.matches[0], stage: 'round_robin', status: 'done' as const, winner: 'p1', score: [2, 1], replayId: 'replay-one'};
  const draw = {...match, id: 'm2', round: 2, players: ['p2', 'p1'], winner: null, score: [1, 1], replayId: null};
  const pending = {...match, id: 'm3', round: 3, status: 'ready' as const, score: null, winner: null, replayId: null};
  render(<RoundRobinMatrix competition={{...competition, matches: [match, draw, pending, {...match, id: 'playoff', stage: 'winners', score: [9, 0]}, {...match, id: 'bye', players: ['p1', null], status: 'bye'}]}} onReplays={replay} />);
  const win = screen.getByRole('button', {name: 'Tempo pilot against Combo pilot, round 1: Win 2–1. Watch replay'});
  expect(screen.getByRole('button', {name: 'Combo pilot against Tempo pilot, round 1: Loss 1–2. Watch replay'})).toBeInTheDocument();
  expect(screen.getAllByText('Draw 1–1')).toHaveLength(2);
  expect(screen.getAllByText('Not played')).toHaveLength(2);
  expect(screen.queryByText('Win 9–0')).not.toBeInTheDocument();
  expect(screen.getAllByLabelText('Same entrant')).toHaveLength(2);
  fireEvent.click(win);
  expect(replay).toHaveBeenCalledWith('replay-one');
  expect(screen.getByRole('region', {name: 'Round-robin results'})).toHaveAttribute('tabindex', '0');
});

test('matrix never invents game scores and identifies live and interrupted matches', () => {
  render(<RoundRobinMatrix competition={{...competition, matches: [
    {...competition.matches[0], stage: 'round_robin', status: 'done', winner: 'p2', score: null},
    {...competition.matches[0], id: 'live', stage: 'round_robin'},
    {...competition.matches[0], id: 'error', stage: 'round_robin', status: 'error'},
  ]}} onReplays={vi.fn()} />);
  expect(screen.getByText('Win')).toBeInTheDocument();
  expect(screen.getByText('Loss')).toBeInTheDocument();
  expect(screen.getAllByText('Live')).toHaveLength(2);
  expect(screen.getAllByText('Needs attention')).toHaveLength(2);
});

test('ten real formats, any number of entrants, only mastered decks, and no implicit fixed seed', async () => {
  const created = vi.fn(); render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={created} />);
  expect(screen.getByLabelText('Competition format').querySelectorAll('option')).toHaveLength(10);
  addTwo();
  fireEvent.focus(screen.getByRole('combobox', {name: 'Entrant 1 deck'}));
  expect(screen.getByRole('listbox').textContent).toContain('Random from mastered decks');
  expect(screen.getByRole('listbox').textContent).toContain('Delver');
  expect(screen.getByRole('listbox').textContent).toContain('Sneak'); // Deck first: every mastered deck, then its agents.
  fireEvent.blur(screen.getByRole('combobox', {name: 'Entrant 1 deck'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(created).toHaveBeenCalledWith(competition));
  const payload = vi.mocked(api.createLocalCompetition).mock.calls[0][0];
  expect(payload.type).toBe('single'); expect(payload.seed).toBeUndefined();
  expect(payload.entrants).toEqual([{agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot'}, {agent_id: 'pilot-b', deck_id: 'random', name: 'Combo pilot'}]);
});

test('round-robin qualification parameters and removal are sent to organizer', async () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addFour();
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: 'round_robin_cut'}});
  fireEvent.change(screen.getByLabelText('Round-robin legs'), {target: {value: '2'}});
  fireEvent.change(screen.getByLabelText('Playoff qualifiers'), {target: {value: '3'}});
  fireEvent.click(screen.getByRole('button', {name: 'Remove entrant 4'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({type: 'round_robin_cut', legs: 2, cut: 3});
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toHaveLength(3);
});

test('history opens classic bracket and live viewer, pausing is a separate action', async () => {
  const watch = vi.fn(); const job = {id: 'j1', status: 'running'} as api.Job;
  vi.mocked(api.loadJob).mockResolvedValue(job);
  vi.mocked(api.controlLocalCompetition).mockImplementation(answers({...competition, status: 'pausing'}));
  render(<CompetitionHistory onCreate={vi.fn()} onWatch={watch} onReplays={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', {name: /My tournament/}));
  expect(await screen.findByText('Winners bracket')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Watch live: Tempo pilot vs Combo pilot'}));
  await waitFor(() => expect(watch).toHaveBeenCalledWith(job));
  expect(api.controlLocalCompetition).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: 'Pause'}));
  await waitFor(() => expect(api.controlLocalCompetition).toHaveBeenCalledWith('c1', 'pause'));
  expect(await screen.findByText('Finishing the current match before pausing…')).toBeInTheDocument();
});

test.each(['playing', 'done'] as const)('history counts individual series matches while a series is %s', async status => {
  const seriesGames = [1, 2, 3].map(index => ({winner: 'p1', score: null, replayId: `series-${index}`}));
  wholeList.mockResolvedValue([{
    ...competition,
    matches: [
      {...competition.matches[0], id: 'group', stage: 'groups', status: 'done'},
      {...competition.matches[0], id: 'final', stage: 'winners', status, seriesGames},
      {...competition.matches[0], id: 'bye', status: 'bye'},
      {...competition.matches[0], id: 'skipped', status: 'skipped'},
    ],
  }]);
  render(<CompetitionHistory onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  const card = await screen.findByRole('button', {name: /My tournament/});
  expect(card).toHaveTextContent(`${status === 'done' ? 2 : 1} encounter${status === 'done' ? 's' : ''} completed`);
  expect(card).toHaveTextContent('4 matches played');
});

test('paused error is visible, completed results remain and resume is explicit', async () => {
  whole.mockResolvedValue({...competition, status: 'paused', error: 'Engine action failed', activeJobId: null});
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Engine action failed');
  expect(screen.getByRole('button', {name: 'Resume'})).toBeInTheDocument();
  expect(api.controlLocalCompetition).not.toHaveBeenCalled();
});

test('a poll started before pause cannot overwrite its confirmed response', async () => {
  vi.useFakeTimers();
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await act(async () => {});
  expect(screen.getByText('Winners bracket')).toBeInTheDocument();
  const oldRead = deferred<LocalCompetition>();
  whole.mockReturnValueOnce(oldRead.promise);
  await act(async () => {await vi.advanceTimersByTimeAsync(2000);});
  expect(overviewReads()).toBe(2);
  vi.mocked(api.controlLocalCompetition).mockImplementation(answers({...competition, status: 'pausing'}));
  await act(async () => {fireEvent.click(screen.getByRole('button', {name: 'Pause'}));});
  expect(screen.getByText('Finishing the current match before pausing…')).toBeInTheDocument();
  await act(async () => {oldRead.resolve(competition);});
  expect(screen.getByText('Finishing the current match before pausing…')).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: 'Pause'})).not.toBeInTheDocument();
});

test('polling during a pending control does not replace the last confirmed status', async () => {
  vi.useFakeTimers();
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await act(async () => {});
  const pause = deferred<LocalCompetition>();
  vi.mocked(api.controlLocalCompetition).mockReturnValueOnce(pause.promise);
  whole.mockResolvedValue({...competition, status: 'paused', activeJobId: null});
  fireEvent.click(screen.getByRole('button', {name: 'Pause'}));
  await act(async () => {await vi.advanceTimersByTimeAsync(2000);});
  expect(overviewReads()).toBe(2);
  expect(screen.queryByRole('button', {name: 'Resume'})).not.toBeInTheDocument();
  whole.mockResolvedValue({...competition, status: 'pausing'});
  await act(async () => {pause.resolve({...competition, status: 'pausing'});});
  expect(screen.getByText('Finishing the current match before pausing…')).toBeInTheDocument();
});

test('successful background reads do not erase an unconfirmed control error', async () => {
  vi.useFakeTimers();
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await act(async () => {});
  vi.mocked(api.controlLocalCompetition).mockRejectedValueOnce(new Error('Connection lost'));
  await act(async () => {fireEvent.click(screen.getByRole('button', {name: 'Pause'}));});
  expect(screen.getByRole('alert')).toHaveTextContent('Connection lost');
  expect(screen.getByRole('alert')).toHaveTextContent('The change is not confirmed');
  await act(async () => {await vi.advanceTimersByTimeAsync(2000);});
  // The first read, the one after the failed change, and a poll.
  expect(overviewReads()).toBe(3);
  expect(screen.getByRole('alert')).toHaveTextContent('Connection lost');
  vi.mocked(api.controlLocalCompetition).mockResolvedValueOnce({...competition, status: 'pausing'});
  await act(async () => {fireEvent.click(screen.getByRole('button', {name: 'Pause'}));});
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('leaving a pending control cannot reopen its old detail or leave controls busy', async () => {
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await screen.findByText('Winners bracket');
  const pause = deferred<LocalCompetition>();
  vi.mocked(api.controlLocalCompetition).mockReturnValueOnce(pause.promise);
  fireEvent.click(screen.getByRole('button', {name: 'Pause'}));
  fireEvent.click(screen.getByRole('button', {name: /All competitions/}));
  await screen.findByRole('heading', {name: 'Your competitions'});
  await act(async () => {pause.resolve({...competition, status: 'pausing'});});
  expect(screen.queryByText('Winners bracket')).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', {name: /My tournament/}));
  expect(await screen.findByRole('button', {name: 'Pause'})).toBeEnabled();
});

test('a failed history load is not presented as an empty library and can be retried', async () => {
  wholeList.mockRejectedValueOnce(new Error('History unavailable'));
  render(<CompetitionHistory onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Saved competitions could not be loaded');
  expect(screen.queryByText('Let your agents compete.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Retry loading'}));
  expect(await screen.findByRole('button', {name: /My tournament/})).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('failed detail refresh retains standings and recovers on the next read', async () => {
  vi.useFakeTimers();
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await act(async () => {});
  whole.mockRejectedValueOnce(new Error('Refresh unavailable'));
  await act(async () => {await vi.advanceTimersByTimeAsync(2000);});
  expect(screen.getByRole('alert')).toHaveTextContent('Previously loaded results remain visible');
  expect(screen.getByText('Winners bracket')).toBeInTheDocument();
  await act(async () => {await vi.advanceTimersByTimeAsync(2000);});
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test.each(['swiss', 'round_robin_cut'])('%s defaults adapt to a two-entrant field', async kind => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: kind}});
  expect(screen.getByLabelText(kind === 'swiss' ? 'Swiss rounds' : 'Playoff qualifiers')).toHaveValue(kind === 'swiss' ? 1 : 2);
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject(kind === 'swiss' ? {rounds: 1} : {cut: 2});
});

test('removing entrants preserves an explicit cut and requires fixing it before launch', () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addFour();
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: 'round_robin_cut'}});
  fireEvent.change(screen.getByLabelText('Playoff qualifiers'), {target: {value: '3'}});
  fireEvent.change(screen.getByLabelText('Playoff qualifiers'), {target: {value: '4'}});
  fireEvent.click(screen.getByRole('button', {name: 'Remove entrant 4'}));
  expect(screen.getByLabelText('Playoff qualifiers')).toHaveValue(4);
  expect(screen.getByRole('status')).toHaveTextContent('Choose between 2 and 3 playoff qualifiers.');
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  expect(screen.getByRole('alert')).toHaveTextContent('Choose between 2 and 3 playoff qualifiers.');
  expect(api.createLocalCompetition).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Playoff qualifiers'), {target: {value: '3'}});
  expect(screen.getByRole('button', {name: 'Start competition'})).toBeEnabled();
});

test('season rounds and playoff qualifiers can be cleared, replaced and submitted as numbers', async()=>{
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()}/>);
  addFour();
  fireEvent.change(screen.getByLabelText('Competition format'),{target:{value:'random_season_cut'}});
  const cut=screen.getByLabelText('Playoff qualifiers');
  const rounds=screen.getByLabelText('Season rounds');
  expect(cut).toHaveAttribute('step','1');
  expect(rounds).toHaveAttribute('step','1');
  fireEvent.change(cut,{target:{value:''}});
  expect(cut).toHaveValue(null);
  fireEvent.click(screen.getByRole('button',{name:'Start competition'}));
  expect(screen.getByRole('alert')).toHaveTextContent('Choose between 2 and 4 playoff qualifiers.');
  expect(screen.getByRole('button',{name:'Start competition'})).toHaveAccessibleDescription('Choose between 2 and 4 playoff qualifiers.');
  fireEvent.change(cut,{target:{value:'3'}});
  fireEvent.change(rounds,{target:{value:''}});
  expect(rounds).toHaveValue(null);
  fireEvent.click(screen.getByRole('button',{name:'Start competition'}));
  expect(screen.getByRole('alert')).toHaveTextContent('Choose 1 to 100 season rounds.');
  fireEvent.change(rounds,{target:{value:'12'}});
  expect(rounds).toHaveValue(12);
  fireEvent.click(screen.getByRole('button',{name:'Start competition'}));
  await waitFor(()=>expect(api.createLocalCompetition).toHaveBeenCalledOnce());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0]).toMatchObject({
    type:'random_season_cut',cut:3,rounds:12,ai_speed:'1ms',max_turns:60,match_timeout_seconds:1200,
  });
});

test.each([
  ['round_robin', 'Round-robin legs', '1.5'],
  ['round_robin', 'Round-robin legs', '0'],
  ['swiss', 'Swiss rounds', '3'],
  ['loss_limit', 'Losses before elimination', '101'],
])('invalid %s parameter %s=%s cannot launch', (kind, field, value) => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: kind}});
  fireEvent.change(screen.getByLabelText(field), {target: {value}});
  expect(screen.getByRole('button', {name: 'Start competition'})).toBeEnabled();
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveFocus();
  expect(api.createLocalCompetition).not.toHaveBeenCalled();
});

test('the form shows the size the backend computes before starting', async () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  fireEvent.change(screen.getByLabelText('Competition format'), {target: {value: 'round_robin_cut'}});
  fireEvent.change(screen.getByLabelText('Round-robin legs'), {target: {value: '5'}});
  const size = await screen.findByLabelText('Competition size');
  expect(size).toHaveTextContent('397 matches · 794–1,191 games (best of 3) · about 4 h 54 min');
  expect(size).toHaveTextContent('average of your last 50 competition matches (178 s each), with 4 matches at a time');
  expect(size).toHaveTextContent('65 byes are not played.');
  await waitFor(() => expect(vi.mocked(api.planLocalCompetition).mock.calls.at(-1)?.[0]).toMatchObject({type: 'round_robin_cut', legs: 5, cut: 2, entrants: [{}, {}]}));
});

test('the size estimate labels its default duration', async () => {
  vi.mocked(api.planLocalCompetition).mockResolvedValue({...plan, byes: 0, duration: {...plan.duration, source: 'default', sampleSize: 0, secondsPerMatch: 150}});
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  expect(await screen.findByLabelText('Competition size')).toHaveTextContent('Default estimate of 150 s per match');
});

test('Delete asks for confirmation in the shared panel, then returns to the list', async () => {
  const select = vi.fn();
  vi.mocked(api.deleteLocalCompetition).mockResolvedValue({id: 'c1', deleted: true, kept: ['replays', 'statistics']});
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} onSelect={select} />);
  await open('Settings');
  fireEvent.click(await screen.findByRole('button', {name: 'Delete'}));
  const dialog = screen.getByRole('alertdialog', {name: 'Delete “My tournament”?'});
  expect(dialog).toHaveTextContent('This cannot be undone.');
  expect(dialog).toHaveTextContent('Replays of finished games, favourites and statistics are kept.');
  expect(dialog).toHaveTextContent('its running matches are stopped');
  fireEvent.click(screen.getByRole('button', {name: 'Cancel'}));
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  expect(api.deleteLocalCompetition).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: 'Delete'}));
  fireEvent.click(screen.getByRole('button', {name: 'Delete permanently'}));
  await waitFor(() => expect(api.deleteLocalCompetition).toHaveBeenCalledWith('c1', false));
  await waitFor(() => expect(select).toHaveBeenCalledWith(''));
  expect(await screen.findByText('Your competitions')).toBeInTheDocument();
});

test('a live human match needs an explicit stop before deleting', async () => {
  vi.mocked(api.deleteLocalCompetition).mockRejectedValueOnce(new api.ApiError('A player is at a table.', 409)).mockResolvedValue({id: 'c1', deleted: true, kept: []});
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await open('Settings');
  fireEvent.click(await screen.findByRole('button', {name: 'Delete'}));
  fireEvent.click(screen.getByRole('button', {name: 'Delete permanently'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('A player is playing a match');
  fireEvent.click(screen.getByRole('button', {name: 'Stop the match and delete'}));
  await waitFor(() => expect(api.deleteLocalCompetition).toHaveBeenLastCalledWith('c1', true));
});

test('entrants use the shared agent picker: a pilot and its Playbook variant can both enter', async () => {
  const field = [
    {...agents[0], revision: 3},
    {id: 'gone', name: 'Lost pilot', format: 'legacy', revision: 1, deckVersionIds: ['deck-x'], decks: [{id: 'deck-x', name: 'Missing', format: 'legacy', version: 1, unavailable: true}]},
  ] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  const add = screen.getByLabelText('Add an entrant');
  expect(within(add).getByRole('option', {name: 'Tempo pilot · Playbook · r3'})).toBeInTheDocument();
  expect(screen.getAllByRole('option', {name: 'Lost pilot · r1 · unavailable'})[0]).toBeDisabled();
  // Add an entrant and Default agent list the same agents as every other agent picker.
  const values = (options: HTMLElement[]) => (options as HTMLOptionElement[]).map(o => o.value).filter(v => v && !['human', 'random', 'automatic'].includes(v));
  const shared = agentChoices(field, {format: 'legacy'}).map(choice => choice.value);
  expect(values(within(add).getAllByRole('option'))).toEqual(shared);
  expect(values(within(screen.getByLabelText('Default agent')).getAllByRole('option'))).toEqual(shared);
  fireEvent.change(add, {target: {value: 'pilot-a'}});
  fireEvent.change(add, {target: {value: 'pilot-a::playbook'}});
  expect(screen.getByLabelText('Entrant 2 name')).toHaveValue('Tempo pilot · Playbook');
  expect(screen.getByLabelText('Entrant 2 agent')).toHaveValue('pilot-a::playbook');
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot'},
    {agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot · Playbook', playbook: true},
  ]);
});

test('Add all agents enters every pilot and its Playbook variants, and names agents left out', () => {
  const field = [...agents, {id: 'gone', name: 'Lost pilot', format: 'legacy', revision: 1, deckVersionIds: ['deck-x'], decks: [{id: 'deck-x', name: 'Missing', format: 'legacy', version: 1, unavailable: true}]}] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'Add all agents'}));
  expect(Array.from({length: 14}, (_, i) => i + 1).map(i => (screen.getByLabelText(`Entrant ${i} name`) as HTMLInputElement).value)).toEqual(['Tempo pilot', 'Tempo pilot · Playbook', 'Tempo pilot · Playbook v2', 'Tempo pilot · Playbook v3.1', 'Tempo pilot · Playbook v3.2', 'Tempo pilot · Playbook v5 known deck 10s', 'Tempo pilot · Playbook v5 guessed deck 10s', 'Combo pilot', 'Combo pilot · Playbook', 'Combo pilot · Playbook v2', 'Combo pilot · Playbook v3.1', 'Combo pilot · Playbook v3.2', 'Combo pilot · Playbook v5 known deck 10s', 'Combo pilot · Playbook v5 guessed deck 10s']);
  expect(screen.queryByLabelText('Entrant 15 name')).toBeNull();
  expect(screen.getByText('Not added, no available deck: Lost pilot.')).toBeInTheDocument();
});

test('Add N random decks draws distinct legal decks not entered yet, each with the Default agent, reproducibly with a seed', () => {
  sessionStorage.clear();
  const library = Array.from({length: 6}, (_, i) => ({id: `deck-${i}`, name: `Deck ${i}`, format: 'legacy', version: 1})) as DeckSummary[];
  const field = [formatPilot([...library, broken])] as ProgrammaticAgent[];
  const names = () => screen.queryAllByLabelText(/^Entrant \d+ name$/).map(input => (input as HTMLInputElement).value);
  const draw = () => {
    render(<CompetitionBuilder agents={field} decks={[...library, broken]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
    fireEvent.click(screen.getByText('Playtest settings'));
    fireEvent.change(screen.getByLabelText('Shuffle seed'), {target: {value: '7'}});
    fireEvent.change(screen.getByLabelText('Number of random decks'), {target: {value: '3'}});
    fireEvent.click(screen.getByRole('button', {name: 'Add 3 random decks'}));
    return names();
  };
  const first = draw();
  expect(first).toHaveLength(3);
  expect(new Set(first).size).toBe(3);
  expect(first.every(name => /^Legacy pilot · Playbook v2 · Deck \d$/.test(name))).toBe(true);
  cleanup();
  expect(draw()).toEqual(first);
  fireEvent.change(screen.getByLabelText('Number of random decks'), {target: {value: '20'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add 20 random decks'}));
  // Six decks in all: the deck that cannot be made legal is never drawn, and none enters twice.
  expect(names()).toHaveLength(6);
  expect(new Set(names()).size).toBe(6);
  expect(names().some(name => name.includes('Oops'))).toBe(false);
  expect(screen.getByText('Only 3 decks were not entered yet.')).toBeInTheDocument();
});

test('with deck tags chosen, only decks carrying one of them enter, now or drawn at the start', async () => {
  sessionStorage.clear();
  const library = Array.from({length: 6}, (_, i) => ({id: `deck-${i}`, name: `Deck ${i}`, format: 'legacy', version: 1, tags: i < 2 ? ['meta'] : i === 2 ? ['fun'] : []})) as unknown as DeckSummary[];
  render(<CompetitionBuilder agents={[formatPilot(library)] as ProgrammaticAgent[]} decks={library} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  const names = () => screen.queryAllByLabelText(/^Entrant \d+ name$/).map(input => (input as HTMLInputElement).value.replace(/.* · /, '')).sort();
  fireEvent.click(within(screen.getByRole('group', {name: 'Deck tags'})).getByRole('button', {name: 'meta'}));
  fireEvent.change(screen.getByLabelText('Number of random decks'), {target: {value: '5'}});
  fireEvent.click(screen.getByRole('button', {name: 'Add 5 random decks'}));
  expect(names()).toEqual(['Deck 0', 'Deck 1']);
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalledWith(expect.objectContaining({deck_tags: ['meta']})));
});

test('a new Default agent takes over the entrants already added, except an agent chosen on its row', () => {
  sessionStorage.clear();
  const library = agents.flatMap(a => a.decks) as DeckSummary[];
  const general = formatPilot(library);
  const other = formatPilot(library, {id: 'pilot-other', name: 'Other pilot', tags: [], updatedAt: '2026-01-01T00:00:00Z'});
  render(<CompetitionBuilder agents={[...agents, general, other]} decks={library} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  // Deck pilots are not offered once a general agent plays the format.
  expect(within(screen.getByLabelText('Default agent')).queryByRole('option', {name: /^Tempo pilot/})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('Legacy pilot · Playbook v2 · Delver');
  fireEvent.change(screen.getByLabelText('Entrant 2 agent'), {target: {value: 'pilot-other'}});
  fireEvent.change(screen.getByLabelText('Entrant 1 name'), {target: {value: 'My champion'}});
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-other::playbook'}});
  expect(screen.getByLabelText('Entrant 1 agent')).toHaveValue('pilot-other::playbook');
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('My champion');
  expect(screen.getByLabelText('Entrant 2 agent')).toHaveValue('pilot-other');
  // A deck chosen on a row takes the Default agent too.
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'random'}});
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-general::playbook-v2'}});
  fireEvent.click(screen.getByRole('button', {name: 'Remove entrant 3'}));
  fireEvent.click(screen.getByRole('checkbox', {name: 'Delver'}));
  fireEvent.click(screen.getByRole('checkbox', {name: 'Delver'}));
  chooseDeck('Entrant 2 deck', 'Sneak');
  expect(screen.getByLabelText('Entrant 2 agent')).toHaveValue('pilot-general::playbook-v2');
  sessionStorage.clear();
});

test('a random agent is sent as random and drawn when the competition starts', async () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'random'}});
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-a'}});
  expect(screen.getByText('Agent and deck drawn when the competition starts')).toBeInTheDocument();
  expect(screen.getByText('Tempo pilot · deck drawn at start')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'random', deck_id: 'random', name: 'Random agent'},
    {agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot'},
  ]);
});

test('Every deck expands an entrant into one per mastered deck; Select all adds only the decks not entered yet', async () => {
  const deckC = {id: 'deck-c', name: 'Reanimator', format: 'legacy', version: 1};
  const field = [{...agents[0], decks: [...agents[0].decks, deckC]}, agents[1]] as ProgrammaticAgent[];
  const orphan = {id: 'deck-o', name: 'Orphan', format: 'legacy', version: 1} as DeckSummary;
  render(<CompetitionBuilder agents={field} decks={[...field.flatMap(a => a.decks) as DeckSummary[], orphan]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-a::playbook'}});
  chooseDeck('Entrant 1 deck', 'Every deck');
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('Tempo pilot · Playbook · Delver');
  expect(screen.getByLabelText('Entrant 2 name')).toHaveValue('Tempo pilot · Playbook · Reanimator');
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.getByText('Not added, no agent masters: Orphan.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-a', deck_id: 'deck-a', name: 'Tempo pilot · Playbook · Delver', playbook: true},
    {agent_id: 'pilot-a', deck_id: 'deck-c', name: 'Tempo pilot · Playbook · Reanimator', playbook: true},
    {agent_id: 'pilot-b', deck_id: 'deck-b', name: 'Combo pilot · Sneak'},
  ]);
});

test('Select all never gives a deck to another agent than the chosen one', async () => {
  sessionStorage.clear();
  const deckC = {id: 'deck-c', name: 'Reanimator', format: 'legacy', version: 1};
  const field = [agents[0], {...agents[1], decks: [...agents[1].decks, deckC]}] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} decks={field.flatMap(a => a.decks) as DeckSummary[]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-b::playbook'}});
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.getByText('Not added, Combo pilot · Playbook does not play: Delver.')).toBeInTheDocument();
  expect(JSON.parse(sessionStorage.getItem('deepdeck.competition.defaultAgent') ?? '{}')).toEqual({legacy: 'pilot-b::playbook'});
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-b', deck_id: 'deck-b', name: 'Combo pilot · Playbook · Sneak', playbook: true},
    {agent_id: 'pilot-b', deck_id: 'deck-c', name: 'Combo pilot · Playbook · Reanimator', playbook: true},
  ]);
  sessionStorage.clear();
});

test('Add random decks draws only decks the chosen agent plays, and says which stay out', async () => {
  sessionStorage.clear();
  render(<CompetitionBuilder agents={agents} decks={agents.flatMap(a => a.decks) as DeckSummary[]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-b::playbook'}});
  fireEvent.click(screen.getByRole('button', {name: /^Add 4 random decks/}));
  expect(screen.getByText('Only 1 deck was not entered yet. Not added, Combo pilot · Playbook does not play: Delver.')).toBeInTheDocument();
  expect(screen.getByLabelText('Entrant 1 agent')).toHaveValue('pilot-b::playbook');
  expect(screen.queryByLabelText('Entrant 2 agent')).not.toBeInTheDocument();
  sessionStorage.clear();
});

test('both Playbook variants of one pilot enter side by side, and v2 can be the default agent', async () => {
  sessionStorage.clear();
  render(<CompetitionBuilder agents={agents} decks={agents.flatMap(a => a.decks) as DeckSummary[]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  expect(within(screen.getByLabelText('Default agent')).getByRole('option', {name: /^Tempo pilot · Playbook v2/})).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-a::playbook'}});
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-a::playbook-v2'}});
  expect(screen.getByLabelText('Entrant 2 agent')).toHaveValue('pilot-a::playbook-v2');
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-b::playbook-v2'}});
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot · Playbook', playbook: true},
    {agent_id: 'pilot-a', deck_id: 'random', name: 'Tempo pilot · Playbook v2', playbook: 'v2'},
    {agent_id: 'pilot-b', deck_id: 'deck-b', name: 'Combo pilot · Playbook v2 · Sneak', playbook: 'v2'},
  ]);
  sessionStorage.clear();
});

const bracketMatch = (id: string, round: number, extra: Partial<api.CompetitionMatch> = {}): api.CompetitionMatch => ({id, stage: 'winners', round, players: [], status: 'pending', winner: null, loser: null, score: null, replayId: null, attempts: [], ...extra});

test('a bracket line leaves each match at the rule between its players and ends in the seat its winner takes', async () => {
  const four = {...competition, type: 'single', entrants: [1, 2, 3, 4].map(i => ({id: `p${i}`, name: `Pilot ${i}`, seed: i})), matches: [
    bracketMatch('m1', 1, {sources: ['p1', 'p4'], players: ['p1', 'p4'], status: 'done', winner: 'p1', loser: 'p4'}),
    bracketMatch('m2', 1, {sources: ['p2', 'p3'], players: ['p2', 'p3'], status: 'playing'}),
    bracketMatch('m3', 2, {sources: [{match: 'm1', outcome: 'winner'}, {match: 'm2', outcome: 'winner'}], players: ['p1', null]}),
  ]} as unknown as LocalCompetition;
  whole.mockResolvedValue(four);
  const {container} = render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await screen.findByRole('region', {name: 'Winners bracket'});
  const slot = (id: string) => container.querySelector(`.bracket-slot[data-match="${id}"]`) as HTMLElement;
  expect(slot('m1').style.gridRow).toBe('2 / 3');
  expect(slot('m2').style.gridRow).toBe('3 / 4');
  expect(slot('m3').style.gridRow).toBe('2 / 4');
  expect(screen.getByRole('heading', {name: 'Final'})).toBeInTheDocument();
  // Each feeder goes to its own seat of the final: m1's winner on top, m2's below.
  const paths = [...container.querySelectorAll('svg.bracket-connector path')];
  expect(paths.map(p => [p.getAttribute('data-from'), p.getAttribute('data-to'), p.getAttribute('data-slot'), p.getAttribute('class')])).toEqual([
    ['m2', 'm3', '1', null],
    ['m1', 'm3', '0', 'is-advanced'],
  ]);
  expect(slot('m3').querySelectorAll('[data-slot]')).toHaveLength(2);
  expect(container.querySelector('.bracket-round-rule')).toBeNull();
});

test('a bracket draws no box for a bye: its side stays empty so the fed seat lines up with the real feeder', async () => {
  const three = {...competition, type: 'single', entrants: [1, 2, 3].map(i => ({id: `p${i}`, name: `Pilot ${i}`, seed: i})), matches: [
    bracketMatch('m1', 1, {sources: ['p1', null], players: ['p1', null], status: 'bye', winner: 'p1'}),
    bracketMatch('m2', 1, {sources: ['p2', 'p3'], players: ['p2', 'p3'], status: 'done', winner: 'p2', loser: 'p3'}),
    bracketMatch('m3', 2, {sources: [{match: 'm1', outcome: 'winner'}, {match: 'm2', outcome: 'winner'}], players: ['p1', 'p2'], status: 'ready'}),
  ]} as unknown as LocalCompetition;
  whole.mockResolvedValue(three);
  const {container} = render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await screen.findByRole('region', {name: 'Winners bracket'});
  const slot = (id: string) => container.querySelector(`.bracket-slot[data-match="${id}"]`) as HTMLElement | null;
  expect(slot('m1')).toBeNull();
  expect(screen.queryByText('Bye')).not.toBeInTheDocument();
  // The bye held the top seat, so an empty row sits above m2 and the final spans both.
  expect(slot('m2')!.style.gridRow).toBe('3 / 4');
  expect(slot('m3')!.style.gridRow).toBe('2 / 4');
  expect(within(slot('m3')!).getByText('Pilot 1')).toBeInTheDocument();
  expect([...container.querySelectorAll('svg.bracket-connector path')].map(p => [p.getAttribute('data-from'), p.getAttribute('data-slot')])).toEqual([['m2', '1']]);
  // A bye fed by an earlier match passes that feeder on to the match after it.
  const later = render(<BracketStage matches={[
    bracketMatch('a1', 1, {players: ['p1', 'p4'], status: 'done', winner: 'p4'}), bracketMatch('a2', 1, {players: ['p2', 'p3'], status: 'done', winner: 'p2'}),
    bracketMatch('a3', 2, {players: ['p4', null], status: 'bye', winner: 'p4'}), bracketMatch('a4', 2, {players: ['p2', null], status: 'bye', winner: 'p2'}),
    bracketMatch('a5', 3, {players: ['p4', 'p2'], status: 'ready'}),
  ]} title={round => `Round ${round}`} renderMatch={m => <article key={m.id}>{m.id}</article>} />);
  const pass = later.container.querySelector('.bracket-slot[data-match="a3"]') as HTMLElement;
  expect(pass.textContent).toBe('');
  expect([...later.container.querySelectorAll('svg.bracket-connector path')].map(p => [p.getAttribute('data-from'), p.getAttribute('data-to'), p.getAttribute('class')]).sort()).toEqual([['a1', 'a5', 'is-advanced'], ['a2', 'a5', 'is-advanced']]);
});

test('Commander playoffs show the rounds to come without lines, level with the tables before them', () => {
  const tables = [1, 2, 3, 4].map(i => bracketMatch(`m${i}`, 1, {players: [`a${i}`, `b${i}`, `c${i}`, `d${i}`], status: i === 1 ? 'done' : 'ready', winner: i === 1 ? 'a1' : null}));
  const {container} = render(<BracketStage matches={tables} tableSize={4} extend reseeded title={round => `Round ${round}`} renderMatch={m => <article key={m.id}>{m.id}</article>} />);
  const upcoming = container.querySelector('.bracket-slot[data-match="upcoming-1-0"]') as HTMLElement;
  expect(upcoming.style.gridRow).toBe('2 / 6');
  expect(screen.getByRole('heading', {name: 'Round 2'})).toBeInTheDocument();
  expect(container.querySelector('svg.bracket-connector')).toBeNull();
  expect(screen.getAllByText('To be determined')).toHaveLength(4);
  expect(screen.queryByText(/best vs/)).not.toBeInTheDocument();
});

test('a reseeded playoff pairs best against worst, leaves byes out and keeps each round level with the last', async () => {
  const seeds = Array.from({length: 10}, (_, i) => `p${i + 1}`);
  const reseed = {...competition, type: 'single', parameters: {...competition.parameters, reseed: true}, entrants: seeds.map((id, i) => ({id, name: `Pilot ${i + 1}`, seed: i + 1})), matches: [
    // Round 1: a play-in between seeds 8 and 9, 7 and 10; the top six seeds have byes.
    ...[1, 2, 3, 4, 5, 6].map(i => bracketMatch(`b${i}`, 1, {sources: [`p${i}`, null], players: [`p${i}`, null], status: 'bye', winner: `p${i}`})),
    bracketMatch('m8', 1, {sources: ['p8', 'p9'], players: ['p8', 'p9'], status: 'done', winner: 'p8', loser: 'p9', score: [2, 0], replayId: 'r8'}),
    bracketMatch('m7', 1, {sources: ['p7', 'p10'], players: ['p7', 'p10'], status: 'done', winner: 'p7', loser: 'p10', score: [2, 1]}),
    // Round 2, reseeded: 1 v 8, 2 v 7, 3 v 6, 4 v 5, listed out of order.
    bracketMatch('r3', 2, {sources: ['p3', 'p6'], players: ['p3', 'p6'], status: 'ready'}),
    bracketMatch('r1', 2, {sources: ['p1', 'p8'], players: ['p1', 'p8'], status: 'ready'}),
    bracketMatch('r4', 2, {sources: ['p4', 'p5'], players: ['p4', 'p5'], status: 'ready'}),
    bracketMatch('r2', 2, {sources: ['p2', 'p7'], players: ['p2', 'p7'], status: 'ready'}),
  ], projection: [
    bracketMatch('s1', 3, {sources: ['p1', 'p4'], players: ['p1', 'p4'], status: 'pending', projected: true, slotStates: ['qualified', 'projected']}),
    bracketMatch('s2', 3, {sources: ['p2', 'p3'], players: ['p2', 'p3'], status: 'pending', projected: true, slotStates: ['projected', 'projected']}),
  ]} as unknown as LocalCompetition;
  const onReplays = vi.fn();
  whole.mockResolvedValue(reseed);
  const {container} = render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={onReplays} />);
  await screen.findByRole('region', {name: 'Winners bracket'});
  expect(screen.getByText(/the best surviving seed plays the worst, the 2nd best plays the 2nd worst/)).toBeInTheDocument();
  const slot = (id: string) => container.querySelector(`.bracket-slot[data-match="${id}"]`) as HTMLElement | null;
  expect(slot('b1')).toBeNull();
  // The play-in stacks from the top; round 2 sets the rows; the semi-finals span two rows each.
  expect(['m7', 'm8'].map(id => slot(id)!.style.gridRow)).toEqual(['2 / 3', '3 / 4']);
  expect(['r1', 'r2', 'r3', 'r4'].map(id => slot(id)!.style.gridRow)).toEqual(['2 / 3', '3 / 4', '4 / 5', '5 / 6']);
  expect(['s1', 's2'].map(id => slot(id)!.style.gridRow)).toEqual(['2 / 4', '4 / 6']);
  expect(within(slot('r1')!).getByText('Best seed vs worst seed')).toBeInTheDocument();
  expect(within(slot('r2')!).getByText('2nd best vs 2nd worst')).toBeInTheDocument();
  expect(within(slot('s2')!).getByText('Projected · 2nd best vs 2nd worst')).toBeInTheDocument();
  expect(within(slot('s1')!).getByText('Seed confirmed')).toBeInTheDocument();
  expect(within(slot('s1')!).getByText('Seed estimated')).toBeInTheDocument();
  expect(container.querySelector('svg.bracket-connector')).toBeNull();
  // A rule between each pair of rounds, and the final placeholder still to come.
  expect(container.querySelectorAll('.bracket-round-rule')).toHaveLength(3);
  fireEvent.click(within(slot('m8')!).getByRole('button', {name: 'Watch replay'}));
  expect(onReplays).toHaveBeenCalledWith('r8');
});

test('standings show the agent and deck drawn at random', async () => {
  whole.mockResolvedValue({...competition, entrants: [{id: 'p1', name: 'Tempo pilot', seed: 1, agent_id: 'pilot-a', deck_id: 'deck-a', agentName: 'Tempo pilot', randomAgent: true, randomDeck: true, deckName: 'Delver'}, {id: 'p2', name: 'Combo pilot', seed: 2}], standings: [{id: 'p1', name: 'Tempo pilot', seed: 1, rank: 1, played: 0, wins: 0, losses: 0, draws: 0, byes: 0, points: 0, gameWins: 0, gameLosses: 0, omw: 0, gwp: 0, ogw: 0}]} as unknown as LocalCompetition);
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  expect(await screen.findByText('Random agent: Tempo pilot · random deck: Delver')).toBeInTheDocument();
});

const formatPilot = (decks: DeckSummary[], extra: Partial<ProgrammaticAgent> = {}) => ({id: 'pilot-general', name: 'Legacy pilot', format: 'legacy', tags: ['format-pilot'], deckVersionIds: decks.map(d => d.id), decks, revision: 3, updatedAt: '2026-12-01T00:00:00Z', ...extra}) as ProgrammaticAgent;
const warned = {id: 'deck-w', name: 'Painter', format: 'legacy', version: 1, legality: {status: 'adjusted', problems: [], changes: [{name: 'Brainstorm', section: 'main', reason: 'copy_limit', quantity: 1}]}, colors: [], playableCardCount: 60} as DeckSummary;
const broken = {id: 'deck-x', name: 'Oops', format: 'legacy', version: 1, legality: {status: 'illegal', problems: ['Too few cards'], changes: []}, colors: [], playableCardCount: 40} as DeckSummary;

test('Select all adds only decks without warnings or errors and names the ones it skipped', async () => {
  sessionStorage.clear();
  const field = [agents[0], {...agents[1], decks: [...agents[1].decks, warned, broken]}] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} decks={[...agents.flatMap(a => a.decks) as DeckSummary[], warned, broken]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  expect(screen.getByRole('checkbox', {name: 'Include decks with warnings or errors (2)'})).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.getByText('2 decks skipped, warnings or errors: Painter, Oops.')).toBeInTheDocument();
  expect(screen.queryByText(/open the icon on an entrant/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-a', deck_id: 'deck-a', name: 'Tempo pilot · Delver'},
    {agent_id: 'pilot-b', deck_id: 'deck-b', name: 'Combo pilot · Sneak'},
  ]);
});

test('the include toggle lets Select all add the decks with warnings or errors too', () => {
  sessionStorage.clear();
  const field = [agents[0], {...agents[1], decks: [...agents[1].decks, warned]}] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} decks={[...agents.flatMap(a => a.decks) as DeckSummary[], warned]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.click(screen.getByRole('checkbox', {name: 'Include decks with warnings or errors (1)'}));
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.queryByText(/skipped, warnings or errors/)).not.toBeInTheDocument();
  expect(screen.getByLabelText('Entrant 3 name')).toHaveValue('Combo pilot · Painter');
  expect(screen.getByText('1 deck with warnings: open the icon on an entrant to see details.')).toBeInTheDocument();
});

test('Select all pilots every deck with the latest general agent in its newest Playbook variant', async () => {
  sessionStorage.clear();
  const library = agents.flatMap(a => a.decks) as DeckSummary[];
  const older = formatPilot(library, {id: 'pilot-old', name: 'Old Legacy pilot', updatedAt: '2026-01-01T00:00:00Z'});
  const field = [...agents, older, formatPilot(library)] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} decks={library} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  expect(screen.getByLabelText('Default agent')).toHaveDisplayValue('Latest general agent (Legacy pilot · Playbook v2)');
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(vi.mocked(api.createLocalCompetition).mock.calls[0][0].entrants).toEqual([
    {agent_id: 'pilot-general', deck_id: 'deck-a', name: 'Legacy pilot · Playbook v2 · Delver', playbook: 'v2'},
    {agent_id: 'pilot-general', deck_id: 'deck-b', name: 'Legacy pilot · Playbook v2 · Sneak', playbook: 'v2'},
  ]);
});

test('the Default agent picker overrides the general agent, or goes back to the automatic per-deck agent', () => {
  sessionStorage.clear();
  const library = agents.flatMap(a => a.decks) as DeckSummary[];
  const other = formatPilot(library, {id: 'pilot-other', name: 'Other pilot', tags: [], updatedAt: '2026-01-01T00:00:00Z'});
  render(<CompetitionBuilder agents={[...agents, formatPilot(library), other]} decks={library} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'pilot-other::playbook'}});
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('Other pilot · Playbook · Delver');
  expect(screen.getByLabelText('Entrant 2 name')).toHaveValue('Other pilot · Playbook · Sneak');
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'automatic'}});
  expect(JSON.parse(sessionStorage.getItem('deepdeck.competition.defaultAgent') ?? '{}')).toEqual({legacy: 'automatic'});
  // Automatic: each deck's latest general agent, which also takes over the entrants already added.
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('Legacy pilot · Playbook v2 · Delver');
  sessionStorage.clear();
});

test('a deck that cannot be made legal shows disabled with its reason, and leaves a random entrant\'s pool', async () => {
  const illegal = {id: 'deck-x', name: 'Oops', format: 'legacy', version: 1, legality: {status: 'illegal', problems: ['Too few cards'], changes: []}, colors: [], playableCardCount: 40} as DeckSummary;
  const field = [agents[0], {...agents[1], deckVersionIds: ['deck-b', 'deck-x'], decks: [...agents[1].decks, illegal]}] as ProgrammaticAgent[];
  render(<CompetitionBuilder agents={field} decks={[...agents.flatMap(a => a.decks) as DeckSummary[], illegal]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  // Combo pilot masters two decks: the general agent, so it is the one offered.
  for (let i = 0; i < 2; i++) fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-b'}});
  // Hidden from the deck menus until the field includes decks with warnings or errors.
  fireEvent.focus(screen.getByRole('combobox', {name: 'Entrant 2 deck'}));
  expect(screen.queryByRole('option', {name: /^Oops/})).toBeNull();
  fireEvent.blur(screen.getByRole('combobox', {name: 'Entrant 2 deck'}));
  fireEvent.click(screen.getByRole('checkbox', {name: 'Include decks with warnings or errors (1)'}));
  fireEvent.focus(screen.getByRole('combobox', {name: 'Entrant 2 deck'}));
  const option = screen.getByRole('option', {name: /^Oops/});
  expect(option).toHaveAttribute('aria-disabled', 'true');
  expect(option).toHaveTextContent('Not legal in Legacy: Too few cards');
  fireEvent.click(option);
  expect(screen.getByRole('combobox', {name: 'Entrant 2 deck'})).not.toHaveValue('Oops');
  fireEvent.blur(screen.getByRole('combobox', {name: 'Entrant 2 deck'}));
  // Both entrants stay on a random deck: the illegal one is out of the pool, nothing blocks the start.
  fireEvent.click(screen.getByRole('button', {name: 'Start competition'}));
  await waitFor(() => expect(api.createLocalCompetition).toHaveBeenCalled());
  expect(screen.queryByText(/cannot be made legal/)).not.toBeInTheDocument();
});

test('A deck with legality issues shows an icon on its entrant row that expands and collapses the details', () => {
  const adjusted = {id: 'deck-a', name: 'Delver', format: 'legacy', version: 1, legality: {status: 'adjusted', problems: [], changes: [{name: 'Brainstorm', section: 'main', reason: 'copy_limit', quantity: 1}]}, colors: [], playableCardCount: 60} as DeckSummary;
  render(<CompetitionBuilder agents={agents} decks={[adjusted, agents[1].decks[0] as DeckSummary]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  expect(screen.getByText('1 deck with warnings: open the icon on an entrant to see details.')).toBeInTheDocument();
  expect(screen.queryByText(/Brainstorm left out/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', {name: /for Sneak/})).not.toBeInTheDocument();
  const toggle = screen.getByRole('button', {name: 'Show warnings for Delver'});
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute('aria-expanded', 'true');
  expect(toggle).toHaveAccessibleName('Hide warnings for Delver');
  expect(screen.getByText(/1× Brainstorm left out of the main/)).toBeInTheDocument();
  fireEvent.click(toggle);
  expect(screen.queryByText(/Brainstorm left out/)).not.toBeInTheDocument();
});

test('a projected playoff slot shows the entrant with how sure the slot is', async () => {
  const four = {...competition, type: 'single', entrants: [1, 2, 3, 4].map(i => ({id: `p${i}`, name: `Pilot ${i}`, seed: i})), matches: [
    bracketMatch('m1', 1, {sources: ['p1', 'p4'], players: ['p1', 'p4'], status: 'done', winner: 'p1', loser: 'p4'}),
    bracketMatch('m2', 1, {sources: ['p2', 'p3'], players: ['p2', 'p3'], status: 'playing'}),
    bracketMatch('m3', 2, {sources: [{match: 'm1', outcome: 'winner'}, {match: 'm2', outcome: 'winner'}], players: [], status: 'pending'}),
  ], projection: [
    bracketMatch('m3', 2, {sources: [{match: 'm1', outcome: 'winner'}, {match: 'm2', outcome: 'winner'}], players: ['p1', 'p2'], status: 'pending', projected: true, slotStates: ['locked', 'projected']}),
  ]} as unknown as LocalCompetition;
  whole.mockResolvedValue(four);
  const {container} = render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await screen.findByRole('region', {name: 'Winners bracket'});
  const final = container.querySelector('.bracket-slot[data-match="m3"]') as HTMLElement;
  expect(within(final).getByText('Pilot 1')).toBeInTheDocument();
  expect(within(final).getByText('Pilot 2')).toBeInTheDocument();
  expect(within(final).getAllByTitle(/subject to change/)).toHaveLength(1);
  expect(within(final).getByText('Projection · subject to change')).toBeInTheDocument();
  expect(within(final).queryByText('To be determined')).not.toBeInTheDocument();
});

test('the number of matches at once can be changed on a running competition', async () => {
  whole.mockResolvedValue({...competition, parallelMatches: 4} as LocalCompetition);
  vi.mocked(api.setCompetitionParallelMatches).mockImplementation(answers({...competition, parallelMatches: 1}));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await open('Settings');
  const select = await screen.findByRole('combobox', {name: 'Matches at once'});
  expect(select).toHaveValue('4');
  fireEvent.change(select, {target: {value: '1'}});
  expect(api.setCompetitionParallelMatches).toHaveBeenCalledWith('c1', 1);
  await waitFor(() => expect(screen.getByRole('combobox', {name: 'Matches at once'})).toHaveValue('1'));
});

test('the time per match can be changed on a paused competition', async () => {
  const lasting = (seconds: number) => ({...competition, status: 'paused', playSettings: {...competition.playSettings, matchTimeoutSeconds: seconds}}) as unknown as LocalCompetition;
  whole.mockResolvedValue(lasting(600));
  vi.mocked(api.setCompetitionMatchLimit).mockImplementation(answers(lasting(1200)));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  await open('Settings');
  const select = await screen.findByRole('combobox', {name: 'Time per match'});
  expect(select).toHaveValue('600');
  fireEvent.change(select, {target: {value: '1200'}});
  expect(api.setCompetitionMatchLimit).toHaveBeenCalledWith('c1', 1200);
  await waitFor(() => expect(screen.getByRole('combobox', {name: 'Time per match'})).toHaveValue('1200'));
});

test('a failed match can be retried from scratch', async () => {
  const failed = {...competition, status: 'paused', matches: [{...competition.matches[0], status: 'error', jobId: null, attempts: [{jobId: 'j1', error: 'timeout'}]}]} as unknown as LocalCompetition;
  whole.mockResolvedValue(failed);
  vi.mocked(api.retryCompetitionMatch).mockImplementation(answers({...failed, matches: [{...failed.matches[0], status: 'ready', attempts: []}]} as unknown as LocalCompetition));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);
  // In "Needs attention", and in the bracket.
  await waitFor(() => expect(screen.getAllByRole('button', {name: 'Retry match'})).toHaveLength(2));
  fireEvent.click(within(screen.getByRole('region', {name: 'Needs attention'})).getByRole('button', {name: 'Retry match'}));
  expect(api.retryCompetitionMatch).toHaveBeenCalledWith('c1', 'm1');
  await waitFor(() => expect(screen.queryByRole('button', {name: 'Retry match'})).not.toBeInTheDocument());
});

test('an AI entrant chooses its deck first: the agent follows the deck and lists only its pilots', () => {
  render(<CompetitionBuilder agents={agents} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
  addTwo();
  const deckField = screen.getByRole('combobox', {name: 'Entrant 1 deck'});
  expect(deckField.compareDocumentPosition(screen.getByLabelText('Entrant 1 agent')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  chooseDeck('Entrant 1 deck', 'Sneak');
  expect(screen.getByLabelText('Entrant 1 agent')).toHaveValue('pilot-b');
  expect(screen.getByLabelText('Entrant 1 name')).toHaveValue('Combo pilot · Sneak');
  const listed = (within(screen.getByLabelText('Entrant 1 agent')).getAllByRole('option') as HTMLOptionElement[]).map(o => o.value).filter(v => v && v !== 'random');
  expect(listed).toEqual(agentChoices(agents, {format: 'legacy', masters: 'deck-b'}).map(choice => choice.value));
});

test('a match being played shows the games won so far', async () => {
  whole.mockResolvedValue({...competition, matches: [{...competition.matches[0], liveScore: {wins: [1, 0], gameNumber: 2}}]});
  const {container} = render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>);
  const now = within(await screen.findByRole('region', {name: 'Now playing'}));
  expect(now.getByText(/playing · game 2/)).toBeInTheDocument();
  expect(now.getByRole('listitem')).toHaveTextContent(/Tempo pilot1.*Combo pilot0/);
  await waitFor(() => expect(container.querySelector('[data-slot]')).not.toBeNull());
  expect([...container.querySelectorAll('[data-slot] strong')].map(node => node.textContent)).toEqual(['1', '0']);
});

test('ending a match asks who wins, and offers no empty result in a bracket', async () => {
  vi.mocked(api.endCompetitionMatch).mockImplementation(answers({...competition, matches: [{...competition.matches[0], status: 'done', winner: 'p2', forfeit: true}]}));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>);
  fireEvent.click(await screen.findByRole('button', {name: 'End match…'}));
  expect(screen.queryByLabelText(/No result/)).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'End match'}));
  expect(screen.getByText('Choose how this match ends.')).toBeInTheDocument();
  expect(api.endCompetitionMatch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('Combo pilot wins'));
  fireEvent.click(screen.getByRole('button', {name: 'End match'}));
  expect(await screen.findByText('forfeit')).toBeInTheDocument();
  expect(api.endCompetitionMatch).toHaveBeenCalledWith('c1', 'm1', 'p2');
});

test('a Swiss match can end without a result', async () => {
  whole.mockResolvedValue({...competition, type: 'swiss', matches: [{...competition.matches[0], stage: 'swiss'}]});
  vi.mocked(api.endCompetitionMatch).mockImplementation(answers({...competition, type: 'swiss', matches: [{...competition.matches[0], stage: 'swiss', status: 'done', cancelled: true}]}));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>);
  const now = within(await screen.findByRole('region', {name: 'Now playing'}));
  fireEvent.click(now.getByRole('button', {name: 'Options for Tempo pilot vs Combo pilot'}));
  fireEvent.click(now.getByRole('button', {name: 'End match…'}));
  fireEvent.click(screen.getByLabelText(/No result/));
  fireEvent.click(screen.getByRole('button', {name: 'End match'}));
  expect(await screen.findByText('no result')).toBeInTheDocument();
  expect(api.endCompetitionMatch).toHaveBeenCalledWith('c1', 'm1', null);
});

test('disqualifying an entrant is confirmed first, then shown in the standings', async () => {
  const row = {seed: 1, played: 0, wins: 0, losses: 0, draws: 0, byes: 0, points: 0, gameWins: 0, gameLosses: 0, omw: 0, gwp: 0, ogw: 0};
  const standings = [{...row, id: 'p1', name: 'Tempo pilot', rank: 1}, {...row, id: 'p2', name: 'Combo pilot', rank: 2}];
  whole.mockResolvedValue({...competition, standings});
  vi.mocked(api.disqualifyCompetitionEntrant).mockImplementation(answers({...competition, standings, entrants: [competition.entrants[0], {...competition.entrants[1], disqualified: true}]}));
  render(<CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>);
  const options = await screen.findByRole('button', {name: 'Options for Combo pilot'});
  expect(screen.queryByRole('button', {name: /Disqualify/})).toBeNull();
  fireEvent.click(options);
  fireEvent.click(screen.getByRole('button', {name: 'Disqualify Combo pilot'}));
  // Right under the entrant's own row, not above a table that may be 32 rows long.
  expect(screen.getByRole('alertdialog', {name: /Combo pilot/}).closest('tr')?.previousElementSibling).toHaveTextContent('Combo pilot');
  expect(api.disqualifyCompetitionEntrant).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: 'Disqualify'}));
  expect(await screen.findByText('Disqualified')).toBeInTheDocument();
  expect(api.disqualifyCompetitionEntrant).toHaveBeenCalledWith('c1', 'p2');
  expect(screen.queryByRole('button', {name: 'Options for Combo pilot'})).toBeNull();
});

test('AI names can be read in English everywhere on the page, and the choice is kept', async () => {
  const row = {seed: 1, played: 0, wins: 0, losses: 0, draws: 0, byes: 0, points: 0, gameWins: 0, gameLosses: 0, omw: 0, gwp: 0, ogw: 0, rank: 1};
  const native = '佐藤 健二 « 歌うドワーフ »'; const translated = 'Kenji Satō “Singing Dwarf”';
  whole.mockResolvedValue({...competition, standings: [{...row, id: 'p1', name: native}], entrants: [{...competition.entrants[0], name: native, persona: {country: 'jp', portrait: 3, language: 'Japanese', englishName: translated}}, competition.entrants[1]]});
  const page = <CompetitionHistory initialId="c1" onCreate={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()}/>;
  const {unmount} = render(page);
  // Now playing, the standings and the bracket.
  await waitFor(() => expect(screen.getAllByText(native)).toHaveLength(3));
  await open('Settings');
  fireEvent.click(screen.getByRole('button', {name: 'Show names in English'}));
  expect(screen.getAllByText(translated)).toHaveLength(3);
  expect(screen.queryByText(native)).toBeNull();
  expect(screen.getAllByText('Combo pilot')).toHaveLength(2);
  unmount(); render(page);
  await waitFor(() => expect(screen.getAllByText(translated)).toHaveLength(3));
  await open('Settings');
  fireEvent.click(screen.getByRole('button', {name: 'Show original names'}));
  expect(screen.getAllByText(native)).toHaveLength(3);
});

const checkDeck = (id: string, name: string, extra: Partial<DeckSummary> = {}) => ({id, name, format: 'legacy', version: 1, colors: ['U'], playableCardCount: 60, coverCard: null, ...extra}) as DeckSummary;
const deckBox = (name: string) => screen.getByRole('checkbox', {name});
const entrantNames = () => screen.queryAllByLabelText(/^Entrant \d+ name$/).map(input => (input as HTMLInputElement).value);
const checklist = () => screen.getByRole('region', {name: 'Choose decks'});
/** A field where one general agent plays every deck but the last. */
function renderChecklist(library: DeckSummary[], unplayed: DeckSummary[] = []) {
  sessionStorage.clear();
  return render(<CompetitionBuilder agents={[formatPilot(library)] as ProgrammaticAgent[]} decks={[...library, ...unplayed]} engineUrl="http://127.0.0.1:8787" ready onCreated={vi.fn()} />);
}

test('ticking a deck enters it with the Default agent, unticking or removing the entrant takes it out', () => {
  renderChecklist([checkDeck('d1', 'Blue Tide'), checkDeck('d2', 'Red Rush')]);
  expect(deckBox('Blue Tide')).not.toBeChecked();
  fireEvent.click(deckBox('Blue Tide'));
  expect(deckBox('Blue Tide')).toBeChecked();
  expect(entrantNames()).toEqual(['Legacy pilot · Playbook v2 · Blue Tide']);
  fireEvent.click(deckBox('Red Rush'));
  fireEvent.click(deckBox('Blue Tide'));
  expect(entrantNames()).toEqual(['Legacy pilot · Playbook v2 · Red Rush']);
  fireEvent.click(screen.getByRole('button', {name: 'Remove entrant 1'}));
  expect(deckBox('Red Rush')).not.toBeChecked();
  expect(within(checklist()).getByText('0 decks chosen')).toBeInTheDocument();
});

test('Select all and Clear all act on the decks the search shows', () => {
  renderChecklist([checkDeck('d1', 'Blue Tide'), checkDeck('d2', 'Red Rush'), checkDeck('d3', 'Rêve Rouge')]);
  const search = screen.getByRole('searchbox', {name: 'Search decks by name'});
  fireEvent.change(search, {target: {value: 'reve'}});
  expect(within(checklist()).getAllByRole('checkbox')).toEqual([deckBox('Rêve Rouge')]);
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(entrantNames()).toEqual(['Legacy pilot · Playbook v2 · Rêve Rouge']);
  fireEvent.change(search, {target: {value: ''}});
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(entrantNames()).toHaveLength(3);
  fireEvent.change(search, {target: {value: 'red'}});
  expect(within(checklist()).getByText('2 chosen decks are not shown here; Clear all keeps them.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: 'Clear all'}));
  expect(entrantNames()).toEqual(['Legacy pilot · Playbook v2 · Rêve Rouge', 'Legacy pilot · Playbook v2 · Blue Tide']);
  fireEvent.change(search, {target: {value: 'nothing like it'}});
  expect(within(checklist()).getByText('No deck matches')).toBeInTheDocument();
  expect(screen.getByRole('button', {name: 'Select all'})).toBeDisabled();
});

test('the deck tags filter the checklist too, and a draft enters only when ticked by hand', () => {
  renderChecklist([checkDeck('d1', 'Blue Tide', {tags: ['meta']}), checkDeck('d2', 'Red Rush'), checkDeck('d3', 'Rough Idea', {tags: ['draft']})]);
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(deckBox('Rough Idea')).not.toBeChecked();
  expect(screen.getByText('1 draft deck left out: tick it by hand to enter it.')).toBeInTheDocument();
  fireEvent.click(deckBox('Rough Idea'));
  expect(entrantNames()).toHaveLength(3);
  fireEvent.click(within(screen.getByRole('group', {name: 'Deck tags'})).getByRole('button', {name: 'meta'}));
  expect(within(checklist()).getAllByRole('checkbox')).toEqual([deckBox('Blue Tide')]);
});

test('a deck that cannot enter stays in the checklist, disabled, with the reason', () => {
  const illegal = checkDeck('d2', 'Too Small', {legality: {status: 'illegal', problems: ['Too few cards'], changes: []}});
  renderChecklist([checkDeck('d1', 'Blue Tide'), illegal], [checkDeck('d3', 'Orphan'), checkDeck('d4', 'Elsewhere', {unavailable: true})]);
  for (const [name, reason] of [['Too Small', 'Not legal in Legacy: Too few cards'], ['Orphan', 'Legacy pilot · Playbook v2 does not play this deck'], ['Elsewhere', 'Not on this computer']]) {
    expect(deckBox(name)).toBeDisabled();
    expect(deckBox(name)).toHaveAccessibleDescription(reason);
  }
  fireEvent.click(screen.getByRole('checkbox', {name: /^Include decks with warnings or errors/}));
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(entrantNames()).toEqual(['Legacy pilot · Playbook v2 · Blue Tide']);
  expect(screen.getByText('Not added, cannot be made legal: Too Small. Not added, Legacy pilot · Playbook v2 does not play: Orphan.')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Default agent'), {target: {value: 'automatic'}});
  expect(deckBox('Orphan')).toHaveAccessibleDescription('No agent masters this deck');
});

test('a deck entered twice says that unticking removes both; players and random decks stay', () => {
  renderChecklist([checkDeck('d1', 'Blue Tide'), checkDeck('d2', 'Red Rush')]);
  for (let i = 0; i < 3; i++) fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'pilot-general'}});
  fireEvent.change(screen.getByLabelText('Add an entrant'), {target: {value: 'human'}});
  for (const i of [1, 2, 4]) chooseDeck(`Entrant ${i} deck`, 'Blue Tide');
  expect(deckBox('Blue Tide')).toBeChecked();
  expect(deckBox('Blue Tide')).toHaveAccessibleDescription('Entered 2 times: unticking removes both.');
  expect(within(checklist()).getByText('1 deck chosen')).toBeInTheDocument();
  fireEvent.click(deckBox('Blue Tide'));
  expect(entrantNames()).toEqual(['Legacy pilot', 'You']);
  expect(screen.getByRole('combobox', {name: 'Entrant 2 deck'})).toHaveValue('Blue Tide');
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  fireEvent.click(screen.getByRole('button', {name: 'Clear all'}));
  expect(entrantNames()).toEqual(['Legacy pilot', 'You']);
});

test('the checklist counts the decks chosen and the planned matches, from the one plan request', async () => {
  renderChecklist([checkDeck('d1', 'Blue Tide'), checkDeck('d2', 'Red Rush')]);
  expect(checklist()).toHaveTextContent('0 decks chosen · matches counted once the setup is complete');
  fireEvent.click(screen.getByRole('button', {name: 'Select all'}));
  expect(checklist()).toHaveTextContent('2 decks chosen · counting matches…');
  await waitFor(() => expect(checklist()).toHaveTextContent('2 decks chosen · 397 planned matches'));
  expect(api.planLocalCompetition).toHaveBeenCalledTimes(1);
});
