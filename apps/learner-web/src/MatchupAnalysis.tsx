import { useEffect, useState } from 'react';
import { analyzeMatchup, analyzeMatchupReport, type DeckSummary } from './api';
import { CardImages } from './matchup-card-images';
import CardName from './MatchupCardName';
import MatchupCards from './MatchupCards';
import MatchupGraph from './MatchupGraph';
import MatchupHands from './MatchupHands';
import MatchupPlans, { LineLabel } from './MatchupPlans';
import MatchupVerdict from './MatchupVerdict';
import {
  percent, SIDE_TITLE, SIDES, turnText,
  type DetailGroup, type MatchupGraph as Graph, type MatchupReport as Report, type Side,
} from './matchup-report';
import './matchup-report.css';

export const TABS = ['Cards', 'Plans', 'Hands', 'Interactions', 'Graph', 'Details'] as const;
export type Tab = typeof TABS[number];

type Stage = { label: string; state: 'idle' | 'running' | 'done' | 'error'; seconds?: number };
type Load<T> = { value: T | null; error: string; seconds?: number; running: boolean };
const IDLE = { value: null, error: '', running: false };

type Props = {
  decks: DeckSummary[];
  deckA?: string;
  deckB?: string;
  onChange: (deckA: string, deckB: string) => void;
  onBack: () => void;
};

