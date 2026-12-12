/**
 * Pure helpers for the matchup analysis view: the effect graph returned by
 * POST /api/v1/analysis/matchup, folded into a card <-> resource view, laid
 * out in columns, and the neighbourhood of a clicked card.
 */

export type Side = 'me' | 'opponent';

export type Provenance = { card: string | null; ability: number | null; path: string; edge?: string; type?: string };

export type GraphNode = {
  id: string;
  type: 'card' | 'ability' | 'resource' | 'event' | 'condition' | 'permission' | 'rule';
  label: string;
  side: Side;
  card?: string;
  resource?: string;
};

export type GraphEdge = {
  id: string;
  type: string;
  from: string;
  to: string;
  side: Side;
  via?: string;
  expected?: number;
  provenance: Provenance;
};

export type AnalysisItem = { side: Side; text: string; cards?: string[]; provenance: Provenance[] };
export type Interaction = AnalysisItem & { card: string; resource: string; threatened: string[]; threatensPlan: string[] };

export type MatchupAnalysis = {
  decks: Array<{ id: string; name: string; side: Side }>;
  graph: {
    nodes: GraphNode[];
    edges: GraphEdge[];
    unmapped: Array<{ side: Side; card: string; ability: number | null; path: string; kind: string }>;
    cards: Array<{ side: Side; name: string; copies: number; status: 'mapped' | 'unmapped' | 'noRules' }>;
  };
  analysis: {
    synergies: AnalysisItem[];
    synergyCount: number;
    chains: AnalysisItem[];
    antiSynergies: AnalysisItem[];
    antiSynergyCount: number;
    interactions: Interaction[];
    interactionCount: number;
    coverage: { bySide: Partial<Record<Side, { cards: number; mapped: number; unmapped: number; noRules: string[] }>> };
    castLayer?: CastLayer;
  };
};

export type CastRoute = {
  id: string; routeKind: string; label: string; enabler?: string; turn80: number | null; meanTurn: number;
  mana: number; tempo: number; free: boolean; castableCurve: number[]; piecesCurve: number[];
};
export type CastCard = {
  card: string; side: Side; routes: CastRoute[]; intended: string | null; fallback: string | null;
  turn80: number | null; redundancy?: number; onlineTurn80?: number | null;
};
export type DeckCast = {
  side: Side; earliestWinTurn: number | null; plan: Array<{ card: string; turn: number }>;
  meanMana: number; meanTempo: number; freeSpells: number; curve: Record<string, number>;
};
export type RouteCut = { card: string; side: Side; mode: string; weight: number; text: string };
export type CastLayer = {
  cards: CastCard[];
  decks: Partial<Record<Side, DeckCast>>;
  keyThreats: Record<string, { card: string; side: Side; turn80: number | null; redundancy: number;
    zones: Record<'hand' | 'graveyard' | 'library', { meanTurn: number; value: number }> }>;
  routeCuts: RouteCut[];
};

/** One link of the folded view: a card gives to (out) or takes from (in) a resource. */
export type Link = { card: string; resource: string; direction: 'out' | 'in'; kind: string; edge: GraphEdge };

const OUT = new Set(['produces', 'targets']);
const IN = new Set(['consumes', 'reads']);

export const SIDE_LABEL: Record<Side, string> = { me: 'Moi', opponent: 'Adversaire' };

export const LINK_LABEL: Record<string, string> = {
  produces: 'produit', targets: 'cible', consumes: 'consomme', reads: 'lit',
  movesFrom: 'retire de', movesTo: 'ajoute à', requires: 'condition', triggersOn: 'déclencheur',
};

export function provenanceText(p: Provenance): string {
  const ability = p.ability === null || p.ability < 0 ? 'règle implicite' : `capacité ${p.ability}`;
  return p.card ? `${p.card} · ${ability} · ${p.path}` : p.path;
}

function cardOf(node: GraphNode | undefined, nodes: Map<string, GraphNode>, conditions: Map<string, string>): string | null {
  if (!node) return null;
  if (node.type === 'card') return node.id;
  if (node.type === 'ability' && node.card) return `card:${node.side}:${node.card}`;
  if (node.type === 'condition') {
    const ability = conditions.get(node.id);
    return ability ? cardOf(nodes.get(ability), nodes, conditions) : null;
  }
  return null;
}

