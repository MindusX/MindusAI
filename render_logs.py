"""
render_logs.py
==============
« Les yeux » du système sur Render : états des déploiements et logs (build + application) via l'API officielle.

    GET /v1/services/{id}/deploys            -> historique des déploiements (statut, dates)
    GET /v1/logs?ownerId=&resource=&type=    -> logs (type=build : installation ; type=app : démarrage et exécution)
                                                paginés par heure (hasMore / nextStartTime / nextEndTime)
    PATCH /v1/services/{id}                  -> corriger les commandes de build / démarrage du service

Utilisation (adapter = RenderAdapter déjà construit avec les tokens de l'utilisateur) :

    rl = RenderLogs(adapter, service_id)
    d  = rl.latest_deploy(since)                 # le déploiement lancé après `since`
    new, cursor = rl.new_logs(since, cursor)     # uniquement les NOUVELLES lignes depuis le dernier appel
    txt = rl.tail(minutes=30, types=('build', 'app'), lines=150)

Aucune clé n'est jamais écrite dans les logs renvoyés (les valeurs qui ressemblent à un secret sont masquées).
Ne lève jamais d'exception : en cas de problème réseau ou de droits, les fonctions renvoient des valeurs vides
et `last_error` explique pourquoi.
"""

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Statuts Render d'un déploiement
STATUS_LIVE = {'live'}
STATUS_FAILED = {'build_failed', 'update_failed', 'pre_deploy_failed', 'canceled'}
STATUS_RUNNING = {'created', 'build_in_progress', 'update_in_progress', 'pre_deploy_in_progress'}
STATUS_REPLACED = {'deactivated'}

_SECRET = re.compile(
    r'(?i)((?:api[_-]?key|secret|token|password|passwd|authorization|bearer|database_url|dsn)\s*[=:]\s*)([^\s\'",;]{6,})')
_URL_PASS = re.compile(r'(\w+://[^:/\s]+:)([^@/\s]+)(@)')


def mask_secrets(text: str) -> str:
    text = _URL_PASS.sub(r'\1***\3', text or '')
    return _SECRET.sub(r'\1***', text)


def parse_ts(value) -> Optional[datetime]:
    """Date ISO 8601 de Render -> datetime UTC naïf (None si illisible)."""
    if not value:
        return None
    try:
        s = str(value).strip().replace('Z', '+00:00')
        s = re.sub(r'(\.\d{6})\d+', r'\1', s)          # nanosecondes -> microsecondes
        dt = datetime.fromisoformat(s)
        if dt.tzinfo:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except Exception:
        return None


def iso(dt: datetime) -> str:
    return dt.replace(tzinfo=None).isoformat(timespec='microseconds') + 'Z'


