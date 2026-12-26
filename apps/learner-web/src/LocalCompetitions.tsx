import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import AgentPicker from './AgentPicker';
import { defaultAgentChoice, latestGeneralAgent, mastersDeck } from './agent-choices';
import AsyncActionButton from './AsyncActionButton';
import ConfirmPanel from './ConfirmPanel';
import { agentOptionValue, agentUnavailable, formatAgents, parseAgentOption, playbookSuffix, supportsPlaybookVariant, type PlaybookChoice } from './playbook-variant';
import PlaySettings, { DEFAULT_MATCH_LIMIT, DEFAULT_PLAY_SETTINGS, MATCH_LIMITS, matchLimitLabel, playSettingsPayload } from './PlaySettings';
import { DeckArtwork } from './DeckVisuals';
import DeckLegalityNotice from './DeckLegalityNotice';
import { isFlaggedDeck } from './deck-readiness';
import DeckTagSeries from './DeckTagSeries';
import { DRAFT_TAG, allTags, tagClass } from './deck-library';
import './deck-library.css';
import { agentOptions, bracketLayout, drawDistinct, reseededLayout, seededRandom, type BracketNode, type EntrantOption } from './competition-helpers';
import HelpTip from './HelpTip';
import { hasTranslations, inEnglish, readEnglishNames, saveEnglishNames } from './entrant-translation';
import { EntrantBadge } from './PlayerPortrait';
import { ParticipantKindPicker, ParticipantDeckPicker } from './ParticipantPicker';
import Notice from './Notice';
import FormatPicker from './FormatPicker';
import { formatLabel, isBestOfThree, seatCount, type DeckFormat } from './deck-search';
import EmptyState from './EmptyState';
import { ApiError, controlLocalCompetition, retryCompetitionMatch, endCompetitionMatch, disqualifyCompetitionEntrant, setCompetitionMatchLimit, setCompetitionParallelMatches, createLocalCompetition, deleteLocalCompetition, loadJob, loadLocalCompetition, loadLocalCompetitions, loadStatus, planLocalCompetition, watchRoute,
  type CompetitionEntrant, type CompetitionMatch, type CompetitionPlan, type CompetitionStanding, type DeckSummary, type Job, type LocalCompetition, type LocalCompetitionKind, type ProgrammaticAgent, type Range } from './api';

export const COMPETITION_FORMATS: Array<{id: LocalCompetitionKind; name: string; description: string}> = [
  {id: 'single', name: 'Single elimination', description: 'One loss eliminates an entrant. Winners advance through a seeded bracket.'},
  {id: 'double', name: 'Double elimination', description: 'A winners bracket and a losers bracket. Two losses eliminate an entrant. The grand final resets if the undefeated finalist loses.'},
  {id: 'round_robin', name: 'Round robin', description: 'Everyone faces everyone. Choose one or several legs; the final standings determine the winner.'},
  {id: 'round_robin_cut', name: 'Round robin → playoffs', description: 'Everyone faces everyone first. The highest-ranked entrants qualify and their standings seed a single-elimination bracket.'},
  {id: 'swiss', name: 'Swiss', description: 'A fixed number of rounds, paired by similar match points. Nobody is eliminated. Repeat opponents are avoided where possible.'},
  {id: 'swiss_cut', name: 'Swiss → playoffs', description: 'A fixed number of Swiss rounds, paired by similar match points, with repeat opponents avoided where possible. The highest-ranked entrants qualify and their Swiss standings seed a single-elimination bracket.'},
  {id: 'loss_limit', name: 'Elimination after N losses', description: 'Entrants keep playing until they reach your loss limit. The last remaining entrant wins. This is not a traditional double-elimination bracket.'},
  {id: 'groups_cut', name: 'Groups → playoffs', description: 'Play within balanced seeded groups, then qualify the best entrants in each group for playoffs.'},
  {id: 'random_season', name: 'Random season', description: 'Opponents are independent of standings. Legacy uses rounds; Commander uses a match quota per player, with balanced four-player tables and optional byes.'},
  {id: 'random_season_cut', name: 'Random season → playoffs', description: 'Play a season against random opponents, then use its standings to seed the playoffs.'},
];
const label = (kind: LocalCompetitionKind) => COMPETITION_FORMATS.find(f => f.id === kind)?.name ?? kind;
const stageLabel: Record<string, string> = { winners: 'Winners bracket', losers: 'Losers bracket', final: 'Grand final', round_robin: 'Round robin', swiss: 'Swiss rounds', loss_limit: 'Survival rounds', groups: 'Group matches', season: 'Season matches' };
/** `manual`: the agent was chosen on the row, so a new Default agent leaves it as it is. */
type DraftEntrant = { key: number; agent_id: string; deck_id: string; name: string; kind?: 'human' | 'agent'; playbook?: PlaybookChoice; manual?: boolean };
type Pilot = { agent: ProgrammaticAgent; playbook: PlaybookChoice };

const entrantName = (agent: ProgrammaticAgent | undefined, playbook: PlaybookChoice = false) => agent ? `${agent.name}${playbookSuffix(playbook)}` : 'AI';
const RANDOM_AGENT_NAME = 'Random agent';
/** The "Default agent" of Add all decks, per game format, remembered for the browser session. */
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

