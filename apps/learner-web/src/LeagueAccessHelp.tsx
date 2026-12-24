import { useEffect, useRef, useState } from 'react';
import { loadLeagueConnection, loadAccountStatus, type LeagueConnection, type AccountStatus } from './api';

// Account, matchmaking and MCP grants are separate permissions; never infer one from another.
export default function LeagueAccessHelp({onConnect}: {onConnect?:()=>void}) {
  const [agent,setAgent] = useState<AccountStatus|null>(null);
  const [server,setServer] = useState<LeagueConnection|null>(null);
  const [checking,setChecking] = useState(true);
  const [failed,setFailed] = useState(false);
  const request = useRef(0);
  async function check() {
    const current = ++request.current;
    setChecking(true); setFailed(false);
    const results=await Promise.allSettled([loadAccountStatus(),loadLeagueConnection()]);
    if (request.current!==current) return;
    if(results[0].status==='fulfilled')setAgent(results[0].value); else setAgent(null);
    if(results[1].status==='fulfilled')setServer(results[1].value); else setServer(null);
    setFailed(results.some(result=>result.status==='rejected')); setChecking(false);
  }
  useEffect(()=>{
    const refresh=()=>{void check();};
    refresh();
    window.addEventListener('focus',refresh);
    window.addEventListener('deepdeck:league-connection-changed',refresh);
    return()=>{++request.current;window.removeEventListener('focus',refresh);window.removeEventListener('deepdeck:league-connection-changed',refresh);};
  },[]);
  return <div className="league-access-help" aria-live="polite">
    <strong>{checking?'Checking League connection…':failed?'Some connection checks are unavailable':'League connection status'}</strong>
    <dl>
      <div><dt>Server</dt><dd>{checking?'Checking…':server?.reachable?'Reachable':server?'Unavailable':'Not verified'}</dd></div>
      <div><dt>League API key · decks and matchmaking</dt><dd>{checking?'Checking…':agent?.valid?'Key accepted':agent?.configured?'Needs attention':agent?'Not configured':'Not verified'}</dd></div>
    </dl>
    {!checking && server && !server.reachable && <p>{server.reason}</p>}
    {!checking && agent?.configured && !agent.valid && <p>{agent.reason}</p>}
    <p>Connect with your League API key in Settings; it synchronizes your decks and runs your agents, with no email or password, even if you sign in to the site with Google or GitHub. An accepted key does not confirm MCP access: test MCP separately to check the server’s permissions.</p>
    <div className="league-access-actions"><a href={server?.siteUrl || 'https://deepdeckleague.com'} target="_blank" rel="noreferrer">Open DeepDeck League ↗</a>{onConnect&&<button type="button" onClick={onConnect}>Connect League in Settings</button>}<button type="button" disabled={checking} onClick={()=>void check()}>{checking?'Checking…':'Check League connection'}</button></div>
  </div>;
}
