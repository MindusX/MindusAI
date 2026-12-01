"""
domain_guard.py — Une seule adresse officielle pour Mindus Forge : https://forge.indpns.com

POURQUOI
────────────────────────────────────────────────────────────────────────────
Le site est maintenant en ligne sur https://forge.indpns.com, mais l'ancienne adresse Render
(https://mindushub.onrender.com) répond encore, car c'est le même service. Résultat :

  • Connexion Google / GitHub / GitLab / Bitbucket / Indpns : le « state » anti-CSRF est gardé dans le cookie de
    session. Un cookie appartient à UN domaine. Si la connexion démarre sur mindushub.onrender.com (onglet ou
    application installée sur l'ancienne adresse), le cookie est posé là-bas ; mais Google renvoie l'utilisateur sur
    forge.indpns.com (l'URI de redirection enregistrée) où ce cookie n'existe pas → « État OAuth invalide » →
    /connect?error=invalid_state.
  • Un ancien service worker (sw.js) reste installé dans le navigateur sur l'ancienne adresse et continue de la servir.

CE QUE FAIT CE MODULE
────────────────────────────────────────────────────────────────────────────
  1. Toute page demandée (GET/HEAD) sur une ancienne adresse est redirigée (301) vers la même page sur l'adresse
     officielle. Un parcours de connexion commence donc TOUJOURS sur forge.indpns.com et s'y termine.
     Les requêtes POST/PUT/… (webhooks de paiement, clients API) ne sont PAS redirigées : une redirection casserait
     la plupart des webhooks. Elles continuent de fonctionner sur l'ancienne adresse.
  2. Sur l'ancienne adresse, /sw.js renvoie un service worker « de nettoyage » : il vide ses caches, se désinstalle
     et envoie les fenêtres ouvertes vers l'adresse officielle. (Un service worker ne peut pas être servi derrière
     une redirection : le navigateur la refuse, d'où la réponse directe.)
  3. SESSION_COOKIE_DOMAIN : si cette variable Render pointe vers un domaine qui n'est pas celui du site (ex. l'ancien
     domaine), le navigateur REFUSE le cookie de session. Elle est alors ignorée (avec un avertissement au démarrage).
  4. Diagnostic : si un retour OAuth arrive sans « state » valide, une ligne claire est écrite dans les journaux
     (domaine, cookie reçu ou non, taille du cookie…) pour savoir tout de suite pourquoi.

VARIABLES D'ENVIRONNEMENT (toutes facultatives — les valeurs par défaut conviennent)
────────────────────────────────────────────────────────────────────────────
  CANONICAL_HOST   adresse officielle sans https:// (défaut : celle de BASE_URL / OAUTH_REDIRECT_BASE si ce n'est pas
                   un onrender.com, sinon forge.indpns.com)
  LEGACY_HOSTS     anciennes adresses à rediriger, séparées par des virgules (défaut : mindushub.onrender.com
                   + RENDER_EXTERNAL_HOSTNAME, que Render renseigne tout seul)
  DOMAIN_REDIRECT  mettre 0 pour désactiver les redirections (retour arrière immédiat, sans toucher au code)
"""
import json
import logging
import os
from urllib.parse import urlsplit

from flask import make_response, redirect, request, session

logger = logging.getLogger(__name__)

DEFAULT_CANONICAL_HOST = 'forge.indpns.com'
DEFAULT_LEGACY_HOSTS = ('mindushub.onrender.com',)

# Adresses jamais redirigées sur l'ancien domaine (sondes de santé / statut)
NEVER_REDIRECT_PATHS = ('/health', '/healthz', '/api/v1/status')


# ============================================================
# CONFIGURATION (fonctions pures, testables)
# ============================================================
def _host_of(value):
    """'https://Forge.Indpns.com:443/x' ou 'forge.indpns.com:443' → 'forge.indpns.com'. '' si vide."""
    value = (value or '').strip()
    if not value:
        return ''
    if '://' not in value:
        value = '//' + value
    host = (urlsplit(value).hostname or '').strip().lower().rstrip('.')
    return host


def _is_render_host(host):
    return host.endswith('.onrender.com')


def canonical_host(environ):
    """Adresse officielle du site (nom de domaine seul)."""
    explicit = _host_of(environ.get('CANONICAL_HOST'))
    if explicit:
        return explicit
    for name in ('BASE_URL', 'OAUTH_REDIRECT_BASE'):
        host = _host_of(environ.get(name))
        if host and not _is_render_host(host):
            return host
    return DEFAULT_CANONICAL_HOST


def legacy_hosts(environ, canonical=None):
    """Anciennes adresses qui doivent renvoyer vers l'adresse officielle."""
    canonical = canonical or canonical_host(environ)
    raw = environ.get('LEGACY_HOSTS')
    if raw is not None and raw.strip():
        hosts = [_host_of(h) for h in raw.replace(';', ',').split(',')]
    else:
        hosts = list(DEFAULT_LEGACY_HOSTS) + [_host_of(environ.get('RENDER_EXTERNAL_HOSTNAME'))]
    return frozenset(h for h in hosts if h and h != canonical)


