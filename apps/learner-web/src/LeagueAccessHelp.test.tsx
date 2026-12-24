import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import LeagueAccessHelp from './LeagueAccessHelp';
import * as api from './api';

vi.mock('./api',()=>({loadAccountStatus:vi.fn(),loadLeagueConnection:vi.fn()}));
beforeEach(()=>{
  vi.clearAllMocks();
  vi.mocked(api.loadAccountStatus).mockResolvedValue({configured:true,valid:true,reason:'Agent key accepted'});
  vi.mocked(api.loadLeagueConnection).mockResolvedValue({siteUrl:'https://deepdeckleague.com',apiUrl:'https://deepdeckleague.com/api/v1',environment:'production',reachable:true,releaseProfile:null,capabilities:[],naturalCardSearchEnabled:false,reason:'Server reachable'});
});
afterEach(cleanup);
test('separates server, API key and MCP permissions and links to the actual server',async()=>{
  const connect=vi.fn();
  render(<LeagueAccessHelp onConnect={connect}/>);
  expect(await screen.findByText('Reachable')).toBeVisible();
  expect(screen.getByText('Key accepted')).toBeVisible();
  expect(screen.getByText(/accepted key does not confirm MCP access/)).toBeVisible();
  expect(screen.getByText(/Google or GitHub/)).toBeVisible();
  expect(screen.getByRole('link')).toHaveAttribute('href','https://deepdeckleague.com');
  fireEvent.click(screen.getByRole('button',{name:'Connect League in Settings'}));
  expect(connect).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button',{name:'Check League connection'}));
  await waitFor(()=>expect(api.loadAccountStatus).toHaveBeenCalledTimes(2));
});
test('failed reads show unknown rather than claiming an account was disconnected',async()=>{
  vi.mocked(api.loadAccountStatus).mockRejectedValue(new Error('temporary failure'));
  render(<LeagueAccessHelp/>);
  expect(await screen.findByText('Some connection checks are unavailable')).toBeVisible();
  expect(screen.getByText('Not verified')).toBeVisible();
  expect(screen.queryByText('Sign-in needed')).toBeNull();
});
test('a key saved in Settings refreshes the contextual helper',async()=>{
  vi.mocked(api.loadAccountStatus).mockResolvedValue({configured:false,valid:false,reason:'Add an agent API key.'});
  render(<LeagueAccessHelp/>);
  await screen.findByText('Not configured');
  vi.mocked(api.loadAccountStatus).mockResolvedValue({configured:true,valid:true,reason:'Connected'});
  fireEvent(window,new Event('deepdeck:league-connection-changed'));
  expect(await screen.findByText('Key accepted')).toBeVisible();
  expect(api.loadAccountStatus).toHaveBeenCalledTimes(2);
});
