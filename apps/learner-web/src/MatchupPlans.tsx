import CardName from './MatchupCardName';
import { cutsOn, labelParts, percent, SIDE_TITLE, SIDES, turnText, type Cut, type MatchupReport, type Plan } from './matchup-report';

export function TurnBars({ curve }: { curve: number[] }) {
  return (
    <div className="plan-bars" role="img" aria-label={curve.map((p, i) => `turn ${i + 1}: ${percent(p)}`).join(', ')}>
      {curve.map((p, i) => (
        <div key={i} className="plan-bar">
          <span className="plan-bar-track"><span className={`plan-bar-fill${p >= 0.5 ? ' is-likely' : ''}`} style={{ height: `${Math.max(1, Math.min(100, p * 100))}%` }} /></span>
          <span className="plan-bar-value">{percent(p)}</span>
          <span className="plan-bar-turn">T{i + 1}</span>
        </div>
      ))}
    </div>
  );
}

export function LineLabel({ label }: { label: string }) {
  return <>{labelParts(label).map((part, i) => part.card ? <CardName key={i} name={part.text} /> : <span key={i}>{part.text}</span>)}</>;
}

function CutChip({ cut, horizon }: { cut: Cut; horizon: number }) {
  const when = `castable ${turnText(cut.castTurn, horizon)}, line ${turnText(cut.lineTurn, horizon)}`;
  const reliability = cut.weight < 1 ? `, needs the opponent's help (${percent(cut.weight)})` : '';
  return (
    <span className={`cut-chip${cut.inTime ? ' is-in-time' : ''}`} title={`${cut.text} · ${when}${reliability}`}>
      <CardName name={cut.card} /> <small>{turnText(cut.castTurn, horizon)}{cut.weight < 1 ? ` · ${percent(cut.weight)}` : ''}</small>
    </span>
  );
}

function PlanCard({ plan, cuts, horizon }: { plan: Plan; cuts: Cut[]; horizon: number }) {
  return (
    <li className="plan">
      <div className="plan-head">
        <span className="plan-rank">#{plan.rank}</span>
        <div>
          <strong className="plan-label"><LineLabel label={plan.label} /></strong>
          <small className="plan-meta">
            {percent(plan.curve[plan.curve.length - 1] ?? 0)} by T{horizon} · typical turn {turnText(plan.typicalTurn, horizon)} · {plan.method === 'exact' ? 'exact odds' : 'Monte Carlo'}
          </small>
        </div>
      </div>
      <TurnBars curve={plan.curve} />
      {cuts.length > 0 && <p className="plan-cuts">Cut by {cuts.map(c => <CutChip key={c.card} cut={c} horizon={horizon} />)}</p>}
      <details>
        <summary>Steps</summary>
        <ol className="plan-steps">
          {plan.steps.map((step, i) => <li key={i}><span className={`phase phase-${step.phase}`}>{step.phase}</span> {step.text}</li>)}
        </ol>
        <p className="plan-mana">Mana: {plan.mana.setup && plan.mana.setup !== '{0}' && plan.mana.setup !== '0' ? `setup ${plan.mana.setup}, ` : ''}deploy {plan.mana.deploy}</p>
        {plan.notes.map((note, i) => <p key={i} className="plan-mana">{note}</p>)}
      </details>
    </li>
  );
}

export default function MatchupPlans({ report }: { report: MatchupReport }) {
  return (
    <div className="matchup-plans">
      {SIDES.map(side => (
        <section key={side} className={`plans-side side-${side}`}>
          <h3>{SIDE_TITLE[side]} · {report.decks[side].name} <small>{report.plans[side].length} lines</small></h3>
          {report.plans[side].length === 0 ? <p className="matchup-empty">No line above the threshold by turn {report.horizon}.</p> : (
            <ol className="plan-list">
              {report.plans[side].map(plan => <PlanCard key={plan.id} plan={plan} cuts={cutsOn(report, side, plan.id)} horizon={report.horizon} />)}
            </ol>
          )}
        </section>
      ))}
    </div>
  );
}
