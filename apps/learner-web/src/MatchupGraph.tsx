import cytoscape, { type Core, type ElementDefinition } from 'cytoscape';
import fcose from 'cytoscape-fcose';
import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { CardImages } from './matchup-card-images';
import { EDGE_LABEL, type GraphEdge, type GraphNode, type MatchupView } from './matchup-report';

cytoscape.use(fcose);

const EDGE_COLOR: Record<GraphEdge['kind'], string> = {
  produces: '#3f8f5a', consumes: '#c7832b', reads: '#3b78b5', targets: '#8a6bb0', cuts: '#c0392b',
};
const SIDE_COLOR = { me: '#2e6fb0', opponent: '#c8602a' };

/** Initial positions: my cards left, resources in the middle (mine above), the opponent's cards right. */
function seed(graph: MatchupView['graph']): Record<string, { x: number; y: number }> {
  const out: Record<string, { x: number; y: number }> = {};
  const column = (ids: string[], x: number) => ids.forEach((id, i) => { out[id] = { x, y: (i - ids.length / 2) * 46 }; });
  const nodes = graph.nodes;
  column(nodes.filter(n => n.kind === 'card' && n.side === 'me').map(n => n.id), -420);
  column(nodes.filter(n => n.kind === 'resource').sort((a, b) => a.side.localeCompare(b.side)).map(n => n.id), 0);
  column(nodes.filter(n => n.kind === 'card' && n.side === 'opponent').map(n => n.id), 420);
  return out;
}

const labelOf = (n: GraphNode) =>
  n.kind === 'resource' && n.side === 'opponent' ? `${n.label} (opp.)` : n.label;

type Hover = { name: string; x: number; y: number };

