"""
api_keys_routes.py — Routes pour la gestion des clés API (session navigateur).

Endpoints exposés :
    GET    /api/user/api-keys                       → Liste des clés de l'utilisateur
    POST   /api/user/api-keys                       → Créer une nouvelle clé (scopes validés)
    DELETE /api/user/api-keys/<key_id>              → Supprimer une clé
    GET    /api/user/api-keys/testable-endpoints    → Endpoints testables (générés depuis api_public_routes)
    GET    /api/user/api-keys/<key_id>/details      → Métadonnées d'une clé
    POST   /api/user/api-keys/test-key              → Proxy de test d'une clé API
    GET    /api/debug/api-keys-structure            → Debug interne
    POST   /api/user/api-keys/test                  → Debug interne (test création)

Notes :
    - Toutes les routes sont protégées par @login_required (session Flask).
    - La liste des endpoints testables N'EST PLUS écrite à la main : elle est
      dérivée de API_REGISTRY (api_public_routes.py). Un endpoint déclaré avec
      @endpoint(..., testable=True) apparaît automatiquement dans le testeur.
    - Le proxy accepte les chemins avec paramètres (/api/v1/tasks/<uuid>) et une
      query string (?limit=5), validés par expression régulière.
    - ⚠️ Une clé existante ne peut pas être re-testée (hash irréversible) :
      l'utilisateur colle la clé brute.
"""

from flask import request, jsonify, session
from datetime import datetime
import json as _json
import logging
import os
import re
import time
import requests

from handlers import login_required
from api_keys_handlers import (
    generate_api_key,
    create_api_key_in_baserow,
    get_user_api_keys,
    delete_api_key_in_baserow,
    get_api_keys_table_structure,
    create_api_key_notification,
)

logger = logging.getLogger(__name__)


# ============================================================
# WHITELIST DES ENDPOINTS TESTABLES (dérivée du registre de l'API)
# ============================================================
VALID_SCOPES = ('read', 'write', 'admin')

# Valeur d'un paramètre de chemin (UUID, entier, slug) : jamais de "/" ni de "."
_PATH_PARAM_RE = r'[A-Za-z0-9_\-]{1,64}'
# Query string autorisée : caractères URL usuels uniquement
_QUERY_RE = re.compile(r'^[A-Za-z0-9_\-.=&%~+,:*@]{0,300}$')


def _testable_endpoints():
    """Retourne la liste des endpoints testables, construite depuis API_REGISTRY."""
    from api_public_routes import registry_with_full_paths

    out = []
    for ep in registry_with_full_paths():
        if not ep.get('testable') or not ep.get('auth'):
            continue
        body = ep.get('body') or {}
        out.append({
            'id': ep['id'],
            'method': ep['method'],
            'path': ep['full_path'],
            'label': ep['summary'],
            'tag': ep['tag'],
            'description': ep['description'],
            'required_scope': ep['scope'],
            'params': ep['params'],
            'sample_body': body.get('example'),
        })
    return out


def _template_to_regex(path_template):
    """'/api/v1/tasks/{task_uuid}' → regex qui n'accepte que des valeurs sûres."""
    parts = re.split(r'(\{[A-Za-z_][A-Za-z0-9_]*\})', path_template)
    rx = ''.join(_PATH_PARAM_RE if p.startswith('{') else re.escape(p) for p in parts)
    return re.compile('^' + rx + '$')


# ============================================================
# HELPERS INTERNES
# ============================================================

def _parse_scopes(scopes_field):
    """Convertit un champ scopes (string CSV ou liste) en liste propre."""
    if not scopes_field:
        return []
    if isinstance(scopes_field, list):
        return [str(s).strip() for s in scopes_field if str(s).strip()]
    return [s.strip() for s in str(scopes_field).split(',') if s.strip()]


def _get_internal_base_url():
    """
    Construit l'URL de base pour les appels internes (proxy de test).
    Utilise localhost + port si possible, sinon la variable BASE_URL.

    ⚠️ On appelle le serveur lui-même via HTTP, donc on doit éviter
    de dépendre d'un DNS externe. On utilise 127.0.0.1 par défaut.
    """
    import os
    # Priorité 1 : variable d'env explicite
    internal = os.environ.get('INTERNAL_API_BASE_URL')
    if internal:
        return internal.rstrip('/')

    # Priorité 2 : localhost avec le port Flask courant
    try:
        # request.host_url = "https://mon-domaine.com/"
        # On garde le schéma + host pour rester sur le même serveur
        return request.host_url.rstrip('/')
    except Exception:
        return 'http://127.0.0.1:5000'


