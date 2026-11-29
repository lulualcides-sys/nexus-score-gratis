import assert from 'node:assert/strict';
import {momentum, stats, liveGames, prioritize, mergeGame, collect, brDate, MAX_DETAILS} from '../live_worker/worker.mjs';

// momentum: só o que a fonte publica
assert.deepEqual(momentum({content: {matchFacts: {momentum: {main: {data: [{minute: 1, value: 12}, {minute: '2', value: -5}, {minute: 'x', value: 1}]}}}}}).points,
  [{m: 1, v: 12}, {m: 2, v: -5}]);
assert.equal(momentum({content: {momentum: false}}).state, 'not_provided');
assert.equal(momentum({content: {}}).state, 'missing');
assert.equal(momentum({content: {momentum: {main: {data: [{minute: true, value: 3}]}}}}).state, 'no_valid_points');

// stats
const s = stats({content: {stats: {Periods: {All: {stats: [{stats: [{title: 'Shots on target', stats: [4, 1]}, {title: 'Ball possession', stats: ['61%', '39%']}]}]}}}}});
assert.deepEqual(s, {home: {shots_on: 4, possession: 61}, away: {shots_on: 1, possession: 39}});

// lista ao vivo
const list = {leagues: [{primaryId: 9999, matches: [
  {id: 1, status: {started: true, finished: false, liveTime: {short: "67'"}}, home: {score: 1}, away: {score: 0}},
  {id: 2, status: {started: true, finished: true}},
  {id: 3, status: {started: false}}]},
  {primaryId: 47, matches: [{id: 4, status: {started: true, liveTime: {short: "12'"}}, home: {score: 0}, away: {score: 0}}]}]};
const g = liveGames(list);
assert.deepEqual(g.map(x => x.id), ['fotmob-1', 'fotmob-4']);
assert.equal(g[0].minute, 67);
assert.equal(prioritize(g)[0].id, 'fotmob-4', 'Premier League primeiro');

// merge mantém pontos antigos e acrescenta novos
const m = mergeGame({points: [{m: 1, v: 3}], momentum_state: 'observed'}, g[0], {points: [{m: 2, v: 4}], state: 'observed', stats: {home: {}, away: {}}}, 'T');
assert.deepEqual(m.points.map(p => p.m), [1, 2]);
assert.equal(m.stats, null, 'sem scouts novos e sem antigos: null, não inventa');

// collect ponta a ponta com KV falso
const store = new Map();
const env = {LIVE: {get: async (k, t) => store.has(k) ? (t === 'json' ? JSON.parse(store.get(k)) : store.get(k)) : null,
  put: async (k, v) => store.set(k, v)}};
