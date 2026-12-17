import cytoscape, { type Core, type ElementDefinition } from 'cytoscape';
import { useContext, useEffect, useMemo, useRef, useState } from 'react';
import { CardImages } from './matchup-card-images';
import { layeredLayout, lineRoots, RELATION, type Relation } from './matchup-graph-layout';
import { shortName, SIDES, type GraphNode, type MatchupView, type Side } from './matchup-report';

const RELATION_COLOR: Record<Relation, string> = { makes: '#3f8f5a', uses: '#3b78b5', stops: '#c0392b' };
const RELATION_HELP: Record<Relation, string> = {
  makes: 'the card adds to the resource', uses: 'the card spends or counts the resource', stops: 'the card removes or blocks it',
};
const SIDE_COLOR = { me: '#2e6fb0', opponent: '#c8602a' };

/** A line to follow, from Plans: its cards on its side. */
export type GraphLine = { id: string; side: Side; label: string; cards: string[] };
type Focus = { kind: 'card'; id: string } | { kind: 'line'; side: Side; id: string } | null;

const labelOf = (n: GraphNode) => (n.kind === 'card' ? shortName(n.label) : n.label);

type Hover = { name: string; x: number; y: number };

export default function MatchupGraph({ graph, lines = [], initialSelected = null }: { graph: MatchupView['graph']; lines?: GraphLine[]; initialSelected?: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const images = useContext(CardImages);
  const [focus, setFocus] = useState<Focus>(initialSelected ? { kind: 'card', id: initialSelected } : null);
  const [tick, setTick] = useState(0);
  const [hover, setHover] = useState<Hover | null>(null);
  const [shown, setShown] = useState<Set<Relation>>(new Set(['makes', 'uses', 'stops']));
  const elements = useMemo<ElementDefinition[]>(() => {
    const positions = layeredLayout(graph);
    return [
      ...graph.nodes.map(n => ({
        group: 'nodes' as const, data: { id: n.id, name: n.label, label: labelOf(n), kind: n.kind, side: n.side, w: labelOf(n).length * 7 + 14 },
        position: positions[n.id],
      })),
      ...graph.edges.map((e, i) => ({ group: 'edges' as const, data: { id: `e${i}`, source: e.source, target: e.target, relation: RELATION[e.kind] } })),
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
      autoungrabify: true,
      style: [
        { selector: 'node', style: { label: 'data(label)', 'font-size': 12, 'min-zoomed-font-size': 7, color: '#2a2a2a', 'text-valign': 'center', 'text-wrap': 'ellipsis', 'text-max-width': '170px' } },
        { selector: 'node[kind = "card"]', style: { width: 14, height: 14, 'border-width': 2, 'border-color': '#fff' } },
        { selector: 'node[kind = "card"][side = "me"]', style: { 'background-color': SIDE_COLOR.me, 'text-halign': 'left', 'text-margin-x': -6 } },
        { selector: 'node[kind = "card"][side = "opponent"]', style: { 'background-color': SIDE_COLOR.opponent, 'text-halign': 'right', 'text-margin-x': 6 } },
        { selector: 'node[kind = "resource"]', style: { shape: 'round-rectangle', width: 'data(w)', height: 24, 'background-color': '#ece6dc', 'border-width': 1, 'border-color': '#b9ad9e', 'font-weight': 'bold' } },
        { selector: 'node[kind = "resource"][side = "opponent"]', style: { 'background-color': '#f3e3d6', 'border-color': '#d1a383' } },
        { selector: 'edge', style: { width: 1.3, 'curve-style': 'straight', 'target-arrow-shape': 'triangle', 'arrow-scale': 0.6, opacity: 0.45 } },
        ...(Object.keys(RELATION_COLOR) as Relation[]).map(relation => ({
          selector: `edge[relation = "${relation}"]`, style: { 'line-color': RELATION_COLOR[relation], 'target-arrow-color': RELATION_COLOR[relation] },
        })),
        { selector: 'edge[relation = "stops"]', style: { 'line-style': 'dashed', width: 1.8 } },
        { selector: '.dim', style: { opacity: 0.07 } },
        { selector: '.focus', style: { opacity: 1, 'z-index': 10 } },
        { selector: 'edge.focus', style: { width: 2.2 } },
        { selector: 'node.root', style: { 'border-color': '#111', 'border-width': 3, 'font-weight': 'bold' } },
        { selector: '.hidden', style: { display: 'none' } },
      ],
      layout: { name: 'preset', fit: true, padding: 24 },
    });
    instance.on('tap', 'node[kind = "card"]', event => {
      const id = event.target.id();
      setFocus(prev => (prev?.kind === 'card' && prev.id === id ? null : { kind: 'card', id }));
    });
    instance.on('tap', event => { if (event.target === instance) setFocus(null); });
    instance.on('mouseover', 'node[kind = "card"]', event => {
      const p = event.renderedPosition ?? event.target.renderedPosition();
      setHover({ name: String(event.target.data('name')), x: p.x, y: p.y });
    });
    instance.on('mouseout', 'node', () => setHover(null));
    cy.current = instance;
    setTick(t => t + 1);
    return () => { instance.destroy(); cy.current = null; };
  }, [elements]);

  const line = focus?.kind === 'line' ? lines.find(l => l.side === focus.side && l.id === focus.id) : undefined;
  useEffect(() => {
    const instance = cy.current;
    if (!instance) return;
    instance.batch(() => {
      instance.edges().forEach(edge => { edge.toggleClass('hidden', !shown.has(edge.data('relation'))); });
      instance.elements().removeClass('dim focus root');
      const ids = focus?.kind === 'card' ? [focus.id] : line ? lineRoots(graph, line.side, line.cards) : [];
      if (ids.length === 0) return;
      const roots = instance.nodes().filter(n => ids.includes(n.id()));
      // The cards, their resources, and the cards on the other end of those resources (answers included).
      const near = roots.closedNeighborhood('edge:visible, node');
      const resources = near.nodes('[kind = "resource"]');
      const around = resources.neighborhood('edge:visible').add(resources.neighborhood('edge:visible').connectedNodes());
      const lit = near.union(around);
      instance.elements().not(lit).addClass('dim');
      lit.addClass('focus');
      roots.addClass('root');
    });
  }, [focus, line, shown, tick, graph]);

  const toggle = (relation: Relation) => setShown(prev => {
    const next = new Set(prev);
    if (next.has(relation)) next.delete(relation); else next.add(relation);
    return next;
  });
  const hoverImage = hover ? images[hover.name] : undefined;
  return (
    <section className="matchup-graph-view">
      <p className="answer-intro">
        Read left to right: your cards, what they make or use, then the opponent&apos;s resources and cards. Pick a line to follow it; the Synergies tab says the same in words.
      </p>
      {lines.length > 0 && (
        <div className="graph-lines" role="group" aria-label="Follow a line">
          {SIDES.map(side => {
            const mine = lines.filter(l => l.side === side);
            if (mine.length === 0) return null;
            return (
              <span key={side} className={`graph-lines-side side-${side}`}>
                <small>{side === 'me' ? 'Your lines' : 'Their lines'}</small>
                {mine.map(l => {
                  const on = focus?.kind === 'line' && focus.side === side && focus.id === l.id;
                  return (
                    <button key={l.id} type="button" aria-pressed={on} onClick={() => setFocus(on ? null : { kind: 'line', side, id: l.id })}>
                      {l.label.split(' → ').map(shortName).join(' → ')}
                    </button>
                  );
                })}
              </span>
            );
          })}
        </div>
      )}
      <div className="graph-toolbar">
        {(Object.keys(RELATION_COLOR) as Relation[]).map(relation => (
          <label key={relation} className="graph-kind" title={RELATION_HELP[relation]}>
            <input type="checkbox" checked={shown.has(relation)} onChange={() => toggle(relation)} />
            <span className={`graph-swatch is-${relation}`} style={{ background: RELATION_COLOR[relation] }} /> {relation}
          </label>
        ))}
        <span className="graph-legend"><span className="dot side-me" /> your cards <span className="chip" /> resources <span className="dot side-opponent" /> their cards</span>
        <button type="button" onClick={() => cy.current?.fit(undefined, 24)}>Fit</button>
      </div>
      <div className="graph-canvas" ref={box} aria-label="Effect graph: your cards, the resources they make or use, and the opponent's" role="img" />
      {hoverImage && <img className="card-preview" src={hoverImage} alt={hover?.name} style={{ position: 'fixed', left: (box.current?.getBoundingClientRect().left ?? 0) + (hover?.x ?? 0) + 16, top: (box.current?.getBoundingClientRect().top ?? 0) + (hover?.y ?? 0) - 120 }} />}
      <p className="graph-help">Scroll to zoom, drag to pan, click a card to light up what it feeds on, what it makes, and what stops it.</p>
    </section>
  );
}
