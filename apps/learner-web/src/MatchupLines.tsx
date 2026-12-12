import { useEffect, useState } from 'react';
import { analyzeHand, analyzeLines } from './api';
import { SIDE_LABEL, type Side } from './matchup-analysis';
import {
  METHOD_LABEL, parseHand, PHASE_LABEL, percentText, pieceText, turnBars,
  type HandReport, type Line, type LineReport,
} from './matchup-lines';

type Props = { decks: Array<{ id: string; name: string; side: Side }>; format: string };

function Curve({ curve }: { curve: number[] }) {
  return (
    <div className="lines-curve" role="img" aria-label={curve.map((p, i) => `tour ${i + 1} : ${percentText(p)}`).join(', ')}>
      {turnBars(curve).map(bar => (
        <div key={bar.turn} className="lines-bar">
          <span className="lines-bar-turn">T{bar.turn}</span>
          <span className="lines-bar-track"><span className="lines-bar-fill" style={{ width: `${bar.width}%` }} /></span>
          <span className="lines-bar-value">{bar.label}</span>
        </div>
      ))}
    </div>
  );
}

function LineItem({ line }: { line: Line }) {
  return (
    <li className="lines-item">
      <strong>{line.label}</strong> <small className="lines-method">{METHOD_LABEL[line.method] ?? line.method}</small>
      <Curve curve={line.curve} />
      {line.reason && <p className="lines-reason">Écartée : {line.reason}</p>}
      <details>
        <summary>Étapes, pièces et mana</summary>
        <ol>{line.steps.map((step, i) => <li key={i}>{step.text} <small>({PHASE_LABEL[step.phase] ?? step.phase})</small></li>)}</ol>
        <ul>{line.pieces.map((p, i) => <li key={i}>{pieceText(p)}</li>)}</ul>
        <p>{line.mana.text}</p>
        {line.notes.map((note, i) => <p key={i} className="lines-note">{note}</p>)}
      </details>
    </li>
  );
}

function HandTester({ deck, format, horizon }: { deck: string; format: string; horizon: number }) {
  const [text, setText] = useState('');
  const [result, setResult] = useState<HandReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const hand = parseHand(text);
  const submit = () => {
    setBusy(true); setError('');
    analyzeHand(deck, hand, format)
      .then(setResult)
      .catch((reason: unknown) => { setResult(null); setError(reason instanceof Error ? reason.message : 'Évaluation impossible.'); })
      .finally(() => setBusy(false));
  };
  return (
    <section className="lines-hand">
      <h4>Tester une main</h4>
      <label>Sept cartes, une par ligne ou séparées par des virgules (« 2 Swamp » accepté)
        <textarea rows={4} value={text} onChange={event => setText(event.target.value)} />
      </label>
      <button type="button" disabled={busy || hand.length !== 7} onClick={submit}>
        {busy ? 'Calcul…' : `Évaluer (${hand.length}/7)`}
      </button>
      {error && <p role="alert" className="matchup-error">{error}</p>}
      {result && (
        <div className={`lines-verdict is-${result.verdict}`}>
          <p><strong>{result.verdict === 'garder' ? 'Garder' : 'Mulligan'}</strong> : {result.text}</p>
          <p>Au moins une ligne d'ici le tour {horizon} ({METHOD_LABEL[result.method] ?? result.method}) :</p>
          <Curve curve={result.curve} />
          {result.best && <p>Meilleure ligne : {result.best.label}</p>}
        </div>
      )}
    </section>
  );
}

function DeckLines({ deck, format }: { deck: string; format: string }) {
  const [report, setReport] = useState<LineReport | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    setReport(null); setError('');
    analyzeLines(deck, format)
      .then(value => { if (live) setReport(value); })
      .catch((reason: unknown) => { if (live) setError(reason instanceof Error ? reason.message : 'Analyse impossible.'); });
    return () => { live = false; };
  }, [deck, format]);
  if (error) return <p role="alert" className="matchup-error">{error}</p>;
  if (!report) return <p role="status">Recherche des lignes…</p>;
  const { horizon, threshold } = report.params;
  const baseline = report.profiles.baseline;
  return (
    <>
      <p>
        Lignes de victoire jusqu'au tour {horizon}, classées par probabilité et vitesse ; seuil {percentText(threshold)} au tour {horizon}
        {baseline && <> · une ligne d'ici le tour {horizon} : {percentText(baseline.random7[horizon - 1])} sur 7 cartes, {percentText(baseline.mulligan6[horizon - 1])} après un mulligan à 6</>}
        {' '}· calcul {report.seconds.toLocaleString('fr-FR')} s
      </p>
      {report.lines.length === 0 ? <p className="matchup-empty">Aucune ligne au-dessus du seuil.</p> : (
        <ol className="lines-list">{report.lines.map(line => <LineItem key={line.id} line={line} />)}</ol>
      )}
      {report.pruned.length > 0 && (
        <details>
          <summary>Lignes écartées ({report.pruned.length})</summary>
          <ol className="lines-list">{report.pruned.map(line => <LineItem key={line.id} line={line} />)}</ol>
        </details>
      )}
      <div className="lines-profiles">
        <section>
          <h4>Mains à garder</h4>
          <ul>{report.profiles.keep.map((p, i) => <li key={i}>{p.text}</li>)}</ul>
        </section>
        <section>
          <h4>Mains à mulliganer</h4>
          <ul>{report.profiles.mulligan.map((p, i) => <li key={i} className={`is-${p.verdict}`}>{p.text}</li>)}</ul>
        </section>
      </div>
      <HandTester deck={deck} format={format} horizon={horizon} />
      <details>
        <summary>Ce qui est approché</summary>
        <ul>{report.approximations.map((a, i) => <li key={i}>{a}</li>)}</ul>
      </details>
    </>
  );
}

export default function MatchupLines({ decks, format }: Props) {
  const [side, setSide] = useState<Side>('me');
  const deck = decks.find(d => d.side === side);
  return (
    <section className="matchup-lines">
      <h3>Lignes de jeu et mains de départ</h3>
      <div role="tablist" className="matchup-cast-tabs">
        {decks.map(d => (
          <button key={d.side} type="button" role="tab" aria-selected={side === d.side} onClick={() => setSide(d.side)}>
            {SIDE_LABEL[d.side]} · {d.name}
          </button>
        ))}
      </div>
      {deck && <DeckLines key={deck.id} deck={deck.id} format={format} />}
    </section>
  );
}
