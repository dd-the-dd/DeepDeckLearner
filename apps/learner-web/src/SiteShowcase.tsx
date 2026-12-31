import { useCallback, useEffect, useState, type ReactNode } from 'react';
import AsyncActionButton from './AsyncActionButton';
import { loadSiteShowcase, sendMatchToSite, type CompetitionEntrant, type CompetitionMatch, type CompetitionOverview, type SiteShowcase } from './api';

/**
 * "Send to the site" under each finished match of an elimination bracket, for the people who
 * administer the site. A match arrives there as a draft: publishing it is a click on the site.
 * Everybody else sees nothing.
 */
export function useSiteShowcase(overview: CompetitionOverview | null, people: Map<string, CompetitionEntrant>): ((match: CompetitionMatch) => ReactNode) | undefined {
  const [site, setSite] = useState<SiteShowcase | null>(null);
  const [sending, setSending] = useState('');
  const [failed, setFailed] = useState<{ match: string; message: string } | null>(null);
  const id = overview?.id;
  // Asked once per visit, and only for a tournament that could be shown.
  const wanted = overview?.type === 'single' && overview.format !== 'commander' && !overview.hasHumans && overview.encounters > 0;
  const read = useCallback(async () => { if (id) setSite(await loadSiteShowcase(id)); }, [id]);
  useEffect(() => { if (wanted) read().catch(() => setSite(null)); }, [wanted, read]);
  if (!id || !site?.available) return undefined;

  async function send(match: CompetitionMatch) {
    const seats = match.players.map(player => people.get(player ?? ''));
    setSending(match.id); setFailed(null);
    try {
      const { siteReplayView } = await import('./site-replay');
      const view = await siteReplayView(seats[0]?.agent_id ?? '', match.replayId!, seats.flatMap(seat => seat?.deck_id ?? []));
      const answer = await sendMatchToSite(id!, match.id, view);
      setSite(current => current && { ...current, url: answer.url, matches: { ...current.matches, [match.id]: { state: 'draft', sentAt: new Date().toISOString() } } });
    } catch (reason) {
      setFailed({ match: match.id, message: reason instanceof Error ? reason.message : 'The match could not be sent.' });
    } finally { setSending(''); }
  }

  return match => {
    if (match.status !== 'done' || !match.replayId || !match.winner) return null;
    if (site.reason) return <small className="site-draft" title={site.reason}>Not for the site: {site.reason}</small>;
    const sent = site.matches?.[match.id];
    return <div className="site-draft">
      {sent && <span title={`Sent ${new Date(sent.sentAt).toLocaleString()}`}>{sent.state === 'public' ? 'Public on the site' : 'Draft on the site'}{site.url && <> · <a href={site.url} target="_blank" rel="noreferrer">open</a></>}</span>}
      {sent?.state !== 'public' && <AsyncActionButton type="button" className="secondary" loading={sending === match.id} loadingLabel="Sending…" disabled={!!sending} title="It arrives as a draft: nobody sees it before you publish it on the site" onClick={() => void send(match)}>{sent ? 'Send again' : 'Send to the site'}</AsyncActionButton>}
      {failed?.match === match.id && <p role="alert">{failed.message}</p>}
    </div>;
  };
}
