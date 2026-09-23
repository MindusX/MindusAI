"""
sso_routes.py — Endpoint SSO pour l'écosystème Indpns.

Ce fichier expose un endpoint qui émet des JWT signés pour les utilisateurs
authentifiés sur Mindus Forge. Les autres produits Indpns (Mindus Data,
Mindus Learn, Mindus Studio...) peuvent vérifier ces JWT avec la MÊME clé
secrète (JWT_SECRET_KEY) et créer leur propre session locale.

Architecture:
    - Mindus Forge = fournisseur d'identité (source de vérité)
    - Les autres produits = consommateurs (cache local des users)
    - Échange sécurisé via JWT signés HMAC-SHA256

Sécurité:
    - Liste blanche des hosts autorisés (empêche redirection vers site pirate)
    - Expiration courte des tokens (5 minutes)
    - Vérification audience + issuer
    - Token retiré de l'URL après usage
"""

from flask import Blueprint, jsonify, session, request, redirect, current_app, url_for
from urllib.parse import urlparse
import jwt
import os
import logging
from datetime import datetime, timedelta
from functools import wraps

logger = logging.getLogger(__name__)

# ============================================================
# BLUEPRINT
# ============================================================
sso_bp = Blueprint('sso', __name__, url_prefix='/api/sso')


# ============================================================
# LISTE BLANCHE DES HOSTS AUTORISÉS
# ============================================================
# Chaque produit autorisé à recevoir un JWT doit être listé ici.
# Ça empêche quelqu'un d'utiliser ton SSO vers un site pirate.
#
# Pour ajouter un nouveau produit Indpns, il suffit d'ajouter son
# host (sans le protocole, ex: 'data.indpns.com').
# ============================================================
ALLOWED_REDIRECT_HOSTS = [
    # Environnement Render (actuel)
    'mindusdata.onrender.com',
    'minduslearn.onrender.com',
    'mindusstudio.onrender.com',

    # Environnement Indpns (futur)
    'data.indpns.com',
    'learn.indpns.com',
    'studio.indpns.com',
    'secure.indpns.com',
    'commerce.indpns.com',

    # Environnement local (développement)
    'localhost:5001',
    'localhost:5002',
    'localhost:5003',
    '127.0.0.1:5001',
    '127.0.0.1:5002',
    '127.0.0.1:5003',
]

# Durée de validité du JWT en minutes
# Volontairement court pour limiter les risques en cas d'interception
JWT_EXPIRATION_MINUTES = 5


# ============================================================
# HELPERS
# ============================================================

def _is_allowed_redirect(redirect_url: str) -> bool:
    """
    Vérifie si l'URL de destination est dans la liste blanche.

    Args:
        redirect_url: URL complète (ex: https://data.indpns.com)

    Returns:
        True si le host est autorisé, False sinon
    """
    if not redirect_url:
        return False

    try:
        parsed = urlparse(redirect_url)
        host = parsed.netloc

        # Vérifier le host ET que le scheme est bien HTTPS (sauf pour localhost)
        if host in ALLOWED_REDIRECT_HOSTS:
            # En production → HTTPS obligatoire
            # En local → HTTP toléré pour le développement
            if host.startswith('localhost') or host.startswith('127.0.0.1'):
                return parsed.scheme in ('http', 'https')
            return parsed.scheme == 'https'

        return False

    except Exception as e:
        logger.warning(f"⚠️ Erreur parsing redirect_url '{redirect_url}': {e}")
        return False


def _get_user_payload_from_session() -> dict:
    """
    Extrait les informations utilisateur depuis la session Flask.

    Returns:
        Dict avec les infos utilisateur (ou dict vide si non connecté)
    """
    user_id = session.get('user_id')
    if not user_id:
        return {}

    return {
        'user_id': user_id,
        'email': session.get('user_email', ''),
        'name': session.get('user_name', ''),
        'platform': session.get('user_platform', ''),
        'avatar': session.get('user_avatar', ''),
    }


# ============================================================
# ROUTE 1 : ÉMISSION DU JWT (appelée depuis Mindus Forge)
# ============================================================

