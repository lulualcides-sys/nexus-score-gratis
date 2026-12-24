#!/usr/bin/env python3
"""Diagnóstico manual da API-Football (até 3 consultas; /status não gasta cota).

Os logs do GitHub são públicos: nunca imprimir chave, nome ou e-mail da conta.
"""
import json
import os
from datetime import datetime, timezone
from urllib.request import Request, urlopen

ROOT = 'https://v3.football.api-sports.io'


def http_json(url, key):
    req = Request(url, headers={'x-apisports-key': key, 'Accept': 'application/json',
                                'User-Agent': 'NEXUS/diagnostico'})
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read(3_000_000))


def _errors(packet, key):
    """Mensagens da própria fonte, sem a chave e sem e-mails."""
    raw = packet.get('errors')
    if not raw:
        return []
    items = [f'{k}: {v}' for k, v in raw.items()] if isinstance(raw, dict) else [str(v) for v in raw]
    out = []
    for text in items[:4]:
        text = text.replace(key, '[chave]')
        out.append(' '.join('[oculto]' if '@' in word else word for word in text.split())[:200])
    return out


def run(key, fetcher=http_json, today=None):
    if not key:
        return {'key': 'missing_secret'}
    parts = key.replace(',', ' ').replace(';', ' ').split()
    if len(parts) != 1 or parts[0] != key:
        result = {'key': 'bad_format', 'parts': len(parts)}
        if len(parts) == 2:  # dizer qual das duas é desta fonte, sem mostrá-las
            result['checks'] = [_check(part, fetcher, '/status') for part in parts]
        return result
    today = today or datetime.now(timezone.utc).strftime('%Y-%m-%d')
    return {name: _check(key, fetcher, path) for name, path in (
        ('status', '/status'),
        ('fixtures_today', '/fixtures?date=' + today),
        ('injuries_today', '/injuries?date=' + today))}


def _check(key, fetcher, path):
    try:
        packet = fetcher(ROOT + path, key)
        errors = _errors(packet, key)
        body = packet.get('response')
    except Exception as exc:
        return {'ok': False, 'error': type(exc).__name__, 'http': getattr(exc, 'code', None)}
    row = {'ok': not errors, 'errors': errors}
    if path == '/status':
        body = body if isinstance(body, dict) else {}
        sub = body.get('subscription') or {}
        use = body.get('requests') or {}
        row.update(plan=sub.get('plan'), active=sub.get('active'),
                   used_today=use.get('current'), limit_day=use.get('limit_day'))
    else:
        row['items'] = len(body) if isinstance(body, list) else 0
    return row


if __name__ == '__main__':
    print('API_FOOTBALL_DIAG: ' + json.dumps(
        run(os.getenv('NEXUS_API_FOOTBALL_KEY', '').strip()), ensure_ascii=False))
