import { useEffect, useMemo, useState } from 'react';
import { analyzeMatchup, type DeckSummary } from './api';
import {
  foldLinks, layout, LINK_LABEL, neighbourhood, provenanceText, SIDE_LABEL,
  type AnalysisItem, type MatchupAnalysis as Analysis, type Side,
} from './matchup-analysis';
import MatchupCastLayer from './MatchupCastLayer';
import MatchupLines from './MatchupLines';
import './matchup-analysis.css';

type Props = {
  decks: DeckSummary[];
  deckA?: string;
  deckB?: string;
  onChange: (deckA: string, deckB: string) => void;
  onBack: () => void;
};

function Items({ title, items, total, empty }: { title: string; items: AnalysisItem[]; total?: number; empty: string }) {
  return (
    <section className="matchup-list">
      <h3>{title} <small>{total ?? items.length}</small></h3>
      {items.length === 0 ? <p className="matchup-empty">{empty}</p> : (
        <ol>
          {items.map(item => (
            <li key={`${item.side}:${item.text}`} className={`side-${item.side}`}>
              <span className="matchup-side">{SIDE_LABEL[item.side]}</span> {item.text}
              <details><summary>Provenance</summary>
                <ul>{item.provenance.map((p, i) => <li key={i}><code>{provenanceText(p)}</code></li>)}</ul>
              </details>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function GraphView({ result }: { result: Analysis }) {
  const links = useMemo(() => foldLinks(result.graph), [result]);
  const { placed, height } = useMemo(() => layout(result.graph, links), [result, links]);
  const [selected, setSelected] = useState<string | null>(null);
  const position = useMemo(() => new Map(placed.map(p => [p.id, p])), [placed]);
  const near = selected ? neighbourhood(links, selected) : null;
  const tone = (id: string): string => {
    if (!near || !selected) return '';
    if (id === selected) return 'is-selected';
    if (near.threats.has(id)) return 'is-threat';
    if (near.feeds.has(id)) return 'is-feed';
    if (near.produces.has(id)) return 'is-produced';
    if (near.resources.has(id)) return 'is-used';
    return 'is-dim';
  };
  const linkTone = (card: string, resource: string): string => {
    if (!near || !selected) return '';
    if (card === selected) return near.produces.has(resource) ? 'is-produced' : 'is-used';
    if (near.resources.has(resource) && near.threats.has(card)) return 'is-threat';
    if (near.resources.has(resource) && near.feeds.has(card)) return 'is-feed';
    return 'is-dim';
  };
  const unique = new Map(links.map(l => [`${l.card}|${l.resource}|${l.direction}`, l]));
  return (
    <section className="matchup-graph">
      <h3>Graphe des effets</h3>
      <p className="matchup-legend">
        Cliquez une carte : <span className="is-produced">ce qu'elle produit</span>, <span className="is-feed">ce qui l'alimente</span>, <span className="is-threat">ce qui la menace</span>.
      </p>
      <svg viewBox={`0 0 900 ${height}`} role="img" aria-label="Graphe des effets du matchup">
        {[...unique.values()].map(link => {
          const a = position.get(link.card), b = position.get(link.resource);
          if (!a || !b) return null;
          return <line key={`${link.card}|${link.resource}|${link.direction}`} x1={a.x} y1={a.y} x2={b.x} y2={b.y}
            className={`matchup-link ${link.direction} ${linkTone(link.card, link.resource)}`}><title>{LINK_LABEL[link.kind] ?? link.kind}</title></line>;
        })}
        {placed.map(p => (
          <g key={p.id} className={`matchup-node ${p.kind} side-${p.side} ${tone(p.id)}`} transform={`translate(${p.x},${p.y})`}
            onClick={p.kind === 'card' ? () => setSelected(selected === p.id ? null : p.id) : undefined}
            role={p.kind === 'card' ? 'button' : undefined} aria-pressed={p.kind === 'card' ? selected === p.id : undefined}>
            <circle r={5} />
            <text x={p.kind === 'card' ? (p.side === 'me' ? -9 : 9) : 0} y={p.kind === 'resource' ? -8 : 4}
              textAnchor={p.kind === 'resource' ? 'middle' : p.side === 'me' ? 'end' : 'start'}>
              {p.kind === 'resource' ? `${p.label} (${SIDE_LABEL[p.side]})` : p.label}
            </text>
          </g>
        ))}
      </svg>
    </section>
  );
}

export default function MatchupAnalysis({ decks, deckA = '', deckB = '', onChange, onBack }: Props) {
  // Picks stay local until both decks are chosen; then the URL carries them.
  const [picks, setPicks] = useState({ me: deckA, opponent: deckB });
  useEffect(() => { setPicks({ me: deckA, opponent: deckB }); }, [deckA, deckB]);
  const [result, setResult] = useState<Analysis | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!deckA || !deckB) { setResult(null); return; }
    let live = true;
    setLoading(true); setError('');
    const format = decks.find(d => d.id === deckA)?.format ?? 'legacy';
    analyzeMatchup(deckA, deckB, format)
      .then(value => { if (live) setResult(value); })
      .catch((reason: unknown) => { if (live) { setResult(null); setError(reason instanceof Error ? reason.message : 'Analyse impossible.'); } })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [deckA, deckB, decks]);
  const pick = (side: Side, value: string) => {
    const next = { ...picks, [side]: value };
    setPicks(next);
    if ((next.me && next.opponent) || (deckA && deckB)) onChange(next.me, next.opponent);
  };
  const coverage = result?.analysis.coverage.bySide;
  return (
    <div className="matchup-analysis">
      <header>
        <button type="button" onClick={onBack}>← Insights</button>
        <h2>Analyse de matchup</h2>
      </header>
      <div className="matchup-pickers">
        {(['me', 'opponent'] as Side[]).map(side => (
          <label key={side}>{side === 'me' ? 'Mon deck' : 'Deck adverse'}
            <select value={picks[side]} onChange={event => pick(side, event.target.value)}>
              <option value="">Choisir un deck…</option>
              {decks.map(d => <option key={d.id} value={d.id}>{d.name} · v{d.version}</option>)}
            </select>
          </label>
        ))}
      </div>
      {loading && <p role="status">Compilation des deux decks par l'Engine…</p>}
      {error && <p role="alert" className="matchup-error">{error}</p>}
      {result && (
        <>
          <p className="matchup-coverage">
            {(['me', 'opponent'] as Side[]).map(side => coverage?.[side] && (
              <span key={side}>{SIDE_LABEL[side]} : {coverage[side].mapped}/{coverage[side].cards} cartes entièrement lues
                {coverage[side].noRules.length > 0 && ` (sans règles : ${coverage[side].noRules.join(', ')})`}. </span>
            ))}
          </p>
          <div className="matchup-columns">
            <Items title="Synergies" items={result.analysis.synergies} total={result.analysis.synergyCount} empty="Aucune synergie trouvée." />
            <Items title="Chaînes vers une victoire" items={result.analysis.chains} empty="Aucune chaîne trouvée." />
            <Items title="Anti-synergies" items={result.analysis.antiSynergies} total={result.analysis.antiSynergyCount} empty="Aucune anti-synergie trouvée." />
            <Items title="Interactions" items={result.analysis.interactions} total={result.analysis.interactionCount} empty="Aucune interaction trouvée." />
          </div>
          {result.analysis.castLayer && <MatchupCastLayer layer={result.analysis.castLayer} />}
          <MatchupLines decks={result.decks} format={decks.find(d => d.id === deckA)?.format ?? 'legacy'} />
          <GraphView result={result} />
          <section className="matchup-list">
            <h3>Non lu <small>{result.graph.unmapped.length}</small></h3>
            <ul>{result.graph.unmapped.map((u, i) => <li key={i}>{SIDE_LABEL[u.side]} · <code>{u.card} · {u.path} · {u.kind}</code></li>)}</ul>
          </section>
        </>
      )}
    </div>
  );
}