def validate_cookie_domain(value, canonical):
    """
    SESSION_COOKIE_DOMAIN n'est valable que si le site est servi sous ce domaine (ex. '.indpns.com' pour
    forge.indpns.com). Sinon le navigateur refuse le cookie → plus aucune session, plus aucun « state » OAuth.
    Retourne (valeur_à_utiliser_ou_None, avertissement_ou_None).
    """
    value = (value or '').strip()
    if not value:
        return None, None
    bare = value.lstrip('.').lower()
    if canonical == bare or canonical.endswith('.' + bare):
        return value, None
    return None, (f"SESSION_COOKIE_DOMAIN={value!r} ne correspond pas à {canonical!r} : le navigateur refuserait "
                  f"le cookie de session. Variable ignorée (cookie limité à {canonical}). "
                  f"Supprime-la dans Render ou mets '.{'.'.join(canonical.split('.')[-2:])}'.")


def legacy_service_worker_js(canonical):
    """Service worker de nettoyage servi sur l'ancienne adresse."""
    target = json.dumps('https://' + canonical)
    return (
        "/* Mindus Forge — ancienne adresse : ce service worker se supprime et renvoie vers l'adresse officielle. */\n"
        f"const TARGET = {target};\n"
        "self.addEventListener('install', () => self.skipWaiting());\n"
        "self.addEventListener('activate', (event) => {\n"
        "  event.waitUntil((async () => {\n"
        "    try { const keys = await caches.keys(); await Promise.all(keys.map((k) => caches.delete(k))); } catch (e) {}\n"
        "    try { await self.clients.claim(); } catch (e) {}\n"
        "    try {\n"
        "      const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });\n"
        "      for (const c of wins) {\n"
        "        try { const u = new URL(c.url); await c.navigate(TARGET + u.pathname + u.search); } catch (e) {}\n"
        "      }\n"
        "    } catch (e) {}\n"
        "    try { await self.registration.unregister(); } catch (e) {}\n"
        "  })());\n"
        "});\n"
    )


# ============================================================
# FLASK
# ============================================================
def _request_host():
    """Domaine demandé (sans port, en minuscules). On lit l'en-tête Host que Render transmet tel quel."""
    return _host_of(request.host)


def _redirect_url(canonical):
    qs = request.query_string.decode('latin-1')
    return f"https://{canonical}{request.path}" + (f"?{qs}" if qs else '')


def _log_oauth_callback_problem(host, canonical):
    """Écrit pourquoi un retour OAuth n'a pas de « state » valide (rien n'est modifié, aucun secret n'est journalisé)."""
    if request.args.get('error'):
        return        # le fournisseur renvoie une erreur (ex. invalid_scope) : routes.py la journalise, le state n'est pas vérifié
    state_url = request.args.get('state')
    state_session = session.get('oauth_state')
    if state_session and state_url and state_session == state_url:
        return
    cookie_header = request.headers.get('Cookie', '')
    logger.warning(
        "🔎 OAuth %s : retour sans state valide — host=%s (officiel=%s) cookie_session_reçu=%s state_en_session=%s "
        "state_dans_url=%s taille_en-tête_Cookie=%d octets%s",
        request.path, host, canonical, 'session' in request.cookies, bool(state_session), bool(state_url),
        len(cookie_header),
        ' ⚠️ proche de la limite navigateur (4096)' if len(cookie_header) > 3800 else '',
    )


def init_app(app, environ=None):
    """À appeler dans app.py juste après la création de l'application (avant init_routes)."""
    environ = os.environ if environ is None else environ
    canonical = canonical_host(environ)
    legacy = legacy_hosts(environ, canonical)
    enabled = (environ.get('DOMAIN_REDIRECT', '1').strip() != '0')
    app.config['CANONICAL_HOST'] = canonical
    app.config['LEGACY_HOSTS'] = legacy
    logger.info("🌐 Domaine officiel : %s — anciennes adresses %s : %s",
                canonical, 'redirigées' if enabled else '(redirection désactivée)', ', '.join(sorted(legacy)) or '—')

    @app.before_request
    def _domain_guard():
        host = _request_host()
        path = request.path

        if path.startswith('/auth/') and path.endswith('/callback'):
            try:
                _log_oauth_callback_problem(host, canonical)
            except Exception:       # le diagnostic ne doit JAMAIS casser une connexion
                pass

        if not enabled or host not in legacy:
            return None

        # Service worker de l'ancienne adresse : réponse directe (une redirection est refusée par les navigateurs)
        if path == '/sw.js':
            resp = make_response(legacy_service_worker_js(canonical))
            resp.headers['Content-Type'] = 'application/javascript; charset=utf-8'
            resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
            resp.headers['Service-Worker-Allowed'] = '/'
            return resp

        # Webhooks / API / formulaires : on ne redirige que la navigation (GET/HEAD)
        if request.method not in ('GET', 'HEAD') or path in NEVER_REDIRECT_PATHS:
            return None

        resp = redirect(_redirect_url(canonical), code=301)
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    return {'canonical': canonical, 'legacy': legacy, 'enabled': enabled}
