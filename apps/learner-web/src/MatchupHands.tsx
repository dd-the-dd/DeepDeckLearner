import { useEffect, useState } from 'react';
import { analyzeHand, analyzeLines } from './api';
import { LineLabel, TurnBars } from './MatchupPlans';
import { atLeastRows, lawMean, parseHand, ROLE_TITLE, type Explosive, type HandReport, type LineAnalysis, type LineReport } from './matchup-lines';
import { percent, SIDE_TITLE, SIDES, type Side } from './matchup-report';

type Props = { decks: Record<Side, { id: string; name: string }>; format: string; onThePlay: boolean };

function ExplosiveStarts({ explosive }: { explosive: Explosive }) {
  return (
    <details className="hands-extra">
      <summary>Explosive starts <small>(Monte Carlo, {explosive.samples} games)</small></summary>
      <p className="matchup-empty">{explosive.note}</p>
      <ul>{explosive.metrics.map(m => <li key={m.id}><strong>{percent(m.p)}</strong> {m.label}</li>)}</ul>
      <table className="cards-table">
        <thead><tr><th>Turn</th><th>Lands in play (mean)</th><th>≥ 4</th><th>≥ 6</th><th>≥ 8</th><th>Different names (mean)</th></tr></thead>
        <tbody>
          {explosive.lands.map((law, i) => {
            const rows = atLeastRows(law);
            const cell = (k: number) => percent(rows.find(r => r.k === k)?.p ?? 0);
            return <tr key={i}><th>T{i + 1}</th><td>{lawMean(law).toFixed(1)}</td><td>{cell(4)}</td><td>{cell(6)}</td><td>{cell(8)}</td><td>{lawMean(explosive.names[i] ?? [1]).toFixed(1)}</td></tr>;
          })}
        </tbody>
      </table>
      <ul>{Object.entries(explosive.cards).map(([role, cards]) => <li key={role}>{ROLE_TITLE[role] ?? role}: {cards.join(', ')}</li>)}</ul>
    </details>
  );
}

function HandTester({ deck, format, horizon, onThePlay }: { deck: string; format: string; horizon: number; onThePlay: boolean }) {
  const [text, setText] = useState('');
  const [result, setResult] = useState<HandReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const hand = parseHand(text);
  const submit = () => {
    setBusy(true); setError('');
    analyzeHand(deck, hand, format, onThePlay)
      .then(setResult)
      .catch((reason: unknown) => { setResult(null); setError(reason instanceof Error ? reason.message : 'The hand could not be evaluated.'); })
      .finally(() => setBusy(false));
  };
  return (
    <section className="hands-tester">
      <h4>Test a hand</h4>
      <label>Seven cards, one per line or comma-separated ("2 Swamp" works)
        <textarea rows={4} value={text} onChange={event => setText(event.target.value)} />
      </label>
      <button type="button" disabled={busy || hand.length !== 7} onClick={submit}>{busy ? 'Computing…' : `Evaluate (${hand.length}/7)`}</button>
      {error && <p role="alert" className="matchup-error">{error}</p>}
      {result && (
        <div className={`hands-verdict is-${result.verdict}`}>
          <p><strong>{result.verdict === 'keep' ? 'Keep' : 'Mulligan'}</strong>: {result.text}</p>
          <p>Opponent dead by turn {horizon}:</p>
          <TurnBars curve={result.curve} />
          {result.best && <p>Best line: <LineLabel label={result.best.label} /></p>}
        </div>
      )}
    </section>
  );
}

function Profiles({ analysis, deck, format }: { analysis: LineAnalysis; deck: string; format: string }) {
  const { onThePlay } = analysis.params;
  const horizon = analysis.params.lethalHorizon ?? analysis.params.horizon;
  const base = analysis.profiles.baseline;
  return (
    <>
      {base && (
        <p className="matchup-empty">
          Opponent dead by turn {horizon}: {percent(base.random7[horizon - 1] ?? 0)} from a random seven,
          {' '}{percent(base.mulligan6[horizon - 1] ?? 0)} after a mulligan to six.
        </p>
      )}
      <div className="hands-columns">
        <section>
          <h4>Hands to keep</h4>
          <ul>{analysis.profiles.keep.map((p, i) => <li key={i}>{p.text}</li>)}</ul>
        </section>
        <section>
          <h4>Hands to mulligan</h4>
          <ul>{analysis.profiles.mulligan.map((p, i) => <li key={i} className={`is-${p.verdict}`}>{p.text}</li>)}</ul>
        </section>
      </div>
      <HandTester key={`${deck}:${onThePlay}`} deck={deck} format={format} horizon={horizon} onThePlay={onThePlay} />
      {analysis.explosive && <ExplosiveStarts explosive={analysis.explosive} />}
      <details className="hands-extra">
        <summary>What is approximated</summary>
        <ul>{analysis.approximations.map((a, i) => <li key={i}>{a}</li>)}</ul>
      </details>
    </>
  );
}

/** Keep / mulligan profiles and the hand tester of either deck, on its side of the coin. */
export default function MatchupHands({ decks, format, onThePlay }: Props) {
  const [side, setSide] = useState<Side>('me');
  const [reports, setReports] = useState<Partial<Record<string, LineReport>>>({});
  const [error, setError] = useState('');
  const deck = decks[side].id;
  const report = reports[deck];
  useEffect(() => {
    if (report) return;
    let live = true;
    setError('');
    analyzeLines(deck, format)
      .then(value => { if (live) setReports(prev => ({ ...prev, [deck]: value })); })
      .catch((reason: unknown) => { if (live) setError(reason instanceof Error ? reason.message : 'The hands could not be analysed.'); });
    return () => { live = false; };
  }, [deck, format, report]);
  const play = side === 'me' ? onThePlay : !onThePlay;
  return (
    <section className="matchup-hands">
      <div className="report-toggle" role="radiogroup" aria-label="Deck">
        {SIDES.map(s => <button key={s} type="button" role="radio" aria-checked={side === s} onClick={() => setSide(s)}>{SIDE_TITLE[s]} · {decks[s].name}</button>)}
      </div>
      <p className="matchup-empty">{decks[side].name} {play ? 'on the play' : 'on the draw'}.</p>
      {error && <p role="alert" className="matchup-error">{error}</p>}
      {!report && !error && <p role="status">Searching the lines of {decks[side].name}…</p>}
      {report && <Profiles analysis={play ? report.onThePlay : report.onTheDraw} deck={deck} format={format} />}
    </section>
  );
}
