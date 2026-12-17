import { Fragment } from 'react';
import CardName from './MatchupCardName';
import { shortName, SIDES, synergyPhrase, synergySize, type DetailGroup, type Side } from './matchup-report';

const TITLE: Record<Side, string> = { me: 'Your synergies', opponent: 'Their synergies' };

/** "A, B and C" with each name showing its card on hover. */
function Names({ cards }: { cards: string[] }) {
  return (
    <>
      {cards.map((card, i) => (
        <Fragment key={card}>
          {i > 0 && (i === cards.length - 1 ? ' and ' : ', ')}
          <CardName name={card}>{shortName(card)}</CardName>
        </Fragment>
      ))}
    </>
  );
}

function Synergy({ group }: { group: DetailGroup }) {
  const phrase = synergyPhrase(group);
  const users = new Set(group.to);
  const extra = group.from.filter(c => !users.has(c));
  const both = group.from.filter(c => users.has(c));
  const plural = (n: number, one: string, many: string) => (n === 1 ? one : many);
  return (
    <li className="plan synergy">
      <div className="synergy-head">
        <strong>{phrase.title}</strong>
        <span className="answer-count">{group.from.length} {plural(group.from.length, 'card adds', 'cards add')} · {group.to.length} {plural(group.to.length, 'card uses', 'cards use')} it</span>
      </div>
      <p className="synergy-text">
        <Names cards={group.to} /> {phrase.use}.
        {extra.length > 0 && <> <Names cards={extra} /> {synergyPhrase({ ...group, from: extra }).make}.</>}
        {both.length > 0 && <> <Names cards={both} /> {synergyPhrase({ ...group, from: both }).make} too.</>}
      </p>
      <details className="synergy-raw">
        <summary>How the engine reads it</summary>
        <p>{group.from.map(shortName).join(', ')} → {group.to.map(shortName).join(', ')} <small>({group.relations.join(', ')})</small></p>
      </details>
    </li>
  );
}

/** The effect graph as short statements, per deck: the biggest synergies first, one-to-one links folded away. */
export default function MatchupSynergies({ groups }: { groups: DetailGroup[] }) {
  if (groups.length === 0) return <p className="matchup-empty">No synergy found.</p>;
  return (
    <div className="matchup-plans">
      {SIDES.map(side => {
        const mine = groups.filter(g => g.side === side).sort((a, b) => synergySize(b) - synergySize(a) || a.resource.localeCompare(b.resource));
        // One-to-one links fold away, unless they are all there is.
        const big = mine.some(g => synergySize(g) > 1) ? mine.filter(g => synergySize(g) > 1) : mine;
        const small = mine.filter(g => !big.includes(g));
        return (
          <section key={side} className={`plans-side side-${side}`}>
            <h3>{TITLE[side]} <small>{mine.length}</small></h3>
            {mine.length === 0 ? <p className="matchup-empty">No synergy found.</p> : (
              <>
                <p className="answer-intro">Where cards of this deck feed each other. The biggest come first: the more cards add to a resource and use it, the more the deck leans on it.</p>
                <ol className="plan-list">{big.map(g => <Synergy key={g.resource} group={g} />)}</ol>
                {small.length > 0 && (
                  <details className="answer-raw">
                    <summary>Smaller links, one card on each side ({small.length})</summary>
                    <ol className="plan-list">{small.map(g => <Synergy key={g.resource} group={g} />)}</ol>
                  </details>
                )}
              </>
            )}
          </section>
        );
      })}
    </div>
  );
}
