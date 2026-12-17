import CardName from './MatchupCardName';
import { LineLabel } from './MatchupPlans';
import {
  answerImpactText, answersBy, answerTimingText, listText, percent, shortName, SIDES, turnText,
  type Answer, type MatchupReport, type Side,
} from './matchup-report';

const TITLE: Record<Side, string> = { me: 'Your answers to their lines', opponent: 'Their answers to your lines' };

function AnswerCard({ answer, horizon }: { answer: Answer; horizon: number }) {
  const whose = answer.side === 'me' ? 'their' : 'your';
  return (
    <li className={`plan answer timing-${answer.timing.replace(' ', '-')}`}>
      <div className="answer-head">
        <strong className="plan-label"><CardName name={answer.card}>{shortName(answer.card)}</CardName></strong>
        {' '}{answer.actions.map((a, i) => <span key={a.verb}>{i > 0 && '; '}{a.verb} {listText(a.targets)}</span>)}
        <span className="answer-count" title={answer.lines.map(l => l.label).join(' · ')}>{answer.lines.length} of {whose} {answer.of} line{answer.of === 1 ? '' : 's'}</span>
      </div>
      <p className="answer-when">
        <strong className="answer-why">{answerImpactText(answer)}</strong>{' '}
        <span className={`answer-timing is-${answer.timing.replace(' ', '-')}`}>{answerTimingText(answer, horizon)}</span>
        {answer.weight < 1 && <> Works {percent(answer.weight)} of the time: it needs {whose} help.</>}
      </p>
    </li>
  );
}

function RawCuts({ report, side }: { report: MatchupReport; side: Side }) {
  const cuts = report.cuts.filter(c => c.side === side);
  return (
    <details className="answer-raw">
      <summary>All answers, one row per line ({cuts.length})</summary>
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
    </details>
  );
}

/** Each answering card once: what it stops, why it matters, in time or not; the raw rows behind an expand. */
export default function MatchupInteractions({ report }: { report: MatchupReport }) {
  return (
    <div className="matchup-plans">
      {SIDES.map(side => {
        const answers = answersBy(report, side);
        const whose = side === 'me' ? 'their' : 'your';
        const inTime = answers.filter(a => a.timing !== 'too late').length;
        return (
          <section key={side} className={`plans-side side-${side}`}>
            <h3>{TITLE[side]} <small>{answers.length} card{answers.length === 1 ? '' : 's'}</small></h3>
            {answers.length === 0 ? <p className="matchup-empty">No card that can really stop one of {whose} lines.</p> : (
              <>
                <p className="answer-intro">
                  {answers.length === 1 ? 'This card' : `These ${answers.length} cards`} can stop {whose} lines{inTime < answers.length ? ` (${inTime} in time)` : ''}. The most damaging come first.
                </p>
                <ol className="plan-list">{answers.map(a => <AnswerCard key={a.card} answer={a} horizon={report.horizon} />)}</ol>
                <RawCuts report={report} side={side} />
              </>
            )}
          </section>
        );
      })}
    </div>
  );
}
