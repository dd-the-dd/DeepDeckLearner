import type { LocalCompetition } from './api';

const KEY = 'deepdeck.competition.englishNames';
export const readEnglishNames = () => { try { return localStorage.getItem(KEY) === '1'; } catch { return false; } };
export const saveEnglishNames = (on: boolean) => { try { localStorage.setItem(KEY, on ? '1' : '0'); } catch { /* the choice lasts for this visit */ } };

export const hasTranslations = (competition: LocalCompetition) => competition.entrants.some(p => p.persona?.englishName && p.persona.englishName !== p.name);

/** The competition with its AI entrants' names read in English. Names a player typed, and older
 * competitions whose characters have no translation, stay as they are. */
export function inEnglish(competition: LocalCompetition): LocalCompetition {
  const names = new Map(competition.entrants.flatMap(p => p.persona?.englishName ? [[p.id, p.persona.englishName] as const] : []));
  if (!names.size) return competition;
  const rows = <T extends { id: string; name: string }>(items: T[]) => items.map(item => ({ ...item, name: names.get(item.id) ?? item.name }));
  return {
    ...competition,
    entrants: rows(competition.entrants),
    ...(competition.standings && { standings: rows(competition.standings) }),
    ...(competition.qualifyingStandings && { qualifyingStandings: rows(competition.qualifyingStandings) }),
    ...(competition.groupStandings && { groupStandings: competition.groupStandings.map(group => ({ ...group, standings: rows(group.standings) })) }),
  };
}
