import { useState } from 'react';
import CardName from './MatchupCardName';
import { LineLabel, PlanSteps } from './MatchupPlans';
import {
  answerGrid, at, convertText, delayText, marginText, missAsCut, OUTCOME_LABEL, percent, rankCuts, SIDE_TITLE, SIDES, shortName, spanText,
  versusLines, versusSummary, worstCut, type MatchupReport, type PlanVersus, type Side, type VersusCut, type VersusLine, type VersusMiss,
} from './matchup-report';

const WORDS: Record<Side, { lines: string; answers: string; their: string; dead: string }> = {
  me: { lines: 'Your lines', answers: 'Their answers, line by line', their: 'Their', dead: 'they are dead' },
  opponent: { lines: 'Their lines', answers: 'Your answers, line by line', their: 'Your', dead: 'you are dead' },
};

/** One column per turn around a middle axis: above, in play (pale) and fatal (dark); below, cut (pale) and big cut (dark). */
function VersusBands({ versus, turn, onTurn }: { versus: PlanVersus; turn: number; onTurn: (turn: number) => void }) {
  const turns = Array.from({ length: versus.horizon }, (_, i) => i + 1);
  const max = Math.max(0.01, ...turns.flatMap(t => [at(versus.drop, t), at(versus.cut, t)]));
  const size = (p: number) => `${Math.min(80, (p / max) * 80)}%`;
  const shown = (p: number) => p >= 0.0005;
  return (
    <div className="vs-bands" role="group" aria-label="Turn by turn">
      {turns.map(t => {
        const values = { drop: at(versus.drop, t), fatal: versus.fatal ? at(versus.fatal, t) : 0, cut: at(versus.cut, t), big: at(versus.bigCut, t) };
        return (
          <button key={t} type="button" className="vs-turn" aria-pressed={t === turn} onClick={() => onTurn(t)}
            aria-label={`T${t}: in play ${percent(values.drop)}, ${versus.fatal ? `fatal ${percent(values.fatal)}` : 'no kill'}, cut ${percent(values.cut)}, big cut ${percent(values.big)}`}>
            <span className="vs-half is-up">
              <span className="vs-bar is-drop" style={{ height: size(values.drop) }} />
              {versus.fatal && <span className="vs-bar is-fatal" style={{ height: size(values.fatal) }} />}
              {shown(values.drop) && <span className="vs-value is-drop" style={{ bottom: size(values.drop) }}>{percent(values.drop)}</span>}
              {shown(values.fatal) && <strong className="vs-value is-fatal" style={{ bottom: size(values.fatal) }}>{percent(values.fatal)}</strong>}
            </span>
            <span className="vs-axis">T{t}</span>
            <span className="vs-half is-down">
              <span className="vs-bar is-cut" style={{ height: size(values.cut) }} />
              <span className="vs-bar is-big" style={{ height: size(values.big) }} />
              {shown(values.cut) && <span className="vs-value is-cut" style={{ top: size(values.cut) }}>{percent(values.cut)}</span>}
              {shown(values.big) && <strong className="vs-value is-big" style={{ top: size(values.big) }}>{percent(values.big)}</strong>}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function timingText(cut: VersusCut): string {
  if (!cut.target) return '';
  if (cut.timing === 'response') return `in response to ${shortName(cut.target)}`;
  if (cut.timing === 'before') return 'before the next piece is cast';
  return `after ${shortName(cut.target)} lands`;
}

function ChanceBar({ p }: { p: number }) {
  return <span className="vs-chance"><span className="drop-track"><span className="drop-fill" style={{ width: `${Math.min(100, p * 100)}%` }} /></span>{percent(p)}</span>;
}

function CutRow({ cut, turn }: { cut: VersusCut; turn: number }) {
  const blind = cut.outcome === 'none';
  return (
    <li className={`vs-row${blind ? ' is-blind' : ''}`} title={cut.text}>
      <span><CardName name={cut.card}>{shortName(cut.card)}</CardName>{cut.target && <> → {shortName(cut.target)}</>}</span>
      <span className="vs-when">{timingText(cut)}</span>
      {blind ? <span className="vs-reason">{cut.reason ?? 'cannot cut it'}</span>
        : <span className={`vs-tag is-${cut.outcome}`}>{OUTCOME_LABEL[cut.outcome]}</span>}
      {!blind && <ChanceBar p={at(cut.curve, turn)} />}
    </li>
  );
}

function LineCard({ line, side }: { line: VersusLine; side: Side }) {
  const { plan, versus } = line;
  const [turn, setTurn] = useState(versus.horizon);
  const cuts = [...rankCuts(versus.cuts, turn), ...(versus.misses ?? []).map(missAsCut)];
  return (
    <div className="vs-card">
      <VersusBands versus={versus} turn={turn} onTurn={setTurn} />
      <p className="plan-legend">
        <span className="swatch vs-drop" /> in play ·{' '}
        {versus.fatal ? <><span className="swatch vs-fatal" /> <strong>fatal</strong>: {WORDS[side].dead} despite the answers · </> : <>no kill: a lock or an engine · </>}
        <span className="swatch vs-cut" /> cut · <span className="swatch vs-big" /> <strong>big cut</strong>: the line loses the trade · click a turn
      </p>
      <h4 className="vs-title">{WORDS[side].their} answers by T{turn}</h4>
      {cuts.length === 0 ? <p className="matchup-empty">Nothing in their deck can cut this line.</p>
        : <ol className="vs-rows">{cuts.map((cut, i) => <CutRow key={`${cut.card}-${cut.target}-${i}`} cut={cut} turn={turn} />)}</ol>}
      {versus.protections.length > 0 && <>
        <h4 className="vs-title">{side === 'me' ? 'Your' : 'Their'} protections</h4>
        <ol className="vs-rows">
          {versus.protections.map((p, i) => (
            <li key={i} className="vs-row" title={p.text}>
              <span>{p.cards.map((card, j) => <span key={card}>{j > 0 && ' + '}<CardName name={card}>{shortName(card)}</CardName></span>)}</span>
              <span className="vs-when">{p.text}</span>
              <span className="vs-tag is-protect">{convertText(p.converts)}</span>
              <ChanceBar p={at(p.curve, turn)} />
            </li>
          ))}
        </ol>
      </>}
      <PlanSteps plan={plan} />
    </div>
  );
}

function LineRow({ line, side, open, onToggle }: { line: VersusLine; side: Side; open: boolean; onToggle: () => void }) {
  const { plan, versus, margin } = line;
  const worst = worstCut(versus);
  const delay = delayText(versus.delay);
  return (
    <li className={`plan vs-line${open ? ' is-open' : ''}`}>
      <button type="button" className="vs-line-head" aria-expanded={open} onClick={onToggle}>
        <span className="vs-line-main">
          <strong className="plan-label"><LineLabel label={plan.label} /></strong>
          <small className="vs-journey">
            In play {spanText(versus.drop, versus.horizon)} → {versus.fatal
              ? <><span className="vs-delay" title={versus.delayText ?? undefined}>{delay}</span> → Fatal {spanText(versus.fatal, versus.horizon)}</>
              : <span className="vs-delay" title={versus.delayText ?? undefined}>no kill of its own by T{versus.horizon}</span>}
          </small>
        </span>
        <span className={`vs-margin ${!versus.fatal ? 'is-neutral' : margin >= 0 ? 'is-ahead' : 'is-behind'}`}
          title={`Chance the line is ${versus.fatal ? 'fatal' : 'in play'} by T${versus.horizon} minus the chance it is cut by then.`}>{marginText(margin)}</span>
        {worst
          ? <span className={`vs-tag is-${worst.outcome}`} title={`Worst answer: ${worst.text}`}>{shortName(worst.card)} · {percent(at(worst.curve, versus.horizon))}</span>
          : <span className="vs-tag is-none">no answer</span>}
      </button>
      {open && <LineCard line={line} side={side} />}
    </li>
  );
}

function AnswerGrid({ lines, side, unread }: { lines: VersusLine[]; side: Side; unread: VersusMiss[] }) {
  const rows = answerGrid(lines, unread);
  if (rows.length === 0) return null;
  return (
    <div className="vs-grid-wrap">
      <h4 className="vs-title">{WORDS[side].answers}</h4>
      <table className="vs-grid">
        <thead>
          <tr><th>Answer</th>{lines.map(l => <th key={l.plan.id} title={l.plan.label}>#{l.plan.rank} {shortName(l.plan.cards[0] ?? l.plan.label)}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr key={row.card}>
              <th scope="row"><CardName name={row.card}>{shortName(row.card)}</CardName></th>
              {row.unread != null ? <td colSpan={lines.length} className="vs-cell is-unread" title={row.unread}>not read yet: {row.unread}</td>
                : row.cells.map((cut, i) => {
                const horizon = lines[i].versus.horizon;
                if (!cut) return <td key={i} className="vs-cell">—</td>;
                return (
                  <td key={i} className={`vs-cell is-${cut.outcome}`} title={cut.outcome === 'none' ? cut.reason ?? cut.text : `${OUTCOME_LABEL[cut.outcome]}: ${cut.text}`}>
                    {cut.outcome === 'none' ? 'no cut' : `${OUTCOME_LABEL[cut.outcome]} · ${percent(at(cut.curve, horizon))}`}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SideLines({ report, side }: { report: MatchupReport; side: Side }) {
  const lines = versusLines(report.plans[side]);
  const [open, setOpen] = useState<string | null>(null);
  const totals = report.versus?.[side];
  const summary = versusSummary(lines, totals);
  return (
    <section className={`plans-side side-${side}`}>
      <h3>{SIDE_TITLE[side]} · {report.decks[side].name} <small>{WORDS[side].lines.toLowerCase()} against the answers</small></h3>
      {!summary ? <p className="matchup-empty">No line measured against the answers yet.</p> : <>
        <p className="vs-summary">
          {summary.anyFatal == null ? <>No line kills by itself (locks and engines).</>
            : summary.exact ? <>Some line is fatal by T{summary.horizon}: <strong>{percent(summary.anyFatal)}</strong>.</>
              : <>Some line is fatal by T{summary.horizon}: <strong>at least {percent(summary.anyFatal)}</strong> (the best line alone).</>}
          {' '}Every line that lands is cut by T{summary.horizon}: <strong>{summary.exact ? '' : 'at most '}{percent(summary.allCut)}</strong>.
          {summary.best && <> {WORDS[side].their} best answer: <strong><CardName name={summary.best.card}>{shortName(summary.best.card)}</CardName></strong>, it hits {summary.best.lines} of {summary.best.of} lines.</>}
        </p>
        <ol className="plan-list vs-lines" aria-label={WORDS[side].lines}>
          {lines.map(line => (
            <LineRow key={line.plan.id} line={line} side={side} open={open === line.plan.id}
              onToggle={() => setOpen(open === line.plan.id ? null : line.plan.id)} />
          ))}
        </ol>
        <AnswerGrid lines={lines} side={side} unread={totals?.unread ?? []} />
      </>}
    </section>
  );
}

export default function MatchupLines({ report }: { report: MatchupReport }) {
  return <div className="matchup-plans">{SIDES.map(side => <SideLines key={side} report={report} side={side} />)}</div>;
}