/** One request whose result, error and duration follow its inputs; a stale answer is dropped. */
function useLoad<T>(run: (() => Promise<T>) | null, key: string): Load<T> {
  const [state, setState] = useState<Load<T> & { key: string }>({ ...IDLE, key: '' });
  useEffect(() => {
    if (!run) { setState({ ...IDLE, key }); return; }
    let live = true;
    const start = performance.now();
    setState({ value: null, error: '', running: true, key });
    run()
      .then(value => { if (live) setState({ value, error: '', running: false, key, seconds: Math.round((performance.now() - start) / 1000) }); })
      .catch((reason: unknown) => { if (live) setState({ value: null, error: reason instanceof Error ? reason.message : 'The analysis failed.', running: false, key }); });
    return () => { live = false; };
    // `key` names everything `run` depends on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return state.key === key ? state : { ...IDLE, running: Boolean(run) };
}

function stage<T>(label: string, load: Load<T>): Stage {
  return { label, seconds: load.seconds, state: load.error ? 'error' : load.running ? 'running' : load.value ? 'done' : 'idle' };
}

function Interactions({ report }: { report: Report }) {
  return (
    <div className="matchup-plans">
      {SIDES.map(side => {
        const cuts = report.cuts.filter(c => c.side === side);
        return (
          <section key={side} className={`plans-side side-${side}`}>
            <h3>{side === 'me' ? 'Your answers to their lines' : 'Their answers to your lines'} <small>{cuts.length}</small></h3>
            {cuts.length === 0 ? <p className="matchup-empty">No card that can really cut a line.</p> : (
              <table className="cards-table">
                <thead><tr><th>Card</th><th>Cuts the line</th><th>How</th><th>When</th></tr></thead>
                <tbody>
                  {cuts.map((c, i) => (
                    <tr key={i} className={c.inTime ? 'tone-good' : 'tone-neutral'}>
                      <td><CardName name={c.card} /></td>
                      <td><LineLabel label={c.lineLabel} /></td>
                      <td>{c.text}{c.weight < 1 && <small> · works {percent(c.weight)} of the time</small>}</td>
                      <td>{turnText(c.castTurn, report.horizon)} vs line {turnText(c.lineTurn, report.horizon)} · {c.inTime ? 'in time' : 'late'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        );
      })}
    </div>
  );
}

function Details({ groups }: { groups: DetailGroup[] }) {
  if (groups.length === 0) return <p className="matchup-empty">No synergy found.</p>;
  const names = (cards: string[]) => cards.map((c, j) => <span key={c}>{j > 0 && ', '}<CardName name={c} /></span>);
  return (
    <ul className="details-groups">
      {groups.map((g, i) => (
        <li key={i} className={`side-${g.side}`}>
          <span className="details-side">{SIDE_TITLE[g.side]}</span> <strong>{g.resource}</strong>: {names(g.from)} → {names(g.to)}
          <small> ({g.relations.join(', ')})</small>
        </li>
      ))}
    </ul>
  );
}

function Coverage({ graph }: { graph: Graph }) {
  const by = graph.analysis.coverage.bySide;
  return (
    <p className="matchup-coverage">
      {SIDES.map(side => by[side] && (
        <span key={side}>{SIDE_TITLE[side]}: {by[side].mapped}/{by[side].cards} cards fully read
          {by[side].noRules.length > 0 && ` (no rules: ${by[side].noRules.join(', ')})`}. </span>
      ))}
    </p>
  );
}

export default function MatchupAnalysis({ decks, deckA = '', deckB = '', onChange, onBack }: Props) {
  // Picks stay local until both decks are chosen; then the URL carries them.
  const [picks, setPicks] = useState({ me: deckA, opponent: deckB });
  useEffect(() => { setPicks({ me: deckA, opponent: deckB }); }, [deckA, deckB]);
  const [onThePlay, setOnThePlay] = useState(true);
  const [tab, setTab] = useState<Tab>('Cards');
  const format = decks.find(d => d.id === deckA)?.format ?? 'legacy';
  const ready = Boolean(deckA && deckB);
  const graph = useLoad(ready ? () => analyzeMatchup(deckA, deckB, format) : null, `${deckA}|${deckB}|${format}`);
  const report = useLoad(ready ? () => analyzeMatchupReport(deckA, deckB, format, onThePlay) : null, `${deckA}|${deckB}|${format}|${onThePlay}`);
  const pick = (side: Side, value: string) => {
    const next = { ...picks, [side]: value };
    setPicks(next);
    if ((next.me && next.opponent) || ready) onChange(next.me, next.opponent);
  };
  const swap = () => { if (ready) onChange(deckB, deckA); else setPicks({ me: picks.opponent, opponent: picks.me }); };
  const stages = ready ? [stage('Effect graph', graph), stage('Lines search', report)] : [];
  const label = (id: string, fallback: string) => {
    const deck = decks.find(d => d.id === id);
    return deck ? `${deck.name} · v${deck.version}` : fallback;
  };
  const names = { me: label(deckA, 'Me'), opponent: label(deckB, 'Opponent') };
  // The picker's names, not the server's internal deck labels.
  const r = report.value && { ...report.value, decks: { me: { id: deckA, name: names.me }, opponent: { id: deckB, name: names.opponent } } };
  const g = graph.value;
  return (
    <CardImages.Provider value={g?.view.images ?? {}}>
      <div className="matchup-report">
        <header className="report-header">
          <button type="button" className="report-back" onClick={onBack}>← Insights</button>
          <h2>Matchup analysis</h2>
          <div className="report-pickers">
            {SIDES.map((side, i) => (
              <span key={side} className="report-picker">
                {i === 1 && <button type="button" className="report-swap" title="Swap decks" aria-label="Swap decks" onClick={swap}>⇄</button>}
                <select aria-label={side === 'me' ? 'My deck' : 'Opponent deck'} value={picks[side]} onChange={event => pick(side, event.target.value)}>
                  <option value="">{side === 'me' ? 'My deck…' : 'Opponent deck…'}</option>
                  {decks.map(d => <option key={d.id} value={d.id}>{d.name} · v{d.version}</option>)}
                </select>
              </span>
            ))}
          </div>
          <div className="report-toggle" role="radiogroup" aria-label="Who starts">
            <button type="button" role="radio" aria-checked={onThePlay} onClick={() => setOnThePlay(true)}>On the play</button>
            <button type="button" role="radio" aria-checked={!onThePlay} onClick={() => setOnThePlay(false)}>On the draw</button>
          </div>
          {stages.length > 0 && (
            <ul className="report-stages" aria-label="Progress">
              {stages.map(s => <li key={s.label} className={`stage-${s.state}`}>{s.label}{s.state === 'running' ? '…' : ''}{s.seconds != null && <small> {s.seconds}s</small>}</li>)}
            </ul>
          )}
        </header>
        {!ready && <p className="matchup-empty">Pick two decks to compare their lines, their key cards and how each one can stop the other.</p>}
        {graph.error && <p role="alert" className="matchup-error">Effect graph: {graph.error}</p>}
        {report.error && <p role="alert" className="matchup-error">Lines search: {report.error}</p>}
        {r && <MatchupVerdict report={r} />}
        {ready && !r && report.running && <p role="status" className="matchup-empty">Searching both decks' lines {onThePlay ? 'with you on the play' : 'with you on the draw'}…</p>}
        {ready && (
          <>
            <nav className="report-tabs" role="tablist">
              {TABS.map(t => <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>{t}</button>)}
            </nav>
            <div role="tabpanel" className="report-panel">
              {tab === 'Cards' && (r ? <MatchupCards report={r} /> : <p className="matchup-empty">Waiting for the lines search.</p>)}
              {tab === 'Plans' && (r ? <MatchupPlans report={r} /> : <p className="matchup-empty">Waiting for the lines search.</p>)}
              {tab === 'Hands' && <MatchupHands decks={{ me: { id: deckA, name: names.me }, opponent: { id: deckB, name: names.opponent } }} format={format} onThePlay={onThePlay} />}
              {tab === 'Interactions' && (r ? <Interactions report={r} /> : <p className="matchup-empty">Waiting for the lines search.</p>)}
              {tab === 'Graph' && (g ? <><MatchupGraph graph={g.view.graph} /><Coverage graph={g} /></> : <p className="matchup-empty">Waiting for the effect graph.</p>)}
              {tab === 'Details' && (g ? <Details groups={g.view.details} /> : <p className="matchup-empty">Waiting for the effect graph.</p>)}
            </div>
          </>
        )}
      </div>
    </CardImages.Provider>
  );
}
