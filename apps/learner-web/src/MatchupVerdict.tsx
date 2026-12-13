import type { ReactNode } from 'react';
import { KIND_LABEL, leader, percent, reachText, SIDE_TITLE, SIDES, turnText, type MatchupReport, type Side } from './matchup-report';

function Sparkline({ curve }: { curve: number[] }) {
  return (
    <span className="verdict-spark" role="img" aria-label={curve.map((p, i) => `T${i + 1} ${percent(p)}`).join(', ')}>
      {curve.map((p, i) => <span key={i} style={{ height: `${Math.max(2, p * 100)}%` }} title={`T${i + 1}: ${percent(p)}`} />)}
    </span>
  );
}

type Row = { label: string; hint: string; value: (side: Side) => ReactNode; win: Side | null };

export default function MatchupVerdict({ report }: { report: MatchupReport }) {
  const v = report.verdict;
  const h = report.horizon;
  const reach = (side: Side, key: 'interaction' | 'vulnerability', suffix: string) => {
    const text = reachText(v[side][key]);
    return <><strong>{text.main}</strong> <span className="verdict-line">{suffix} · {text.detail}</span></>;
  };
  const rows: Row[] = [
    {
      label: 'Speed',
      hint: 'First turn the opponent is dead half of the time: their blockers, removal and attack taxes counted, and their locks. The goldfish turn (unopposed) is the upper bound.',
      value: side => (
        <>
          <strong>{turnText(v[side].speed, h)}</strong><Sparkline curve={v[side].lethalCurve} />
          {' '}<span className="verdict-line">goldfish {turnText(v[side].goldfish.speed, h)}</span>
        </>
      ),
      win: leader(v.me.speed, v.opponent.speed, true),
    },
    {
      label: 'Best line', hint: `The line that kills best on its own, unopposed: P(opponent dead by turn ${h}).`,
      value: side => {
        const best = v[side].bestLine;
        return best ? <><strong>{percent(best.p)}</strong> <span className="verdict-line" title={best.text}>{best.label}{best.kind ? ` · ${KIND_LABEL[best.kind]}` : ''}</span></> : '—';
      },
      win: leader(v.me.bestLine?.p ?? null, v.opponent.bestLine?.p ?? null),
    },
    {
      label: 'Consistency', hint: `P(opponent dead by turn ${h}) from a random seven, opposed.`,
      value: side => <strong>{percent(v[side].consistency)}</strong>,
      win: leader(v.me.consistency, v.opponent.consistency),
    },
    {
      label: 'Advantages', hint: 'What puts the deck ahead without winning yet: clocks installed, cards, mana.',
      value: side => v[side].advantages.length === 0 ? '—' : (
        <ul className="verdict-list">{v[side].advantages.slice(0, 4).map((a, i) => <li key={i}>{a.text}</li>)}</ul>
      ),
      win: null,
    },
    {
      label: 'Locked by', hint: "The other deck's locks and free-casting engines against this deck, with this deck's outs.",
      value: side => v[side].locks.length === 0 ? '—' : (
        <ul className="verdict-list">{v[side].locks.map((l, i) => <li key={i}><strong>{percent(l.wins)}</strong> {l.text}</li>)}</ul>
      ),
      win: null,
    },
    {
      label: 'Interaction', hint: `Share of the opponent's win chance by turn ${h} that lies in lines your cards can really cut.`,
      value: side => reach(side, 'interaction', 'of their win chance'),
      win: leader(v.me.interaction.share, v.opponent.interaction.share),
    },
    {
      label: 'Vulnerability', hint: `Share of your win chance by turn ${h} in lines the opponent can cut (lower is better).`,
      value: side => reach(side, 'vulnerability', 'exposed'),
      win: leader(v.me.vulnerability.share, v.opponent.vulnerability.share, true),
    },
  ];
  return (
    <section className="matchup-verdict" aria-label="Verdict">
      <div className="verdict-head">
        <span />
        {SIDES.map(side => (
          <div key={side} className={`verdict-deck side-${side}`}>
            <small>{SIDE_TITLE[side]} · {side === 'me' ? (report.onThePlay ? 'on the play' : 'on the draw') : (report.onThePlay ? 'on the draw' : 'on the play')}</small>
            {report.decks[side].name}
          </div>
        ))}
      </div>
      {rows.map(row => (
        <div key={row.label} className="verdict-row">
          <span className="verdict-label" title={row.hint}>{row.label}</span>
          {SIDES.map(side => <div key={side} className={`verdict-cell side-${side}${row.win === side ? ' is-ahead' : ''}`}>{row.value(side)}</div>)}
        </div>
      ))}
    </section>
  );
}
