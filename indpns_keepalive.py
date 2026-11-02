"""
indpns_keepalive.py
===================
Garde le modèle IndpnsAI (Space Hugging Face « ERNESTMIND 2.5 ») éveillé ET chargé en mémoire,
et mémorise son état pour que Mindus Forge ne perde pas de temps avec un modèle indisponible.

Toutes les INDPNSAI_KEEPALIVE_INTERVAL secondes (défaut 300) :
  1. GET  <space>/health         → réveille un Space endormi + lit l'état du modèle (public, sans clé)
  2. POST <space>/api/model/warmup → seulement si le modèle n'est pas chargé (déclenche le chargement)

Variables d'environnement (Render) :
  INDPNSAI_BASE_URL            ex: https://ernestmindres-ernestmind2-5.hf.space   (OBLIGATOIRE)
  INDPNSAI_API_KEY             la même valeur que API_KEY dans les secrets du Space (recommandé)
  INDPNSAI_KEEPALIVE=0         désactive la boucle
  INDPNSAI_KEEPALIVE_INTERVAL  secondes entre deux contrôles (min 60, défaut 300)

Ce module n'importe rien du reste du projet (pas d'import circulaire avec model_catalog).
"""

import logging
import os
import threading
import time

import requests

logger = logging.getLogger(__name__)

_state = {
    'reachable': None,     # None = jamais testé
    'loaded': None,
    'loading': None,
    'fails': 0,
    'last_check': 0.0,
    'last_ok': 0.0,
    'last_error': None,
    'last_warmup': 0.0,
}
_lock = threading.Lock()
_started = False

STALE_AFTER = 1800   # au-delà de 30 min sans contrôle, on redevient optimiste (on laisse la requête tenter sa chance)


def get_root_url() -> str:
    """URL du Space sans '/' final ni '/v1'. Vide si non configurée."""
    url = (os.environ.get('INDPNSAI_BASE_URL') or '').strip().rstrip('/')
    if url.endswith('/v1'):
        url = url[:-3].rstrip('/')
    if url and not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    return url


def get_api_url() -> str:
    """URL de base compatible OpenAI (…/v1), utilisée par model_catalog."""
    root = get_root_url()
    return f'{root}/v1' if root else ''


def _headers() -> dict:
    key = (os.environ.get('INDPNSAI_API_KEY') or '').strip()
    return {'Authorization': f'Bearer {key}'} if key else {}


def _request_load(root: str) -> None:
    """Demande au Space de charger le modèle.
    - Space à jour : POST /api/model/warmup (répond tout de suite).
    - Space ancien (route absente, 404/405) : une mini-requête de 1 token force le chargement paresseux."""
    try:
        r = requests.post(f'{root}/api/model/warmup', headers=_headers(), timeout=(10, 20))
        if r.status_code in (200, 202):
            logger.info('🧠 IndpnsAI : chargement du modèle demandé au Space')
            return
        if r.status_code not in (404, 405):
            logger.warning(f'🧠 IndpnsAI : warmup refusé (HTTP {r.status_code}) — clé INDPNSAI_API_KEY correcte ?')
            return
    except Exception as e:
        logger.warning(f'🧠 IndpnsAI : warmup impossible ({type(e).__name__})')
        return
    try:
        logger.info('🧠 IndpnsAI : Space sans /api/model/warmup → chargement par une requête de 1 token')
        requests.post(f'{root}/v1/chat/completions', headers=_headers(), timeout=(10, 240), json={
            'model': 'ernestmind-qwen-1.5b', 'max_tokens': 1, 'temperature': 0,
            'messages': [{'role': 'user', 'content': 'ping'}]})
    except Exception as e:
        logger.warning(f'🧠 IndpnsAI : chargement par requête impossible ({type(e).__name__})')


def probe() -> dict:
    """Un contrôle complet. Ne lève jamais d'exception."""
    root = get_root_url()
    if not root:
        return status()
    now = time.time()
    try:
        r = requests.get(f'{root}/health', timeout=(10, 40))
        data = r.json() if r.status_code == 200 else {}
        rt = data.get('model_runtime') or {}
        if r.status_code != 200 or not rt:
            raise RuntimeError(f'HTTP {r.status_code} (Space en veille, en démarrage ou URL incorrecte)')
        with _lock:
            _state.update(reachable=True, loaded=bool(rt.get('loaded')), loading=bool(rt.get('loading')),
                          fails=0, last_check=now, last_ok=now, last_error=rt.get('error'))
        if not rt.get('loaded') and not rt.get('loading') and now - _state['last_warmup'] > 60:
            _state['last_warmup'] = now
            _request_load(root)
    except Exception as e:
        with _lock:
            _state.update(reachable=False, loaded=False, loading=False,
                          fails=_state['fails'] + 1, last_check=now, last_error=f'{type(e).__name__}: {e}'[:200])
        logger.warning(f"🧠 IndpnsAI injoignable ({_state['fails']} échec(s)) : {_state['last_error']}")
    return status()


def status() -> dict:
    with _lock:
        s = dict(_state)
    s['configured'] = bool(get_root_url())
    s['ready'] = is_ready()
    return s


def is_ready() -> bool:
    """
    True  → on peut envoyer des requêtes à IndpnsAI (état inconnu = on tente).
    False → Space non configuré, injoignable (2 échecs d'affilée) ou modèle pas encore chargé.
    Appelé par model_catalog : un modèle « pas prêt » est sauté tout de suite au lieu de bloquer 60-120 s.
    """
    if not get_root_url():
        return False
    s = _state
    if not s['last_check'] or time.time() - s['last_check'] > STALE_AFTER:
        return True
    if s['fails'] >= 2:
        return False
    if s['loaded'] is False:
        return False
    return True


def _loop(interval: int):
    time.sleep(20)  # laisse l'application finir de démarrer
    while True:
        try:
            probe()
        except Exception as e:  # sécurité : la boucle ne doit jamais mourir
            logger.error(f'❌ IndpnsAI keep-alive: {e}')
        # Si le modèle n'est pas prêt, on revient vite (60 s) pour le détecter dès qu'il l'est
        time.sleep(interval if _state['loaded'] else 60)


def start_keepalive():
    """Démarre la surveillance une seule fois par processus (chaque worker gunicorn a la sienne : c'est voulu,
    chacun a besoin de connaître l'état du modèle)."""
    global _started
    if _started or os.environ.get('INDPNSAI_KEEPALIVE', '1') == '0' or not get_root_url():
        return False
    _started = True
    try:
        interval = max(60, int(os.environ.get('INDPNSAI_KEEPALIVE_INTERVAL', '300')))
    except ValueError:
        interval = 300
    threading.Thread(target=_loop, args=(interval,), daemon=True, name='indpnsai-keepalive').start()
    logger.info(f'🧠 IndpnsAI keep-alive démarré (toutes les {interval}s) → {get_root_url()}')
    return True
