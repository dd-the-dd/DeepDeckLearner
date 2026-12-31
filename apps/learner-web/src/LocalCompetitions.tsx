import { useEffect, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import AgentPicker from './AgentPicker';
import { defaultAgentChoice, latestGeneralAgent, mastersDeck } from './agent-choices';
import AsyncActionButton from './AsyncActionButton';
import { agentOptionValue, agentUnavailable, formatAgents, parseAgentOption, playbookSuffix, supportsPlaybookVariant, type PlaybookChoice } from './playbook-variant';
import PlaySettings, { DEFAULT_MATCH_LIMIT, DEFAULT_PLAY_SETTINGS, playSettingsPayload } from './PlaySettings';
import { DeckArtwork } from './DeckVisuals';
import DeckLegalityNotice from './DeckLegalityNotice';
import { deckIssues, isFlaggedDeck } from './deck-readiness';
import DeckTagSeries from './DeckTagSeries';
import DeckChecklist, { type DeckEntry } from './DeckChecklist';
import { DRAFT_TAG, allTags, tagClass } from './deck-library';
import './deck-library.css';
import { agentOptions, drawDistinct, seededRandom, type EntrantOption } from './competition-helpers';
import HelpTip from './HelpTip';
import { readEnglishNames, saveEnglishNames } from './entrant-translation';
import CompetitionPage from './CompetitionPage';
import { Skeleton } from './CompetitionParts';
import { COMPETITION_FORMATS, competitionLabel } from './competition-labels';
import { ParticipantKindPicker, ParticipantDeckPicker } from './ParticipantPicker';
import Notice from './Notice';
import FormatPicker from './FormatPicker';
import { formatLabel, isBestOfThree, seatCount, type DeckFormat } from './deck-search';
import EmptyState from './EmptyState';
import { COMPETITION_CARDS_PATH, createLocalCompetition, loadCompetitionCards, loadStatus, planLocalCompetition, watchRoute,
  type CompetitionCard, type CompetitionPlan, type DeckSummary, type Job, type LocalCompetition, type LocalCompetitionKind, type ProgrammaticAgent, type Range } from './api';

/** `manual`: the agent was chosen on the row, so a new Default agent leaves it as it is. */
type DraftEntrant = { key: number; agent_id: string; deck_id: string; name: string; kind?: 'human' | 'agent'; playbook?: PlaybookChoice; manual?: boolean };
type Pilot = { agent: ProgrammaticAgent; playbook: PlaybookChoice };

const entrantName = (agent: ProgrammaticAgent | undefined, playbook: PlaybookChoice = false) => agent ? `${agent.name}${playbookSuffix(playbook)}` : 'AI';
const RANDOM_AGENT_NAME = 'Random agent';
/** The "Default agent" of the decks added, per game format, remembered for the browser session. */
const DEFAULT_AGENT_KEY = 'deepdeck.competition.defaultAgent';
/** "Automatic" in the Default agent picker: each deck keeps the first agent that masters it. */
const AUTOMATIC_AGENT = 'automatic';
const deckIssue = isFlaggedDeck;
function readDefaultAgents(): Record<string, string> {
  try { const value: unknown = JSON.parse(sessionStorage.getItem(DEFAULT_AGENT_KEY) ?? '{}'); return value && typeof value === 'object' ? value as Record<string, string> : {}; } catch { return {}; }
}


const span = (range: Range) => range.min === range.max ? range.min.toLocaleString('en') : `${range.min.toLocaleString('en')}–${range.max.toLocaleString('en')}`;
function formatDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return 'under a minute';
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

/** The backend's count of what a setup will play, shown before it starts. */
export function CompetitionSize({plan}: {plan: CompetitionPlan}) {
  const {duration} = plan;
  const time = duration.minSeconds === duration.maxSeconds ? formatDuration(duration.minSeconds) : `${formatDuration(duration.minSeconds)} to ${formatDuration(duration.maxSeconds)}`;
  const bestOf = plan.gamesPerMatch.max > 1 ? ` (best of ${plan.gamesPerMatch.max})` : '';
  return <div className="competition-size" aria-label="Competition size">
    <strong>{span(plan.matches)} match{plan.matches.max === 1 ? '' : 'es'} · {span(plan.games)} game{plan.games.max === 1 ? '' : 's'}{bestOf} · about {time}</strong>
    <small>{duration.source === 'recent'
      ? `Estimated from the average of your last ${duration.sampleSize} competition match${duration.sampleSize === 1 ? '' : 'es'} (${duration.secondsPerMatch} s each), with ${plan.parallelMatches} match${plan.parallelMatches === 1 ? '' : 'es'} at a time.`
      : `Default estimate of ${duration.secondsPerMatch} s per match: no competition match has finished on this computer yet. ${plan.parallelMatches} match${plan.parallelMatches === 1 ? '' : 'es'} at a time.`}
      {plan.byes ? ` ${plan.byes} bye${plan.byes === 1 ? ' is' : 's are'} not played.` : ''}{plan.matches.min !== plan.matches.max ? ' The exact number depends on results.' : ''}</small>
  </div>;
}

/** The form's answers, kept by the app while the form is closed; forgotten once it created its competition. */
export type CompetitionDraft = Map<string, unknown>;
function useDraftState<T>(draft: CompetitionDraft | undefined, key: string, initial: T): [T, Dispatch<SetStateAction<T>>] {
  const [value, setValue] = useState<T>(() => draft?.has(key) ? draft.get(key) as T : initial);
  useEffect(() => { draft?.set(key, value); }, [draft, key, value]);
  return [value, setValue];
}

export function CompetitionBuilder({ draft, agents, decks = [], refreshDecks, engineUrl, ready, onCreated, onStartEngine, enginePreparing = false, engineError }: { draft?: CompetitionDraft; agents: ProgrammaticAgent[]; decks?: DeckSummary[]; refreshDecks?: () => void | Promise<void>; engineUrl: string; ready: boolean; onCreated: (competition: LocalCompetition) => void; onStartEngine?: () => Promise<void>; enginePreparing?: boolean; engineError?: string }) {
  const [format, setFormat] = useDraftState<DeckFormat>(draft, 'format', 'legacy');
  const eligible = formatAgents(agents, format);
  const available = eligible.filter(a => !agentUnavailable(a));
  const [kind, setKind] = useDraftState<LocalCompetitionKind>(draft, 'kind', 'single');
  const [name, setName] = useDraftState(draft, 'name', 'My local competition');
  const [entrants, setEntrants] = useDraftState<DraftEntrant[]>(draft, 'entrants', []);
  const [seeding, setSeeding] = useDraftState(draft, 'seeding', 'random');
  const [legs, setLegs] = useDraftState(draft, 'legs', 1);
  const [rounds, setRounds] = useDraftState<string | null>(draft, 'rounds', null);
  const [allowSeasonByes, setAllowSeasonByes] = useDraftState(draft, 'allowSeasonByes', false);
  const [losses, setLosses] = useDraftState(draft, 'losses', 3);
  const [cut, setCut] = useDraftState<string | null>(draft, 'cut', null);
  const [groups, setGroups] = useDraftState(draft, 'groups', 2);
  const [qualifiers, setQualifiers] = useDraftState(draft, 'qualifiers', 1);
  const [playoffWins, setPlayoffWins] = useDraftState(draft, 'playoffWins', 1);
  const [reseed, setReseed] = useDraftState(draft, 'reseed', true);
  const [seedAdvantage, setSeedAdvantage] = useDraftState(draft, 'seedAdvantage', true);
  const [officialTiebreakers, setOfficialTiebreakers] = useDraftState(draft, 'officialTiebreakers', false);
  const [manualStart, setManualStart] = useDraftState(draft, 'manualStart', false);
  const [engineBusy, setEngineBusy] = useState(false);
  const [settings, setSettings] = useDraftState(draft, 'settings', {...DEFAULT_PLAY_SETTINGS, matchLimit: DEFAULT_MATCH_LIMIT});
  const chosenMatchLimit = useRef<string|null>(draft?.get('chosenMatchLimit') as string | undefined ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const errorNotice = useRef<HTMLElement>(null);
  useEffect(() => {
    if (error) {
      errorNotice.current?.focus();
      errorNotice.current?.scrollIntoView?.({block: 'nearest'});
    }
  }, [error]);
  const [randomCount, setRandomCount] = useDraftState(draft, 'randomCount', 4);
  const [fieldNote, setFieldNote] = useState('');
  /** Tags the decks of the field must carry (any of them); none, every deck may enter. */
  const [chosenTags, setChosenTags] = useDraftState<string[]>(draft, 'chosenTags', []);
  const [defaultAgents, setDefaultAgents] = useState(readDefaultAgents);
  const defaultChoice = parseAgentOption(defaultAgents[format] ?? '');
  const general = latestGeneralAgent(available);
  const [includeFlagged, setIncludeFlagged] = useDraftState(draft, 'includeFlagged', false);
  /** The Default agent a picker value names: the chosen agent, none for Automatic, else the latest general agent. */
  function preferredPilot(value: string): Pilot | null {
    const choice = parseAgentOption(value);
    if (!choice.agentId) return general;
    const agent = choice.agentId === AUTOMATIC_AGENT ? undefined : available.find(a => a.id === choice.agentId);
    return agent ? {agent, playbook: supportsPlaybookVariant(agent) ? choice.playbook : false} : null;
  }
  const preferred = preferredPilot(defaultAgents[format] ?? '');
  /** Who pilots this deck by default: the Default agent, never another one in its place (null when it
   * does not play the deck). Without a Default agent (Automatic), the deck's latest general agent. */
  function pilotFor(deckId: string, pilot: Pilot | null = preferred): Pilot | null {
    const plays = (agent: ProgrammaticAgent) => deckId === 'random' || mastersDeck(agent, deckId);
    return pilot ? (plays(pilot.agent) ? pilot : null) : defaultAgentChoice(available.filter(plays));
  }
  /** The decks left out because the Default agent does not play them, said to the player. */
  const leftOut = (names: string[]) => names.length ? `Not added, ${preferred ? `${entrantName(preferred.agent, preferred.playbook)} does not play` : 'no agent masters'}: ${names.join(', ')}.` : '';
  const deckName = (deckId: string) => deckId === 'random' ? undefined : decks.find(d => d.id === deckId)?.name ?? available.flatMap(a => a.decks).find(d => d.id === deckId)?.name;
  /** The name an entrant gets from its pilot and deck; a name still equal to it follows a new pilot. */
  const autoName = (agent: ProgrammaticAgent | undefined, playbook: PlaybookChoice = false, deckId = 'random') => `${entrantName(agent, playbook)}${deckName(deckId) ? ` · ${deckName(deckId)}` : ''}`;
  const keepsAutoName = (p: DraftEntrant) => {
    const agent = available.find(a => a.id === p.agent_id);
    return [autoName(agent, p.playbook, p.deck_id), entrantName(agent, p.playbook), RANDOM_AGENT_NAME].includes(p.name);
  };
  /** A new pilot for an AI entrant, its name following when it was the automatic one. */
  function repilot(p: DraftEntrant, pilot: Pilot, deckId = p.deck_id): DraftEntrant {
    return {...p, deck_id: deckId, agent_id: pilot.agent.id, playbook: pilot.playbook, ...(keepsAutoName(p) ? {name: autoName(pilot.agent, pilot.playbook, deckId)} : {})};
  }
  function chooseDefaultAgent(value: string) {
    const next = {...defaultAgents, [format]: value};
    setDefaultAgents(next);
    try { sessionStorage.setItem(DEFAULT_AGENT_KEY, JSON.stringify(next)); } catch { /* storage unavailable: keep it for this page only */ }
    // The new Default agent takes over every AI entrant whose agent was not chosen on its row.
    const pilot = preferredPilot(value);
    setEntrants(current => current.map(p => {
      if (p.kind === 'human' || p.manual || p.agent_id === 'random') return p;
      const choice = pilotFor(p.deck_id, pilot);
      return choice ? repilot(p, choice) : p;
    }));
    const kept = pilot ? entrants.filter(p => p.kind !== 'human' && !p.manual && p.agent_id !== 'random' && !pilotFor(p.deck_id, pilot)) : [];
    setFieldNote(kept.length ? `${entrantName(pilot!.agent, pilot!.playbook)} does not play ${kept.map(p => deckName(p.deck_id) ?? p.name).join(', ')}: ${kept.length === 1 ? 'this entrant keeps its' : 'these entrants keep their'} previous agent.` : '');
  }
  const options = agentOptions(available);
  /** Deck first: every deck an available agent masters, with the library's legality where it knows the deck. */
  /** Tags on the format's decks. A draft never enters by a draw, so it is not a filter here. */
  const formatDecks = decks.filter(d => d.format === format && !d.unavailable);
  const offeredTags = allTags(formatDecks).filter(tag => tag !== DRAFT_TAG && formatDecks.some(d => d.tags?.includes(tag)));
  const deckTags = chosenTags.filter(tag => offeredTags.includes(tag));
  const hasTags = (deck: {tags?: string[]}) => !deckTags.length || Boolean(deck.tags?.some(tag => deckTags.includes(tag)));
  const masteredDecks = [...new Map(available.flatMap(a => a.decks.filter(d => !d.unavailable)).map(d => [d.id, decks.find(known => known.id === d.id) ?? d] as const)).values()];
  /** A new deck on an AI entrant: an agent chosen on the row keeps it when it masters the deck;
   * otherwise the deck's default pilot takes it. */
  function entrantDeckChoice(p: DraftEntrant, deckId: string): DraftEntrant {
    const current = available.find(a => a.id === p.agent_id);
    if (p.kind === 'human' || p.agent_id === 'random' || (p.manual && current && (deckId === 'random' || mastersDeck(current, deckId)))) return {...p, deck_id: deckId};
    const choice = pilotFor(deckId);
    return choice ? {...repilot(p, choice, deckId), manual: false} : {...p, deck_id: deckId};
  }
  const unavailableAgents = eligible.filter(agentUnavailable);
  const toEntrant = ({agent, playbook, deck}: EntrantOption, key: number): DraftEntrant => ({key, agent_id: agent.id, deck_id: deck?.id ?? 'random', name: `${entrantName(agent, playbook)}${deck ? ` · ${deck.name}` : ''}`, ...(playbook ? {playbook} : {})});
  function addMany(chosen: EntrantOption[]) {
    setEntrants(current => {const base = Math.max(0, ...current.map(p => p.key)); return [...current, ...chosen.map((option, i) => toEntrant(option, base + i + 1))];});
  }
  function add(agent: ProgrammaticAgent, playbook: PlaybookChoice = false) { setFieldNote(''); addMany([{agent, playbook}]); setEntrants(current => current.map((p, i) => i === current.length - 1 ? {...p, manual: true} : p)); }
  function addAllAgents() {
    addMany(options);
    setFieldNote(unavailableAgents.length ? `Not added, no available deck: ${unavailableAgents.map(a => a.name).join(', ')}.` : '');
  }
  /** "Add N random decks": N distinct decks not entered yet, drawn from the decks Select all
   * would enter (never one that cannot be made legal), each piloted by its default pilot. */
  function addRandomDecks() {
    const entered = new Set(entrants.filter(p => p.kind !== 'human').map(p => p.deck_id));
    const free = deckPool().filter(deck => !isDraft(deck) && deck.legality?.status !== 'illegal' && (includeFlagged || !deckIssue(deck)) && !entered.has(deck.id));
    const unplayed = free.filter(deck => !pilotFor(deck.id));
    const remaining = free
      .flatMap(deck => { const pilot = pilotFor(deck.id); return pilot ? [{...pilot, deck}] : []; });
    const count = Math.max(0, Math.floor(randomCount) || 0);
    const seed = settings.seed.trim() && Number.isInteger(Number(settings.seed)) ? Number(settings.seed) + entrants.length : Math.floor(Math.random() * 2 ** 31);
    const chosen = drawDistinct(remaining, count, seededRandom(seed));
    addMany(chosen);
    setFieldNote(chosen.length < count ? [`Only ${chosen.length} deck${chosen.length === 1 ? ' was' : 's were'} not entered yet.`, leftOut(unplayed.map(d => d.name))].filter(Boolean).join(' ') : '');
  }
  /** Every available deck of the format, with the library's legality where it knows the deck. */
  function deckPool(tagged = true): DeckSummary[] {
    const pool = new Map<string, DeckSummary>();
    for (const deck of decks) if (deck.format === format && !deck.unavailable) pool.set(deck.id, deck);
    for (const agent of available) for (const deck of agent.decks) if (!deck.unavailable && !pool.has(deck.id)) pool.set(deck.id, decks.find(known => known.id === deck.id) ?? deck);
    return tagged ? [...pool.values()].filter(hasTags) : [...pool.values()];
  }
  /** Draft decks (work in progress) enter only when picked by hand. */
  const isDraft = (deck: {tags?: string[]}) => Boolean(deck.tags?.includes(DRAFT_TAG));
  const flaggedPool = deckPool().filter(deckIssue);
  /** The decks of the checklist: the pool, then the format's decks missing from this computer. */
  const checklistDecks = [...deckPool(), ...decks.filter(deck => deck.format === format && deck.unavailable && hasTags(deck))];
  /** An AI entrant with a deck of its own: what the checklist ticks. A player, or a deck drawn at the start, is not. */
  const playsDeck = (p: DraftEntrant) => p.kind !== 'human' && Boolean(p.deck_id) && p.deck_id !== 'random';
  const enteredDecks = new Map<string, number>();
  for (const p of entrants) if (playsDeck(p)) enteredDecks.set(p.deck_id, (enteredDecks.get(p.deck_id) ?? 0) + 1);
  /** Whether a deck can enter with its default pilot, and if not, why. */
  function deckEntry(deck: DeckSummary): DeckEntry {
    const issues = deckIssues({...deck, format}, {kind: 'local'});
    const error = issues.find(issue => issue.level === 'error');
    if (error) return {reason: error.reason};
    const pilot = pilotFor(deck.id);
    if (!pilot) return {reason: preferred ? `${entrantName(preferred.agent, preferred.playbook)} does not play this deck` : 'No agent masters this deck'};
    return {pilot: entrantName(pilot.agent, pilot.playbook), note: issues.map(issue => issue.reason).join('. ') || undefined};
  }
  /** A deck ticked by hand enters once, drafts and decks with warnings too; unticked, every AI entrant playing it leaves. */
  function toggleDeck(deck: DeckSummary, on: boolean) {
    setFieldNote('');
    if (!on) { clearDecks([deck]); return; }
    const pilot = pilotFor(deck.id);
    if (pilot && !enteredDecks.has(deck.id)) addMany([{...pilot, deck}]);
  }
  function clearDecks(shown: DeckSummary[]) {
    const ids = new Set(shown.map(deck => deck.id));
    setFieldNote('');
    setEntrants(current => current.filter(p => !playsDeck(p) || !ids.has(p.deck_id)));
  }
  /** "Select all": the decks shown and not entered yet, each piloted by the Default agent. The
   * others stay out, and the note names them. */
  function selectDecks(shown: DeckSummary[]) {
    const every = shown.filter(deck => !enteredDecks.has(deck.id) && !deck.unavailable);
    const drafts = every.filter(isDraft);
    const all = every.filter(deck => !isDraft(deck));
    // By default only decks without warnings or errors; the toggle adds those that can be made legal.
    const skipped = includeFlagged ? [] : all.filter(deckIssue);
    const illegal = includeFlagged ? all.filter(deck => deck.legality?.status === 'illegal') : [];
    const pool = all.filter(deck => !skipped.includes(deck) && !illegal.includes(deck));
    const chosen: EntrantOption[] = []; const orphans: string[] = [];
    for (const deck of pool) {
      const pilot = pilotFor(deck.id);
      if (!pilot) { orphans.push(deck.name); continue; }
      chosen.push({...pilot, deck});
    }
    addMany(chosen);
    setFieldNote([
      drafts.length ? `${drafts.length} draft deck${drafts.length === 1 ? '' : 's'} left out: tick ${drafts.length === 1 ? 'it' : 'them'} by hand to enter ${drafts.length === 1 ? 'it' : 'them'}.` : '',
      skipped.length ? `${skipped.length} deck${skipped.length === 1 ? '' : 's'} skipped, warnings or errors: ${skipped.map(d => d.name).join(', ')}.` : '',
      illegal.length ? `Not added, cannot be made legal: ${illegal.map(d => d.name).join(', ')}.` : '',
      leftOut(orphans),
    ].filter(Boolean).join(' '));
  }
  /** A tag series: each deck with its default pilot, as Select all does. */
  function addTagSeries(chosen: DeckSummary[]) {
    addMany(chosen.flatMap(deck => { const pilot = pilotFor(deck.id); return pilot ? [{...pilot, deck}] : []; }));
    setFieldNote(leftOut(chosen.filter(deck => !pilotFor(deck.id)).map(deck => deck.name)));
  }
  /** "Every deck": one entrant per mastered deck of this pilot, in place of the entrant. */
  function expandDecks(entrant: DraftEntrant) {
    const agent = available.find(a => a.id === entrant.agent_id);
    if (!agent) return;
    const agentDecks = agent.decks.filter(d => { const known = decks.find(item => item.id === d.id) ?? d; return !d.unavailable && !isDraft(known) && hasTags(known); });
    setEntrants(current => {
      const base = Math.max(0, ...current.map(p => p.key));
      return current.flatMap(p => p.key !== entrant.key ? [p] : agentDecks.map((deck, i) => toEntrant({agent, playbook: entrant.playbook || false, deck}, base + i + 1)));
    });
  }
  function update(key: number, patch: Partial<DraftEntrant>) { setEntrants(current => current.map(p => p.key === key ? {...p, ...patch} : p)); }
  const n = entrants.length;
  const hasHuman = entrants.some(p => p.kind === 'human');
  useEffect(()=>{
    const desired=chosenMatchLimit.current ?? (hasHuman ? '' : DEFAULT_MATCH_LIMIT);
    const matchLimit=hasHuman ? desired : desired || DEFAULT_MATCH_LIMIT;
    setSettings(current=>current.matchLimit===matchLimit ? current : {...current,matchLimit});
  },[hasHuman]);
  const rr = kind === 'round_robin' || kind === 'round_robin_cut' || kind === 'groups_cut';
  const season = kind.startsWith('random_season');
  const commanderSeason = format === 'commander' && season;
  const matchStep = n % 4 === 0 ? 1 : n % 2 === 0 ? 2 : 4;
  const roundDefault = Math.max(1, Math.ceil(Math.log2(Math.max(n, 2))));
  const seasonDefault = commanderSeason && !allowSeasonByes ? Math.ceil(roundDefault / matchStep) * matchStep : roundDefault;
  const seasonFieldLabel = commanderSeason ? 'Season matches per player' : season ? 'Season rounds' : 'Swiss rounds';
  const swiss = kind === 'swiss' || kind === 'swiss_cut';
  const playoffs = ['single', 'double', 'round_robin_cut', 'swiss_cut', 'groups_cut', 'random_season_cut'].includes(kind);
  const cutField = kind === 'round_robin_cut' || kind === 'swiss_cut' || kind === 'random_season_cut';
  const availableFormats = COMPETITION_FORMATS.filter(f => format !== 'commander' || ['single', 'groups_cut', 'random_season', 'random_season_cut'].includes(f.id));
  const swissRounds = rounds === null ? seasonDefault : rounds === '' ? NaN : Number(rounds);
  const playoffCut = cut === null ? Math.min(Math.max(n, 2), 4) : cut === '' ? NaN : Number(cut);
  const whole = (value: number, low: number, high: number) => Number.isInteger(value) && value >= low && value <= high;
  const powerFour = (value: number): boolean => value >= 4 && Number.isInteger(Math.log(value) / Math.log(4));
  // Every deck an entrant could play, so a random pick cannot surprise anyone.
  const entrantDecks = (p: DraftEntrant) => {
    const pool = p.kind === 'human' ? decks : p.agent_id === 'random' ? available.flatMap(a => a.decks) : available.find(a => a.id === p.agent_id)?.decks ?? [];
    return pool.filter(d => d.id === p.deck_id || (p.kind !== 'human' && p.deck_id === 'random'))
      .map(d => decks.find(known => known.id === d.id) ?? d)
      // A random draw never picks a deck that cannot be made legal: those leave the pool.
      .filter(d => p.deck_id !== 'random' || (d.legality?.status !== 'illegal' && hasTags(d)));
  };
  const checkedDecks = [...new Map(entrants.flatMap(entrantDecks).map(d => [d.id, d])).values()];
  const flaggedDecks = checkedDecks.filter(d => d.legality && d.legality.status !== 'ok');
  // Deck warnings sit on each entrant row, folded behind an icon; the keys of the open rows.
  const [openIssues, setOpenIssues] = useState<Set<number>>(new Set());
  const toggleIssues = (key: number) => setOpenIssues(current => { const next = new Set(current); if (!next.delete(key)) next.add(key); return next; });
  const validation = n < 2 ? 'Add at least two entrants.'
    : checkedDecks.some(d => d.legality?.status === 'illegal') ? 'A selected deck cannot be made legal. Fix it or choose another deck.'
    : entrants.some(p => p.kind === 'human' ? !decks.some(d => d.id === p.deck_id && d.format === format && !d.unavailable) : !(p.agent_id === 'random' ? available.length > 0 && p.deck_id === 'random' : available.some(a => a.id === p.agent_id && (p.deck_id === 'random' || a.decks.some(d => d.id === p.deck_id && !d.unavailable))))) ? 'Choose a local deck for the player and an available agent with a mastered deck for each AI.'
    : entrants.some(p => p.kind !== 'human' && p.deck_id === 'random' && !entrantDecks(p).length) ? deckTags.length ? `A random deck needs at least one legal mastered deck tagged ${deckTags.join(' or ')}. Choose other tags or another agent.` : 'A random deck needs at least one legal mastered deck. Fix a deck in Decks or choose another agent.'
    : entrants.some(p => p.kind !== 'human' && p.playbook && !available.some(a => a.id === p.agent_id && supportsPlaybookVariant(a))) ? 'A Playbook entrant needs a pilot that supports the Playbook variant.'
    : rr && !whole(legs, 1, 10) ? 'Choose a whole number of round-robin legs from 1 to 10.'
    : cutField && !whole(playoffCut, 2, n) ? `Choose between 2 and ${n} playoff qualifiers.`
    : format === 'commander' && n < 4 ? 'Commander needs at least four entrants, with four players per table.'
    : format === 'commander' && !season && n % 4 ? 'Commander elimination/groups need complete four-player tables. Use a random season for other field sizes.'
    : format === 'commander' && kind === 'single' && !powerFour(n) ? 'Commander elimination needs 4, 16, 64… entrants. Use a season with playoffs for other fields.'
    : format === 'commander' && cutField && !powerFour(playoffCut) ? 'Commander playoffs need 4, 16, 64… qualifiers.'
    : kind === 'groups_cut' && (!whole(groups, 2, Math.floor(n / 2)) || !whole(qualifiers, 1, Math.floor(n / groups))) ? 'Every group needs at least two entrants and enough places for its qualifiers.'
    : format === 'commander' && kind === 'groups_cut' && (groups * 4 !== n || !powerFour(groups * qualifiers)) ? 'Commander groups need exactly four entrants and a total of 4, 16, 64… playoff qualifiers.'
    : season && !whole(swissRounds, 1, 100) ? commanderSeason ? 'Choose 1 to 100 season matches per player.' : 'Choose 1 to 100 season rounds.'
    : commanderSeason && !allowSeasonByes && n * swissRounds % 4 !== 0 ? `With ${n} entrants, choose a multiple of ${matchStep} matches per player, or allow season byes. The number of player appearances must be divisible by four.`
    : playoffs && !whole(playoffWins, 1, 10) ? 'Choose 1 to 10 match wins to advance.'
    : swiss && !whole(swissRounds, 1, n) ? `Choose a whole number of Swiss rounds from 1 to ${n}.`
    : kind === 'loss_limit' && !whole(losses, 1, 100) ? 'Choose a whole number of losses from 1 to 100.' : '';
  const structure = { type: kind, format,
    ...(rr ? {legs} : {}), ...(swiss || season ? {rounds: swissRounds} : {}), ...(kind === 'loss_limit' ? {losses} : {}), ...(cutField ? {cut: playoffCut} : {}),
    ...(kind === 'groups_cut' ? {groups, qualifiers_per_group: qualifiers} : {}),
    ...(commanderSeason ? {allow_season_byes: allowSeasonByes} : {}),
    ...(playoffs ? {playoff_wins: playoffWins, reseed: kind !== 'double' && reseed, seed_advantage: seedAdvantage} : {}) };
  // The backend counts matches with its own scheduler; the form only shows it.
  const planKey = validation ? '' : JSON.stringify({...structure, entrants: entrants.map(p => p.kind === 'human' ? {kind: 'human'} : {})});
  const [plan, setPlan] = useState<CompetitionPlan | null>(null);
  const [planError, setPlanError] = useState('');
  useEffect(() => {
    setPlan(null); setPlanError('');
    if (!planKey) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      planLocalCompetition(JSON.parse(planKey) as Record<string, unknown>, controller.signal)
        .then(value => { if (!controller.signal.aborted) setPlan(value); })
        .catch((reason: unknown) => { if (!controller.signal.aborted) setPlanError(reason instanceof Error ? reason.message : 'Could not estimate the competition size.'); });
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [planKey]);
  const expected = validation || `${n} entrants · ${format !== 'commander' ? 'duels' : 'four-player tables'}${playoffs ? ` · first to ${playoffWins} playoff match win${playoffWins > 1 ? 's' : ''}` : ''}`;
  async function launch() {
    setBusy(true); setError('');
    try {
      if (validation) throw new Error(validation);
      // A pending or transient health read must not leave an otherwise valid
      // form permanently disabled. Recheck before creating any event.
      if (!ready) {
        const observed = await loadStatus();
        if (!observed.engine.healthy || observed.engine.url.replace(/\/$/, '') !== engineUrl.replace(/\/$/, '')) {
          throw new Error('The local Engine is not ready yet. Start it above, wait for preparation to finish, then try again. No competition was created.');
        }
      }
      const competition = await createLocalCompetition({ ...structure, name, seeding,
        entrants: entrants.map(({agent_id, deck_id, name: displayName, kind: participantKind, playbook}) => ({agent_id, deck_id, name: displayName, ...(participantKind === 'human' ? {kind: 'human'} : playbook ? {playbook} : {})})),
        official_tiebreakers: officialTiebreakers, ...(manualStart ? {manual_start: true} : {}), include_flagged_decks: includeFlagged, ...(deckTags.length ? {deck_tags: deckTags} : {}),
        engine_url: engineUrl, ...playSettingsPayload(settings, hasHuman, seatCount(format)),
      });
      draft?.clear();
      onCreated(competition);
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not create the competition.'); }
    finally { setBusy(false); }
  }
  return <div className="competition-builder" onChangeCapture={() => {if (error) setError('');}}>
    {!ready && !enginePreparing && engineError && <Notice tone="error">Engine preparation failed: {engineError} You can retry without launching a competition.</Notice>}
    {!ready && <section className="setup-card runtime-setup"><h3>{enginePreparing || engineBusy ? 'Preparing your game engine…' : 'Start your game engine'}</h3><p>The competition needs the local Engine. Keep preparing below while it starts; no matches are launched by this button.</p>{onStartEngine && <AsyncActionButton loading={engineBusy || enginePreparing} loadingLabel="Preparing Engine…" onClick={async () => {setEngineBusy(true); setError(''); try {await onStartEngine();} catch (reason) {setError(reason instanceof Error ? reason.message : 'Could not start Engine.');} finally {setEngineBusy(false);}}}>Start game engine</AsyncActionButton>}</section>}
    <section className="setup-card"><header className="feature-heading"><div><span className="section-kicker">Competition</span><h2>Your players. Your tournament.</h2><p>{isBestOfThree(format) ? 'Legacy matches are best of three Magic games.' : format === 'open' ? 'Open matches are one two-player Magic game, with any deck.' : 'Commander matches are one four-player Magic game.'} Playoff series can contain several matches.</p></div></header>
      <div className="competition-form-grid">
      <label>Game format<HelpTip label="Game format">Legacy uses two-player matches, each best of three games. Open uses two-player matches of one game, with any cards and any deck size. Commander uses four-player tables. Changing format keeps entrants visible but you must reselect incompatible agents and decks.</HelpTip><FormatPicker ariaLabel="Game format" value={format} describe={item => seatCount(item) === 2 ? '1 vs 1' : '4 players'} onChange={next => {setFormat(next); setKind('single'); setSettings(current => ({...current, startingSeat: 'rotate'}));}} /></label>
      <label>Competition name<HelpTip label="Competition name">A name to find this event later in your local competition history.</HelpTip><input aria-label="Competition name" value={name} maxLength={120} onChange={e => setName(e.target.value)} /></label>
      <label>Competition format<HelpTip label="Competition format">Choose how opponents are scheduled and how a champion is determined. Commander only offers formats that can keep four players at every table.</HelpTip><select aria-label="Competition format" value={kind} onChange={e => setKind(e.target.value as LocalCompetitionKind)}>{availableFormats.map(f => <option key={f.id} value={f.id}>{f.name}</option>)}</select></label>
      <label>Initial seeding<HelpTip label="Initial seeding">The initial ranking used for groups, elimination brackets and final tiebreaks. Shuffle uses the experiment seed; registration order follows the entrant list. Season results replace this ranking for playoffs.</HelpTip><select aria-label="Initial seeding" value={seeding} onChange={e => setSeeding(e.target.value)}><option value="random">Shuffle entrants</option><option value="registration">Registration order</option></select></label>
      {rr && <label>Round-robin legs<HelpTip label="Round-robin legs">How often each pair meets in Legacy, within its group if applicable. For Commander groups, each leg is one match with all four group members.</HelpTip><input aria-label="Round-robin legs" type="number" min={1} max={10} value={legs} onChange={e => setLegs(Number(e.target.value))} /></label>}
      {cutField && <label>Playoff qualifiers<HelpTip label="Playoff qualifiers">How many entrants advance from the qualifying standings (round robin, Swiss rounds or season). Legacy accepts any number from two; Commander playoffs need 4, 16, 64… qualifiers.</HelpTip><input aria-label="Playoff qualifiers" type="number" step={1} min={2} max={Math.max(n, 2)} value={cut ?? playoffCut} onChange={e => setCut(e.target.value)} /></label>}
      {kind === 'groups_cut' && <><label>Groups<HelpTip label="Groups">Entrants are distributed in a seeded snake to balance the groups. Legacy groups differ in size by at most one. Commander requires exactly four entrants in every group.</HelpTip><input aria-label="Groups" type="number" min={2} max={Math.max(2, Math.floor(n / 2))} value={groups} onChange={e => setGroups(Number(e.target.value))} /></label><label>Qualifiers per group<HelpTip label="Qualifiers per group">The best entrants from each group advance. Group winners are seeded before runners-up, then by match percentage and the usual tiebreaks.</HelpTip><input aria-label="Qualifiers per group" type="number" min={1} max={Math.max(1, Math.floor(n / groups))} value={qualifiers} onChange={e => setQualifiers(Number(e.target.value))} /></label></>}
      {(swiss || season) && <label>{seasonFieldLabel}<HelpTip label={seasonFieldLabel}>{commanderSeason ? 'Real matches per player when byes are disabled. Players may rest between four-player tables without receiving points. For equal counts, entrants × matches per player must be divisible by four. With byes enabled, a bye counts toward this quota instead of a real match and awards 3 standings points, never a played-match win.' : season ? 'Every entrant plays once per round, except a rotating bye in odd Legacy fields. Opponents are randomized without using standings; repeat opponents are reduced where possible.' : 'Each round pairs entrants with similar points. Opponent repeats are minimized. Nobody is eliminated.'}</HelpTip><input aria-label={seasonFieldLabel} type="number" step={commanderSeason && !allowSeasonByes ? matchStep : 1} min={commanderSeason && !allowSeasonByes ? matchStep : 1} max={season ? 100 : Math.max(n, 1)} value={rounds ?? swissRounds} onChange={e => setRounds(e.target.value)} /></label>}
      {commanderSeason && <label><span>Allow season byes<HelpTip label="Allow season byes">Allows any match quota. At most three entrants receive one seeded bye to fill otherwise incomplete player appearances. Each awarded bye gives 3 standings points but no real win, match, game or replay. Ordinary rests between scheduled tables do not award points.</HelpTip></span><input aria-label="Allow season byes" type="checkbox" checked={allowSeasonByes} onChange={e => setAllowSeasonByes(e.target.checked)} /></label>}
      <label><span>Start each match by hand<HelpTip label="Start each match by hand">On: matches are played one at a time and each one waits for you to press "Start next match", so you can record it or comment on it live. Off: matches follow one another.</HelpTip></span><input aria-label="Start each match by hand" type="checkbox" checked={manualStart} onChange={e => setManualStart(e.target.checked)} /></label>
      <label><span>Official Magic tiebreakers<HelpTip label="Official Magic tiebreakers">Off: points, then the entrant's real game-win %, then the average of opponents' real match-win % and game-win %. On: the official Magic tournament order (points, opponents' match-win %, game-win %, opponents' game-win %) with every percentage counted at least 33% in tiebreakers. The table always shows the entrant's real game-win %.</HelpTip></span><input aria-label="Official Magic tiebreakers" type="checkbox" checked={officialTiebreakers} onChange={e => setOfficialTiebreakers(e.target.checked)} /></label>
      {kind === 'loss_limit' && <label>Losses before elimination<HelpTip label="Losses before elimination">An entrant is eliminated after this many match losses. Errors and interrupted matches never count as losses.</HelpTip><input aria-label="Losses before elimination" type="number" min={1} max={100} value={losses} onChange={e => setLosses(Number(e.target.value))} /></label>}
      {playoffs && <><label>Playoff match wins to advance<HelpTip label="Playoff match wins to advance">How many complete matches a participant must win to take a playoff series. In Legacy, four wins means a best-of-seven series of matches; each match itself is best of three Magic games. Stop as soon as someone reaches the target. Commander series keep all four participants until one reaches the target.</HelpTip><input aria-label="Playoff match wins to advance" type="number" min={1} max={10} value={playoffWins} onChange={e => setPlayoffWins(Number(e.target.value))} /><small>{format !== 'commander' ? `Best of ${playoffWins * 2 - 1} matches` : `First to ${playoffWins} match wins`}</small></label>
      {kind !== 'double' && <label><span>Reseed after each round<HelpTip label="Reseed after each round">Preserve the qualification ranking throughout playoffs. In Legacy, the best surviving seed faces the lowest surviving seed each round. Commander redistributes surviving seeds across balanced four-player tables. A fixed Legacy bracket preserves its original paths instead.</HelpTip></span><input aria-label="Reseed after each round" type="checkbox" checked={format === 'commander' || reseed} disabled={format === 'commander'} onChange={e => setReseed(e.target.checked)} /></label>}
      <label><span>Higher-seed opening advantage<HelpTip label="Higher-seed opening advantage">The best seed starts the first match of the series. Later series matches rotate the opening seat. This chooses the first game of a Legacy match only; later games follow normal match rules. Overrides Opening seat during playoffs, not during the season.</HelpTip></span><input aria-label="Higher-seed opening advantage" type="checkbox" checked={seedAdvantage} onChange={e => setSeedAdvantage(e.target.checked)} /></label></>}
      </div><p className="competition-explainer">{COMPETITION_FORMATS.find(f => f.id === kind)?.description}</p>
      {commanderSeason && n >= 4 && whole(swissRounds, 1, 100) && (allowSeasonByes || n * swissRounds % 4 === 0) && <p className="competition-explainer" aria-label="Commander season plan">{n} entrants · {swissRounds} {allowSeasonByes ? 'match-or-bye opportunities' : 'real matches'} per player · {Math.floor(n * swissRounds / 4)} four-player matches · {allowSeasonByes ? n * swissRounds % 4 : 0} awarded byes. Each bye awards 3 standings points, not a played win.</p>}
      <p className="muted">{format !== 'commander' ? 'Odd fields receive byes. Elimination brackets accept non-power-of-two fields.' : 'Every Commander table has four players. Seasons accept any field of at least four entrants. Equal real-match counts require entrants × matches per player divisible by four; optional byes allow other quotas. Elimination fields and playoff cuts still need 4, 16, 64… entrants.'} Initial seed is the final tie-breaker; shuffled seeding makes that order reproducible from the experiment seed.</p>
    </section>
    <section className="setup-card"><header className="feature-heading"><div><span className="section-kicker">Entrants · {n}</span><h2>Build your field</h2><p>Each entrant is a player or AI with its deck choice. Human matches use shared-screen handovers on this computer; AI entries can reuse an agent with different decks or strategies. Random agents and decks are drawn once, from the tournament seed, when the competition starts.</p></div></header>
      <div className="entrant-bulk" role="group" aria-label="Add several entrants">
        <AgentPicker className="entrant-bulk-field" label="Default agent" ariaLabel="Default agent" help="The agent that pilots every deck you add: the decks you tick, Add random decks, and a deck chosen on a row. Changing it also changes the entrants already added, except those whose agent you chose on their row. By default it is the latest general agent: the format pilot that plays every imported deck, in its newest Playbook variant. A deck it does not play is left out, never given to another agent." placeholder={general ? `Latest general agent (${entrantName(general.agent, general.playbook)})` : 'Automatic (first agent that masters the deck)'} agents={agents} format={format} automaticLabel={general ? 'Automatic (first agent that masters the deck)' : undefined} agentId={defaultChoice.agentId} playbook={defaultChoice.playbook} onChange={({agentId, playbook}) => chooseDefaultAgent(agentOptionValue(agentId, playbook))} />
        {offeredTags.length > 0 && <div className="entrant-bulk-field" role="group" aria-label="Deck tags"><span className="entrant-bulk-label">Deck tags<HelpTip label="Deck tags">Only decks with at least one of the chosen tags enter: Add random decks, the deck checklist, the deck menus of the entrants, and the random decks drawn when the competition starts. With no tag chosen, every deck may enter. Entrants already added stay.</HelpTip></span>
          <div className="dl-chips">{offeredTags.map(tag => { const on = deckTags.includes(tag); return <button key={tag} type="button" aria-pressed={on} className={on ? tagClass(tag) : 'deck-tag deck-tag-off'} onClick={() => setChosenTags(on ? chosenTags.filter(item => item !== tag) : [...chosenTags, tag])}>{on ? '✓ ' : ''}{tag}</button>; })}{deckTags.length > 0 && <button type="button" className="dl-link" onClick={() => setChosenTags([])}>All decks</button>}</div></div>}
        <div className="entrant-bulk-field"><span className="entrant-bulk-label">Random decks<HelpTip label="Random decks">Adds this many decks drawn at random among your legal decks of the format (with a chosen tag, if any), never one already entered, each piloted by the Default agent. With a seed in the play settings, the same draw repeats.</HelpTip></span>
          <div className="entrant-bulk-row"><input aria-label="Number of random decks" type="number" min={1} max={Math.max(1, deckPool().length)} value={randomCount} onChange={e => setRandomCount(Number(e.target.value))} /><button type="button" disabled={!options.length || !(randomCount >= 1)} onClick={addRandomDecks}>Add {Number.isFinite(randomCount) && randomCount >= 1 ? Math.floor(randomCount) : 'N'} random deck{randomCount === 1 ? '' : 's'}</button></div></div>
        <div className="entrant-bulk-field"><span className="entrant-bulk-label">All agents<HelpTip label="All agents">Add all agents enters each general agent and its Playbook variants, with a deck drawn at start.</HelpTip></span>
          <div className="entrant-bulk-row"><button type="button" disabled={!options.length} onClick={addAllAgents}>Add all agents</button></div></div>
        <DeckTagSeries decks={deckPool(false)} entered={new Set(entrants.filter(p => p.kind !== 'human').map(p => p.deck_id))} pilotName={deckId => { const pilot = pilotFor(deckId); return pilot ? entrantName(pilot.agent, pilot.playbook) : null; }} onAdd={addTagSeries} />
        {flaggedPool.length > 0 && <label className="entrant-bulk-flagged"><input type="checkbox" checked={includeFlagged} onChange={event => setIncludeFlagged(event.target.checked)} /> Include decks with warnings or errors ({flaggedPool.length})</label>}
      </div>
      <DeckChecklist decks={checklistDecks} entered={enteredDecks} entryOf={deckEntry} onToggle={toggleDeck} onSelectAll={selectDecks} onClearAll={clearDecks}
        summary={plan ? `${span(plan.matches)} planned match${plan.matches.max === 1 ? '' : 'es'}` : validation ? 'matches counted once the setup is complete' : planError ? 'match count unavailable' : 'counting matches…'} />
      {fieldNote && <p className="muted entrant-bulk-note" role="status">{fieldNote}</p>}
      <div className="entrant-add"><AgentPicker label="Add an entrant" ariaLabel="Add an entrant" help="Add any number of local players or AIs allowed by this competition format. Humans pass the screen before revealing their hands; this does not invite online players. An AI uses only its mastered decks; its Playbook variant is steered by the deck's shared playbook and may enter next to the plain pilot. Players can import local or League decks." placeholder="Choose a player or AI…" agents={agents} format={format} leading={[{value: 'human', label: 'Local player'}]} randomLabel={available.length > 0 ? 'Random agent · drawn at start' : undefined} agentId="" onChange={({agentId, playbook}) => {if (agentId === 'human') setEntrants(current => {const key=Math.max(0, ...current.map(p=>p.key))+1; return [...current, {key, kind: 'human', agent_id: '', deck_id: '', name: current.some(p=>p.kind==='human') ? `Player ${key}` : 'You'}];}); else if (agentId === 'random') setEntrants(current => [...current, {key: Math.max(0, ...current.map(p => p.key)) + 1, agent_id: 'random', deck_id: 'random', name: RANDOM_AGENT_NAME}]); else {const agent = available.find(a => a.id === agentId); if (agent) add(agent, playbook);}}} /></div>
      {!eligible.length && <p>Add local players, or create a {formatLabel(format)} agent in Agents if you want AI entrants.</p>}
      {!n && <div className="competition-empty">Your competition starts here. Add players or agents individually, or bring in your entire agent collection.</div>}
      <ol className="competition-entrants">{entrants.map((p, index) => {const agent = available.find(a => a.id === p.agent_id); const deck = p.kind==='human' ? decks.find(d=>d.id===p.deck_id) : agent?.decks.find(d => d.id === p.deck_id) ?? agent?.decks[0]; return <li key={p.key}>
        <span className="entrant-seed">{index + 1}</span>{deck ? <DeckArtwork deck={deck} className="entrant-art" /> : <span className="entrant-art" aria-hidden="true" />}<ParticipantKindPicker kind={p.kind ?? 'agent'} onChange={next => {const choice = pilotFor('random'); update(p.key, {kind: next, manual: false, playbook: next === 'human' ? false : choice?.playbook ?? false, agent_id: next === 'human' ? '' : choice?.agent.id ?? '', deck_id: next === 'human' ? '' : 'random', name: next === 'human' ? hasHuman && p.kind!=='human' ? `Player ${index+1}` : 'You' : entrantName(choice?.agent, choice?.playbook)});}} />
        <label className="entrant-name">Entrant name<HelpTip label={`Entrant ${index + 1} name`}>The display name for this entrant in standings and brackets. Keep the pilot's name to get a memorable one when the competition starts (the same for the same agent and deck, never twice in one competition); the pilot's name stays shown under it. A name you type is kept.</HelpTip><input aria-label={`Entrant ${index + 1} name`} value={p.name} maxLength={100} onChange={e => update(p.key, {name: e.target.value})} /><small>{p.kind === 'human' ? 'Local player' : p.agent_id === 'random' ? 'Agent and deck drawn when the competition starts' : agent ? `${entrantName(agent, p.playbook)}${p.deck_id === 'random' ? ' · deck drawn at start' : ''}` : 'Unavailable agent'}</small></label>
        <ParticipantDeckPicker prefix={`Entrant ${index + 1} `} kind={p.kind ?? 'agent'} agentId={p.agent_id} playbook={p.playbook} deckId={p.deck_id} agents={agents} decks={(p.kind === 'human' ? decks.filter(d => d.format === format) : masteredDecks).filter(d => hasTags(d) || d.id === p.deck_id)} onAgent={({agentId, playbook}) => update(p.key, {agent_id: agentId, playbook, manual: true, deck_id: 'random', ...(p.name === entrantName(agent, p.playbook) || p.name === RANDOM_AGENT_NAME ? {name: agentId === 'random' ? RANDOM_AGENT_NAME : entrantName(eligible.find(a => a.id === agentId), playbook)} : {})})} format={format} onDeck={id => id === 'every' ? expandDecks(p) : setEntrants(current => current.map(item => item.key === p.key ? entrantDeckChoice(item, id) : item))} onImported={refreshDecks ?? (() => {})} includeFlagged={includeFlagged} />
        {(() => {
          const issues = entrantDecks(p).filter(d => d.legality && d.legality.status !== 'ok');
          if (!issues.length) return <span className="entrant-issue-slot" aria-hidden="true" />;
          const illegal = issues.some(d => d.legality?.status === 'illegal');
          const open = openIssues.has(p.key);
          const subject = issues.length === 1 ? issues[0].name : `${issues.length} decks of entrant ${index + 1}`;
          return <button type="button" className={`entrant-issue-toggle ${illegal ? 'illegal' : 'adjusted'}`} aria-expanded={open} aria-controls={`entrant-issues-${p.key}`} aria-label={`${open ? 'Hide' : 'Show'} ${illegal ? 'errors' : 'warnings'} for ${subject}`} title={illegal ? 'This deck cannot be made legal' : 'Matches will play an adjusted copy'} onClick={() => toggleIssues(p.key)}>{illegal ? '⛔' : '⚠'}</button>;
        })()}
        <button type="button" className="entrant-remove" aria-label={`Remove entrant ${index + 1}`} onClick={() => setEntrants(current => current.filter(item => item.key !== p.key))}>Remove</button>
        {openIssues.has(p.key) && <div className="entrant-issues" id={`entrant-issues-${p.key}`}>{entrantDecks(p).map(deck => <DeckLegalityNotice key={deck.id} legality={deck.legality} name={deck.name} />)}</div>}</li>;})}</ol>
    </section>
    <PlaySettings value={settings} onChange={next=>{if(next.matchLimit!==settings.matchLimit){chosenMatchLimit.current=next.matchLimit;draft?.set('chosenMatchLimit',next.matchLimit);}setSettings(next);}} hasHuman={hasHuman} seats={seatCount(format)} />
    {flaggedDecks.length > 0 && <p className="muted entrant-issue-count" role="status">{flaggedDecks.length} deck{flaggedDecks.length === 1 ? '' : 's'} with {flaggedDecks.some(d => d.legality?.status === 'illegal') ? 'errors or warnings' : 'warnings'}: open the icon on an entrant to see details.</p>}
    {validation && <p id="competition-start-validation" className="competition-validation" role="status">{validation}</p>}
    <section className="launch-bar"><div><strong>{expected}</strong>{plan && <CompetitionSize plan={plan} />}{planError && <small role="status">Size estimate unavailable: {planError}</small>}<small>{ready ? 'Engine ready' : 'Engine status will be checked before starting'}</small><small>Keep the app open. Errors pause the competition; completed results remain saved.</small></div><AsyncActionButton className="launch-button" loading={busy} loadingLabel="Creating competition…" aria-describedby={validation ? 'competition-start-validation' : undefined} onClick={() => void launch()}>Start competition</AsyncActionButton></section>
    {error && <Notice tone="error" ref={errorNotice} tabIndex={-1}>{error}</Notice>}
  </div>;
}

/** The list of competitions, or the page of the one that is open. */
export default function CompetitionHistory({initialId, onCreate, form, onWatch, onReplays, onSelect}: {initialId?: string; onCreate: () => void; /** The creation form, shown here only while there is no competition at all. */ form?: ReactNode; onWatch: (job: Job) => void; onReplays: (id?: string) => void; onSelect?: (id: string) => void}) {
  const [items, setItems] = useState<CompetitionCard[]>([]);
  const [english, setEnglish] = useState(readEnglishNames);
  const [selectedId, setSelectedId] = useState(initialId ?? '');
  const [loadError, setLoadError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  // The URL (initialId) can change under us: back/forward between competitions.
  useEffect(() => { setSelectedId(initialId ?? ''); }, [initialId]);
  function choose(id: string) { setSelectedId(id); onSelect?.(id); }
  useEffect(() => {
    // An open competition follows itself: the list is not read behind it.
    if (selectedId) return;
    let active = true;
    const stop = watchRoute(COMPETITION_CARDS_PATH, 2000, loadCompetitionCards, raw => (raw as {items: CompetitionCard[]}).items,
      cards => { if (active) { setItems(cards); setLoadError(''); setLoading(false); } },
      reason => { if (active) { setLoadError(reason.message || 'Could not load competitions.'); setLoading(false); } });
    return () => { active = false; stop(); };
  }, [selectedId, retry]);
  if (selectedId) return <div className="competition-history"><CompetitionPage key={selectedId} id={selectedId} preview={items.find(c => c.id === selectedId)} english={english} onEnglish={on => { saveEnglishNames(on); setEnglish(on); }}
    onBack={() => choose('')} onDeleted={id => { setItems(current => current.filter(c => c.id !== id)); choose(''); }} onWatch={onWatch} onReplays={onReplays} /></div>;
  const empty = !loading && !loadError && !items.length;
  return <div className="competition-history">
    <header className="competition-list-heading"><h2>{empty ? 'Your first competition' : 'Your competitions'}</h2>{(!empty || !form) && <button type="button" className="primary-action" onClick={onCreate}>New competition</button>}</header>
    {loadError && <Notice tone="error" onRetry={() => { setLoading(!items.length); setLoadError(''); setRetry(value => value + 1); }} retryLabel="Retry loading">{loadError} {items.length ? 'Previously loaded results remain visible.' : 'Saved competitions could not be loaded.'} Retrying automatically.</Notice>}
    {loading && !loadError && <Skeleton label="your competitions" rows={3} height={92} />}
    {empty && (form ?? <EmptyState className="setup-card" title="Let your agents compete.">Run a bracket, a round robin or a Swiss event, then follow the results here.</EmptyState>)}
    <div className="competition-history-grid">{items.map(c => {
      const winner = english && c.winnerEnglishName || c.winnerName;
      return <button type="button" className="competition-history-card" key={c.id} onClick={() => choose(c.id)}><small>{competitionLabel(c.type)} · {new Date(c.createdAt).toLocaleDateString()}</small><h3>{c.name}</h3><span className={`competition-status ${c.status}`}>{c.status}</span><p>{c.entrantCount} entrants · {c.encounters} encounter{c.encounters === 1 ? '' : 's'} completed · {c.matchesPlayed} match{c.matchesPlayed === 1 ? '' : 'es'} played</p><strong>{winner ? `Winner · ${winner}` : c.error ? 'Needs attention' : 'Open competition →'}</strong></button>;
    })}</div>
  </div>;
}