@sso_bp.route('/issue-token', methods=['GET'])
def issue_sso_token():
    """
    Émet un JWT signé pour l'utilisateur actuellement connecté sur Mindus Forge.

    Query params:
        redirect_to : URL de destination (doit être dans la liste blanche)
                     Ex: https://mindusdata.onrender.com

    Flow:
        1. Vérifie que l'utilisateur est connecté
        2. Vérifie que l'URL de destination est autorisée
        3. Génère un JWT signé avec JWT_SECRET_KEY
        4. Redirige vers <redirect_to>/sso?token=<JWT>

    Sécurité:
        - Si l'utilisateur n'est pas connecté → redirige vers /connect
        - Si l'URL n'est pas autorisée → 403
        - Le token expire en 5 minutes
    """
    user_id = session.get('user_id')

    # ------------------------------------------------------------
    # 1. Vérifier que l'utilisateur est connecté
    # ------------------------------------------------------------
    if not user_id:
        logger.info("🔐 SSO: utilisateur non connecté → redirection vers /connect")
        # Garder en mémoire l'URL de destination pour y retourner après login
        redirect_to = request.args.get('redirect_to', '')
        next_url = request.full_path
        return redirect(f'/connect?next={next_url}')

    # ------------------------------------------------------------
    # 2. Récupérer et valider l'URL de destination
    # ------------------------------------------------------------
    redirect_to = request.args.get('redirect_to', '').strip()

    if not redirect_to:
        logger.warning("⚠️ SSO: paramètre 'redirect_to' manquant")
        return jsonify({
            'success': False,
            'error': 'Missing redirect_to parameter',
            'code': 'MISSING_REDIRECT_TO',
            'allowed_hosts': ALLOWED_REDIRECT_HOSTS,
        }), 400

    if not _is_allowed_redirect(redirect_to):
        host = urlparse(redirect_to).netloc
        logger.warning(f"⛔ SSO: tentative de redirection vers host non autorisé: {host}")
        return jsonify({
            'success': False,
            'error': f'Redirect host not allowed: {host}',
            'code': 'HOST_NOT_ALLOWED',
            'allowed_hosts': ALLOWED_REDIRECT_HOSTS,
        }), 403

    # ------------------------------------------------------------
    # 3. Vérifier que la clé secrète JWT est configurée
    # ------------------------------------------------------------
    secret = current_app.config.get('JWT_SECRET_KEY')
    if not secret:
        logger.error("❌ SSO: JWT_SECRET_KEY non configurée")
        return jsonify({
            'success': False,
            'error': 'SSO is not configured on this server',
            'code': 'SSO_NOT_CONFIGURED',
        }), 500

    # ------------------------------------------------------------
    # 4. Construire le payload JWT
    # ------------------------------------------------------------
    user_payload = _get_user_payload_from_session()
    now = datetime.utcnow()

    payload = {
        'sub': str(user_id),                                    # Sujet = user_id
        'user_id': user_id,                                     # Redondance (pratique pour les clients)
        'email': user_payload.get('email', ''),
        'name': user_payload.get('name', ''),
        'platform': user_payload.get('platform', ''),
        'avatar': user_payload.get('avatar', ''),
        'iss': 'mindus-forge',                                  # Issuer
        'aud': 'indpns-ecosystem',                              # Audience
        'iat': now,                                             # Issued At
        'exp': now + timedelta(minutes=JWT_EXPIRATION_MINUTES), # Expiration
    }

    # ------------------------------------------------------------
    # 5. Signer le JWT
    # ------------------------------------------------------------
    try:
        token = jwt.encode(payload, secret, algorithm='HS256')
    except Exception as e:
        logger.error(f"❌ SSO: erreur lors de la signature du JWT: {e}")
        return jsonify({
            'success': False,
            'error': 'Failed to generate SSO token',
            'code': 'TOKEN_GENERATION_FAILED',
        }), 500

    logger.info(
        f"🔐 SSO: token émis pour user {user_id} "
        f"({user_payload.get('email', 'no email')}) → {redirect_to}"
    )

    # ------------------------------------------------------------
    # 6. Construire l'URL de destination avec le token
    # ------------------------------------------------------------
    separator = '&' if '?' in redirect_to else '?'
    sso_url = f"{redirect_to.rstrip('/')}/sso{separator}token={token}"

    return redirect(sso_url)


# ============================================================
# ROUTE 2 : WHOAMI (utilitaire pour debug)
# ============================================================

