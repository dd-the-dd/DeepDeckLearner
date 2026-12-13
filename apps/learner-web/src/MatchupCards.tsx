import CardName from './MatchupCardName';
import { dropText, earlyCutTag, exchangeText, interactionTags, SIDES, type CardValue, type MatchupReport, type Side, type Slot } from './matchup-report';

function DropBar({ value }: { value: number }) {
  return (
    <span className="drop-cell">
      <span className="drop-track"><span className="drop-fill" style={{ width: `${Math.min(100, value * 400)}%` }} /></span>
      <span>{dropText(value)}</span>
    </span>
  );
}

function EarlyHeaders({ turns }: { turns: number[] }) {
  return (
    <>
      {turns.map(turn => (
        <th key={turn} title={`Drop of P(the plan is online by turn ${turn}: a line assembled) if these copies were blanks, on the same shuffles`}>T{turn}</th>
      ))}
    </>
  );
}

function CardTable({ rows, horizon, turns }: { rows: CardValue[]; horizon: number; turns: number[] }) {
  if (rows.length === 0) return <p className="matchup-empty">None.</p>;
  const last = turns.length - 1;
  return (
    <table className="cards-table">
      <thead>
        <tr>
          <th>Card</th>
          <EarlyHeaders turns={turns} />
          <th title={`Points of the opponent's win chance by turn ${horizon} this card removes, weighted by the odds of having it in time: removal, land denial, attack tax, counters, locks; the tag says how much of their plan by turn ${turns[last]} it answers in time`}>Cuts</th>
          <th>Why</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(row => {
          const early = earlyCutTag(row, turns);
          return (
            <tr key={row.card} className={`tone-${row.tone}`}>
              <td>
                <span className="cards-copies">{row.copies}×</span> <CardName name={row.card} />
                {row.turnShift >= 0.05 && <span className="cards-tag" title={`Mean lethal turn without its copies (followed to turn ${horizon})`}>+{row.turnShift} turn{row.turnShift === 1 ? '' : 's'}</span>}
              </td>
              {turns.map((turn, i) => <td key={turn}><DropBar value={row.dropEarly[i] ?? 0} /></td>)}
              <td>
                <DropBar value={row.cutValue} />
                {early && <span className="cards-tag" title="Points of their P(plan online by that turn) it answers in time">{early}</span>}
                {interactionTags(row).map(tag => <span key={tag} className="cards-tag">{tag}</span>)}
                {row.exchange && <span className="cards-tag" title={`Average exchange vs ${row.exchange.against}`}>{exchangeText(row.exchange)}</span>}
              </td>
              <td className="cards-reason">{row.reason || '—'}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Slots({ slots, turns }: { slots: Slot[]; turns: number[] }) {
  if (slots.length === 0) return null;
  return (
    <>
      <h4 className="cards-subtitle">Interchangeable cards <small>cards that fill the same piece of a line, removed together</small></h4>
      <table className="cards-table">
        <thead><tr><th>Cards</th><EarlyHeaders turns={turns} /></tr></thead>
        <tbody>
          {slots.map(slot => (
            <tr key={slot.cards.join('|')}>
              <td>Without {slot.cards.map((c, i) => <span key={c}>{i > 0 && ' and '}<CardName name={c} /></span>)}</td>
              {turns.map((turn, i) => <td key={turn}><DropBar value={slot.dropEarly[i] ?? 0} /></td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

const TITLES: Record<Side, { good: string; bad: string }> = {
  me: { good: 'Your best cards here', bad: 'Your weak cards here' },
  opponent: { good: 'Their cards that hurt you most', bad: 'Their cards that matter least' },
};

export default function MatchupCards({ report }: { report: MatchupReport }) {
  const h = report.horizon;
  const turns = report.earlyTurns ?? [2, 3, 4];
  return (
    <div className="matchup-cards">
      {SIDES.map(side => {
        const rows = report.cards[side];
        return (
          <section key={side} className={`cards-side side-${side}`}>
            <h3>{TITLES[side].good} <small>{rows.filter(r => r.tone === 'good').length}</small></h3>
            <CardTable rows={rows.filter(r => r.tone === 'good')} horizon={h} turns={turns} />
            <h3>{TITLES[side].bad} <small>{rows.filter(r => r.tone === 'bad').length}</small></h3>
            <CardTable rows={rows.filter(r => r.tone === 'bad')} horizon={h} turns={turns} />
            <Slots slots={report.slots[side]} turns={turns} />
            <details>
              <summary>All {rows.length} cards</summary>
              <CardTable rows={rows} horizon={h} turns={turns} />
            </details>
          </section>
        );
      })}
    </div>
  );
}
