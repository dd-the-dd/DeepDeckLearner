import type { CompetitionCard, CompetitionMatch, CompetitionOverview, LocalCompetition } from './api';

/** For the tests: a whole competition cut into the parts the server serves (`competition_views.py`). */
const PLAYOFFS = ['winners', 'losers', 'final'];
const live = (m: CompetitionMatch) => m.status === 'playing' || m.status === 'dispatching';

export function cardOf(c: LocalCompetition): CompetitionCard {
  const done = c.matches.filter(m => m.status === 'done');
  const winner = c.entrants.find(p => p.id === c.champion);
  return { id: c.id, name: c.name, type: c.type, format: c.format, status: c.status, createdAt: c.createdAt, error: c.error, entrantCount: c.entrants.length, encounters: done.length,
    matchesPlayed: c.matches.reduce((n, m) => n + (m.seriesGames?.length ?? (m.status === 'done' ? 1 : 0)), 0), winnerName: winner?.name ?? null, winnerEnglishName: winner?.persona?.englishName };
}

export function overviewOf(c: LocalCompetition): CompetitionOverview {
  const keys = [...new Set(c.matches.map(m => `${m.stage}|${m.round}`))];
  const rounds = keys.map(key => {
    const matches = c.matches.filter(m => `${m.stage}|${m.round}` === key);
    const count = (...states: string[]) => matches.filter(m => states.includes(m.status)).length;
    return { stage: matches[0].stage, round: matches[0].round, total: matches.length - count('bye', 'skipped'), done: count('done'), playing: count('playing', 'dispatching'), waiting: count('ready', 'pending'), errors: count('error'), byes: count('bye'), version: JSON.stringify(matches) };
  });
  const current = rounds.find(r => r.done < r.total) ?? rounds.at(-1);
  const cut = c.type.endsWith('_cut');
  return { id: c.id, name: c.name, type: c.type, format: c.format ?? 'legacy', status: c.status, createdAt: c.createdAt, parameters: c.parameters, champion: c.champion, activeJobId: c.activeJobId, error: c.error, parallelMatches: c.parallelMatches,
    playSettings: c.playSettings, entrantCount: c.entrants.length, disqualifiedCount: c.entrants.filter(p => p.disqualified).length, hasHumans: c.entrants.some(p => p.kind === 'human'), hasTranslations: c.entrants.some(p => p.persona?.englishName && p.persona.englishName !== p.name),
    encounters: rounds.reduce((n, r) => n + r.done, 0), gamesPerMatch: 3, thinkingSeconds: [], rounds,
    plannedRounds: Object.fromEntries(rounds.map(r => [r.stage, r.stage === 'swiss' ? c.parameters.rounds ?? null : Math.max(...rounds.filter(x => x.stage === r.stage).map(x => x.round))])),
    currentRound: current ? { stage: current.stage, round: current.round } : null,
    playoffs: cut || c.type === 'single' || c.type === 'double' ? { size: cut ? c.parameters.cut : c.entrants.length, elimination: c.type === 'double' ? 'double' : 'single', bestOf: (c.parameters.playoffWins ?? 1) * 2 - 1, started: c.matches.some(m => PLAYOFFS.includes(m.stage)) } : null,
    liveMatches: c.matches.filter(live), errorMatches: c.matches.filter(m => m.status === 'error'), people: c.entrants.filter(p => p.id === c.champion || c.matches.some(m => (live(m) || m.status === 'error') && m.players.includes(p.id))),
    versions: { entrants: JSON.stringify(c.entrants), standings: JSON.stringify(c.standings), bracket: JSON.stringify([c.matches, c.projection]) } };
}

export function partOf(c: LocalCompetition, part: string): unknown {
  const [name, query] = part.split('?');
  const asked = new URLSearchParams(query);
  if (name === 'overview') return overviewOf(c);
  if (name === 'entrants') return { entrants: c.entrants };
  if (name === 'bracket') return { matches: c.matches.filter(m => PLAYOFFS.includes(m.stage)), projection: c.projection ?? [], playoffSeeds: c.playoffSeeds ?? [] };
  if (name === 'matches') return { matches: c.matches.filter(m => m.stage === asked.get('stage') && (!asked.has('round') || m.round === Number(asked.get('round')))) };
  const standings = c.standings ?? [];
  const seeds = c.type.endsWith('_cut') && c.type !== 'groups_cut' ? standings : [];
  return { standings, seedStandings: seeds, qualifyingStandings: c.qualifyingStandings ?? seeds.slice(0, c.parameters.cut), groupStandings: c.groupStandings ?? [] };
}
