"""
mcp_hub_routes.py — Routes Flask du Hub MCP : marketplace publique et serveur MCP (même adresse /mcp),
OAuth des IA externes, « Mes intégrations », administration. Initialisation : init_mcp_hub(app, db).
"""
import hmac
import json
import logging
import os
import secrets
import threading
import time
from functools import wraps
from urllib.parse import urlencode, urlsplit

from flask import Blueprint, current_app, jsonify, make_response, redirect, render_template, request, session

from mcp_hub_server import AuthServer, MCPServer, OAuthError
from mcp_hub_service import Hub, HubError
from mcp_hub_store import SQLAlchemyRunner, Store
from mcp_hub_tools import DEFAULT_SCOPES, SCOPES, integration_tools, native_tools

logger = logging.getLogger(__name__)

MAX_BODY = 8 * 1024 * 1024
AUTHORIZE_PARAMS = ('client_id', 'redirect_uri', 'response_type', 'state', 'scope', 'resource', 'code_challenge',
                    'code_challenge_method')
DEFAULT_ORIGINS = ('https://claude.ai', 'https://chatgpt.com', 'https://chat.openai.com')
_HERE = os.path.dirname(os.path.abspath(__file__))
SEED_PATH = os.path.join(_HERE, 'static', 'mcp', 'catalog_seed.json')


def base_url():
    """Adresse publique du site, telle que le client la voit."""
    fixed = os.environ.get('MCP_PUBLIC_URL', '').strip()
    if fixed:
        return fixed.rstrip('/')
    host = request.host
    local = host.split(':')[0] in ('localhost', '127.0.0.1')
    return f"{'http' if local else 'https'}://{host}"


def allowed_origins():
    extra = [o.strip().rstrip('/') for o in os.environ.get('MCP_ALLOWED_ORIGINS', '').split(',') if o.strip()]
    return set(DEFAULT_ORIGINS) | set(extra) | {base_url()}


def _private(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Content-Security-Policy'] = "frame-ancestors 'none'"
    return response


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _same_origin():
    """Anti-CSRF des routes à session : JSON obligatoire (préflight inter-origines) et Origin identique."""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return True
    if not request.is_json:
        return False
    origin = request.headers.get('Origin')
    return not origin or urlsplit(origin).netloc == request.host


def _errors(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except HubError as e:
            return jsonify({'success': False, 'error': str(e), 'code': e.code}), e.status
        except Exception:
            logger.exception('MCP Hub')
            return jsonify({'success': False, 'error': 'Internal error.', 'code': 'internal'}), 500
    return wrapper


def _user_api(function):
    """API de l'utilisateur connecté (session) : toujours limitée à SES données."""
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'Sign in required.', 'code': 'auth'}), 401
        if not _same_origin():
            return jsonify({'success': False, 'error': 'Cross-origin request refused.', 'code': 'csrf'}), 403
        response = make_response(_errors(function)(*args, **kwargs))
        return _private(response)
    return wrapper


def _ok(data=None, status=200):
    return jsonify({'success': True, 'data': data}), status


