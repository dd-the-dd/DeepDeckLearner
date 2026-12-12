import { useState } from 'react';
import { SIDE_LABEL, type CastLayer, type Side } from './matchup-analysis';
import { piecesByTurn, ROUTE_LABEL, routeCards, routeRows, tempoVerdict, turnText } from './matchup-cast';

const SIDES: Side[] = ['me', 'opponent'];

export default function MatchupCastLayer({ layer }: { layer: CastLayer }) {
  const [side, setSide] = useState<Side>('opponent');
  const cards = routeCards(layer, side);
  return (
    <section className="matchup-cast">
      <h3>Routes de lancement et tempo</h3>
      <p>{tempoVerdict(layer.decks.me, layer.decks.opponent)}</p>
      <table className="matchup-cast-decks">
        <thead><tr><th /><th>Victoire au plus tôt</th><th>Mana moyen</th><th>Tempo moyen</th><th>Sorts gratuits</th><th>Plan</th></tr></thead>
        <tbody>
          {SIDES.map(s => {
            const deck = layer.decks[s];
            return deck && (
              <tr key={s}>
                <th>{SIDE_LABEL[s]}</th>
                <td>{turnText(deck.earliestWinTurn)}</td>
                <td>{deck.meanMana}</td>
                <td>{deck.meanTempo}</td>
                <td>{deck.freeSpells}</td>
                <td>{deck.plan.map(p => `${p.card} (T${p.turn})`).join(', ')}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h4>Coupures de route</h4>
      <ol className="matchup-cast-cuts">
        {layer.routeCuts.filter(c => c.weight > 0).map(c => (
          <li key={`${c.side}:${c.card}`}><span className="matchup-side">{SIDE_LABEL[c.side]}</span> {c.text}</li>
        ))}
      </ol>
      <h4>Routes par carte</h4>
      <div role="tablist" className="matchup-cast-tabs">
        {SIDES.map(s => (
          <button key={s} type="button" role="tab" aria-selected={side === s} onClick={() => setSide(s)}>{SIDE_LABEL[s]}</button>
        ))}
      </div>
      {cards.map(card => {
        const threat = layer.keyThreats[`${card.side}:${card.card}`];
        return (
          <details key={card.card} open={Boolean(threat)}>
            <summary>
              <strong>{card.card}</strong> : {turnText(card.turn80)}
              {threat && ` · ${threat.redundancy} route(s) bon marché · main ${threat.zones.hand.value}, cimetière ${threat.zones.graveyard.value}, bibliothèque ${threat.zones.library.value}`}
            </summary>
            <table className="matchup-cast-routes">
              <thead><tr><th>Route</th><th>Lançable à 80 %</th><th>Mana</th><th>Pièces au tour 4</th><th>Tempo</th></tr></thead>
              <tbody>
                {routeRows(card).map(route => (
                  <tr key={route.id} className={route.intended ? 'is-intended' : route.fallback ? 'is-fallback' : ''}>
                    <td>{ROUTE_LABEL[route.routeKind] ?? route.routeKind} · {route.label}{route.intended ? ' (prévue)' : route.fallback ? ' (secours)' : ''}</td>
                    <td>{turnText(route.turn80)}</td>
                    <td>{route.free ? 'gratuit' : route.mana}</td>
                    <td>{piecesByTurn(route)}</td>
                    <td>{route.tempo}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        );
      })}
    </section>
  );
}
