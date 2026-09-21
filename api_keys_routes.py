"""
api_keys_routes.py — Routes API pour la gestion des clés API.

Endpoints exposés :
    GET    /api/user/api-keys                       → Liste des clés de l'utilisateur
    POST   /api/user/api-keys                       → Créer une nouvelle clé
    DELETE /api/user/api-keys/<key_id>              → Supprimer une clé
    GET    /api/user/api-keys/testable-endpoints    → 🆕 Liste blanche des endpoints testables
    GET    /api/user/api-keys/<key_id>/details      → 🆕 Récupérer les détails d'une clé (pour pré-remplir le test)
    POST   /api/user/api-keys/test-key              → 🆕 Proxy de test d'une clé API
    GET    /api/debug/api-keys-structure            → Debug interne
    POST   /api/user/api-keys/test                  → Debug interne (test création)

Notes :
    - Toutes les routes sont protégées par @login_required (session Flask).
    - Le proxy de test /test-key utilise le blueprint api_public_bp en interne
      pour éviter les problèmes CORS côté navigateur.
    - Option A : l'utilisateur colle la clé brute pour la tester.
      ⚠️ On ne peut PAS re-tester une clé existante (hash irréversible).
      L'UI doit avertir : "Pour tester une clé existante, régénérez-la."
"""

from flask import request, jsonify, session
from datetime import datetime
import logging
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
# CONSTANTES : WHITELIST DES ENDPOINTS TESTABLES
# ============================================================
# Ces endpoints DOIVENT correspondre aux routes définies dans
# api_public_routes.py (blueprint api_public_bp, préfixe /api/v1).
#
# Si tu ajoutes un endpoint dans api_public_routes.py, ajoute-le ici
# pour qu'il soit testable depuis l'UI.
# ============================================================
TESTABLE_ENDPOINTS = [
    {
        'id': 'ping',
        'method': 'GET',
        'path': '/api/v1/ping',
        'label': 'Ping',
        'description': 'Vérifie que la clé est valide. Aucun scope requis.',
        'required_scope': None,
        'sample_body': None,
    },
    {
        'id': 'me',
        'method': 'GET',
        'path': '/api/v1/me',
        'label': 'Mon profil',
        'description': 'Retourne les informations de votre compte.',
        'required_scope': 'read',
        'sample_body': None,
    },
    {
        'id': 'credits',
        'method': 'GET',
        'path': '/api/v1/credits',
        'label': 'Mes crédits',
        'description': 'Retourne vos crédits Forge et vos quotas AI Site / CV Analysis.',
        'required_scope': 'read',
        'sample_body': None,
    },
    {
        'id': 'keys',
        'method': 'GET',
        'path': '/api/v1/keys',
        'label': 'Mes clés API',
        'description': 'Liste toutes vos clés API (sans révéler la clé brute).',
        'required_scope': 'read',
        'sample_body': None,
    },
]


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