def _split_path_and_query(endpoint_path):
    """'/api/v1/tasks?limit=5' → ('/api/v1/tasks', 'limit=5')"""
    path, _, query = (endpoint_path or '').partition('?')
    return path.strip(), query


def _find_endpoints_for_path(endpoint_path):
    """
    Retourne TOUS les endpoints testables dont le gabarit correspond au chemin
    concret (ex: /api/v1/tasks/3f1c… ). Un même chemin peut exister avec
    plusieurs méthodes (GET et POST /api/v1/chat/sessions).
    """
    path, _query = _split_path_and_query(endpoint_path)
    return [ep for ep in _testable_endpoints() if _template_to_regex(ep['path']).match(path)]


def _find_endpoint_by_path(endpoint_path, method=None):
    """Un endpoint pour ce chemin (et cette méthode si fournie, sinon GET en priorité)."""
    matches = _find_endpoints_for_path(endpoint_path)
    if method:
        matches = [ep for ep in matches if ep['method'] == method]
    elif len(matches) > 1:
        matches = sorted(matches, key=lambda ep: ep['method'] != 'GET')
    return matches[0] if matches else None


def _public_base_url():
    """URL publique du site (pour l'affichage des exemples cURL / Python / JS)."""
    env = (os.environ.get('PUBLIC_BASE_URL') or '').strip().rstrip('/')
    if env:
        return env
    try:
        proto = request.headers.get('X-Forwarded-Proto', request.scheme)
        return f'{proto}://{request.host}'
    except Exception:
        return 'https://your-domain.com'


# ============================================================
# INITIALISATION DES ROUTES
# ============================================================

