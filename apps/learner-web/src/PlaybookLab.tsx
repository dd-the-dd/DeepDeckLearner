import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import {
  compilePlaybookLab, decidePlaybookLab, inferPlaybookLab, playPlaybookLabGame,
  type DeckSummary, type LabCompile, type LabDecide, type LabGame, type LabInfer, type LabPlaybook, type LabTiming, type LabView,
} from './api';
import AsyncActionButton from './AsyncActionButton';
import DeckPicker from './DeckPicker';
import EmptyState from './EmptyState';
import Notice from './Notice';
import Segmented from './Segmented';
import './playbook-lab.css';

/** The playbook lab: each step of the playbook agent, with the user's own inputs, the real code's
 * answer, its latency measured on the server and a plain-French note on how it leads to the card played. */

const pct = (value: number) => `${(value * 100).toFixed(1)} %`;
const ms = (value: number) => `${value < 10 ? value.toFixed(3) : value.toFixed(1)} ms`;
const pts = (value: number) => (value >= 0 ? '+' : '') + value.toFixed(2);

function Note({ children }: { children: ReactNode }) {
  return <aside className="lab-note"><strong>Comment ça marche</strong>{children}</aside>;
}

function Latency({ value, label = 'Latence' }: { value: number; label?: string }) {
  return <span className="lab-latency" title="Mesurée sur le serveur avec time.perf_counter">{label} : {ms(value)}</span>;
}

function errorText(reason: unknown) {
  return reason instanceof Error ? reason.message : 'La requête a échoué.';
}

const TIMING_LABELS: Record<string, string> = {
  engineRules: 'Moteur : règles des cartes',
  compile: 'Compilation du playbook',
  load: 'Lecture des playbooks (PlaybookLibrary)',
  gameStart: 'Début de partie (identifier mon deck)',
  observe: 'Observations (cartes adverses vues)',
  decision: 'Décision (make_decision)',
};

function Timings({ items }: { items: LabTiming[] }) {
  return <table className="lab-table"><thead><tr><th>Étape</th><th>Détail</th><th className="num">Latence</th></tr></thead><tbody>
    {items.map((item, index) => <tr key={index}>
      <td>{TIMING_LABELS[item.step] ?? item.step}</td>
      <td>{item.step === 'engineRules' ? `${item.deck}${item.mine ? ' (mon deck)' : ''}`
        : item.step === 'compile' ? `${item.opponent ? `contre ${item.opponent}` : 'générique'}${item.reused ? ' · déjà à jour, relu tel quel' : ' · compilé'}`
          : item.step === 'observe' ? `${item.observations} observation(s) rejouée(s)` : ''}</td>
      <td className="num">{ms(item.ms)}</td>
    </tr>)}
  </tbody></table>;
}

const MODE_LABEL: Record<LabView['mode'], string> = { generic: 'Générique seul', blend: 'Mélange générique + matchup', matchup: 'Matchup seul' };

