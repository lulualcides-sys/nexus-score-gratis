#!/usr/bin/env python3
"""Fallback ESPN 1X2 para jogos FotMob. Só grava preços publicados antes do apito.

A lista FotMob e a agenda ESPN precisam corresponder EXATAMENTE por ambos
os clubes (normalização de FC/SC) e pelo horário (tolerância de 10 min).
Não usa probabilidade do modelo, spread ou odds históricas como cotação.
"""
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlencode

from odds_capture import get as espn_get
from pregame_refresh_quotes import append_quote, append_trio, threeway_offers
from major_league_scope import catalog_rank

# As partidas salvas por ESPN usam siglas como bra.1, ita.1, eng.1.
# Uma conversão somente por nome descartava todas essas partidas antes da consulta.
ESPN_CODES=frozenset(('bra.1','bra.2','arg.1','eng.1','eng.2','esp.1',
  'ger.1','fra.1','ita.1','usa.1','usa.usl.1','col.1',
  'uefa.champions','uefa.europa','conmebol.libertadores','conmebol.sudamericana'))
LEAGUE_NAMES = (
    ('usl championship', 'usa.usl.1'),
    ('major league soccer', 'usa.1'),
    ('mls', 'usa.1'),
    ('premier league', 'eng.1'),
    ('english championship', 'eng.2'),
    ('efl championship', 'eng.2'),
    ('la liga', 'esp.1'),
    ('laliga', 'esp.1'),
    ('bundesliga', 'ger.1'),
    ('ligue 1', 'fra.1'),
    ('serie a brazil', 'bra.1'),
    ('brasileirao serie a', 'bra.1'),
    ('brasileirão série a', 'bra.1'),
    ('brasileirao serie b', 'bra.2'),
    ('brasileirão série b', 'bra.2'),
    ('argentina primera', 'arg.1'),
    ('copa libertadores', 'conmebol.libertadores'),
    ('uefa champions', 'uefa.champions'),
    ('champions league', 'uefa.champions'),
    ('colombia primera', 'col.1'),
    ('colombian primera', 'col.1'),
    ('serie a italy', 'ita.1'),
    ('serie a', 'ita.1'),
)

# ID canônico FotMob (primaryId) -> código ESPN. O nome é ambíguo: "Série A"
# do FotMob é o Brasileirão e "Premier League" existe em vários países.
FOTMOB_TO_ESPN={
    '268':'bra.1','8814':'bra.2','9067':'bra.copa_do_brazil',
    '45':'conmebol.libertadores','299':'conmebol.sudamericana',
    '42':'uefa.champions','73':'uefa.europa','10216':'uefa.europa.conf',
    '47':'eng.1','48':'eng.2','108':'eng.3','109':'eng.4','132':'eng.fa',
    '87':'esp.1','140':'esp.2','138':'esp.copa_del_rey',
    '55':'ita.1','86':'ita.2','54':'ger.1','146':'ger.2','53':'fra.1','110':'fra.2',
    '61':'por.1','57':'ned.1','111':'ned.2','71':'tur.1','40':'bel.1','64':'sco.1',
    '38':'aut.1','69':'sui.1','46':'den.1','59':'nor.1','67':'swe.1','135':'gre.1',
    '130':'usa.1','8972':'usa.usl.1','230':'mex.1','112':'arg.1','274':'col.1',
    '273':'chi.1','161':'uru.1','246':'ecu.1','131':'per.1','536':'ksa.1',
    '223':'jpn.1','114':'fifa.friendly','77':'fifa.world',
}


def fixture_espn_code(fixture):
    """Código ESPN da partida: ID FotMob verificado decide; sem ID, pelo nome."""
    fixture=fixture or {}
    lid=str(fixture.get('league_id') or '').strip()
    if lid and fixture.get('league_id_verified') is True:
        return FOTMOB_TO_ESPN.get(lid)
    return league_code(fixture.get('league'))


def plain(value):
    value = unicodedata.normalize('NFKD', str(value or ''))
    return ''.join(x for x in value if not unicodedata.combining(x)).lower()

def normalized_team(name):
    words=re.findall(r'[a-z0-9]+',plain(name))
    generic={'fc','sc','cf','ac','afc','club','clube','football','soccer','the'}
    return ' '.join(w for w in words if w not in generic)

def league_code(name):
    s=plain(name).strip().replace('-',' ')
    raw=str(name or '').strip().lower()
    if raw in FOTMOB_TO_ESPN.values():return raw
    if s in ESPN_CODES:return s
    for needle,code in LEAGUE_NAMES:
        if needle in s:return code
    return None

def parse_ts(value):
    try:
        dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return int(dt.timestamp()) if dt.tzinfo else None
    except (TypeError,ValueError,OverflowError):
        return None