export function CompetitionBuilder({ agents, decks = [], refreshDecks, engineUrl, ready, onCreated, onStartEngine, enginePreparing = false, engineError }: { agents: ProgrammaticAgent[]; decks?: DeckSummary[]; refreshDecks?: () => void | Promise<void>; engineUrl: string; ready: boolean; onCreated: (competition: LocalCompetition) => void; onStartEngine?: () => Promise<void>; enginePreparing?: boolean; engineError?: string }) {
  const [format, setFormat] = useState<DeckFormat>('legacy');
  const eligible = formatAgents(agents, format);
  const available = eligible.filter(a => !agentUnavailable(a));
  const [kind, setKind] = useState<LocalCompetitionKind>('single');
  const [name, setName] = useState('My local competition');
  const [entrants, setEntrants] = useState<DraftEntrant[]>([]);
  const [seeding, setSeeding] = useState('random');
  const [legs, setLegs] = useState(1);
  const [rounds, setRounds] = useState<string | null>(null);
  const [allowSeasonByes, setAllowSeasonByes] = useState(false);
  const [losses, setLosses] = useState(3);
  const [cut, setCut] = useState<string | null>(null);
  const [groups, setGroups] = useState(2);
  const [qualifiers, setQualifiers] = useState(1);
  const [playoffWins, setPlayoffWins] = useState(1);
  const [reseed, setReseed] = useState(true);
  const [seedAdvantage, setSeedAdvantage] = useState(true);
  const [officialTiebreakers, setOfficialTiebreakers] = useState(false);
  const [engineBusy, setEngineBusy] = useState(false);
  const [settings, setSettings] = useState({...DEFAULT_PLAY_SETTINGS, matchLimit: DEFAULT_MATCH_LIMIT});
  const chosenMatchLimit = useRef<string|null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const errorNotice = useRef<HTMLElement>(null);
  useEffect(() => {
    if (error) {
      errorNotice.current?.focus();
      errorNotice.current?.scrollIntoView?.({block: 'nearest'});
    }
  }, [error]);
  const [randomCount, setRandomCount] = useState(4);
  const [fieldNote, setFieldNote] = useState('');
  /** Tags the decks of the field must carry (any of them); none, every deck may enter. */
  const [chosenTags, setChosenTags] = useState<string[]>([]);
  const [defaultAgents, setDefaultAgents] = useState(readDefaultAgents);
  const defaultChoice = parseAgentOption(defaultAgents[format] ?? '');
  const general = latestGeneralAgent(available);
  const [includeFlagged, setIncludeFlagged] = useState(false);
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
  /** "Add N random decks": N distinct decks not entered yet, drawn from the decks Add all decks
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
  /** Draft decks (work in progress) enter only when picked by hand on an entrant row. */
  const isDraft = (deck: {tags?: string[]}) => Boolean(deck.tags?.includes(DRAFT_TAG));
  const flaggedPool = deckPool().filter(deckIssue);
  function addAllDecks() {
    // By default only decks without warnings or errors; the toggle adds the others.
    const every = deckPool();
    const drafts = every.filter(isDraft);
    const all = every.filter(deck => !isDraft(deck));
    const skipped = includeFlagged ? [] : all.filter(deckIssue);
    const pool = includeFlagged ? all : all.filter(deck => !deckIssue(deck));
    // The Default agent (the latest general agent unless the picker overrides it) pilots every
    // deck it masters; the others stay out, and the note names them.
    const chosen: EntrantOption[] = []; const orphans: string[] = [];
    for (const deck of pool) {
      const pilot = pilotFor(deck.id);
      if (!pilot) { orphans.push(deck.name); continue; }
      chosen.push({...pilot, deck});
    }
    addMany(chosen);
    setFieldNote([
      drafts.length ? `${drafts.length} draft deck${drafts.length === 1 ? '' : 's'} left out: pick ${drafts.length === 1 ? 'it' : 'one'} by hand on an entrant row.` : '',
      skipped.length ? `${skipped.length} deck${skipped.length === 1 ? '' : 's'} skipped, warnings or errors: ${skipped.map(d => d.name).join(', ')}.` : '',
      leftOut(orphans),
    ].filter(Boolean).join(' '));
  }
  /** A tag series: each deck with its default pilot, as Add all decks does. */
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
        official_tiebreakers: officialTiebreakers, include_flagged_decks: includeFlagged, ...(deckTags.length ? {deck_tags: deckTags} : {}),
        engine_url: engineUrl, ...playSettingsPayload(settings, hasHuman, seatCount(format)),
      });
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
        <AgentPicker className="entrant-bulk-field" label="Default agent" ariaLabel="Default agent" help="The agent that pilots every deck you add: Add all decks, Add random decks, and a deck chosen on a row. Changing it also changes the entrants already added, except those whose agent you chose on their row. By default it is the latest general agent: the format pilot that plays every imported deck, in its newest Playbook variant. A deck it does not play is left out, never given to another agent." placeholder={general ? `Latest general agent (${entrantName(general.agent, general.playbook)})` : 'Automatic (first agent that masters the deck)'} agents={agents} format={format} automaticLabel={general ? 'Automatic (first agent that masters the deck)' : undefined} agentId={defaultChoice.agentId} playbook={defaultChoice.playbook} onChange={({agentId, playbook}) => chooseDefaultAgent(agentOptionValue(agentId, playbook))} />
        {offeredTags.length > 0 && <div className="entrant-bulk-field" role="group" aria-label="Deck tags"><span className="entrant-bulk-label">Deck tags<HelpTip label="Deck tags">Only decks with at least one of the chosen tags enter: Add random decks, Add all decks, the deck menus of the entrants, and the random decks drawn when the competition starts. With no tag chosen, every deck may enter. Entrants already added stay.</HelpTip></span>
          <div className="dl-chips">{offeredTags.map(tag => { const on = deckTags.includes(tag); return <button key={tag} type="button" aria-pressed={on} className={on ? tagClass(tag) : 'deck-tag deck-tag-off'} onClick={() => setChosenTags(on ? chosenTags.filter(item => item !== tag) : [...chosenTags, tag])}>{on ? '✓ ' : ''}{tag}</button>; })}{deckTags.length > 0 && <button type="button" className="dl-link" onClick={() => setChosenTags([])}>All decks</button>}</div></div>}
        <div className="entrant-bulk-field"><span className="entrant-bulk-label">Random decks<HelpTip label="Random decks">Adds this many decks drawn at random among your legal decks of the format (with a chosen tag, if any), never one already entered, each piloted by the Default agent. With a seed in the play settings, the same draw repeats.</HelpTip></span>
          <div className="entrant-bulk-row"><input aria-label="Number of random decks" type="number" min={1} max={Math.max(1, deckPool().length)} value={randomCount} onChange={e => setRandomCount(Number(e.target.value))} /><button type="button" disabled={!options.length || !(randomCount >= 1)} onClick={addRandomDecks}>Add {Number.isFinite(randomCount) && randomCount >= 1 ? Math.floor(randomCount) : 'N'} random deck{randomCount === 1 ? '' : 's'}</button></div></div>
        <div className="entrant-bulk-field"><span className="entrant-bulk-label">Whole collection<HelpTip label="Whole collection">Add all decks enters every deck of the format once, piloted by the Default agent. Add all agents enters each general agent and its Playbook variants, with a deck drawn at start.</HelpTip></span>
          <div className="entrant-bulk-row"><button type="button" disabled={!options.length} onClick={addAllDecks}>Add all decks</button><button type="button" disabled={!options.length} onClick={addAllAgents}>Add all agents</button></div></div>
        <DeckTagSeries decks={deckPool(false)} entered={new Set(entrants.filter(p => p.kind !== 'human').map(p => p.deck_id))} pilotName={deckId => { const pilot = pilotFor(deckId); return pilot ? entrantName(pilot.agent, pilot.playbook) : null; }} onAdd={addTagSeries} />
        {flaggedPool.length > 0 && <label className="entrant-bulk-flagged"><input type="checkbox" checked={includeFlagged} onChange={event => setIncludeFlagged(event.target.checked)} /> Include decks with warnings or errors ({flaggedPool.length})</label>}
      </div>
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
    <PlaySettings value={settings} onChange={next=>{if(next.matchLimit!==settings.matchLimit)chosenMatchLimit.current=next.matchLimit;setSettings(next);}} hasHuman={hasHuman} seats={seatCount(format)} />
    {flaggedDecks.length > 0 && <p className="muted entrant-issue-count" role="status">{flaggedDecks.length} deck{flaggedDecks.length === 1 ? '' : 's'} with {flaggedDecks.some(d => d.legality?.status === 'illegal') ? 'errors or warnings' : 'warnings'}: open the icon on an entrant to see details.</p>}
    {validation && <p id="competition-start-validation" className="competition-validation" role="status">{validation}</p>}
    <section className="launch-bar"><div><strong>{expected}</strong>{plan && <CompetitionSize plan={plan} />}{planError && <small role="status">Size estimate unavailable: {planError}</small>}<small>{ready ? 'Engine ready' : 'Engine status will be checked before starting'}</small><small>Keep the app open. Errors pause the competition; completed results remain saved.</small></div><AsyncActionButton className="launch-button" loading={busy} loadingLabel="Creating competition…" aria-describedby={validation ? 'competition-start-validation' : undefined} onClick={() => void launch()}>Start competition</AsyncActionButton></section>
    {error && <Notice tone="error" ref={errorNotice} tabIndex={-1}>{error}</Notice>}
  </div>;
}

