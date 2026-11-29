#!/usr/bin/env python3
"""Enriquecimento progressivo de scouts/eventos FotMob para os 3 dias visíveis.

Consultas HTTP de partidas reais, limite por execução, armazenamento de origem.
Não calcula odds nem inventa finalizações em jogos sem scouts.
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from urllib.parse import urlencode
from coletar import league_coverage, DAY, HISTORY, NOW, read, write, fetch, stats, momentum, fotmob_events, fotmob_lineups, fotmob_match_stars, merge_verified_events, merge
from scout_snapshots import append_snapshot
from live_momentum import momentum_diagnostic

LIMIT = 42
RETRY_HOURS = 12
STATUS = HISTORY/'details_backfill_status.json'
TRIED = HISTORY/'details_backfill_attempts.json'
MAX_SECONDS = 85

PRESSURE_SLOTS = 14  # vagas reservadas por execução para completar curvas pós-jogo

PARTIAL_MAX = 28  # curvas parciais por execução (fonte já confirmou momentum)

def pick_choices(choices, gap_keys, limit, partial_keys=(), covered_keys=()):
    """Ordem por prioridade, com vagas garantidas para completar curvas.

    1) Curvas parciais (fonte já publicou momentum do jogo): todas, até
       PARTIAL_MAX, da mais antiga para a mais nova (nenhuma fica presa).
    2) Curvas vazias completam a reserva PRESSURE_SLOTS, ligas com momentum
       comprovado primeiro.
    3) O restante segue a prioridade normal (gols faltando, scouts...)."""
    ordered=sorted(choices,key=lambda t:t[0])
    partial=set(partial_keys)
    covered=set(covered_keys)
    partials=sorted((c for c in ordered if c[2] in gap_keys and c[2] in partial),
                    key=lambda c:-c[0][2])[:min(PARTIAL_MAX,limit)]
    empties=sorted((c for c in ordered if c[2] in gap_keys and c[2] not in partial),
                   key=lambda c:(c[2] not in covered,c[0]))[:max(0,PRESSURE_SLOTS-len(partials))]
    reserved=partials+empties
    taken={c[2] for c in reserved}
    rest=[c for c in ordered if c[2] not in taken][:max(0,limit-len(reserved))]
    return sorted(reserved+rest,key=lambda t:t[0])

FULL_CURVE = 85  # FotMob publica 1 ponto/minuto (90 no jogo encerrado)

def dedupe(choices):
    """Uma entrada por jogo (a de maior prioridade), mesmo presente em 2 dias."""
    best={}
    for c in sorted(choices,key=lambda t:t[0]):best.setdefault(c[2],c)
    return list(best.values())

def pressure_gap(row, coverage=None):
    """Jogo encerrado com curva vazia/parcial e fonte que não negou momentum.

    Curva vazia em liga onde a fonte só negou momentum no período (estável por
    liga, medido em 29/11) não é lacuna: o jogo segue no rodízio normal."""
    if (row.get('fixture') or {}).get('phase')!='finished':return False
    if (row.get('momentum_diagnostic') or {}).get('state')=='not_provided':return False
    points=(row.get('thermometer') or {}).get('points') or []
    league=str((row.get('fixture') or {}).get('league') or '')
    if not points and (coverage or {}).get(league)=='uncovered':return False
    return len(points)<FULL_CURVE

def fill_pressure(row, packet):
    """Completa a curva com o que a fonte publica; mantém pontos antigos; nunca inventa."""
    diag=momentum_diagnostic(packet)
    old=(row.get('thermometer') or {}).get('points') or []
    merged=merge(old,diag['points'])
    row['thermometer']={'points':merged}
    row['momentum_diagnostic']={'state':diag['state'],'source_path':diag['source_path'],
                                'checked_at':NOW.isoformat()}
    return len(merged)-len(old)

MATCH_SECONDS = 2*3600  # tentativa antes disso = feita com o jogo ainda em andamento

def retry_wait_hours(row, last_attempt, missing_goals, coverage=None):
    """Intervalo até reconsultar. Curva pós-jogo incompleta não espera 12 h:
    se a última tentativa foi durante o jogo, a curva final ainda não existia."""
    if pressure_gap(row,coverage):
        kickoff=safe_ts((row.get('fixture') or {}).get('start_timestamp'))
        if kickoff and last_attempt<kickoff+MATCH_SECONDS:return 0
        return 3
    return 3 if missing_goals else RETRY_HOURS

def safe_ts(value):
    try:return float(value) if value is not None and not isinstance(value,bool) else 0
    except (TypeError,ValueError):return 0

def updated_stats(existing, verified):
    target={side:{**(existing.get(side) or {})} for side in ('home','away')}
    gained=0
    for side in ('home','away'):
        for name,value in (verified.get(side) or {}).items():
            if target[side].get(name) is None:
                target[side][name]=value
                gained+=1
    return target,gained

def apply_packet(row, packet, info):
    """Aplica um matchDetails verificado a uma cópia do jogo no histórico."""
    edition_round=str((packet.get('general') or {}).get('matchRound') or '').strip()
    if edition_round and not (row.get('fixture') or {}).get('round'):
        row.setdefault('fixture',{})['round']=edition_round[:35]
    extracted=stats(packet)
    if (row.get('fixture') or {}).get('phase')=='live':
        row['scout_snapshots']=append_snapshot(row.get('scout_snapshots'),
            extracted,(row.get('fixture') or {}).get('minute'),NOW.isoformat(),'FotMob')
    row['stats'],num=updated_stats(row.get('stats') or {},extracted)
    if num:
        row['stats_updated_at']=NOW.isoformat()
        row['stats_source']='FotMob'
    info['scout_fields_added']+=num
    if row['stats']['home'] or row['stats']['away']:info['matches_with_stats']+=1
    new_events=fotmob_events(packet)
    before=row.get('events') or []
    row['events']=merge_verified_events(before,new_events)
    info['events_added']+=max(0,len(row['events'])-len(before))
    stars=fotmob_match_stars(packet)
    if stars:row['match_stars']={**(row.get('match_stars') or {}),**stars}
    lineups=fotmob_lineups(packet)
    if lineups:
        old=row.get('lineups') or {}
        row['lineups']={**old,**lineups}
        info['lineups_added']+=len(lineups)
    if pressure_gap(row) or not (row.get('thermometer') or {}).get('points'):
        info['pressure_points_added']+=fill_pressure(row,packet)
    row.setdefault('sources',[])
    if 'FotMob' not in row['sources']:row['sources'].append('FotMob')

def run():
    today=date.fromisoformat(DAY)
    days=[(today-timedelta(days=i)).isoformat() for i in range(3)]
    docs={d:read(HISTORY/(d+'.json')) for d in days}
    attempts=read(TRIED).get('matches') or {}
    coverage=league_coverage({d+':'+k:r for d,doc in docs.items()
                              for k,r in (doc.get('matches') or {}).items()})
    covered_keys=set()
    current=NOW.timestamp()
    choices=[]
    gap_keys=set()
    partial_keys=set()
    for d,doc in docs.items():
        for key,row in (doc.get('matches') or {}).items():
            if not re.fullmatch(r'fotmob-\d{1,14}',key):continue
            f=row.get('fixture') or {}
            if f.get('phase') not in ('finished','live'):continue
            last=float(attempts.get(key) or 0)
            goals=sum(1 for e in row.get('events') or [] if e.get('type')=='goal')
            score=re.fullmatch(r'(\d+)\s*[-–:]\s*(\d+)',str(f.get('score') or ''))
            missing_goals=bool(score) and int(score[1])+int(score[2])>goals
            if current-last<retry_wait_hours(row,last,missing_goals,coverage)*3600:continue
            s=row.get('stats') or {}
            n=len(s.get('home') or {})+len(s.get('away') or {})
            incidents=len(row.get('events') or [])
            lineup_count=len(row.get('lineups') or {})
            points=len((row.get('thermometer') or {}).get('points') or [])
            gap=pressure_gap(row,coverage)
            if gap:gap_keys.add(key)
            if gap and (row.get('thermometer') or {}).get('points'):partial_keys.add(key)
            if gap and coverage.get(str(f.get('league') or ''))=='covered':covered_keys.add(key)
            if n>=7 and incidents>=3 and lineup_count>=2 and not missing_goals and row.get('match_stars') and not gap:continue
            priority=(0 if missing_goals else 1 if gap or (points and (n<5 or incidents<3)) else 2 if n<3 else 3,
                      0 if f.get('phase')=='live' else 1,
                      -int(f.get('start_timestamp') or 0))
            choices.append((priority,d,key))
    choices=pick_choices(dedupe(choices),gap_keys,LIMIT,partial_keys,covered_keys)
    info={'updated_at':NOW.isoformat(),'days':days,'eligible':len(choices),
          'requests':0,'scout_fields_added':0,'matches_with_stats':0,'events_added':0,
          'lineups_added':0,'pressure_points_added':0,'missing_goal_priority':sum(p[0][0]==0 for p in choices),'pressure_gap_selected':sum(p[2] in gap_keys for p in choices),'partial_curves_selected':sum(p[2] in partial_keys for p in choices),'partial_curves_pending':len(partial_keys),'empty_gaps_pending':len(gap_keys-partial_keys),
          'errors':[]}
    begun=time.monotonic()
    def read_match(day,key):
        mid=key.split('-',1)[1]
        url='https://www.fotmob.com/api/data/matchDetails?'+urlencode({'matchId':mid})
        return fetch(url,timeout=8)
    # Jogo noturno pode existir em dois arquivos de dia: uma consulta, todas as cópias.
    copies={}
    for d,doc in docs.items():
        for key in (doc.get('matches') or {}):copies.setdefault(key,[]).append(d)
    with ThreadPoolExecutor(max_workers=9) as pool:
        futures={pool.submit(read_match,d,key):(d,key) for _,d,key in choices}
        for fut in as_completed(futures):
            d,key=futures[fut]
            attempts[key]=current
            info['requests']+=1
            try:
                packet=fut.result()
                if time.monotonic()-begun>MAX_SECONDS:break
                for day in copies.get(key) or [d]:
                    copy=docs[day]['matches'][key]
                    # Cópia extra só se encerrada (evita snapshot ao vivo com minuto velho).
                    if day==d or (copy.get('fixture') or {}).get('phase')=='finished':
                        apply_packet(copy,packet,info)
            except Exception as exc:
                if len(info['errors'])<12:
                    info['errors'].append(key+': '+str(exc)[:115])
    for d,doc in docs.items():
        if doc:write(HISTORY/(d+'.json'),doc)
    # Housekeep attempts to visible days only (avoid infinite growth).
    visible=set(key for doc in docs.values() for key in (doc.get('matches') or {}))
    write(TRIED,{'updated_at':NOW.isoformat(),'matches':
                  {k:v for k,v in attempts.items() if k in visible}})
    write(STATUS,info)
    print(json.dumps(info,ensure_ascii=False))
if __name__=='__main__':run()
