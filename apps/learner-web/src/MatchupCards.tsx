import CardName from './MatchupCardName';
import { dropText, exchangeText, interactionTags, SIDES, type CardValue, type MatchupReport, type Side, type Slot } from './matchup-report';

function DropBar({ value }: { value: number }) {
  return (
    <span className="drop-cell">
      <span className="drop-track"><span className="drop-fill" style={{ width: `${Math.min(100, value * 400)}%` }} /></span>
      <span>{dropText(value)}</span>
    </span>
  );
}

function CardTable({ rows, horizon }: { rows: CardValue[]; horizon: number }) {
  if (rows.length === 0) return <p className="matchup-empty">None.</p>;
  return (
    <table className="cards-table">
      <thead>
        <tr>
          <th>Card</th>
          <th title="Drop of P(some line by turn 4) if these copies were blanks">Lines T4</th>
          <th title={`Drop of P(some line by turn ${horizon}) if these copies were blanks`}>Lines T{horizon}</th>
          <th title={`Points of the opponent's win chance by turn ${horizon} this card removes, weighted by the odds of having it in time: removal, land denial, attack tax and counters`}>Cuts</th>
          <th>Why</th>
        </tr>
      </thead>
      <tbody>
        {rows.map(row => (
          <tr key={row.card} className={`tone-${row.tone}`}>
            <td><span className="cards-copies">{row.copies}×</span> <CardName name={row.card} /></td>
            <td><DropBar value={row.drop4} /></td>
            <td><DropBar value={row.drop6} /></td>
            <td>
              <DropBar value={row.cutValue} />
              {interactionTags(row).map(tag => <span key={tag} className="cards-tag">{tag}</span>)}
              {row.exchange && <span className="cards-tag" title={`Average exchange vs ${row.exchange.against}`}>{exchangeText(row.exchange)}</span>}
            </td>
            <td className="cards-reason">{row.reason || '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Slots({ slots, horizon }: { slots: Slot[]; horizon: number }) {
  if (slots.length === 0) return null;
  return (
    <>
      <h4 className="cards-subtitle">Interchangeable cards <small>cards that fill the same piece of a line, removed together</small></h4>
      <table className="cards-table">
        <thead><tr><th>Cards</th><th>Lines T4</th><th>Lines T{horizon}</th></tr></thead>
        <tbody>
          {slots.map(slot => (
            <tr key={slot.cards.join('|')}>
              <td>Without {slot.cards.map((c, i) => <span key={c}>{i > 0 && ' and '}<CardName name={c} /></span>)}</td>
              <td><DropBar value={slot.drop4} /></td>
              <td><DropBar value={slot.drop6} /></td>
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
  return (
    <div className="matchup-cards">
      {SIDES.map(side => {
        const rows = report.cards[side];
        return (
          <section key={side} className={`cards-side side-${side}`}>
            <h3>{TITLES[side].good} <small>{rows.filter(r => r.tone === 'good').length}</small></h3>
            <CardTable rows={rows.filter(r => r.tone === 'good')} horizon={h} />
            <h3>{TITLES[side].bad} <small>{rows.filter(r => r.tone === 'bad').length}</small></h3>
            <CardTable rows={rows.filter(r => r.tone === 'bad')} horizon={h} />
            <Slots slots={report.slots[side]} horizon={h} />
            <details>
              <summary>All {rows.length} cards</summary>
              <CardTable rows={rows} horizon={h} />
            </details>
          </section>
        );
      })}
    </div>
  );
}