export default function MatchupGraph({ graph, initialSelected = null }: { graph: MatchupView['graph']; initialSelected?: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const images = useContext(CardImages);
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const [tick, setTick] = useState(0);
  const [hover, setHover] = useState<Hover | null>(null);
  const [kinds, setKinds] = useState<Set<GraphEdge['kind']>>(new Set(['produces', 'consumes', 'reads', 'targets', 'cuts']));
  const elements = useMemo<ElementDefinition[]>(() => {
    const positions = seed(graph);
    return [
      ...graph.nodes.map(n => ({
        group: 'nodes' as const, data: { id: n.id, label: labelOf(n), kind: n.kind, side: n.side, w: labelOf(n).length * 7 + 14 },
        position: positions[n.id],
      })),
      ...graph.edges.map((e, i) => ({ group: 'edges' as const, data: { id: `e${i}`, source: e.source, target: e.target, kind: e.kind } })),
    ];
  }, [graph]);

  useEffect(() => {
    if (!box.current) return;
    const instance = cytoscape({
      container: box.current,
      elements,
      wheelSensitivity: 0.25,
      minZoom: 0.2,
      maxZoom: 3,
      style: [
        { selector: 'node', style: { label: 'data(label)', 'font-size': 12, 'min-zoomed-font-size': 7, color: '#2a2a2a', 'text-valign': 'center', 'text-wrap': 'wrap', 'text-max-width': '120px' } },
        { selector: 'node[kind = "card"]', style: { width: 18, height: 18, 'text-halign': 'right', 'text-margin-x': 4, 'border-width': 2, 'border-color': '#fff' } },
        { selector: 'node[kind = "card"][side = "me"]', style: { 'background-color': SIDE_COLOR.me, 'text-halign': 'left', 'text-margin-x': -4 } },
        { selector: 'node[kind = "card"][side = "opponent"]', style: { 'background-color': SIDE_COLOR.opponent } },
        { selector: 'node[kind = "resource"]', style: { shape: 'round-rectangle', width: 'data(w)', height: 24, 'background-color': '#ece6dc', 'border-width': 1, 'border-color': '#b9ad9e', 'font-weight': 'bold' } },
        { selector: 'node[kind = "resource"][side = "opponent"]', style: { 'background-color': '#f3e3d6', 'border-color': '#d1a383' } },
        { selector: 'edge', style: { width: 1.4, 'curve-style': 'bezier', 'target-arrow-shape': 'triangle', 'arrow-scale': 0.7, opacity: 0.55 } },
        ...(Object.keys(EDGE_COLOR) as GraphEdge['kind'][]).map(kind => ({
          selector: `edge[kind = "${kind}"]`, style: { 'line-color': EDGE_COLOR[kind], 'target-arrow-color': EDGE_COLOR[kind] },
        })),
        { selector: 'edge[kind = "cuts"], edge[kind = "targets"]', style: { 'line-style': 'dashed', width: 2 } },
        { selector: '.dim', style: { opacity: 0.08 } },
        { selector: '.focus', style: { opacity: 1, 'z-index': 10 } },
        { selector: 'node.root', style: { 'border-color': '#111', 'border-width': 3, 'font-weight': 'bold' } },
        { selector: '.hidden', style: { display: 'none' } },
      ],
      layout: { name: 'fcose', quality: 'proof', randomize: false, animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 70, edgeElasticity: () => 0.3, gravity: 0.4, gravityRange: 2.5, nodeSeparation: 60, packComponents: true, fit: true, padding: 20 } as cytoscape.LayoutOptions,
    });
    instance.on('tap', 'node[kind = "card"]', event => setSelected(prev => (prev === event.target.id() ? null : event.target.id())));
    instance.on('tap', event => { if (event.target === instance) setSelected(null); });
    instance.on('mouseover', 'node[kind = "card"]', event => {
      const p = event.renderedPosition ?? event.target.renderedPosition();
      setHover({ name: String(event.target.data('label')), x: p.x, y: p.y });
    });
    instance.on('mouseout', 'node', () => setHover(null));
    cy.current = instance;
    setTick(t => t + 1);
    return () => { instance.destroy(); cy.current = null; };
  }, [elements]);

  useEffect(() => {
    const instance = cy.current;
    if (!instance) return;
    instance.batch(() => {
      instance.edges().forEach(edge => { edge.toggleClass('hidden', !kinds.has(edge.data('kind'))); });
      instance.elements().removeClass('dim focus root');
      if (!selected) return;
      const root = instance.getElementById(selected);
      // The card, its resources, and the cards on the other end of those resources.
      const near = root.closedNeighborhood('edge:visible, node');
      const around = near.nodes('[kind = "resource"]').neighborhood('edge:visible').add(near.nodes('[kind = "resource"]').neighborhood('edge:visible').connectedNodes());
      const focus = near.union(around);
      instance.elements().not(focus).addClass('dim');
      focus.addClass('focus');
      root.addClass('root');
    });
  }, [selected, kinds, tick]);

  const toggle = (kind: GraphEdge['kind']) => setKinds(prev => {
    const next = new Set(prev);
    if (next.has(kind)) next.delete(kind); else next.add(kind);
    return next;
  });
  const hoverImage = hover ? images[hover.name] : undefined;
  return (
    <section className="matchup-graph-view">
      <div className="graph-toolbar">
        {(Object.keys(EDGE_COLOR) as GraphEdge['kind'][]).map(kind => (
          <label key={kind} className="graph-kind">
            <input type="checkbox" checked={kinds.has(kind)} onChange={() => toggle(kind)} />
            <span className="graph-swatch" style={{ background: EDGE_COLOR[kind] }} /> {EDGE_LABEL[kind]}
          </label>
        ))}
        <span className="graph-legend"><span className="dot side-me" /> my cards <span className="dot side-opponent" /> opponent cards <span className="chip" /> resources</span>
        <button type="button" onClick={() => cy.current?.fit(undefined, 24)}>Fit</button>
      </div>
      <div className="graph-canvas" ref={box} aria-label="Effect graph: cards and the resources they produce, read or cut" role="img" />
      {hoverImage && <img className="card-preview" src={hoverImage} alt={hover?.name} style={{ position: 'fixed', left: (box.current?.getBoundingClientRect().left ?? 0) + (hover?.x ?? 0) + 16, top: (box.current?.getBoundingClientRect().top ?? 0) + (hover?.y ?? 0) - 120 }} />}
      <p className="graph-help">Scroll to zoom, drag to pan, click a card to highlight what it feeds on, what it makes, and who competes for it.</p>
    </section>
  );
}