/** What an AI entrant plays (its pilot's technical name, under its memorable name), marking what
 * was drawn at random when the competition started. */
export function EntrantDraw({entrant}: {entrant?: CompetitionEntrant}) {
  if (!entrant || entrant.kind === 'human') return null;
  if (!(entrant.randomAgent || entrant.randomDeck)) return entrant.pilotName && entrant.pilotName !== entrant.name ? <small className="entrant-draw">{entrant.pilotName}</small> : null;
  const agent = entrant.agentName ?? entrant.agent_id;
  return <small className="entrant-draw">{entrant.randomAgent ? `Random agent: ${agent}` : agent}{entrant.deckName ? ` · ${entrant.randomDeck ? 'random deck: ' : ''}${entrant.deckName}` : ''}</small>;
}

/** An entrant's "⋯": it opens on the actions, so none of them reads as the entrant's status. */
function EntrantOptions({name, onDisqualify}: {name: string; onDisqualify: () => void}) {
  const [open, setOpen] = useState(false);
  if (!open) return <button type="button" className="standing-options" aria-label={`Options for ${name}`} aria-expanded={false} title="Options" onClick={() => setOpen(true)}>⋯</button>;
  return <button type="button" autoFocus className="standing-disqualify" aria-label={`Disqualify ${name}`} title="Give every match they have left to the opponent" onBlur={() => setOpen(false)} onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }} onClick={() => { setOpen(false); onDisqualify(); }}>Disqualify…</button>;
}

const showConfirm = (cell: HTMLElement | null) => cell?.scrollIntoView?.({block: 'nearest'});
/** `confirm` opens right under the entrant it is about: above a long table nobody would see it. */
function Standings({rows, people, onDisqualify, confirm}: {rows: CompetitionStanding[]; people?: Map<string, CompetitionEntrant>; onDisqualify?: (id: string) => void; confirm?: {id: string; panel: ReactNode}}) {
  return <div className="competition-table-scroll"><table className="competition-standings"><thead><tr><th>Rank</th><th>Entrant</th><th>W–L–D</th><th>Points</th><th>Games</th><th>Byes</th><th title="Game-win percentage">Game %</th><th title="Opponents’ match-win percentage">Opp. match %</th><th title="Opponents’ game-win percentage">Opp. game %</th></tr></thead><tbody>{rows.map(r => <Fragment key={r.id}><tr><td>{r.rank}</td><th scope="row"><EntrantBadge name={r.name} persona={people?.get(r.id)?.persona}><EntrantDraw entrant={people?.get(r.id)} /></EntrantBadge>{people?.get(r.id)?.disqualified ? <span className="slot-badge disqualified">Disqualified</span> : onDisqualify && <EntrantOptions name={r.name} onDisqualify={() => onDisqualify(r.id)} />}</th><td>{r.wins}–{r.losses}–{r.draws}</td><td><strong>{r.points}</strong></td><td>{r.gameWins}–{r.gameLosses}</td><td>{r.byes}</td><td>{(r.gwp * 100).toFixed(1)}%</td><td>{(r.omw * 100).toFixed(1)}%</td><td>{(r.ogw * 100).toFixed(1)}%</td></tr>{confirm?.id === r.id && <tr className="standing-confirm"><td colSpan={9} ref={showConfirm}>{confirm.panel}</td></tr>}</Fragment>)}</tbody></table></div>;
}


