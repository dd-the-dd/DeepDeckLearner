/**
 * A layered layout for the matchup's effect graph. Every edge goes from a card to a resource, so the graph reads in
 * four columns, left to right: my cards, my resources, their resources, their cards. Inside each column, nodes are
 * ordered by the mean position of their neighbours (barycentre ordering), which keeps linked nodes level and cuts
 * crossings. The same graph always gives the same picture.
 */
import type { EdgeKind, GraphEdge, GraphNode, MatchupView } from './matchup-report';

export type Point = { x: number; y: number };
export type Column = 'myCards' | 'myResources' | 'theirResources' | 'theirCards';

export const COLUMN_X: Record<Column, number> = { myCards: -560, myResources: -190, theirResources: 190, theirCards: 560 };
const ROW = 30;

export function columnOf(node: GraphNode): Column {
  if (node.kind === 'card') return node.side === 'me' ? 'myCards' : 'theirCards';
  return node.side === 'me' ? 'myResources' : 'theirResources';
}

/** Three plain words for the five edge kinds. */
export type Relation = 'makes' | 'uses' | 'stops';
export const RELATION: Record<EdgeKind, Relation> = { produces: 'makes', consumes: 'uses', reads: 'uses', targets: 'stops', cuts: 'stops' };

/** Each node's position: columns at fixed x, rows ordered to keep neighbours level. */
export function layeredLayout(graph: MatchupView['graph'], sweeps = 4): Record<string, Point> {
  const neighbours = new Map<string, string[]>(graph.nodes.map(n => [n.id, []]));
  for (const edge of graph.edges as GraphEdge[]) {
    neighbours.get(edge.source)?.push(edge.target);
    neighbours.get(edge.target)?.push(edge.source);
  }
  const columns: Record<Column, string[]> = { myCards: [], myResources: [], theirResources: [], theirCards: [] };
  for (const node of graph.nodes) columns[columnOf(node)].push(node.id);
  // Start: resources by degree (busiest in the middle of the story), cards by name.
  const degree = (id: string) => neighbours.get(id)?.length ?? 0;
  const label = new Map(graph.nodes.map(n => [n.id, n.label]));
  for (const key of ['myResources', 'theirResources'] as const) columns[key].sort((a, b) => degree(b) - degree(a) || String(label.get(a)).localeCompare(String(label.get(b))));
  for (const key of ['myCards', 'theirCards'] as const) columns[key].sort((a, b) => String(label.get(a)).localeCompare(String(label.get(b))));

  // A node's place in its column, from 0 (top) to 1 (bottom).
  const rank = new Map<string, number>();
  const rerank = (key: Column) => columns[key].forEach((id, i, all) => rank.set(id, all.length < 2 ? 0.5 : i / (all.length - 1)));
  (Object.keys(columns) as Column[]).forEach(rerank);
  const reorder = (key: Column) => {
    const centre = new Map(columns[key].map(id => {
      const around = (neighbours.get(id) ?? []).map(n => rank.get(n)).filter((r): r is number => r != null);
      return [id, around.length ? around.reduce((a, b) => a + b, 0) / around.length : rank.get(id) ?? 0.5];
    }));
    // Stable: ties keep the current order.
    columns[key] = columns[key].map((id, i) => ({ id, i })).sort((a, b) => (centre.get(a.id)! - centre.get(b.id)!) || a.i - b.i).map(e => e.id);
    rerank(key);
  };
  for (let sweep = 0; sweep < sweeps; sweep += 1) {
    reorder('myCards'); reorder('theirCards');
    reorder('myResources'); reorder('theirResources');
  }

  // Cards sit one row apart; resources spread over the height of the taller card column.
  const height = Math.max(columns.myCards.length, columns.theirCards.length, 2) * ROW;
  const out: Record<string, Point> = {};
  (Object.keys(columns) as Column[]).forEach(key => {
    const ids = columns[key];
    const step = key === 'myCards' || key === 'theirCards' ? ROW : height / Math.max(ids.length, 1);
    const top = -((ids.length - 1) * step) / 2;
    ids.forEach((id, i) => { out[id] = { x: COLUMN_X[key], y: top + i * step }; });
  });
  return out;
}

/** The card nodes of one line: the line's cards on its side. */
export function lineRoots(graph: MatchupView['graph'], side: GraphNode['side'], cards: string[]): string[] {
  const wanted = new Set(cards);
  return graph.nodes.filter(n => n.kind === 'card' && n.side === side && wanted.has(n.label)).map(n => n.id);
}