def build_blueprint(hub, server, auth, admin_required):
    bp = Blueprint('mcp_hub', __name__)
    uid = lambda: session['user_id']

    # ============================================================ /mcp : page (GET) et serveur MCP (POST)
    def cors(response):
        origin = (request.headers.get('Origin') or '').rstrip('/')
        if origin and origin in allowed_origins():
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id'
            response.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
            response.headers['Access-Control-Expose-Headers'] = 'WWW-Authenticate'
            response.headers['Vary'] = 'Origin'
        return response

    @bp.route('/mcp', methods=['GET'], strict_slashes=False)
    def marketplace():
        accept = request.headers.get('Accept', '')
        if 'text/event-stream' in accept and 'text/html' not in accept:
            return ('This MCP server is stateless: no server-sent stream.', 405, {'Allow': 'POST'})
        try:
            categories = hub.categories()
            total = hub.search_plugins(per_page=1)['total']
        except Exception:
            logger.exception('MCP marketplace')
            categories, total = [], 0
        return render_template('mcp_marketplace.html', categories=categories, total=total, base=base_url(),
                               server_tools=sorted(server.tools.values(), key=lambda t: t.name), scopes=SCOPES,
                               signed_in=bool(session.get('user_id')))

    @bp.route('/mcp', methods=['OPTIONS'], strict_slashes=False, provide_automatic_options=False)
    def mcp_options():
        return cors(make_response('', 204))

    @bp.route('/mcp', methods=['POST'], strict_slashes=False)
    def mcp_endpoint():
        origin = (request.headers.get('Origin') or '').rstrip('/')
        if origin and origin not in allowed_origins():
            return jsonify({'error': 'Origin not allowed.'}), 403
        header = request.headers.get('Authorization', '').split()
        identity = auth.authenticate(header[1]) if len(header) == 2 and header[0].lower() == 'bearer' else None
        if not identity:
            metadata = f'{base_url()}/.well-known/oauth-protected-resource/mcp'
            response = make_response(jsonify({'error': 'invalid_token', 'error_description': 'Authentication required.'}), 401)
            response.headers['WWW-Authenticate'] = f'Bearer resource_metadata="{metadata}"'
            return cors(response)
        if (request.content_length or 0) > MAX_BODY:
            return cors(make_response(jsonify({'error': 'Request too large.'}), 413))
        try:
            message = json.loads(request.get_data(cache=False)[:MAX_BODY])
        except ValueError:
            return cors(make_response(jsonify(server._error(None, -32700, 'Parse error.')), 400))
        answer = server.handle(identity[0], identity[1], message)
        if answer is None:
            return cors(make_response('', 202))
        return cors(_private(make_response(jsonify(answer))))

    # ============================================================ découverte OAuth
    @bp.route('/.well-known/oauth-protected-resource')
    @bp.route('/.well-known/oauth-protected-resource/mcp')
    def protected_resource():
        response = jsonify({'resource': f'{base_url()}/mcp', 'authorization_servers': [base_url()],
                            'scopes_supported': list(SCOPES), 'bearer_methods_supported': ['header'],
                            'resource_name': 'Mindus Forge MCP'})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    @bp.route('/.well-known/oauth-authorization-server')
    @bp.route('/.well-known/oauth-authorization-server/mcp')
    def authorization_server():
        root = base_url()
        response = jsonify({
            'issuer': root, 'authorization_endpoint': f'{root}/oauth/mcp/authorize',
            'token_endpoint': f'{root}/oauth/mcp/token', 'registration_endpoint': f'{root}/oauth/mcp/register',
            'revocation_endpoint': f'{root}/oauth/mcp/revoke', 'scopes_supported': list(SCOPES),
            'response_types_supported': ['code'], 'grant_types_supported': ['authorization_code', 'refresh_token'],
            'code_challenge_methods_supported': ['S256'], 'token_endpoint_auth_methods_supported': ['none'],
            'authorization_response_iss_parameter_supported': True})
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    def oauth_json(function):
        try:
            data, status = function()
        except OAuthError as e:
            data, status = {'error': e.error, 'error_description': e.description}, e.status
        except Exception:
            logger.exception('MCP OAuth')
            data, status = {'error': 'server_error'}, 500
        response = _private(make_response(jsonify(data), status))
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

    @bp.route('/oauth/mcp/register', methods=['POST'])
    def register():
        return oauth_json(lambda: (auth.register(_json_body()), 201))

    @bp.route('/oauth/mcp/token', methods=['POST'])
    def token():
        return oauth_json(lambda: (auth.token(request.form), 200))

    @bp.route('/oauth/mcp/revoke', methods=['POST'])
    def revoke():
        return oauth_json(lambda: (auth.revoke(request.form.get('token')) or {}, 200))

    @bp.route('/oauth/mcp/authorize', methods=['GET', 'POST'])
    def authorize():
        params = request.form if request.method == 'POST' else request.args
        page = lambda status=200, **kw: _private(make_response(render_template('mcp_consent.html', **kw), status))
        try:
            wanted = auth.check_request(params, f'{base_url()}/mcp')
        except OAuthError as e:
            return page(e.status, error=e.description)
        user_id = session.get('user_id')
        if not user_id:
            session['next_url'] = request.url
            return page(sign_in=True, app_name=wanted['client']['name'])
        if request.method == 'GET':
            session['mcp_csrf'] = secrets.token_urlsafe(24)
            return page(app_name=wanted['client']['name'], redirect_host=urlsplit(wanted['redirect_uri']).netloc
                        or urlsplit(wanted['redirect_uri']).scheme, scopes=[(s, SCOPES[s]) for s in wanted['scopes']],
                        checked=DEFAULT_SCOPES, csrf=session['mcp_csrf'],
                        # Liste fermée : un « decision » ou « grant » glissé dans l'adresse ne doit pas entrer dans le formulaire.
                        params={k: params[k] for k in AUTHORIZE_PARAMS if k in params})
        origin = request.headers.get('Origin')
        if (not hmac.compare_digest(str(session.get('mcp_csrf') or '-'), request.form.get('csrf') or '')
                or (origin and urlsplit(origin).netloc != request.host)):
            return page(400, error='This form has expired. Start again from your application.')
        session.pop('mcp_csrf', None)
        query = {'state': wanted['state'], 'iss': base_url()}
        if request.form.get('decision') == 'allow':
            query['code'] = auth.issue_code(user_id, wanted, request.form.getlist('grant'))
        else:
            query['error'] = 'access_denied'
        separator = '&' if '?' in wanted['redirect_uri'] else '?'
        return _private(make_response(redirect(wanted['redirect_uri'] + separator + urlencode(query), 302)))

    # ============================================================ catalogue public (sans compte)
    @bp.route('/api/mcp/plugins')
    @_errors
    def plugins():
        a = request.args
        return _ok(hub.search_plugins(a.get('q', ''), a.get('category', ''), a.get('availability', ''),
                                      _int(a.get('page'), 1), _int(a.get('per_page'), 30)))

    @bp.route('/api/mcp/categories')
    @_errors
    def categories():
        return _ok(hub.categories())

    # ============================================================ Mes intégrations
    @bp.route('/my-integrations')
    def my_integrations():
        if not session.get('user_id'):
            session['next_url'] = request.url
            return redirect('/connect')
        return _private(make_response(render_template('mcp_integrations.html', base=base_url())))

    @bp.route('/api/mcp/connections', methods=['GET'])
    @_user_api
    def connections():
        return _ok(hub.connections(uid()))

    @bp.route('/api/mcp/connections', methods=['POST'])
    @_user_api
    def connect():
        d = _json_body()
        if not d.get('url') and not d.get('plugin_id'):
            raise HubError('Paste the MCP server URL.')
        hub.check_rate(uid())
        hub.log(uid(), None, 'connect', 'api', 'ok')
        return _ok(hub.connect(uid(), url=str(d.get('url') or ''), name=str(d.get('name') or ''),
                               token=str(d.get('token') or ''), header=str(d.get('header') or ''),
                               plugin_id=_int(d.get('plugin_id')) or None), 201)

    @bp.route('/api/mcp/test', methods=['POST'])
    @_user_api
    def probe():
        d = _json_body()
        hub.check_rate(uid())
        hub.log(uid(), None, 'test_url', 'api', 'ok')
        return _ok(hub.probe(str(d.get('url') or ''), str(d.get('token') or '')))

    @bp.route('/api/mcp/connections/<int:conn_id>', methods=['GET'])
    @_user_api
    def connection(conn_id):
        return _ok(hub.connection(uid(), conn_id))

    @bp.route('/api/mcp/connections/<int:conn_id>', methods=['DELETE'])
    @_user_api
    def disconnect(conn_id):
        hub.disconnect(uid(), conn_id)
        return _ok()

    @bp.route('/api/mcp/connections/<int:conn_id>/refresh', methods=['POST'])
    @_user_api
    def refresh(conn_id):
        return _ok(hub.refresh(uid(), conn_id))

    @bp.route('/api/mcp/connections/<int:conn_id>/enabled', methods=['POST'])
    @_user_api
    def enabled(conn_id):
        return _ok(hub.set_enabled(uid(), conn_id, bool(_json_body().get('enabled'))))

    @bp.route('/api/mcp/connections/<int:conn_id>/permissions', methods=['POST'])
    @_user_api
    def permissions(conn_id):
        d = _json_body()
        return _ok(hub.set_permission(uid(), conn_id, str(d.get('tool') or ''), str(d.get('mode') or '')))

    @bp.route('/api/mcp/connections/<int:conn_id>/execute', methods=['POST'])
    @_user_api
    def execute(conn_id):
        d = _json_body()
        return _ok(hub.execute(uid(), conn_id, str(d.get('tool') or ''), d.get('arguments') or {}, source='api'))

    @bp.route('/api/mcp/connections/<int:conn_id>/oauth/start', methods=['POST'])
    @_user_api
    def oauth_start(conn_id):
        d = _json_body()
        url = hub.oauth_start(uid(), conn_id, f'{base_url()}/mcp/oauth/callback',
                              str(d.get('client_id') or '').strip(), str(d.get('client_secret') or '').strip())
        return _ok({'authorization_url': url})

    @bp.route('/mcp/oauth/callback')
    def oauth_callback():
        if not session.get('user_id'):
            return redirect('/connect')
        try:
            conn = hub.oauth_finish(uid(), request.args.get('state', ''), request.args.get('code', ''),
                                    request.args.get('iss', ''))
            result = {'connected': conn['id']} if conn['status'] == 'connected' else {'error': conn['error'] or conn['status']}
        except HubError as e:
            result = {'error': str(e)}
        except Exception:
            logger.exception('MCP OAuth callback')
            result = {'error': 'Authorization failed.'}
        return redirect('/my-integrations?' + urlencode(result))

    @bp.route('/api/mcp/activity')
    @_user_api
    def activity():
        return _ok(hub.recent(uid()))

    @bp.route('/api/mcp/confirmations')
    @_user_api
    def confirmations():
        return _ok(hub.pending(uid()))

    @bp.route('/api/mcp/confirmations/<ident>', methods=['POST'])
    @_user_api
    def decide(ident):
        return _ok(hub.decide(uid(), ident, _json_body().get('approve') is True))

    @bp.route('/api/mcp/grants')
    @_user_api
    def grants():
        return _ok(auth.grants(uid()))

    @bp.route('/api/mcp/grants/<grant_id>', methods=['DELETE'])
    @_user_api
    def revoke_grant(grant_id):
        if not auth.revoke_grant(grant_id, uid()):
            raise HubError('Authorization not found.', 404, 'not_found')
        return _ok()

    # ============================================================ administration
    def admin(rule, methods=('GET',)):
        def decorate(function):
            @wraps(function)
            def guarded(*args, **kwargs):
                if not _same_origin():
                    return jsonify({'success': False, 'error': 'Cross-origin request refused.'}), 403
                return _private(make_response(_errors(function)(*args, **kwargs)))
            bp.add_url_rule(rule, function.__name__, admin_required(guarded), methods=list(methods))
            return function
        return decorate

    @admin('/admin/mcp')
    def admin_page():
        # L'administration vit dans le dashboard admin existant (onglet « Universal MCP Hub »).
        return redirect('/admin/?tab=mcp')

    @admin('/admin/mcp/api/stats')
    def admin_stats():
        return _ok({'stats': hub.admin_stats(), 'audit': hub.audit_log()})

    @admin('/admin/mcp/api/plugins')
    def admin_list():
        a = request.args
        return _ok(hub.search_plugins(a.get('q', ''), a.get('category', ''), a.get('availability', ''),
                                      _int(a.get('page'), 1), _int(a.get('per_page'), 30), admin=True))

    @admin('/admin/mcp/api/plugins', methods=['POST'])
    def admin_add():
        row = hub.admin_add(uid(), _json_body())
        test = hub.admin_test(uid(), row['id']) if row['endpoint'] else None
        return _ok({'id': row['id'], 'test': test}, 201)

    @admin('/admin/mcp/api/plugins/<int:plugin_id>', methods=['PATCH'])
    def admin_update(plugin_id):
        hub.admin_update(uid(), plugin_id, _json_body())
        return _ok()

    @admin('/admin/mcp/api/plugins/<int:plugin_id>', methods=['DELETE'])
    def admin_delete(plugin_id):
        hub.admin_delete(uid(), plugin_id)
        return _ok()

    @admin('/admin/mcp/api/plugins/<int:plugin_id>/test', methods=['POST'])
    def admin_test(plugin_id):
        return _ok(hub.admin_test(uid(), plugin_id))

    return bp


