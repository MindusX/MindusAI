"""
Thème d'interface (sombre / clair) — stockage par utilisateur dans PostgreSQL (Neon).

- Colonne dédiée  users.ui_theme  (NULL = l'utilisateur n'a jamais choisi -> sombre par défaut).
  On n'utilise PAS l'ancienne colonne users.theme (défaut 'light') pour ne pas forcer
  le mode clair aux comptes existants.
- La colonne est créée automatiquement au démarrage (ALTER TABLE ... IF NOT EXISTS),
  sans toucher au modèle SQLAlchemy : si quoi que ce soit échoue ici, le reste de
  l'application (modèle User, login, etc.) n'est pas impacté.

Endpoints :
    GET  /api/user/ui-theme   -> {"success": true, "logged_in": bool, "theme": "dark"|"light"|null}
    PUT  /api/user/ui-theme   -> body {"theme": "dark"|"light"}   (POST accepté aussi, pour sendBeacon/fetch keepalive)

Variables Jinja globales (disponibles dans tous les templates) :
    mf_ui_theme()    -> 'dark' | 'light' | None   (valeur enregistrée en base pour l'utilisateur connecté)
    mf_logged_in()   -> bool
"""

import logging

from flask import Blueprint, jsonify, request, session
from sqlalchemy import text

from models import db

logger = logging.getLogger(__name__)

theme_bp = Blueprint('ui_theme', __name__)

VALID_THEMES = ('dark', 'light')


# ------------------------------------------------------------------
# Accès base de données
# ------------------------------------------------------------------
def ensure_ui_theme_column():
    """Crée la colonne users.ui_theme si elle n'existe pas (idempotent, compatible Neon/PostgreSQL)."""
    try:
        db.session.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS ui_theme VARCHAR(10)"))
        db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"[ui_theme] Impossible de créer la colonne ui_theme: {e}")
        return False


def _read_theme(user_id):
    """Lit le thème en base. Retourne 'dark' | 'light' | None."""
    for attempt in (1, 2):
        try:
            value = db.session.execute(
                text("SELECT ui_theme FROM users WHERE id = :uid"),
                {'uid': user_id}
            ).scalar()
            return value if value in VALID_THEMES else None
        except Exception as e:
            db.session.rollback()
            if attempt == 1 and ensure_ui_theme_column():
                continue  # la colonne manquait : on réessaie une fois
            logger.error(f"[ui_theme] Lecture impossible pour user {user_id}: {e}")
            return None
    return None


def _write_theme(user_id, theme):
    """Écrit le thème en base. Retourne True si OK."""
    for attempt in (1, 2):
        try:
            db.session.execute(
                text("UPDATE users SET ui_theme = :t WHERE id = :uid"),
                {'t': theme, 'uid': user_id}
            )
            db.session.commit()
            return True
        except Exception as e:
            db.session.rollback()
            if attempt == 1 and ensure_ui_theme_column():
                continue
            logger.error(f"[ui_theme] Écriture impossible pour user {user_id}: {e}")
            return False
    return False


def init_ui_theme_storage(app):
    """À appeler une fois au démarrage : prépare la colonne en base."""
    try:
        with app.app_context():
            ensure_ui_theme_column()
    except Exception as e:
        logger.error(f"[ui_theme] init: {e}")


# ------------------------------------------------------------------
# Variables disponibles dans les templates (index.html, dashboard.html, ...)
# ------------------------------------------------------------------
@theme_bp.app_context_processor
def inject_ui_theme_helpers():
    def mf_logged_in():
        return bool(session.get('user_id'))

    def mf_ui_theme():
        uid = session.get('user_id')
        if not uid:
            return None
        return _read_theme(uid)

    return {'mf_ui_theme': mf_ui_theme, 'mf_logged_in': mf_logged_in}


# ------------------------------------------------------------------
# API
# ------------------------------------------------------------------
def _json(payload, status=200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@theme_bp.route('/api/user/ui-theme', methods=['GET', 'PUT', 'POST'])
def ui_theme():
    user_id = session.get('user_id')

    if request.method == 'GET':
        if not user_id:
            return _json({'success': True, 'logged_in': False, 'theme': None})
        return _json({'success': True, 'logged_in': True, 'theme': _read_theme(user_id)})

    # PUT / POST
    if not user_id:
        return _json({'success': False, 'error': 'Non authentifié'}, 401)

    data = request.get_json(silent=True) or {}
    theme = str(data.get('theme', '')).strip().lower()
    if theme not in VALID_THEMES:
        return _json({'success': False, 'error': "Thème invalide (attendu: 'dark' ou 'light')"}, 400)

    if not _write_theme(user_id, theme):
        return _json({'success': False, 'error': 'Erreur de sauvegarde'}, 500)

    return _json({'success': True, 'theme': theme})