class RenderLogs:
    def __init__(self, adapter, service_id: str):
        self.a = adapter
        self.service_id = service_id
        self._owner = None
        self.last_error = ''

    # ---------- bas niveau ----------
    def _get(self, path: str, params=None, timeout=25):
        try:
            r = self.a._req('get', f'{self.a.API}{path}', headers=self.a._rh(), params=params, timeout=timeout)
        except Exception as e:                      # réseau, relances épuisées...
            self.last_error = f'network: {e}'[:200]
            return None
        if r.status_code == 401:
            self.last_error = 'Render token invalid or expired'
            return None
        if r.status_code == 403:
            self.last_error = 'Render token has no permission to read logs'
            return None
        if r.status_code != 200:
            self.last_error = f'Render API HTTP {r.status_code}'
            return None
        self.last_error = ''
        try:
            return r.json()
        except Exception:
            self.last_error = 'Render returned an unreadable answer'
            return None

    def owner_id(self) -> Optional[str]:
        if self._owner:
            return self._owner
        body = self._get(f'/services/{self.service_id}')
        svc = (body or {}).get('service', body) if isinstance(body, dict) else {}
        self._owner = (svc or {}).get('ownerId')
        if not self._owner:
            try:
                self._owner = self.a._owner_id()
            except Exception as e:
                self.last_error = str(e)[:200]
        return self._owner

    # ---------- déploiements ----------
    def deploys(self, limit: int = 6) -> List[Dict]:
        body = self._get(f'/services/{self.service_id}/deploys', {'limit': limit})
        out = []
        for item in body or []:
            d = item.get('deploy', item) if isinstance(item, dict) else {}
            if d.get('id'):
                out.append({'id': d['id'], 'status': d.get('status') or '', 'created': parse_ts(d.get('createdAt')),
                            'finished': parse_ts(d.get('finishedAt')),
                            'commit': ((d.get('commit') or {}).get('message') or '')[:100],
                            'trigger': d.get('trigger') or ''})
        out.sort(key=lambda x: x['created'] or datetime.min, reverse=True)
        return out

    def latest_deploy(self, since: Optional[datetime] = None) -> Optional[Dict]:
        """Le déploiement le plus récent créé après `since` (marge de 45 s pour l'écart d'horloge)."""
        floor = (since - timedelta(seconds=45)) if since else None
        for d in self.deploys():
            if floor is None or (d['created'] and d['created'] >= floor):
                return d
        return None

    # ---------- logs ----------
    def fetch(self, start: datetime, end: Optional[datetime] = None, types=('build', 'app'),
              direction: str = 'forward', limit: int = 100, max_pages: int = 8) -> List[Dict]:
        """Logs entre deux dates : [{'id','ts','type','message'}], dans l'ordre chronologique."""
        owner = self.owner_id()
        if not owner:
            return []
        params = [('ownerId', owner), ('resource', self.service_id), ('direction', direction), ('limit', limit),
                  ('startTime', iso(start)), ('endTime', iso(end or datetime.utcnow() + timedelta(minutes=1)))]
        params += [('type', t) for t in types]
        out, seen = [], set()
        for _ in range(max_pages):
            body = self._get('/logs', params)
            if not isinstance(body, dict):
                break
            for e in body.get('logs') or []:
                lid = e.get('id') or f"{e.get('timestamp')}|{e.get('message')}"
                if lid in seen:
                    continue
                seen.add(lid)
                labels = {l.get('name'): l.get('value') for l in (e.get('labels') or []) if isinstance(l, dict)}
                out.append({'id': lid, 'ts': parse_ts(e.get('timestamp')), 'type': labels.get('type') or '',
                            'message': mask_secrets(str(e.get('message') or '').rstrip('\n'))})
            if not body.get('hasMore') or not body.get('nextStartTime'):
                break
            params = [p for p in params if p[0] not in ('startTime', 'endTime')]
            params += [('startTime', body['nextStartTime']), ('endTime', body.get('nextEndTime') or iso(datetime.utcnow()))]
        out.sort(key=lambda x: x['ts'] or datetime.min)
        return out

    def new_logs(self, since: datetime, seen: set, types=('build', 'app')) -> List[Dict]:
        """Uniquement les lignes pas encore vues (`seen` = ensemble d'identifiants, mis à jour ici)."""
        fresh = []
        for e in self.fetch(since, types=types):
            if e['id'] in seen:
                continue
            seen.add(e['id'])
            fresh.append(e)
        return fresh

    def tail(self, minutes: int = 45, types=('build', 'app'), lines: int = 150) -> str:
        """Fin des logs des dernières minutes, en texte (build et application mélangés, dans l'ordre)."""
        logs = self.fetch(datetime.utcnow() - timedelta(minutes=minutes), types=types, direction='forward')
        if not logs and self.last_error:
            return ''
        sel = [e for e in logs if e['message'].strip()][-lines:]
        return '\n'.join(f"[{e['type'] or 'log'}] {e['message']}" if len(types) > 1 else e['message'] for e in sel)

    # ---------- correction du service ----------
    def update_commands(self, build_cmd: str = None, start_cmd: str = None) -> bool:
        """Met à jour les commandes du service (utile si l'IA a changé le point d'entrée du projet)."""
        details = {}
        if build_cmd:
            details['buildCommand'] = build_cmd
        if start_cmd:
            details['startCommand'] = start_cmd
        if not details:
            return True
        try:
            r = self.a._req('patch', f'{self.a.API}/services/{self.service_id}', headers=self.a._rh(), timeout=30,
                            json={'serviceDetails': {'envSpecificDetails': details}})
            ok = r.status_code in (200, 201)
            if not ok:
                self.last_error = f'Render API HTTP {r.status_code}'
            return ok
        except Exception as e:
            self.last_error = str(e)[:200]
            return False

    def trigger_deploy(self, clear_cache: bool = False) -> Optional[str]:
        try:
            r = self.a._req('post', f'{self.a.API}/services/{self.service_id}/deploys', headers=self.a._rh(), timeout=30,
                            json={'clearCache': 'clear' if clear_cache else 'do_not_clear'})
            if r.status_code in (200, 201, 202):
                return (r.json() or {}).get('id') or ''
        except Exception as e:
            self.last_error = str(e)[:200]
        return None


def last_line(entries: List[Dict]) -> str:
    """Dernière ligne parlante (pour l'afficher à l'utilisateur pendant le déploiement)."""
    for e in reversed(entries or []):
        m = re.sub(r'\s+', ' ', (e.get('message') or '').strip().lstrip('= >'))
        if m:
            return m[:110]
    return ''
