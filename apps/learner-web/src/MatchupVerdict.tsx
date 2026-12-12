import type { ReactNode } from 'react';
import { leader, percent, reachText, SIDE_TITLE, SIDES, turnText, type MatchupReport, type Side } from './matchup-report';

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
      label: 'Speed', hint: 'First turn with a better than even chance of having some winning line online.',
      value: side => <><strong>{turnText(v[side].speed, h)}</strong><Sparkline curve={v[side].anyCurve} /></>,
      win: leader(v.me.speed, v.opponent.speed, true),
    },
    {
      label: 'Best line', hint: `The single most likely line, with its odds by turn ${h}.`,
      value: side => {
        const best = v[side].bestLine;
        return best ? <><strong>{percent(best.p6)}</strong> <span className="verdict-line">{best.label}</span></> : '—';
      },
      win: leader(v.me.bestLine?.p6 ?? null, v.opponent.bestLine?.p6 ?? null),
    },
    {
      label: 'Consistency', hint: `P(at least one line by turn ${h}) from a random seven.`,
      value: side => <strong>{percent(v[side].consistency)}</strong>,
      win: leader(v.me.consistency, v.opponent.consistency),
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