const isBye = (node: BracketNode) => node.match?.status === 'bye';
const ordinal = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] ?? 'th'}`;
/** How a reseeded pairing was made: the k-th best surviving seed meets the k-th worst. */
const reseedPairing = (index: number) => index === 0 ? 'Best seed vs worst seed' : `${ordinal(index + 1)} best vs ${ordinal(index + 1)} worst`;

type BracketEdge = {from: string; to: string; slot?: number; advanced: boolean};
/** Each feeder line: from a match to the seat its winner takes in the next match. A bye draws no
 * box; a bye fed by an earlier match passes that feeder straight on to the match after it. */
function bracketEdges(columns: BracketNode[][]): BracketEdge[] {
  const edges: BracketEdge[] = [];
  const add = (child: BracketNode, target: BracketNode, slot?: number) => {
    if (isBye(child)) { child.children.forEach(feeder => add(feeder, target, slot)); return; }
    const winner = child.match?.winner;
    edges.push({from: child.key, to: target.key, slot, advanced: !!winner && ['done', 'bye', 'skipped'].includes(child.match!.status) && !!target.match?.players.includes(winner)});
  };
  for (const node of columns.flat()) if (!isBye(node)) node.children.forEach(child => add(child, node, child.slot));
  return edges.sort((a, b) => Number(a.advanced) - Number(b.advanced));
}

type DrawnEdge = BracketEdge & {d: string};
/** A bracket stage.
 * Fixed bracket: every match's winner already knows its next match, so a line leaves each match
 * level with the rule between its two players and ends in the middle of the seat its winner takes.
 * A match fed by one real match and one bye shifts so that seat sits level with its feeder.
 * Reseeded playoff: the next pairing is not known before a round ends, so there are no lines; the
 * boxes sit level with the boxes they follow, each says which seeds it pairs, and a rule separates
 * the rounds. */
export function BracketStage({matches, tableSize = 2, extend = false, reseeded = false, seedOf = () => Infinity, title, renderMatch}: {matches: CompetitionMatch[]; tableSize?: number; extend?: boolean; reseeded?: boolean; seedOf?: (player: string) => number; title: (round: number, last: boolean) => string; renderMatch: (match: CompetitionMatch, pairing?: string) => ReactNode}) {
  const {columns, rounds, rows} = reseeded ? reseededLayout(matches, {seedOf, tableSize, extend}) : bracketLayout(matches, {tableSize, extend});
  const edges = reseeded ? [] : bracketEdges(columns);
  const root = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState<DrawnEdge[]>([]);
  const signature = JSON.stringify(edges) + columns.flat().map(n => `${n.key}:${n.start}-${n.end}`).join(',');
  useLayoutEffect(() => {
    const box = root.current;
    if (!box) return;
    const draw = () => {
      const origin = box.getBoundingClientRect();
      const card = (key: string) => box.querySelector<HTMLElement>(`.bracket-slot[data-match="${CSS.escape(key)}"] > .competition-match, .bracket-slot[data-match="${CSS.escape(key)}"] > article`);
      const seats = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>(':scope > [data-slot]')].map(seat => seat.getBoundingClientRect());
      // The middle of a match: the rule between its two players (or the middle of its seats).
      const middle = (el: HTMLElement) => {
        const r = seats(el);
        if (r.length === 2) return (r[0].bottom + r[1].top) / 2 - origin.top;
        const rect = r.length ? {top: r[0].top, bottom: r[r.length - 1].bottom} : el.getBoundingClientRect();
        return (rect.top + rect.bottom) / 2 - origin.top;
      };
      const seat = (el: HTMLElement, slot?: number) => {
        const rect = slot === undefined ? undefined : seats(el)[slot];
        return rect ? (rect.top + rect.bottom) / 2 - origin.top : middle(el);
      };
      box.querySelectorAll<HTMLElement>('.bracket-slot > .competition-match, .bracket-slot > article').forEach(el => { el.style.transform = ''; });
      const byTarget = new Map<string, BracketEdge[]>();
      for (const edge of edges) byTarget.set(edge.to, [...byTarget.get(edge.to) ?? [], edge]);
      // Left to right, so a shifted match's own line leaves from where it now sits.
      for (const node of columns.flat().sort((a, b) => a.column - b.column)) {
        const feeders = byTarget.get(node.key) ?? [];
        const el = card(node.key), from = feeders[0] && card(feeders[0].from);
        if (feeders.length !== 1 || feeders[0].slot === undefined || !el || !from) continue;
        const slotBox = el.parentElement!.getBoundingClientRect(), rect = el.getBoundingClientRect();
        const wanted = middle(from) - seat(el, feeders[0].slot);
        const shift = Math.max(slotBox.top - rect.top, Math.min(slotBox.bottom - rect.bottom, wanted));
        if (shift) el.style.transform = `translateY(${shift.toFixed(1)}px)`;
      }
      setDrawn(edges.flatMap(edge => {
        const from = card(edge.from), to = card(edge.to);
        if (!from || !to) return [];
        const x1 = from.getBoundingClientRect().right - origin.left, x2 = to.getBoundingClientRect().left - origin.left;
        const y1 = middle(from), y2 = seat(to, edge.slot), xm = (x1 + x2) / 2;
        return [{...edge, d: `M${x1.toFixed(1)} ${y1.toFixed(1)} H${xm.toFixed(1)} V${y2.toFixed(1)} H${x2.toFixed(1)}`}];
      }));
    };
    draw();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => draw());
    observer.observe(box);
    box.querySelectorAll('.bracket-slot').forEach(el => observer.observe(el));
    return () => observer.disconnect();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);
  const pairings = new Map(reseeded && tableSize === 2 ? columns.flatMap(column => column.map(node => [node.key, reseedPairing(node.index)] as const)) : []);
  return <div ref={root} className={`competition-bracket${reseeded ? ' is-reseeded' : ''}`} style={{minWidth: `calc(${columns.length} * 220px + ${Math.max(columns.length - 1, 0)} * var(--bracket-gap))`, gridTemplateColumns: `repeat(${columns.length}, minmax(220px, 1fr))`, gridTemplateRows: `auto repeat(${Math.max(rows, 1)}, minmax(0, 1fr))`}}>
    {rounds.map((round, i) => <h4 key={`round-${i}`} style={{gridColumn: i + 1, gridRow: 1}}>{title(round, columns.length > 1 && i === columns.length - 1)}</h4>)}
    {reseeded && rounds.slice(1).map((_, i) => <div key={`rule-${i}`} className="bracket-round-rule" aria-hidden="true" style={{gridColumn: i + 2, gridRow: `1 / ${Math.max(rows, 1) + 2}`}} />)}
    {columns.flat().map(node => {
      if (isBye(node) && !node.children.length) return null;
      return <div key={node.key} className="bracket-slot" data-match={node.key} style={{gridColumn: node.column + 1, gridRow: `${node.start + 2} / ${node.end + 2}`}}>
        {isBye(node) ? null : node.match ? renderMatch(node.match, pairings.get(node.key)) : <article className="competition-match pending bracket-upcoming"><header><small>{pairings.get(node.key) ?? 'Next round'}</small><span>pending</span></header>
          {Array.from({length: tableSize}, (_, i) => <div key={i} data-slot={i}><span>To be determined</span><strong>–</strong></div>)}</article>}
      </div>;
    })}
    {!!drawn.length && <svg className="bracket-connector" aria-hidden="true" focusable="false">
      {drawn.map(edge => <path key={`${edge.from}-${edge.to}`} data-from={edge.from} data-to={edge.to} data-slot={edge.slot} className={edge.advanced ? 'is-advanced' : undefined} d={edge.d} />)}
    </svg>}
  </div>;
}

export function RoundRobinMatrix({competition, onReplays}: {competition: LocalCompetition; onReplays: (id?: string) => void}) {
  const pairs = new Map<string, LocalCompetition['matches']>();
  for (const match of competition.matches) {
    if (match.stage !== 'round_robin' || !match.players[0] || !match.players[1]) continue;
    for (const [row, column] of [[match.players[0], match.players[1]], [match.players[1], match.players[0]]]) {
      const key = JSON.stringify([row, column]);
      pairs.set(key, [...(pairs.get(key) ?? []), match]);
    }
  }
  return <section className="setup-card competition-matrix-section"><h3>Head-to-head results</h3>
    <p className="muted">Read each score from the row entrant’s perspective. Each leg is shown separately. Playoff matches are not included.</p>
    <div className="competition-table-scroll" role="region" aria-label="Round-robin results" tabIndex={0}>
      <table className="competition-matrix"><caption>Round-robin head-to-head results</caption><thead><tr><th scope="col">Entrant</th>{competition.entrants.map(p => <th scope="col" key={p.id}>#{p.seed}<span>{p.name}</span></th>)}</tr></thead>
        <tbody>{competition.entrants.map(row => <tr key={row.id}><th scope="row"><EntrantBadge name={`#${row.seed} ${row.name}`} persona={row.persona} size={22} /></th>{competition.entrants.map(column => <td key={column.id}>
          {row.id === column.id ? <span aria-label="Same entrant">—</span> : (pairs.get(JSON.stringify([row.id, column.id])) ?? []).map(match => {
            const seat = match.players.indexOf(row.id);
            const result = match.status !== 'done' ? match.status === 'playing' ? `Live${match.liveScore ? ` ${match.liveScore.wins[seat]}–${match.liveScore.wins[1 - seat]}` : ''}` : match.status === 'error' ? 'Needs attention' : 'Not played'
              : match.winner === row.id ? 'Win' : match.winner ? 'Loss' : 'Draw';
            const score = match.status === 'done' && match.score ? `${match.score[seat]}–${match.score[1 - seat]}` : null;
            const text = `${result}${score ? ` ${score}` : ''}`;
            const description = `${row.name} against ${column.name}, round ${match.round}: ${text}`;
            return match.status === 'done' && match.replayId
              ? <button type="button" key={match.id} className={`matrix-result matrix-${result.toLowerCase()}`} aria-label={`${description}. Watch replay`} onClick={() => onReplays(match.replayId!)}>{text}</button>
              : <span key={match.id} className={`matrix-result matrix-${result.toLowerCase().replaceAll(' ', '-')}`} aria-label={description}>{text}</span>;
          })}
        </td>)}</tr>)}</tbody>
      </table>
    </div>
  </section>;
}