/** Fold abilities, conditions and events into card <-> resource links. */
export function foldLinks(graph: MatchupAnalysis['graph']): Link[] {
  const nodes = new Map(graph.nodes.map(n => [n.id, n]));
  const conditions = new Map(graph.edges.filter(e => e.type === 'requires').map(e => [e.from, e.to]));
  const signals = new Map<string, string[]>();
  for (const e of graph.edges) if (e.type === 'signals') signals.set(e.to, [...(signals.get(e.to) ?? []), e.from]);
  const links: Link[] = [];
  const isResource = (id: string) => nodes.get(id)?.type === 'resource';
  for (const edge of graph.edges) {
    if (OUT.has(edge.type) && isResource(edge.to)) {
      const card = cardOf(nodes.get(edge.from), nodes, conditions);
      if (card) links.push({ card, resource: edge.to, direction: 'out', kind: edge.type, edge });
    } else if (IN.has(edge.type) && isResource(edge.from)) {
      const card = cardOf(nodes.get(edge.to), nodes, conditions);
      const kind = nodes.get(edge.to)?.type === 'condition' ? 'requires' : edge.type;
      if (card) links.push({ card, resource: edge.from, direction: 'in', kind, edge });
    } else if (edge.type === 'moves' && edge.via) {
      const card = cardOf(nodes.get(edge.via), nodes, conditions);
      if (!card) continue;
      links.push({ card, resource: edge.from, direction: 'in', kind: 'movesFrom', edge });
      links.push({ card, resource: edge.to, direction: 'out', kind: 'movesTo', edge });
    } else if (edge.type === 'triggersOn') {
      const card = cardOf(nodes.get(edge.to), nodes, conditions);
      for (const resource of signals.get(edge.from) ?? []) {
        if (card) links.push({ card, resource, direction: 'in', kind: 'triggersOn', edge });
      }
    }
  }
  return links;
}

export type Neighbourhood = {
  /** Resources the card produces or adds to. */
  produces: Set<string>;
  /** Same-side cards that feed a resource this card uses. */
  feeds: Set<string>;
  /** Other-side cards that target or take a resource this card uses or makes. */
  threats: Set<string>;
  /** Resources involved in any of the above. */
  resources: Set<string>;
};

export function neighbourhood(links: Link[], card: string): Neighbourhood {
  const side = card.split(':')[1];
  const own = links.filter(l => l.card === card);
  const produces = new Set(own.filter(l => l.direction === 'out' && !l.resource.startsWith(`res:${side === 'me' ? 'opponent' : 'me'}:`)).map(l => l.resource));
  const uses = new Set(own.filter(l => l.direction === 'in').map(l => l.resource));
  const feeds = new Set<string>();
  const threats = new Set<string>();
  const resources = new Set([...produces, ...uses]);
  for (const link of links) {
    if (link.card === card) continue;
    const linkSide = link.card.split(':')[1];
    if (linkSide === side && link.direction === 'out' && uses.has(link.resource)) feeds.add(link.card);
    const hostile = linkSide !== side && (link.kind === 'targets' || (link.kind === 'movesFrom' && !link.resource.includes(`:${linkSide}:`)));
    if (hostile && (uses.has(link.resource) || produces.has(link.resource))) threats.add(link.card);
  }
  return { produces, feeds, threats, resources };
}

export type Placed = { id: string; label: string; x: number; y: number; kind: 'card' | 'resource'; side: Side };

/** Three columns: my cards, resources (mine above, the opponent's below), the opponent's cards. */
export function layout(graph: MatchupAnalysis['graph'], links: Link[], width = 900, rowHeight = 22): { placed: Placed[]; height: number } {
  const used = new Set(links.map(l => l.resource));
  const linkedCards = new Set(links.map(l => l.card));
  const cards = (side: Side) => graph.nodes.filter(n => n.type === 'card' && n.side === side && linkedCards.has(n.id)).sort((a, b) => a.label.localeCompare(b.label));
  const resources = graph.nodes.filter(n => n.type === 'resource' && used.has(n.id)).sort((a, b) => a.side.localeCompare(b.side) || a.label.localeCompare(b.label));
  const column = (items: GraphNode[], x: number, kind: Placed['kind'], offset = 0) => items.map((n, i) => ({ id: n.id, label: n.label, x, y: offset + (i + 1) * rowHeight, kind, side: n.side }));
  const mine = cards('me'), theirs = cards('opponent');
  const rows = Math.max(mine.length, theirs.length, resources.length);
  const middleOffset = ((rows - resources.length) * rowHeight) / 2;
  const placed = [
    ...column(mine, 150, 'card'),
    ...column(resources, width / 2, 'resource', middleOffset),
    ...column(theirs, width - 150, 'card'),
  ];
  return { placed, height: (rows + 1) * rowHeight };
}
