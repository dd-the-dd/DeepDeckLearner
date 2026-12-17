import CardName from './MatchupCardName';
import { cutsOn, KIND_LABEL, labelParts, percent, SIDE_TITLE, SIDES, turnText, type Cut, type MatchupReport, type Plan } from './matchup-report';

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

/** The first turn with a non-zero chance, and that chance; null when the curve stays at 0. */
function firstReached(curve: number[]): { turn: number; p: number } | null {
  const i = curve.findIndex(p => p >= 0.0005);
  return i < 0 ? null : { turn: i + 1, p: curve[i] };
}

/** One column per turn: pale bar = line in play by that turn, dark bar = opponent dead by that turn. */
export function PlayDeadBars({ inPlay, dead, turns }: { inPlay: number[]; dead: number[] | null; turns: number }) {
  const height = (p: number) => `${Math.max(1, Math.min(100, p * 100))}%`;
  return (
    <div className="plan-bars is-dual" style={{ gridTemplateColumns: `repeat(${turns}, 1fr)` }} role="img"
      aria-label={Array.from({ length: turns }, (_, i) => `turn ${i + 1}: in play ${i < inPlay.length ? percent(inPlay[i]) : 'not searched'}${dead ? `, opponent dead ${percent(dead[i] ?? 0)}` : ''}`).join('; ')}>
      {Array.from({ length: turns }, (_, i) => (
        <div key={i} className="plan-bar">
          <span className="plan-bar-value is-play">{i < inPlay.length ? percent(inPlay[i]) : '—'}</span>
          <span className="plan-bar-track">
            {i < inPlay.length && <span className="plan-bar-fill is-play" style={{ height: height(inPlay[i]) }} />}
            {dead && <span className="plan-bar-fill is-dead" style={{ height: height(dead[i] ?? 0) }} />}
          </span>
          {dead && <strong className="plan-bar-value is-dead">{percent(dead[i] ?? 0)}</strong>}
          <span className="plan-bar-turn">T{i + 1}</span>
        </div>
      ))}
    </div>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint: string }) {
  return <div className="plan-tile" title={hint}><small>{label}</small><strong>{value}</strong></div>;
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

export function PlanSteps({ plan }: { plan: Plan }) {
  return (
    <details>
      <summary>Steps</summary>
      <ol className="plan-steps">
        {plan.steps.map((step, i) => <li key={i}><span className={`phase phase-${step.phase}`}>{step.phase}</span> {step.text}</li>)}
      </ol>
      <p className="plan-mana">Mana: {plan.mana.setup && plan.mana.setup !== '{0}' && plan.mana.setup !== '0' ? `setup ${plan.mana.setup}, ` : ''}deploy {plan.mana.deploy}</p>
      {plan.notes.map((note, i) => <p key={i} className="plan-mana">{note}</p>)}
    </details>
  );
}

function PlanCard({ plan, cuts, horizon, deployHorizon }: { plan: Plan; cuts: Cut[]; horizon: number; deployHorizon: number }) {
  const lethal = plan.lethal;
  const kills = lethal && (lethal.kind === 'kill' || lethal.kind === 'clock' || lethal.kind === 'burn');
  const dead = kills ? lethal.curve : null;
  const inPlay = firstReached(plan.curve);
  const killed = dead ? firstReached(dead) : null;
  const delay = !kills ? '—' : lethal.offset == null ? 'never alone' : lethal.offset === 0 ? 'same turn' : `+${lethal.offset} turn${lethal.offset === 1 ? '' : 's'}`;
  return (
    <li className={`plan kind-${plan.kind ?? 'clock'}`}>
      <div className="plan-head">
        <span className="plan-rank">#{plan.rank}</span>
        <div>
          <strong className="plan-label"><LineLabel label={plan.label} /></strong>
          {plan.kind && <span className={`plan-kind kind-${plan.kind}`}>{KIND_LABEL[plan.kind]}</span>}
          {lethal && <small className="plan-meta">{lethal.text}</small>}
        </div>
      </div>
      <div className="plan-tiles">
        <Tile label="Line in play" value={inPlay ? `T${inPlay.turn} · ${percent(inPlay.p)}` : `not by T${deployHorizon}`}
          hint={`The first turn the line can be in play, and how often by then (searched up to T${deployHorizon}).`} />
        <Tile label="Delay to kill" value={delay} hint="Turns between the line in play and the opponent dead, unopposed." />
        <Tile label="Opponent dead" value={!dead ? '—' : killed ? `T${killed.turn} · ${percent(killed.p)}` : `not by T${horizon}`}
          hint="The first turn this line alone can have killed, unopposed, and how often by then." />
      </div>
      <PlayDeadBars inPlay={plan.curve} dead={dead} turns={dead ? horizon : plan.curve.length} />
      <p className="plan-legend">
        <span className="swatch is-play" /> top number: line in play by that turn
        {dead && <> · <span className="swatch is-dead" /> <strong>bold</strong>: opponent dead by that turn, if nothing stops the line</>}
        {plan.curve.length < (dead ? horizon : 0) && <> · in play is searched up to T{deployHorizon}</>}
        {' · '}{plan.method === 'exact' ? 'exact odds' : 'Monte Carlo'}
      </p>
      {cuts.length > 0 && <p className="plan-cuts">Cut by {cuts.map(c => <CutChip key={c.card} cut={c} horizon={horizon} />)}</p>}
      <PlanSteps plan={plan} />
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
              {report.plans[side].map(plan => <PlanCard key={plan.id} plan={plan} cuts={cutsOn(report, side, plan.id)} horizon={report.horizon} deployHorizon={report.deployHorizon} />)}
            </ol>
          )}
        </section>
      ))}
    </div>
  );
}
