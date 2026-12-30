import {expect, test} from 'vitest';
import {viewForLocalSeat} from './local-seat-privacy';
import type {EngineView} from './LocalPixiTable';

const card = (id:string) => ({instanceId:id,definition:{name:`Private ${id}`,oracleText:'private rules'},flags:{knownToViewer:true}});
const fixture = ():EngineView => ({
  sessionId:'hotseat', revision:1,
  state:{turnNumber:3,players:['a','b','c','d'].map(id=>({
    id, hand:[card(`${id}-hand`)], library:[card(`${id}-library`)], sideboard:[card(`${id}-side`)],
  }))},
  decision:{id:'choose-a',playerId:'a',kind:'choice',choice:{candidateCardInstanceIds:['a-library']}},
});

test('every shared-screen seat sees its hand/sideboard but no other private zones or inherited visibility flags',()=>{
  for(const id of ['a','b','c','d']){
    const raw=fixture(), result=viewForLocalSeat(raw,id);
    for(const player of result.state!.players!){
      const text=JSON.stringify(player);
      if(player.id===id){expect(text).toContain(`Private ${id}-hand`);expect(text).toContain(`Private ${id}-side`);}
      else expect(text).not.toContain('Private');
      if(id!=='a'||player.id!=='a') expect(JSON.stringify(player.library)).not.toContain('Private');
    }
    expect(result.decision?.playerId??null).toBe(id==='a'?'a':null);
    expect(JSON.stringify(raw)).toContain('Private d-hand');
  }
});

test('only this viewer’s explicit known cards, current choices and public reveals bypass concealment',()=>{
  const raw=fixture();
  raw.state!.ruleModifiers=[
    {kind:'knownHandCards',viewerId:'a',cardInstanceIds:['b-hand']},
    {kind:'knownHandCards',viewerId:'b',cardInstanceIds:['c-hand']},
    {kind:'observedCardsNote',viewerId:'b',text:'private opponent note'},
    {kind:'revealedHand',playerId:'d',expiresAfterTurn:3},
  ];
  const result=viewForLocalSeat(raw,'a');
  expect(JSON.stringify(result.state!.players![1].hand)).toContain('Private b-hand');
  expect(JSON.stringify(result.state!.players![2].hand)).not.toContain('Private');
  expect(JSON.stringify(result.state!.players![3].hand)).toContain('Private d-hand');
  expect(JSON.stringify(result.state!.ruleModifiers)).not.toContain('private opponent note');
  raw.state!.turnNumber=4;
  expect(JSON.stringify(viewForLocalSeat(raw,'a').state!.players![3].hand)).not.toContain('Private');
});

test('a library shows its top card to its player, or to everyone when it is revealed, and no other card',()=>{
  const raw=fixture();
  const seat=raw.state!.players![1];
  seat.library=[card('b-under'),card('b-top')];
  const seen=(viewer:string)=>JSON.stringify(viewForLocalSeat(raw,viewer).state!.players![1].library);
  expect(seen('b')).not.toContain('Private');
  raw.libraryTops={b:'owner'};
  expect(seen('b')).toContain('Private b-top');
  expect(seen('b')).not.toContain('Private b-under');
  expect(seen('a')).not.toContain('Private');
  raw.libraryTops={b:'everyone'};
  expect(seen('a')).toContain('Private b-top');
  expect(seen('a')).not.toContain('Private b-under');
  raw.libraryTops=undefined;
  raw.state!.ruleModifiers=[{kind:'knownLibraryCards',viewerId:'a',playerId:'b',cardInstanceIds:['b-under']}];
  expect(seen('a')).toContain('Private b-under');
  expect(seen('b')).not.toContain('Private');
});

test('a search grant shows this viewer the searched zone, and nobody else',()=>{
  const raw=fixture();
  raw.state!.ruleModifiers=[
    {kind:'cardVisibility',viewerId:'a',playerId:'b',zone:'hand',cardInstanceIds:['b-hand'],duration:{kind:'whileResolving'}},
    {kind:'cardVisibility',viewerId:'a',playerId:'b',zone:'library',cardInstanceIds:['b-library'],duration:{kind:'whileResolving'}},
  ];
  const searcher=viewForLocalSeat(raw,'a');
  expect(JSON.stringify(searcher.state!.players![1].hand)).toContain('Private b-hand');
  expect(JSON.stringify(searcher.state!.players![1].library)).toContain('Private b-library');
  const other=viewForLocalSeat(raw,'c');
  expect(JSON.stringify(other.state!.players![1])).not.toContain('Private');
  expect(JSON.stringify(other.state!.ruleModifiers)).not.toContain('cardVisibility');
});

test('a seat that controls another answers for it and sees its hand, not its sideboard',()=>{
  const raw=fixture();
  raw.decision={...raw.decision!,playerId:'b',decidedByPlayerId:'a'};
  raw.state!.ruleModifiers=[
    {kind:'playerControl',controllerId:'a',playerId:'b',window:'nextTurn',pending:false,createdAt:1},
    {kind:'cardVisibility',viewerId:'b',playerId:'b',zone:'library',cardInstanceIds:['b-library']},
  ];
  const controller=viewForLocalSeat(raw,'a');
  expect(controller.decision?.id).toBe('choose-a');
  expect(JSON.stringify(controller.state!.players![1].hand)).toContain('Private b-hand');
  expect(JSON.stringify(controller.state!.players![1].library)).toContain('Private b-library');
  expect(JSON.stringify(controller.state!.players![1].sideboard)).not.toContain('Private');
  const controlled=viewForLocalSeat(raw,'b');
  expect(controlled.decision).toBeNull();
  expect(JSON.stringify(controlled.state!.players![1].hand)).toContain('Private b-hand');
  expect(JSON.stringify(controlled.state!.players![0].hand)).not.toContain('Private');
  expect(JSON.stringify(viewForLocalSeat(raw,'c').state!.players![1].hand)).not.toContain('Private');
});

test('the cast costs of a pending decision reach only the seat that decides',()=>{
  const raw={...fixture(),castCosts:{'cast:a-hand':'{1}{R}'}};
  expect(viewForLocalSeat(raw,'a').castCosts).toEqual({'cast:a-hand':'{1}{R}'});
  expect(viewForLocalSeat(raw,'b').castCosts).toBeUndefined();
});

test('the target prompts of a pending decision reach only the seat that decides',()=>{
  const raw={...fixture(),targetPrompts:{'cast:a-hand':{enchantTarget:'Enchant: choose a creature'}}};
  expect(viewForLocalSeat(raw,'a').targetPrompts).toEqual({'cast:a-hand':{enchantTarget:'Enchant: choose a creature'}});
  expect(viewForLocalSeat(raw,'b').targetPrompts).toBeUndefined();
});