# ============================================================ initialisation
def _api_key_lookup(raw):
    from api_keys_handlers import hash_api_key, update_last_access
    from models import ApiKey
    key = ApiKey.query.filter_by(hashed_key=hash_api_key(raw), status='active').first()
    if not key:
        return None
    update_last_access(current_app._get_current_object(), key.id)
    return key.user_id, [s.strip() for s in str(key.scopes or '').split(',') if s.strip()]


def _user_active(user_id):
    """Compte existant et non suspendu (le garde de suspension ne couvre que les sessions de navigateur)."""
    from account_moderation import active_suspension
    from models import User, db
    return db.session.get(User, user_id) is not None and active_suspension(user_id) is None


def _background(app, hub, monitor):
    try:
        with open(SEED_PATH, encoding='utf-8') as handle:
            added = hub.seed(json.load(handle))
        if added:
            logger.info(f'MCP catalog: {added} listings added')
    except Exception:
        logger.exception('MCP catalog seed failed')
    while monitor:
        time.sleep(600)
        try:
            with app.app_context():
                hub.monitor_once()
        except Exception:
            logger.exception('MCP monitor')


def init_mcp_hub(app, db):
    from handlers import admin_required
    store = Store(SQLAlchemyRunner(app, db))
    try:
        store.migrate()
    except Exception:          # deux workers créent les tables en même temps : le second repasse
        time.sleep(3)
        store.migrate()
    hub = Hub(store, app.config['SECRET_KEY'])
    server = MCPServer(hub, native_tools() + integration_tools(hub), base_url)
    auth = AuthServer(store, _api_key_lookup, _user_active)
    app.register_blueprint(build_blueprint(hub, server, auth, admin_required))
    app.extensions['mcp_hub'] = hub
    threading.Thread(target=_background, args=(app, hub, os.environ.get('MCP_MONITOR', '1') != '0'),
                     daemon=True, name='mcp-hub').start()
    return hub