def linked_event(fixture, events):
    """Correspondência inequívoca: mandante, visitante, kickoff <= 600 s."""
    if not isinstance(fixture,dict) or not isinstance(events,list):return None
    home=normalized_team(fixture.get('home'))
    away=normalized_team(fixture.get('away'))
    try: ts=int(fixture.get('start_timestamp') or 0)
    except (ValueError,TypeError):return None
    if not home or not away or ts<=0:return None
    found=[]
    for event in events:
        if not isinstance(event,dict) or not str(event.get('id') or '').isdigit():continue
        start=parse_ts(event.get('date'))
        if start is None or abs(start-ts)>600:continue
        competitions=event.get('competitions') or []
        comp=competitions[0] if competitions and isinstance(competitions[0],dict) else {}
        competitors=comp.get('competitors') or []
        h=next((x.get('team') or {} for x in competitors
                if isinstance(x,dict) and x.get('homeAway')=='home'),{})
        a=next((x.get('team') or {} for x in competitors
                if isinstance(x,dict) and x.get('homeAway')=='away'),{})
        def name(item):
            return normalized_team(item.get('displayName') or item.get('name') or '')
        if name(h)==home and name(a)==away:
            found.append(event)
    return found[0] if len(found)==1 else None

def scoreboard_offers(event):
    comps=event.get('competitions') or []
    c=comps[0] if comps and isinstance(comps[0],dict) else {}
    offers=c.get('odds') or []
    if isinstance(offers,dict):offers=[offers]
    return offers if isinstance(offers,list) else []

def collect_odds(docs,candidates,now_ts,fetcher=espn_get):
    """Atualiza odds_quotes em memória; o chamador mantém persistência."""
    status={'matched':0,'boards_checked':0,'summaries_checked':0,
            'quotes_added':0,'candidate_games':0,'mapped_games':0,
            'leagues_unmapped':[], 'errors':[]}
    groups={}
    for day,key,delta in candidates:
        if delta<=0:continue
        row=(docs.get(day,{}).get('matches') or {}).get(key) or {}
        fixture=row.get('fixture') or {}
        if fixture.get('phase')!='scheduled':continue
        try:
            if int(fixture.get('start_timestamp') or 0)<=now_ts:continue
        except (ValueError,TypeError):continue
        status['candidate_games']+=1
        code=fixture_espn_code(fixture)
        if not code:
            name=str(fixture.get('league') or '')[:75]
            if name and name not in status['leagues_unmapped'] and len(status['leagues_unmapped'])<8:
                status['leagues_unmapped'].append(name)
            continue
        status['mapped_games']+=1
        groups.setdefault((code,day),[]).append((key,row,fixture))
    # Uma agenda por liga e dia. Reduz chamadas ao invés de requisitar cada jogo.
    # Ligas principais primeiro: o limite de 18 agendas não pode ir para ligas menores.
    def board_rank(item):
        (_,_),games=item
        lid=(games[0][2].get('league_id') if games[0][2].get('league_id_verified') is True else '')
        return (catalog_rank(lid),-len(games))
    for (code,day),games in sorted(groups.items(),key=board_rank)[:18]:
        url='https://site.api.espn.com/apis/site/v2/sports/soccer/'+code+'/scoreboard?'+urlencode(
            {'dates':day.replace('-',''),'limit':'100'})
        try:
            board=fetcher(url)
            events=board.get('events') or []
            if not isinstance(events,list):events=[]
            status['boards_checked']+=1
        except Exception as err:
            if len(status['errors'])<8:status['errors'].append('ESPN agenda '+code+': '+str(err)[:85])
            continue
        for key,row,fixture in games[:24]:
            linked=linked_event(fixture,events)
            if linked is None:continue
            status['matched']+=1
            offers=scoreboard_offers(linked)
            current=threeway_offers(offers)
            if current is None:
                try:
                    summary=fetcher('https://site.api.espn.com/apis/site/v2/sports/soccer/'+
                       code+'/summary?event='+str(linked['id']))
                    status['summaries_checked']+=1
                    competitions=(summary.get('header') or {}).get('competitions') or []
                    c=competitions[0] if competitions and isinstance(competitions[0],dict) else {}
                    offers=summary.get('pickcenter') or c.get('odds') or []
                    if isinstance(offers,dict):offers=[offers]
                    current=threeway_offers(offers)
                except Exception as err:
                    if len(status['errors'])<8:
                        status['errors'].append('ESPN odds '+str(linked['id'])+': '+str(err)[:85])
            if current is None:continue
            prices,bookmaker=current
            status['quotes_added']+=append_trio(row,prices,bookmaker,'ESPN',now_ts)
    return status