export default function CompetitionHistory({initialId, onCreate, onWatch, onReplays, onSelect}: {initialId?: string; onCreate: () => void; onWatch: (job: Job) => void; onReplays: (id?: string) => void; onSelect?: (id: string) => void}) {
  const [storedItems, setItems] = useState<LocalCompetition[]>([]);
  const [english, setEnglish] = useState(readEnglishNames);
  const items = useMemo(() => english ? storedItems.map(inEnglish) : storedItems, [english, storedItems]);
  const [selectedId, setSelectedId] = useState(initialId ?? '');
  // The URL (initialId) can change under us: back/forward between competitions.
  useEffect(() => { setSelectedId(current => { if (current === (initialId ?? '')) return current; setSelected(null); return initialId ?? ''; }); }, [initialId]);
  function choose(id: string) { setSelected(null); setSelectedId(id); onSelect?.(id); }
  const [stored, setSelected] = useState<LocalCompetition | null>(null);
  const selected = useMemo(() => stored && english ? inEnglish(stored) : stored, [english, stored]);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [needsForce, setNeedsForce] = useState(false);
  /** The match being ended (with the chosen outcome), or the entrant being disqualified. */
  const [decision, setDecision] = useState<{match: string; winner?: string | null} | {entrant: string} | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [decisionError, setDecisionError] = useState('');
  const openDecision = (value: typeof decision) => { setDecision(value); setDecisionError(''); };
  useEffect(() => { setConfirmDelete(false); setDeleteError(''); setNeedsForce(false); setDecision(null); setDecisionError(''); }, [selectedId]);
  const requestEpoch = useRef(0);
  const viewEpoch = useRef(0);
  const controlPending = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {mounted.current = true; return () => {mounted.current = false;};}, []);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError('');
    setActionError('');
    const stale = new Error('stale');
    const fail = (reason: Error) => { if (active && reason !== stale) { setLoadError(reason.message || 'Could not load competitions.'); setLoading(false); } };
    const fresh = () => active && !controlPending.current;
    // A read started before a pause/resume must not overwrite its confirmed answer.
    const current = <T,>(load: () => Promise<T>) => async () => { const epoch = requestEpoch.current; const value = await load(); if (epoch !== requestEpoch.current) throw stale; return value; };
    // Progress is pushed over the page's live socket (short polls if it is down).
    const stopList = watchRoute('/api/v1/local-competitions', 2000, current(loadLocalCompetitions), raw => (raw as {items: LocalCompetition[]}).items,
      history => { if (fresh()) { setItems(history); setLoadError(''); } if (active) setLoading(false); }, fail);
    const stopDetail = selectedId ? watchRoute(`/api/v1/local-competitions/${encodeURIComponent(selectedId)}`, 2000, current(() => loadLocalCompetition(selectedId)), raw => raw as LocalCompetition,
      detail => { if (fresh()) setSelected(detail); }, fail) : (setSelected(null), () => {});
    return () => {active = false; viewEpoch.current += 1; stopList(); stopDetail();};
  }, [selectedId, retry]);
  async function retryMatch(matchId: string) {
    if (!selected) return;
    const view = viewEpoch.current;
    setActionError('');
    try {
      const updated = await retryCompetitionMatch(selected.id, matchId);
      if (view === viewEpoch.current) setSelected(updated);
    }
    catch (reason) {
      if (view === viewEpoch.current) setActionError(reason instanceof Error ? reason.message : 'Could not retry the match.');
    }
  }
  async function decide() {
    if (!selected || !decision || controlPending.current) return;
    if ('match' in decision && decision.winner === undefined) { setDecisionError('Choose how this match ends.'); return; }
    controlPending.current = true;
    requestEpoch.current += 1;
    const view = viewEpoch.current;
    setDeciding(true); setDecisionError('');
    try {
      const updated = 'match' in decision ? await endCompetitionMatch(selected.id, decision.match, decision.winner ?? null) : await disqualifyCompetitionEntrant(selected.id, decision.entrant);
      if (view === viewEpoch.current) { setSelected(updated); setDecision(null); }
    }
    catch (reason) {
      if (view === viewEpoch.current) setDecisionError(reason instanceof Error ? reason.message : 'The change is not confirmed. Check the competition before retrying.');
    }
    finally {
      requestEpoch.current += 1;
      controlPending.current = false;
      if (mounted.current) setDeciding(false);
    }
  }
  async function changeParallel(value: number) {
    if (!selected || !Number.isInteger(value) || value < 1 || value > 8) return;
    const view = viewEpoch.current;
    setActionError('');
    try {
      const updated = await setCompetitionParallelMatches(selected.id, value);
      if (view === viewEpoch.current) setSelected(updated);
    }
    catch (reason) {
      if (view === viewEpoch.current) setActionError(reason instanceof Error ? reason.message : 'Could not change the parallel matches.');
    }
  }
  async function changeMatchLimit(seconds: number) {
    if (!selected) return;
    const view = viewEpoch.current;
    setActionError('');
    try {
      const updated = await setCompetitionMatchLimit(selected.id, seconds);
      if (view === viewEpoch.current) setSelected(updated);
    }
    catch (reason) {
      if (view === viewEpoch.current) setActionError(reason instanceof Error ? reason.message : 'Could not change the time per match.');
    }
  }
  async function control(action: 'pause' | 'resume') {
    if (!selected || controlPending.current) return;
    controlPending.current = true;
    requestEpoch.current += 1;
    const view = viewEpoch.current;
    setBusy(true); setActionError('');
    try {
      const updated = await controlLocalCompetition(selected.id, action);
      if (view === viewEpoch.current) setSelected(updated);
    }
    catch (reason) {
      if (view === viewEpoch.current) setActionError(`${reason instanceof Error ? reason.message : 'Could not update competition.'} The change is not confirmed. Check the current status before retrying.`);
    }
    finally {
      requestEpoch.current += 1;
      controlPending.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  async function remove(force: boolean) {
    if (!selected) return;
    const id = selected.id;
    setDeleting(true); setDeleteError('');
    try {
      await deleteLocalCompetition(id, force);
      if (!mounted.current) return;
      setItems(current => current.filter(c => c.id !== id));
      setConfirmDelete(false);
      choose('');
    } catch (reason) {
      if (!mounted.current) return;
      if (reason instanceof ApiError && reason.status === 409) {
        setNeedsForce(true);
        setDeleteError('A player is playing a match of this competition. Finish or leave that match, or stop it to delete anyway.');
      } else setDeleteError(`${reason instanceof Error ? reason.message : 'The competition could not be deleted.'} Nothing was deleted if the competition is still listed.`);
    } finally { if (mounted.current) setDeleting(false); }
  }
  async function watch(id: string) {
    const view = viewEpoch.current;
    try {const job = await loadJob(id); if (view === viewEpoch.current) onWatch(job);}
    catch (reason) {if (view === viewEpoch.current) setActionError(reason instanceof Error ? reason.message : 'Could not open the live match.');}
  }
  const people = new Map(selected?.entrants.map(p => [p.id, p]) ?? []);
  const completed = selected?.matches.filter(m => m.status === 'done').length ?? 0;
  const projection = selected?.projection ?? [];
  const projectedById = new Map(projection.map(m => [m.id, m]));
  const stages = [...new Set([...(selected?.matches ?? []), ...projection].map(m => m.stage))];
  /** A stage's matches, an undecided slot filled with the server's projection. */
  const stageMatches = (stage: string) => {
    const real = (selected?.matches ?? []).filter(m => m.stage === stage).map(m => m.status === 'pending' ? projectedById.get(m.id) ?? m : m);
    const known = new Set(real.map(m => m.id));
    return [...real, ...projection.filter(m => m.stage === stage && !known.has(m.id))];
  };
  const slotBadge = (state?: string) => state === 'qualified'
    ? <span className="slot-badge qualified" title="This entrant won its way here and no pending result can move it">Seed confirmed</span>
    : state === 'clinched' ? <span className="slot-badge qualified" title="Sure to make the playoffs; the seed can still change">Qualified</span>
    : state === 'projected' ? <span className="slot-badge projected" title="Estimated from the current results: subject to change">Seed estimated</span> : null;
  const playoffSeed = (p: string) => selected?.playoffSeeds?.includes(p) ? selected.playoffSeeds.indexOf(p) + 1 : people.get(p)?.seed ?? Infinity;
  const isOpen = !!selected && !['completed', 'deleting'].includes(selected.status);
  const canDisqualify = isOpen && selected.format !== 'commander' && selected.entrants.filter(p => !p.disqualified).length > 1;
  /** Under a match: how should it end? Nothing changes before the confirmation. */
  const endPanel = (m: CompetitionMatch) => decision && 'match' in decision && decision.match === m.id ? <ConfirmPanel className="end-match-panel" title="End this match now?" confirmLabel="End match" busyLabel="Ending…" busy={deciding} error={decisionError || undefined} onConfirm={() => void decide()} onCancel={() => openDecision(null)}>
      <p>{m.status === 'playing' ? 'The running game stops; what was played stays in Replays. ' : ''}The competition goes on.</p>
      {m.players.filter((p): p is string => !!p).map(p => <label key={p}><input type="radio" name={`end-${m.id}`} checked={decision.winner === p} onChange={() => setDecision({match: m.id, winner: p})} /> {people.get(p)?.name} wins</label>)}
      {!['winners', 'losers', 'final'].includes(m.stage) && <label><input type="radio" name={`end-${m.id}`} checked={decision.winner === null} onChange={() => setDecision({match: m.id, winner: null})} /> No result: no points for anybody</label>}
    </ConfirmPanel> : null;
  const matchCard = (m: CompetitionMatch, pairing?: string) => selected ? <article key={m.id} className={`competition-match ${m.status}${m.projected ? ' projected' : ''}`}>
          <header><small>{m.group ? `${selected.groupStandings?.find(g => g.id === m.group)?.name ?? m.group} · ` : ''}{pairing ? `${m.projected && !selected.matches.some(r => r.id === m.id) ? 'Projected · ' : ''}${pairing}` : m.projected && !selected.matches.some(r => r.id === m.id) ? 'Projected' : m.id}{m.rematch ? ' · repeat opponent' : ''}</small><span className="match-header-end">{m.status==='dispatching'?'Preparing table…':m.cancelled?'no result':m.forfeit?'forfeit':m.status==='playing'&&m.liveScore?.gameNumber?`playing · game ${m.liveScore.gameNumber}`:m.status}
            {m.status === 'playing' && m.jobId && (() => {const human = m.players.some(p=>p && people.get(p)?.kind==='human'); return <button type="button" className="match-icon live" aria-label={human ? 'Play match' : 'Watch live'} title={human ? 'Play match' : 'Watch live'} onClick={() => void watch(m.jobId!)}>●</button>;})()}
            {m.replayId && <button type="button" className="match-icon replay" aria-label="Watch replay" title="Watch replay" onClick={() => onReplays(m.replayId!)}><svg viewBox="0 0 10 10" aria-hidden="true" focusable="false"><path d="M2.5 1.5 L8.5 5 L2.5 8.5 Z" /></svg>Replay</button>}</span></header>
          {m.status==='dispatching' && <p role="status">Preparing decks and Oracle rules. The first launch can take longer; this match is already queued.</p>}
          {m.seriesWins && <small>Series match wins · first to {selected.parameters.playoffWins}</small>}
          {m.seriesWins && m.liveScore && <small>Match being played: {m.liveScore.wins.join('–')}</small>}
          {(m.players.length ? m.players : [null, null]).map((p, i) => <div key={i} data-slot={i} className={p && p === m.winner ? 'match-winner' : ''}><span>{p ? <><small>#{['winners', 'losers', 'final'].includes(m.stage) && selected.playoffSeeds?.includes(p) ? selected.playoffSeeds.indexOf(p) + 1 : people.get(p)?.seed}</small> <EntrantBadge name={people.get(p)?.name ?? ''} persona={people.get(p)?.persona} size={22} />{m.projected && slotBadge(m.slotStates?.[i])}{m.deckNames?.[i] && !people.get(p)?.name?.includes(m.deckNames[i]) && <small className="match-deck-name">{m.deckNames[i]}</small>}</> : m.status === 'pending' || m.status === 'skipped' ? 'To be determined' : 'Bye'}</span><strong>{m.seriesWins?.[i] ?? m.liveScore?.wins[i] ?? m.score?.[i] ?? (p && p === m.winner ? '✓' : '–')}</strong></div>)}
          {m.projected && m.slotStates?.some(state => state === 'projected' || state === 'clinched') && <small className="projection-note">Projection · subject to change</small>}
          {!!m.seriesGames?.length && <details><summary>Series matches & replays</summary><div className="match-log-popover">{m.seriesGames.map((game, i) => <p key={i}>Match {i + 1}: {people.get(game.winner)?.name}{game.score ? ` · ${game.score.join('–')}` : ''}{game.replayId && <button type="button" onClick={() => onReplays(game.replayId!)}>Replay match {i + 1}</button>}</p>)}</div></details>}
          {!!m.attempts?.some(attempt=>attempt.error && attempt.replayId) && <details><summary>Interrupted attempts & recordings</summary><div className="match-log-popover">{m.attempts.map((attempt,index)=>attempt.error && attempt.replayId ? <p key={index}>Attempt {index+1}: {attempt.error} <button type="button" onClick={()=>onReplays(attempt.replayId!)}>Replay interrupted attempt {index+1}</button></p> : null)}</div></details>}
          {m.status === 'error' && <button type="button" className="secondary" title="Forget this match's failed attempts and queue it again; their recordings stay in Replays" onClick={() => void retryMatch(m.id)}>Retry match</button>}
          {isOpen && !m.projected && ['ready', 'playing', 'error'].includes(m.status) && !(decision && 'match' in decision && decision.match === m.id) && <button type="button" className="danger subtle match-end" onClick={() => openDecision({match: m.id})}>End match…</button>}
          {endPanel(m)}
          {m.status === 'skipped' && <small>Not needed: the undefeated finalist won.</small>}
        </article> : null;
  return <div className="competition-history">
    {loadError && <Notice tone="error" onRetry={() => setRetry(value => value + 1)} retryLabel="Retry loading" retryDisabled={busy}>{loadError} {selected || items.length ? 'Previously loaded results remain visible.' : 'Saved competitions could not be loaded.'} Retrying automatically.</Notice>}
    {actionError && <Notice tone="error">{actionError}</Notice>}
    {!selectedId ? <><section className="feature-heading"><div><span className="section-kicker">On this computer</span><h2>Competition history</h2><p>Brackets, standings and results remain here after your agents finish playing.</p></div><button type="button" className="primary-action" onClick={onCreate}>New competition</button></section>
      {loading && <p role="status">Loading your competitions…</p>}
      {!loading && !loadError && !items.length && <EmptyState className="setup-card" title="Let your agents compete." action={<button type="button" onClick={onCreate}>Create your first competition</button>}>Run a bracket, a round robin or a Swiss event, then follow the results here.</EmptyState>}
      <div className="competition-history-grid">{items.map(c => {
        const winner = c.entrants.find(p => p.id === c.champion);
        const encounters = c.matches.filter(m => m.status === 'done').length;
        const matchesPlayed = c.matches.reduce((count, match) => count + (
          match.seriesGames?.length ?? (match.status === 'done' ? 1 : 0)
        ), 0);
        return <button type="button" className="competition-history-card" key={c.id} onClick={() => choose(c.id)}><small>{label(c.type)} · {new Date(c.createdAt).toLocaleDateString()}</small><h3>{c.name}</h3><span className={`competition-status ${c.status}`}>{c.status}</span><p>{c.entrants.length} entrants · {encounters} encounter{encounters === 1 ? '' : 's'} completed · {matchesPlayed} match{matchesPlayed === 1 ? '' : 'es'} played</p><strong>{winner ? `Winner · ${winner.name}` : c.error ? 'Needs attention' : 'Open competition →'}</strong></button>;
      })}</div></> : <>
      <button type="button" onClick={() => choose('')}>← All competitions</button>
      {!selected && <p role="status">{loadError ? 'Competition details are unavailable. You can retry or return to your history.' : 'Loading competition…'}</p>}
      {selected && <><section className="setup-card competition-summary"><div><span className="section-kicker">{label(selected.type)} · {selected.format === 'commander' ? 'Commander · four-player games' : selected.format === 'open' ? 'Open · single games' : 'Legacy · best-of-three games'}</span><h2>{selected.name}</h2><span className={`competition-status ${selected.status}`}>{selected.status}</span><p>{selected.entrants.length} entrants · {completed} encounters completed · seed {selected.playSettings.firstSeed}</p>{(selected.parameters.playoffWins ?? 1) > 1 && <p>Playoff series: first to {selected.parameters.playoffWins} match wins. Each match is recorded separately.</p>}{selected.parameters.reseed && <p>Playoff seeds are preserved; surviving entrants are reseeded each round.</p>}{selected.parameters.officialTiebreakers && <p>Official Magic tiebreakers (33% floor).</p>}{selected.champion && <h3 className="competition-champion">Winner · {people.get(selected.champion)?.name}</h3>}</div><div className="competition-actions">
        {selected.activeJobId && <button type="button" className="primary-action" onClick={() => void watch(selected.activeJobId!)}>{selected.matches.find(m => m.status === 'playing')?.players.some(p => p && people.get(p)?.kind === 'human') ? 'Play current match' : 'Watch current match'}</button>}
        {!['completed', 'deleting'].includes(selected.status) && !selected.entrants.some(p => p.kind === 'human') && <label className="competition-parallel">Matches at once
          <select aria-label="Matches at once" value={selected.parallelMatches ?? 1} onChange={event => void changeParallel(Number(event.target.value))}>
            {[1, 2, 3, 4, 5, 6, 7, 8].map(n => <option key={n} value={n}>{n}</option>)}
          </select>
          <small>Fewer is smoother: each match gets more of the Engine. Running matches always finish.</small></label>}
        {!['completed', 'deleting'].includes(selected.status) && selected.playSettings.matchTimeoutSeconds && <label className="competition-parallel">Time per match
          <select aria-label="Time per match" value={String(selected.playSettings.matchTimeoutSeconds)} onChange={event => void changeMatchLimit(Number(event.target.value))}>
            {[...new Set([...MATCH_LIMITS, String(selected.playSettings.matchTimeoutSeconds)])].map(seconds => <option key={seconds} value={seconds}>{matchLimitLabel(seconds)}</option>)}
          </select>
          <small>A match still going after this is stopped. For the matches that start from now on.</small></label>}
        {selected.status === 'running' && <AsyncActionButton loading={busy} loadingLabel="Pausing…" onClick={() => void control('pause')}>Pause after this match</AsyncActionButton>}
        {selected.status === 'pausing' && <span>Finishing the current match before pausing…</span>}
        {(selected.status === 'paused' || selected.status === 'pausing') && <AsyncActionButton loading={busy} loadingLabel="Resuming…" onClick={() => void control('resume')}>Resume competition</AsyncActionButton>}
        {stored && hasTranslations(stored) && <button type="button" aria-pressed={english} title="Each AI player is named in a language of their country" onClick={() => { saveEnglishNames(!english); setEnglish(!english); }}>{english ? 'Show original names' : 'Show names in English'}</button>}
        <button type="button" onClick={() => onReplays()}>Open saved replays</button>
        {!confirmDelete && selected.status !== 'deleting' && <button type="button" className="danger subtle" onClick={() => {setConfirmDelete(true); setDeleteError(''); setNeedsForce(false);}}>Delete</button>}</div></section>
        {confirmDelete && <ConfirmPanel title={`Delete “${selected.name}”?`} confirmLabel={needsForce ? 'Stop the match and delete' : 'Delete permanently'} busyLabel="Deleting…" busy={deleting} error={deleteError || undefined}
          onConfirm={() => void remove(needsForce)} onCancel={() => {setConfirmDelete(false); setDeleteError(''); setNeedsForce(false);}}>
          <p>This cannot be undone. The competition, its bracket, its standings and its match history are deleted{selected.status === 'running' || selected.status === 'pausing' ? ', and its running matches are stopped' : ''}. Replays of finished games, favourites and statistics are kept.</p>
        </ConfirmPanel>}
        {selected.error && <Notice tone="error">Competition paused: {selected.error} Completed matches are preserved. Resume retries only an unfinished match.</Notice>}
        {selected.type.includes('round_robin') && <RoundRobinMatrix competition={selected} onReplays={onReplays} />}
        {selected.groupStandings?.map(group => <section className="setup-card" key={group.id}><h3>{group.name} standings</h3><Standings rows={group.standings} people={people} /></section>)}
        {['round_robin_cut', 'swiss_cut', 'groups_cut', 'random_season_cut'].includes(selected.type) && !!selected.qualifyingStandings?.length && <section className="setup-card"><h3>Qualification standings · playoff seeds</h3><Standings rows={selected.qualifyingStandings} people={people} /></section>}
        <section className="setup-card"><h3>{selected.type.includes('round_robin') || selected.type.startsWith('swiss') ? 'Standings' : 'Entrant statistics'}</h3>
        <Standings rows={selected.standings ?? []} people={people} onDisqualify={canDisqualify ? id => { openDecision({entrant: id}); } : undefined} confirm={decision && 'entrant' in decision ? {id: decision.entrant, panel: <ConfirmPanel title={`Disqualify “${people.get(decision.entrant)?.name}”?`} confirmLabel="Disqualify" busyLabel="Disqualifying…" busy={deciding} error={decisionError || undefined} onConfirm={() => void decide()} onCancel={() => openDecision(null)}>
          <p>This cannot be undone. Their running match stops, and every match they have left goes to the opponent. Results already played stay. They rank last and cannot reach the playoffs.</p>
        </ConfirmPanel>} : undefined} /><details><summary>How are standings calculated?</summary><p>Match win: 3 points; draw: 1; loss: 0. Byes award 3 points and count as 2–0 for percentage tiebreakers, but are not played matches. Ties: opponents’ match percentage, game percentage, opponents’ game percentage, then initial seed. Percentages use a 33% floor. Unknown game scores are not invented.</p><p>Recreational Swiss pairing minimizes repeat opponents first, then score differences. This is not an EventLink-certified pairing system. Elimination champions are determined by the bracket, not by accumulated points.</p></details></section>
        {stages.map(stage => {const matches = stageMatches(stage); const rounds = [...new Set(matches.map(m => m.round))]; const bracket = ['winners', 'losers', 'final'].includes(stage);
          const title = (round: number, last = false) => stage === 'final' && round === 2 ? 'Final reset · if needed' : last && stage === 'winners' && selected.type !== 'double' ? 'Final' : `Round ${round}`;
          return <section className="setup-card competition-stage" key={stage}><h3>{stageLabel[stage] ?? stage}{!selected.matches.some(m => m.stage === stage) && ' · projection'}</h3>
          {bracket && stage === 'winners' && selected.format !== 'commander' && selected.parameters.reseed && <p className="bracket-reseed-note">Reseeded after every round: the best surviving seed plays the worst, the 2nd best plays the 2nd worst, and so on. The next pairings depend on who wins, so no line shows where a winner goes.</p>}
          {bracket ? <div className="competition-rounds is-bracket" role="region" aria-label={`${stageLabel[stage] ?? stage} bracket`} tabIndex={0}><BracketStage matches={matches} tableSize={selected.format === 'commander' ? 4 : 2} extend={stage === 'winners' && selected.status !== 'completed'} reseeded={stage === 'winners' && (selected.format === 'commander' || !!selected.parameters.reseed)} seedOf={playoffSeed} title={title} renderMatch={matchCard} /></div>
          : <div className="competition-rounds">{rounds.map(round => <div className="competition-round" key={round}><h4>{title(round)}</h4><div className="competition-round-matches">{matches.filter(m => m.round === round).map(m => matchCard(m))}</div></div>)}</div>}</section>;})}
      </>}
    </>}
  </div>;
}