function PlaybookSummary({ book, title, seat }: { book: LabPlaybook; title: string; seat: 'play' | 'draw' }) {
  const lines = book.lines[seat] ?? [];
  const mine = Object.entries(book.roles.mine);
  const theirs = Object.entries(book.roles.theirs);
  const baseline = book.mulliganBaseline[seat]?.value ?? null;
  const model = book.handModel[seat];
  return <details className="lab-book" open={!book.opponent}>
    <summary>{title}</summary>
    <h4>Lignes ({seat === 'play' ? 'sur le play' : 'sur le draw'})</h4>
    {lines.length ? <table className="lab-table"><thead><tr><th>Ligne</th><th className="num">Score</th><th className="num">Exposition</th><th>Pièces (phase · rôle)</th></tr></thead><tbody>
      {lines.map(line => <tr key={line.id}><td>{line.id} · {line.label}</td><td className="num">{line.score.toFixed(3)}</td><td className="num">{pct(line.exposure ?? 0)}</td>
        <td>{line.groups.map((group, index) => <span key={index} className="lab-chip">{group.cards.join(' / ')} <small>{group.phase} · {group.role}</small></span>)}</td></tr>)}
    </tbody></table> : <p className="lab-muted">Aucune ligne trouvée pour ce deck.</p>}
    <h4>Valeur de mes cartes</h4>
    {book.cardValues.length ? <table className="lab-table"><thead><tr><th>Carte</th><th className="num">lineValue</th><th className="num">cutValue</th><th>Lignes</th></tr></thead><tbody>
      {book.cardValues.slice(0, 15).map(row => <tr key={row.name}><td>{row.name}</td><td className="num">{pct(row.lineValue)}</td><td className="num">{pct(row.cutValue)}</td><td>{row.lines.join(', ')}</td></tr>)}
    </tbody></table> : <p className="lab-muted">Aucune carte ne porte de valeur de ligne.</p>}
    <h4>Rôles</h4>
    <p>{mine.length ? mine.map(([name, roles]) => <span key={name} className="lab-chip">{name} <small>{roles.join(', ')}</small></span>) : <span className="lab-muted">Aucun rôle pour mes cartes.</span>}</p>
    {theirs.length > 0 && <p>Leurs cartes : {theirs.map(([name, roles]) => <span key={name} className="lab-chip theirs">{name} <small>{roles.join(', ')}</small></span>)}</p>}
    {book.targets.length > 0 && <>
      <h4>Cibles (leurs cartes à retirer)</h4>
      <table className="lab-table"><thead><tr><th>Carte</th><th className="num">Menace</th><th className="num">Tour de leur ligne</th></tr></thead><tbody>
        {book.targets.slice(0, 12).map(row => <tr key={row.name}><td>{row.name}</td><td className="num">{pct(row.threat)}</td><td className="num">{row.lineTurn ?? '—'}</td></tr>)}
      </tbody></table>
    </>}
    {Object.keys(book.weights).length > 0 && <>
      <h4>Priorités (poids des nœuds du graphe)</h4>
      <p>{Object.entries(book.weights).map(([node, weight]) => <span key={node} className="lab-chip">{node} <small>× {weight.toFixed(2)}</small></span>)}</p>
    </>}
    <h4>Modèle de main et base de mulligan</h4>
    <p>{model ? `${model.lines} ligne(s) suivies sur ${model.cards} cartes différentes.` : 'Pas de modèle de main.'}{' '}
      {baseline ? <>Valeur attendue d'une main après mulligan : {Object.entries(baseline).map(([size, value]) => <span key={size} className="lab-chip">{size} cartes <small>{pct(value)}</small></span>)}</> : null}</p>
  </details>;
}

export default function PlaybookLab({ decks }: { decks: DeckSummary[] }) {
  const [deckId, setDeckId] = useState('');
  const [opponentIds, setOpponentIds] = useState<string[]>([]);
  const [compiled, setCompiled] = useState<LabCompile | null>(null);
  const [compiling, setCompiling] = useState(false);
  const [seat, setSeat] = useState<'play' | 'draw'>('play');
  const [error, setError] = useState<string | null>(null);

  const [cardDraft, setCardDraft] = useState('');
  const [revealed, setRevealed] = useState<string[]>([]);
  const [inferred, setInferred] = useState<LabInfer | null>(null);

  const [gameOpponent, setGameOpponent] = useState('');
  const [seed, setSeed] = useState(1);
  const [game, setGame] = useState<LabGame | null>(null);
  const [playing, setPlaying] = useState(false);
  const [decisionIndex, setDecisionIndex] = useState<number | null>(null);
  const [useRevealed, setUseRevealed] = useState(false);
  const [lives, setLives] = useState<Record<string, number>>({});
  const [removed, setRemoved] = useState<string[]>([]);
  const [decided, setDecided] = useState<LabDecide | null>(null);
  const [deciding, setDeciding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  const deck = decks.find(item => item.id === deckId);
  const names = useMemo(() => Object.fromEntries((compiled?.opponents ?? []).map(o => [o.id, o.name])), [compiled]);
  const poolCards = useMemo(() => [...new Set((compiled?.opponents ?? []).flatMap(o => Object.keys(o.main)))].sort(), [compiled]);

  async function compile() {
    if (!deckId) return;
    setCompiling(true); setError(null);
    try {
      const result = await compilePlaybookLab(deckId, opponentIds, deck?.format ?? 'legacy');
      setCompiled(result); setRevealed([]); setGame(null); setDecided(null); setDecisionIndex(null);
      setGameOpponent(result.opponents[0]?.id ?? '');
      setInferred(await inferPlaybookLab(result.labId, []));
    } catch (reason) { setError(errorText(reason)); } finally { setCompiling(false); }
  }

  async function reveal(next: string[]) {
    if (!compiled) return;
    setRevealed(next); setError(null);
    try { setInferred(await inferPlaybookLab(compiled.labId, next)); } catch (reason) { setError(errorText(reason)); }
  }

  async function play() {
    if (!compiled || !gameOpponent) return;
    setPlaying(true); setError(null); setDecided(null); setDecisionIndex(null);
    try { setGame(await playPlaybookLabGame(compiled.labId, gameOpponent, seed, seat === 'play')); } catch (reason) { setError(errorText(reason)); } finally { setPlaying(false); }
  }

  async function decide(index: number, edits: { life?: Record<string, number>; remove?: string[] } = {}) {
    if (!compiled) return;
    setDeciding(true); setError(null); setDecisionIndex(index);
    try {
      const result = await decidePlaybookLab(compiled.labId, index, useRevealed ? revealed : [], edits);
      setDecided(result); setOpen(result.ranked.find(item => item.selected)?.actionId ?? null);
    } catch (reason) { setError(errorText(reason)); } finally { setDeciding(false); }
  }

  function pickDecision(index: number) {
    setLives({}); setRemoved([]);
    void decide(index);
  }

  const last = inferred?.steps.at(-1);
  const deckName = (id: string) => names[id] ?? id;

  return <div className="playbook-lab">
    <div className="lab-intro">
      <h2>Labo du playbook</h2>
      <p>Le playbook est un petit ensemble de tables calculées <em>avant</em> la partie. En partie, l'agent ne réfléchit pas à nouveau :
        à chaque décision, il devine le deck adverse, choisit quelles tables lire, puis additionne des points pour chaque action légale.
        L'action qui a le plus de points est jouée. Ce labo fait chaque étape avec vos paramètres, sur le vrai code, et mesure sa latence.</p>
      <ol className="lab-pipeline"><li>Compiler le playbook</li><li>Deviner le deck adverse</li><li>Choisir l'action</li></ol>
    </div>
    {error && <Notice tone="error" onDismiss={() => setError(null)}>{error}</Notice>}

    <section className="lab-step" aria-labelledby="lab-step-1">
      <h3 id="lab-step-1">1. Compiler le playbook</h3>
      <div className="lab-inputs">
        <DeckPicker variant="compact" label="Mon deck" decks={decks} value={deckId} onChange={id => { setDeckId(id); setOpponentIds(ids => ids.filter(o => o !== id)); }} placeholder="Mon deck…" />
        <div>
          <DeckPicker variant="compact" label="Ajouter un deck adverse possible" decks={decks} value="" onChange={id => setOpponentIds(ids => ids.includes(id) || ids.length >= 8 ? ids : [...ids, id])}
            disabledReason={item => item.id === deckId ? 'C\'est mon deck' : opponentIds.includes(item.id) ? 'Déjà choisi' : undefined} placeholder="Deck meta…" />
          <p className="lab-chips">{opponentIds.map(id => <span key={id} className="lab-chip">{decks.find(item => item.id === id)?.name ?? id}
            <button type="button" aria-label={`Retirer ${decks.find(item => item.id === id)?.name ?? id}`} onClick={() => setOpponentIds(ids => ids.filter(o => o !== id))}>×</button></span>)}</p>
        </div>
      </div>
      <AsyncActionButton type="button" className="primary" loading={compiling} loadingLabel="Compilation… (la première fois : environ 30 s pour le générique, 1 à 3 min par deck adverse)" disabled={!deckId} onClick={() => void compile()}>Compiler le playbook</AsyncActionButton>
      <Note>
        <p>Un <strong>deck adverse possible</strong> est un deck connu d'avance (un deck meta enregistré ici). Le playbook est compilé une fois contre chacun :
          on obtient un playbook <em>générique</em> (mon deck seul) et un playbook <em>matchup</em> par deck adverse possible. Un adversaire hors de cette liste
          est joué avec le générique.</p>
        <p>Compiler, c'est lire les règles des cartes (moteur), construire le graphe d'effets, chercher mes lignes de victoire (les suites de cartes qui gagnent),
          puis figer le résultat en tables : la valeur de chaque carte pour mes lignes (<code>lineValue</code>), leurs cartes à retirer (<code>targets</code>),
          les poids des nœuds du graphe, les rôles des cartes et le modèle de main du mulligan. Un playbook déjà à jour est relu sans recompiler.</p>
      </Note>
      {compiled && <div className="lab-result">
        <p><Latency value={compiled.totalMs} label="Latence totale" /></p>
        <Timings items={compiled.timings} />
        <Segmented ariaLabel="Place" value={seat} onChange={setSeat} options={[{ value: 'play', label: 'Sur le play' }, { value: 'draw', label: 'Sur le draw' }]} />
        {compiled.generic && <PlaybookSummary book={compiled.generic} title={`Playbook générique · ${compiled.deck.name}`} seat={seat} />}
        {compiled.matchups.map(book => <PlaybookSummary key={book.opponent?.id} book={book} title={`Playbook matchup · contre ${book.opponent?.name}`} seat={seat} />)}
      </div>}
    </section>

    <section className="lab-step" aria-labelledby="lab-step-2">
      <h3 id="lab-step-2">2. Deviner le deck adverse</h3>
      {!compiled ? <EmptyState title="Compilez d'abord">L'étape 1 donne la liste des decks adverses possibles.</EmptyState> : !compiled.opponents.length
        ? <EmptyState title="Aucun deck adverse possible">Sans deck adverse possible, l'agent joue toujours le playbook générique. Ajoutez des decks meta à l'étape 1.</EmptyState>
        : <>
          <form className="lab-inputs" onSubmit={event => { event.preventDefault(); const name = cardDraft.trim(); if (name) { void reveal([...revealed, name]); setCardDraft(''); } }}>
            <label>Carte révélée par l'adversaire
              <input list="lab-pool-cards" value={cardDraft} onChange={event => setCardDraft(event.target.value)} placeholder="Ex. Lightning Bolt (ou une carte hors liste)" />
            </label>
            <datalist id="lab-pool-cards">{poolCards.map(name => <option key={name} value={name} />)}</datalist>
            <button type="submit" disabled={!cardDraft.trim()}>Ajouter</button>
            <button type="button" disabled={!revealed.length} onClick={() => void reveal(revealed.slice(0, -1))}>Retirer la dernière</button>
            <button type="button" disabled={!revealed.length} onClick={() => void reveal([])}>Tout effacer</button>
          </form>
          <Note>
            <p>L'agent tient une probabilité pour chaque deck adverse possible. Les listes presque identiques (similarité de Jaccard ≥ {compiled.constants.familySimilarity} sur les copies du main)
              forment une <strong>famille</strong> ; au départ chaque famille a la même chance. Chaque carte révélée rend plus probables les listes qui la jouent
              (tirage hypergéométrique : plus une liste en a de copies, plus elle explique la carte).</p>
            <p>Une carte <strong>hors liste</strong> n'élimine pas la liste : elle compte {compiled.constants.outsideList} (au lieu de 0), car l'adversaire peut jouer une variante.
              Si plus de {pct(compiled.constants.outsideMax)} des cartes vues sont hors de la famille en tête, l'adversaire est jugé inconnu : retour au générique.</p>
            <p>Le résultat décide quelles tables l'agent lit : le <em>générique</em> tant que rien n'est révélé, un <em>mélange</em> (1 − c) × générique + c × matchup
              quand la famille en tête a la probabilité c, puis le <em>matchup seul</em> dès que c ≥ {compiled.constants.switch}.</p>
          </Note>
          {inferred && <div className="lab-result">
            <p>Familles : {inferred.families.map(family => <span key={family.id} className="lab-chip">{family.decks.map(deckName).join(' + ')}</span>)}</p>
            {inferred.similarity.length > 0 && <table className="lab-table"><thead><tr><th>Liste A</th><th>Liste B</th><th className="num">Jaccard</th></tr></thead><tbody>
              {inferred.similarity.map(row => <tr key={row.a + row.b} className={row.jaccard >= compiled.constants.familySimilarity ? 'lab-hit' : ''}><td>{deckName(row.a)}</td><td>{deckName(row.b)}</td><td className="num">{row.jaccard.toFixed(3)}</td></tr>)}
            </tbody></table>}
            <table className="lab-table lab-posterior"><thead><tr><th>Après la carte</th>{inferred.decks.map(item => <th key={item.id} className="num">{item.name}</th>)}<th>Tables lues</th><th className="num">Latence</th></tr></thead><tbody>
              {inferred.steps.map((step, index) => <tr key={index} className={step.outsideAllLists ? 'lab-outside' : ''}>
                <td>{step.card ?? 'Début (rien de révélé)'}{step.outsideAllLists && <small> · hors de toutes les listes</small>}</td>
                {inferred.decks.map(item => <td key={item.id} className="num">{pct(step.probabilities[item.id] ?? 0)}{step.copiesInList && <small> ({step.copiesInList[item.id] ?? 0} ex.)</small>}</td>)}
                <td>{MODE_LABEL[step.view.mode]}{step.view.mode !== 'generic' && ` · c = ${step.view.confidence.toFixed(2)}`}</td>
                <td className="num">{index ? ms(step.ms) : ms(inferred.setupMs)}</td>
              </tr>)}
            </tbody></table>
            {last && <p className="lab-verdict">Maintenant : <strong>{MODE_LABEL[last.view.mode]}</strong>
              {last.view.mix.length > 0 && <> — {last.view.mix.map(item => `${deckName(item.deck)} ${pct(item.weight)}`).join(', ')}</>}
              {last.topFamily && last.view.mode === 'generic' && last.outsideShare > compiled.constants.outsideMax && <> — {pct(last.outsideShare)} des cartes vues sont hors liste : adversaire inconnu.</>}</p>}
          </div>}
        </>}
    </section>

    <section className="lab-step" aria-labelledby="lab-step-3">
      <h3 id="lab-step-3">3. Choisir l'action</h3>
      {!compiled ? <EmptyState title="Compilez d'abord">Le choix de l'action lit les tables du playbook de l'étape 1.</EmptyState> : <>
        <div className="lab-inputs">
          {compiled.opponents.length > 0 && <label>Adversaire de la partie
            <Segmented ariaLabel="Adversaire de la partie" value={gameOpponent} onChange={setGameOpponent} options={compiled.opponents.map(o => ({ value: o.id, label: o.name }))} />
          </label>}
          <label>Graine (seed)<input type="number" value={seed} min={1} onChange={event => setSeed(Math.max(1, Number(event.target.value) || 1))} /></label>
          <AsyncActionButton type="button" loading={playing} loadingLabel="Partie en cours…" disabled={!gameOpponent} onClick={() => void play()}>Jouer une partie de capture</AsyncActionButton>
        </div>
        <Note>
          <p>Les actions légales viennent du <strong>moteur</strong>, jamais d'une copie simplifiée. Le moteur ne sait pas partir d'une position inventée :
            le labo joue donc une courte partie réelle (mon agent playbook contre l'agent de référence, {seat === 'play' ? 'moi sur le play' : 'moi sur le draw'}, la graine fixe le tirage)
            et garde chaque décision que le moteur m'a posée. Choisissez-en une : elle est rejouée par un agent neuf, sur le vrai code, et chronométrée.</p>
          <p>Vous pouvez ensuite modifier l'état : changer les points de vie, ou retirer une carte (elle emporte ses actions légales). Ajouter une carte est impossible
            sans redemander au moteur ses actions légales.</p>
        </Note>
        {game && <div className="lab-result">
          <p><Latency value={game.gameMs} label="Partie de capture" /> · {game.decisions.length} décisions gardées · fin : {game.stopReason}</p>
          <div className="lab-decisions" role="list" aria-label="Décisions capturées">
            {game.decisions.map(item => <button type="button" role="listitem" key={item.index} className={decisionIndex === item.index ? 'selected' : ''} disabled={item.actions < 2} onClick={() => pickDecision(item.index)}
              title={item.labels.join(' · ')}>
              <strong>T{item.turn} · {item.step}</strong> <small>{item.kind} · {item.actions} action(s){item.myTurn ? '' : ' · tour adverse'}</small>
              <span>{item.hand.join(', ') || 'main vide'}</span>
            </button>)}
          </div>
        </div>}
        {deciding && <p className="lab-muted">Décision en cours…</p>}
        {decided && decisionIndex !== null && <div className="lab-result">
          <div className="lab-chosen">
            <span>Carte choisie</span>
            <strong>{decided.chosen.card ?? decided.chosen.label}</strong>
            <small>{decided.chosen.label}</small>
            <Latency value={decided.decisionMs} label="Latence de la décision" />
          </div>
          <Timings items={decided.timings} />
          <div className="lab-state">
            <h4>État (tour {decided.state.turn} · {decided.state.step} · {decided.state.myTurn ? 'mon tour' : 'tour adverse'} · {decided.state.availableMana} mana disponible)</h4>
            {[decided.state.me, decided.state.opponent].map((side, index) => <div key={side.id ?? index} className="lab-side">
              <label>{index === 0 ? 'Moi' : 'Adversaire'} · vie
                <input type="number" value={lives[side.id] ?? side.life} onChange={event => setLives(current => ({ ...current, [side.id]: Number(event.target.value) }))} />
              </label>
              {(['hand', 'battlefield', 'graveyard'] as const).map(zone => <p key={zone}><small>{zone === 'hand' ? `Main (${side.handSize})` : zone === 'battlefield' ? 'Board' : 'Cimetière'}</small>
                {side[zone].length ? side[zone].map(card => <span key={card.id} className={`lab-chip ${card.tapped ? 'tapped' : ''}`}>{card.name}
                  <button type="button" aria-label={`Retirer ${card.name}`} onClick={() => setRemoved(ids => [...ids, card.id])}>×</button></span>) : <span className="lab-muted"> —</span>}</p>)}
            </div>)}
            <label className="lab-check"><input type="checkbox" checked={useRevealed} onChange={event => setUseRevealed(event.target.checked)} /> Ajouter les cartes révélées de l'étape 2 ({revealed.length})</label>
            {removed.length > 0 && <p className="lab-muted">{removed.length} carte(s) retirée(s) à la prochaine décision.</p>}
            <AsyncActionButton type="button" loading={deciding} loadingLabel="Décision…" onClick={() => void decide(decisionIndex, { life: lives, remove: removed })}>Rejouer la décision avec ces changements</AsyncActionButton>
          </div>
          <Note>
            <p>D'abord l'agent identifie mon deck et rejoue ce qu'il a vu de l'adversaire : c'est l'étape 2 ({decided.view ? MODE_LABEL[decided.view.mode] : 'aucun playbook'}{decided.view?.top ? `, famille en tête ${deckName(decided.view.top)}` : ''}).</p>
            <p>Ensuite le <strong>graphe stratégique</strong> note chaque action légale. Chaque ligne de la décomposition est un nœud du graphe : points bruts × poids = points.
              Le playbook agit de deux façons : il <em>multiplie les poids</em> des nœuds (table <code>weights</code>), et il <em>ajoute ses propres lignes</em>
              (« Playbook : … ») : la valeur de la carte pour mes lignes (<code>cards.lineValue</code>, levier <em>priority</em>), et la progression de la meilleure ligne encore jouable (<code>sequencing</code>).</p>
            {decided.line ? <p>Ligne visée maintenant : <strong>{decided.line.id} · {decided.line.label}</strong> (valeur {decided.line.value.toFixed(3)}, {decided.line.setupDone ? 'mise en place faite' : 'mise en place à faire d\'abord'}) — pièces : {decided.line.pieces.join(', ')}.</p>
              : <p>Aucune ligne visée à cette décision (hors de ma phase principale, ou plus aucune ligne atteignable).</p>}
            <p>L'action au plus haut total est jouée. Le reste du total, au plus 0,001, est un départage stable (hachage), pour ne jamais tirer au hasard entre deux égalités.</p>
          </Note>
          {!decided.playbookFound && <Notice tone="warn">L'agent n'a pas reconnu mon deck dans ses playbooks : il a joué le graphe seul.</Notice>}
          {decided.ranked.length ? <table className="lab-table lab-ranked"><thead><tr><th>#</th><th>Action légale</th><th className="num">Total</th><th className="num">dont playbook</th><th /></tr></thead><tbody>
            {decided.ranked.map((item, index) => <RankedRow key={item.actionId} rank={index + 1} item={item} open={open === item.actionId} onToggle={() => setOpen(open === item.actionId ? null : item.actionId)} />)}
          </tbody></table> : <pre className="lab-pre">{JSON.stringify(decided.explanation, null, 1)}</pre>}
        </div>}
      </>}
    </section>
  </div>;
}

function RankedRow({ rank, item, open, onToggle }: { rank: number; item: LabDecide['ranked'][number]; open: boolean; onToggle: () => void }) {
  const ok = Math.abs(item.contributionSum + item.tieBreak - item.total) < 1e-6;
  return <>
    <tr className={item.selected ? 'lab-selected' : ''}>
      <td>{rank}</td><td>{item.label}{item.selected && <strong> · choisie</strong>}</td>
      <td className="num">{item.total.toFixed(3)}</td><td className="num">{pts(item.playbookPoints)}</td>
      <td><button type="button" aria-expanded={open} onClick={onToggle}>{open ? 'Masquer' : 'Détail'}</button></td>
    </tr>
    {open && <tr className="lab-breakdown"><td /><td colSpan={4}>
      <table className="lab-table"><thead><tr><th>Nœud</th><th>Source</th><th className="num">Brut</th><th className="num">× Poids</th><th className="num">= Points</th><th>Raison</th></tr></thead><tbody>
        {item.contributions.map((part, index) => <tr key={index} className={part.source === 'playbook' ? 'lab-playbook' : ''}>
          <td>{part.label}</td>
          <td>{part.source === 'playbook' ? `Playbook · ${part.table}` : 'Heuristique du graphe'}{part.playbookWeight !== null && part.playbookWeight !== 1 && <small> · poids × {part.playbookWeight.toFixed(2)} (playbook)</small>}</td>
          <td className="num">{part.raw.toFixed(2)}</td><td className="num">{part.weight.toFixed(3)}</td><td className="num">{pts(part.score)}</td><td>{part.reason}</td>
        </tr>)}
        <tr className="lab-sum"><td colSpan={4}>Σ points + départage ({item.tieBreak.toFixed(6)})</td><td className="num">{item.total.toFixed(3)}</td><td>{ok ? '✓ la somme égale le total' : '✗ écart'}</td></tr>
      </tbody></table>
    </td></tr>}
  </>;
}
