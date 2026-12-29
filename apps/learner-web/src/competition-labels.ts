import type { CompetitionOverview, LocalCompetitionKind } from './api';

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
export const competitionLabel = (kind: LocalCompetitionKind) => COMPETITION_FORMATS.find(f => f.id === kind)?.name ?? kind;
export const STAGE_LABEL: Record<string, string> = { winners: 'Winners bracket', losers: 'Losers bracket', final: 'Grand final', round_robin: 'Round robin', swiss: 'Swiss rounds', loss_limit: 'Survival rounds', groups: 'Group matches', season: 'Season matches' };
export const PLAYOFF_STAGES = ['winners', 'losers', 'final'];
export const isPlayoff = (stage: string) => PLAYOFF_STAGES.includes(stage);
const ROUND_LABEL: Record<string, string> = { swiss: 'Swiss round', round_robin: 'Round', loss_limit: 'Round', groups: 'Group round', season: 'Season round', losers: 'Losers round' };

/** "Swiss round 6", "Semifinals": a round's name, on its own. */
export function roundName(competition: Pick<CompetitionOverview, 'type' | 'format' | 'plannedRounds'>, stage: string, round: number): string {
  if (stage === 'final') return round === 2 ? 'Final reset' : 'Grand final';
  if (stage !== 'winners') return `${ROUND_LABEL[stage] ?? 'Round'} ${round}`;
  if (competition.type === 'double') return `Winners round ${round}`;
  const left = competition.format === 'commander' ? undefined : (competition.plannedRounds.winners ?? NaN) - round;
  return left === 0 ? 'Final' : left === 1 ? 'Semifinals' : left === 2 ? 'Quarterfinals' : `Playoff round ${round}`;
}