const detail = {content: {matchFacts: {momentum: {main: {data: [{minute: 66, value: 40}]}}}}};
const fetcher = async url => url.includes('matches?date=') ? list : url.includes('matchId=1') ? detail : {content: {momentum: false}};
const doc = await collect(env, Date.parse('2026-11-23T20:00:00Z'), fetcher);
assert.equal(doc.status.live_found, 2);
assert.equal(doc.status.with_pressure, 1);
assert.deepEqual(doc.games['fotmob-1'].points, [{m: 66, v: 40}]);
assert.equal(doc.games['fotmob-4'].momentum_state, 'not_provided');
// jogo que terminou some da lista: mantido marcado, sem novos dados
const later = await collect(env, Date.parse('2026-11-23T20:30:00Z'), async url => url.includes('matches?date=') ? {leagues: []} : {});
assert.equal(later.games['fotmob-1'].phase, 'ended_or_unlisted');
// falha da lista não apaga o que existe
const fail = await collect(env, Date.parse('2026-11-23T20:32:00Z'), async () => { throw new Error('down'); });
assert.ok(fail.games['fotmob-1'] && fail.status.errors.length);
assert.equal(brDate(Date.parse('2026-11-24T02:00:00Z')), '20261123', 'data no fuso de Brasília');
assert.ok(MAX_DETAILS <= 45, 'cabe no limite grátis de subrequests');
console.log('NEXUS live worker: OK');
// sob demanda: dado velho -> busca agora, sem gravar no KV
{
  const {fresh, FRESH_MS} = await import('../live_worker/worker.mjs');
  let puts = 0; const kv = new Map([['live', JSON.stringify({schema:1,status:{updated_at:'2026-11-23T20:00:00Z'},games:{}})]]);
  const env2 = {LIVE: {get: async (k,t)=> t==='json'?JSON.parse(kv.get(k)):kv.get(k), put: async ()=>{puts++;}}};
  const now = Date.parse('2026-11-23T20:05:00Z');
  const res = await fresh(new Request('https://x.workers.dev/live'), env2, null, now, fetcher, null);
  const body = await res.json();
  assert.equal(body.status.live_found, 2, 'buscou o FotMob na hora');
  assert.equal(puts, 0, 'leitura sob demanda não grava no KV');
  // dado recente: não busca
  let calls = 0; kv.set('live', JSON.stringify({schema:1,status:{updated_at:new Date(now-5000).toISOString()},games:{}}));
  await fresh(new Request('https://x.workers.dev/live'), env2, null, now, async()=>{calls++;return {};}, null);
  assert.equal(calls, 0); assert.ok(FRESH_MS <= 30000);
  console.log('NEXUS live sob demanda: OK');
}
// rodízio: com mais jogos ao vivo que MAX_DETAILS, todos são consultados em poucas execuções
{
  const {chooseDetails} = await import('../live_worker/worker.mjs');
  assert.equal(typeof chooseDetails, 'function', 'chooseDetails exportado');
  const N = 90;
  const big = {leagues: [{primaryId: 47, matches: Array.from({length: N}, (_, i) =>
    ({id: 1000 + i, status: {started: true, liveTime: {short: (i % 90 + 1) + "'"}}, home: {score: 0}, away: {score: 0}}))}]};
  const kv = new Map();
  const env3 = {LIVE: {get: async (k, t) => kv.has(k) ? JSON.parse(kv.get(k)) : null, put: async (k, v) => kv.set(k, v)}};
  const asked = [];
  const f3 = async url => { if (url.includes('matches?date=')) return big; asked.push(url.split('matchId=')[1]);
    return {content: {matchFacts: {momentum: {main: {data: [{minute: 10, value: 5}]}}}}}; };
  const t0 = Date.parse('2026-11-29T20:00:00Z');
  const r1 = await collect(env3, t0, f3);
  assert.equal(r1.status.details, MAX_DETAILS);
  const first = new Set(asked.splice(0));
  await collect(env3, t0 + 120e3, f3);
  const second = new Set(asked.splice(0));
  assert.equal([...second].filter(id => first.has(id)).length, 0, '2ª execução consulta jogos ainda não vistos');
  const r3 = await collect(env3, t0 + 240e3, f3);
  const checked = Object.values(r3.games).filter(x => x.detail_checked_at).length;
  assert.equal(checked, N, 'após 3 execuções todos os 90 jogos foram consultados');
  assert.equal(r3.status.with_pressure, N);
  assert.equal(r3.status.rotation_pending, 0, 'nenhum jogo ao vivo ficou sem consulta');
  // sem dados da fonte não vira pressão
  const only = chooseDetails([{id: 'a', league_id: '1', minute: 5}], {}, 5);
  assert.deepEqual(only.map(x => x.id), ['a']);
  console.log('NEXUS live rodízio: OK');
}
// fonte que negou momentum (estável por jogo) espera 10 min antes de nova consulta
{
  const {chooseDetails, NOT_PROVIDED_RECHECK_MS} = await import('../live_worker/worker.mjs');
  const now = Date.parse('2026-11-29T20:10:00Z');
  const at = ms => new Date(now - ms).toISOString();
  const games = [{id: 'neg', league_id: '47', minute: 50}, {id: 'obs', league_id: '9', minute: 50}];
  const prev = {neg: {detail_checked_at: at(4 * 60e3), momentum_state: 'not_provided'},
                obs: {detail_checked_at: at(2 * 60e3), momentum_state: 'observed'}};
  assert.deepEqual(chooseDetails(games, prev, 1).map(g => g.id), ['obs'], 'jogo com curva tem a vaga');
  prev.neg.detail_checked_at = at(NOT_PROVIDED_RECHECK_MS + 3 * 60e3);
  assert.deepEqual(chooseDetails(games, prev, 1).map(g => g.id), ['neg'], 'depois de 10 min volta ao rodízio');
  console.log('NEXUS live sem momentum espera: OK');
}