@sso_bp.route('/whoami', methods=['GET'])
def sso_whoami():
    """
    Route utilitaire pour tester rapidement la session.

    Réponse:
        {
            "authenticated": true,
            "user_id": 42,
            "email": "user@example.com",
            "name": "John Doe",
            "platform": "github"
        }

    Utile pour:
        - Vérifier que Mindus Forge connaît bien l'utilisateur
        - Débugger le SSO depuis un navigateur
        - Tester sans redirection
    """
    user_id = session.get('user_id')

    if not user_id:
        return jsonify({
            'authenticated': False,
            'message': 'No active session on Mindus Forge',
        }), 401

    return jsonify({
        'authenticated': True,
        'user_id': user_id,
        'email': session.get('user_email'),
        'name': session.get('user_name'),
        'platform': session.get('user_platform'),
        'avatar': session.get('user_avatar'),
    })


# ============================================================
# ROUTE 3 : VÉRIFICATION D'UN JWT (utilitaire admin/debug)
# ============================================================

@sso_bp.route('/verify-token', methods=['POST'])
def sso_verify_token():
    """
    Route utilitaire pour vérifier la validité d'un JWT.

    Utile pour:
        - Débugger depuis Mindus Data (vérifier qu'un token est valide)
        - Tester la clé secrète partagée
        - Diagnostiquer les erreurs de SSO

    ⚠️ Cette route ne doit PAS être exposée publiquement en production.
       Elle est protégée par un header secret.
    """
    # Vérification basique du token d'admin (protection)
    admin_header = request.headers.get('X-Internal-Token', '')
    expected_token = current_app.config.get('INTERNAL_API_TOKEN', '')

    if not expected_token or admin_header != expected_token:
        logger.warning("⛔ SSO verify-token: accès non autorisé")
        return jsonify({
            'success': False,
            'error': 'Unauthorized',
        }), 403

    # Récupérer le token à vérifier
    data = request.get_json(silent=True) or {}
    token = data.get('token', '').strip()

    if not token:
        return jsonify({
            'success': False,
            'error': 'Missing token in request body',
        }), 400

    secret = current_app.config.get('JWT_SECRET_KEY')
    if not secret:
        return jsonify({
            'success': False,
            'error': 'SSO not configured',
        }), 500

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=['HS256'],
            audience='indpns-ecosystem',
        )
        return jsonify({
            'success': True,
            'valid': True,
            'payload': payload,
        })

    except jwt.ExpiredSignatureError:
        return jsonify({
            'success': True,
            'valid': False,
            'error': 'Token expired',
            'code': 'EXPIRED',
        }), 200

    except jwt.InvalidTokenError as e:
        return jsonify({
            'success': True,
            'valid': False,
            'error': f'Invalid token: {str(e)}',
            'code': 'INVALID',
        }), 200


# ============================================================
# ROUTE 4 : INFO SUR LA CONFIGURATION SSO (public)
# ============================================================

@sso_bp.route('/info', methods=['GET'])
def sso_info():
    """
    Route publique retournant la configuration SSO actuelle.

    Utile pour que les autres produits Indpns puissent découvrir
    automatiquement l'URL d'émission des tokens.

    Réponse:
        {
            "service": "mindus-forge",
            "sso_enabled": true,
            "issue_token_endpoint": "https://mindushub.onrender.com/api/sso/issue-token",
            "allowed_hosts": [...],
            "jwt_expiration_minutes": 5
        }
    """
    base_url = current_app.config.get('BASE_URL', 'https://mindushub.onrender.com')
    sso_enabled = bool(current_app.config.get('JWT_SECRET_KEY'))

    return jsonify({
        'service': 'mindus-forge',
        'part_of': 'indpns-ecosystem',
        'sso_enabled': sso_enabled,
        'issue_token_endpoint': f"{base_url.rstrip('/')}/api/sso/issue-token",
        'whoami_endpoint': f"{base_url.rstrip('/')}/api/sso/whoami",
        'allowed_hosts': ALLOWED_REDIRECT_HOSTS,
        'jwt_expiration_minutes': JWT_EXPIRATION_MINUTES,
        'jwt_algorithm': 'HS256',
        'jwt_issuer': 'mindus-forge',
        'jwt_audience': 'indpns-ecosystem',
    })


# ============================================================
# LOG AU CHARGEMENT DU MODULE
# ============================================================
logger.info("=" * 60)
logger.info("🔐 SSO Routes chargées")
logger.info(f"   - Endpoint principal: /api/sso/issue-token")
logger.info(f"   - Hosts autorisés: {len(ALLOWED_REDIRECT_HOSTS)}")
logger.info(f"   - Expiration JWT: {JWT_EXPIRATION_MINUTES} minutes")
logger.info("=" * 60)
