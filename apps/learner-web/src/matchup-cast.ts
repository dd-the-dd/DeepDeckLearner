/** Pure helpers for the cast layer of the matchup analysis (routes, tempo, earliest win). */
import type { CastCard, CastLayer, CastRoute, DeckCast, Side } from './matchup-analysis';

export const ROUTE_LABEL: Record<string, string> = {
  hardCast: 'Incantation', alternativeCost: 'Coût alternatif', delve: 'Delve', reanimation: 'Réanimation',
  fromHand: 'Depuis la main', permission: 'Permission', landDrop: 'Terrain',
};

export function turnText(turn: number | null | undefined): string {
  return turn == null ? 'après le tour 10' : `tour ${turn}`;
}

/** P(pieces by turn 4) as a percentage, the "realistic" part of a route. */
export function piecesByTurn(route: CastRoute, turn = 4): string {
  const p = route.piecesCurve[Math.min(turn, route.piecesCurve.length) - 1] ?? 0;
  return `${Math.round(p * 100)} %`;
}

/** Routes in the backend's order (cheapest first) with the intended and fallback flags. */
export function routeRows(card: CastCard): Array<CastRoute & { intended: boolean; fallback: boolean }> {
  return card.routes.map(r => ({ ...r, intended: r.id === card.intended, fallback: r.id === card.fallback }));
}

/** Cards worth showing: key threats first, then cards with more than one route. */
export function routeCards(layer: CastLayer, side: Side): CastCard[] {
  const key = new Set(Object.values(layer.keyThreats).filter(t => t.side === side).map(t => t.card));
  return layer.cards
    .filter(c => c.side === side && c.routes.length > 1)
    .sort((a, b) => Number(key.has(b.card)) - Number(key.has(a.card)) || (a.turn80 ?? 11) - (b.turn80 ?? 11) || a.card.localeCompare(b.card));
}

/** Who wins the race on paper, and by how many turns. */
export function tempoVerdict(me?: DeckCast, opponent?: DeckCast): string {
  if (!me || !opponent) return '';
  const a = me.earliestWinTurn, b = opponent.earliestWinTurn;
  if (a == null && b == null) return 'Aucun des deux decks ne gagne avant le tour 20 sur le papier.';
  if (b == null || (a != null && a < b)) return `Mon deck gagne en premier sur le papier (${turnText(a)} contre ${turnText(b)}).`;
  if (a == null || b < a) return `L'adversaire gagne en premier sur le papier (${turnText(b)} contre ${turnText(a)}).`;
  return `Course égale : ${turnText(a)} des deux côtés.`;
}