def init_api_keys_routes(app):
    """Initialise les routes de gestion des clés API."""

    # ==========================================================
    # GET / POST /api/user/api-keys  (existant — inchangé)
    # ==========================================================
    @app.route('/api/user/api-keys', methods=['GET', 'POST'])
    @login_required
    def user_api_keys():
        """Gère les clés API (liste et création)."""
        user_id = session.get('user_id')

        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        if request.method == 'GET':
            try:
                keys = get_user_api_keys(app, user_id)
                formatted_keys = []
                for key in keys:
                    formatted_keys.append({
                        'id': key.get('id'),
                        'name': key.get('Nom'),
                        'created_at': key.get('Date_Creation'),
                        'last_used': key.get('Dernier_Acces'),
                        'status': key.get('Statut', 'active'),
                        'scopes': key.get('Scopes', 'read'),
                        'scopes_list': _parse_scopes(key.get('Scopes', 'read')),
                    })
                return jsonify({'success': True, 'api_keys': formatted_keys})
            except Exception as e:
                logger.error(f"Error fetching API keys: {str(e)}")
                return jsonify({'success': False, 'error': str(e)}), 500

        # POST - Créer une nouvelle clé
        try:
            if not request.is_json:
                return jsonify({'success': False, 'error': 'Content-Type must be application/json'}), 400

            data = request.get_json()
            if not data:
                return jsonify({'success': False, 'error': 'No data received'}), 400

            name = str(data.get('name', '') or '').strip()

            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            if len(name) > 100:
                return jsonify({'success': False, 'error': 'Name must be 100 characters or fewer'}), 400

            # Scopes : liste ou chaîne CSV, limités aux valeurs connues
            requested = _parse_scopes(data.get('scopes', 'read'))
            invalid = [x for x in requested if x not in VALID_SCOPES]
            if invalid or not requested:
                return jsonify({
                    'success': False,
                    'error': 'Invalid scopes. Allowed: ' + ', '.join(VALID_SCOPES),
                }), 400
            scopes = ','.join(x for x in VALID_SCOPES if x in requested)

            # Confirmation par code e-mail (tous les comptes qui ont une adresse joignable) avant de créer la clé.
            # Le code est lié au nom + permissions demandés : il ne peut servir qu'à cette clé.
            try:
                import action_codes
                from models import User
                acting_user = User.query.get(user_id)
                if action_codes.required_for(acting_user):
                    payload = {'name': name, 'scopes': scopes}
                    code = str(data.get('code') or '').strip()
                    if not code:
                        status, wait = action_codes.issue(acting_user, 'apikey', payload,
                                                          logo_url=f"{_public_base_url()}/static/img/mindus-logo.png")
                        if status in ('sent', 'wait'):
                            return jsonify({'success': False, 'code_required': True,
                                            'email': action_codes.masked_target(acting_user),
                                            'expires_in': action_codes.CODE_TTL, 'resend_in': wait}), 200
                        if status == 'rate':
                            return jsonify({'success': False, 'error': 'rate_limited'}), 429
                        return jsonify({'success': False, 'error': 'code_send_failed'}), 503
                    verdict = action_codes.check(acting_user, 'apikey', payload, code)
                    if verdict != 'ok':
                        errors = {'invalid': 'invalid_code', 'expired': 'code_expired', 'rate': 'rate_limited'}
                        return jsonify({'success': False, 'error': errors.get(verdict, 'invalid_code')},
                                       ), (429 if verdict == 'rate' else 400)
            except Exception as ce:
                # Échec technique du contrôle : on REFUSE la création (jamais de clé sans confirmation attendue)
                logger.error(f"api-key confirmation: {type(ce).__name__}: {ce}")
                return jsonify({'success': False, 'error': 'server_error'}), 500

            # (Ancienne vérification BASEROW_API_KEYS_TABLE_ID supprimée : les clés sont
            #  stockées dans PostgreSQL via SQLAlchemy, plus dans Baserow.)

            logger.info(f"Creating API key for user {user_id} - Name: {name}, Scopes: {scopes}")

            raw_key, hashed_key = generate_api_key('mf')
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)

            if key_record:
                logger.info(f"API key created successfully: ID={key_record.get('id')}")
                return jsonify({
                    'success': True,
                    'api_key': {
                        'id': key_record.get('id'),
                        'name': name,
                        'key': raw_key,
                        'created_at': key_record.get('Date_Creation'),
                        'scopes': scopes,
                        'scopes_list': scopes.split(','),
                    }
                })
            else:
                logger.error("Failed to create API key in Baserow")
                return jsonify({
                    'success': False,
                    'error': 'Error creating API key. Please check the database structure.',
                }), 500

        except Exception as e:
            logger.error(f"Error creating API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # ==========================================================
    # DELETE /api/user/api-keys/<key_id>  (existant — inchangé)
    # ==========================================================
    @app.route('/api/user/api-keys/<int:key_id>', methods=['DELETE'])
    @login_required
    def delete_user_api_key(key_id):
        """Supprime une clé API."""
        user_id = session.get('user_id')

        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        try:
            keys = get_user_api_keys(app, user_id)
            key_ids = [k.get('id') for k in keys]

            if key_id not in key_ids:
                return jsonify({'success': False, 'error': 'API key not found'}), 404

            if delete_api_key_in_baserow(app, key_id):
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Error deleting API key'}), 500

        except Exception as e:
            logger.error(f"Error deleting API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # ==========================================================
    # 🆕 GET /api/user/api-keys/testable-endpoints
    # ==========================================================
    @app.route('/api/user/api-keys/testable-endpoints', methods=['GET'])
    @login_required
    def list_testable_endpoints():
        """
        Retourne la liste blanche des endpoints que l'utilisateur
        peut tester depuis l'UI.

        Réponse :
            {
                "success": true,
                "endpoints": [
                    {
                        "id": "ping",
                        "method": "GET",
                        "path": "/api/v1/ping",
                        "label": "Ping",
                        "description": "...",
                        "required_scope": null,
                        "sample_body": null
                    },
                    ...
                ]
            }
        """
        return jsonify({
            'success': True,
            'endpoints': _testable_endpoints(),
            'base_url': _public_base_url(),
        })

    # ==========================================================
    # 🆕 GET /api/user/api-keys/<key_id>/details
    # ==========================================================
    @app.route('/api/user/api-keys/<int:key_id>/details', methods=['GET'])
    @login_required
    def get_api_key_details(key_id):
        """
        Récupère les détails d'une clé API existante (métadonnées seulement).

        ⚠️ La clé brute n'est JAMAIS retournée (hash irréversible).
        Cette route sert à pré-remplir l'UI de test avec le nom, scopes, etc.
        et à avertir l'utilisateur qu'il doit coller la clé brute manuellement.

        Réponse :
            {
                "success": true,
                "api_key": {
                    "id": 5,
                    "name": "Production Server",
                    "scopes": ["read", "write"],
                    "status": "active",
                    "created_at": "...",
                    "last_used": "...",
                    "can_retest": false
                }
            }
        """
        user_id = session.get('user_id')

        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        try:
            keys = get_user_api_keys(app, user_id)
            target = None
            for k in keys:
                if k.get('id') == key_id:
                    target = k
                    break

            if not target:
                return jsonify({'success': False, 'error': 'API key not found'}), 404

            return jsonify({
                'success': True,
                'api_key': {
                    'id': target.get('id'),
                    'name': target.get('Nom'),
                    'scopes': _parse_scopes(target.get('Scopes', 'read')),
                    'status': target.get('Statut', 'active'),
                    'created_at': target.get('Date_Creation'),
                    'last_used': target.get('Dernier_Acces'),
                    # ⚠️ On ne peut JAMAIS récupérer la clé brute depuis un hash
                    'can_retest': False,
                    'retest_hint': 'Pour re-tester cette clé, vous devez la régénérer ou en créer une nouvelle.',
                }
            })

        except Exception as e:
            logger.error(f"Error fetching API key details: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500

    # ==========================================================
    # 🆕 POST /api/user/api-keys/test-key
    # ==========================================================
    @app.route('/api/user/api-keys/test-key', methods=['POST'])
    @login_required
    def test_api_key_proxy():
        """
        Proxy de test d'une clé API.

        L'utilisateur colle sa clé brute + choisit un endpoint de la whitelist.
        Le serveur fait l'appel HTTP en interne (pas de CORS) et retourne le
        statut, la durée, le body JSON, les en-têtes utiles (quota, request-id)
        et des exemples de code équivalents (cURL / Python / JavaScript).

        Body attendu :
            {
                "key": "mf_xxxxx",                          (requis)
                "endpoint_path": "/api/v1/tasks/3f1c…?x=1", (requis — gabarit whitelist + query optionnelle)
                "method": "GET",                            (optionnel — doit correspondre à l'endpoint)
                "body": {}                                  (optionnel, pour POST/PATCH/PUT)
            }

        Codes d'erreur : MISSING_KEY, MISSING_ENDPOINT, INVALID_METHOD, METHOD_MISMATCH,
        ENDPOINT_NOT_ALLOWED, INVALID_QUERY, TIMEOUT, CONNECTION_ERROR, INTERNAL_ERROR.
        """
        try:
            if not request.is_json:
                return jsonify({
                    'success': False,
                    'error': 'Content-Type must be application/json',
                    'code': 'INVALID_CONTENT_TYPE',
                }), 400

            data = request.get_json() or {}
            raw_key = (data.get('key') or '').strip()
            endpoint_path = (data.get('endpoint_path') or '').strip()
            method = (data.get('method') or '').strip().upper()
            body = data.get('body')

            # -------- Validation des paramètres --------
            if not raw_key:
                return jsonify({'success': False, 'error': 'Missing "key" in request body', 'code': 'MISSING_KEY'}), 400

            if not endpoint_path:
                return jsonify({'success': False, 'error': 'Missing "endpoint_path" in request body',
                                'code': 'MISSING_ENDPOINT'}), 400

            if method and method not in ('GET', 'POST', 'PUT', 'PATCH', 'DELETE'):
                return jsonify({'success': False, 'error': f'Unsupported method: {method}', 'code': 'INVALID_METHOD'}), 400

            # -------- Vérification de la whitelist --------
            path_only, query = _split_path_and_query(endpoint_path)
            candidates = _find_endpoints_for_path(path_only)
            if not candidates:
                return jsonify({
                    'success': False,
                    'error': f'Endpoint "{path_only}" is not in the testable whitelist',
                    'code': 'ENDPOINT_NOT_ALLOWED',
                    'details': {'allowed_paths': sorted({ep['path'] for ep in _testable_endpoints()})},
                }), 400

            # La méthode est imposée par l'endpoint (omise → GET si possible)
            endpoint_config = _find_endpoint_by_path(path_only, method or None)
            if not endpoint_config:
                accepted = sorted({ep['method'] for ep in candidates})
                return jsonify({
                    'success': False,
                    'error': f'This endpoint only accepts {" / ".join(accepted)}',
                    'code': 'METHOD_MISMATCH',
                    'details': {'expected': accepted, 'received': method},
                }), 400
            method = endpoint_config['method']

            if query and not _QUERY_RE.match(query):
                return jsonify({
                    'success': False,
                    'error': 'Query string contains unsupported characters or is too long',
                    'code': 'INVALID_QUERY',
                }), 400

            # -------- Construction de l'URL cible --------
            base_url = _get_internal_base_url()
            target_url = f"{base_url}{path_only}" + (f"?{query}" if query else '')

            headers = {
                'Authorization': f'Bearer {raw_key}',
                'Accept': 'application/json',
                'User-Agent': 'MindusForge-ProxiedTest/1.1',
            }

            json_body = None
            if method in ('POST', 'PUT', 'PATCH') and body is not None:
                headers['Content-Type'] = 'application/json'
                json_body = body

            # -------- Appel HTTP interne --------
            logger.info(
                f"[TEST_KEY_PROXY] user={session.get('user_id')} "
                f"method={method} path={path_only}"
            )

            start_ts = time.time()
            try:
                resp = requests.request(
                    method=method,
                    url=target_url,
                    headers=headers,
                    json=json_body,
                    timeout=15,
                    allow_redirects=False,
                )
                duration_ms = int((time.time() - start_ts) * 1000)
            except requests.exceptions.Timeout:
                return jsonify({
                    'success': False,
                    'error': 'Request to internal API timed out (15s)',
                    'code': 'TIMEOUT',
                }), 504
            except requests.exceptions.ConnectionError as ce:
                logger.error(f"[TEST_KEY_PROXY] Connection error: {ce}")
                return jsonify({
                    'success': False,
                    'error': 'Failed to reach internal API. Is the server running?',
                    'code': 'CONNECTION_ERROR',
                    'details': {'target': target_url},
                }), 502
            except Exception as ce:
                logger.error(f"[TEST_KEY_PROXY] Unexpected error: {ce}")
                return jsonify({
                    'success': False,
                    'error': f'Unexpected error while calling internal API: {str(ce)}',
                    'code': 'INTERNAL_CALL_ERROR',
                }), 500

            # -------- Parse du body (JSON si possible, sinon texte) --------
            content_type = resp.headers.get('Content-Type', '')
            if 'application/json' in content_type:
                try:
                    parsed_body = resp.json()
                except Exception:
                    parsed_body = {'_raw': resp.text[:2000]}
            else:
                parsed_body = {'_raw': resp.text[:2000]}

            # -------- Headers utiles (subset) --------
            useful_headers = {}
            for h in ('Content-Type', 'X-Request-Id', 'X-RateLimit-Limit', 'X-RateLimit-Remaining',
                      'X-RateLimit-Reset', 'Retry-After'):
                if h in resp.headers:
                    useful_headers[h] = resp.headers[h]

            # -------- Exemples de code équivalents --------
            display_path = path_only + (f"?{query}" if query else '')
            public_base = _public_base_url()
            send_body = body if method in ('POST', 'PUT', 'PATCH') else None
            snippets = _build_snippets(method, public_base, display_path, send_body)

            return jsonify({
                'success': True,
                'result': {
                    'status_code': resp.status_code,
                    'status_text': resp.reason or '',
                    'duration_ms': duration_ms,
                    'body': parsed_body,
                    'headers': useful_headers,
                    'endpoint': {
                        'id': endpoint_config['id'],
                        'method': endpoint_config['method'],
                        'path': endpoint_config['path'],
                        'label': endpoint_config['label'],
                        'required_scope': endpoint_config.get('required_scope'),
                    },
                    'curl_command': snippets['curl'],
                    'snippets': snippets,
                }
            })

        except Exception as e:
            logger.error(f"[TEST_KEY_PROXY] Exception: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({
                'success': False,
                'error': f'Internal error: {str(e)}',
                'code': 'INTERNAL_ERROR',
            }), 500

    # ==========================================================
    # Debug : structure table (existant — inchangé)
    # ==========================================================
    @app.route('/api/debug/api-keys-structure')
    @login_required
    def debug_api_keys_structure():
        """Debug: Affiche la structure de la table des clés API."""
        try:
            structure = get_api_keys_table_structure(app)
            return jsonify({
                'success': True,
                'structure': structure,
                'user_id': session.get('user_id'),
                'user_email': session.get('user_email'),
            })
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500

    # ==========================================================
    # Debug : test création (existant — inchangé)
    # ==========================================================
    @app.route('/api/user/api-keys/test', methods=['POST'])
    @login_required
    def test_create_api_key():
        """Route de test pour diagnostiquer le problème."""
        user_id = session.get('user_id')

        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        try:
            from api_keys_handlers import get_table_fields

            api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
            fields = get_table_fields(app, api_keys_table_id)

            test_results = {
                'table_id': api_keys_table_id,
                'fields': fields,
                'tests': [],
            }

            raw_key, hashed_key = generate_api_key('test')
            url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/"
            headers = {
                'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
                'Content-Type': 'application/json',
            }

            data_no_user = {
                'Nom': 'Test_Key',
                'Hashed_Key': hashed_key,
                'Scopes': 'read',
                'Statut': 'active',
                'Date_Creation': datetime.utcnow().isoformat(),
            }

            response = requests.post(url, headers=headers, json=data_no_user, timeout=30)
            test_results['tests'].append({
                'name': 'Sans user_id',
                'status': response.status_code,
                'response': response.text[:200] if response.text else None,
                'success': response.status_code in [200, 201],
            })

            return jsonify({
                'success': True,
                'test_results': test_results,
                'recommendation': 'Check the "fields" array to see what column names are expected.',
            })

        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# HELPERS DE FORMATAGE
# ============================================================

def _build_snippets(method, base_url, path, body=None):
    """
    Construit des exemples prêts à copier (cURL, Python, JavaScript).

    ⚠️ La clé brute est remplacée par YOUR_API_KEY : on ne la réexpose jamais.
    """
    url = f"{base_url}{path}"
    has_body = body is not None and method in ('POST', 'PUT', 'PATCH')
    body_json = _json.dumps(body, indent=2, ensure_ascii=False) if has_body else None

    # ---- cURL ----
    lines = [f"curl -X {method} \\", f"  \"{url}\" \\", "  -H \"Authorization: Bearer YOUR_API_KEY\""]
    if has_body:
        lines[-1] += " \\"
        lines.append("  -H \"Content-Type: application/json\" \\")
        lines.append("  -d '" + body_json.replace("'", "'\\''") + "'")
    curl = "\n".join(lines)

    # ---- Python ----
    py = ["import requests", "", f"response = requests.{method.lower()}(", f"    \"{url}\","]
    py.append("    headers={\"Authorization\": \"Bearer YOUR_API_KEY\"},")
    if has_body:
        py.append("    json=" + body_json.replace("\n", "\n    ") + ",")
    py += [")", "print(response.status_code)", "print(response.json())"]
    python = "\n".join(py)

    # ---- JavaScript (fetch) ----
    js = [f"const response = await fetch(\"{url}\", {{", f"  method: \"{method}\","]
    if has_body:
        js.append("  headers: {")
        js.append("    \"Authorization\": \"Bearer YOUR_API_KEY\",")
        js.append("    \"Content-Type\": \"application/json\",")
        js.append("  },")
        js.append("  body: JSON.stringify(" + body_json.replace("\n", "\n  ") + "),")
    else:
        js.append("  headers: { \"Authorization\": \"Bearer YOUR_API_KEY\" },")
    js += ["});", "console.log(response.status, await response.json());"]
    javascript = "\n".join(js)

    return {'curl': curl, 'python': python, 'javascript': javascript}