def _find_endpoint_by_path(path):
    """Retrouve la config d'un endpoint testable par son path."""
    for ep in TESTABLE_ENDPOINTS:
        if ep['path'] == path:
            return ep
    return None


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

            name = data.get('name', '').strip()

            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400

            scopes = data.get('scopes', 'read')

            api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
            if not api_keys_table_id:
                logger.error("BASEROW_API_KEYS_TABLE_ID not configured")
                return jsonify({
                    'success': False,
                    'error': 'API Keys feature is not configured.',
                }), 500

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
            'endpoints': TESTABLE_ENDPOINTS,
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
        Le serveur fait l'appel HTTP en interne (pas de CORS) et retourne :
            - status HTTP
            - temps de réponse (ms)
            - body JSON parsé
            - headers retournés (subset)

        Body attendu :
            {
                "key": "mf_xxxxx",                    (requis)
                "endpoint_path": "/api/v1/ping",      (requis, doit être dans la whitelist)
                "method": "GET",                      (optionnel, défaut: GET)
                "body": {}                            (optionnel, pour POST/PUT)
            }

        Réponse succès :
            {
                "success": true,
                "result": {
                    "status_code": 200,
                    "status_text": "OK",
                    "duration_ms": 42,
                    "body": {...},
                    "headers": {...},
                    "endpoint": {...},
                    "curl_command": "curl -X GET ..."
                }
            }

        Réponse erreur :
            {
                "success": false,
                "error": "...",
                "code": "INVALID_KEY" | "MISSING_PARAMS" | "ENDPOINT_NOT_ALLOWED" | ...
            }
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
            method = (data.get('method') or 'GET').strip().upper()
            body = data.get('body')

            # -------- Validation des paramètres --------
            if not raw_key:
                return jsonify({
                    'success': False,
                    'error': 'Missing "key" in request body',
                    'code': 'MISSING_KEY',
                }), 400

            if not endpoint_path:
                return jsonify({
                    'success': False,
                    'error': 'Missing "endpoint_path" in request body',
                    'code': 'MISSING_ENDPOINT',
                }), 400

            if method not in ('GET', 'POST', 'PUT', 'DELETE'):
                return jsonify({
                    'success': False,
                    'error': f'Unsupported method: {method}',
                    'code': 'INVALID_METHOD',
                }), 400

            # -------- Vérification de la whitelist --------
            endpoint_config = _find_endpoint_by_path(endpoint_path)
            if not endpoint_config:
                return jsonify({
                    'success': False,
                    'error': f'Endpoint "{endpoint_path}" is not in the testable whitelist',
                    'code': 'ENDPOINT_NOT_ALLOWED',
                    'details': {
                        'allowed_paths': [ep['path'] for ep in TESTABLE_ENDPOINTS],
                    }
                }), 400

            # -------- Construction de l'URL cible --------
            base_url = _get_internal_base_url()
            target_url = f"{base_url}{endpoint_path}"

            headers = {
                'Authorization': f'Bearer {raw_key}',
                'Accept': 'application/json',
                'User-Agent': 'MindusForge-ProxiedTest/1.0',
            }

            json_body = None
            if method in ('POST', 'PUT') and body is not None:
                headers['Content-Type'] = 'application/json'
                json_body = body

            # -------- Appel HTTP interne --------
            logger.info(
                f"[TEST_KEY_PROXY] user={session.get('user_id')} "
                f"method={method} url={target_url}"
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
            parsed_body = None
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
            for h in ('Content-Type', 'X-RateLimit-Limit', 'X-RateLimit-Remaining', 'Retry-After'):
                if h in resp.headers:
                    useful_headers[h] = resp.headers[h]

            # -------- Génération de la commande cURL équivalente --------
            curl_cmd = _build_curl_command(
                method=method,
                url=endpoint_path,   # on montre le path relatif
                raw_key=raw_key,
                body=body if method in ('POST', 'PUT') else None,
            )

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
                    'curl_command': curl_cmd,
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

def _build_curl_command(method, url, raw_key, body=None):
    """
    Construit une commande cURL équivalente pour que l'utilisateur
    puisse la copier et l'exécuter dans son terminal.

    ⚠️ On remplace la clé brute par 'YOUR_API_KEY' pour la sécurité
    (l'utilisateur a déjà sa clé, on ne l'expose pas dans un copier-coller).
    """
    lines = [f"curl -X {method} \\"]
    lines.append(f"  \"https://api.mindusforge.com{url}\" \\")
    lines.append(f"  -H \"Authorization: Bearer YOUR_API_KEY\" \\")
    lines.append(f"  -H \"Accept: application/json\"")
    if method in ('POST', 'PUT') and body is not None:
        import json as _json
        body_str = _json.dumps(body, indent=2)
        lines[-1] += " \\"
        lines.append(f"  -H \"Content-Type: application/json\" \\")
        lines.append(f"  -d '{body_str}'")
    return "\n".join(lines)
